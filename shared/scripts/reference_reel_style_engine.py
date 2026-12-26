#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Clean-room 2-3 Reference-Reel Style-Card Compiler, Multilingual Whisper Guard & Driftless Render Engine.

Assimilates clean-room lessons from:
  - Mindthesium AI / SoloKernel 4-step mobile Reference-Reel + HyperFrames + FFmpeg + Whisper workflow
  - heygen-com/hyperframes v0.10.66..v0.10.72 (bt2020c->bt2020nc HDR guard, driftless video-copy/audio-reencode join,
    whole-gesture atomic timeline journal, zero telemetry/cloud lock-in)
  - kajisho5/ffmpeg-skill v5.0.0..v5.1.0 (perceptual quality-knee search, parallel caption split/merge, 30ms fades)
  - sanky369/yt-hyperframes-agent (>90s progressive zoom/caption density scaling, non-impersonation style cards)
  - NousResearch/hermes-agent (non-.en Whisper model guard, group.end visibility-hidden caption leak kill)
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import stat
import sys
import tempfile
from typing import Any, Mapping, Sequence

_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)
import house_standards  # noqa: E402

BOUNDARY_FADE_MS: int = 30
_EN_ONLY_MODEL_RE = re.compile(
    r"(?:\.en(?:$|[._/:@#-])|(?:^|[/_.:@#-])(?:faster[-_])?distil[-_](?:whisper[-_])?(?:large[-_]v[23](?:\.5)?|medium|small|base|tiny)(?:$|[._/:@#-]))",
    re.IGNORECASE,
)
BANNED_IMPERSONATION_KEYS: frozenset[str] = frozenset(
    {
        "creator_face_embedding",
        "creator_voice_clone",
        "channel_watermark",
        "creator_name",
        "avatar_reshoot_id",
    }
)


