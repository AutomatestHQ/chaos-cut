#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Unit tests for chimera_articulatory_prior_and_voiceqa_oracle (CVS-CUT-E1)."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "shared" / "scripts"))
import _cut3_hardening as h  # noqa: E402
import chimera_articulatory_prior_and_voiceqa_oracle as mod  # noqa: E402


class TestChimeraPriorAndOracle(unittest.TestCase):
    def test_bilabial_pre_voicing_lead_is_cpu_only(self) -> None:
        res = mod.solve_chimera_articulatory_prior(
            [{"kind": "bilabial", "start_ms": 200.0, "end_ms": 350.0}],
            duration_s=0.5,
            fps=30,
        )
        self.assertEqual(res["vram_mib"], 0)
        # Frame at 166 ms (before 200 ms onset, inside 80 ms lead) should show positive LA
        self.assertGreater(res["frames"][5][0], 0.0)

    def test_rounding_lead_120ms(self) -> None:
        res = mod.solve_chimera_articulatory_prior(
            [{"kind": "rounding", "start_ms": 300.0, "end_ms": 450.0}],
            duration_s=0.5,
            fps=60,
        )
        # 216 ms (frame 13) is inside 120 ms lead before 300 ms
        self.assertGreater(res["frames"][13][1], 0.0)

    def test_liveportrait_5dof_emphatic_suppresses_pucker(self) -> None:
        frame = [0.0, 0.9, 0.3, 0.8, 0.9, 0.0, 0.8, 0.5, 0.0]
        ik = mod.project_prior_to_liveportrait_5dof(frame, silence_ms=500.0)
        self.assertEqual(ik["dw_x"], 0.0)
        self.assertTrue(ik["emphatic_pucker_suppressed"])
        self.assertEqual(ik["ds_smile"], -4.3)
        self.assertLessEqual(ik["bilabial_gap_px"], 1.4)
        self.assertGreaterEqual(ik["du_verm"], 0.8)
        self.assertLessEqual(ik["du_verm"], 2.2)

    def test_liveportrait_vram_musetalk_and_non_finite_guards(self) -> None:
        with self.assertRaises(ValueError):
            mod.project_prior_to_liveportrait_5dof([0.0] * 9, musetalk_enabled=True)
        with self.assertRaises(ValueError):
            mod.project_prior_to_liveportrait_5dof([0.0] * 9, peak_vram_mib=4800)
        with self.assertRaises(ValueError):
            mod.project_prior_to_liveportrait_5dof([0.0] * 9, peak_vram_mib=float("nan"))  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            mod.project_prior_to_liveportrait_5dof([float("nan")] + [0.0] * 8)
        with self.assertRaises(ValueError):
            mod.solve_chimera_articulatory_prior([], duration_s=float("nan"))

    def test_jnd_formant_oracle_accept_and_reject(self) -> None:
        ref = {"f1_hz": 500.0, "f2_hz": 1150.0, "f3_hz": 2500.0, "f4_hz": 3500.0, "presence_1_4khz_db": -2.0, "h1_h2_db": 4.0}
        good = dict(ref, oral_stop_nasal_leak=0.02)
        bad = dict(ref, f2_hz=1700.0, oral_stop_nasal_leak=0.25)
        self.assertTrue(mod.score_voice_take_jnd_formant_oracle(good, ref, is_emphatic=True)["accepted"])
        self.assertFalse(mod.score_voice_take_jnd_formant_oracle(bad, ref, is_emphatic=True)["accepted"])
        with self.assertRaises(ValueError):
            mod.score_voice_take_jnd_formant_oracle(dict(good, f1_hz=float("nan")), ref)

    def test_remux_cmd_security_and_alimiter(self) -> None:
        cmd = mod.build_remux_alimiter_cmd("in.mp4", "in.wav", "out.mp4")
        self.assertEqual(h.validate_ffmpeg_protocol_whitelist(cmd), cmd)
        self.assertEqual(cmd.count("-protocol_whitelist"), 2)
        self.assertIn("file,pipe", cmd)
        self.assertTrue(any("alimiter=" in c and "level=0" in c for c in cmd))
        self.assertTrue(any("loudnorm=I=-14.0:TP=-1.5:" in c for c in cmd))
        for bad_op in (
            "http://example.invalid/ssrf",
            "file:///etc/passwd",
            "concat:a.mp4|b.mp4",
            "-i",
            "\u200b-i",
            "\u200bhttp://example.invalid/",
            "bad\n.mp4",
        ):
            with self.assertRaises(ValueError, msg=f"video_in={bad_op!r}"):
                mod.build_remux_alimiter_cmd(bad_op, "in.wav", "out.mp4")
            with self.assertRaises(ValueError, msg=f"audio_in={bad_op!r}"):
                mod.build_remux_alimiter_cmd("in.mp4", bad_op, "out.mp4")
            with self.assertRaises(ValueError, msg=f"out_mp4={bad_op!r}"):
                mod.build_remux_alimiter_cmd("in.mp4", "in.wav", bad_op)


if __name__ == "__main__":
    unittest.main()
