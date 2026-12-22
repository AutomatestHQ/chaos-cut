"""Issue 264: hermetic Typst argv, Harakat guard, symmetric plates, 0 px caption jitter."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from chaos_cut.vector.harakat_guard import assert_unbroken_arabic_clusters, split_breaks_harakat
from chaos_cut.vector.typst_compiler import (
    CENTER,
    caption_slot_origin,
    compile_argv,
    frame_digest,
    plate_center,
    raster_plate,
)
from chaos_cut.vector.vello_pipe import raster_frames


class TypstVelloPlateTests(unittest.TestCase):
    def test_center_is_540_960(self) -> None:
        self.assertEqual(plate_center(), CENTER)
        self.assertEqual(CENTER, (540, 960))

    def test_compile_argv_is_hermetic(self) -> None:
        argv = compile_argv(ROOT / "templates/typst/plate.typ", {"text": "مرحبا ChaosCut"})
        self.assertEqual(argv[0], "typst")
        self.assertIn("--ignore-system-fonts", argv)
        self.assertIn("--ignore-embedded-fonts", argv)
        self.assertIn("--root", argv)
        self.assertIn("--font-path", argv)
        self.assertNotIn("--font-path-fallback", argv)

    def test_harakat_split_is_rejected(self) -> None:
        base = "ب"
        mark = "\u064E"
        self.assertTrue(split_breaks_harakat([base, mark]))
        with self.assertRaises(ValueError):
            assert_unbroken_arabic_clusters(base + mark, [base, mark])
        assert_unbroken_arabic_clusters(base + mark, [base + mark])

    def test_repeated_frames_have_identical_digest_and_zero_caption_jitter(self) -> None:
        frames = raster_frames(4)
        digest = frame_digest(frames[0])
        slot = caption_slot_origin()
        for frame in frames:
            self.assertEqual(frame_digest(frame), digest)
            self.assertEqual(caption_slot_origin(), slot)
        plate = raster_plate()
        self.assertEqual(len(plate), 1080 * 1920 * 4)
        # Crosshair pixel at the symmetric center is white.
        o = (960 * 1080 + 540) * 4
        self.assertEqual(tuple(plate[o : o + 4]), (255, 255, 255, 255))


if __name__ == "__main__":
    unittest.main()
