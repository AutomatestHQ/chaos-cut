#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Clean-room Render-Pipeline Ontology & Causal QA RCA Engine (Wave ODO).

Zero external dependencies (Python stdlib only). Modeled on public W3C
standards (RDF 1.1, OWL 2, SHACL, PROV-O) with zero copied upstream lines.
Reads canonical loudness and (540, 960) stage targets from shared/house-standards.json.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
import html
import math
from pathlib import Path
import re
import sys
from types import MappingProxyType
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Set, Tuple

_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)
import house_standards  # noqa: E402

FAST_HORIZON_MS = 10 * 60 * 1000
SLOW_HORIZON_MS = 6 * 60 * 60 * 1000

VALID_NODE_TYPES: Set[str] = {
    "cut:Episode",
    "cut:Stage",
    "cut:Asset",
    "cut:ComputeProfile",
    "cut:QaSignal",
    "cut:StageChange",
}

VALID_STAGES: Set[str] = {
    "ingest",
    "studio-dereverb",
    "4-zone-hd-cleanup",
    "remotion-render",
    "loudness-master",
    "publish-gate",
}

VALID_COMPUTE_PROFILES: Set[str] = {"workstation-native-gpu", "cloud-vm-cpu"}

_LOUD_CFG = house_standards.get("loudness")
_STAGE_CFG = house_standards.get("framing.screen_center_1080x1920")

STUDIO_TARGETS: Mapping[str, Any] = MappingProxyType(
    {
        "dereverb_limiter": f"alimiter level={int(bool(_LOUD_CFG['alimiter_auto_level']))}",
        "target_lufs": float(_LOUD_CFG["integrated_lufs"]),
        "max_true_peak_dbtp": float(_LOUD_CFG["true_peak_max_dbtp"]),
        "publish_gate_points": 17,
        "publish_gate_checks": 143,
        "remotion_center": (int(_STAGE_CFG["target_cx_px"]), int(_STAGE_CFG["target_cy_px"])),
    }
)

_TECH_TOKEN_RE = re.compile(
    r"(?<![A-Za-z0-9_])("
    r"alimiter\s+level=\d+"
    r"|z=-?\d+(?:\.\d+)?"
    r"|[A-Za-z0-9_.-]+(?:_[A-Za-z0-9_.-]+)+"
    r"|(?:-?\d+(?:\.\d+)?)\s*(?:LUFS|dBTP|fps|ms|s|Hz)"
    r"|workstation-native-gpu|cloud-vm-cpu|17-point|143-check|PROV-O|SHACL|cut:[A-Za-z]+"
    r")(?![A-Za-z0-9_])"
)


class ShaclValidationError(ValueError):
    """Raised when a fact fails write-time SHACL-Lite validation."""


class EvidenceLeakError(AssertionError):
    """Raised when a post-T0 canary leaks or an unknown evidence ID is cited."""


@dataclass(frozen=True)
class TypedFact:
    """Bi-temporal PROV-O fact with strict write-time datatype guarantees."""

    fact_id: str
    node_type: str
    subject_id: str
    episode_id: str
    stage: str
    compute_profile: str
    occurred_ms: int
    ingested_ms: int
    available_ms: int
    provenance: str
    metric_name: str = ""
    metric_value: Optional[float] = None
    summary: str = ""
    is_canary: bool = False
    metadata: Dict[str, Any] = field(default_factory=dict)


def _is_strict_int(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool)


def _is_strict_float(val: Any) -> bool:
    if not isinstance(val, (int, float)) or isinstance(val, bool):
        return False
    try:
        return math.isfinite(float(val))
    except OverflowError:
        return False


def _freeze_value(val: Any, _seen: Optional[Set[int]] = None, _depth: int = 0) -> Any:
    if _depth > 64:
        raise ShaclValidationError("metadata nesting depth exceeds 64")
    if _seen is None:
        _seen = set()
    if isinstance(val, Mapping):
        cid = id(val)
        if cid in _seen:
            raise ShaclValidationError("Cyclic metadata container rejected")
        _seen.add(cid)
        try:
            return MappingProxyType({k: _freeze_value(v, _seen, _depth + 1) for k, v in val.items()})
        finally:
            _seen.discard(cid)
    if isinstance(val, (list, tuple)):
        cid = id(val)
        if cid in _seen:
            raise ShaclValidationError("Cyclic metadata container rejected")
        _seen.add(cid)
        try:
            return tuple(_freeze_value(item, _seen, _depth + 1) for item in val)
        finally:
            _seen.discard(cid)
    if isinstance(val, set):
        return frozenset(_freeze_value(item, _seen, _depth + 1) for item in val)
    if isinstance(val, (bytearray, memoryview)):
        return bytes(val)
    return val


