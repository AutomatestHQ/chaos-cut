#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Content-addressed 3FSK NVMe KV-slot store for ChaosCut (#3FS-CUT-E1).

CWE-798 clean, pure-stdlib persistence layer complementing shared-GPU media
stage eviction (VRAM guard read from shared/house-standards.json, <= 256 MiB
host bounce RAM):
  1. Spills warm bilingual glossary and multi-file prefix chunks (256-token
     blocks, 4 KiB-aligned 3FSK frames with IEEE CRC-32) to local NVMe before
     full-VRAM ASR, TTS, dereverb, or Remotion stages.
  2. Restores unchanged prefix chains in < 0.5s with CRC-32 verification and
     CRAQ clean-version reads across parallel caption workers.
  3. Enforces a mandatory >= 24,576 MiB (24 GiB) NVMe render-scratch free
     space reserve and persisted daily SSD TBW write budget (+0 B L1 budget delta).
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import importlib.util
import json
import math
import os
import re
import stat
import struct
import time
import uuid
import zlib
from pathlib import Path
from typing import Any, Sequence

try:
    import fcntl
except ImportError:  # pragma: no cover - Windows fallback
    fcntl = None  # type: ignore[assignment]

try:
    import msvcrt
except ImportError:  # pragma: no cover - POSIX
    msvcrt = None  # type: ignore[assignment]


def _load_house_standards() -> Any:
    try:
        import house_standards as _hs

        return _hs
    except ImportError:  # pragma: no cover - direct spec_from_file_location load
        _spec = importlib.util.spec_from_file_location(
            "house_standards", Path(__file__).resolve().with_name("house_standards.py")
        )
        assert _spec is not None and _spec.loader is not None
        _mod = importlib.util.module_from_spec(_spec)
        _spec.loader.exec_module(_mod)
        return _mod


SCHEMA = "chaoscut-nvme-kv/1"
MAGIC_3FSK = b"3FSK"
FORMAT_VERSION = 1
HEADER_FIXED_FMT = "<4sIIIII"
HEADER_FIXED_SIZE = struct.calcsize(HEADER_FIXED_FMT)
BLOCK_ALIGN_BYTES = 4096
CHUNK_TOKENS = 256
UINT32_MAX = 0xFFFFFFFF
MAX_FRAME_BYTES = 256 * 1024 * 1024
MAX_MANIFEST_BYTES = 16 * 1024 * 1024

MAX_SHARED_VRAM_MIB = int(_load_house_standards().vram_limits()["guard_mib"])
MAX_BOUNCE_RAM_MIB = 256
MIN_NVME_SCRATCH_FREE_MIB = 24576
DEFAULT_DAILY_TBW_CAP_MIB = 262144
MAX_RESTORE_SECONDS = 0.5
FLAG_RECURRENT_CHECKPOINT = 0x1
_KNOWN_FLAGS = FLAG_RECURRENT_CHECKPOINT
_HEX64_RE = re.compile(r"\A[0-9a-f]{64}\Z")
_SLOT_ID_RE = re.compile(r"\A[A-Za-z0-9._-]{1,128}\Z")
_ALLOWED_HEADER_KEYS = frozenset({"chunk_key", "token_count", "recurrent_sha256"})


def _is_nonbool_int(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool)


def _today_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def compute_crc32(data: bytes) -> int:
    return zlib.crc32(data) & UINT32_MAX


def _compute_crc32_parts(header_bytes: bytes, payload_bytes: bytes) -> int:
    return zlib.crc32(payload_bytes, zlib.crc32(header_bytes)) & UINT32_MAX


