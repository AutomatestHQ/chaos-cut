#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Tests for pre-eviction TTS engine knob gate (VS-CC-S3, #187)."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
NR = REPO / "shared" / "scripts" / "narration_render"
sys.path.insert(0, str(NR))
import tts_knob_gate as kg  # noqa: E402

CAPABILITY_MAP = {
    "chatterbox-nano": {
        "seed": {"type": "int", "min": 0},
        "speed": {"type": "float", "min": 0.5, "max": 2.0},
        "style": {"type": "str", "choices": ["neutral", "warm"]},
        "watermark": {"type": "bool"},
        "disabled_knob": False,
    },
    "simple-engine": {"seed", "speed"},
    "nested-engine": {"knobs": {"seed": {"type": "int", "min": 0}}},
}


class TestTtsKnobGate(unittest.TestCase):
    def test_error_contract(self) -> None:
        self.assertTrue(issubclass(kg.KnobValidationError, ValueError))
        self.assertEqual(kg.KnobValidationError.http_status, 400)

    def test_invalid_knobs_raise_400_without_eviction_or_load(self) -> None:
        cases = [
            ("chatterbox-nano", {"unknown_knob": 1}),
            ("chatterbox-nano", {"disabled_knob": True}),
            ("chatterbox-nano", {"seed": -1}),
            ("chatterbox-nano", {"seed": True}),
            ("chatterbox-nano", {"speed": 3.5}),
            ("chatterbox-nano", {"speed": float("nan")}),
            ("chatterbox-nano", {"style": "shouting"}),
            ("chatterbox-nano", {"watermark": "yes"}),
            ("missing-engine", {"seed": 1}),
            ("simple-engine", {"style": "warm"}),
            ("nested-engine", {"seed": "bad"}),
            ("chatterbox-nano", ["not", "a", "mapping"]),
        ]
        for engine_id, knobs in cases:
            with self.subTest(engine_id=engine_id, knobs=knobs):
                evict_called = 0
                load_called = 0

                def evict():
                    nonlocal evict_called
                    evict_called += 1

                def load(eid, vals):
                    nonlocal load_called
                    load_called += 1
                    return (eid, vals)

                with self.assertRaises(kg.KnobValidationError) as ctx:
                    kg.switch_engine_with_gate(engine_id, knobs, CAPABILITY_MAP, evict=evict, load=load)
                self.assertEqual(ctx.exception.http_status, 400)
                self.assertIsInstance(ctx.exception, ValueError)
                self.assertEqual(evict_called, 0)
                self.assertEqual(load_called, 0)

    def test_valid_knobs_allow_eviction_then_load(self) -> None:
        order: list[str] = []

        def evict():
            order.append("evict")

        def load(eid, vals):
            order.append("load")
            return {"engine": eid, "knobs": vals}

        res = kg.switch_engine_with_gate(
            "chatterbox-nano",
            {"seed": 9999, "speed": 1, "style": "neutral", "watermark": True},
            CAPABILITY_MAP,
            evict=evict,
            load=load,
        )
        self.assertEqual(order, ["evict", "load"])
        self.assertEqual(res["engine"], "chatterbox-nano")
        self.assertEqual(res["knobs"]["seed"], 9999)

        order.clear()
        res2 = kg.switch_engine_with_gate(
            "simple-engine",
            {"seed": 42, "speed": 1.0},
            CAPABILITY_MAP,
            evict=evict,
            load=load,
        )
        self.assertEqual(order, ["evict", "load"])
        self.assertEqual(res2["engine"], "simple-engine")

    def test_evict_failure_stops_before_load(self) -> None:
        load_called = 0

        def evict():
            raise RuntimeError("evict failed")

        def load(eid, vals):
            nonlocal load_called
            load_called += 1

        with self.assertRaises(RuntimeError):
            kg.switch_engine_with_gate("simple-engine", {"seed": 1}, CAPABILITY_MAP, evict=evict, load=load)
        self.assertEqual(load_called, 0)


if __name__ == "__main__":
    unittest.main()
