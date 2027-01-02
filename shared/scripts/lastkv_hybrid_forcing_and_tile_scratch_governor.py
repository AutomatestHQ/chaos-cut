#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Clean-room Hybrid-Forcing, O(1) tile scratch, and tail-view shot governor for ChaosCut Formula v9.3.

Distills clean-room mathematical concepts from LastKV video/cache design (+0 deps, 0 copied lines)
while enforcing Cloud-VM CPU failover (0 MiB VRAM), symmetric (540, 960) 9:16 framing,
alimiter level=0 (house loudness & true-peak targets from shared/house-standards.json),
and strict global-YouTube quarantine of LastKV-H3 / DL3DV / Objaverse.
"""
from __future__ import annotations

from dataclasses import dataclass
import math
from pathlib import Path
import sys
from typing import Any

_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)
import house_standards  # noqa: E402

HOUSE_INTEGRATED_LUFS: float = float(house_standards.get("loudness.integrated_lufs"))
HOUSE_TRUE_PEAK_MAX_DBTP: float = float(house_standards.get("loudness.true_peak_max_dbtp"))

MAX_AKV_TILE_TOKENS = 16_384
CLEAN_CONTEXT_T = 0.999
CANONICAL_9_16_CENTER = (540.0, 960.0)
QUARANTINED_MEDIA_CHECKPOINTS = frozenset({
    "lastkv-h3",
    "zefancai/lastkv-h3",
    "minimax-h3",
    "fasth3-omni",
    "lastkv-nvs-dl3dv",
    "zefancai/lastkv-nvs-dl3dv",
    "lastkv-nvs-objaverse",
    "zefancai/lastkv-nvs-objaverse",
})


def compute_chunk_blend_alpha(logit: float, temperature: float = 1.0) -> float:
    """Temperature-annealed sigmoid gate (`T = max(temperature, 1e-4)`)."""
    if isinstance(logit, bool) or isinstance(temperature, bool):
        raise ValueError("logit and temperature must be finite real numbers")
    lv = float(logit)
    tv = float(temperature)
    if not (math.isfinite(lv) and math.isfinite(tv)) or tv < 0.0:
        raise ValueError("logit must be finite and temperature must be finite and >= 0")
    t_eff = max(tv, 1e-4)
    x = max(-60.0, min(60.0, lv / t_eff))
    return 1.0 / (1.0 + math.exp(-x))


def _is_strict_int(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool)


@dataclass
class EphemeralTailShotCache:
    """Models StaticLastKVCache.write_tail_view() for non-mutating shot candidate previews."""

    committed_tokens: int
    max_seq_tokens: int

    def __post_init__(self) -> None:
        if not (_is_strict_int(self.committed_tokens) and _is_strict_int(self.max_seq_tokens)):
            raise ValueError("token counts must be integers")
        if self.committed_tokens < 0 or self.max_seq_tokens <= 0 or self.committed_tokens > self.max_seq_tokens:
            raise ValueError("invalid committed_tokens or max_seq_tokens")

    def preview_tail_shot(self, candidate_shot_tokens: int) -> dict[str, int | bool]:
        if not _is_strict_int(candidate_shot_tokens) or candidate_shot_tokens <= 0:
            raise ValueError("candidate_shot_tokens must be positive")
        end_pos = self.committed_tokens + candidate_shot_tokens
        if end_pos > self.max_seq_tokens:
            raise ValueError("Tail preview exceeds preallocated sequence horizon")
        return {
            "committed_before": self.committed_tokens,
            "transient_tail_end": end_pos,
            "committed_after": self.committed_tokens,
            "cursor_mutated": False,
        }

    def commit_shot(self, shot_tokens: int) -> int:
        if not _is_strict_int(shot_tokens) or shot_tokens <= 0 or self.committed_tokens + shot_tokens > self.max_seq_tokens:
            raise ValueError("Invalid commit shot token count")
        self.committed_tokens += shot_tokens
        return self.committed_tokens


def plan_hybrid_forcing_and_tile_episode(
    *,
    num_clean_chunks: int,
    num_noisy_chunks: int,
    tokens_per_chunk: int,
    tile_scratch_tokens: int = MAX_AKV_TILE_TOKENS,
    checkpoint_id: str = "chaoscut-cleanroom-cpu",
    execution_mode: str = "cloud_cpu_failover",
    gpu_vram_mib: int = 0,
    canvas_center: tuple[float, float] = CANONICAL_9_16_CENTER,
    alimiter_level: int = 0,
    video_codec_remux: str = "copy",
    lufs_integrated: float | None = None,
    true_peak_dbtp: float | None = None,
) -> dict[str, Any]:
    """Validate Formula v9.3 long-horizon shot plan and O(1) tile scratchpad bounds."""
    if (
        not _is_strict_int(num_clean_chunks)
        or not _is_strict_int(num_noisy_chunks)
        or not _is_strict_int(tokens_per_chunk)
        or num_clean_chunks < 1
        or num_noisy_chunks < 1
        or tokens_per_chunk <= 0
    ):
        raise ValueError("Chunk counts and tokens_per_chunk must be integers >= 1")
    lufs = HOUSE_INTEGRATED_LUFS if lufs_integrated is None else lufs_integrated
    tp = HOUSE_TRUE_PEAK_MAX_DBTP if true_peak_dbtp is None else true_peak_dbtp
    reasons: list[str] = []
    norm_ckpt = checkpoint_id.strip().lower()
    if any(q in norm_ckpt for q in QUARANTINED_MEDIA_CHECKPOINTS):
        reasons.append(f"QUARANTINED_MEDIA_CHECKPOINT:{checkpoint_id}")
    valid_tile = _is_strict_int(tile_scratch_tokens) and 0 < tile_scratch_tokens <= MAX_AKV_TILE_TOKENS
    if not valid_tile:
        reasons.append(f"TILE_SCRATCH_OUT_OF_O1_BOUNDS:{tile_scratch_tokens}")
    if not _is_strict_int(gpu_vram_mib) or gpu_vram_mib < 0 or (execution_mode == "cloud_cpu_failover" and gpu_vram_mib != 0):
        reasons.append("CLOUD_CPU_FAILOVER_REQUIRES_ZERO_VRAM")
    if (
        len(canvas_center) != 2
        or not all(not isinstance(c, bool) and math.isfinite(float(c)) for c in canvas_center)
        or (float(canvas_center[0]), float(canvas_center[1])) != CANONICAL_9_16_CENTER
    ):
        reasons.append(f"ASYMMETRIC_9_16_CENTER:{canvas_center}")
    if not _is_strict_int(alimiter_level) or alimiter_level != 0 or video_codec_remux != "copy":
        reasons.append("FORMULA_V93_AUDIO_REMUX_VIOLATION")
    if (
        isinstance(lufs, bool)
        or isinstance(tp, bool)
        or not math.isfinite(float(lufs))
        or not math.isfinite(float(tp))
        or abs(float(lufs) - HOUSE_INTEGRATED_LUFS) > 0.3
        or float(tp) > HOUSE_TRUE_PEAK_MAX_DBTP
    ):
        reasons.append("LOUDNESS_OR_TRUE_PEAK_OUT_OF_HOUSE_SPEC")

    total_tokens = (num_clean_chunks + num_noisy_chunks) * tokens_per_chunk
    tile_passes = math.ceil(total_tokens / tile_scratch_tokens) if valid_tile else 0
    return {
        "ok": len(reasons) == 0,
        "reasons": reasons,
        "clean_context_t": CLEAN_CONTEXT_T,
        "total_tokens": total_tokens,
        "o1_tile_scratch_tokens": tile_scratch_tokens,
        "tile_passes": tile_passes,
    }