def compute_chunk_key(descriptor_sha256: str, token_chunk: Sequence[int]) -> str:
    """Content-addressed SHA-256 key for a 256-token prefix chunk."""
    if not isinstance(descriptor_sha256, str) or not descriptor_sha256:
        raise ValueError("descriptor_sha256 must be a non-empty string")
    toks: list[int] = []
    for t in token_chunk:
        if not _is_nonbool_int(t):
            raise ValueError(f"token id must be a non-bool integer, got {t!r}")
        toks.append(t)
    payload = {
        "descriptor_sha256": descriptor_sha256,
        "tokens": toks,
    }
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def encode_3fsk_chunk(
    *,
    chunk_key: str,
    token_count: int,
    payload: bytes,
    recurrent_sha256: str | None = None,
) -> bytes:
    """Encode a 4 KiB-aligned 3FSK chunk frame with IEEE CRC-32 checksum."""
    if not isinstance(chunk_key, str) or not chunk_key:
        raise ValueError("chunk_key must be a non-empty string")
    if not _is_nonbool_int(token_count) or not (0 <= token_count <= UINT32_MAX):
        raise ValueError(f"token_count out of uint32 range: {token_count!r}")
    if not isinstance(payload, (bytes, bytearray)):
        raise TypeError("payload must be bytes")
    if recurrent_sha256 is not None and (not isinstance(recurrent_sha256, str) or not recurrent_sha256):
        raise ValueError("recurrent_sha256 must be a non-empty string when set")
    flags = FLAG_RECURRENT_CHECKPOINT if recurrent_sha256 else 0
    header_obj: dict[str, Any] = {
        "chunk_key": chunk_key,
        "token_count": token_count,
    }
    if recurrent_sha256 is not None:
        header_obj["recurrent_sha256"] = recurrent_sha256
    header_bytes = json.dumps(header_obj, sort_keys=True, separators=(",", ":")).encode("utf-8")
    if len(header_bytes) > UINT32_MAX or len(payload) > UINT32_MAX:
        raise ValueError("chunk header or payload exceeds uint32 length limit")
    payload_bytes = bytes(payload)
    body_len = HEADER_FIXED_SIZE + len(header_bytes) + len(payload_bytes)
    rem = body_len % BLOCK_ALIGN_BYTES
    pad = 0 if rem == 0 else (BLOCK_ALIGN_BYTES - rem)
    if body_len + pad > MAX_FRAME_BYTES:
        raise ValueError("3FSK frame exceeds MAX_FRAME_BYTES")
    crc = _compute_crc32_parts(header_bytes, payload_bytes)
    prefix = struct.pack(
        HEADER_FIXED_FMT,
        MAGIC_3FSK,
        FORMAT_VERSION,
        len(header_bytes),
        len(payload_bytes),
        crc,
        flags,
    )
    return prefix + header_bytes + payload_bytes + (b"\x00" * pad)


def decode_3fsk_chunk(frame: bytes | bytearray | memoryview, *, expected_chunk_key: str | None = None) -> dict[str, Any]:
    """Decode and verify a 4 KiB-aligned 3FSK chunk frame."""
    if not isinstance(frame, (bytes, bytearray, memoryview)):
        return {"ok": False, "reason": "INVALID_FRAME_TYPE"}
    buf = bytes(frame)
    if len(buf) < BLOCK_ALIGN_BYTES or len(buf) % BLOCK_ALIGN_BYTES != 0 or len(buf) > MAX_FRAME_BYTES:
        return {"ok": False, "reason": "UNALIGNED_CHUNK_SIZE"}
    magic, version, hlen, plen, stored_crc, flags = struct.unpack_from(HEADER_FIXED_FMT, buf, 0)
    if magic != MAGIC_3FSK or version != FORMAT_VERSION:
        return {"ok": False, "reason": "BAD_MAGIC_OR_VERSION"}
    if flags & ~_KNOWN_FLAGS:
        return {"ok": False, "reason": "UNKNOWN_FLAGS"}
    h_start = HEADER_FIXED_SIZE
    h_end = h_start + hlen
    p_end = h_end + plen
    if hlen < 2 or p_end > len(buf):
        return {"ok": False, "reason": "TRUNCATED_CHUNK"}
    if (len(buf) - p_end) >= BLOCK_ALIGN_BYTES:
        return {"ok": False, "reason": "EXCESS_TRAILING_PADDING"}
    if any(b != 0 for b in buf[p_end:]):
        return {"ok": False, "reason": "NONZERO_TRAILING_PADDING"}
    header_bytes = buf[h_start:h_end]
    payload = buf[h_end:p_end]
    if _compute_crc32_parts(header_bytes, payload) != stored_crc:
        return {"ok": False, "reason": "CRC32_MISMATCH"}
    try:
        header = json.loads(header_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return {"ok": False, "reason": "INVALID_HEADER"}
    if not isinstance(header, dict) or not set(header.keys()).issubset(_ALLOWED_HEADER_KEYS):
        return {"ok": False, "reason": "INVALID_HEADER"}
    chunk_key = header.get("chunk_key")
    token_count = header.get("token_count")
    if (
        not isinstance(chunk_key, str)
        or not chunk_key
        or not _is_nonbool_int(token_count)
        or not (0 <= token_count <= UINT32_MAX)
    ):
        return {"ok": False, "reason": "INVALID_HEADER"}
    has_recurrent = bool(flags & FLAG_RECURRENT_CHECKPOINT)
    rec_sha = header.get("recurrent_sha256")
    if has_recurrent:
        if not isinstance(rec_sha, str) or not rec_sha:
            return {"ok": False, "reason": "INVALID_RECURRENT_FLAG"}
    elif "recurrent_sha256" in header:
        return {"ok": False, "reason": "INVALID_RECURRENT_FLAG"}
    if expected_chunk_key is not None and chunk_key != expected_chunk_key:
        return {"ok": False, "reason": "CHUNK_KEY_MISMATCH"}
    return {
        "ok": True,
        "reason": "OK",
        "chunk_key": chunk_key,
        "token_count": token_count,
        "has_recurrent": has_recurrent,
        "recurrent_sha256": rec_sha if has_recurrent else None,
        "payload": payload,
    }


def _has_symlink(path: Path) -> bool:
    cur = path if path.is_absolute() else (Path.cwd() / path)
    if cur.is_symlink():
        return True
    return any(anc.is_symlink() for anc in cur.parents)


def _fsync_dir(dir_path: Path) -> None:
    if os.name != "posix":
        return
    try:
        dfd = os.open(str(dir_path), os.O_RDONLY)
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)
    except OSError:
        pass


