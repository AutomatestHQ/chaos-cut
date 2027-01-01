# SPDX-License-Identifier: Apache-2.0
"""Unit tests for studio_mcp_render_checkpoint_and_breaker_gate (AMX-CUT-E1)."""
from __future__ import annotations

import json
import math
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "shared" / "scripts"))
import studio_mcp_render_checkpoint_and_breaker_gate as gate  # noqa: E402


class TestStudioMcpRenderGate(unittest.TestCase):
    def test_idempotent_render_ledger_prevents_duplicate_dispatch(self) -> None:
        ledger = gate.RenderInterruptLedger()
        self.assertTrue(ledger.can_dispatch("remotion_render", "k-1"))
        ledger.mark_complete("remotion_render", "k-1")
        self.assertFalse(ledger.can_dispatch("remotion_render", "k-1"))
        self.assertTrue(ledger.can_dispatch("remotion_render", "k-2"))
        with self.assertRaises(ValueError):
            ledger.can_dispatch("unknown_stage", "k-1")
        with self.assertRaises(ValueError):
            ledger.mark_complete("remotion_render", "   ")
        with self.assertRaises(ValueError):
            gate.RenderInterruptLedger(completed_stages={"invalid_stage": "k-1"})

    def test_ledger_json_only_checkpoint_roundtrip_and_revival_guard(self) -> None:
        ledger = gate.RenderInterruptLedger()
        ledger.mark_complete("ingest", "run-1")
        ledger.mark_complete("loudness_master", "run-1")
        restored = gate.RenderInterruptLedger.from_json(ledger.to_json())
        self.assertEqual(restored.completed_stages, ledger.completed_stages)
        self.assertFalse(restored.can_dispatch("ingest", "run-1"))
        for bad_payload in (
            json.dumps({"__class__": "os.system", "completed_stages": {}}),
            json.dumps({"schema": "chaoscut.render_interrupt_ledger.v1", "completed_stages": {"__type__": "x"}}),
            json.dumps({"schema": "chaoscut.render_interrupt_ledger.v1", "completed_stages": {"bad_stage": "k-1"}}),
            json.dumps({"schema": "wrong.v99", "completed_stages": {}}),
            json.dumps({"schema": "chaoscut.render_interrupt_ledger.v1", "extra": {"__class__": "x"}, "completed_stages": {}}),
            '{"schema":"chaoscut.render_interrupt_ledger.v1","completed_stages":{"ingest":"k1","ingest":"k2"}}',
            json.dumps(["not", "a", "dict"]),
        ):
            with self.assertRaises(ValueError):
                gate.RenderInterruptLedger.from_json(bad_payload)
        with self.assertRaises(ValueError):
            gate.RenderInterruptLedger.from_json(123)  # type: ignore[arg-type]

    def test_circuit_breaker_transitions(self) -> None:
        cb = gate.PerToolCircuitBreaker(failure_threshold=2)
        self.assertTrue(cb.allow_call())
        cb.record_failure()
        self.assertEqual(cb.state, "CLOSED")
        cb.record_failure()
        self.assertEqual(cb.state, "OPEN")
        self.assertFalse(cb.allow_call())
        cb.try_half_open()
        self.assertTrue(cb.allow_call())
        cb.record_failure()
        self.assertEqual(cb.state, "OPEN")
        cb.try_half_open()
        cb.record_success()
        self.assertEqual(cb.state, "CLOSED")
        self.assertEqual(cb.consecutive_failures, 0)
        with self.assertRaises(ValueError):
            gate.PerToolCircuitBreaker(failure_threshold=0)
        with self.assertRaises(ValueError):
            gate.PerToolCircuitBreaker(state="BROKEN")

    def test_fetch_guard_blocks_gzip_bomb_concurrency_flood_and_non_finite(self) -> None:
        self.assertEqual(gate.validate_fetch_guard(30.0, 4096, 2), [])
        errs = gate.validate_fetch_guard(90.0, 100_000, 8)
        self.assertIn("FETCH_DEADLINE_EXCEEDED", errs)
        self.assertIn("FETCH_COMPRESSED_CAP_EXCEEDED", errs)
        self.assertIn("FETCH_CONCURRENCY_EXCEEDED", errs)
        nan_errs = gate.validate_fetch_guard(math.nan, True, False)  # type: ignore[arg-type]
        self.assertEqual(
            nan_errs,
            ["FETCH_DEADLINE_EXCEEDED", "FETCH_COMPRESSED_CAP_EXCEEDED", "FETCH_CONCURRENCY_EXCEEDED"],
        )
        self.assertEqual(gate.validate_fetch_guard(10**400, 100, 1), ["FETCH_DEADLINE_EXCEEDED"])

    def test_calver_to_semver_downgrade_and_newline_injection_blocked(self) -> None:
        for prev_v, cand in (
            ("2026.1.14", "2.10.0"),
            ("2026.01.14", "2.10.0"),
            ("2026.1.14", "2.10.0-rc.1"),
            ("2026.1.14", "2.10.0+build.1"),
            ("2026.1.14", "v2.10.0"),
        ):
            bad = gate.verify_server_json_pin("io.automatest/fs-server", prev_v, cand)
            self.assertFalse(bad["ok"], (prev_v, cand))
            self.assertEqual(bad["reason"], "CALVER_TO_SEMVER_DOWNGRADE_TRAP", (prev_v, cand))
        for prev_v, cand in (
            ("2.9.0", "2.10.0"),
            ("2026.01.14", "2026.02.01"),
            ("99.0.0", "100.0.0"),
        ):
            good = gate.verify_server_json_pin("io.automatest/fs-server", prev_v, cand)
            self.assertTrue(good["ok"], (prev_v, cand))
        for bad_name in (
            "io.automatest/fs-server\n",
            "io.automatest/fs-server.",
            "io.automatest/..",
            "io.automatest/.",
            "-bad-.--/srv",
            "io.automatest/a..b",
        ):
            bad_dns = gate.verify_server_json_pin(bad_name, "2.9.0", "2.10.0")
            self.assertFalse(bad_dns["ok"], bad_name)
            self.assertEqual(bad_dns["reason"], "INVALID_REVERSE_DNS_NAME", bad_name)
        for bad_v in ("  ", "latest", "^2.10.0", "2.\u0661\u0660.\u0660"):
            bad_ver = gate.verify_server_json_pin("io.automatest/fs-server", "2.9.0", bad_v)
            self.assertFalse(bad_ver["ok"], bad_v)
            self.assertEqual(bad_ver["reason"], "INVALID_VERSION_PIN", bad_v)

    def test_shorts_stage_loudness_contract_and_stage_order(self) -> None:
        self.assertTrue(gate.validate_shorts_contract((540, 960), gate.LUFS_TARGET, gate.TP_MAX))
        self.assertFalse(gate.validate_shorts_contract((540, 900), gate.LUFS_TARGET, gate.TP_MAX))
        self.assertFalse(gate.validate_shorts_contract((540, 960), gate.LUFS_TARGET, gate.TP_MAX + 1.0))
        self.assertFalse(gate.validate_shorts_contract((540, 960), math.nan, gate.TP_MAX))
        self.assertTrue(gate.summarize_stage_order(gate.RENDER_STAGES))
        self.assertFalse(gate.summarize_stage_order(gate.RENDER_STAGES[::-1]))


if __name__ == "__main__":
    unittest.main()
