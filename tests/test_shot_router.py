# SPDX-License-Identifier: Apache-2.0
"""Unit tests for shared/scripts/shot_router.py (`route-beat/v1`)."""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "shared" / "scripts"))
import shot_router  # noqa: E402
import video_producer_ctl as ctl  # noqa: E402


class TestShotRouter(unittest.TestCase):
    def test_all_seven_locked_engines_reachable(self) -> None:
        cases = [
            ({"beat_kind": "ambient_bg_plate", "t_start": 0, "t_end": 2}, "fframes-1.4.4"),
            ({"beat_kind": "caption_overlay", "t_start": 0, "t_end": 2}, "remotion-4.0.550"),
            ({"aspect": "16:9", "beat_kind": "code_diff_walkthrough", "t_start": 0, "t_end": 4}, "motion-canvas-mc-launch"),
            ({"beat_kind": "math_proof", "t_start": 0, "t_end": 3}, "manim-ce-headless"),
            ({"beat_kind": "cad_cutaway", "t_start": 0, "t_end": 3}, "solidcraft-cadquery-manifold"),
            ({"assets_3d": ["hero.glb"], "t_start": 0, "t_end": 2}, "threejs-headless-framelock"),
            ({"assets_3d": ["scene.splat"], "t_start": 0, "t_end": 2}, "gsplat-turntable"),
        ]
        seen = set()
        for beat, expected in cases:
            with self.subTest(expected=expected):
                rep = shot_router.route_beat(beat)
                self.assertTrue(rep["ok"], rep)
                self.assertEqual(rep["engine"], expected)
                seen.add(rep["engine"])
        self.assertEqual(seen, set(shot_router.LOCKED_ENGINES))

    def test_banned_tools_and_unmentioned_logos_fail_closed(self) -> None:
        for tool in ("fish-speech", "fish-speech-v1.5", "fish_speech", "wan2.2-14b", "trellis-2", "kokoro-82m", "theatric", "audiocraft", "moviepy", "lygia", "mcp-for-blender"):
            rep = shot_router.route_beat({"t_start": 0, "t_end": 2, "requested_tools": [tool]})
            self.assertFalse(rep["ok"], tool)
            self.assertEqual(rep["errors"][0]["code"], "HB_ROUTER_BANNED_TOOL")
            self.assertEqual(rep["subBeats"], [])

        rep_cpp = shot_router.route_beat({
            "t_start": 0,
            "t_end": 2,
            "spoken_transcript": "Using C++ and بDocker together",
            "requested_logos": ["C++", "Docker"],
        })
        self.assertTrue(rep_cpp["ok"], rep_cpp)
        rep_c_mismatch = shot_router.route_beat({
            "t_start": 0,
            "t_end": 2,
            "spoken_transcript": "Using C language only",
            "requested_logos": ["C++"],
        })
        self.assertFalse(rep_c_mismatch["ok"])

        rep_logo = shot_router.route_beat({
            "t_start": 0,
            "t_end": 2,
            "spoken_transcript": "Today we automate tests with Docker and Selenium",
            "requested_logos": ["Docker", "Playwright"],
        })
        self.assertFalse(rep_logo["ok"])
        self.assertEqual(rep_logo["errors"][0]["code"], "HB_LOGO_UNMENTIONED")

        # Word-boundary prevents "dock" from matching "Docker".
        rep_wb = shot_router.route_beat({
            "t_start": 0,
            "t_end": 2,
            "spoken_transcript": "docking window layout",
            "requested_logos": ["Docker"],
        })
        self.assertFalse(rep_wb["ok"])

        rep_ok = shot_router.route_beat({
            "t_start": 0,
            "t_end": 2,
            "spoken_transcript": "Running Docker with Selenium Grid",
            "requested_logos": ["Docker", "Selenium Grid"],
        })
        self.assertTrue(rep_ok["ok"])
        self.assertEqual(rep_ok["approvedLogos"], ["Docker", "Selenium Grid"])

    def test_arabic_rtl_and_fframes_text_rerouted_to_remotion(self) -> None:
        r_manim = shot_router.route_beat({
            "beat_kind": "math_proof",
            "spoken_transcript": "الفرق بين O(n) و O(1)",
            "t_start": 0,
            "t_end": 2,
        })
        self.assertTrue(r_manim["ok"])
        self.assertEqual(r_manim["engine"], "remotion-4.0.550")
        self.assertIn("arabic_rtl_rerouted_from_manim_ce", r_manim["notes"])

        r_ff = shot_router.route_beat({
            "beat_kind": "ambient_bg_plate",
            "has_text_overlay": True,
            "t_start": 0,
            "t_end": 2,
        })
        self.assertEqual(r_ff["engine"], "remotion-4.0.550")
        self.assertIn("text_bearing_layer_rerouted_from_fframes", r_ff["notes"])

    def test_frame_floor_and_broll_auto_split(self) -> None:
        r_auto = shot_router.route_beat({
            "channel": "automatest-shorts",
            "aspect": "9:16",
            "fps": 30,
            "beat_kind": "technical_broll",
            "t_start": 0.1,
            "t_end": 6.6,
        })
        self.assertTrue(r_auto["ok"])
        self.assertEqual(r_auto["startFrame"], 3)
        self.assertEqual(r_auto["endFrame"], 198)
        self.assertTrue(all(sb["durationFrames"] <= 90 for sb in r_auto["subBeats"]))
        self.assertEqual(r_auto["subBeats"][-1]["endFrame"], 198)

        r_retro = shot_router.route_beat({
            "channel": "retro-shorts",
            "aspect": "9:16",
            "fps": 30,
            "beat_kind": "broll_gameplay",
            "t_start": 0.0,
            "t_end": 9.0,
        })
        self.assertEqual(len(r_retro["subBeats"]), 3)
        self.assertTrue(all(sb["durationFrames"] <= 120 for sb in r_retro["subBeats"]))

    def test_video_producer_ctl_route_beat_cli(self) -> None:
        beat = json.dumps({"beat_kind": "math_proof", "t_start": 0.0, "t_end": 2.0})
        self.assertEqual(ctl.main(["route-beat", "--beat-json", beat]), 0)
        bad = json.dumps({"beat_kind": "math_proof", "t_start": 0.0, "t_end": 2.0, "requested_tools": ["moviepy"]})
        self.assertEqual(ctl.main(["route-beat", "--beat-json", bad]), 2)


if __name__ == "__main__":
    unittest.main()