def validate_fact_or_raise(fact: TypedFact) -> None:
    """SHACL-Lite write-time gate blocking string-typed floats, booleans, and bad clocks."""
    if not isinstance(fact.fact_id, str) or not fact.fact_id.strip():
        raise ShaclValidationError("fact_id must be a non-empty string")
    if fact.node_type not in VALID_NODE_TYPES:
        raise ShaclValidationError(f"Unsupported node_type: {fact.node_type}")
    if (
        not isinstance(fact.subject_id, str)
        or not fact.subject_id.strip()
        or not isinstance(fact.episode_id, str)
        or not fact.episode_id.strip()
    ):
        raise ShaclValidationError("subject_id and episode_id are required")
    if fact.stage not in VALID_STAGES:
        raise ShaclValidationError(f"Unknown studio stage: {fact.stage}")
    if fact.compute_profile not in VALID_COMPUTE_PROFILES:
        raise ShaclValidationError(f"Unknown compute_profile: {fact.compute_profile}")
    if not isinstance(fact.provenance, str) or not fact.provenance.strip():
        raise ShaclValidationError("provenance is required for PROV-O lineage")
    if not isinstance(fact.is_canary, bool):
        raise ShaclValidationError("is_canary must be a bool")
    if not isinstance(fact.metric_name, str) or not isinstance(fact.summary, str):
        raise ShaclValidationError("metric_name and summary must be strings")
    for label, ts in (
        ("occurred_ms", fact.occurred_ms),
        ("ingested_ms", fact.ingested_ms),
        ("available_ms", fact.available_ms),
    ):
        if not _is_strict_int(ts) or ts < 0:
            raise ShaclValidationError(f"{label} must be a non-negative int")
    if fact.ingested_ms < fact.occurred_ms:
        raise ShaclValidationError("ingested_ms cannot precede occurred_ms")
    if fact.available_ms < fact.ingested_ms:
        raise ShaclValidationError("available_ms cannot precede ingested_ms")
    if fact.metric_value is not None and not _is_strict_float(fact.metric_value):
        raise ShaclValidationError(
            f"metric_value must be finite numeric (got {type(fact.metric_value).__name__})"
        )
    if not isinstance(fact.metadata, Mapping):
        raise ShaclValidationError("metadata must be a mapping")
    for k, v in fact.metadata.items():
        if isinstance(k, str) and k.endswith(("_score", "_ratio", "_lufs", "_dbtp", "_confidence")):
            if not _is_strict_float(v):
                raise ShaclValidationError(f"metadata[{k!r}] must be numeric, got {v!r}")


def _safe_median(values: Sequence[float]) -> float:
    ordered = sorted(values)
    mid = len(ordered) // 2
    if len(ordered) % 2 == 1:
        return ordered[mid]
    return 0.5 * ordered[mid - 1] + 0.5 * ordered[mid]


def compute_mad_zscore(
    value: float,
    baseline: Sequence[float],
    noise_floor: float = 0.05,
) -> float:
    """MAD noise-floored anomaly score preventing flat-baseline explosions."""
    if not _is_strict_float(value):
        raise ShaclValidationError(f"value must be finite numeric, got {value!r}")
    if not _is_strict_float(noise_floor) or float(noise_floor) <= 0.0:
        raise ShaclValidationError(f"noise_floor must be finite > 0, got {noise_floor!r}")
    if not baseline:
        return 0.0
    clean_base: List[float] = []
    for item in baseline:
        if not _is_strict_float(item):
            raise ShaclValidationError(f"baseline item must be finite numeric, got {item!r}")
        clean_base.append(float(item))
    med = _safe_median(clean_base)
    abs_devs = []
    for x in clean_base:
        d = x - med
        abs_devs.append(abs(d) if math.isfinite(d) else abs(0.5 * x - 0.5 * med) * 2.0)
    mad = _safe_median(abs_devs)
    scaled_mad = 1.4826 * mad
    scale = scaled_mad if math.isfinite(scaled_mad) and scaled_mad > float(noise_floor) else (
        mad if not math.isfinite(scaled_mad) else float(noise_floor)
    )
    diff = float(value) - med
    if not math.isfinite(diff):
        diff = 0.5 * float(value) - 0.5 * med
        scale = 0.5 * scale
    raw_z = diff / scale
    if not math.isfinite(scaled_mad):
        raw_z /= 1.4826
    if not math.isfinite(raw_z):
        raise ShaclValidationError("Numeric overflow in MAD z-score calculation")
    return round(raw_z, 4)


