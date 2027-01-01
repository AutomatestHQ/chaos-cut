# SPDX-License-Identifier: Apache-2.0
"""Idempotent studio render interrupt ledger, MCP circuit breaker, and CalVer/SemVer pin gate."""
from __future__ import annotations

from dataclasses import dataclass, field
import json
import math
from pathlib import Path
import re
import sys
from typing import Sequence

_SCRIPTS_DIR = str(Path(__file__).resolve().parent)
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

import house_standards  # noqa: E402

RENDER_STAGES = (
    "ingest",
    "dereverb",
    "plate_cleanup",
    "remotion_render",
    "loudness_master",
    "publish_gate",
)
MAX_FETCH_DEADLINE_S = 60.0
MAX_COMPRESSED_FETCH_BYTES = 65_536
MAX_CONCURRENT_FETCHES = 4
CALVER_RE = re.compile(r"\A20\d{2}\.")
SEMVER_RE = re.compile(r"\A([0-9]|[1-9][0-9])\.\d+\.\d+\Z")
REVERSE_DNS_RE = re.compile(r"\A[a-z0-9-]+(\.[a-z0-9-]+)+/[a-z0-9._-]+\Z")

LUFS_TARGET = float(house_standards.get("loudness.integrated_lufs"))
TP_MAX = float(house_standards.get("loudness.true_peak_max_dbtp"))
LUFS_TOLERANCE = 0.5
_VALID_BREAKER_STATES = frozenset({"CLOSED", "OPEN", "HALF_OPEN"})
_FORBIDDEN_REVIVAL_KEYS = frozenset({"__class__", "__type__", "__reduce__", "__module__", "lc"})


def _is_finite_number(value: object) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
    )


def _validate_stage_and_key(stage: str, idempotency_key: str) -> None:
    if stage not in RENDER_STAGES:
        raise ValueError(f"Unknown render stage: {stage}")
    if not isinstance(idempotency_key, str) or not idempotency_key.strip():
        raise ValueError("idempotency_key must be a non-empty string")


@dataclass
class RenderInterruptLedger:
    completed_stages: dict[str, str] = field(default_factory=dict)

    def can_dispatch(self, stage: str, idempotency_key: str) -> bool:
        _validate_stage_and_key(stage, idempotency_key)
        existing = self.completed_stages.get(stage)
        if existing == idempotency_key:
            return False
        return True

    def mark_complete(self, stage: str, idempotency_key: str) -> None:
        _validate_stage_and_key(stage, idempotency_key)
        self.completed_stages[stage] = idempotency_key

    def to_json(self) -> str:
        """Serialize ledger strictly as plain JSON (no pickle/msgpack/class revival)."""
        return json.dumps(
            {"schema": "chaoscut.render_interrupt_ledger.v1", "completed_stages": dict(self.completed_stages)},
            sort_keys=True,
        )

    @classmethod
    def from_json(cls, payload: str) -> RenderInterruptLedger:
        """Deserialize plain JSON checkpoint ledger, failing closed on revival keys or invalid stages."""
        raw = json.loads(payload)
        if not isinstance(raw, dict):
            raise ValueError("Checkpoint payload must be a JSON object")
        if _FORBIDDEN_REVIVAL_KEYS.intersection(raw):
            raise ValueError("Checkpoint payload contains forbidden revival keys")
        stages = raw.get("completed_stages")
        if not isinstance(stages, dict) or _FORBIDDEN_REVIVAL_KEYS.intersection(stages):
            raise ValueError("completed_stages must be a plain stage-to-key mapping")
        cleaned: dict[str, str] = {}
        for stage, key in stages.items():
            if not isinstance(stage, str) or not isinstance(key, str):
                raise ValueError("completed_stages keys and values must be strings")
            _validate_stage_and_key(stage, key)
            cleaned[stage] = key
        return cls(completed_stages=cleaned)


