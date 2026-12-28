#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Direct Mobile-to-Studio AV Ingest & Continuity Camera Gate for ChaosCut (NKL-CUT-E1).

Validates:
- Direct LAN/USB ("On USB") phone-as-studio-camera (1080p/4K, 30/60/120 fps,
  H.264/HEVC via v4l2loopback or Windows FrameServer)
- Lossless 48 kHz PCM / libopus 1.6.1 voice-recorder & mirrorless internal-audio streams
- Hard rejection of WhatsApp/Telegram cloud-recompressed A-roll
- House loudness readiness (target LUFS, true-peak ceiling, alimiter level=0) read from house-standards.json
- Bounded ResumableTakeQueue (max_buffered_chunks <= 512) with SHA-256 per-chunk verification,
  resume across Wi-Fi -> USB handoff, and non-destructive conflict-copy preservation.

Pure stdlib, zero network imports, zero PII (CWE-798 clean).
Works identically on workstation GPU and Cloud-VM CPU failover runtimes.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import math
from pathlib import Path, PurePosixPath
import re
import sys
from typing import Mapping

_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)
import house_standards  # noqa: E402

ALLOWED_PATHS: frozenset[str] = frozenset({"usb", "lan"})
ALLOWED_RUNTIME_PROFILES: frozenset[str] = frozenset({"workstation_gpu", "cloud_vm_cpu"})
FORBIDDEN_CLOUD_SOURCES: frozenset[str] = frozenset(
    {"whatsapp", "telegram", "messenger", "instagram_dm", "cloud_recompressed"}
)
ALLOWED_RESOLUTIONS: frozenset[str] = frozenset({"1080p", "4k"})
ALLOWED_FPS: frozenset[int] = frozenset({30, 60, 120})
ALLOWED_VIDEO_CODECS: frozenset[str] = frozenset({"h264", "hevc"})
ALLOWED_VIRTUAL_CAM_BACKENDS: frozenset[str] = frozenset({"v4l2loopback", "frameserver"})
ALLOWED_AUDIO_CODECS: frozenset[str] = frozenset({"pcm_48khz", "libopus_1.6.1", "opus"})
MAX_BUFFERED_CHUNKS_HARD_CAP = 512
DEFAULT_CHUNK_SIZE_BYTES = 262_144  # 256 KiB
TARGET_LUFS = float(house_standards.get("loudness.integrated_lufs"))
TARGET_TRUE_PEAK_DBTP = float(house_standards.get("loudness.true_peak_max_dbtp"))
LOUDNESS_TOL_LU = float(house_standards.get("qa_thresholds.loudness_tol_lu"))
SHA256_HEX_RE = re.compile(r"\A[0-9a-fA-F]{64}\Z")
_UNSAFE_TAKE_ID_RE = re.compile(r"[\x00-\x1f\x7f<>:\"/\\|?*]|\.\.")
_UNSAFE_NAME_CHARS_RE = re.compile(r"[\x00-\x1f\x7f<>:\"/\\|?*]")
_WINDOWS_RESERVED_STEMS: frozenset[str] = frozenset(
    {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}
)


@dataclass(frozen=True)
class StudioSourceVerdict:
    ok: bool
    source_kind: str
    connection_path: str
    runtime_profile: str
    loudness_ready: bool
    violations: tuple[str, ...] = field(default_factory=tuple)


@dataclass(frozen=True)
class QueuedChunk:
    index: int
    sha256: str
    size_bytes: int
    path_used: str


def _is_finite_real(val: object) -> bool:
    if not isinstance(val, (int, float)) or isinstance(val, bool):
        return False
    try:
        return math.isfinite(float(val))
    except (OverflowError, TypeError, ValueError):
        return False


def _norm_str(val: object) -> str:
    return val.strip().lower() if isinstance(val, str) else ""


def format_conflict_copy_name(filename: str, device_label: str, timestamp_tag: str) -> str:
    """Return a deterministic non-destructive conflict-copy filename preserving presenter takes."""
    if not isinstance(filename, str) or "\x00" in filename:
        raise ValueError("INVALID_FILENAME")
    if not isinstance(device_label, str):
        raise ValueError("INVALID_DEVICE_LABEL")
    if not isinstance(timestamp_tag, str):
        raise ValueError("INVALID_TIMESTAMP_TAG")
    base = PurePosixPath(filename.replace("\\", "/")).name
    if base in ("", ".", ".."):
        base = "take"
    safe_device = re.sub(r"[^a-zA-Z0-9_-]", "-", device_label.strip())
    safe_device = re.sub(r"-{2,}", "-", safe_device).strip("-") or "device"
    safe_ts = re.sub(r"[^0-9TZ_-]", "", timestamp_tag.strip()) or "unknown-time"
    p = PurePosixPath(base)
    stem = _UNSAFE_NAME_CHARS_RE.sub("-", p.stem).strip(" .") or "take"
    if stem.split(".")[0].upper() in _WINDOWS_RESERVED_STEMS:
        stem = f"take-{stem}"
    suffix = _UNSAFE_NAME_CHARS_RE.sub("", p.suffix).rstrip(" .")
    return f"{stem}.conflict-{safe_device}-{safe_ts}{suffix}"