def isolate_ltr_tokens(text: str) -> str:
    """Escape HTML and wrap mixed Arabic/English technical tokens in <bdi dir=\"ltr\"> tags."""
    safe = html.escape(text, quote=True)
    return _TECH_TOKEN_RE.sub(lambda m: f'<bdi dir="ltr">{m.group(1)}</bdi>', safe)


def verify_evidence_ids(
    cited_ids: Iterable[str],
    allowed_ids: Set[str],
) -> Tuple[List[str], List[str]]:
    """Closed-world Evidence-ID verifier; deduplicates while preserving order."""
    if isinstance(cited_ids, (str, bytes)):
        raise ShaclValidationError("cited_ids must be an iterable of evidence ID strings, not a bare string")
    if isinstance(allowed_ids, (str, bytes)):
        raise ShaclValidationError("allowed_ids must be a set/iterable of evidence ID strings, not a bare string")
    valid: List[str] = []
    hallucinated: List[str] = []
    seen: Set[Any] = set()
    for eid in cited_ids:
        try:
            already = eid in seen
            is_allowed = eid in allowed_ids
        except TypeError as exc:
            raise ShaclValidationError(f"Unhashable evidence ID: {eid!r}") from exc
        if already:
            continue
        seen.add(eid)
        if is_allowed:
            valid.append(eid)
        else:
            hallucinated.append(eid)
    return valid, hallucinated