class ReferenceReelEngineError(RuntimeError):
    """Typed exception raised on clean-room media/style invariant violations."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code


@dataclass(frozen=True)
class WordTiming:
    word: str
    start_sec: float
    end_sec: float


def _is_finite_real(val: Any) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(float(val))


def _is_exact_int(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool)


def _house_audio_targets() -> tuple[float, float, int, int]:
    return (
        float(house_standards.get("loudness.integrated_lufs")),
        float(house_standards.get("loudness.true_peak_max_dbtp")),
        int(house_standards.get("qa_thresholds.audio_sample_rate_hz")),
        int(house_standards.get("encode.final.crf")),
    )


def validate_whisper_model_for_language(*, model_id: str, language_hint: str) -> dict[str, Any]:
    """Block English-only .en / distil-large-v3 Whisper models for Arabic, bilingual AR+EN, or auto audio."""
    if not isinstance(model_id, str) or not model_id.strip():
        raise ReferenceReelEngineError("WHISPER_MODEL_EMPTY", "Whisper model_id is required")
    clean_model = model_id.strip().lower()
    raw_lang = "" if language_hint is None else str(language_hint).strip().lower()
    clean_lang = raw_lang or "auto"

    if _EN_ONLY_MODEL_RE.search(clean_model) and clean_lang != "en":
        raise ReferenceReelEngineError(
            "WHISPER_EN_ONLY_TRANSLATION_TRAP",
            f"Model {model_id!r} silently translates non-English ({clean_lang!r}) speech into English; use large-v3-turbo",
        )
    return {
        "model_id": model_id.strip(),
        "language": clean_lang,
        "resample_hz": 16_000,
        "channels": 1,
        "vad_filter": True,
        "temperature_increment_on_fallback": 0.2,
    }


def _finalize_caption_group(index: int, bucket: Sequence[WordTiming], *, next_start_sec: float | None = None) -> dict[str, Any]:
    start_s = round(float(bucket[0].start_sec), 3)
    raw_end_s = float(bucket[-1].end_sec)
    padded_end_s = max(raw_end_s, start_s + 0.04)
    if next_start_sec is not None:
        next_r = round(float(next_start_sec), 3)
        padded_end_s = min(padded_end_s, next_r)
    end_s = max(start_s, round(padded_end_s, 3))
    return {
        "group_index": index,
        "track_kind": "captions",
        "text": " ".join(x.word for x in bucket),
        "start_sec": start_s,
        "end_sec": end_s,
        "enter_state": {"opacity": 1, "visibility": "visible"},
        "kill_at_end_state": {"at_sec": end_s, "opacity": 0, "visibility": "hidden"},
    }


def build_leak_free_caption_groups(
    words: Sequence[WordTiming],
    *,
    max_words_per_group: int = 2,
) -> list[dict[str, Any]]:
    """Group word timings and emit explicit group.end opacity=0 + visibility=hidden kill events."""
    if not _is_exact_int(max_words_per_group) or not (1 <= max_words_per_group <= 6):
        raise ReferenceReelEngineError("CAPTION_GROUP_SIZE_INVALID", "max_words_per_group must be int in 1..6")

    validated: list[WordTiming] = []
    prev_t = 0.0
    for w in words:
        if not isinstance(w.word, str) or not w.word.strip():
            raise ReferenceReelEngineError("WORD_EMPTY", f"Blank caption word: {w!r}")
        if not (_is_finite_real(w.start_sec) and _is_finite_real(w.end_sec)):
            raise ReferenceReelEngineError("WORD_TIMESTAMP_INVALID", f"Non-finite word timing: {w!r}")
        start_s = float(w.start_sec)
        end_s = float(w.end_sec)
        if start_s < 0.0 or end_s < start_s or start_s < prev_t - 1e-6:
            raise ReferenceReelEngineError("WORD_TIMESTAMP_NON_MONOTONIC", f"Non-monotonic word {w!r}")
        prev_t = end_s
        validated.append(WordTiming(word=w.word.strip(), start_sec=start_s, end_sec=end_s))

    groups: list[dict[str, Any]] = []
    for i in range(0, len(validated), max_words_per_group):
        bucket = validated[i : i + max_words_per_group]
        next_start = validated[i + max_words_per_group].start_sec if (i + max_words_per_group) < len(validated) else None
        groups.append(_finalize_caption_group(len(groups), bucket, next_start_sec=next_start))
    return groups


def merge_parallel_caption_shards(shards: Sequence[Sequence[Mapping[str, Any]]]) -> list[dict[str, Any]]:
    """Deterministically merge multi-agent caption shards without mutating timestamps or allowing overlaps."""
    merged: list[dict[str, Any]] = []
    seen_ids: set[int] = set()
    for shard in shards:
        for item in shard:
            if not isinstance(item, Mapping):
                raise ReferenceReelEngineError("CAPTION_SHARD_ITEM_INVALID", f"Expected mapping, got {type(item).__name__}")
            start_raw = item.get("start_sec")
            end_raw = item.get("end_sec")
            idx_raw = item.get("group_index")
            if not (_is_finite_real(start_raw) and _is_finite_real(end_raw) and _is_exact_int(idx_raw)):
                raise ReferenceReelEngineError("CAPTION_SHARD_FIELD_INVALID", f"Invalid timing/index in {item!r}")
            start_s = float(start_raw)
            end_s = float(end_raw)
            if start_s < 0.0 or end_s < start_s:
                raise ReferenceReelEngineError("CAPTION_SHARD_FIELD_INVALID", f"Invalid range in {item!r}")
            if idx_raw in seen_ids:
                raise ReferenceReelEngineError("CAPTION_SHARD_DUPLICATE_INDEX", f"Duplicate group_index {idx_raw}")
            seen_ids.add(idx_raw)
            merged.append(dict(item))
    merged.sort(key=lambda c: (float(c["start_sec"]), int(c["group_index"])))
    for i in range(1, len(merged)):
        if float(merged[i]["start_sec"]) < float(merged[i - 1]["end_sec"]) - 1e-6:
            raise ReferenceReelEngineError("CAPTION_SHARD_OVERLAP", f"Overlap at sorted index {i}")
    return merged


def normalize_hdr_colorspace(color_space: str | None, color_transfer: str | None) -> dict[str, Any]:
    """Map unsupported bt2020c constant-luminance metadata cleanly to bt2020nc with explicit diagnostic."""
    cs = (color_space or "bt709").strip().lower() or "bt709"
    trc = (color_transfer or "").strip().lower()
    warnings: list[str] = []
    if cs == "bt2020c":
        cs = "bt2020nc"
        warnings.append("bt2020c_constant_luminance_mapped_to_bt2020nc")
    if cs.startswith("bt2020") and trc in {"", "unknown", "unspecified"}:
        trc = "smpte2084"
        warnings.append("hdr_colour_label_guessed")
    elif not trc:
        trc = "bt709"
    return {"color_space": cs, "color_transfer": trc, "warnings": warnings}


def plan_driftless_clip_join(clips: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Plan picture stream-copy (when specs match) + house-rate audio re-encode with driftless 30ms anti-pop fades."""
    if not clips:
        raise ReferenceReelEngineError("EMPTY_CLIP_JOIN", "At least one clip is required")
    required = ("vcodec", "width", "height", "fps", "pix_fmt")
    min_clip_dur = BOUNDARY_FADE_MS / 1000.0
    for idx, clip in enumerate(clips):
        if not isinstance(clip, Mapping):
            raise ReferenceReelEngineError("CLIP_SPEC_INVALID", f"Clip {idx} must be a mapping")
        missing = [k for k in required if clip.get(k) in (None, "")]
        if missing:
            raise ReferenceReelEngineError("CLIP_SPEC_INVALID", f"Clip {idx} missing keys: {missing}")
        if not (_is_exact_int(clip["width"]) and clip["width"] > 0 and _is_exact_int(clip["height"]) and clip["height"] > 0):
            raise ReferenceReelEngineError("CLIP_SPEC_INVALID", f"Clip {idx} dimensions must be positive ints")
        if not _is_finite_real(clip["fps"]) or float(clip["fps"]) <= 0.0:
            raise ReferenceReelEngineError("CLIP_SPEC_INVALID", f"Clip {idx} fps must be > 0")
        if "duration_sec" in clip and (not _is_finite_real(clip["duration_sec"]) or float(clip["duration_sec"]) < min_clip_dur):
            raise ReferenceReelEngineError("CLIP_DURATION_INVALID", f"Clip {idx} duration_sec must be >= {min_clip_dur}")
    first = clips[0]
    sig = tuple(first[k] for k in required)
    can_copy_video = all(tuple(c[k] for k in required) == sig for c in clips)
    target_lufs, tp_ceiling, sample_rate_hz, final_crf = _house_audio_targets()
    fade_samples = int(round(sample_rate_hz * BOUNDARY_FADE_MS / 1000.0))
    fade_sec = fade_samples / float(sample_rate_hz)
    return {
        "video_mode": "stream_copy" if can_copy_video else f"reencode_libx264_crf{final_crf}",
        "audio_mode": f"reencode_pcm_or_aac_{sample_rate_hz // 1000}khz",
        "sample_rate_hz": sample_rate_hz,
        "boundary_fade_ms": BOUNDARY_FADE_MS,
        "boundary_fade_samples": fade_samples,
        "boundary_fade_sec": round(fade_sec, 6),
        "drift_samples_per_join": 0,
        "clip_count": len(clips),
        "target_lufs": target_lufs,
        "true_peak_ceiling_dbtp": tp_ceiling,
    }


