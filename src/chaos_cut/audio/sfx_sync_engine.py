# SPDX-License-Identifier: Apache-2.0
"""Clean-room 4-tier perceptual sync SFX engine, 2-tier catalog & envelope QA.

Pure Python stdlib (no numpy/scipy required). Complements ``earshot-sfx``,
``retro-sfx-synth``, and ``motion-sfx-transitions`` without bundling WAV
binaries in git (on-demand CC0-1.0 asset pack via SHA-256 verification).
"""
from __future__ import annotations

from dataclasses import dataclass
import errno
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
PERMISSIVE_SPDX_ALLOWLIST = frozenset({"CC0-1.0", "MIT", "Apache-2.0", "Unlicense", "0BSD"})
_PERMISSIVE_SPDX_LOWER = frozenset(s.lower() for s in PERMISSIVE_SPDX_ALLOWLIST)

_MAX_JSON_BYTES = 16 * 1024 * 1024
_MAX_WAV_BYTES = 128 * 1024 * 1024
_HASH_CHUNK_BYTES = 65536
_MIN_HOP_MS = 0.5
_MAX_SAMPLE_RATE = 768_000
_MIN_ADAPT_RATE = 0.0625
_MAX_ADAPT_RATE = 16.0
_MIN_DB = -120.0
_MAX_DB = 24.0
_SHA256_HEX_RE = re.compile(r"[0-9a-fA-F]{64}")


def _has_ctrl_chars(value: str) -> bool:
    return any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in value)


