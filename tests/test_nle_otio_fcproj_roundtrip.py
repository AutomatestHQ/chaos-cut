#!/usr/bin/env python3
"""Tick-exact .otio and .fcproj round-trip and 2-frame slip invalidation."""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "shared" / "scripts"))
import nle_timeline_bridge as nle  # noqa: E402


class TestNleRoundtrip(unittest.TestCase):
    def test_roundtrip_rates_and_slip(self) -> None:
        beats = [
            {"id": "b0", "t0": 0.0, "t1": 2.0},
            {"id": "b1", "t0": 2.0, "t1": 4.0},
            {"id": "b2", "t0": 4.0, "t1": 6.0},
        ]
        for fps in (24.0, 29.97, 30.0, 60.0):
            fc = nle.fcproj_from_beats(beats, fps=fps)
            self.assertEqual(fc["ticks_per_second"], 254_016_000_000)
            back = nle.beats_from_fcproj(fc)
            otio = nle.otio_from_beats(beats, fps=fps)
            back_otio = nle.beats_from_otio(otio)
            for src, a, b in zip(beats, back, back_otio):
                self.assertEqual(src["id"], a["id"])
                self.assertAlmostEqual(src["t0"], a["t0"], places=6)
                self.assertAlmostEqual(src["t1"], b["t1"], places=5)
        dirty = nle.beats_touched_by_slip(beats, "b1", 2 / 30)
        self.assertLessEqual(len(dirty), 2)
        self.assertIn("b1", dirty)
        overrides = nle.diff_overrides(beats, [{**beats[0]}, {**beats[1], "t0": 2.066}, beats[2]])
        self.assertIn("b1", overrides["dirty_beats"])

    def test_mlt_export_and_melt_fail_closed_or_runs(self) -> None:
        beats = [{"id": "b0", "t0": 0.0, "t1": 1.0}]
        xml = nle.mlt_from_beats(beats, fps=30.0)
        self.assertIn("<mlt ", xml)
        self.assertIn('chaoscut.beat_id', xml)
        self.assertIn('mlt_service">color', xml)
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "t.mlt"
            path.write_text(xml, encoding="utf-8")
            located = nle.locate_melt()
            if located:
                report = nle.melt_probe(path)
                self.assertEqual(report["returncode"], 0, report)
                self.assertTrue(report["melt_version"])
            else:
                with self.assertRaises(FileNotFoundError):
                    nle.melt_probe(path)

    def test_mlt_roundtrip_import_and_two_frame_slip(self) -> None:
        beats = [
            {"id": "b0", "t0": 0.0, "t1": 2.0},
            {"id": "b1", "t0": 2.0, "t1": 4.0},
            {"id": "b2", "t0": 4.0, "t1": 6.0},
        ]
        fps = 30.0
        xml = nle.mlt_from_beats(beats, fps=fps)
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "timeline.mlt"
            path.write_text(xml, encoding="utf-8")
            imported = nle.beats_from_mlt(path)
            self.assertEqual([b["id"] for b in imported], ["b0", "b1", "b2"])
            for src, got in zip(beats, imported):
                self.assertAlmostEqual(src["t0"], got["t0"], places=5)
                self.assertAlmostEqual(src["t1"], got["t1"], places=5)
            slipped = [
                beats[0],
                {"id": "b1", "t0": 2.0 + 2 / fps, "t1": 4.0 + 2 / fps},
                beats[2],
            ]
            slip_path = Path(td) / "slip.mlt"
            slip_path.write_text(nle.mlt_from_beats(slipped, fps=fps), encoding="utf-8")
            imported_slip = nle.beats_from_mlt(slip_path)
            dirty = nle.diff_overrides(imported, imported_slip)["dirty_beats"]
            self.assertIn("b1", dirty)
            neighbour = nle.beats_touched_by_slip(imported, "b1", 2 / fps)
            self.assertLessEqual(len(neighbour), 2)
            self.assertTrue(set(neighbour).issubset({"b0", "b1", "b2"}))
            located = nle.locate_melt()
            if located:
                report = nle.melt_roundtrip(beats, Path(td) / "melt", fps=fps)
                self.assertEqual(report["returncode"], 0, report)
                self.assertEqual(report["dump_returncode"], 0, report)
                self.assertEqual([b["id"] for b in report["beats"]], ["b0", "b1", "b2"])
                slip_report = nle.melt_roundtrip(slipped, Path(td) / "melt-slip", fps=fps)
                slip_dirty = nle.diff_overrides(report["beats"], slip_report["beats"])["dirty_beats"]
                self.assertIn("b1", slip_dirty)
                self.assertLessEqual(len(nle.beats_touched_by_slip(report["beats"], "b1", 2 / fps)), 2)
                if located.get("kind") == "flatpak":
                    self.assertEqual(located.get("kdenlive_version"), "26.12.0")
                    self.assertIn("melt ", report["melt_version"])
            else:
                with self.assertRaises(FileNotFoundError):
                    nle.melt_roundtrip(beats, Path(td) / "melt-missing", fps=fps)


if __name__ == "__main__":
    unittest.main()
