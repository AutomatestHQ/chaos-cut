# SPDX-License-Identifier: Apache-2.0
"""Clean-room studio trace cell builder and Formula v9.3 caption judge gate.

Wave OVM (Slot 02/09: OVM-CUT-E1). Zero third-party dependencies.
Reads loudness targets and workstation VRAM guard limits from shared/house-standards.json.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import math
import os
from pathlib import Path
import stat
import sys
import tempfile
from typing import Any, Mapping, Sequence

_SCRIPTS_DIR = Path(__file__).resolve().parent
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))
import brand_overlay_paths  # noqa: E402
import house_standards  # noqa: E402

VALID_EVAL_STATES: frozenset[str] = frozenset({
    "scored",
    "abstained",
    "error",
    "score_error",
    "token_exhausted",
})
VALID_ASPECTS: frozenset[str] = frozenset({"9:16", "16:9"})
VALID_PARTITIONS: frozenset[str] = frozenset({"dev", "held_out_final"})
BANNED_LEGACY_HEX: str = "#" + "005596"
VRAM_LIMIT_MIB: int = int(house_standards.vram_limits()["guard_mib"])
TARGET_INTEGRATED_LUFS: float = float(house_standards.get("loudness.integrated_lufs"))
MAX_TRUE_PEAK_DBTP: float = float(house_standards.get("loudness.true_peak_max_dbtp"))
LUFS_TOLERANCE_DB: float = max(float(house_standards.get("loudness.master_lufs_tol_strict")) * 2.0, 0.3)


@dataclass(frozen=True)
class TraceCell:
    """Immutable content-addressed studio trace cell grouped by episode slug."""

    cell_id: str
    partition: str
    episode_slugs: tuple[str, ...]
    records: tuple[tuple[str, str], ...]
    sha256: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": "chaos-cut/studio-trace-cell/v1",
            "cell_id": self.cell_id,
            "partition": self.partition,
            "episode_slugs": list(self.episode_slugs),
            "records": [[slug, payload] for slug, payload in self.records],
            "sha256": self.sha256,
        }


def _non_empty_str(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = value.strip()
    return cleaned if cleaned else None


def build_trace_cell(
    cell_id: str,
    partition: str,
    renders: Sequence[Mapping[str, Any]],
) -> TraceCell:
    """Build an immutable SHA-256 TraceCell for 9:16 and 16:9 episode takes."""
    clean_cell_id = _non_empty_str(cell_id)
    if clean_cell_id is None:
        raise ValueError("empty_cell_id")
    if partition not in VALID_PARTITIONS:
        raise ValueError(f"invalid_partition:{partition}")
    if isinstance(renders, (str, bytes, bytearray)) or not renders:
        raise ValueError("empty_renders")
    normalized: list[dict[str, Any]] = []
    slugs: set[str] = set()
    for item in renders:
        if not isinstance(item, Mapping):
            raise ValueError("render_item_must_be_mapping")
        slug = _non_empty_str(item.get("episode_slug"))
        aspect = _non_empty_str(item.get("aspect"))
        if slug is None:
            raise ValueError("missing_episode_slug")
        if aspect not in VALID_ASPECTS:
            raise ValueError(f"invalid_aspect:{item.get('aspect')!r}")
        raw_take = item.get("take_id", "")
        raw_sha = item.get("render_sha256", "")
        if not isinstance(raw_take, str) or not isinstance(raw_sha, str):
            raise ValueError("invalid_render_metadata_type")
        slugs.add(slug)
        normalized.append({
            "episode_slug": slug,
            "aspect": aspect,
            "take_id": raw_take.strip(),
            "render_sha256": raw_sha.strip(),
        })
    normalized.sort(key=lambda x: (x["episode_slug"], x["aspect"], x["take_id"], x["render_sha256"]))
    canonical = json.dumps(
        {"cell_id": clean_cell_id, "partition": partition, "renders": normalized},
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    digest = hashlib.sha256(canonical).hexdigest()
    pairs = tuple(
        (r["episode_slug"], json.dumps(r, sort_keys=True, separators=(",", ":")))
        for r in normalized
    )
    return TraceCell(
        cell_id=clean_cell_id,
        partition=partition,
        episode_slugs=tuple(sorted(slugs)),
        records=pairs,
        sha256=digest,
    )


def verify_no_episode_leakage(
    dev_cell: TraceCell,
    held_out_cell: TraceCell,
) -> bool:
    """Fail closed if any episode_slug (case-insensitive) or non-empty render_sha256 overlaps."""
    if dev_cell.partition != "dev" or held_out_cell.partition != "held_out_final":
        raise ValueError("unexpected_cell_partitions")
    dev_slugs = {s.casefold() for s in dev_cell.episode_slugs}
    held_slugs = {s.casefold() for s in held_out_cell.episode_slugs}
    overlap = dev_slugs.intersection(held_slugs)
    if overlap:
        raise ValueError(f"episode_leakage:{','.join(sorted(overlap))}")

    def _render_hashes(cell: TraceCell) -> set[str]:
        hashes: set[str] = set()
        for _, payload_str in cell.records:
            rec = json.loads(payload_str)
            sha = str(rec.get("render_sha256") or "").strip().lower()
            if sha:
                hashes.add(sha)
        return hashes

    sha_overlap = _render_hashes(dev_cell).intersection(_render_hashes(held_out_cell))
    if sha_overlap:
        raise ValueError(f"render_sha256_leakage:{','.join(sorted(sha_overlap))}")
    return True


def _finite_float(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    val = float(value)
    return val if math.isfinite(val) else None


def evaluate_studio_trace_span(span: Mapping[str, Any]) -> dict[str, Any]:
    """Evaluate a studio render trace span against Formula v9.3 and calibrated judge rules."""
    status = span.get("status", "scored")
    if not isinstance(status, str) or status not in VALID_EVAL_STATES:
        raise ValueError(f"invalid_eval_state:{status}")
    if status != "scored":
        return {"status": status, "passed": False, "score": None, "reasons": [status]}

    reasons: list[str] = []
    lufs = _finite_float(span.get("integrated_lufs"))
    if lufs is None or abs(lufs - TARGET_INTEGRATED_LUFS) > LUFS_TOLERANCE_DB:
        reasons.append("lufs_out_of_range")

    true_peak = _finite_float(span.get("true_peak_dbtp"))
    if true_peak is None or true_peak > MAX_TRUE_PEAK_DBTP:
        reasons.append("true_peak_exceeded")

    vram_mib = _finite_float(span.get("vram_peak_mib"))
    if vram_mib is None or vram_mib < 0 or vram_mib > VRAM_LIMIT_MIB:
        reasons.append("vram_budget_exceeded")

    raw_palette = span.get("palette_hexes", ())
    if isinstance(raw_palette, (str, bytes, bytearray)) or not isinstance(raw_palette, Sequence):
        reasons.append("invalid_palette_hexes")
    else:
        palette = [c.strip().lower() for c in raw_palette if isinstance(c, str)]
        if len(palette) != len(raw_palette):
            reasons.append("invalid_palette_hexes")
        elif BANNED_LEGACY_HEX.lower() in palette:
            reasons.append("banned_legacy_blue")

    raw_audio = span.get("audio_filters", ())
    if isinstance(raw_audio, (str, bytes, bytearray)) or not isinstance(raw_audio, Sequence):
        reasons.append("missing_deep_filter")
        reasons.append("missing_alimiter_level_0")
    else:
        if not all(isinstance(x, str) for x in raw_audio):
            reasons.append("invalid_audio_filters")
        audio_chain = [x.strip().lower() for x in raw_audio if isinstance(x, str)]
        if not any("deep-filter" in f for f in audio_chain):
            reasons.append("missing_deep_filter")
        if not any("alimiter" in f and "level=0" in f for f in audio_chain):
            reasons.append("missing_alimiter_level_0")

    captions = span.get("bilingual_caption_spans", ())
    if isinstance(captions, (str, bytes, bytearray)) or not isinstance(captions, Sequence) or not captions:
        reasons.append("missing_caption_spans")
    else:
        for cap in captions:
            if (
                not isinstance(cap, Mapping)
                or _non_empty_str(cap.get("ar_text")) is None
                or _non_empty_str(cap.get("en_text")) is None
            ):
                reasons.append("incomplete_bilingual_caption")
                break
            if _non_empty_str(cap.get("evidence_span_id")) is None:
                reasons.append("ungrounded_caption_span")
                break

    passed = len(reasons) == 0
    score = 1.0 if passed else max(0.0, round(1.0 - 0.15 * len(reasons), 4))
    return {"status": "scored", "passed": passed, "score": score, "reasons": reasons}


def compute_paired_adapter_delta(
    baseline_rows: Sequence[Mapping[str, Any]],
    candidate_rows: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Compute paired score delta excluding token_exhausted, score_error, error, and abstained rows."""
    base_map: dict[str, Mapping[str, Any]] = {}
    for r in baseline_rows:
        rid = _non_empty_str(r.get("row_id"))
        if rid is None:
            raise ValueError("missing_row_id")
        if rid in base_map:
            raise ValueError(f"duplicate_baseline_row_id:{rid}")
        base_map[rid] = r

    cand_map: dict[str, Mapping[str, Any]] = {}
    for r in candidate_rows:
        rid = _non_empty_str(r.get("row_id"))
        if rid is None:
            raise ValueError("missing_row_id")
        if rid in cand_map:
            raise ValueError(f"duplicate_candidate_row_id:{rid}")
        cand_map[rid] = r

    deltas: list[float] = []
    excluded_cell_ids: list[str] = []
    excluded: dict[str, int] = {
        "token_exhausted": 0,
        "score_error": 0,
        "error": 0,
        "abstained": 0,
    }
    common_ids = sorted(set(base_map).intersection(cand_map))
    for row_id in common_ids:
        b_state = base_map[row_id].get("status", "error")
        c_state = cand_map[row_id].get("status", "error")
        if not isinstance(b_state, str) or not isinstance(c_state, str):
            raise ValueError("unknown_row_state")
        if b_state not in VALID_EVAL_STATES or c_state not in VALID_EVAL_STATES:
            raise ValueError("unknown_row_state")
        if b_state != "scored" or c_state != "scored":
            excluded_cell_ids.append(row_id)
            for st in (b_state, c_state):
                if st in excluded:
                    excluded[st] += 1
            continue
        b_score = _finite_float(base_map[row_id].get("score"))
        c_score = _finite_float(cand_map[row_id].get("score"))
        if b_score is None or c_score is None:
            raise ValueError(f"non_finite_score:{row_id}")
        deltas.append(c_score - b_score)

    mean_delta: float | None = round(sum(deltas) / len(deltas), 6) if deltas else None
    return {
        "paired_scored_count": len(deltas),
        "mean_delta": mean_delta,
        "excluded_counts": excluded,
        "excluded_cell_ids": excluded_cell_ids,
        "unmatched_baseline_count": len(set(base_map) - set(cand_map)),
        "unmatched_candidate_count": len(set(cand_map) - set(base_map)),
    }


