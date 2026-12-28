#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Unit tests for Render-Pipeline Ontology & Causal QA RCA Engine (Wave ODO)."""
from __future__ import annotations

from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT_DIR = str(ROOT / "shared" / "scripts")
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from render_pipeline_ontology_rca import (  # noqa: E402
    EvidenceLeakError,
    RenderPipelineGraph,
    STUDIO_TARGETS,
    ShaclValidationError,
    TypedFact,
    compute_mad_zscore,
    isolate_ltr_tokens,
    verify_evidence_ids,
)


def _fact(
    fact_id: str,
    node_type: str = "cut:StageChange",
    stage: str = "studio-dereverb",
    compute_profile: str = "workstation-native-gpu",
    occurred_ms: int = 1000,
    ingested_ms: int = 1100,
    available_ms: int = 1200,
    metric_name: str = "",
    metric_value=None,
    summary: str = "Applied alimiter level=0",
    is_canary: bool = False,
    metadata=None,
) -> TypedFact:
    return TypedFact(
        fact_id=fact_id,
        node_type=node_type,
        subject_id=f"ep1:{stage}",
        episode_id="ep1",
        stage=stage,
        compute_profile=compute_profile,
        occurred_ms=occurred_ms,
        ingested_ms=ingested_ms,
        available_ms=available_ms,
        provenance="prov:chaos-cut-runner",
        metric_name=metric_name,
        metric_value=metric_value,
        summary=summary,
        is_canary=is_canary,
        metadata=metadata or {},
    )