def audit_mobile_studio_source(
    source_kind: str,
    connection_path: str,
    origin_app: str = "direct_camera",
    resolution: str = "1080p",
    fps: int = 30,
    video_codec: str = "h264",
    virtual_cam_backend: str = "v4l2loopback",
    audio_codec: str = "pcm_48khz",
    sample_rate_hz: int = 48_000,
    measured_lufs: float = TARGET_LUFS,
    measured_true_peak_dbtp: float = TARGET_TRUE_PEAK_DBTP,
    alimiter_level_disabled: bool = True,
    runtime_profile: str = "workstation_gpu",
) -> StudioSourceVerdict:
    """Audit a mobile camera, voice-recorder, or mirrorless internal-audio ingest source."""
    violations: list[str] = []
    norm_source = _norm_str(source_kind)
    norm_path = _norm_str(connection_path)
    norm_origin = _norm_str(origin_app)
    norm_res = _norm_str(resolution)
    norm_vcodec = _norm_str(video_codec)
    norm_backend = _norm_str(virtual_cam_backend)
    norm_acodec = _norm_str(audio_codec)
    norm_profile = _norm_str(runtime_profile)

    if norm_profile not in ALLOWED_RUNTIME_PROFILES:
        violations.append("UNKNOWN_RUNTIME_PROFILE")

    if norm_origin in FORBIDDEN_CLOUD_SOURCES:
        violations.append("CLOUD_RECOMPRESSED_AROLL_REJECTED")

    if norm_path not in ALLOWED_PATHS:
        violations.append("DIRECT_LAN_OR_USB_REQUIRED")

    if norm_source in {"camera", "continuity_camera"}:
        if norm_res not in ALLOWED_RESOLUTIONS:
            violations.append("UNSUPPORTED_RESOLUTION")
        if isinstance(fps, bool) or not isinstance(fps, int) or fps not in ALLOWED_FPS:
            violations.append("UNSUPPORTED_FPS")
        if norm_vcodec not in ALLOWED_VIDEO_CODECS:
            violations.append("UNSUPPORTED_VIDEO_CODEC")
        if norm_backend not in ALLOWED_VIRTUAL_CAM_BACKENDS:
            violations.append("UNSUPPORTED_VIRTUAL_CAM_BACKEND")
    elif norm_source in {"voice_recorder", "mirrorless_internal_audio"}:
        if norm_acodec not in ALLOWED_AUDIO_CODECS:
            violations.append("LOSSLESS_AUDIO_CODEC_REQUIRED")
        if isinstance(sample_rate_hz, bool) or not isinstance(sample_rate_hz, int) or sample_rate_hz != 48_000:
            violations.append("AUDIO_SAMPLE_RATE_MUST_BE_48KHZ")
    else:
        violations.append("UNKNOWN_STUDIO_SOURCE_KIND")

    lufs_ok = _is_finite_real(measured_lufs) and abs(float(measured_lufs) - TARGET_LUFS) <= LOUDNESS_TOL_LU
    tp_ok = _is_finite_real(measured_true_peak_dbtp) and float(measured_true_peak_dbtp) <= TARGET_TRUE_PEAK_DBTP
    lim_ok = alimiter_level_disabled is True
    loudness_ok = lufs_ok and tp_ok and lim_ok
    if not lufs_ok:
        violations.append("LOUDNESS_OUT_OF_TARGET_LUFS")
    if not tp_ok:
        violations.append("TRUE_PEAK_EXCEEDS_MINUS_1_5_DBTP")
    if not lim_ok:
        violations.append("ALIMITER_LEVEL_ZERO_REQUIRED")

    return StudioSourceVerdict(
        ok=len(violations) == 0,
        source_kind=norm_source,
        connection_path=norm_path,
        runtime_profile=norm_profile,
        loudness_ready=loudness_ok,
        violations=tuple(violations),
    )


