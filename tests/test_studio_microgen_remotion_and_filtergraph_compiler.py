# SPDX-License-Identifier: MIT
"""Unit tests for Wave CMG-CUT-E1 Remotion TSX & FFmpeg filtergraph compiler."""
from __future__ import annotations

import json
import math
import os
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "shared" / "scripts"))
import studio_microgen_remotion_and_filtergraph_compiler as mod  # noqa: E402


def _legacy_blue_hex() -> str:
    return "#" + bytes((0x00, 0x55, 0x96)).hex().upper()


class TestStudioMicroGen(unittest.TestCase):
    def test_emit_tsx_and_reject_legacy_blue(self) -> None:
        tsx = mod.emit_remotion_scene_props("HeroScene", 30, 150, "#0F172A", "#C4162A", gpu_vram_mib=0)
        self.assertIn("cpuOnlyFailover: true", tsx)
        with self.assertRaises(ValueError):
            mod.emit_remotion_scene_props("Bad", 30, 90, _legacy_blue_hex(), "#C4162A")
        with self.assertRaises(ValueError):
            mod.emit_remotion_scene_props("GpuBad", 30, 90, gpu_vram_mib=128)

    def test_ffmpeg_cmd_locks_whitelist_and_alimiter(self) -> None:
        house_path = Path(__file__).resolve().parents[1] / "shared" / "house-standards.json"
        house = json.loads(house_path.read_text(encoding="utf-8"))
        exp_lufs = float(house["loudness"]["integrated_lufs"])
        exp_tp = float(house["loudness"]["true_peak_max_dbtp"])
        exp_lim = float(house["loudness"]["alimiter_limit_linear_2dbtp"])
        exp_lvl = 1 if house["loudness"]["alimiter_auto_level"] else 0
        exp_sr = int(house["qa_thresholds"]["audio_sample_rate_hz"])

        cmd = mod.build_ffmpeg_filtergraph_cmd("in.mp4", "out.mp4")
        self.assertIn("-protocol_whitelist", cmd)
        self.assertIn("file,pipe", cmd)
        self.assertLess(cmd.index("-protocol_whitelist"), cmd.index("-i"))
        self.assertIn("-ar", cmd)
        self.assertEqual(cmd[cmd.index("-ar") + 1], str(exp_sr))
        af = cmd[cmd.index("-af") + 1]
        self.assertIn(f"alimiter=limit={exp_lim}:level={exp_lvl}", af)
        self.assertIn(f"I={exp_lufs:.1f}:TP={exp_tp:.1f}", af)
        with self.assertRaises(ValueError):
            mod.build_ffmpeg_filtergraph_cmd("in.mp4", "out.mp4", true_peak=exp_tp + 1.0)
        with self.assertRaises(ValueError):
            mod.build_ffmpeg_filtergraph_cmd("in.mp4", "out.mp4", lufs=-1000.0)

    def test_sfx_manifest_and_nofollow(self) -> None:
        m = json.loads(
            mod.build_sfx_manifest([{"frame": 45, "cue": "whoosh"}, {"frame": 10, "cue": "tick"}])
        )
        self.assertEqual(m["schema"], "ce-sfx-manifest/v1")
        self.assertEqual(m["events"][0]["frame"], 10)
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "c.cmg1")
            with open(p, "wb") as f:
                f.write(b"CMG1")
            self.assertEqual(mod.verify_cartridge_nofollow(p), 4)
            lnk = os.path.join(td, "l.cmg1")
            os.symlink(p, lnk)
            with self.assertRaises(OSError):
                mod.verify_cartridge_nofollow(lnk)

    def test_hardening_rejects_bad_inputs(self) -> None:
        for bad_id in ("1Bad", "bad-id", "bad id", "Hero\n", "Hero;alert(1)"):
            with self.assertRaises(ValueError):
                mod.emit_remotion_scene_props(bad_id, 30, 90)

        with self.assertRaises(ValueError):
            mod.validate_caliber_hex("#0F172A\n")

        with self.assertRaises(ValueError):
            mod.emit_remotion_scene_props("Ok", True, 90)  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            mod.emit_remotion_scene_props("Ok", 30, False)  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            mod.emit_remotion_scene_props("Ok", 30, 90, gpu_vram_mib=False)  # type: ignore[arg-type]

        for bad_num in (True, False, math.nan, math.inf, -math.inf):
            with self.assertRaises(ValueError):
                mod.build_ffmpeg_filtergraph_cmd("in.mp4", "out.mp4", lufs=bad_num)  # type: ignore[arg-type]
            with self.assertRaises(ValueError):
                mod.build_ffmpeg_filtergraph_cmd("in.mp4", "out.mp4", true_peak=bad_num)  # type: ignore[arg-type]

        for bad_op in (
            "-bad.mp4",
            "http://example.com/a.mp4",
            "\u200b-i",
            "\u200bhttp://example.invalid/",
            "file:///etc/passwd",
            "concat:a.mp4|b.mp4",
            "bad\n.mp4",
        ):
            with self.assertRaises(ValueError, msg=f"in={bad_op!r}"):
                mod.build_ffmpeg_filtergraph_cmd(bad_op, "out.mp4")
            with self.assertRaises(ValueError, msg=f"out={bad_op!r}"):
                mod.build_ffmpeg_filtergraph_cmd("in.mp4", bad_op)
        with self.assertRaises(ValueError):
            mod.build_ffmpeg_filtergraph_cmd("same.mp4", "same.mp4")

        with self.assertRaises(ValueError):
            mod.build_sfx_manifest("not-a-seq")  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            mod.build_sfx_manifest(b"bytes")  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            mod.build_sfx_manifest([{"frame": True, "cue": "tick"}])  # type: ignore[list-item]
        with self.assertRaises(ValueError):
            mod.build_sfx_manifest([{"frame": 1, "cue": "tick", "gainDb": math.nan}])
        with self.assertRaises(ValueError):
            mod.build_sfx_manifest([{"frame": 0, "cue": "tick\n\x1b[31m"}])
        with tempfile.TemporaryDirectory() as td:
            fifo = os.path.join(td, "pipe.cmg1")
            os.mkfifo(fifo)
            with self.assertRaises((OSError, ValueError)):
                mod.verify_cartridge_nofollow(fifo)


if __name__ == "__main__":
    unittest.main()
