# SPDX-License-Identifier: Apache-2.0
"""Clean-room 4-tier perceptual sync SFX engine, 2-tier catalog & envelope QA.

Pure Python stdlib (no numpy/scipy required). Complements ``earshot-sfx``,
``retro-sfx-synth``, and ``motion-sfx-transitions`` without bundling WAV
binaries in git (on-demand CC0-1.0 asset pack via SHA-256 verification).
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import io
import json
import math
import os
from pathlib import Path
import re
import stat
import struct
from typing import Any, Mapping, Sequence
import wave

WYZOWL_SFX_KIT_TAG = "v1.0.0"
WYZOWL_SFX_KIT_COMMIT = "71815349a59fd9aa157fd61fedb2ae8482c96f39"
WYZOWL_SFX_KIT_SPDX = "CC0-1.0"
WYZOWL_SFX_KIT_COUNT = 320
VALID_MEETS = frozenset({"instant", "action-start", "move-peak", "arrival", "release"})

_MAX_JSON_BYTES = 16 * 1024 * 1024
_MAX_WAV_BYTES = 128 * 1024 * 1024
_HASH_CHUNK_BYTES = 65536
_SHA256_HEX_RE = re.compile(r"[0-9a-fA-F]{64}")


def _has_ctrl_chars(value: str) -> bool:
    return any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in value)


def _as_finite_float(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite real number, got {type(value).__name__}")
    out = float(value)
    if not math.isfinite(out):
        raise ValueError(f"{name} must be finite, got {value!r}")
    return out


def _as_int(value: Any, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer, got {type(value).__name__}")
    return value


def _read_regular_bytes(path: Path, *, max_bytes: int, label: str) -> bytes:
    """Safely read a regular non-symlink file with non-blocking lstat, O_NOFOLLOW, and size cap."""
    p = Path(path)
    st = os.lstat(p)
    if stat.S_ISLNK(st.st_mode):
        raise ValueError(f"Refusing symlink for {label}: {p}")
    if not stat.S_ISREG(st.st_mode):
        raise ValueError(f"Refusing non-regular file (FIFO/device/dir) for {label}: {p}")
    if st.st_size > max_bytes:
        raise ValueError(f"{label} exceeds {max_bytes} byte limit ({st.st_size} bytes): {p}")

    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    fd = os.open(p, flags)
    try:
        fst = os.fstat(fd)
        if not stat.S_ISREG(fst.st_mode):
            raise ValueError(f"Refusing non-regular file descriptor for {label}: {p}")
        if fst.st_size > max_bytes:
            raise ValueError(f"{label} exceeds {max_bytes} byte limit ({fst.st_size} bytes): {p}")
        chunks: list[bytes] = []
        total = 0
        with os.fdopen(fd, "rb") as fh:
            fd = -1
            while True:
                buf = fh.read(_HASH_CHUNK_BYTES)
                if not buf:
                    break
                total += len(buf)
                if total > max_bytes:
                    raise ValueError(f"{label} exceeded {max_bytes} byte limit while reading: {p}")
                chunks.append(buf)
        return b"".join(chunks)
    finally:
        if fd >= 0:
            os.close(fd)


def _decode_pcm(raw: bytes, sw: int) -> list[float]:
    if sw == 2:
        n = len(raw) // 2
        return [v / 32768.0 for v in struct.unpack(f"<{n}h", raw[: n * 2])] if n else []
    if sw == 3:
        out: list[float] = []
        for i in range(0, len(raw) - 2, 3):
            v = raw[i] | (raw[i + 1] << 8) | (raw[i + 2] << 16)
            out.append((v - 0x1000000 if v & 0x800000 else v) / 8388608.0)
        return out
    raise ValueError(f"Unsupported PCM sample width: {sw}")


def _read_wav_mono_and_stereo(wav_path: Path) -> tuple[int, list[float], list[float], list[float]]:
    data = _read_regular_bytes(Path(wav_path), max_bytes=_MAX_WAV_BYTES, label="WAV")
    with wave.open(io.BytesIO(data), "rb") as wf:
        sr, nch, sw, nframes = wf.getframerate(), wf.getnchannels(), wf.getsampwidth(), wf.getnframes()
        if sr <= 0 or nch < 1 or nframes < 0:
            raise ValueError(f"Invalid WAV header: sr={sr}, nch={nch}, nframes={nframes}")
        if sw not in (2, 3):
            raise ValueError(f"Unsupported PCM sample width: {sw}")
        if nframes * nch * sw > _MAX_WAV_BYTES:
            raise ValueError(f"WAV decoded PCM payload exceeds {_MAX_WAV_BYTES} byte limit")
        raw = wf.readframes(nframes)
    samples = _decode_pcm(raw, sw)
    if nch == 1:
        return sr, samples, samples, samples
    left, right = samples[0::nch], samples[1::nch]
    m = min(len(left), len(right))
    left, right = left[:m], right[:m]
    mono = [(l + r) * 0.5 for l, r in zip(left, right)]
    return sr, mono, left, right


def _rms_envelope(samples: list[float], sr: int, hop_ms: float = 5.0) -> tuple[list[float], float]:
    hop_val = _as_finite_float(hop_ms, "hop_ms")
    if hop_val <= 0.0:
        raise ValueError(f"hop_ms must be positive, got {hop_val}")
    hop = max(1, int(sr * hop_val / 1000.0))
    env = [
        math.sqrt(sum(x * x for x in samples[i : i + hop]) / max(1, len(samples[i : i + hop])))
        for i in range(0, len(samples), hop)
    ]
    return env, hop / sr


def analyze_wav_envelope_and_sync(wav_path: Path, *, hop_ms: float = 5.0) -> dict[str, Any]:
    """Compute 5-point envelope, loudness/peak, stereo correlation, and inferred sync."""
    hop_val = _as_finite_float(hop_ms, "hop_ms")
    if hop_val <= 0.0:
        raise ValueError(f"hop_ms must be positive, got {hop_val}")
    sr, mono, left, right = _read_wav_mono_and_stereo(wav_path)
    dur = len(mono) / sr if sr > 0 else 0.0
    env, hop_s = _rms_envelope(mono, sr, hop_ms=hop_val)
    peak_amp = max((abs(x) for x in mono), default=0.0)
    peak_dbfs = 20.0 * math.log10(peak_amp) if peak_amp > 1e-12 else -120.0

    # 150ms max sliding RMS (K-weighted LUFS proxy without external deps)
    win = max(1, int(round(0.150 / hop_s)))
    max_sq = 0.0
    for i in range(max(1, len(env) - win + 1)):
        chunk = env[i : i + win]
        if not chunk:
            continue
        sq = sum(e * e for e in chunk) / len(chunk)
        if sq > max_sq:
            max_sq = sq
    short_150ms_lufs = (10.0 * math.log10(max_sq) - 0.691) if max_sq > 1e-24 else -120.0

    # Stereo correlation & mono fold-down delta dB
    denom = math.sqrt(sum(x * x for x in left) * sum(y * y for y in right))
    stereo_corr = (sum(x * y for x, y in zip(left, right)) / denom) if denom > 1e-18 else 1.0
    st_rms = math.sqrt(0.5 * (sum(x * x for x in left) + sum(y * y for y in right)) / max(1, len(left)))
    mo_rms = math.sqrt(sum(m * m for m in mono) / max(1, len(mono)))
    mono_delta_db = 20.0 * math.log10((mo_rms + 1e-12) / (st_rms + 1e-12))

    # 5-point acoustic envelope
    max_env = max(env, default=0.0)
    aud_thr, ons_thr = max_env * 0.02, max_env * 0.15
    peak_idx = env.index(max_env) if env else 0
    a_start_idx = next((i for i, v in enumerate(env) if v >= aud_thr), 0)
    onset_idx = next((i for i, v in enumerate(env) if v >= ons_thr), a_start_idx)
    body_end_idx = next((i for i in range(len(env) - 1, -1, -1) if env[i] >= ons_thr), peak_idx)
    a_end_idx = next((i for i in range(len(env) - 1, -1, -1) if env[i] >= aud_thr), body_end_idx)

    a_start = round(a_start_idx * hop_s, 4)
    onset = round(max(a_start, onset_idx * hop_s), 4)
    peak_t = round(max(onset, peak_idx * hop_s), 4)
    body_end = round(max(peak_t, body_end_idx * hop_s), 4)
    a_end = round(min(dur, max(body_end, a_end_idx * hop_s)), 4)

    # Infer perceptual sync: instant transient if peak-onset <= 30 ms, else swell move-peak
    if (peak_t - onset) <= 0.030:
        sync_at, meets = onset, "instant"
    else:
        sync_at, meets = peak_t, "move-peak"

    return {
        "duration_s": round(dur, 4),
        "sample_rate": sr,
        "timing": {
            "audible_start": a_start,
            "onset": onset,
            "peak": peak_t,
            "body_end": body_end,
            "audible_end": a_end,
        },
        "sync": {"at": sync_at, "meets": meets},
        "peak_dbfs": round(peak_dbfs, 3),
        "short_150ms_max_lufs": round(short_150ms_lufs, 2),
        "stereo_correlation": round(stereo_corr, 4),
        "mono_fold_delta_db": round(mono_delta_db, 3),
    }


@dataclass(frozen=True)
class SfxCatalogIndex:
    """Two-tier progressive catalog loader (summary index -> on-demand ID lookup)."""

    _entries: dict[str, dict[str, Any]]

    @classmethod
    def from_json(cls, path: Path) -> "SfxCatalogIndex":
        raw_bytes = _read_regular_bytes(Path(path), max_bytes=_MAX_JSON_BYTES, label="SFX catalog JSON")
        raw = json.loads(raw_bytes.decode("utf-8"))
        items = raw.get("sounds", raw) if isinstance(raw, dict) else raw
        if not isinstance(items, list):
            raise ValueError("SFX catalog JSON must contain a list of sound objects")
        entries = {str(it["id"]): it for it in items if isinstance(it, dict) and "id" in it}
        return cls(_entries=entries)

    def query(self, category: str | None = None, *, limit: int = 10) -> list[dict[str, Any]]:
        """Return compact tier-1 rows without dumping full per-sound metadata."""
        lim = _as_int(limit, "limit")
        if lim < 0:
            raise ValueError(f"limit must be non-negative, got {lim}")
        if lim == 0:
            return []
        cat_norm = category.lower() if isinstance(category, str) else None
        out: list[dict[str, Any]] = []
        for sfx_id, it in self._entries.items():
            if cat_norm and str(it.get("category", "")).lower() != cat_norm:
                continue
            sync = it.get("sync") or {}
            out.append(
                {
                    "id": sfx_id,
                    "category": it.get("category", ""),
                    "duration_s": it.get("duration_s", 0.0),
                    "tuning": it.get("tuning", "untuned"),
                    "sync_at": sync.get("at", 0.0),
                    "meets": sync.get("meets", "instant"),
                }
            )
            if len(out) >= lim:
                break
        return out

    def get(self, sfx_id: str) -> dict[str, Any]:
        """Return full tier-2 metadata for one SFX ID."""
        return self._entries[sfx_id]


def build_sfx_adapt_filter_args(
    *,
    sample_rate: int,
    playback_rate: float = 1.0,
    tuning: str = "untuned",
    transpose_semitones: float = 0.0,
    adapt_rate_bounds: tuple[float, float] = (0.75, 1.35),
    under_voiceover_db: float = 0.0,
    sub_bass_db: float = -30.0,
) -> list[str]:
    """Build shell-free FFmpeg ``-af`` filter chain for rate/key adaptation & VO ducking."""
    sr = _as_int(sample_rate, "sample_rate")
    if sr <= 0:
        raise ValueError(f"sample_rate must be positive, got {sr}")
    rate = _as_finite_float(playback_rate, "playback_rate")
    if rate <= 0.0:
        raise ValueError(f"playback_rate must be positive, got {rate}")
    semi = _as_finite_float(transpose_semitones, "transpose_semitones")
    if not (-48.0 <= semi <= 48.0):
        raise ValueError(f"transpose_semitones must lie in [-48.0, 48.0], got {semi}")
    if not isinstance(adapt_rate_bounds, (tuple, list)) or len(adapt_rate_bounds) != 2:
        raise ValueError("adapt_rate_bounds must be a 2-element (lo, hi) tuple")
    lo = _as_finite_float(adapt_rate_bounds[0], "adapt_rate_bounds[0]")
    hi = _as_finite_float(adapt_rate_bounds[1], "adapt_rate_bounds[1]")
    if lo <= 0.0 or lo > hi:
        raise ValueError(f"Invalid adapt_rate_bounds: {(lo, hi)!r}")
    vo_db = _as_finite_float(under_voiceover_db, "under_voiceover_db")
    sb_db = _as_finite_float(sub_bass_db, "sub_bass_db")
    if not isinstance(tuning, str) or _has_ctrl_chars(tuning):
        raise ValueError("tuning must be a clean string")

    if not (lo - 1e-4 <= rate <= hi + 1e-4):
        raise ValueError(f"playback_rate {rate} outside adapt.rate [{lo}, {hi}]")

    filters: list[str] = []
    is_untuned = (tuning or "untuned").strip().lower() == "untuned"
    if is_untuned:
        if abs(rate - 1.0) > 1e-3:
            new_sr = max(1, int(round(sr * rate)))
            filters.append(f"asetrate={new_sr},aresample={sr}")
    else:
        if abs(semi) > 1e-3:
            pitch_ratio = 2.0 ** (semi / 12.0)
            new_sr = max(1, int(round(sr * pitch_ratio)))
            comp_tempo = max(0.5, min(2.0, rate / pitch_ratio))
            filters.append(f"asetrate={new_sr},aresample={sr},atempo={comp_tempo:.5f}")
        elif abs(rate - 1.0) > 1e-3:
            # Pitch-preserving tempo stretch
            clamped = max(0.5, min(2.0, rate))
            filters.append(f"atempo={clamped:.5f}")
    if vo_db < -0.1:
        filters.append(f"volume={vo_db:.2f}dB")
    if vo_db < -0.1 and sb_db > -18.0:
        filters.append("lowshelf=f=110:g=-4.5:w=0.7")
    return ["-af", ",".join(filters)] if filters else []


def plan_sfx_cue(
    meta: Mapping[str, Any],
    *,
    visual_s: float,
    playback_rate: float = 1.0,
    first_transient_s: float = 0.0,
    speech_segments: Sequence[tuple[float, float]] | None = None,
    target_duck_db: float = -5.0,
) -> dict[str, Any]:
    """Schedule a cue with rate-compensated sync placement, parts expansion & VO duck."""
    vis = _as_finite_float(visual_s, "visual_s")
    rate = _as_finite_float(playback_rate, "playback_rate")
    if rate <= 0.0:
        raise ValueError(f"playback_rate must be positive, got {rate}")
    first_tr = _as_finite_float(first_transient_s, "first_transient_s")
    duck_target = _as_finite_float(target_duck_db, "target_duck_db")

    sync = meta.get("sync") or {"at": 0.0, "meets": "instant"}
    sync_at = _as_finite_float(sync["at"], "sync.at")
    if sync_at < 0.0:
        raise ValueError(f"sync.at must be non-negative, got {sync_at}")
    meets = str(sync.get("meets", "instant"))
    if meets not in VALID_MEETS:
        raise ValueError(f"Invalid sync.meets '{meets}'")

    start_s = vis - (sync_at / rate) + first_tr
    t = meta.get("timing") or {"onset": 0.0, "body_end": meta.get("duration_s", 0.0)}
    onset_s = _as_finite_float(t["onset"], "timing.onset")
    body_end_s = _as_finite_float(t["body_end"], "timing.body_end")
    body_0 = start_s + onset_s / rate
    body_1 = start_s + body_end_s / rate

    overlaps = False
    if speech_segments:
        for idx, seg in enumerate(speech_segments):
            s0 = _as_finite_float(seg[0], f"speech_segments[{idx}][0]")
            s1 = _as_finite_float(seg[1], f"speech_segments[{idx}][1]")
            if s1 < s0:
                raise ValueError(f"Invalid speech segment at index {idx}: {(s0, s1)!r}")
            if max(body_0, s0) < min(body_1, s1):
                overlaps = True
                break

    duck_db = duck_target if overlaps else 0.0
    sub_db = _as_finite_float(meta.get("sub_bass_db", -30.0), "sub_bass_db")
    parts_abs = [
        round(start_s + _as_finite_float(p["at"], f"parts[{idx}].at") / rate, 4)
        for idx, p in enumerate(meta.get("parts") or ())
    ]
    return {
        "id": meta.get("id", ""),
        "start_s": round(start_s, 4),
        "sync_land_s": round(start_s + sync_at / rate, 4),
        "overlaps_speech": overlaps,
        "under_voiceover_db": duck_db,
        "sub_bass_shelf_hz": 110 if (overlaps and sub_db > -18.0) else None,
        "parts_abs_s": parts_abs,
    }


def verify_rendered_cue_sync(
    rendered_wav: Path,
    reference_wav: Path,
    expected_start_s: float,
    *,
    tolerance_ms: float = 25.0,
    hop_ms: float = 5.0,
) -> dict[str, Any]:
    """Verify cue placement via normalized envelope cross-correlation (handles quiet swells)."""
    exp_s = _as_finite_float(expected_start_s, "expected_start_s")
    tol_ms = _as_finite_float(tolerance_ms, "tolerance_ms")
    hop_val = _as_finite_float(hop_ms, "hop_ms")
    if tol_ms < 0.0:
        raise ValueError(f"tolerance_ms must be non-negative, got {tol_ms}")
    if hop_val <= 0.0:
        raise ValueError(f"hop_ms must be positive, got {hop_val}")

    sr_r, mono_r, _, _ = _read_wav_mono_and_stereo(rendered_wav)
    sr_s, mono_s, _, _ = _read_wav_mono_and_stereo(reference_wav)
    if sr_r != sr_s:
        raise ValueError(f"Sample rate mismatch: rendered={sr_r}, reference={sr_s}")
    env_r, hop_s = _rms_envelope(mono_r, sr_r, hop_ms=hop_val)
    env_s, _ = _rms_envelope(mono_s, sr_s, hop_ms=hop_val)
    n_r, n_s = len(env_r), len(env_s)
    if n_s == 0 or n_r < n_s:
        return {"ok": False, "reason": "rendered shorter than reference", "error_ms": None, "corr": 0.0}
    norm_s = math.sqrt(sum(v * v for v in env_s))
    if norm_s < 1e-12:
        return {"ok": False, "reason": "silent reference", "error_ms": None, "corr": 0.0}
    best_i, best_corr = 0, -1.0
    for i in range(0, n_r - n_s + 1):
        seg = env_r[i : i + n_s]
        norm_seg = math.sqrt(sum(v * v for v in seg))
        if norm_seg < 1e-12:
            continue
        corr = sum(a * b for a, b in zip(seg, env_s)) / (norm_seg * norm_s)
        if corr > best_corr:
            best_corr, best_i = corr, i
    detected_s = best_i * hop_s
    err_ms = (detected_s - exp_s) * 1000.0
    return {
        "ok": best_corr >= 0.70 and abs(err_ms) <= tol_ms,
        "detected_start_s": round(detected_s, 4),
        "expected_start_s": round(exp_s, 4),
        "error_ms": round(err_ms, 2),
        "corr": round(best_corr, 4),
    }


def _stream_regular_sha256(path: Path, *, max_bytes: int) -> str:
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    fd = os.open(path, flags)
    try:
        fst = os.fstat(fd)
        if not stat.S_ISREG(fst.st_mode):
            raise ValueError(f"non-regular file descriptor: {path}")
        if fst.st_size > max_bytes:
            raise ValueError(f"file exceeds {max_bytes} byte limit: {path}")
        hasher = hashlib.sha256()
        total = 0
        with os.fdopen(fd, "rb") as fh:
            fd = -1
            while True:
                buf = fh.read(_HASH_CHUNK_BYTES)
                if not buf:
                    break
                total += len(buf)
                if total > max_bytes:
                    raise ValueError(f"file exceeded {max_bytes} byte limit while hashing: {path}")
                hasher.update(buf)
        return hasher.hexdigest()
    finally:
        if fd >= 0:
            os.close(fd)


def verify_pack_manifest_sha256(pack_dir: Path, expected_sha256: Mapping[str, str]) -> list[str]:
    """Return error list for any missing, escaping, symlinked, non-regular, or SHA-256-mismatched CC0 pack WAV."""
    base = Path(pack_dir)
    if not base.is_dir():
        return [f"invalid pack_dir: {base}"]
    pack_root = base.resolve()
    errors: list[str] = []

    for rel, digest in expected_sha256.items():
        if not isinstance(rel, str) or not rel or _has_ctrl_chars(rel) or "\\" in rel:
            errors.append(f"unsafe path: {rel!r}")
            continue
        rel_p = Path(rel)
        if rel_p.is_absolute() or not rel_p.parts or any(part in ("", ".", "..") for part in rel_p.parts):
            errors.append(f"unsafe path: {rel}")
            continue
        if not isinstance(digest, str) or not _SHA256_HEX_RE.fullmatch(digest):
            errors.append(f"invalid sha256 digest: {rel}")
            continue

        cur = base
        failed = False
        for idx, part in enumerate(rel_p.parts):
            cur = cur / part
            try:
                st = os.lstat(cur)
            except FileNotFoundError:
                errors.append(f"missing: {rel}")
                failed = True
                break
            except OSError as exc:
                errors.append(f"unreadable: {rel} ({exc})")
                failed = True
                break
            if stat.S_ISLNK(st.st_mode):
                errors.append(f"symlink refused: {rel}")
                failed = True
                break
            is_last = idx == len(rel_p.parts) - 1
            if is_last:
                if not stat.S_ISREG(st.st_mode):
                    errors.append(f"non-regular file refused: {rel}")
                    failed = True
                    break
                if st.st_size > _MAX_WAV_BYTES:
                    errors.append(f"oversized file refused: {rel}")
                    failed = True
                    break
        if failed:
            continue

        try:
            cur.resolve().relative_to(pack_root)
        except (OSError, ValueError):
            errors.append(f"path escapes pack_dir: {rel}")
            continue

        try:
            got = _stream_regular_sha256(cur, max_bytes=_MAX_WAV_BYTES)
        except (OSError, ValueError) as exc:
            errors.append(f"unreadable: {rel} ({exc})")
            continue
        if got.lower() != digest.lower():
            errors.append(f"sha256 mismatch: {rel} (expected {digest}, got {got})")
    return errors
