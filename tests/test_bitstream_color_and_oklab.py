#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Unit tests for bitstream BT.709 color/forensics gate and OKLab world primitives."""
from __future__ import annotations

import importlib.util
import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT_PATH = REPO_ROOT / "skills/video-qa-gate/scripts/bitstream_color_and_flash_check.py"
TSX_PATH = REPO_ROOT / "skills/motion-compositing-and-joins/templates/ChaosCutWorldPrimitives.tsx"
CARD_PATH = REPO_ROOT / "cards/aspects/color-worlds-and-forensics.md"

_SPEC = importlib.util.spec_from_file_location("bitstream_color_and_flash_check", SCRIPT_PATH)
assert _SPEC and _SPEC.loader
MOD = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(MOD)


def _ff(*args: str, timeout: int = 30) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["ffmpeg", "-nostdin", "-y", "-v", "error", "-threads", "2", *args],
        capture_output=True,
        text=True,
        timeout=timeout,
        check=True,
    )


def _run_gate(*args: str, timeout: int = 30) -> tuple[int, dict]:
    proc = subprocess.run(
        [sys.executable, str(SCRIPT_PATH), *args, "--json"],
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    payload = json.loads(proc.stdout)
    return proc.returncode, payload


def _make_tagged_bt709(out_path: Path, size: str = "320x180", fps: int = 30, dur: float = 0.6) -> None:
    _ff(
        "-f", "lavfi", "-i", f"color=c=#141820:s={size}:r={fps}:d={dur}",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-g", "15",
        "-x264-params", "colorprim=bt709:transfer=bt709:colormatrix=bt709:fullrange=off",
        "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709", "-color_range", "tv",
        str(out_path) + ".untagged.mp4",
    )
    # FFmpeg 7 no longer writes the MP4 colr box on encode; remux losslessly with +write_colr
    # so the fixture carries the container colr (nclx bt709/bt709/bt709, tv) the gate checks.
    _ff("-i", str(out_path) + ".untagged.mp4", "-c", "copy", "-movflags", "+write_colr", str(out_path))


class TestBitstreamColorAndFlash(unittest.TestCase):
    def test_container_bt709_over_untagged_2_2_1_vui_fails_with_explicit_diff(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            raw = Path(td) / "raw.h264"
            mp4 = Path(td) / "mismatch.mp4"
            _ff(
                "-f", "lavfi", "-i", "color=c=#20242C:s=160x90:r=30:d=0.4",
                "-c:v", "libx264", "-pix_fmt", "yuv420p",
                "-x264-params", "colorprim=undef:transfer=undef:colormatrix=bt709:fullrange=off",
                "-f", "h264", str(raw),
            )
            _ff(
                "-i", str(raw), "-c:v", "copy",
                "-color_primaries", "bt709", "-color_trc", "bt709",
                "-colorspace", "bt709", "-color_range", "tv",
                str(mp4),
            )
            rc, report = _run_gate(str(mp4), "--color-only")
            self.assertEqual(rc, 1)
            self.assertFalse(report["ok"])
            self.assertEqual(report["color"]["bitstream_vui"]["codes"][:3], [2, 2, 1])
            joined = "\n".join(report["color"]["diffs"])
            self.assertIn("mismatch", joined)
            self.assertIn("color_primaries", joined)
            self.assertIn("color_transfer", joined)
            self.assertIn("unknown(2)", joined)

    def test_fully_tagged_bt709_tv_range_passes(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            mp4 = Path(td) / "ok.mp4"
            _make_tagged_bt709(mp4)
            rc_c, rep_c = _run_gate(str(mp4), "--color-only")
            self.assertEqual(rc_c, 0, msg=rep_c)
            self.assertTrue(rep_c["ok"])
            self.assertEqual(rep_c["color"]["bitstream_vui"]["codes"], [1, 1, 1, 0])
            self.assertEqual(rep_c["color"]["container"]["colr_box"]["codes"], [1, 1, 1, 0])

            rc_f, rep_f = _run_gate(str(mp4))
            self.assertEqual(rc_f, 0, msg=rep_f)
            self.assertTrue(rep_f["local_flash"]["ok"])
            self.assertEqual(rep_f["local_flash"]["flash_count"], 0)
            self.assertTrue(rep_f["pts_jitter"]["ok"])
            self.assertTrue(rep_f["av_start_skew"]["ok"])

    def test_full_range_flag_fails_color_only(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            mp4 = Path(td) / "fullrange.mp4"
            _ff(
                "-f", "lavfi", "-i", "color=c=#141820:s=160x90:r=30:d=0.4",
                "-c:v", "libx264", "-pix_fmt", "yuv420p",
                "-x264-params", "colorprim=bt709:transfer=bt709:colormatrix=bt709:fullrange=on",
                "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709", "-color_range", "pc",
                str(mp4),
            )
            rc, report = _run_gate(str(mp4), "--color-only")
            self.assertEqual(rc, 1)
            self.assertIn("color_range", "\n".join(report["color"]["diffs"]))

    def test_injected_16x16_white_glitch_caught_at_exact_frame(self) -> None:
        glitch_frame = 7
        w, h, n_frames = 320, 180, 16
        with tempfile.TemporaryDirectory() as td:
            mp4 = Path(td) / "glitch.mp4"
            frames = np.full((n_frames, h, w, 3), 24, dtype=np.uint8)
            frames[glitch_frame, 60:76, 120:136, :] = 255
            cmd = [
                "ffmpeg", "-nostdin", "-y", "-v", "error", "-threads", "2",
                "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{w}x{h}", "-r", "30", "-i", "-",
                "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "10", "-g", "1",
                "-x264-params", "colorprim=bt709:transfer=bt709:colormatrix=bt709:fullrange=off",
                "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709", "-color_range", "tv",
                str(mp4),
            ]
            proc = subprocess.run(cmd, input=frames.tobytes(), capture_output=True, timeout=30)
            self.assertEqual(proc.returncode, 0, msg=proc.stderr.decode("utf-8", errors="replace"))
            rc, report = _run_gate(str(mp4))
            self.assertEqual(rc, 1)
            self.assertFalse(report["local_flash"]["ok"])
            detected_frames = [item["frame"] for item in report["local_flash"]["flashes"]]
            self.assertEqual(detected_frames, [glitch_frame])

    def test_pulldown_matcher_detects_cadences(self) -> None:
        for label, pat in [("24->60", [1, 0, 0, 1, 0]), ("25->60", [1, 0, 0, 1, 0, 1, 0, 1, 0, 0, 1, 0]), ("30->60", [1, 0])]:
            diffs = [4.0 if pat[i % len(pat)] else 0.05 for i in range(60)]
            res = MOD.detect_pulldown(diffs, fps=60.0)
            self.assertFalse(res["ok"], msg=label)
            self.assertEqual(res["detected_cadence"], label)
        native = [4.0] * 60
        self.assertTrue(MOD.detect_pulldown(native, fps=60.0)["ok"])
        self.assertTrue(MOD.detect_pulldown([4.0, 0.05] * 20, fps=30.0)["ok"])

    def test_av_start_skew_detected(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            mp4 = Path(td) / "skew.mp4"
            _ff(
                "-f", "lavfi", "-i", "color=c=#141820:s=160x90:r=30:d=0.6",
                "-itsoffset", "0.08",
                "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo:d=0.6",
                "-c:v", "libx264", "-pix_fmt", "yuv420p",
                "-x264-params", "colorprim=bt709:transfer=bt709:colormatrix=bt709:fullrange=off",
                "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709", "-color_range", "tv",
                "-c:a", "aac", "-b:a", "192k", "-shortest",
                str(mp4),
            )
            res = MOD.check_av_start_skew(mp4, fps=30.0)
            self.assertFalse(res["ok"], msg=res)
            self.assertGreater(res["skew_frames"], 0.55)

    def test_packet_jitter_check_rejects_vfr_gap(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            c1 = Path(td) / "c1.mp4"
            c2 = Path(td) / "c2.mp4"
            lst = Path(td) / "list.txt"
            out = Path(td) / "vfr.mp4"
            _make_tagged_bt709(c1, size="160x90", fps=30, dur=0.2)
            _make_tagged_bt709(c2, size="160x90", fps=24, dur=0.2)
            lst.write_text(f"file '{c1}'\nfile '{c2}'\n", encoding="utf-8")
            _ff("-f", "concat", "-safe", "0", "-i", str(lst), "-c", "copy", str(out))
            res = MOD.check_packet_jitter(out, fps=30.0)
            self.assertFalse(res["ok"], msg=res)
            self.assertGreater(res["max_jitter_frames"], 0.15)


class TestOklabAndWorldPrimitives(unittest.TestCase):
    def test_oklab_roundtrip_and_components_via_node(self) -> None:
        node = shutil.which("node")
        self.assertIsNotNone(node, "node runtime required for TSX primitive verification")
        tsx_src = TSX_PATH.read_text(encoding="utf-8")
        # Extract pure TypeScript exports up to BisquareStageGroundProps, then verify component return contract.
        marker = "export interface BisquareStageGroundProps"
        self.assertIn(marker, tsx_src)
        pure_ts = tsx_src.split(marker, 1)[0]
        pure_ts = re.sub(r'^import .*;\n', "", pure_ts, flags=re.MULTILINE)
        # Verify LuminanceGatedGrain calls luminanceGatedGrainParams and returns null when params === null.
        self.assertIn("if (params === null) {\n    return null;\n  }", tsx_src)
        self.assertIn("baseFrequency={params.baseFrequency}", tsx_src)
        self.assertIn("numOctaves={params.numOctaves}", tsx_src)
        self.assertIn("seed={params.seed}", tsx_src)

        driver = f"""
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import os from "node:os";
import {{ pathToFileURL }} from "node:url";

const purePath = path.join(os.tmpdir(), `cc_oklab_${{process.pid}}.ts`);
fs.writeFileSync(purePath, {json.dumps(pure_ts)}, "utf8");
const mod = await import(pathToFileURL(purePath).href);
fs.unlinkSync(purePath);

let maxErr = 0;
const steps = [0, 1, 16, 32, 64, 127, 128, 192, 243, 244, 246, 254, 255];
for (const ri of steps) {{
  for (const gi of [0, 64, 128, 200, 255]) {{
    for (const bi of [0, 32, 128, 246, 255]) {{
      const lab = mod.srgbToOklab(ri / 255, gi / 255, bi / 255);
      const [ro, go, bo] = mod.oklabToSrgb(lab);
      maxErr = Math.max(maxErr, Math.abs(ro - ri / 255), Math.abs(go - gi / 255), Math.abs(bo - bi / 255));
    }}
  }}
}}
for (const hex of ["#000000", "#08090C", "#141820", "#FFFFFF", "#F3F4F6", "#FF00FF", "#FFD23F"]) {{
  const [r, g, b] = mod.parseHexRgb(hex);
  const back = mod.oklabToSrgb(mod.srgbToOklab(r, g, b));
  assert.equal(mod.rgb01ToHex(back), hex, `hex round-trip failed for ${{hex}}`);
}}
assert.ok(maxErr <= 1 / 255, `OKLab round-trip maxErr=${{maxErr}} > 1/255`);

// Luminance-gated grain hard-disabled on light brand plates (Y709 >= 0.60).
assert.ok(mod.relativeLuminance709("#FFFFFF") >= 0.60);
assert.ok(mod.relativeLuminance709("#F3F4F6") >= 0.60);
assert.equal(mod.shouldRenderGrain("#FFFFFF"), false);
assert.equal(mod.shouldRenderGrain("#F3F4F6"), false);
assert.equal(mod.luminanceGatedGrainParams(3, "#FFFFFF"), null);
assert.equal(mod.luminanceGatedGrainParams(3, "#F3F4F6"), null);

// Enabled on dark ground with exact spec parameters.
const g = mod.luminanceGatedGrainParams(11, "#141820");
assert.ok(g !== null);
assert.equal(g.baseFrequency, 0.85);
assert.equal(g.numOctaves, 2);
assert.equal(g.seed, 3);
assert.equal(g.opacity, 0.015);

// Anti-banding dither parameters.
const d = mod.antiBandingDitherParams(50, 0.5);
assert.equal(d.baseFrequency, 1.1);
assert.equal(d.numOctaves, 1);
assert.equal(d.seed, 2);
assert.ok(Math.abs(d.opacity - 0.035) < 1e-9);

// Bisquare stage ground: 9 stops, #000000 -> #08090C clamp, lift caps.
const darkStops = mod.buildBisquareStops("#000000", 0.99);
assert.equal(darkStops.length, 9);
assert.equal(darkStops[8].color, "#08090C");
const cappedDark = mod.buildBisquareStops("#000000", 0.30);
assert.equal(darkStops[0].color, cappedDark[0].color);
const defDark = mod.buildBisquareStops("#141820");
assert.equal(defDark[0].color, mod.liftOklabHex("#141820", 0.14));

const lightStops = mod.buildBisquareStops("#F3F4F6", 0.99);
assert.equal(lightStops.length, 9);
assert.equal(lightStops[0].color, mod.liftOklabHex("#F3F4F6", 0.04));
assert.equal(lightStops[8].color, "#F3F4F6");

// mixOklabHex endpoints.
assert.equal(mod.mixOklabHex("#141820", "#FFFFFF", 0), "#141820");
assert.equal(mod.mixOklabHex("#141820", "#FFFFFF", 1), "#FFFFFF");

console.log(JSON.stringify({{ ok: true, maxErr }}));
"""
        proc = subprocess.run(
            [node, "--experimental-strip-types", "--input-type=module", "-e", driver],
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stdout + "\n" + proc.stderr)
        data = json.loads(proc.stdout.strip().splitlines()[-1])
        self.assertTrue(data["ok"])
        self.assertLessEqual(data["maxErr"], 1.0 / 255.0)

    def test_qa_gate_pace_fail_on_quiet_zero_does_not_enable_flag(self) -> None:
        qa_txt = (REPO_ROOT / "skills/video-qa-gate/scripts/qa_gate.sh").read_text(encoding="utf-8")
        self.assertNotIn("${PACE_FAIL_ON_QUIET:+--fail-on-quiet}", qa_txt)
        self.assertIn('[ "${PACE_FAIL_ON_QUIET:-0}" = "1" ] && _pf_args=(--fail-on-quiet)', qa_txt)
        self.assertIn('EDIT_JSON not found', qa_txt)
        self.assertIn('JOINS_JSON not found', qa_txt)

    def test_owned_files_have_no_em_dash_or_gpl_eq(self) -> None:
        banned_filter = "e" + "q="
        for p in (SCRIPT_PATH, TSX_PATH, CARD_PATH, Path(__file__).resolve()):
            txt = p.read_text(encoding="utf-8")
            self.assertNotIn("\u2014", txt, msg=f"U+2014 found in {p}")
            self.assertNotIn(banned_filter, txt, msg=f"GPL filter found in {p}")


if __name__ == "__main__":
    unittest.main()
