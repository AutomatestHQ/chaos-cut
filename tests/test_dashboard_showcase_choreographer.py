# SPDX-License-Identifier: MIT
"""Unit tests for CPU-only dashboard showcase choreographer."""
from __future__ import annotations

import json
import math
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from chaos_cut.dashboard_showcase_choreographer import (
    CALIBER_PANEL_BG,
    CALIBER_SLATE_BG,
    FSI,
    GlobeBarSpec,
    HOUSE_LUFS_TARGET,
    HOUSE_TRUE_PEAK_CEIL_DBTP,
    PDI,
    SwarmStageSpec,
    isolate_bdi_metrics,
    plan_anti_slop_split_wipe,
    plan_globe_keyframes,
    plan_swarm_build_replay,
    project_point,
    spherical_fibonacci_lattice,
)


def _legacy_blue_hex() -> str:
    return "#" + bytes((0x00, 0x55, 0x96)).hex().upper()


class TestDashboardShowcaseChoreographer(unittest.TestCase):
    def test_globe_lattice_and_reduced_motion(self) -> None:
        self.assertEqual(len(spherical_fibonacci_lattice(32)), 32)
        bars = [
            GlobeBarSpec("Cairo", 30.04, 31.23, 88.0),
            GlobeBarSpec("London", 51.5, -0.12, 64.0),
        ]
        p = plan_globe_keyframes(bars, aspect="9:16", fps=30, duration_s=1.0, n_dots=32)
        self.assertEqual(
            (p["vram_mib"], p["raster_texture_used"], p["center"], len(p["keyframes"])),
            (0, False, [540, 960], 30),
        )
        self.assertNotEqual(p["keyframes"][0]["yaw_deg"], p["keyframes"][-1]["yaw_deg"])
        pm = plan_globe_keyframes(
            bars[:1],
            aspect="16:9",
            fps=30,
            duration_s=0.5,
            n_dots=16,
            prefers_reduced_motion=True,
        )
        self.assertEqual({k["yaw_deg"] for k in pm["keyframes"]}, {0.0})
        with self.assertRaises(ValueError):
            plan_globe_keyframes([GlobeBarSpec("Bad", 0.0, 0.0, 10.0, _legacy_blue_hex())])

    def test_split_wipe_and_bdi_isolation(self) -> None:
        plain, markup = isolate_bdi_metrics("معدل النجاح 99.4% في 120ms")
        self.assertIn(f"{FSI}99.4%{PDI}", plain)
        self.assertIn('<bdi dir="ltr">99.4%</bdi>', markup)
        self.assertIn('<bdi dir="ltr">120ms</bdi>', markup)
        w = plan_anti_slop_split_wipe(
            ["زمن الاستجابة 18ms"],
            duration_s=0.5,
            before_bg_hex="#7C3AED",
            after_bg_hex=CALIBER_SLATE_BG,
            after_panel_hex=CALIBER_PANEL_BG,
        )
        self.assertTrue(w["before_flagged_purple_slop"])
        self.assertEqual((len(w["divider_track"]), w["divider_track"][0]["glyph"]), (15, "<>"))

    def test_bdi_escapes_html_before_wrapping(self) -> None:
        _, markup = isolate_bdi_metrics("معدل <script>alert(1)</script> 99%")
        self.assertNotIn("<script>", markup)
        self.assertIn("&lt;", markup)
        self.assertIn("&gt;", markup)
        self.assertIn('<bdi dir="ltr">99%</bdi>', markup)

    def test_swarm_build_replay_and_audio_gates(self) -> None:
        house_path = Path(__file__).resolve().parents[1] / "shared" / "house-standards.json"
        house = json.loads(house_path.read_text(encoding="utf-8"))
        self.assertEqual(HOUSE_LUFS_TARGET, house["loudness"]["integrated_lufs"])
        self.assertEqual(HOUSE_TRUE_PEAK_CEIL_DBTP, house["loudness"]["true_peak_max_dbtp"])

        st = [
            SwarmStageSpec("tokens", "Tokens", 1.0, 12.5),
            SwarmStageSpec("globe", "Globe", 2.0, 48.0),
        ]
        r_default = plan_swarm_build_replay(st, fps=60, duration_s=1.0)
        self.assertEqual(r_default["audio_gate"]["integrated_lufs"], HOUSE_LUFS_TARGET)
        self.assertEqual(r_default["audio_gate"]["true_peak_dbtp"], HOUSE_TRUE_PEAK_CEIL_DBTP)
        self.assertEqual((r_default["total_frames"], r_default["stages"][-1]["cumulative_progress_pct"]), (60, 100.0))

        r = plan_swarm_build_replay(
            st,
            fps=60,
            duration_s=1.0,
            integrated_lufs=HOUSE_LUFS_TARGET - 0.2,
            true_peak_dbtp=HOUSE_TRUE_PEAK_CEIL_DBTP - 0.1,
        )
        self.assertEqual((r["total_frames"], r["stages"][-1]["cumulative_progress_pct"]), (60, 100.0))
        with self.assertRaises(ValueError):
            plan_swarm_build_replay(st, integrated_lufs=HOUSE_LUFS_TARGET + 2.0)
        with self.assertRaises(ValueError):
            plan_swarm_build_replay(st, true_peak_dbtp=HOUSE_TRUE_PEAK_CEIL_DBTP + 1.0)

    def test_hardening_rejects_bad_inputs(self) -> None:
        bars = [GlobeBarSpec("Cairo", 30.04, 31.23, 88.0)]
        stages = [SwarmStageSpec("tokens", "Tokens", 1.0, 12.5)]

        for fn, kwargs in (
            (plan_globe_keyframes, {}),
            (plan_anti_slop_split_wipe, {}),
            (plan_swarm_build_replay, {}),
        ):
            with self.assertRaises(ValueError):
                fn("not-a-seq", **kwargs)  # type: ignore[arg-type]
            with self.assertRaises(ValueError):
                fn(b"bytes", **kwargs)  # type: ignore[arg-type]

        with self.assertRaises(ValueError):
            plan_globe_keyframes([GlobeBarSpec("NL", 0.0, 0.0, 1.0, "#38BDF8\n")])
        with self.assertRaises(ValueError):
            plan_anti_slop_split_wipe(["x"], before_bg_hex="#7C3AED\n")

        for bad_num in (True, False, math.nan, math.inf, -math.inf):
            with self.assertRaises(ValueError):
                spherical_fibonacci_lattice(32, radius=bad_num)  # type: ignore[arg-type]
            with self.assertRaises(ValueError):
                plan_globe_keyframes(bars, duration_s=bad_num)  # type: ignore[arg-type]
            with self.assertRaises(ValueError):
                plan_swarm_build_replay(stages, integrated_lufs=bad_num)  # type: ignore[arg-type]
            with self.assertRaises(ValueError):
                plan_swarm_build_replay(stages, true_peak_dbtp=bad_num)  # type: ignore[arg-type]
            with self.assertRaises(ValueError):
                project_point((bad_num, 0.0, 0.0), mode="perspective", center=(0, 0), scale_px=10.0)  # type: ignore[arg-type]

        with self.assertRaises(ValueError):
            spherical_fibonacci_lattice(True)  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            plan_globe_keyframes(bars, stack_glass_layers=True)  # type: ignore[arg-type]

        with self.assertRaises(ValueError):
            plan_globe_keyframes(bars, prefers_reduced_motion=1)  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            plan_anti_slop_split_wipe(["x"], prefers_reduced_motion="yes")  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            plan_swarm_build_replay(stages, prefers_reduced_motion=0)  # type: ignore[arg-type]

        # R1 regressions: strip Cf BiDi overrides and reject len(stages) > total_frames
        plain_cf, html_cf = isolate_bdi_metrics("معدل \u202e99%")
        self.assertNotIn("\u202e", plain_cf)
        self.assertNotIn("\u202e", html_cf)
        many_stages = [SwarmStageSpec(f"s{i}", f"S{i}", 1.0, 1.0) for i in range(5)]
        with self.assertRaises(ValueError):
            plan_swarm_build_replay(many_stages, fps=30, duration_s=0.1)


if __name__ == "__main__":
    unittest.main()
