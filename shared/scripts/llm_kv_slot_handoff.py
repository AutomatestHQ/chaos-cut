#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Warm LLM prefix-slot parking & GPU stage handoff planner for ChaosCut (#NSP-CUT-E1).

Clean-room pure-stdlib planner for multi-episode bilingual caption/translation
batches on shared workstation GPUs:
  1. Prefix-slot lease table (96 B entry overhead, <= 2048 MiB host-RAM cap
     preventing 20+ GiB pinned-embedding traps) with deterministic LRU eviction
     before GPU ASR, TTS, or dereverb media stages (<= 4740 MiB VRAM cap).
  2. Longest-common-prefix token reuse & OECP-1 descriptor SHA-256 check across
     episode glossary turns.
  3. Verify-row cost-inequality batch decode arbitrator yielding EXIT_YIELD_NATIVE
     (75) when resident native MTP is active or VRAM is reserved for media jobs.
"""
from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
import hashlib
import json
import math
from typing import Any, Sequence

SCHEMA = "chaoscut-kv-lease/1"
ENTRY_OVERHEAD_BYTES = 96
DEFAULT_BYTES_PER_TOKEN = 4
MAX_HOST_PARKED_MIB = 2048
MAX_SHARED_VRAM_MIB = 4740
EXIT_YIELD_NATIVE = 75


@dataclass(frozen=True)
class ParkedPrefixSlot:
    slot_id: str
    descriptor_sha256: str
    token_ids: tuple[int, ...]
    kv_bytes: int

    @property
    def total_bytes(self) -> int:
        return ENTRY_OVERHEAD_BYTES + self.kv_bytes + len(self.token_ids) * DEFAULT_BYTES_PER_TOKEN


def compute_descriptor_sha256(
    *,
    model_id: str,
    quant_codec: str,
    rope_style: str,
    vocab_sha256: str,
    recurrent_gdn_layers: int = 0,
) -> str:
    """Canonical SHA-256 fingerprint for cross-turn KV/recurrent slot reuse."""
    payload = {
        "model_id": model_id,
        "quant_codec": quant_codec,
        "recurrent_gdn_layers": int(recurrent_gdn_layers),
        "rope_style": rope_style,
        "vocab_sha256": vocab_sha256,
    }
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def measure_prefix_reuse(
    parked_tokens: Sequence[int],
    request_tokens: Sequence[int],
    *,
    parked_descriptor_sha: str,
    request_descriptor_sha: str,
) -> dict[str, Any]:
    """Compute exact token-prefix match length and reuse ratio when descriptors match."""
    if not parked_descriptor_sha or parked_descriptor_sha != request_descriptor_sha:
        return {"compatible": False, "reused_tokens": 0, "reuse_ratio": 0.0, "reason": "DESCRIPTOR_MISMATCH"}
    if not request_tokens:
        return {"compatible": True, "reused_tokens": 0, "reuse_ratio": 0.0, "reason": "EMPTY_REQUEST"}
    limit = min(len(parked_tokens), len(request_tokens))
    matched = 0
    while matched < limit and parked_tokens[matched] == request_tokens[matched]:
        matched += 1
    ratio = matched / len(request_tokens)
    return {
        "compatible": True,
        "reused_tokens": matched,
        "reuse_ratio": round(ratio, 6),
        "reason": "OK",
    }


class PrefixSlotLeaseTable:
    """Bounded host-RAM prefix-slot parking table with LRU media-stage eviction."""

    def __init__(self, max_host_mib: int = MAX_HOST_PARKED_MIB) -> None:
        self.max_host_bytes = max_host_mib * 1024 * 1024
        self._slots: OrderedDict[str, ParkedPrefixSlot] = OrderedDict()

    @property
    def used_bytes(self) -> int:
        return sum(s.total_bytes for s in self._slots.values())

    def park(self, slot: ParkedPrefixSlot) -> tuple[bool, str]:
        if slot.total_bytes > self.max_host_bytes:
            return False, "HOST_PREFIX_CAP_EXCEEDED"
        if slot.slot_id in self._slots:
            del self._slots[slot.slot_id]
        while self._slots and self.used_bytes + slot.total_bytes > self.max_host_bytes:
            self._slots.popitem(last=False)
        self._slots[slot.slot_id] = slot
        return True, "PARKED"

    def touch(self, slot_id: str) -> ParkedPrefixSlot | None:
        slot = self._slots.get(slot_id)
        if slot is not None:
            self._slots.move_to_end(slot_id)
        return slot

    def evict_for_media_stage(
        self,
        *,
        resident_llm_vram_mib: int,
        media_stage_vram_mib: int,
        vram_cap_mib: int = MAX_SHARED_VRAM_MIB,
    ) -> dict[str, Any]:
        """Determine whether resident LLM KV slots must drain before ASR/TTS/dereverb."""
        if resident_llm_vram_mib < 0 or media_stage_vram_mib < 0:
            raise ValueError("VRAM figures must be non-negative")
        combined = resident_llm_vram_mib + media_stage_vram_mib
        if combined <= vram_cap_mib:
            return {"evict_vram_slots": False, "parked_slots": len(self._slots), "combined_vram_mib": combined}
        return {
            "evict_vram_slots": True,
            "parked_slots": len(self._slots),
            "combined_vram_mib": combined,
            "overflow_mib": combined - vram_cap_mib,
        }


def plan_batch_caption_decode(
    *,
    plain_step_ms: float,
    verify_step_ms: float,
    expected_accepted: float,
    draft_overhead_delta: float = 0.05,
    native_mtp_active: bool = True,
    llm_vram_mib: int = 4100,
    media_reserved_vram_mib: int = 0,
    vram_cap_mib: int = MAX_SHARED_VRAM_MIB,
) -> dict[str, Any]:
    """Select native MTP vs external speculative decode under shared-GPU VRAM caps."""
    if llm_vram_mib + media_reserved_vram_mib > vram_cap_mib:
        return {"mode": "yield", "exit_code": EXIT_YIELD_NATIVE, "reason": "SHARED_VRAM_CAP_EXCEEDED"}
    if native_mtp_active:
        return {"mode": "native_mtp", "exit_code": EXIT_YIELD_NATIVE, "reason": "YIELD_TO_NATIVE_MTP"}
    if plain_step_ms <= 0 or verify_step_ms <= 0 or not math.isfinite(plain_step_ms):
        return {"mode": "native", "exit_code": EXIT_YIELD_NATIVE, "reason": "INVALID_TIMING"}
    c_w = verify_step_ms / plain_step_ms
    threshold = c_w - 1.0 + draft_overhead_delta
    if expected_accepted <= threshold:
        return {"mode": "native", "exit_code": EXIT_YIELD_NATIVE, "reason": "COST_INEQUALITY_UNPROFITABLE"}
    speedup = (1.0 + expected_accepted) / (1.0 + c_w - 1.0 + draft_overhead_delta)
    return {"mode": "splice", "exit_code": 0, "speedup": round(speedup, 4), "reason": "DRAFT_PROFITABLE"}