class TestRenderPipelineOntologyRca(unittest.TestCase):
    def test_studio_targets_loaded_from_house_standards(self) -> None:
        self.assertEqual(STUDIO_TARGETS["dereverb_limiter"], "alimiter level=0")
        self.assertEqual(STUDIO_TARGETS["target_lufs"], -14.0)
        self.assertEqual(STUDIO_TARGETS["max_true_peak_dbtp"], -1.5)
        self.assertEqual(STUDIO_TARGETS["remotion_center"], (540, 960))
        with self.assertRaises(TypeError):
            STUDIO_TARGETS["target_lufs"] = 0.0  # type: ignore[index]

    def test_shacl_rejects_string_float_bool_dup_and_metadata_mutation(self) -> None:
        g = RenderPipelineGraph()
        with self.assertRaises(ShaclValidationError):
            g.add_fact(_fact("f_str", node_type="cut:QaSignal", metric_value="0.92"))
        with self.assertRaises(ShaclValidationError):
            g.add_fact(_fact("f_bool", node_type="cut:QaSignal", metric_value=True))
        with self.assertRaises(ShaclValidationError):
            g.add_fact(_fact("f_huge", node_type="cut:QaSignal", metric_value=10**400))
        with self.assertRaises(ShaclValidationError):
            g.add_fact(_fact("f_meta", metadata={"reverb_score": "high"}))
        with self.assertRaises(ShaclValidationError):
            g.add_fact(_fact("f_canary_str", is_canary="false"))  # type: ignore[arg-type]
        with self.assertRaises(ShaclValidationError):
            g.add_fact(_fact("f_clk", occurred_ms=5000, ingested_ms=4000, available_ms=6000))

        # Duplicate fact_id overwrite rejected and caller metadata dict/set frozen on ingest
        tags = {"t1"}
        meta = {"reverb_score": 0.5, "tags": tags}
        g.add_fact(_fact("f_dup", is_canary=True, metadata=meta))
        meta["reverb_score"] = "POISONED"  # type: ignore[assignment]
        tags.add("POISON")
        stored_meta = g.query_as_of_t0("ep1", 5000)[0].metadata
        self.assertEqual(stored_meta["reverb_score"], 0.5)
        self.assertEqual(stored_meta["tags"], frozenset({"t1"}))
        with self.assertRaises(ShaclValidationError):
            g.add_fact(_fact("f_dup", is_canary=False))
        # Cyclic and deeply nested metadata fail closed with ShaclValidationError
        cyc: dict[str, object] = {}
        cyc["self"] = cyc
        with self.assertRaises(ShaclValidationError):
            g.add_fact(_fact("f_cyc", metadata=cyc))
        deep: dict[str, object] = {}
        cur = deep
        for _ in range(70):
            nxt: dict[str, object] = {}
            cur["n"] = nxt
            cur = nxt
        with self.assertRaises(ShaclValidationError):
            g.add_fact(_fact("f_deep", metadata=deep))

    def test_bitemporal_t0_filters_post_t0_canary(self) -> None:
        g = RenderPipelineGraph()
        t0 = 10_000
        g.add_fact(_fact("f_ok", occurred_ms=8000, ingested_ms=8100, available_ms=8200))
        g.add_fact(
            _fact(
                "f_canary",
                occurred_ms=8500,
                ingested_ms=10_500,
                available_ms=11_000,
                is_canary=True,
            )
        )
        bundle = g.query_as_of_t0("ep1", t0)
        self.assertEqual([f.fact_id for f in bundle], ["f_ok"])
        g.assert_no_canary_leak(bundle, t0)

    def test_canary_leak_assertion_raises_on_future_fact(self) -> None:
        g = RenderPipelineGraph()
        leaked = _fact("f_future", occurred_ms=100, ingested_ms=200, available_ms=9999, is_canary=True)
        with self.assertRaises(EvidenceLeakError):
            g.assert_no_canary_leak([leaked], t0_ms=5000)
        future_occ = _fact("f_occ", occurred_ms=9000, ingested_ms=100, available_ms=100, is_canary=True)
        with self.assertRaises(EvidenceLeakError):
            g.assert_no_canary_leak([future_occ], t0_ms=500)
        with self.assertRaises(ShaclValidationError):
            g.assert_no_canary_leak([], t0_ms=True)  # type: ignore[arg-type]

    def test_mad_zscore_handles_flat_baseline_and_huge_values(self) -> None:
        flat = [-14.0, -14.0, -14.0, -14.0]
        z = compute_mad_zscore(-13.5, flat, noise_floor=0.05)
        self.assertAlmostEqual(z, 10.0, places=3)
        self.assertEqual(compute_mad_zscore(-14.0, []), 0.0)
        self.assertAlmostEqual(compute_mad_zscore(1e308, [1e308, -1e308]), 0.6745, places=3)
        with self.assertRaises(ShaclValidationError):
            compute_mad_zscore(-14.0, ["bad"])  # type: ignore[list-item]

    def test_dual_horizon_failover_correlation_scopes_profiles_to_window(self) -> None:
        g = RenderPipelineGraph()
        t0 = 100_000_000
        g.add_fact(
            _fact(
                "old_ep",
                node_type="cut:Episode",
                stage="ingest",
                compute_profile="cloud-vm-cpu",
                occurred_ms=t0 - 50_000_000,
                ingested_ms=t0 - 49_999_000,
                available_ms=t0 - 49_998_000,
                summary="Months-old ingest record",
            )
        )
        g.add_fact(
            _fact(
                "sig_lufs",
                node_type="cut:QaSignal",
                stage="loudness-master",
                compute_profile="workstation-native-gpu",
                occurred_ms=t0 - 3_600_000,
                ingested_ms=t0 - 3_500_000,
                available_ms=t0 - 3_400_000,
                metric_name="loudness_lufs",
                metric_value=-12.2,
                summary="Loudness drift above -14.0 LUFS",
            )
        )
        r_single = g.analyze_qa_failure(
            "ep1", t0, baselines={"loudness_lufs": [-14.0, -14.1, -13.9, -14.0]}
        )
        self.assertFalse(r_single["failover_detected"])

        g.add_fact(
            _fact(
                "chg_failover",
                node_type="cut:StageChange",
                stage="remotion-render",
                compute_profile="cloud-vm-cpu",
                occurred_ms=t0 - 120_000,
                ingested_ms=t0 - 100_000,
                available_ms=t0 - 90_000,
                summary="Failover from workstation-native-gpu to cloud-vm-cpu",
            )
        )
        report = g.analyze_qa_failure(
            "ep1", t0, baselines={"loudness_lufs": [-14.0, -14.1, -13.9, -14.0]}
        )
        self.assertTrue(report["failover_detected"])
        self.assertEqual(len(report["fast_changes"]), 1)
        self.assertEqual(len(report["slow_signals"]), 1)
        self.assertGreater(report["slow_signals"][0]["mad_zscore"], 5.0)

    def test_closed_world_evidence_id_verifier(self) -> None:
        valid, hallucinated = verify_evidence_ids(["a", "a", "ghost_99", "ghost_99"], {"a", "b"})
        self.assertEqual(valid, ["a"])
        self.assertEqual(hallucinated, ["ghost_99"])
        with self.assertRaises(ShaclValidationError):
            verify_evidence_ids("a", {"a"})
        with self.assertRaises(ShaclValidationError):
            verify_evidence_ids([{}], {"a"})  # type: ignore[list-item]

    def test_explainer_beats_bdi_isolation_xss_escape_and_contiguous_index(self) -> None:
        self.assertIn("&lt;script&gt;", isolate_ltr_tokens('<script>"q" workstation-native-gpu'))
        self.assertIn("&quot;q&quot;", isolate_ltr_tokens('"q"'))
        self.assertEqual(isolate_ltr_tokens("100ms_delay"), '<bdi dir="ltr">100ms_delay</bdi>')
        self.assertEqual(isolate_ltr_tokens("5seconds"), "5seconds")
        self.assertEqual(isolate_ltr_tokens("17-points"), "17-points")
        self.assertEqual(isolate_ltr_tokens("my_alimiter level=0"), '<bdi dir="ltr">my_alimiter</bdi> level=0')

        g = RenderPipelineGraph()
        t0 = 500_000
        g.add_fact(
            _fact(
                "chg_0",
                occurred_ms=t0 - 80_000,
                ingested_ms=t0 - 70_000,
                available_ms=t0 - 60_000,
                summary="Uncited earlier change",
            )
        )
        g.add_fact(
            _fact(
                "chg_1",
                occurred_ms=t0 - 60_000,
                ingested_ms=t0 - 50_000,
                available_ms=t0 - 40_000,
                summary="تم تطبيق alimiter level=0 على workstation-native-gpu",
            )
        )
        g.add_fact(
            _fact(
                "sig_1",
                node_type="cut:QaSignal",
                stage="loudness-master",
                occurred_ms=t0 - 90_000,
                ingested_ms=t0 - 80_000,
                available_ms=t0 - 70_000,
                metric_name="loudness_lufs",
                metric_value=-12.0,
                summary="Drift above -14.0 LUFS",
            )
        )
        report = g.analyze_qa_failure("ep1", t0, baselines={"loudness_lufs": [-14.0, -14.0]})
        beats = g.compile_explainer_beats(report, ["chg_1", "sig_1"])
        self.assertEqual([b["beat_index"] for b in beats], [0, 1])
        self.assertEqual(beats[0]["anchor_xy"], (540, 960))
        self.assertIn('<bdi dir="ltr">alimiter level=0</bdi>', beats[0]["text_html"])
        self.assertIn('<bdi dir="ltr">workstation-native-gpu</bdi>', beats[0]["text_html"])
        self.assertIn('<bdi dir="ltr">z=40.0</bdi>', beats[1]["text_html"])
        with self.assertRaises(EvidenceLeakError):
            g.compile_explainer_beats(report, ["chg_1", "hallucinated_id"])
        with self.assertRaises(ShaclValidationError):
            g.compile_explainer_beats({"allowed_evidence_ids": "abc"}, ["a"])


if __name__ == "__main__":
    unittest.main()
