# SPDX-License-Identifier: Apache-2.0
"""Unit tests for dual_sink_continuity_and_async_decode (LLV-CUT-E1)."""
from __future__ import annotations

import importlib.util
import pathlib
import sys
import unittest

MOD_PATH = (
    pathlib.Path(__file__).resolve().parents[1]
    / "shared/scripts/long_horizon/dual_sink_continuity_and_async_decode.py"
)
SPEC = importlib.util.spec_from_file_location("dual_sink", MOD_PATH)
assert SPEC and SPEC.loader
MOD = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = MOD
SPEC.loader.exec_module(MOD)

G_SINK = "cas://sha256/" + "a" * 64
S_SINK1 = "cas://sha256/" + "b" * 64
S_SINK2 = "cas://sha256/" + "c" * 64


class TestDualSinkAndAsyncDecode(unittest.TestCase):
    def test_rejects_invalid_global_sink(self) -> None:
        with self.assertRaises(ValueError):
            MOD.DualSinkContinuityGovernor("http://example.com/sink")
        with self.assertRaises(ValueError):
            MOD.DualSinkContinuityGovernor(G_SINK + "\n")
        with self.assertRaises(ValueError):
            MOD.DualSinkContinuityGovernor(G_SINK, kv_recache_overlap_frames=float("nan"))  # type: ignore[arg-type]
        gov = MOD.DualSinkContinuityGovernor(G_SINK)
        with self.assertRaises(ValueError):
            gov.rebind_shot_sink("s1", S_SINK1 + "\n")

    def test_rebind_preserves_global_sink_and_cards(self) -> None:
        gov = MOD.DualSinkContinuityGovernor(G_SINK, kv_recache_overlap_frames=3)
        gov.register_entity_card("host", "h1", "Presenter")
        r1 = gov.rebind_shot_sink("s1", S_SINK1, ["host"])
        r2 = gov.rebind_shot_sink("s2", S_SINK2, ["host"])
        self.assertEqual(r1["global_identity_sink"], G_SINK)
        self.assertEqual(r2["prev_shot_sink"], S_SINK1)
        self.assertEqual(gov.transition_count, 2)

    def test_rebind_rejects_missing_entity_card(self) -> None:
        gov = MOD.DualSinkContinuityGovernor(G_SINK)
        with self.assertRaises(KeyError):
            gov.rebind_shot_sink("s1", S_SINK1, ["unknown"])

    def test_async_throughput_separates_compute_and_wall_fps(self) -> None:
        ledger = MOD.AsyncStageThroughputLedger(120, 4.0, 6.0, alimiter_level=0, cpu_failover_parity_delta=0.01)
        res = ledger.evaluate()
        self.assertTrue(res["ok"])
        self.assertAlmostEqual(res["compute_fps"], 30.0)
        self.assertAlmostEqual(res["e2e_wall_fps"], 20.0)

    def test_async_throughput_blocks_bad_alimiter_drift_and_non_finite(self) -> None:
        ledger = MOD.AsyncStageThroughputLedger(120, 4.0, 6.0, alimiter_level=1, cpu_failover_parity_delta=0.12)
        res = ledger.evaluate()
        self.assertFalse(res["ok"])
        self.assertIn("ALIMITER_LEVEL_MUST_BE_ZERO", res["reasons"])
        self.assertIn("CPU_FAILOVER_PARITY_DRIFT", res["reasons"])
        with self.assertRaises(ValueError):
            MOD.AsyncStageThroughputLedger(120, float("nan"), 6.0).evaluate()
        with self.assertRaises(ValueError):
            MOD.AsyncStageThroughputLedger(float("nan"), 4.0, 6.0).evaluate()  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            MOD.AsyncStageThroughputLedger(120, 4.0, 6.0, cpu_failover_parity_delta=float("nan")).evaluate()
        self.assertTrue(MOD.validate_dereverb_mux_contract({"alimiter_level": 0, "video_codec": "copy"}))
        self.assertFalse(MOD.validate_dereverb_mux_contract({"alimiter_level": False, "video_codec": "copy"}))


if __name__ == "__main__":
    unittest.main()