class ResumableTakeQueue:
    """Bounded chunk-window queue with SHA-256 verification and resume across Wi-Fi->USB handoff."""

    def __init__(
        self,
        take_id: str,
        total_chunks: int,
        max_buffered_chunks: int = MAX_BUFFERED_CHUNKS_HARD_CAP,
    ) -> None:
        clean_id = take_id.strip() if isinstance(take_id, str) else ""
        if (
            not clean_id
            or clean_id == "."
            or _UNSAFE_TAKE_ID_RE.search(clean_id)
            or clean_id.split(".")[0].upper() in _WINDOWS_RESERVED_STEMS
        ):
            raise ValueError("take_id must be non-empty and free of path traversal or reserved names")
        if isinstance(total_chunks, bool) or not isinstance(total_chunks, int) or total_chunks <= 0:
            raise ValueError("total_chunks must be a positive int")
        if (
            isinstance(max_buffered_chunks, bool)
            or not isinstance(max_buffered_chunks, int)
            or max_buffered_chunks <= 0
            or max_buffered_chunks > MAX_BUFFERED_CHUNKS_HARD_CAP
        ):
            raise ValueError(
                f"max_buffered_chunks must be in 1..{MAX_BUFFERED_CHUNKS_HARD_CAP}"
            )
        self.take_id = clean_id
        self.total_chunks = total_chunks
        self.max_buffered_chunks = max_buffered_chunks
        self._committed: dict[int, QueuedChunk] = {}
        self._in_flight: dict[int, QueuedChunk] = {}
        self._conflict_copies: list[str] = []

    @property
    def buffered_count(self) -> int:
        return len(self._in_flight)

    @property
    def committed_count(self) -> int:
        return len(self._committed)

    def _record_conflict(self, index: int, path_used: str, actual_sha256: str) -> None:
        base_name = format_conflict_copy_name(f"{self.take_id}.chunk{index}", path_used, "0")
        p = PurePosixPath(base_name)
        candidate = f"{p.stem[:-2]}-{actual_sha256[:12]}{p.suffix}"
        if candidate in self._conflict_copies:
            seq = 2
            base = candidate
            while f"{base}-{seq}" in self._conflict_copies:
                seq += 1
            candidate = f"{base}-{seq}"
        self._conflict_copies.append(candidate)

    def enqueue_chunk(
        self,
        index: int,
        payload: bytes,
        expected_sha256: str,
        path_used: str = "lan",
    ) -> tuple[bool, str]:
        """Buffer a chunk after SHA-256 check while enforcing max_buffered_chunks <= 512."""
        if isinstance(index, bool) or not isinstance(index, int) or index < 0 or index >= self.total_chunks:
            return False, "CHUNK_INDEX_OUT_OF_RANGE"
        norm_path = _norm_str(path_used)
        if norm_path not in ALLOWED_PATHS:
            return False, "DIRECT_LAN_OR_USB_REQUIRED"
        if not isinstance(payload, (bytes, bytearray, memoryview)):
            return False, "INVALID_PAYLOAD_TYPE"
        if not isinstance(expected_sha256, str) or not SHA256_HEX_RE.fullmatch(expected_sha256):
            return False, "INVALID_SHA256"

        hash_input = (
            payload.tobytes()
            if isinstance(payload, memoryview) and not payload.c_contiguous
            else payload
        )
        actual = hashlib.sha256(hash_input).hexdigest()
        if actual != expected_sha256.lower():
            return False, "CHUNK_SHA256_MISMATCH"

        if index in self._committed:
            if self._committed[index].sha256 == actual:
                return True, "ALREADY_COMMITTED"
            self._record_conflict(index, norm_path, actual)
            return False, "CHUNK_DIGEST_CONFLICT_PRESERVED"

        if index in self._in_flight:
            if self._in_flight[index].sha256 == actual:
                return True, "ALREADY_BUFFERED"
            self._record_conflict(index, norm_path, actual)
            return False, "CHUNK_DIGEST_CONFLICT_PRESERVED"

        if len(self._in_flight) >= self.max_buffered_chunks:
            return False, "CHUNK_WINDOW_FULL"

        self._in_flight[index] = QueuedChunk(
            index=index,
            sha256=actual,
            size_bytes=payload.nbytes if isinstance(payload, memoryview) else len(payload),
            path_used=norm_path,
        )
        return True, "BUFFERED"

    def flush_committed(self) -> int:
        """Promote in-flight verified chunks to committed state and free window slots."""
        moved = 0
        for idx in sorted(list(self._in_flight.keys())):
            self._committed[idx] = self._in_flight.pop(idx)
            moved += 1
        return moved

    def missing_chunk_indices(self, resume_path: str = "usb") -> list[int]:
        """Return ordered missing chunk indices for SHA-256 resume after path handoff."""
        norm_resume = _norm_str(resume_path)
        if norm_resume not in ALLOWED_PATHS:
            raise ValueError("DIRECT_LAN_OR_USB_REQUIRED")
        return [
            idx
            for idx in range(self.total_chunks)
            if idx not in self._committed and idx not in self._in_flight
        ]

    def summary(self) -> Mapping[str, object]:
        return {
            "take_id": self.take_id,
            "total_chunks": self.total_chunks,
            "committed_chunks": len(self._committed),
            "in_flight_chunks": len(self._in_flight),
            "max_buffered_chunks": self.max_buffered_chunks,
            "complete": len(self._committed) == self.total_chunks,
            "conflict_copies": tuple(self._conflict_copies),
        }
