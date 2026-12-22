#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Split-key cache helpers separating segment PCM synthesis from mix/gain/mute rendering.

Pure stdlib implementation:
  - segment_pcm_hash(...) hashes synthesis-determining inputs only
    (model, weights_sha, text, seed, ref_clip_sha, speed, sample_rate, optional extra).
  - output_mix_fingerprint(...) hashes ordered segment PCM hashes plus mix parameters
    (gain_db, mute, pan, fade_in_s, fade_out_s, loudness_target, optional per_segment_mix).

Edits to gain, mute, pan, fade, or loudness target change output_mix_fingerprint while leaving
every segment_pcm_hash untouched, so cached segment PCM is reused with zero re-synthesis calls.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import tempfile
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

_SHA256_HEX = re.compile(r"^[0-9a-f]{64}$")
_MIX_KEYS = ("gain_db", "mute", "pan", "fade_in_s", "fade_out_s")


def _require_non_empty_str(name: str, value: Any) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError(f"{name} must be a non-empty string")
    return value


def _require_int(name: str, value: Any, *, positive: bool = False) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an int")
    if positive and value <= 0:
        raise ValueError(f"{name} must be > 0")
    return value


def _require_finite_float(name: str, value: Any, *, positive: bool = False, non_negative: bool = False) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a real number")
    out = float(value)
    if not math.isfinite(out):
        raise ValueError(f"{name} must be finite")
    if positive and out <= 0.0:
        raise ValueError(f"{name} must be > 0")
    if non_negative and out < 0.0:
        raise ValueError(f"{name} must be >= 0")
    return 0.0 if out == 0.0 else out


def _require_bool(name: str, value: Any) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"{name} must be a bool")
    return value


def _sha256_json(payload: dict[str, Any]) -> str:
    blob = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()


def _validate_digest(name: str, digest: str) -> str:
    if not isinstance(digest, str) or not _SHA256_HEX.match(digest):
        raise ValueError(f"{name} must be a 64-char lowercase hex sha256 digest")
    return digest


def sha256_file(path: str | Path) -> str:
    """Return the lowercase hex SHA-256 digest of a file streamed in 64 KiB chunks."""
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while chunk := fh.read(65536):
            h.update(chunk)
    return h.hexdigest()


def _normalize_mix_params(
    *,
    gain_db: float = 0.0,
    mute: bool = False,
    pan: float = 0.0,
    fade_in_s: float = 0.0,
    fade_out_s: float = 0.0,
) -> dict[str, Any]:
    pan_v = _require_finite_float("pan", pan)
    if not -1.0 <= pan_v <= 1.0:
        raise ValueError("pan must be in [-1.0, 1.0]")
    return {
        "gain_db": _require_finite_float("gain_db", gain_db),
        "mute": _require_bool("mute", mute),
        "pan": pan_v,
        "fade_in_s": _require_finite_float("fade_in_s", fade_in_s, non_negative=True),
        "fade_out_s": _require_finite_float("fade_out_s", fade_out_s, non_negative=True),
    }


def segment_pcm_hash(
    model: str,
    weights_sha: str,
    text: str,
    seed: int,
    ref_clip_sha: str,
    speed: float = 1.0,
    sample_rate: int = 24000,
    *,
    extra: Mapping[str, Any] | None = None,
) -> str:
    """Hash synthesis-only inputs for one segment's cached PCM audio."""
    if not isinstance(text, str):
        raise ValueError("text must be a string")
    payload: dict[str, Any] = {
        "schema": "segment-pcm-v1",
        "model": _require_non_empty_str("model", model),
        "weights_sha": _require_non_empty_str("weights_sha", weights_sha),
        "text": text,
        "seed": _require_int("seed", seed),
        "ref_clip_sha": _require_non_empty_str("ref_clip_sha", ref_clip_sha),
        "speed": _require_finite_float("speed", speed, positive=True),
        "sample_rate": _require_int("sample_rate", sample_rate, positive=True),
    }
    if extra is not None:
        if not isinstance(extra, Mapping):
            raise ValueError("extra must be a mapping when provided")
        if extra:
            payload["extra"] = dict(extra)
    return _sha256_json(payload)