class RenderPipelineGraph:
    """In-memory bi-temporal knowledge graph for ChaosCut render QA RCA."""

    def __init__(self) -> None:
        self._facts: Dict[str, TypedFact] = {}

    def add_fact(self, fact: TypedFact) -> None:
        validate_fact_or_raise(fact)
        if fact.fact_id in self._facts:
            raise ShaclValidationError(f"Duplicate fact_id rejected: {fact.fact_id}")
        frozen_meta = _freeze_value(fact.metadata)
        self._facts[fact.fact_id] = replace(fact, metadata=frozen_meta)

    def query_as_of_t0(self, episode_id: str, t0_ms: int) -> List[TypedFact]:
        """Return all facts visible as of t0_ms (available_ms <= t0_ms)."""
        if not _is_strict_int(t0_ms) or t0_ms < 0:
            raise ShaclValidationError("t0_ms must be a non-negative int")
        visible = [
            f
            for f in self._facts.values()
            if f.episode_id == episode_id and f.available_ms <= t0_ms and f.occurred_ms <= t0_ms
        ]
        return sorted(visible, key=lambda f: (f.occurred_ms, f.fact_id))

    def assert_no_canary_leak(self, bundle: Sequence[TypedFact], t0_ms: int) -> None:
        """Fail closed if any post-T0 canary or future-clock fact appears in an as-of bundle."""
        if not _is_strict_int(t0_ms) or t0_ms < 0:
            raise ShaclValidationError("t0_ms must be a non-negative int")
        for fact in bundle:
            is_future = fact.available_ms > t0_ms or fact.ingested_ms > t0_ms or fact.occurred_ms > t0_ms
            if fact.is_canary and is_future:
                raise EvidenceLeakError(f"Post-T0 canary leaked: {fact.fact_id}")
            if is_future:
                raise EvidenceLeakError(f"Future fact leaked: {fact.fact_id}")

    def analyze_qa_failure(
        self,
        episode_id: str,
        t0_ms: int,
        baselines: Optional[Mapping[str, Sequence[float]]] = None,
        fast_window_ms: int = FAST_HORIZON_MS,
        slow_window_ms: int = SLOW_HORIZON_MS,
    ) -> Dict[str, Any]:
        """Answer 'what changed before QA failure?' in one as-of T0 bundle."""
        if not _is_strict_int(fast_window_ms) or fast_window_ms < 0:
            raise ShaclValidationError("fast_window_ms must be a non-negative int")
        if not _is_strict_int(slow_window_ms) or slow_window_ms < 0:
            raise ShaclValidationError("slow_window_ms must be a non-negative int")
        baselines = baselines or {}
        bundle = self.query_as_of_t0(episode_id, t0_ms)
        self.assert_no_canary_leak(bundle, t0_ms)

        horizon_ms = max(fast_window_ms, slow_window_ms)
        fast_changes: List[TypedFact] = []
        slow_signals: List[Dict[str, Any]] = []
        profiles_seen: List[str] = []

        for fact in bundle:
            age_ms = t0_ms - fact.occurred_ms
            if 0 <= age_ms <= horizon_ms and fact.compute_profile not in profiles_seen:
                profiles_seen.append(fact.compute_profile)
            if fact.node_type == "cut:StageChange" and 0 <= age_ms <= fast_window_ms:
                fast_changes.append(fact)
            elif fact.node_type == "cut:QaSignal" and 0 <= age_ms <= slow_window_ms:
                score = 0.0
                if fact.metric_value is not None:
                    base = baselines.get(fact.metric_name, [])
                    score = compute_mad_zscore(fact.metric_value, base)
                slow_signals.append(
                    {
                        "fact_id": fact.fact_id,
                        "stage": fact.stage,
                        "metric_name": fact.metric_name,
                        "metric_value": fact.metric_value,
                        "mad_zscore": score,
                        "summary": fact.summary,
                    }
                )

        failover_detected = len(profiles_seen) > 1
        allowed_ids = {f.fact_id for f in bundle}
        return {
            "episode_id": episode_id,
            "t0_ms": t0_ms,
            "allowed_evidence_ids": sorted(allowed_ids),
            "profiles_seen": profiles_seen,
            "failover_detected": failover_detected,
            "fast_changes": [
                {
                    "fact_id": f.fact_id,
                    "stage": f.stage,
                    "compute_profile": f.compute_profile,
                    "summary": f.summary,
                }
                for f in fast_changes
            ],
            "slow_signals": sorted(
                slow_signals, key=lambda s: abs(float(s["mad_zscore"])), reverse=True
            ),
        }

    def compile_explainer_beats(
        self,
        rca_report: Mapping[str, Any],
        cited_evidence_ids: Sequence[str],
    ) -> List[Dict[str, Any]]:
        """Compile verified causal chain into (540, 960)-safe Remotion beats."""
        raw_allowed = rca_report.get("allowed_evidence_ids", [])
        if isinstance(raw_allowed, (str, bytes)):
            raise ShaclValidationError("allowed_evidence_ids must be an iterable of strings, not a bare string")
        allowed = set(raw_allowed)
        valid_ids, hallucinated = verify_evidence_ids(cited_evidence_ids, allowed)
        if hallucinated:
            raise EvidenceLeakError(f"Unverified evidence IDs cited: {hallucinated}")
        valid_set = set(valid_ids)

        cx, cy = STUDIO_TARGETS["remotion_center"]
        beats: List[Dict[str, Any]] = []
        for ch in rca_report.get("fast_changes", []):
            if ch["fact_id"] in valid_set:
                beats.append(
                    {
                        "beat_index": len(beats),
                        "kind": "fast_change",
                        "evidence_id": ch["fact_id"],
                        "anchor_xy": (cx, cy),
                        "text_html": isolate_ltr_tokens(ch["summary"]),
                    }
                )
        for sig in rca_report.get("slow_signals", []):
            if sig["fact_id"] in valid_set:
                beats.append(
                    {
                        "beat_index": len(beats),
                        "kind": "slow_drift",
                        "evidence_id": sig["fact_id"],
                        "anchor_xy": (cx, cy),
                        "text_html": isolate_ltr_tokens(
                            f'{sig["summary"]} ({sig["metric_name"]} z={sig["mad_zscore"]})'
                        ),
                    }
                )
        return beats