def select_perceptual_quality_knee(
    candidates: Sequence[Mapping[str, Any]],
    *,
    min_ssim: float = 0.985,
) -> dict[str, Any]:
    """Find the smallest-bitrate encode step strictly at or above min_ssim."""
    if not _is_finite_real(min_ssim) or not (0.0 <= float(min_ssim) <= 1.0):
        raise ReferenceReelEngineError("SSIM_FLOOR_INVALID", f"Invalid min_ssim={min_ssim!r}")
    if not candidates:
        raise ReferenceReelEngineError("NO_CANDIDATE_ABOVE_SSIM_FLOOR", "Candidate list is empty")
    parsed: list[tuple[int, float, float]] = []
    for c in candidates:
        if not isinstance(c, Mapping):
            raise ReferenceReelEngineError("CANDIDATE_INVALID", f"Expected mapping, got {type(c).__name__}")
        crf, ssim, size_mb = c.get("crf"), c.get("ssim"), c.get("size_mb")
        if not (_is_exact_int(crf) and _is_finite_real(ssim) and _is_finite_real(size_mb)):
            raise ReferenceReelEngineError("CANDIDATE_INVALID", f"Invalid candidate values: {c!r}")
        if float(size_mb) <= 0.0 or not (0.0 <= float(ssim) <= 1.0):
            raise ReferenceReelEngineError("CANDIDATE_INVALID", f"Out-of-range candidate: {c!r}")
        parsed.append((int(crf), float(ssim), float(size_mb)))
    passing = [item for item in parsed if item[1] >= float(min_ssim)]
    if not passing:
        raise ReferenceReelEngineError("NO_CANDIDATE_ABOVE_SSIM_FLOOR", f"No encode met SSIM >= {min_ssim}")
    best_crf, best_ssim, best_size = min(passing, key=lambda item: (item[2], -item[1], -item[0]))
    return {"crf": best_crf, "ssim": best_ssim, "size_mb": best_size}