def output_mix_fingerprint(
    pcm_hashes: Sequence[str],
    *,
    gain_db: float = 0.0,
    mute: bool = False,
    pan: float = 0.0,
    fade_in_s: float = 0.0,
    fade_out_s: float = 0.0,
    loudness_target: float | None = None,
    per_segment_mix: Sequence[Mapping[str, Any]] | None = None,
) -> str:
    """Hash ordered segment PCM hashes together with mix, gain, mute, pan, fade, and loudness settings."""
    if isinstance(pcm_hashes, (str, bytes)) or not isinstance(pcm_hashes, Sequence):
        raise TypeError("pcm_hashes must be a sequence of non-empty hash strings")
    hashes = [_require_non_empty_str(f"pcm_hashes[{i}]", h) for i, h in enumerate(pcm_hashes)]

    payload: dict[str, Any] = {
        "schema": "output-mix-v1",
        "pcm_hashes": hashes,
        "mix": _normalize_mix_params(
            gain_db=gain_db,
            mute=mute,
            pan=pan,
            fade_in_s=fade_in_s,
            fade_out_s=fade_out_s,
        ),
        "loudness_target": (
            None if loudness_target is None else _require_finite_float("loudness_target", loudness_target)
        ),
    }
    if per_segment_mix is not None:
        if isinstance(per_segment_mix, (str, bytes)) or not isinstance(per_segment_mix, Sequence):
            raise TypeError("per_segment_mix must be a sequence of mappings")
        if len(per_segment_mix) != len(hashes):
            raise ValueError("per_segment_mix length must match pcm_hashes length")
        norm_segs = []
        for idx, item in enumerate(per_segment_mix):
            if not isinstance(item, Mapping):
                raise ValueError(f"per_segment_mix[{idx}] must be a mapping")
            unknown = sorted(set(item) - set(_MIX_KEYS))
            if unknown:
                raise ValueError(f"per_segment_mix[{idx}] has unknown keys: {unknown}")
            norm_segs.append(_normalize_mix_params(**{k: item[k] for k in item}))
        payload["per_segment_mix"] = norm_segs
    return _sha256_json(payload)


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f"{path.name}.part.", dir=str(path.parent))
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


class SplitAudioCache:
    """Disk cache storing raw segment PCM blobs separately from rendered mix outputs."""

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root)
        self.pcm_dir = self.root / "pcm"
        self.mix_dir = self.root / "mix"

    def _entry_path(self, subdir: Path, digest: str, suffix: str) -> Path:
        _validate_digest("cache key", digest)
        return subdir / f"{digest}{suffix}"

    def get_or_synthesize(self, pcm_hash: str, synth_fn: Callable[[], bytes]) -> tuple[bytes, bool]:
        """Return (pcm_bytes, cache_hit), calling synth_fn only when pcm_hash is absent."""
        path = self._entry_path(self.pcm_dir, pcm_hash, ".pcm")
        if path.is_file():
            return path.read_bytes(), True
        data = synth_fn()
        if not isinstance(data, (bytes, bytearray)):
            raise TypeError("synth_fn must return bytes")
        raw = bytes(data)
        _atomic_write_bytes(path, raw)
        return raw, False

    def get_or_mix(self, mix_fp: str, mix_fn: Callable[[], bytes]) -> tuple[bytes, bool]:
        """Return (mix_bytes, cache_hit), calling mix_fn only when mix_fp is absent."""
        path = self._entry_path(self.mix_dir, mix_fp, ".mix")
        if path.is_file():
            return path.read_bytes(), True
        data = mix_fn()
        if not isinstance(data, (bytes, bytearray)):
            raise TypeError("mix_fn must return bytes")
        raw = bytes(data)
        _atomic_write_bytes(path, raw)
        return raw, False


def render_with_split_cache(
    segments: Sequence[Mapping[str, Any]],
    cache: SplitAudioCache,
    synth_fn: Callable[[Mapping[str, Any]], bytes],
    mix_fn: Callable[[list[bytes], list[dict[str, Any]], float | None], bytes],
    *,
    loudness_target: float | None = None,
    gain_db: float = 0.0,
    mute: bool = False,
    pan: float = 0.0,
    fade_in_s: float = 0.0,
    fade_out_s: float = 0.0,
) -> dict[str, Any]:
    """Synthesize missing segment PCM entries and render/reuse the combined mix output."""
    pcm_hashes: list[str] = []
    per_seg_mix: list[dict[str, Any]] = []
    pcm_blobs: list[bytes] = []
    pcm_hits = 0
    pcm_misses = 0

    for seg in segments:
        pcm_h = segment_pcm_hash(
            model=seg["model"],
            weights_sha=seg["weights_sha"],
            text=seg["text"],
            seed=seg["seed"],
            ref_clip_sha=seg["ref_clip_sha"],
            speed=seg.get("speed", 1.0),
            sample_rate=seg.get("sample_rate", 24000),
            extra=seg.get("extra"),
        )
        blob, hit = cache.get_or_synthesize(pcm_h, lambda s=seg: synth_fn(s))
        pcm_hashes.append(pcm_h)
        pcm_blobs.append(blob)
        if hit:
            pcm_hits += 1
        else:
            pcm_misses += 1
        per_seg_mix.append(_normalize_mix_params(**{k: seg[k] for k in _MIX_KEYS if k in seg}))

    mix_fp = output_mix_fingerprint(
        pcm_hashes,
        gain_db=gain_db,
        mute=mute,
        pan=pan,
        fade_in_s=fade_in_s,
        fade_out_s=fade_out_s,
        loudness_target=loudness_target,
        per_segment_mix=per_seg_mix,
    )
    mixed, mix_hit = cache.get_or_mix(mix_fp, lambda: mix_fn(pcm_blobs, per_seg_mix, loudness_target))
    return {
        "pcm_hashes": pcm_hashes,
        "mix_fingerprint": mix_fp,
        "audio": mixed,
        "pcm_hits": pcm_hits,
        "pcm_misses": pcm_misses,
        "mix_hit": mix_hit,
    }
