#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Dual-sink continuity governor and async throughput ledger (pure Python stdlib)."""
from __future__ import annotations

from dataclasses import dataclass, field
import math
import re
from typing import Mapping

CAS_SHA256_RE = re.compile(r"\Acas://sha256/[0-9a-f]{64}\Z")


def _is_strict_int(val: object) -> bool:
    return isinstance(val, int) and not isinstance(val, bool)


@dataclass
class DualSinkContinuityGovernor:
    """Pairs a locked global identity sink with a rebound local shot sink."""

    global_identity_sink: str
    kv_recache_overlap_frames: int = 2
    _active_shot_sink: str | None = field(default=None, init=False)
    _memory_cards: dict[str, dict[str, str]] = field(default_factory=dict, init=False)
    _transitions: list[dict[str, object]] = field(default_factory=list, init=False)

    def __post_init__(self) -> None:
        if not isinstance(self.global_identity_sink, str) or not CAS_SHA256_RE.fullmatch(self.global_identity_sink):
            raise ValueError("global_identity_sink must be a valid cas://sha256/<64-hex> URI")
        if not _is_strict_int(self.kv_recache_overlap_frames) or self.kv_recache_overlap_frames < 1:
            raise ValueError("kv_recache_overlap_frames must be >= 1")

    def register_entity_card(self, entity_id: str, anchor_hash: str, label: str) -> None:
        if not isinstance(entity_id, str) or not entity_id.strip():
            raise ValueError("entity_id must be non-empty")
        if not isinstance(anchor_hash, str) or not anchor_hash.strip():
            raise ValueError("anchor_hash must be non-empty")
        if not isinstance(label, str) or not label.strip():
            raise ValueError("label must be non-empty")
        self._memory_cards[entity_id] = {
            "entity_id": entity_id,
            "anchor_hash": anchor_hash,
            "label": label,
            "global_sink": self.global_identity_sink,
        }

    def rebind_shot_sink(self, shot_id: str, local_sink_uri: str, entity_ids: list[str] | None = None) -> dict[str, object]:
        if not isinstance(shot_id, str) or not shot_id.strip():
            raise ValueError("shot_id must be non-empty")
        if not isinstance(local_sink_uri, str) or not CAS_SHA256_RE.fullmatch(local_sink_uri):
            raise ValueError("local_sink_uri must be a valid cas://sha256/<64-hex> URI")
        missing = [e for e in (entity_ids or []) if e not in self._memory_cards]
        if missing:
            raise KeyError(f"missing entity memory cards: {missing}")
        prev = self._active_shot_sink
        self._active_shot_sink = local_sink_uri
        rec = {
            "shot_id": shot_id,
            "global_identity_sink": self.global_identity_sink,
            "prev_shot_sink": prev,
            "local_shot_sink": local_sink_uri,
            "kv_recache_overlap_frames": self.kv_recache_overlap_frames,
            "pre_shot_cards": [self._memory_cards[e] for e in (entity_ids or [])],
        }
        self._transitions.append(rec)
        return rec

    @property
    def transition_count(self) -> int:
        return len(self._transitions)


@dataclass(frozen=True)
class AsyncStageThroughputLedger:
    """Separates stage-1 compute FPS from stage-2 async VAE/mux/dereverb E2E wall FPS."""

    frames: int
    stage1_compute_sec: float
    stage2_async_wall_sec: float
    alimiter_level: int = 0
    cpu_failover_parity_delta: float = 0.0
    max_cpu_parity_delta: float = 0.05

    def evaluate(self) -> dict[str, object]:
        if not _is_strict_int(self.frames) or self.frames <= 0:
            raise ValueError("frames and durations must be positive")
        for label, val in (
            ("stage1_compute_sec", self.stage1_compute_sec),
            ("stage2_async_wall_sec", self.stage2_async_wall_sec),
        ):
            if isinstance(val, bool) or not math.isfinite(float(val)) or float(val) <= 0.0:
                raise ValueError(f"{label} must be finite and positive")
        if (
            isinstance(self.cpu_failover_parity_delta, bool)
            or isinstance(self.max_cpu_parity_delta, bool)
            or not math.isfinite(float(self.cpu_failover_parity_delta))
            or not math.isfinite(float(self.max_cpu_parity_delta))
            or float(self.cpu_failover_parity_delta) < 0.0
            or float(self.max_cpu_parity_delta) < 0.0
        ):
            raise ValueError("parity deltas must be finite and non-negative")

        compute_fps = self.frames / float(self.stage1_compute_sec)
        e2e_wall_fps = self.frames / float(self.stage2_async_wall_sec)
        reasons: list[str] = []
        if not _is_strict_int(self.alimiter_level) or self.alimiter_level != 0:
            reasons.append("ALIMITER_LEVEL_MUST_BE_ZERO")
        if float(self.cpu_failover_parity_delta) > float(self.max_cpu_parity_delta):
            reasons.append("CPU_FAILOVER_PARITY_DRIFT")
        return {
            "compute_fps": round(compute_fps, 3),
            "e2e_wall_fps": round(e2e_wall_fps, 3),
            "async_overlap_ratio": round(e2e_wall_fps / compute_fps, 4),
            "ok": len(reasons) == 0,
            "reasons": reasons,
        }


def validate_dereverb_mux_contract(meta: Mapping[str, object]) -> bool:
    alimiter = meta.get("alimiter_level")
    return _is_strict_int(alimiter) and alimiter == 0 and meta.get("video_codec") == "copy"
