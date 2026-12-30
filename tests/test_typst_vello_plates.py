"""Issue 264 & #148: hermetic Typst argv, Harakat guard, symmetric plates, and cc-vello-pipe E2E."""
from __future__ import annotations

import hashlib
import importlib.util
import io
import os
import struct
import subprocess
import sys
import unittest
import zlib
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
from chaos_cut.vector.vello_pipe import (
    VelloPipeError,
    find_vello_pipe_binary,
    raster_frames,
    render_scene_pipe,
)

HAS_PIL = importlib.util.find_spec("PIL") is not None


def _parse_and_verify_png_rgba(png_bytes: bytes) -> tuple[int, int, bytes]:
    """Pure-stdlib PNG validator returning (width, height, raw_rgba_bytes)."""
    if len(png_bytes) < 33 or png_bytes[:8] != b"\x89PNG\r\n\x1a\n":
        raise AssertionError("Invalid PNG signature")
    pos = 8
    width = height = 0
    idat_parts: list[bytes] = []
    saw_ihdr = saw_iend = False
    while pos + 12 <= len(png_bytes):
        length = struct.unpack(">I", png_bytes[pos : pos + 4])[0]
        ctype = png_bytes[pos + 4 : pos + 8]
        payload = png_bytes[pos + 8 : pos + 8 + length]
        crc_got = struct.unpack(">I", png_bytes[pos + 8 + length : pos + 12 + length])[0]
        crc_exp = zlib.crc32(ctype + payload) & 0xFFFF_FFFF
        if crc_got != crc_exp:
            raise AssertionError(f"PNG CRC mismatch in chunk {ctype!r}")
        if ctype == b"IHDR":
            width, height, depth, color_type, comp, flt, interlace = struct.unpack(">IIBBBBB", payload)
            if (depth, color_type, comp, flt, interlace) != (8, 6, 0, 0, 0):
                raise AssertionError(f"Unexpected IHDR params: {(depth, color_type, comp, flt, interlace)}")
            saw_ihdr = True
        elif ctype == b"IDAT":
            idat_parts.append(payload)
        elif ctype == b"IEND":
            saw_iend = True
        pos += 12 + length
    if not (saw_ihdr and saw_iend and pos == len(png_bytes)):
        raise AssertionError("Incomplete PNG chunk stream")
    raw_scanlines = zlib.decompress(b"".join(idat_parts))
    row_stride = 1 + width * 4
    if len(raw_scanlines) != height * row_stride:
        raise AssertionError(f"Unexpected scanline size {len(raw_scanlines)} != {height * row_stride}")
    rgba = bytearray(width * height * 4)
    for y in range(height):
        start = y * row_stride
        if raw_scanlines[start] != 0:
            raise AssertionError(f"Expected PNG filter 0 on row {y}")
        rgba[y * width * 4 : (y + 1) * width * 4] = raw_scanlines[start + 1 : start + row_stride]
    return width, height, bytes(rgba)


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