def export_trace_cell_manifest(
    cell: TraceCell,
    out_path: Path,
    *,
    overwrite: bool = False,
) -> Path:
    """Atomically write an immutable TraceCell JSON manifest, refusing symlinks and TOCTOU overwrites."""
    target = Path(os.path.abspath(str(out_path)))
    if brand_overlay_paths.has_symlink_component(target):
        raise ValueError(f"refusing_symlink_target:{target}")
    if target.exists():
        st = os.lstat(target)
        if not stat.S_ISREG(st.st_mode):
            raise ValueError(f"refusing_non_regular_target:{target}")
        if not overwrite:
            raise FileExistsError(f"immutable_trace_cell_exists:{target}")
    target.parent.mkdir(parents=True, exist_ok=True)
    if brand_overlay_paths.has_symlink_component(target.parent):
        raise ValueError(f"refusing_symlink_parent:{target.parent}")
    payload = json.dumps(cell.to_dict(), indent=2, sort_keys=True, ensure_ascii=False, allow_nan=False) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=".tracecell.", suffix=".tmp", dir=str(target.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(payload)
            fh.flush()
            os.fsync(fh.fileno())
        if overwrite:
            os.replace(tmp_name, target)
            tmp_name = ""
        else:
            # Atomic EEXIST creation without following a dangling leaf symlink
            os.link(tmp_name, target)
    finally:
        if tmp_name:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
    return Path(out_path)
