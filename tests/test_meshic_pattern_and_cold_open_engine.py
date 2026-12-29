# SPDX-License-Identifier: Apache-2.0
"""Unit tests for Chaos Cut Meshic plate compiler & 0.6s cold-open engine."""

from __future__ import annotations

import struct
import sys
import unittest
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "shared" / "scripts"))

import meshic_pattern_and_cold_open_engine as engine


def _parse_png_chunks(data: bytes) -> dict[bytes, bytes]:
    chunks: dict[bytes, bytes] = {}
    pos = 8
    while pos < len(data):
        length = struct.unpack(">I", data[pos : pos + 4])[0]
        tag = data[pos + 4 : pos + 8]
        payload = data[pos + 8 : pos + 8 + length]
        crc_actual = struct.unpack(">I", data[pos + 8 + length : pos + 12 + length])[0]
        crc_expected = zlib.crc32(tag + payload) & 0xFFFFFFFF
        if crc_actual != crc_expected:
            raise AssertionError(f"CRC mismatch for {tag!r}: {crc_actual:#x} != {crc_expected:#x}")
        chunks[tag] = payload
        pos += 12 + length
    return chunks


class TestMeshicPatternAndColdOpenEngine(unittest.TestCase):
    def test_morph_schedule_18_frames_0_6s(self) -> None:
        sched = engine.build_cold_open_morph_schedule(total_frames=18, fps=30, start_cell_size=48, end_cell_size=4)
        self.assertEqual(len(sched), 18)
        self.assertEqual(sched[0].cell_size, 48)
        self.assertEqual(sched[-1].cell_size, 4)
        self.assertLessEqual(sched[-1].time_s, 0.6)

    def test_morph_cell_size_monotonically_non_increasing(self) -> None:
        sched = engine.build_cold_open_morph_schedule()
        for i in range(1, len(sched)):
            self.assertLessEqual(sched[i].cell_size, sched[i - 1].cell_size)

    def test_wcag_231_pse_zero_reversals(self) -> None:
        sched = engine.build_cold_open_morph_schedule()
        self.assertEqual(engine.count_luminance_reversals(sched), 0)
        safe, hz = engine.verify_wcag_231_pse_safe(sched, max_hz=3.0)
        self.assertTrue(safe)
        self.assertEqual(hz, 0.0)

    def test_wcag_231_pse_detects_single_flash_and_burst(self) -> None:
        single_flash = [
            engine.MorphFrame(0, 0.0, 16, 0.1),
            engine.MorphFrame(1, 0.25, 16, 0.9),
            engine.MorphFrame(2, 0.5, 16, 0.1),
        ]
        self.assertEqual(engine.count_luminance_reversals(single_flash), 1)
        safe, hz = engine.verify_wcag_231_pse_safe(single_flash)
        self.assertTrue(safe)
        self.assertEqual(hz, 2.0)

        # 7 reversals packed into 0.5s inside a 10s schedule = 4 flashes in 1s window.
        burst = [engine.MorphFrame(i, round(i * 0.06, 4), 16, 0.9 if i % 2 else 0.1) for i in range(9)]
        burst.append(engine.MorphFrame(9, 10.0, 16, 0.1))
        self.assertEqual(engine.count_luminance_reversals(burst), 7)
        safe_burst, hz_burst = engine.verify_wcag_231_pse_safe(burst)
        self.assertFalse(safe_burst)
        self.assertEqual(hz_burst, 4.0)

        # Short clip exceeding 3.0 Hz overall.
        fast = [engine.MorphFrame(i, round(i * 0.1, 4), 16, 0.9 if i % 2 else 0.1) for i in range(5)]
        safe_fast, hz_fast = engine.verify_wcag_231_pse_safe(fast)
        self.assertFalse(safe_fast)
        self.assertGreater(hz_fast, 3.0)

        self.assertEqual(engine.verify_wcag_231_pse_safe([single_flash[0]]), (True, 0.0))

    def test_wcag_231_pse_rejects_invalid_inputs(self) -> None:
        valid = engine.build_cold_open_morph_schedule()
        for bad_hz in (float("nan"), float("inf"), -0.1, 3.1, True, "3.0"):
            with self.assertRaises(ValueError):
                engine.verify_wcag_231_pse_safe(valid, max_hz=bad_hz)  # type: ignore[arg-type]
        for bad_sched in (
            "not-a-schedule",
            [object()],
            [engine.MorphFrame(0, 0.2, 8, 0.5), engine.MorphFrame(1, 0.2, 8, 0.6)],
            [engine.MorphFrame(0, 0.3, 8, 0.5), engine.MorphFrame(1, 0.1, 8, 0.6)],
            [engine.MorphFrame(0, 0.0, 8, float("nan")), engine.MorphFrame(1, 0.1, 8, 0.5)],
            [engine.MorphFrame(0, 0.0, 8, 1.2), engine.MorphFrame(1, 0.1, 8, 0.5)],
            [engine.MorphFrame(0, 0.0, 8, True), engine.MorphFrame(1, 0.1, 8, 0.5)],  # type: ignore[arg-type]
        ):
            with self.assertRaises(ValueError):
                engine.verify_wcag_231_pse_safe(bad_sched)  # type: ignore[arg-type]

    def test_all_six_plate_effects_compile_distinct_svg(self) -> None:
        rendered: dict[str, str] = {}
        for effect in engine.SUPPORTED_EFFECTS:
            svg = engine.compile_plate_svg(effect, width=360, height=640, cell_size=36)
            self.assertIn("<path fill=", svg)
            self.assertIn('viewBox="0 0 360 640"', svg)
            rendered[effect] = svg
        self.assertEqual(len(set(rendered.values())), len(engine.SUPPORTED_EFFECTS))

    def test_plate_svg_handles_tiny_and_oversized_cell_size(self) -> None:
        tiny = engine.compile_plate_svg("lego_mosaic", width=1, height=1, cell_size=1)
        self.assertIn("M0,0h1v1h-1z", tiny)
        oversized = engine.compile_plate_svg("halftone_dots", width=16, height=16, cell_size=36)
        self.assertIn("<path fill=", oversized)
        self.assertIn('viewBox="0 0 16 16"', oversized)

    def test_transparent_plate_has_no_bg_rect(self) -> None:
        svg = engine.compile_plate_svg("halftone_dots", width=360, height=640, cell_size=36, bg_hex=None)
        self.assertNotIn("<rect ", svg)

    def test_hex_injection_and_malformed_colors_rejected(self) -> None:
        bad_colors = (
            '#FF4081"/><script>alert(1)</script>',
            "#FFF",
            "#FF4081\n",
            "red",
            "#GGGGGG",
            123456,
        )
        for bad in bad_colors:
            with self.assertRaises(ValueError):
                engine.compile_plate_svg("lego_mosaic", width=64, height=64, cell_size=16, fg_hex=bad)  # type: ignore[arg-type]
            with self.assertRaises(ValueError):
                engine.compile_plate_svg("lego_mosaic", width=64, height=64, cell_size=16, bg_hex=bad)  # type: ignore[arg-type]
            with self.assertRaises(ValueError):
                engine.render_plate_rgba_png(width=8, height=8, fg_hex=bad)  # type: ignore[arg-type]

    def test_rgba_png_color_type_6(self) -> None:
        png = engine.render_plate_rgba_png(width=16, height=16, fg_hex="ff4081")
        self.assertEqual(png[:8], b"\x89PNG\r\n\x1a\n")
        chunks = _parse_png_chunks(png)
        width, height, depth, color_type = struct.unpack(">IIBB", chunks[b"IHDR"][:10])
        self.assertEqual((width, height, depth, color_type), (16, 16, 8, 6))
        raw = zlib.decompress(chunks[b"IDAT"])
        self.assertEqual(len(raw), 16 * (1 + 16 * 4))
        self.assertEqual(tuple(raw[1:5]), (255, 64, 129, 220))
        self.assertEqual(tuple(raw[5:9]), (0, 0, 0, 0))

    def test_unsupported_effect_raises(self) -> None:
        with self.assertRaises(ValueError):
            engine.compile_plate_svg("unknown_fx")  # type: ignore[arg-type]

    def test_invalid_schedule_and_render_params_raise(self) -> None:
        for kwargs in (
            {"total_frames": 1},
            {"total_frames": True},
            {"fps": 0},
            {"fps": False},
            {"start_cell_size": 4, "end_cell_size": 12},
            {"start_cell_size": 513},
            {"end_cell_size": 0},
        ):
            with self.assertRaises(ValueError):
                engine.build_cold_open_morph_schedule(**kwargs)  # type: ignore[arg-type]
        for kwargs in (
            {"width": 0, "height": 16, "cell_size": 4},
            {"width": 16, "height": True, "cell_size": 4},
            {"width": 16, "height": 16, "cell_size": 0},
            {"width": 4097, "height": 16, "cell_size": 16},
            {"width": 1024, "height": 1024, "cell_size": 1},
        ):
            with self.assertRaises(ValueError):
                engine.compile_plate_svg("lego_mosaic", **kwargs)  # type: ignore[arg-type]
        for kwargs in (
            {"width": 0, "height": 8},
            {"width": 8, "height": False},
            {"width": 4097, "height": 8},
            {"width": 2048, "height": 2048},
        ):
            with self.assertRaises(ValueError):
                engine.render_plate_rgba_png(**kwargs)  # type: ignore[arg-type]


if __name__ == "__main__":
    unittest.main()