class VelloPipeBinaryE2ETests(unittest.TestCase):
    def _require_binary(self) -> Path:
        exe = find_vello_pipe_binary()
        if exe is None:
            if os.environ.get("REQUIRE_VELLO_PIPE") == "1":
                self.fail("REQUIRE_VELLO_PIPE=1 but cc-vello-pipe binary was not found")
            self.skipTest("cc-vello-pipe binary not built locally (run cargo build --release in rust/cc-vello-pipe)")
        return exe

    def test_python_to_rust_raw_and_png_deterministic_sha256_and_dimensions(self) -> None:
        exe = self._require_binary()
        scene = {
            "width": 160,
            "height": 90,
            "frames": 1,
            "background": "#0F172A",
            "layers": [
                {
                    "kind": "gradient_v",
                    "x": 0,
                    "y": 0,
                    "w": 160,
                    "h": 40,
                    "from": "#0F172A",
                    "to": "#162033",
                    "dither": True,
                },
                {
                    "kind": "rect",
                    "x": 16,
                    "y": 46,
                    "w": 128,
                    "h": 32,
                    "color": "#FFFFFF",
                    "alpha": 255,
                    "border_color": "#64748B",
                    "border_width": 2,
                },
                {
                    "kind": "rect",
                    "x": 24,
                    "y": 54,
                    "w": 32,
                    "h": 16,
                    "color": "#4ADE32",
                    "alpha": 160,
                },
                {"kind": "crosshair", "cx": 80, "cy": 45, "radius": 6, "color": "#FFFFFF"},
            ],
        }

        raw1, err1 = render_scene_pipe(scene, fmt="raw", binary=exe, checksum=True)
        raw2, err2 = render_scene_pipe(scene, fmt="raw", binary=exe, checksum=True)
        self.assertEqual(len(raw1), 160 * 90 * 4)
        self.assertEqual(raw1, raw2)
        raw_sha = hashlib.sha256(raw1).hexdigest()
        self.assertEqual(raw_sha, hashlib.sha256(raw2).hexdigest())
        self.assertIn(f"sha256:{raw_sha}", err1)
        self.assertEqual(err1, err2)

        png1, perr1 = render_scene_pipe(scene, fmt="png", binary=exe, checksum=True)
        png2, perr2 = render_scene_pipe(scene, fmt="png", binary=exe, checksum=True)
        self.assertEqual(png1, png2)
        png_sha = hashlib.sha256(png1).hexdigest()
        self.assertIn(f"sha256:{png_sha}", perr1)
        self.assertEqual(perr1, perr2)

        pw, ph, decoded_rgba = _parse_and_verify_png_rgba(png1)
        self.assertEqual((pw, ph), (160, 90))
        self.assertEqual(decoded_rgba, raw1)

        # Verify Obsidian-First background, #64748B border, Calm Canvas interior, and crosshair pixels.
        bg_off = (85 * 160 + 5) * 4
        self.assertEqual(tuple(raw1[bg_off : bg_off + 4]), (0x0F, 0x17, 0x2A, 255))
        border_off = (46 * 160 + 16) * 4
        self.assertEqual(tuple(raw1[border_off : border_off + 4]), (0x64, 0x74, 0x8B, 255))
        card_off = (60 * 160 + 100) * 4
        self.assertEqual(tuple(raw1[card_off : card_off + 4]), (255, 255, 255, 255))
        cross_off = (45 * 160 + 80) * 4
        self.assertEqual(tuple(raw1[cross_off : cross_off + 4]), (255, 255, 255, 255))

        if HAS_PIL:
            from PIL import Image

            with Image.open(io.BytesIO(png1)) as im:
                self.assertEqual(im.size, (160, 90))
                self.assertEqual(im.mode, "RGBA")
                self.assertEqual(im.tobytes(), raw1)

    def test_legacy_positional_cli_matches_python_raster_plate(self) -> None:
        exe = self._require_binary()
        cases = [
            (160, 320, 2),
            (320, 320, 1),
            (240, 200, 1),
            (200, 100, 1),
        ]
        for width, height, frames in cases:
            with self.subTest(size=f"{width}x{height}x{frames}"):
                proc = subprocess.run(
                    [str(exe), str(width), str(height), str(frames), "--checksum"],
                    capture_output=True,
                    check=False,
                    shell=False,
                    timeout=30,
                )
                stderr_txt = proc.stderr.decode("utf-8", "replace")
                self.assertEqual(proc.returncode, 0, stderr_txt)
                expected_frame = raster_plate(width=width, height=height)
                expected_stream = expected_frame * frames
                self.assertEqual(len(proc.stdout), len(expected_frame) * frames)
                self.assertEqual(proc.stdout[: len(expected_frame)], expected_frame)
                self.assertEqual(proc.stdout, expected_stream)
                stream_sha = hashlib.sha256(expected_stream).hexdigest()
                self.assertIn(f"sha256:{stream_sha}", stderr_txt)

    def test_anti_pixel_bomb_and_malformed_payloads_exit_nonzero(self) -> None:
        exe = self._require_binary()
        bad_payloads: list[tuple[str, dict | bytes, str]] = [
            ("oversized_5000x5000", {"width": 5000, "height": 5000}, "raw"),
            ("pixel_bomb_4096x4096", {"width": 4096, "height": 4096}, "raw"),
            ("total_raw_bytes_dos", {"width": 4096, "height": 2160, "frames": 10}, "raw"),
            ("zero_width", {"width": 0, "height": 100}, "raw"),
            ("excessive_frames", {"width": 32, "height": 32, "frames": 9999}, "raw"),
            ("png_multi_frame", {"width": 32, "height": 32, "frames": 2}, "png"),
            ("unknown_key", {"width": 32, "height": 32, "evil": True}, "raw"),
            ("invalid_hex", {"width": 32, "height": 32, "background": "obsidian"}, "raw"),
            ("malformed_json", b"{not valid json", "raw"),
            ("oversized_stdin", b" " * (1024 * 1024 + 16), "raw"),
        ]
        for label, payload, fmt in bad_payloads:
            with self.subTest(case=label):
                with self.assertRaises(VelloPipeError) as ctx:
                    render_scene_pipe(payload, fmt=fmt, binary=exe, timeout=15.0)
                self.assertEqual(ctx.exception.returncode, 2, ctx.exception.stderr)
                self.assertTrue(ctx.exception.stderr.strip())


if __name__ == "__main__":
    unittest.main()