def _lock_fd(fd: int) -> None:
    if fcntl is not None:
        fcntl.flock(fd, fcntl.LOCK_EX)
    elif msvcrt is not None:
        last_exc: OSError | None = None
        for attempt in range(20):
            try:
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                return
            except OSError as exc:
                last_exc = exc
                time.sleep(min(0.05 * (attempt + 1), 0.25))
        if last_exc is not None:
            raise last_exc


def _unlock_fd(fd: int) -> None:
    if fcntl is not None:
        fcntl.flock(fd, fcntl.LOCK_UN)
    elif msvcrt is not None:
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)


def _write_0600_atomic(path: Path, data: bytes) -> None:
    if _has_symlink(path):
        raise PermissionError(f"Refusing symlink destination: {path}")
    tmp = path.parent / f".{path.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp"
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(str(tmp), flags, 0o600)
    try:
        if hasattr(os, "fchmod"):
            os.fchmod(fd, 0o600)
        view = memoryview(data)
        written = 0
        while written < len(view):
            written += os.write(fd, view[written:])
        os.fsync(fd)
    except Exception:
        os.close(fd)
        try:
            tmp.unlink()
        except OSError:
            pass
        raise
    else:
        os.close(fd)
    try:
        os.replace(tmp, path)
    except Exception:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise
    _fsync_dir(path.parent)


def _read_0600_nofollow(path: Path, *, max_bytes: int = MAX_FRAME_BYTES) -> bytes | None:
    if _has_symlink(path):
        return None
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(str(path), flags)
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size > max_bytes:
            return None
        if os.name == "posix" and (st.st_mode & 0o022):
            return None
        chunks: list[bytes] = []
        total = 0
        while True:
            buf = os.read(fd, 65536)
            if not buf:
                break
            total += len(buf)
            if total > max_bytes:
                return None
            chunks.append(buf)
        return b"".join(chunks)
    finally:
        os.close(fd)


@dataclass(frozen=True)
class SpillPolicy:
    max_shared_vram_mib: int = MAX_SHARED_VRAM_MIB
    max_bounce_ram_mib: int = MAX_BOUNCE_RAM_MIB
    min_nvme_free_mib: int = MIN_NVME_SCRATCH_FREE_MIB
    daily_tbw_cap_mib: int = DEFAULT_DAILY_TBW_CAP_MIB
    max_restore_seconds: float = MAX_RESTORE_SECONDS

    def __post_init__(self) -> None:
        if not _is_nonbool_int(self.max_shared_vram_mib) or self.max_shared_vram_mib <= 0:
            raise ValueError("max_shared_vram_mib must be a positive integer")
        if not _is_nonbool_int(self.max_bounce_ram_mib) or self.max_bounce_ram_mib < 0:
            raise ValueError("max_bounce_ram_mib must be a non-negative integer")
        if not _is_nonbool_int(self.min_nvme_free_mib) or self.min_nvme_free_mib < 0:
            raise ValueError("min_nvme_free_mib must be a non-negative integer")
        if not _is_nonbool_int(self.daily_tbw_cap_mib) or self.daily_tbw_cap_mib < 0:
            raise ValueError("daily_tbw_cap_mib must be a non-negative integer")
        if (
            isinstance(self.max_restore_seconds, bool)
            or not isinstance(self.max_restore_seconds, (int, float))
            or not math.isfinite(float(self.max_restore_seconds))
            or float(self.max_restore_seconds) <= 0.0
        ):
            raise ValueError("max_restore_seconds must be a finite positive number")