def _as_finite_float(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite real number, got {type(value).__name__}")
    try:
        out = float(value)
    except OverflowError as exc:
        raise ValueError(f"{name} overflows float: {value!r}") from exc
    if not math.isfinite(out):
        raise ValueError(f"{name} must be finite, got {value!r}")
    return out


def _as_int(value: Any, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer, got {type(value).__name__}")
    return value


def _validate_safe_rel_path(rel: Any) -> list[str] | None:
    """Validate a clean POSIX relative path; return path segments or None if unsafe."""
    if not isinstance(rel, str) or not rel or _has_ctrl_chars(rel) or "\\" in rel:
        return None
    if rel.startswith("/") or rel.endswith("/"):
        return None
    segments = rel.split("/")
    if not segments or any(seg in ("", ".", "..") or ":" in seg for seg in segments):
        return None
    rel_p = Path(rel)
    if rel_p.is_absolute() or bool(rel_p.drive):
        return None
    return segments


def _read_regular_bytes(path: Path, *, max_bytes: int, label: str) -> bytes:
    """Safely read a regular non-symlink file with non-blocking lstat, O_NOFOLLOW|O_NONBLOCK, and size cap."""
    p = Path(path)
    st = os.lstat(p)
    if stat.S_ISLNK(st.st_mode):
        raise ValueError(f"Refusing symlink for {label}: {p}")
    if not stat.S_ISREG(st.st_mode):
        raise ValueError(f"Refusing non-regular file (FIFO/device/dir) for {label}: {p}")
    if st.st_size > max_bytes:
        raise ValueError(f"{label} exceeds {max_bytes} byte limit ({st.st_size} bytes): {p}")

    flags = (
        os.O_RDONLY
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
        | getattr(os, "O_BINARY", 0)
    )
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
    if sw not in (2, 3):
        raise ValueError(f"Unsupported PCM sample width: {sw}")
    if len(raw) % sw != 0:
        raise ValueError(f"Truncated PCM payload: {len(raw)} bytes not divisible by sample width {sw}")
    if sw == 2:
        n = len(raw) // 2
        return [v / 32768.0 for v in struct.unpack(f"<{n}h", raw)] if n else []
    out: list[float] = []
    for i in range(0, len(raw), 3):
        v = raw[i] | (raw[i + 1] << 8) | (raw[i + 2] << 16)
        out.append((v - 0x1000000 if v & 0x800000 else v) / 8388608.0)
    return out


def _read_wav_mono_and_stereo(wav_path: Path) -> tuple[int, list[float], list[float], list[float]]:
    data = _read_regular_bytes(Path(wav_path), max_bytes=_MAX_WAV_BYTES, label="WAV")
    try:
        with wave.open(io.BytesIO(data), "rb") as wf:
            sr, nch, sw, nframes = wf.getframerate(), wf.getnchannels(), wf.getsampwidth(), wf.getnframes()
            if sr <= 0 or sr > _MAX_SAMPLE_RATE or nframes < 0:
                raise ValueError(f"Invalid WAV header: sr={sr}, nch={nch}, nframes={nframes}")
            if nch not in (1, 2):
                raise ValueError(f"Unsupported channel count: {nch} (expected 1 or 2)")
            if sw not in (2, 3):
                raise ValueError(f"Unsupported PCM sample width: {sw}")
            expected_bytes = nframes * nch * sw
            if expected_bytes > _MAX_WAV_BYTES:
                raise ValueError(f"WAV decoded PCM payload exceeds {_MAX_WAV_BYTES} byte limit")
            raw = wf.readframes(nframes)
    except (wave.Error, EOFError, struct.error) as exc:
        raise ValueError(f"Malformed WAV file {wav_path}: {exc}") from exc

    if len(raw) != expected_bytes or len(raw) % sw != 0:
        raise ValueError(
            f"Truncated WAV PCM payload in {wav_path}: expected {expected_bytes} bytes, got {len(raw)}"
        )
    samples = _decode_pcm(raw, sw)
    if nch == 1:
        return sr, samples, samples, samples
    left, right = samples[0::2], samples[1::2]
    m = min(len(left), len(right))
    left, right = left[:m], right[:m]
    mono = [(l + r) * 0.5 for l, r in zip(left, right)]
    return sr, mono, left, right


def _rms_envelope(samples: list[float], sr: int, hop_ms: float = 5.0) -> tuple[list[float], float]:
    hop_val = _as_finite_float(hop_ms, "hop_ms")
    if hop_val < _MIN_HOP_MS:
        raise ValueError(f"hop_ms must be >= {_MIN_HOP_MS}, got {hop_val}")
    hop = max(1, int(sr * hop_val / 1000.0))
    env = [
        math.sqrt(sum(x * x for x in samples[i : i + hop]) / max(1, len(samples[i : i + hop])))
        for i in range(0, len(samples), hop)
    ]
    return env, hop / sr


def analyze_wav_envelope_and_sync(wav_path: Path, *, hop_ms: float = 5.0) -> dict[str, Any]:
    """Compute 5-point envelope, loudness/peak, stereo correlation, and inferred sync."""
    hop_val = _as_finite_float(hop_ms, "hop_ms")
    if hop_val < _MIN_HOP_MS:
        raise ValueError(f"hop_ms must be >= {_MIN_HOP_MS}, got {hop_val}")
    sr, mono, left, right = _read_wav_mono_and_stereo(wav_path)
    dur = len(mono) / sr if sr > 0 else 0.0
    env, hop_s = _rms_envelope(mono, sr, hop_ms=hop_val)
    peak_amp = max((abs(x) for x in mono), default=0.0)
    peak_dbfs = 20.0 * math.log10(peak_amp) if peak_amp > 1e-12 else -120.0

    # O(N) 150ms max sliding RMS via prefix sum (K-weighted LUFS proxy without external deps)
    win = max(1, int(round(0.150 / hop_s)))
    prefix_sq = [0.0] * (len(env) + 1)
    for idx, e in enumerate(env):
        prefix_sq[idx + 1] = prefix_sq[idx] + e * e
    max_sq = 0.0
    if env:
        span = min(win, len(env))
        for i in range(0, len(env) - span + 1):
            sq = (prefix_sq[i + span] - prefix_sq[i]) / span
            if sq > max_sq:
                max_sq = sq
    short_150ms_lufs = (10.0 * math.log10(max_sq) - 0.691) if max_sq > 1e-24 else -120.0

    # Stereo correlation & mono fold-down delta dB
    e_l = sum(x * x for x in left)
    e_r = sum(y * y for y in right)
    if e_l <= 1e-18 and e_r <= 1e-18:
        stereo_corr = 1.0
    elif e_l <= 1e-18 or e_r <= 1e-18:
        stereo_corr = 0.0
    else:
        raw_corr = sum(x * y for x, y in zip(left, right)) / math.sqrt(e_l * e_r)
        stereo_corr = max(-1.0, min(1.0, raw_corr))

    st_rms = math.sqrt(0.5 * (e_l + e_r) / max(1, len(left)))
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


def _validate_spdx_value(value: Any, label: str) -> None:
    if not isinstance(value, str) or _has_ctrl_chars(value):
        raise ValueError(f"Invalid SPDX license value in {label}: {value!r}")
    norm = value.strip().lower()
    if norm not in _PERMISSIVE_SPDX_LOWER:
        raise ValueError(
            f"Disallowed license/SPDX '{value}' in {label}; allowed: {sorted(PERMISSIVE_SPDX_ALLOWLIST)}"
        )


def _validate_catalog_entry(it: Any, idx: int) -> tuple[str, dict[str, Any]]:
    if not isinstance(it, dict):
        raise ValueError(f"SFX catalog entry at index {idx} must be a JSON object")
    raw_id = it.get("id")
    if (
        not isinstance(raw_id, str)
        or not raw_id
        or raw_id != raw_id.strip()
        or _has_ctrl_chars(raw_id)
        or "/" in raw_id
        or "\\" in raw_id
        or ".." in raw_id
    ):
        raise ValueError(f"Invalid SFX catalog entry id at index {idx}: {raw_id!r}")
    if "sync" in it and it["sync"] is not None and not isinstance(it["sync"], Mapping):
        raise ValueError(f"Invalid sync metadata for SFX '{raw_id}': expected mapping")
    for path_key in ("file", "path"):
        if path_key in it and it[path_key] is not None:
            if _validate_safe_rel_path(it[path_key]) is None:
                raise ValueError(f"Unsafe {path_key} in SFX '{raw_id}': {it[path_key]!r}")
    for lic_key in ("license", "spdx"):
        if lic_key in it and it[lic_key] is not None:
            _validate_spdx_value(it[lic_key], f"entry '{raw_id}'.{lic_key}")
    return raw_id, it


@dataclass(frozen=True)
class SfxCatalogIndex:
    """Two-tier progressive catalog loader (summary index -> on-demand ID lookup)."""

    _entries: dict[str, dict[str, Any]]

    @classmethod
    def from_json(cls, path: Path) -> "SfxCatalogIndex":
        raw_bytes = _read_regular_bytes(Path(path), max_bytes=_MAX_JSON_BYTES, label="SFX catalog JSON")
        raw = json.loads(raw_bytes.decode("utf-8"))
        if isinstance(raw, dict):
            for lic_key in ("license", "spdx"):
                if lic_key in raw and raw[lic_key] is not None:
                    _validate_spdx_value(raw[lic_key], f"catalog.{lic_key}")
            items = raw.get("sounds", raw)
        else:
            items = raw
        if not isinstance(items, list):
            raise ValueError("SFX catalog JSON must contain a list of sound objects")
        entries: dict[str, dict[str, Any]] = {}
        for idx, it in enumerate(items):
            sfx_id, validated = _validate_catalog_entry(it, idx)
            entries[sfx_id] = validated
        return cls(_entries=entries)

    def query(self, category: str | None = None, *, limit: int = 10) -> list[dict[str, Any]]:
        """Return compact tier-1 rows without dumping full per-sound metadata."""
        if category is not None and not isinstance(category, str):
            raise TypeError(f"category must be str or None, got {type(category).__name__}")
        lim = _as_int(limit, "limit")
        if lim < 0:
            raise ValueError(f"limit must be non-negative, got {lim}")
        if lim == 0:
            return []
        cat_norm = category.lower() if category is not None else None
        out: list[dict[str, Any]] = []
        for sfx_id, it in self._entries.items():
            if cat_norm is not None and str(it.get("category", "")).lower() != cat_norm:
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


def _chain_atempo_filters(tempo: float) -> list[str]:
    """Decompose any positive tempo ratio into valid FFmpeg atempo stages in [0.5, 2.0]."""
    if not math.isfinite(tempo) or tempo <= 0.0:
        raise ValueError(f"tempo must be positive and finite, got {tempo}")
    stages: list[str] = []
    rem = tempo
    while rem > 2.0 + 1e-9:
        stages.append("atempo=2.00000")
        rem /= 2.0
    while rem < 0.5 - 1e-9:
        stages.append("atempo=0.50000")
        rem /= 0.5
    stages.append(f"atempo={rem:.5f}")
    return stages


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
    if not (1 <= sr <= _MAX_SAMPLE_RATE):
        raise ValueError(f"sample_rate must lie in [1, {_MAX_SAMPLE_RATE}], got {sr}")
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
    if not (_MIN_ADAPT_RATE <= lo <= hi <= _MAX_ADAPT_RATE):
        raise ValueError(
            f"adapt_rate_bounds must lie in [{_MIN_ADAPT_RATE}, {_MAX_ADAPT_RATE}] with lo <= hi, got {(lo, hi)!r}"
        )
    vo_db = _as_finite_float(under_voiceover_db, "under_voiceover_db")
    if not (_MIN_DB <= vo_db <= _MAX_DB):
        raise ValueError(f"under_voiceover_db must lie in [{_MIN_DB}, {_MAX_DB}], got {vo_db}")
    sb_db = _as_finite_float(sub_bass_db, "sub_bass_db")
    if not (_MIN_DB <= sb_db <= _MAX_DB):
        raise ValueError(f"sub_bass_db must lie in [{_MIN_DB}, {_MAX_DB}], got {sb_db}")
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
            comp_tempo = rate / pitch_ratio
            atempo_chain = ",".join(_chain_atempo_filters(comp_tempo))
            filters.append(f"asetrate={new_sr},aresample={sr},{atempo_chain}")
        elif abs(rate - 1.0) > 1e-3:
            filters.extend(_chain_atempo_filters(rate))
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

    sync = meta.get("sync") if meta.get("sync") is not None else {"at": 0.0, "meets": "instant"}
    if not isinstance(sync, Mapping) or "at" not in sync:
        raise ValueError("meta.sync must be a mapping containing 'at'")
    sync_at = _as_finite_float(sync["at"], "sync.at")
    if sync_at < 0.0:
        raise ValueError(f"sync.at must be non-negative, got {sync_at}")
    meets = str(sync.get("meets", "instant"))
    if meets not in VALID_MEETS:
        raise ValueError(f"Invalid sync.meets '{meets}'")

    scaled_sync = sync_at / rate
    if not math.isfinite(scaled_sync):
        raise ValueError(f"sync.at / playback_rate is not finite: {sync_at}/{rate}")
    start_s = vis - scaled_sync + first_tr
    if not math.isfinite(start_s):
        raise ValueError(f"Computed cue start_s is not finite: {start_s}")
    sync_land_s = start_s + scaled_sync
    if not math.isfinite(sync_land_s):
        raise ValueError(f"Computed sync_land_s is not finite: {sync_land_s}")

    t = meta.get("timing") if meta.get("timing") is not None else {"onset": 0.0, "body_end": meta.get("duration_s", 0.0)}
    if not isinstance(t, Mapping) or "onset" not in t or "body_end" not in t:
        raise ValueError("meta.timing must be a mapping containing 'onset' and 'body_end'")
    onset_s = _as_finite_float(t["onset"], "timing.onset")
    body_end_s = _as_finite_float(t["body_end"], "timing.body_end")
    if onset_s < 0.0 or body_end_s < onset_s:
        raise ValueError(f"Invalid timing bounds: onset={onset_s}, body_end={body_end_s}")
    body_0 = start_s + onset_s / rate
    body_1 = start_s + body_end_s / rate
    if not (math.isfinite(body_0) and math.isfinite(body_1)):
        raise ValueError("Computed cue body timing is not finite")

    overlaps = False
    if speech_segments:
        for idx, seg in enumerate(speech_segments):
            if not isinstance(seg, (tuple, list)) or len(seg) != 2:
                raise ValueError(f"speech_segments[{idx}] must be a 2-element (start, end) sequence")
            s0 = _as_finite_float(seg[0], f"speech_segments[{idx}][0]")
            s1 = _as_finite_float(seg[1], f"speech_segments[{idx}][1]")
            if s1 < s0:
                raise ValueError(f"Invalid speech segment at index {idx}: {(s0, s1)!r}")
            if max(body_0, s0) < min(body_1, s1):
                overlaps = True
                break

    duck_db = duck_target if overlaps else 0.0
    sub_db = _as_finite_float(meta.get("sub_bass_db", -30.0), "sub_bass_db")
    parts_abs: list[float] = []
    for idx, p in enumerate(meta.get("parts") or ()):
        if not isinstance(p, Mapping) or "at" not in p:
            raise ValueError(f"parts[{idx}] must be a mapping containing 'at'")
        p_at = _as_finite_float(p["at"], f"parts[{idx}].at")
        p_abs = start_s + p_at / rate
        if not math.isfinite(p_abs):
            raise ValueError(f"Computed parts[{idx}] timestamp is not finite")
        parts_abs.append(round(p_abs, 4))

    return {
        "id": meta.get("id", ""),
        "start_s": round(start_s, 4),
        "sync_land_s": round(sync_land_s, 4),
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
    if hop_val < _MIN_HOP_MS:
        raise ValueError(f"hop_ms must be >= {_MIN_HOP_MS}, got {hop_val}")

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


def _stream_fd_sha256(fd: int, *, max_bytes: int, label: str) -> str:
    """Hash an already-opened regular file descriptor (takes ownership of fd)."""
    try:
        fst = os.fstat(fd)
        if not stat.S_ISREG(fst.st_mode):
            raise ValueError(f"non-regular file refused: {label}")
        if fst.st_size > max_bytes:
            raise ValueError(f"oversized file refused: {label}")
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
                    raise ValueError(f"oversized file refused: {label}")
                hasher.update(buf)
        return hasher.hexdigest()
    finally:
        if fd >= 0:
            os.close(fd)


def _stream_regular_sha256(path: Path, *, max_bytes: int, label: str) -> str:
    flags = (
        os.O_RDONLY
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
        | getattr(os, "O_BINARY", 0)
    )
    fd = os.open(path, flags)
    return _stream_fd_sha256(fd, max_bytes=max_bytes, label=label)


def _hash_via_dir_fd(base_fd: int, segments: list[str], rel: str) -> tuple[str | None, str | None]:
    """Walk segments strictly using dir_fd + O_DIRECTORY|O_NOFOLLOW|O_NONBLOCK (zero TOCTOU)."""
    dir_flags = (
        os.O_RDONLY
        | os.O_DIRECTORY
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
    )
    leaf_flags = (
        os.O_RDONLY
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
        | getattr(os, "O_BINARY", 0)
    )
    cur_fd = base_fd
    opened_dirs: list[int] = []
    try:
        for seg in segments[:-1]:
            try:
                nxt = os.open(seg, dir_flags, dir_fd=cur_fd)
            except FileNotFoundError:
                return None, f"missing: {rel}"
            except NotADirectoryError:
                return None, f"non-regular file refused: {rel}"
            except OSError as exc:
                if exc.errno == errno.ELOOP:
                    return None, f"symlink refused: {rel}"
                return None, f"unreadable: {rel} ({exc})"
            opened_dirs.append(nxt)
            cur_fd = nxt

        try:
            leaf_fd = os.open(segments[-1], leaf_flags, dir_fd=cur_fd)
        except FileNotFoundError:
            return None, f"missing: {rel}"
        except OSError as exc:
            if exc.errno == errno.ELOOP:
                return None, f"symlink refused: {rel}"
            return None, f"unreadable: {rel} ({exc})"

        try:
            got = _stream_fd_sha256(leaf_fd, max_bytes=_MAX_WAV_BYTES, label=rel)
        except ValueError as exc:
            return None, str(exc)
        except OSError as exc:
            return None, f"unreadable: {rel} ({exc})"
        return got, None
    finally:
        for dfd in reversed(opened_dirs):
            os.close(dfd)


def verify_pack_manifest_sha256(pack_dir: Path, expected_sha256: Mapping[str, str]) -> list[str]:
    """Return error list for any missing, escaping, symlinked, non-regular, or SHA-256-mismatched CC0 pack WAV."""
    base = Path(pack_dir)
    try:
        base_st = os.lstat(base)
    except OSError:
        return [f"invalid pack_dir: {base}"]
    if stat.S_ISLNK(base_st.st_mode):
        return [f"symlink pack_dir refused: {base}"]
    if not stat.S_ISDIR(base_st.st_mode):
        return [f"invalid pack_dir: {base}"]

    use_dir_fd = (os.open in os.supports_dir_fd) and hasattr(os, "O_DIRECTORY")
    errors: list[str] = []

    if use_dir_fd:
        dir_flags = (
            os.O_RDONLY
            | os.O_DIRECTORY
            | getattr(os, "O_NOFOLLOW", 0)
            | getattr(os, "O_NONBLOCK", 0)
        )
        try:
            base_fd = os.open(base, dir_flags)
        except OSError as exc:
            if exc.errno == errno.ELOOP:
                return [f"symlink pack_dir refused: {base}"]
            return [f"invalid pack_dir: {base} ({exc})"]
        try:
            for rel, digest in expected_sha256.items():
                segments = _validate_safe_rel_path(rel)
                if segments is None:
                    errors.append(f"unsafe path: {rel!r}")
                    continue
                if not isinstance(digest, str) or not _SHA256_HEX_RE.fullmatch(digest):
                    errors.append(f"invalid sha256 digest: {rel}")
                    continue
                got, err = _hash_via_dir_fd(base_fd, segments, rel)
                if err is not None:
                    errors.append(err)
                    continue
                assert got is not None
                if got.lower() != digest.lower():
                    errors.append(f"sha256 mismatch: {rel} (expected {digest}, got {got})")
        finally:
            os.close(base_fd)
        return errors

    pack_root = base.resolve()
    for rel, digest in expected_sha256.items():
        segments = _validate_safe_rel_path(rel)
        if segments is None:
            errors.append(f"unsafe path: {rel!r}")
            continue
        if not isinstance(digest, str) or not _SHA256_HEX_RE.fullmatch(digest):
            errors.append(f"invalid sha256 digest: {rel}")
            continue

        cur = base
        failed = False
        for idx, part in enumerate(segments):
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
            is_last = idx == len(segments) - 1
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
            got = _stream_regular_sha256(cur, max_bytes=_MAX_WAV_BYTES, label=rel)
        except ValueError as exc:
            errors.append(str(exc))
            continue
        except OSError as exc:
            errors.append(f"unreadable: {rel} ({exc})")
            continue
        if got.lower() != digest.lower():
            errors.append(f"sha256 mismatch: {rel} (expected {digest}, got {got})")
    return errors