def scale_longform_event_density(
    duration_sec: float,
    *,
    base_zooms_per_min: float = 22.0,
    base_captions_per_min: float = 44.0,
) -> dict[str, Any]:
    """Apply progressive >90s density scaling (30m video scales 660->165 zooms and 1320->330 highlight cards)."""
    if not _is_finite_real(duration_sec) or float(duration_sec) <= 0.0:
        raise ReferenceReelEngineError("DURATION_INVALID", f"Invalid duration_sec={duration_sec!r}")
    if not (_is_finite_real(base_zooms_per_min) and float(base_zooms_per_min) > 0.0):
        raise ReferenceReelEngineError("DENSITY_BASE_INVALID", f"Invalid base_zooms_per_min={base_zooms_per_min!r}")
    if not (_is_finite_real(base_captions_per_min) and float(base_captions_per_min) > 0.0):
        raise ReferenceReelEngineError("DENSITY_BASE_INVALID", f"Invalid base_captions_per_min={base_captions_per_min!r}")
    dur = float(duration_sec)
    minutes = dur / 60.0
    if dur <= 90.0:
        factor = 1.0
        chapter_interval_sec = 0
    elif dur <= 600.0:
        factor = 0.55
        chapter_interval_sec = 120
    else:
        factor = 0.25
        chapter_interval_sec = 180
    return {
        "duration_sec": dur,
        "density_factor": factor,
        "max_zooms": max(1, int(round(minutes * float(base_zooms_per_min) * factor))),
        "max_emphasis_captions": max(1, int(round(minutes * float(base_captions_per_min) * factor))),
        "chapter_interval_sec": chapter_interval_sec,
    }


def _find_forbidden_keys_recursive(obj: Any, _seen: set[int] | None = None) -> list[str]:
    if _seen is None:
        _seen = set()
    oid = id(obj)
    if oid in _seen:
        return []
    found: list[str] = []
    if isinstance(obj, Mapping):
        _seen.add(oid)
        for k, v in obj.items():
            kl = str(k).strip().lower()
            if kl in BANNED_IMPERSONATION_KEYS:
                found.append(kl)
            found.extend(_find_forbidden_keys_recursive(v, _seen))
    elif isinstance(obj, (list, tuple)):
        _seen.add(oid)
        for item in obj:
            found.extend(_find_forbidden_keys_recursive(item, _seen))
    return found