@dataclass
class PerToolCircuitBreaker:
    failure_threshold: int = 3
    consecutive_failures: int = 0
    state: str = "CLOSED"

    def __post_init__(self) -> None:
        if isinstance(self.failure_threshold, bool) or not isinstance(self.failure_threshold, int) or self.failure_threshold <= 0:
            raise ValueError("failure_threshold must be a positive integer")
        if isinstance(self.consecutive_failures, bool) or not isinstance(self.consecutive_failures, int) or self.consecutive_failures < 0:
            raise ValueError("consecutive_failures must be a non-negative integer")
        if self.state not in _VALID_BREAKER_STATES:
            raise ValueError(f"Invalid circuit breaker state: {self.state}")

    def allow_call(self) -> bool:
        return self.state in ("CLOSED", "HALF_OPEN")

    def record_success(self) -> None:
        self.consecutive_failures = 0
        self.state = "CLOSED"

    def record_failure(self) -> None:
        self.consecutive_failures += 1
        if self.state == "HALF_OPEN" or self.consecutive_failures >= self.failure_threshold:
            self.state = "OPEN"

    def try_half_open(self) -> None:
        if self.state == "OPEN":
            self.state = "HALF_OPEN"


def validate_fetch_guard(deadline_s: float, compressed_bytes: int, active_concurrency: int) -> list[str]:
    """Remediate GHSA-hv7x-73r7-c6pf and GHSA-3xw7-4r9f-3qf8 gzip bomb / DoS traps."""
    errors: list[str] = []
    if not _is_finite_number(deadline_s) or float(deadline_s) <= 0.0 or float(deadline_s) > MAX_FETCH_DEADLINE_S:
        errors.append("FETCH_DEADLINE_EXCEEDED")
    if (
        isinstance(compressed_bytes, bool)
        or not isinstance(compressed_bytes, int)
        or compressed_bytes < 0
        or compressed_bytes > MAX_COMPRESSED_FETCH_BYTES
    ):
        errors.append("FETCH_COMPRESSED_CAP_EXCEEDED")
    if (
        isinstance(active_concurrency, bool)
        or not isinstance(active_concurrency, int)
        or active_concurrency < 1
        or active_concurrency > MAX_CONCURRENT_FETCHES
    ):
        errors.append("FETCH_CONCURRENCY_EXCEEDED")
    return errors


def verify_server_json_pin(server_name: str, previous_version: str, candidate_version: str) -> dict[str, object]:
    """Validate reverse-DNS name and reject npm CalVer (2026.x) -> SemVer (2.x) downgrade trap."""
    if not isinstance(server_name, str) or not REVERSE_DNS_RE.fullmatch(server_name):
        return {"ok": False, "reason": "INVALID_REVERSE_DNS_NAME"}
    if (
        not isinstance(previous_version, str)
        or not isinstance(candidate_version, str)
        or not previous_version.strip()
        or not candidate_version.strip()
        or any(ch.isspace() for ch in previous_version)
        or any(ch.isspace() for ch in candidate_version)
    ):
        return {"ok": False, "reason": "INVALID_VERSION_PIN"}
    if CALVER_RE.match(previous_version) and SEMVER_RE.fullmatch(candidate_version):
        return {"ok": False, "reason": "CALVER_TO_SEMVER_DOWNGRADE_TRAP"}
    return {"ok": True, "reason": "PIN_OK"}


def validate_shorts_contract(
    center_xy: tuple[int, int],
    lufs: float,
    true_peak_dbtp: float,
) -> bool:
    """Verify symmetric (540, 960) 9:16 stage and house loudness integrated LUFS / true-peak ceiling."""
    if not _is_finite_number(lufs) or not _is_finite_number(true_peak_dbtp):
        return False
    if not isinstance(center_xy, tuple) or len(center_xy) != 2:
        return False
    cx, cy = center_xy
    if isinstance(cx, bool) or isinstance(cy, bool):
        return False
    return (
        (cx, cy) == (540, 960)
        and abs(float(lufs) - LUFS_TARGET) <= LUFS_TOLERANCE
        and float(true_peak_dbtp) <= TP_MAX
    )


def summarize_stage_order(stages: Sequence[str]) -> bool:
    return tuple(stages) == RENDER_STAGES
