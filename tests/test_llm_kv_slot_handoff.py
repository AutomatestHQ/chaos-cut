"""Unit tests for shared/scripts/llm_kv_slot_handoff.py (#NSP-CUT-E1)."""
from __future__ import annotations

import importlib.util
import sys
import unittest
from pathlib import Path

_MOD_PATH = Path(__file__).resolve().parents[1] / "shared" / "scripts" / "llm_kv_slot_handoff.py"
_SPEC = importlib.util.spec_from_file_location("llm_kv_slot_handoff", _MOD_PATH)
assert _SPEC is not None and _SPEC.loader is not None
handoff = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = handoff
_SPEC.loader.exec_module(handoff)


class LlmKvSlotHandoffTest(unittest.TestCase):
    def test_prefix_reuse_and_descriptor_guard(self) -> None:
        d1 = handoff.compute_descriptor_sha256(
            model_id="qwen-coder", quant_codec="Q4_K_M", rope_style="yarn", vocab_sha256="aaa", recurrent_gdn_layers=12
        )
        d2 = handoff.compute_descriptor_sha256(
            model_id="qwen-coder", quant_codec="Q8_0", rope_style="yarn", vocab_sha256="aaa", recurrent_gdn_layers=12
        )
        res = handoff.measure_prefix_reuse(
            [10, 20, 30, 40], [10, 20, 30, 99], parked_descriptor_sha=d1, request_descriptor_sha=d1
        )
        self.assertTrue(res["compatible"])
        self.assertEqual(3, res["reused_tokens"])
        self.assertAlmostEqual(0.75, res["reuse_ratio"])
        bad = handoff.measure_prefix_reuse([10, 20], [10, 20], parked_descriptor_sha=d1, request_descriptor_sha=d2)
        self.assertEqual((False, "DESCRIPTOR_MISMATCH"), (bad["compatible"], bad["reason"]))

    def test_lease_table_host_cap_and_lru_eviction(self) -> None:
        for bad_cap in (0, -1, 2049, True):
            with self.assertRaises(ValueError):
                handoff.PrefixSlotLeaseTable(max_host_mib=bad_cap)  # type: ignore[arg-type]
        for bad_kv in (-1, True):
            with self.assertRaises(ValueError):
                handoff.ParkedPrefixSlot("bad", "sha", (1,), kv_bytes=bad_kv)  # type: ignore[arg-type]

        table = handoff.PrefixSlotLeaseTable(max_host_mib=1)
        huge = handoff.ParkedPrefixSlot("s0", "sha", (1, 2), kv_bytes=2 * 1024 * 1024)
        self.assertEqual((False, "HOST_PREFIX_CAP_EXCEEDED"), table.park(huge))

        s1 = handoff.ParkedPrefixSlot("s1", "sha", (1, 2, 3), kv_bytes=600 * 1024)
        s2 = handoff.ParkedPrefixSlot("s2", "sha", (1, 2, 4), kv_bytes=600 * 1024)
        self.assertEqual((True, "PARKED"), table.park(s1))
        self.assertEqual((True, "PARKED"), table.park(s2))
        self.assertIsNone(table.touch("s1"))
        self.assertIsNotNone(table.touch("s2"))

        ev = table.evict_for_media_stage(resident_llm_vram_mib=3800, media_stage_vram_mib=1500)
        self.assertTrue(ev["evict_vram_slots"])
        self.assertEqual(560, ev["overflow_mib"])
        with self.assertRaises(ValueError):
            table.evict_for_media_stage(resident_llm_vram_mib=100, media_stage_vram_mib=100, vram_cap_mib=0)

    def test_batch_caption_decode_yields_to_native_mtp_and_vram_cap(self) -> None:
        mtp = handoff.plan_batch_caption_decode(
            plain_step_ms=8.0, verify_step_ms=10.0, expected_accepted=1.8, native_mtp_active=True
        )
        self.assertEqual((75, "YIELD_TO_NATIVE_MTP"), (mtp["exit_code"], mtp["reason"]))

        bad_nan = handoff.plan_batch_caption_decode(
            plain_step_ms=10.0, verify_step_ms=float("nan"), expected_accepted=1.8, native_mtp_active=False, llm_vram_mib=3200
        )
        self.assertEqual((75, "INVALID_TIMING"), (bad_nan["exit_code"], bad_nan["reason"]))

        over = handoff.plan_batch_caption_decode(
            plain_step_ms=8.0,
            verify_step_ms=10.0,
            expected_accepted=1.8,
            native_mtp_active=False,
            llm_vram_mib=3600,
            media_reserved_vram_mib=1400,
        )
        self.assertEqual("SHARED_VRAM_CAP_EXCEEDED", over["reason"])

        sp = handoff.plan_batch_caption_decode(
            plain_step_ms=10.0, verify_step_ms=12.0, expected_accepted=1.7, native_mtp_active=False, llm_vram_mib=3200
        )
        self.assertEqual(("splice", 0), (sp["mode"], sp["exit_code"]))
        self.assertGreater(sp["speedup"], 1.05)


if __name__ == "__main__":
    unittest.main()
