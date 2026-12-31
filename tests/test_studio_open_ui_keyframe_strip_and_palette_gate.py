# SPDX-License-Identifier: Apache-2.0
"""Unit and offline FFmpeg E2E tests for studio_open_ui_keyframe_strip_and_palette_gate."""

from __future__ import annotations

import importlib.util
import math
import os
import pathlib
import shutil
import struct
import subprocess
import tempfile
import unittest
import zlib

_MOD_PATH = (
    pathlib.Path(__file__).resolve().parents[1]
    / "shared"
    / "scripts"
    / "studio_open_ui_keyframe_strip_and_palette_gate.py"
)
_SPEC = importlib.util.spec_from_file_location("studio_open_ui_keyframe_strip_and_palette_gate", _MOD_PATH)
assert _SPEC is not None and _SPEC.loader is not None
gate = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(gate)


def _decode_png_rgb_dimensions_and_variance(png_path: pathlib.Path) -> tuple[int, int, float]:
    """Minimal stdlib PNG reader returning (width, height, mean_abs_tile_center_rgb_spread)."""
    data = png_path.read_bytes()
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise AssertionError("Not a valid PNG signature")
    pos = 8
    width = 0
    height = 0
    bit_depth = 0
    color_type = 0
    idat_chunks: list[bytes] = []
    while pos + 8 <= len(data):
        length = struct.unpack(">I", data[pos : pos + 4])[0]
        ctype = data[pos + 4 : pos + 8]
        chunk = data[pos + 8 : pos + 8 + length]
        pos += 12 + length
        if ctype == b"IHDR":
            width, height, bit_depth, color_type = struct.unpack(">IIBB", chunk[:10])
        elif ctype == b"IDAT":
            idat_chunks.append(chunk)
        elif ctype == b"IEND":
            break
    if width <= 0 or height <= 0 or not idat_chunks:
        raise AssertionError("Incomplete PNG image data")
    if bit_depth != 8 or color_type not in (2, 6):
        raise AssertionError(f"Unexpected PNG format: depth={bit_depth} color_type={color_type}")
    bpp = 3 if color_type == 2 else 4
    stride = width * bpp
    raw = zlib.decompress(b"".join(idat_chunks))
    rows: list[bytearray] = []
    offset = 0
    for r in range(height):
        ftype = raw[offset]
        offset += 1
        row = bytearray(raw[offset : offset + stride])
        offset += stride
        prev = rows[r - 1] if r > 0 else bytearray(stride)
        if ftype == 1:
            for i in range(bpp, stride):
                row[i] = (row[i] + row[i - bpp]) & 0xFF
        elif ftype == 2:
            for i in range(stride):
                row[i] = (row[i] + prev[i]) & 0xFF
        elif ftype == 3:
            for i in range(stride):
                left = row[i - bpp] if i >= bpp else 0
                row[i] = (row[i] + ((left + prev[i]) >> 1)) & 0xFF
        elif ftype == 4:
            for i in range(stride):
                a = row[i - bpp] if i >= bpp else 0
                b = prev[i]
                c = prev[i - bpp] if i >= bpp else 0
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                pr = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
                row[i] = (row[i] + pr) & 0xFF
        rows.append(row)
    tile_w = width // 4
    samples: list[tuple[int, int, int]] = []
    mid_row = rows[height // 2]
    for ti in range(4):
        px = (ti * tile_w + tile_w // 2) * bpp
        samples.append((mid_row[px], mid_row[px + 1], mid_row[px + 2]))
    spread = 0.0
    pairs = 0
    for i in range(len(samples)):
        for j in range(i + 1, len(samples)):
            spread += sum(abs(samples[i][c] - samples[j][c]) for c in range(3)) / 3.0
            pairs += 1
    return width, height, (spread / pairs if pairs else 0.0)


class TestStudioOpenUiKeyframeStripGate(unittest.TestCase):
    def test_detect_interaction_onset_from_035s_diffs(self) -> None:
        samples = [
            (0.00, 0.001),
            (0.35, 0.002),
            (0.70, 0.031),
            (1.05, 0.084),
            (1.40, 0.022),
            (1.75, 0.004),
        ]
        res = gate.detect_interaction_onset_from_l1_diffs(samples)
        self.assertTrue(res["ok"])
        self.assertEqual(res["phases_s"]["t0_idle"], 0.35)
        self.assertEqual(res["phases_s"]["t1_trigger_onset"], 0.70)
        self.assertEqual(res["phases_s"]["t2_mid_flight_peak"], 1.05)
        self.assertEqual(res["phases_s"]["t3_settled"], 1.75)

    def test_flat_recording_rejected(self) -> None:
        flat = [(0.0, 0.001), (0.35, 0.002), (0.70, 0.001), (1.05, 0.001)]
        res = gate.detect_interaction_onset_from_l1_diffs(flat)
        self.assertFalse(res["ok"])
        self.assertEqual(res["reason"], "NO_INTERACTION_MOTION_DETECTED")

    def test_shorts_callout_card_safe_bounds(self) -> None:
        ok = gate.validate_shorts_interaction_callout_card((96.0, 520.0, 760.0, 1280.0))
        self.assertTrue(ok["ok"])
        self.assertEqual(ok["screen_center"], (540.0, 960.0))
        self.assertEqual(ok["card_width_px"], 664.0)
        self.assertEqual(ok["card_height_px"], 760.0)

        overlap = gate.validate_shorts_interaction_callout_card((96.0, 520.0, 860.0, 1280.0))
        self.assertIn("PIXEL_COMPANION_OVERLAP_ABOVE_X772", overlap["violations"])

    def test_legacy_blue_rejected_on_chaoscut_card(self) -> None:
        bad = gate.validate_shorts_interaction_callout_card(
            (96.0, 420.0, 740.0, 980.0), palette_hexes=("#" + "005596",)
        )
        self.assertIn("LEGACY_FORBIDDEN_BLUE_HEX", bad["violations"])

    def test_protocol_whitelisted_ffmpeg_argv(self) -> None:
        argv = gate.build_safe_ffmpeg_strip_argv("clip.mp4", (0.35, 0.70, 1.05, 1.75), "strip.png")
        self.assertIn("-protocol_whitelist", argv)
        self.assertIn("file,pipe", argv)
        with self.assertRaises(ValueError):
            gate.build_safe_ffmpeg_strip_argv("https://openui.lol/clip.mp4", (0, 1, 2, 3), "out.png")

    def test_onset_edge_cases_and_monotonicity(self) -> None:
        with self.assertRaises(ValueError):
            gate.detect_interaction_onset_from_l1_diffs(
                [(0.0, math.nan), (0.35, 0.01), (0.70, 0.05), (1.05, 0.002)]
            )
        with self.assertRaises(ValueError):
            gate.detect_interaction_onset_from_l1_diffs(
                [(0.0, 0.001), (0.35, math.inf), (0.70, 0.05), (1.05, 0.002)]
            )
        with self.assertRaises(ValueError):
            gate.detect_interaction_onset_from_l1_diffs(
                [(False, 0.001), (0.35, 0.01), (0.70, 0.05), (1.05, 0.002)]  # type: ignore[list-item]
            )
        with self.assertRaises(ValueError):
            gate.detect_interaction_onset_from_l1_diffs(
                [(0.0, 0.001), (0.35, 0.002), (0.35, 0.05), (1.05, 0.002)]
            )
        with self.assertRaises(ValueError):
            gate.detect_interaction_onset_from_l1_diffs(
                [(0.0, 0.001), (0.70, 0.002), (0.35, 0.05), (1.05, 0.002)]
            )
        with self.assertRaises(ValueError):
            gate.detect_interaction_onset_from_l1_diffs(
                [(-0.35, 0.001), (0.0, 0.002), (0.35, 0.05), (0.70, 0.002)]
            )
        with self.assertRaises(ValueError):
            gate.detect_interaction_onset_from_l1_diffs(
                [(0.0, 0.001), (0.35, 0.002), (0.70, 0.05), (1.05, 0.002)],
                noise_floor=0.0,
            )
        with self.assertRaises(ValueError):
            gate.detect_interaction_onset_from_l1_diffs(
                [(0.0, 0.001), (0.35, 0.002), (0.70, 0.05), (1.05, 0.002)],
                settle_epsilon=-0.01,
            )

        tail_only = [(0.0, 0.001), (0.35, 0.002), (0.70, 0.003), (1.05, 0.08)]
        res_tail = gate.detect_interaction_onset_from_l1_diffs(tail_only)
        self.assertFalse(res_tail["ok"])
        self.assertEqual(res_tail["reason"], "INSUFFICIENT_POST_ONSET_SAMPLES")

        # Penultimate onset cannot provide strictly increasing t0 < t1 < t2 < t3.
        penult = [(0.0, 0.001), (0.35, 0.002), (0.70, 0.08), (1.05, 0.04)]
        res_penult = gate.detect_interaction_onset_from_l1_diffs(penult)
        self.assertFalse(res_penult["ok"])
        self.assertEqual(res_penult["reason"], "INSUFFICIENT_POST_ONSET_SAMPLES")

        # Non-idle start with no idle->onset transition fails closed.
        noisy_start = [(0.0, 0.90), (0.35, 0.02), (0.70, 0.015), (1.05, 0.002)]
        res_noisy = gate.detect_interaction_onset_from_l1_diffs(noisy_start)
        self.assertFalse(res_noisy["ok"])
        self.assertEqual(res_noisy["reason"], "NO_INTERACTION_MOTION_DETECTED")

        # Non-idle frame 0 followed by real idle->onset->peak->settle ignores frame 0 spike.
        recovered = [
            (0.0, 0.90),
            (0.35, 0.002),
            (0.70, 0.03),
            (1.05, 0.085),
            (1.40, 0.004),
        ]
        res_rec = gate.detect_interaction_onset_from_l1_diffs(recovered)
        self.assertTrue(res_rec["ok"])
        self.assertEqual(res_rec["phases_s"]["t0_idle"], 0.35)
        self.assertEqual(res_rec["phases_s"]["t1_trigger_onset"], 0.70)
        self.assertEqual(res_rec["phases_s"]["t2_mid_flight_peak"], 1.05)
        self.assertEqual(res_rec["phases_s"]["t3_settled"], 1.40)
        self.assertEqual(res_rec["peak_mean_diff"], 0.085)

        # Peak strictly at onset bumps t2 to onset+1 and reports ordered[peak_idx][1].
        peak_at_onset = [
            (0.0, 0.001),
            (0.35, 0.002),
            (0.70, 0.09),
            (1.05, 0.04),
            (1.40, 0.003),
        ]
        res_pao = gate.detect_interaction_onset_from_l1_diffs(peak_at_onset)
        self.assertTrue(res_pao["ok"])
        self.assertEqual(res_pao["phases_s"]["t0_idle"], 0.35)
        self.assertEqual(res_pao["phases_s"]["t1_trigger_onset"], 0.70)
        self.assertEqual(res_pao["phases_s"]["t2_mid_flight_peak"], 1.05)
        self.assertEqual(res_pao["phases_s"]["t3_settled"], 1.40)
        self.assertEqual(res_pao["peak_mean_diff"], 0.04)

        # Reject dict/set containers instead of list/tuple.
        with self.assertRaises(ValueError):
            gate.detect_interaction_onset_from_l1_diffs({(0.0, 0.001), (0.35, 0.002), (0.7, 0.05), (1.05, 0.002)})  # type: ignore[arg-type]

    def test_callout_card_edge_cases_and_legacy_palette(self) -> None:
        inv = gate.validate_shorts_interaction_callout_card((500.0, 900.0, 200.0, 600.0))
        self.assertFalse(inv["ok"])
        self.assertIn("INVALID_CARD_BOX", inv["violations"])

        vert = gate.validate_shorts_interaction_callout_card((100.0, -5.0, 700.0, 1950.0))
        self.assertIn("OUTSIDE_9X16_VERTICAL_BOUNDS", vert["violations"])

        horiz = gate.validate_shorts_interaction_callout_card((50.0, 500.0, 1020.0, 900.0))
        self.assertIn("OUTSIDE_SYMMETRIC_936PX_STAGE", horiz["violations"])

        cue = gate.validate_shorts_interaction_callout_card((100.0, 500.0, 700.0, 900.0), pre_cue_ms=90)
        self.assertIn("PRE_CUE_HOLD_OUT_OF_RANGE", cue["violations"])

        bad_hex = gate.validate_shorts_interaction_callout_card(
            (100.0, 500.0, 700.0, 900.0),
            palette_hexes=("#ZZZZZZ",),
        )
        self.assertIn("INVALID_PALETTE_HEX", bad_hex["violations"])

        legacy_palette = gate.validate_shorts_interaction_callout_card(
            (100.0, 500.0, 700.0, 900.0),
            palette_hexes=("#" + "06" + "080D",),
        )
        self.assertIn("LEGACY_FORBIDDEN_PALETTE_HEX", legacy_palette["violations"])

        with self.assertRaises(ValueError):
            gate.validate_shorts_interaction_callout_card((100.0, math.nan, 700.0, 900.0))
        with self.assertRaises(ValueError):
            gate.validate_shorts_interaction_callout_card((100.0, 500.0, 700.0, 900.0), pre_cue_ms=True)
        with self.assertRaises(ValueError):
            gate.validate_shorts_interaction_callout_card((100.0, 500.0, 700.0, 900.0), has_pixel_companion=1)  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            gate.validate_shorts_interaction_callout_card({0: 100.0, 1: 500.0, 2: 700.0, 3: 900.0})  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            gate.validate_shorts_interaction_callout_card((100.0, 500.0, 700.0, 900.0), palette_hexes={"#0F172A"})  # type: ignore[arg-type]

    def test_ffmpeg_argv_security_and_timestamp_guards(self) -> None:
        bad_paths = [
            "-i",
            "-filter_complex",
            "concat:foo.mp4|bar.mp4",
            "file:///tmp/a.mp4",
            "pipe:0",
            "rtmp://example.com/live",
            "data:video/mp4;base64,AAAA",
            "foo_bar:baz.mp4",
            "playlist.m3u8",
            "stream.sdp",
            "../secret.mp4",
            "clip\x00.mp4",
            "clip\x1b.mp4",
            "\\\\server\\share\\clip.mp4",
            "",
        ]
        for bad in bad_paths:
            with self.subTest(bad_input=bad):
                with self.assertRaises(ValueError):
                    gate.build_safe_ffmpeg_strip_argv(bad, (0.0, 0.35, 0.70, 1.05), "strip.png")
            with self.subTest(bad_output=bad):
                with self.assertRaises(ValueError):
                    gate.build_safe_ffmpeg_strip_argv("clip.mp4", (0.0, 0.35, 0.70, 1.05), bad)

        # Normalized/realpath and inode aliasing rejected.
        with self.assertRaises(ValueError):
            gate.build_safe_ffmpeg_strip_argv("./clip.mp4", (0.0, 0.35, 0.70, 1.05), "clip.mp4")

        with tempfile.TemporaryDirectory() as td:
            src = pathlib.Path(td) / "a.mp4"
            src.write_bytes(b"mp4")
            hard = pathlib.Path(td) / "b.png"
            os.link(src, hard)
            with self.assertRaises(ValueError):
                gate.build_safe_ffmpeg_strip_argv(str(src), (0.0, 0.35, 0.70, 1.05), str(hard))
            if hasattr(os, "mkfifo"):
                fifo = pathlib.Path(td) / "in.fifo"
                os.mkfifo(fifo)
                with self.assertRaises(ValueError):
                    gate.build_safe_ffmpeg_strip_argv(str(fifo), (0.0, 0.35, 0.70, 1.05), str(pathlib.Path(td) / "out.png"))

        for bad_ts in [
            (0.0, 0.35, 0.70),
            (-0.1, 0.35, 0.70, 1.05),
            (0.0, 0.35, 0.35, 1.05),
            (0.0, 0.70, 0.35, 1.05),
            (0.0, math.nan, 0.70, 1.05),
            (0.0, 0.01, 0.70, 1.05),
            (0.0, 0.35, 0.70, 1e308),
        ]:
            with self.subTest(bad_ts=bad_ts):
                with self.assertRaises(ValueError):
                    gate.build_safe_ffmpeg_strip_argv("clip.mp4", bad_ts, "strip.png")

        for bad_fps in (0.0, -30.0, math.nan, math.inf, True):
            with self.subTest(bad_fps=bad_fps):
                with self.assertRaises(ValueError):
                    gate.build_safe_ffmpeg_strip_argv("clip.mp4", (0.0, 0.35, 0.70, 1.05), "strip.png", fps=bad_fps)  # type: ignore[arg-type]

        with self.assertRaises(ValueError):
            gate.build_safe_ffmpeg_strip_argv("clip.mp4", {0.0, 0.35, 0.70, 1.05}, "strip.png")  # type: ignore[arg-type]

    @unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg not installed")
    def test_offline_ffmpeg_e2e_strip_generation(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            clip = root / "synthetic_phases.mp4"
            strip = root / "strip.png"
            # 2.8s 30fps MP4: idle (0..0.75s) -> subtle onset (0.75..1.15s)
            # -> global peak flash (1.15..1.55s) -> settled crimson (1.55..2.80s).
            synth_cmd = [
                "ffmpeg",
                "-nostdin",
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                "color=c=0x0F172A:s=360x640:r=30:d=0.75",
                "-f",
                "lavfi",
                "-i",
                "color=c=0x1E293B:s=360x640:r=30:d=0.40",
                "-f",
                "lavfi",
                "-i",
                "color=c=0xF8FAFC:s=360x640:r=30:d=0.40",
                "-f",
                "lavfi",
                "-i",
                "color=c=0xC4162A:s=360x640:r=30:d=1.25",
                "-filter_complex",
                "[0:v][1:v][2:v][3:v]concat=n=4:v=1:a=0,format=yuv420p",
                "-c:v",
                "libx264",
                "-pix_fmt",
                "yuv420p",
                str(clip),
            ]
            subprocess.run(synth_cmd, check=True, timeout=30)

            raw_proc = subprocess.run(
                [
                    "ffmpeg",
                    "-nostdin",
                    "-v",
                    "error",
                    "-protocol_whitelist",
                    "file,pipe",
                    "-i",
                    str(clip),
                    "-vf",
                    "fps=1/0.35,scale=32:56,format=rgb24",
                    "-f",
                    "rawvideo",
                    "pipe:1",
                ],
                check=True,
                capture_output=True,
                timeout=30,
            )
            frame_bytes = 32 * 56 * 3
            raw_buf = raw_proc.stdout
            n_frames = len(raw_buf) // frame_bytes
            self.assertGreaterEqual(n_frames, 7)
            samples: list[tuple[float, float]] = [(0.0, 0.0)]
            prev = raw_buf[:frame_bytes]
            for i in range(1, n_frames):
                cur = raw_buf[i * frame_bytes : (i + 1) * frame_bytes]
                mean_l1 = sum(abs(a - b) for a, b in zip(prev, cur)) / (frame_bytes * 255.0)
                samples.append((round(i * 0.35, 3), mean_l1))
                prev = cur

            detected = gate.detect_interaction_onset_from_l1_diffs(samples)
            self.assertTrue(detected["ok"], msg=f"samples={samples}")
            phases = detected["phases_s"]
            ts = (
                phases["t0_idle"],
                phases["t1_trigger_onset"],
                phases["t2_mid_flight_peak"],
                phases["t3_settled"],
            )
            self.assertLess(ts[0], ts[1])
            self.assertLess(ts[1], ts[2])
            self.assertLess(ts[2], ts[3])

            argv = gate.build_safe_ffmpeg_strip_argv(str(clip), ts, str(strip))
            self.assertIn("-protocol_whitelist", argv)
            self.assertIn("file,pipe", argv)
            subprocess.run(argv, check=True, timeout=30)

            self.assertTrue(strip.is_file())
            width, height, spread = _decode_png_rgb_dimensions_and_variance(strip)
            self.assertEqual(width, 4 * 360)
            self.assertEqual(height, 640)
            self.assertGreater(spread, 20.0, msg="Expected distinct non-blank phase tiles")


if __name__ == "__main__":
    unittest.main()