class ManifestCorruptionError(RuntimeError):
    """Raised when persisted NVMe KV manifest is corrupt, unsafe, or non-0600."""


class NvmeEpisodeKvStore:
    """CRAQ-versioned content-addressed NVMe KV store for media-stage handoff."""

    def __init__(self, root_dir: str | Path, policy: SpillPolicy | None = None) -> None:
        self.root = Path(root_dir)
        self.policy = policy or SpillPolicy()
        if _has_symlink(self.root):
            raise ValueError("SYMLINKED_STORE_ROOT_FORBIDDEN")
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        if os.name == "posix":
            os.chmod(self.root, 0o700)
        self._manifest_path = self.root / "manifest.json"
        self._lock_path = self.root / "manifest.lock"
        self._daily_bucket = _today_utc()
        self._daily_written_bytes = 0
        self._manifest: dict[str, dict[str, Any]] = {}
        lock_fd = self._acquire_lock()
        try:
            self._load_state()
        finally:
            self._release_lock(lock_fd)

    def _acquire_lock(self) -> int:
        if _has_symlink(self._lock_path):
            raise PermissionError("SYMLINKED_LOCK_FORBIDDEN")
        flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        fd = os.open(str(self._lock_path), flags, 0o600)
        try:
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode):
                raise PermissionError("NON_REGULAR_LOCK_FORBIDDEN")
            if hasattr(os, "fchmod"):
                os.fchmod(fd, 0o600)
            _lock_fd(fd)
            return fd
        except Exception:
            os.close(fd)
            raise

    def _release_lock(self, fd: int) -> None:
        try:
            _unlock_fd(fd)
        finally:
            os.close(fd)

    def _load_state(self) -> None:
        if not os.path.lexists(self._manifest_path):
            return
        raw = _read_0600_nofollow(self._manifest_path, max_bytes=MAX_MANIFEST_BYTES)
        if raw is None:
            raise ManifestCorruptionError("MANIFEST_UNREADABLE_OR_UNSAFE")
        try:
            doc = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ManifestCorruptionError(f"MANIFEST_CORRUPT:{exc}") from exc
        if not isinstance(doc, dict) or doc.get("schema") != SCHEMA:
            raise ManifestCorruptionError("MANIFEST_BAD_SCHEMA")
        daily_bytes = doc.get("daily_written_bytes")
        daily_bucket = doc.get("daily_bucket")
        if not isinstance(daily_bucket, str) or not _is_nonbool_int(daily_bytes) or daily_bytes < 0:
            raise ManifestCorruptionError("MANIFEST_CORRUPT_TBW")
        slots = doc.get("slots")
        if not isinstance(slots, dict) or not all(isinstance(k, str) and isinstance(v, dict) for k, v in slots.items()):
            raise ManifestCorruptionError("MANIFEST_CORRUPT_SLOTS")
        today = _today_utc()
        if daily_bucket == today:
            self._daily_bucket = today
            self._daily_written_bytes = int(daily_bytes)
        else:
            self._daily_bucket = today
            self._daily_written_bytes = 0
        self._manifest = slots

    def _save_state(self) -> None:
        doc = {
            "schema": SCHEMA,
            "daily_bucket": self._daily_bucket,
            "daily_written_bytes": self._daily_written_bytes,
            "slots": self._manifest,
        }
        payload = json.dumps(doc, sort_keys=True, separators=(",", ":")).encode("utf-8")
        if len(payload) > MAX_MANIFEST_BYTES:
            raise ValueError("MANIFEST_SIZE_LIMIT_EXCEEDED")
        _write_0600_atomic(self._manifest_path, payload)

    @property
    def daily_written_mib(self) -> float:
        return self._daily_written_bytes / (1024 * 1024)

    def should_spill_for_media_stage(
        self,
        *,
        resident_llm_vram_mib: int,
        media_stage_vram_mib: int,
    ) -> bool:
        if (
            not _is_nonbool_int(resident_llm_vram_mib)
            or not _is_nonbool_int(media_stage_vram_mib)
            or resident_llm_vram_mib < 0
            or media_stage_vram_mib < 0
        ):
            raise ValueError("VRAM figures must be non-negative integers")
        return (resident_llm_vram_mib + media_stage_vram_mib) > self.policy.max_shared_vram_mib

    def spill_prefix_chain(
        self,
        *,
        slot_id: str,
        descriptor_sha256: str,
        token_ids: Sequence[int],
        chunk_payloads: Sequence[bytes],
        nvme_free_mib: int,
        bounce_ram_mib: int = 0,
        recurrent_sha256: str | None = None,
    ) -> dict[str, Any]:
        """Persist unchanged/new 256-token chunks to NVMe with CRAQ clean commit."""
        if _has_symlink(self.root):
            return {"ok": False, "reason": "SYMLINKED_STORE_ROOT_FORBIDDEN"}
        if not isinstance(slot_id, str) or not _SLOT_ID_RE.fullmatch(slot_id) or slot_id in (".", ".."):
            return {"ok": False, "reason": "INVALID_SLOT_ID"}
        if not _is_nonbool_int(nvme_free_mib) or nvme_free_mib < 0:
            raise ValueError("nvme_free_mib must be a non-negative integer")
        if not _is_nonbool_int(bounce_ram_mib) or bounce_ram_mib < 0:
            raise ValueError("bounce_ram_mib must be a non-negative integer")
        if not token_ids:
            return {"ok": False, "reason": "EMPTY_TOKEN_CHAIN"}
        if nvme_free_mib < self.policy.min_nvme_free_mib:
            return {"ok": False, "reason": "NVME_SCRATCH_RESERVE_BREACHED"}
        if bounce_ram_mib > self.policy.max_bounce_ram_mib:
            return {"ok": False, "reason": "BOUNCE_RAM_CAP_EXCEEDED"}

        chunks = [token_ids[i : i + CHUNK_TOKENS] for i in range(0, len(token_ids), CHUNK_TOKENS)]
        if len(chunks) != len(chunk_payloads):
            return {"ok": False, "reason": "CHUNK_COUNT_MISMATCH"}

        lock_fd = self._acquire_lock()
        try:
            self._load_state()
            total_new_bytes = 0
            frames: list[tuple[str, bytes]] = []
            for idx, (tok_chunk, payload) in enumerate(zip(chunks, chunk_payloads)):
                if not isinstance(payload, (bytes, bytearray)):
                    raise TypeError("payload must be bytes")
                payload_bytes = bytes(payload)
                rec = recurrent_sha256 if idx == len(chunks) - 1 else None
                if rec is not None and (not isinstance(rec, str) or not rec):
                    raise ValueError("recurrent_sha256 must be a non-empty string when set")
                key = compute_chunk_key(descriptor_sha256, tok_chunk)
                if not _HEX64_RE.fullmatch(key):
                    return {"ok": False, "reason": "INVALID_CHUNK_KEY"}
                chunk_path = self.root / f"{key}.3fsk"
                if _has_symlink(chunk_path):
                    return {"ok": False, "reason": "SYMLINKED_CHUNK_FORBIDDEN"}
                existing = _read_0600_nofollow(chunk_path)
                if existing is not None:
                    dec = decode_3fsk_chunk(existing, expected_chunk_key=key)
                    if dec["ok"]:
                        if (
                            dec["token_count"] == len(tok_chunk)
                            and dec["payload"] == payload_bytes
                            and dec["recurrent_sha256"] == rec
                        ):
                            frames.append((key, b""))
                            continue
                        return {"ok": False, "reason": "CHUNK_PAYLOAD_CONFLICT", "chunk_key": key}
                frame = encode_3fsk_chunk(
                    chunk_key=key,
                    token_count=len(tok_chunk),
                    payload=payload_bytes,
                    recurrent_sha256=rec,
                )
                total_new_bytes += len(frame)
                frames.append((key, frame))

            free_after = (nvme_free_mib * 1024 * 1024) - total_new_bytes
            if free_after < (self.policy.min_nvme_free_mib * 1024 * 1024):
                return {"ok": False, "reason": "NVME_SCRATCH_RESERVE_BREACHED"}

            cap_bytes = self.policy.daily_tbw_cap_mib * 1024 * 1024
            if self._daily_written_bytes + total_new_bytes > cap_bytes:
                return {"ok": False, "reason": "DAILY_TBW_CAP_EXCEEDED"}

            prev = self._manifest.get(slot_id)
            prev_ver = int(prev.get("clean_version", 0)) if prev else 0
            next_ver = prev_ver + 1
            # CRAQ phase 1: mark dirty while keeping the prior CLEAN version & descriptor intact
            self._manifest[slot_id] = {
                "descriptor_sha256": prev.get("descriptor_sha256", descriptor_sha256) if prev else descriptor_sha256,
                "pending_descriptor_sha256": descriptor_sha256,
                "state": "DIRTY",
                "pending_version": next_ver,
                "clean_version": prev_ver,
                "clean_keys": list(prev.get("clean_keys", [])) if prev else [],
            }
            self._save_state()

            written_chunks = 0
            written_bytes = 0
            keys: list[str] = []
            created_paths: list[Path] = []
            try:
                for key, frame in frames:
                    keys.append(key)
                    if frame:
                        cpath = self.root / f"{key}.3fsk"
                        existed = cpath.exists()
                        _write_0600_atomic(cpath, frame)
                        if not existed:
                            created_paths.append(cpath)
                        written_bytes += len(frame)
                        written_chunks += 1
            except Exception:
                for cp in created_paths:
                    try:
                        cp.unlink()
                    except OSError:
                        pass
                if prev is None:
                    self._manifest.pop(slot_id, None)
                else:
                    self._manifest[slot_id] = prev
                self._daily_written_bytes += written_bytes
                try:
                    self._save_state()
                except Exception:
                    pass
                raise

            # CRAQ phase 2: atomically promote to CLEAN
            self._daily_written_bytes += written_bytes
            self._manifest[slot_id] = {
                "descriptor_sha256": descriptor_sha256,
                "state": "CLEAN",
                "clean_version": next_ver,
                "clean_keys": keys,
            }
            self._save_state()
            return {
                "ok": True,
                "reason": "SPILLED",
                "slot_id": slot_id,
                "version": next_ver,
                "total_chunks": len(keys),
                "written_chunks": written_chunks,
                "reused_chunks": len(keys) - written_chunks,
                "written_bytes": written_bytes,
            }
        finally:
            self._release_lock(lock_fd)

    def restore_prefix_chain(
        self,
        *,
        slot_id: str,
        descriptor_sha256: str,
    ) -> dict[str, Any]:
        """Restore the latest CRAQ CLEAN version and verify CRC-32 + < 0.5s budget."""
        t0 = time.monotonic()
        if _has_symlink(self.root):
            return {"ok": False, "reason": "SYMLINKED_STORE_ROOT_FORBIDDEN"}
        if not isinstance(slot_id, str) or not _SLOT_ID_RE.fullmatch(slot_id) or slot_id in (".", ".."):
            return {"ok": False, "reason": "INVALID_SLOT_ID"}
        lock_fd = self._acquire_lock()
        try:
            self._load_state()
            entry = self._manifest.get(slot_id)
            if not entry:
                return {"ok": False, "reason": "SLOT_NOT_FOUND"}
            if entry.get("state") == "DIRTY" and not entry.get("clean_keys"):
                return {"ok": False, "reason": "CRAQ_DIRTY_UNAVAILABLE"}
            clean_ver = entry.get("clean_version")
            if not _is_nonbool_int(clean_ver) or clean_ver <= 0:
                return {"ok": False, "reason": "SLOT_NOT_FOUND"}
            if entry.get("descriptor_sha256") != descriptor_sha256:
                return {"ok": False, "reason": "DESCRIPTOR_MISMATCH"}
            restored: list[bytes] = []
            for key in entry["clean_keys"]:
                if not _HEX64_RE.fullmatch(key):
                    return {"ok": False, "reason": "INVALID_CHUNK_KEY", "chunk_key": key}
                raw = _read_0600_nofollow(self.root / f"{key}.3fsk")
                if raw is None:
                    return {"ok": False, "reason": "MISSING_OR_UNSAFE_CHUNK", "chunk_key": key}
                dec = decode_3fsk_chunk(raw, expected_chunk_key=key)
                if not dec["ok"]:
                    return {"ok": False, "reason": dec["reason"], "chunk_key": key}
                restored.append(dec["payload"])
            elapsed = time.monotonic() - t0
            if elapsed > self.policy.max_restore_seconds:
                return {"ok": False, "reason": "RESTORE_LATENCY_BUDGET_EXCEEDED", "elapsed_s": round(elapsed, 4)}
            return {
                "ok": True,
                "reason": "RESTORED",
                "slot_id": slot_id,
                "version": entry["clean_version"],
                "chunk_count": len(restored),
                "elapsed_s": round(elapsed, 4),
                "payloads": restored,
            }
        finally:
            self._release_lock(lock_fd)