def extract_non_impersonating_style_card(reels: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Synthesize a median consensus style card from 2-3 reference reels while rejecting creator-likeness keys."""
    if not (2 <= len(reels) <= 3):
        raise ReferenceReelEngineError("STYLE_REEL_COUNT_INVALID", "Provide 2 or 3 reference reels")
    cuts: list[float] = []
    bass_gains: list[float] = []
    for reel in reels:
        if not isinstance(reel, Mapping):
            raise ReferenceReelEngineError("STYLE_REEL_INVALID", "Each reel entry must be a mapping")
        leaked = sorted(set(_find_forbidden_keys_recursive(reel)))
        if leaked:
            raise ReferenceReelEngineError("IMPERSONATION_KEY_FORBIDDEN", f"Forbidden identity keys: {leaked}")
        cut_raw = reel.get("median_cut_sec")
        if not _is_finite_real(cut_raw) or float(cut_raw) <= 0.0:
            raise ReferenceReelEngineError("STYLE_CUT_SEC_INVALID", f"Invalid median_cut_sec={cut_raw!r}")
        bass_raw = reel.get("bass_pulse_gain", 0.25)
        if not _is_finite_real(bass_raw) or float(bass_raw) < 0.0:
            raise ReferenceReelEngineError("STYLE_GAIN_INVALID", f"Invalid bass_pulse_gain={bass_raw!r}")
        cuts.append(float(cut_raw))
        bass_gains.append(float(bass_raw))

    mid = len(reels) // 2
    cut_sec = sorted(cuts)[mid]
    bass_gain = sorted(bass_gains)[mid]
    burned_sub_band = any(bool(r.get("has_burned_in_subtitles", False)) for r in reels)
    card = {
        "reference_count": len(reels),
        "median_cut_sec": round(cut_sec, 3),
        "audio_reactive_3band": {"bass": round(bass_gain, 3), "mid": 0.15, "high": 0.1},
        "exclude_burned_subtitle_crop_band": burned_sub_band,
        "impersonation_firewall": "GRAMMAR_ONLY_BRAND_TOKENS_LOCKED",
    }
    card["style_sha256"] = hashlib.sha256(json.dumps(card, sort_keys=True).encode("utf-8")).hexdigest()
    return card


def _read_regular_utf8(path: Path) -> tuple[str, int]:
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    fd = os.open(path, flags)
    with os.fdopen(fd, "rb") as fh:
        st = os.fstat(fh.fileno())
        if not stat.S_ISREG(st.st_mode):
            raise ReferenceReelEngineError("EDIT_PATH_NOT_FILE", f"Target is not a regular file: {path}")
        mode = stat.S_IMODE(st.st_mode)
        data = fh.read()
    try:
        return data.decode("utf-8"), mode
    except UnicodeDecodeError as exc:
        raise ReferenceReelEngineError("NON_UTF8_CORRUPT_ON_EDIT_GUARD", str(path)) from exc


def _atomic_write_utf8(target: Path, content: str, *, mode: int | None = None) -> list[Path]:
    created_dirs: list[Path] = []
    probe = target.parent
    missing_dirs: list[Path] = []
    while not probe.exists():
        missing_dirs.append(probe)
        if probe.parent == probe:
            break
        probe = probe.parent
    tmp_path: Path | None = None
    try:
        for d in reversed(missing_dirs):
            d.mkdir(exist_ok=True)
            created_dirs.append(d)
        fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=target.parent)
        tmp_path = Path(tmp_name)
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
            if mode is not None and hasattr(os, "fchmod"):
                os.fchmod(fh.fileno(), mode)
            fh.write(content)
            fh.flush()
            os.fsync(fh.fileno())
        if mode is not None and not hasattr(os, "fchmod"):
            os.chmod(tmp_path, mode)
        if target.is_symlink():
            raise ReferenceReelEngineError("EDIT_SYMLINK_FORBIDDEN", f"Symlink appeared at target: {target}")
        os.replace(tmp_path, target)
    except Exception:
        if tmp_path is not None and tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        for d in reversed(created_dirs):
            try:
                d.rmdir()
            except OSError:
                pass
        raise
    return created_dirs


def apply_whole_gesture_atomic_edits(
    workspace_dir: Path,
    edits: Mapping[str, str],
    *,
    min_free_bytes: int = 1_048_576,
) -> dict[str, Any]:
    """Apply multi-file timeline edits as one atomic whole-gesture transaction with symlink guard and rollback."""
    if not _is_exact_int(min_free_bytes) or min_free_bytes < 0:
        raise ReferenceReelEngineError("DISK_HEADROOM_INVALID", f"Invalid min_free_bytes={min_free_bytes!r}")
    root_resolved = workspace_dir.resolve()
    payload_bytes = 0
    staged_targets: list[tuple[Path, str]] = []
    seen_targets: set[Path] = set()
    for rel_path, content in edits.items():
        if not isinstance(rel_path, str) or not rel_path or "\x00" in rel_path or "\\" in rel_path:
            raise ReferenceReelEngineError("EDIT_PATH_TRAVERSAL", f"Unsafe relative path: {rel_path!r}")
        if not isinstance(content, str):
            raise ReferenceReelEngineError("EDIT_CONTENT_INVALID", f"Content for {rel_path!r} must be str")
        try:
            payload_bytes += len(content.encode("utf-8"))
        except UnicodeEncodeError as exc:
            raise ReferenceReelEngineError("EDIT_CONTENT_INVALID_UTF8", f"Invalid UTF-8 content for {rel_path!r}") from exc
        clean_rel = Path(rel_path)
        if clean_rel.is_absolute() or ".." in clean_rel.parts or clean_rel.parts == ():
            raise ReferenceReelEngineError("EDIT_PATH_TRAVERSAL", f"Unsafe relative path: {rel_path!r}")
        candidate = root_resolved / clean_rel
        probe = root_resolved
        for part in clean_rel.parts:
            probe = probe / part
            if probe.is_symlink():
                raise ReferenceReelEngineError("EDIT_SYMLINK_FORBIDDEN", f"Symlink path forbidden: {rel_path!r}")
        try:
            resolved_cand = candidate.resolve(strict=False)
            resolved_cand.relative_to(root_resolved)
        except ValueError as exc:
            raise ReferenceReelEngineError("EDIT_PATH_TRAVERSAL", f"Path escapes workspace: {rel_path!r}") from exc
        if resolved_cand == root_resolved:
            raise ReferenceReelEngineError("EDIT_PATH_TRAVERSAL", f"Cannot overwrite workspace root: {rel_path!r}")
        if resolved_cand in seen_targets:
            raise ReferenceReelEngineError("EDIT_PATH_COLLISION", f"Duplicate target path: {rel_path!r}")
        seen_targets.add(resolved_cand)
        staged_targets.append((candidate, content))

    for target, _ in staged_targets:
        parent = target.parent
        while parent != root_resolved and parent != parent.parent:
            if parent in seen_targets:
                raise ReferenceReelEngineError("EDIT_PATH_COLLISION", f"File/dir collision at {parent}")
            if parent.exists() and not parent.is_dir():
                raise ReferenceReelEngineError("EDIT_PATH_NOT_FILE", f"Parent path is not a directory: {parent}")
            parent = parent.parent

    required_free = min_free_bytes + (payload_bytes * 2)
    usage = shutil.disk_usage(root_resolved)
    if usage.free < required_free:
        raise ReferenceReelEngineError("DISK_HEADROOM_INSUFFICIENT", f"Free bytes {usage.free} < {required_free}")

    backups: dict[Path, tuple[str, int] | None] = {}
    for target, _ in staged_targets:
        if target.exists():
            if not target.is_file():
                raise ReferenceReelEngineError("EDIT_PATH_NOT_FILE", f"Target is not a regular file: {target}")
            backups[target] = _read_regular_utf8(target)
        else:
            backups[target] = None

    written: list[Path] = []
    created_dirs: list[Path] = []
    try:
        for target, content in staged_targets:
            existing = backups[target]
            mode = existing[1] if existing is not None else None
            created_dirs.extend(_atomic_write_utf8(target, content, mode=mode))
            written.append(target)
    except Exception as orig_exc:
        rollback_errors: list[str] = []
        for path in reversed(written):
            try:
                old = backups.get(path)
                if old is None:
                    path.unlink(missing_ok=True)
                else:
                    _atomic_write_utf8(path, old[0], mode=old[1])
            except Exception as rb_exc:
                rollback_errors.append(f"{path}: {rb_exc}")
        for d in reversed(created_dirs):
            try:
                d.rmdir()
            except OSError:
                pass
        if rollback_errors:
            raise ReferenceReelEngineError("ROLLBACK_PARTIAL_FAILURE", f"{orig_exc}; rollback={rollback_errors}") from orig_exc
        raise

    return {"whole_gesture": True, "files_committed": len(written)}
