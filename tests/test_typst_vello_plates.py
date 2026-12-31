"""Issue 264 & #148: hermetic Typst argv, Harakat guard, symmetric plates, and cc-vello-pipe E2E."""
from __future__ import annotations

import hashlib
import importlib.util
import io
import os
import shutil
import struct
import subprocess
import sys
import tempfile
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
HAS_FFMPEG = shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None
_BAYER_4X4 = (
    (0, 8, 2, 10),
    (12, 4, 14, 6),
    (3, 11, 1, 9),
    (15, 7, 13, 5),
)


def _hex_to_rgba(raw: str) -> tuple[int, int, int, int]:
    h = raw.strip().lstrip("#")
    if len(h) == 6:
        return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), 255)
    if len(h) == 8:
        return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), int(h[6:8], 16))
    raise ValueError(f"Unsupported hex color: {raw!r}")


def _trunc_div(num: int, denom: int) -> int:
    return -(abs(num) // denom) if (num < 0) != (denom < 0) else num // denom


def _interp_dither(a: int, b: int, step: int, denom: int, bayer: int) -> int:
    a16 = a * 16
    b16 = b * 16
    scaled = a16 + _trunc_div((b16 - a16) * step, denom)
    return max(0, min(255, _trunc_div(scaled + bayer, 16)))


def _blend_over(src: tuple[int, int, int, int], dst: tuple[int, int, int, int]) -> tuple[int, int, int, int]:
    sr, sg, sb, sa = src
    dr, dg, db, da = dst
    if sa == 255:
        return src
    if sa == 0:
        return dst
    inv = 255 - sa
    if da == 255:
        return (
            (sr * sa + dr * inv + 127) // 255,
            (sg * sa + dg * inv + 127) // 255,
            (sb * sa + db * inv + 127) // 255,
            255,
        )
    out_a_255 = sa * 255 + da * inv
    if out_a_255 == 0:
        return (0, 0, 0, 0)
    out_a = min(255, (out_a_255 + 127) // 255)
    return (
        min(255, (sr * sa * 255 + dr * da * inv + out_a_255 // 2) // out_a_255),
        min(255, (sg * sa * 255 + dg * da * inv + out_a_255 // 2) // out_a_255),
        min(255, (sb * sa * 255 + db * da * inv + out_a_255 // 2) // out_a_255),
        out_a,
    )


def _reference_compose_rgba(scene: dict) -> bytes:
    """Fast deterministic Python reference compositor matching cc-vello-pipe pixel-for-pixel."""
    w = int(scene["width"])
    h = int(scene["height"])
    bg = _hex_to_rgba(scene.get("background", "#0F172A"))
    buf = bytearray(bytes(bg) * (w * h))

    def _fill_row_span(py: int, x0: int, x1: int, src: tuple[int, int, int, int]) -> None:
        if x1 <= x0 or py < 0 or py >= h:
            return
        if src[3] == 255:
            start = (py * w + x0) * 4
            buf[start : start + (x1 - x0) * 4] = bytes(src) * (x1 - x0)
        elif src[3] > 0:
            row_base = py * w * 4
            for px in range(x0, x1):
                o = row_base + px * 4
                buf[o : o + 4] = bytes(_blend_over(src, (buf[o], buf[o + 1], buf[o + 2], buf[o + 3])))

    for layer in scene.get("layers", ()):
        kind = layer["kind"]
        if kind == "rect":
            x0, y0 = int(layer.get("x", 0)), int(layer.get("y", 0))
            lw, lh = int(layer["w"]), int(layer["h"])
            if lw == 0 or lh == 0:
                continue
            x1, y1 = x0 + lw, y0 + lh
            cx0, cy0 = max(0, min(w, x0)), max(0, min(h, y0))
            cx1, cy1 = max(0, min(w, x1)), max(0, min(h, y1))
            r, g, b, a = _hex_to_rgba(layer["color"])
            if "alpha" in layer:
                a = int(layer["alpha"])
            color = (r, g, b, a)
            border = _hex_to_rgba(layer["border_color"]) if "border_color" in layer else None
            bw = int(layer.get("border_width", 1 if border is not None else 0))
            if border is None or bw <= 0:
                for py in range(cy0, cy1):
                    _fill_row_span(py, cx0, cx1, color)
            else:
                for py in range(cy0, cy1):
                    if py - y0 < bw or y1 - 1 - py < bw:
                        _fill_row_span(py, cx0, cx1, border)
                    else:
                        left_end = min(cx1, max(cx0, x0 + bw))
                        right_start = max(left_end, min(cx1, x1 - bw))
                        _fill_row_span(py, cx0, left_end, border)
                        _fill_row_span(py, left_end, right_start, color)
                        _fill_row_span(py, right_start, cx1, border)
        elif kind == "gradient_v":
            x0, y0 = int(layer.get("x", 0)), int(layer.get("y", 0))
            lw, lh = int(layer["w"]), int(layer["h"])
            if lw == 0 or lh == 0:
                continue
            x1, y1 = x0 + lw, y0 + lh
            cx0, cy0 = max(0, min(w, x0)), max(0, min(h, y0))
            cx1, cy1 = max(0, min(w, x1)), max(0, min(h, y1))
            c0 = _hex_to_rgba(layer["from"])
            c1 = _hex_to_rgba(layer["to"])
            dither = bool(layer.get("dither", True))
            denom = max(1, lh - 1)
            span = cx1 - cx0
            for py in range(cy0, cy1):
                step = py - y0
                if dither:
                    b_row = _BAYER_4X4[py & 3]
                    tile = [
                        bytes(
                            (
                                _interp_dither(c0[0], c1[0], step, denom, b_row[(cx0 + k) & 3]),
                                _interp_dither(c0[1], c1[1], step, denom, b_row[(cx0 + k) & 3]),
                                _interp_dither(c0[2], c1[2], step, denom, b_row[(cx0 + k) & 3]),
                                _interp_dither(c0[3], c1[3], step, denom, b_row[(cx0 + k) & 3]),
                            )
                        )
                        for k in range(4)
                    ]
                    pat = b"".join(tile) * ((span + 3) // 4)
                    if c0[3] == 255 and c1[3] == 255:
                        start = (py * w + cx0) * 4
                        buf[start : start + span * 4] = pat[: span * 4]
                    else:
                        row_base = py * w * 4
                        for dx in range(span):
                            o = row_base + (cx0 + dx) * 4
                            s = tile[dx & 3]
                            buf[o : o + 4] = bytes(_blend_over((s[0], s[1], s[2], s[3]), (buf[o], buf[o + 1], buf[o + 2], buf[o + 3])))
                else:
                    px_c = (
                        _interp_dither(c0[0], c1[0], step, denom, 8),
                        _interp_dither(c0[1], c1[1], step, denom, 8),
                        _interp_dither(c0[2], c1[2], step, denom, 8),
                        _interp_dither(c0[3], c1[3], step, denom, 8),
                    )
                    _fill_row_span(py, cx0, cx1, px_c)
        elif kind == "crosshair":
            cx, cy = int(layer["cx"]), int(layer["cy"])
            radius = min(4096, int(layer.get("radius", 12)))
            color = _hex_to_rgba(layer.get("color", "#FFFFFF"))
            for d in range(-radius, radius + 1):
                hx = cx + d
                if 0 <= hx < w and 0 <= cy < h:
                    o = (cy * w + hx) * 4
                    buf[o : o + 4] = bytes(_blend_over(color, (buf[o], buf[o + 1], buf[o + 2], buf[o + 3])))
                vy = cy + d
                if d != 0 and 0 <= cx < w and 0 <= vy < h:
                    o = (vy * w + cx) * 4
                    buf[o : o + 4] = bytes(_blend_over(color, (buf[o], buf[o + 1], buf[o + 2], buf[o + 3])))
    return bytes(buf)


def _mean_abs_channel_diff(a: bytes, b: bytes) -> tuple[float, int]:
    if len(a) != len(b):
        raise AssertionError(f"Buffer length mismatch: {len(a)} != {len(b)}")
    total = 0
    peak = 0
    for x, y in zip(a, b):
        d = abs(x - y)
        total += d
        if d > peak:
            peak = d
    return total / len(a), peak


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

    def test_full_hd_9x16_and_16x9_parity_ffmpeg_pillow_and_checksum(self) -> None:
        exe = self._require_binary()
        cases = [
            (
                "vertical_9x16",
                {
                    "width": 1080,
                    "height": 1920,
                    "frames": 1,
                    "background": "#0F172A",
                    "layers": [
                        {
                            "kind": "gradient_v",
                            "x": 0,
                            "y": 0,
                            "w": 1080,
                            "h": 960,
                            "from": "#0F172A",
                            "to": "#162033",
                            "dither": True,
                        },
                        {
                            "kind": "rect",
                            "x": 80,
                            "y": 1180,
                            "w": 920,
                            "h": 420,
                            "color": "#F8FAFC",
                            "alpha": 255,
                            "border_color": "#64748B",
                            "border_width": 4,
                        },
                        {
                            "kind": "rect",
                            "x": 120,
                            "y": 1240,
                            "w": 360,
                            "h": 180,
                            "color": "#4ADE32",
                            "alpha": 160,
                        },
                        {"kind": "crosshair", "cx": 540, "cy": 960, "radius": 18, "color": "#F8FAFC"},
                    ],
                },
            ),
            (
                "landscape_16x9",
                {
                    "width": 1920,
                    "height": 1080,
                    "frames": 1,
                    "background": "#0F172A",
                    "layers": [
                        {
                            "kind": "gradient_v",
                            "x": 0,
                            "y": 0,
                            "w": 1920,
                            "h": 540,
                            "from": "#0F172A",
                            "to": "#162033",
                            "dither": True,
                        },
                        {
                            "kind": "rect",
                            "x": 160,
                            "y": 600,
                            "w": 1600,
                            "h": 340,
                            "color": "#F8FAFC",
                            "alpha": 255,
                            "border_color": "#64748B",
                            "border_width": 4,
                        },
                        {
                            "kind": "rect",
                            "x": 220,
                            "y": 660,
                            "w": 420,
                            "h": 180,
                            "color": "#4ADE32",
                            "alpha": 160,
                        },
                        {"kind": "crosshair", "cx": 960, "cy": 540, "radius": 18, "color": "#F8FAFC"},
                    ],
                },
            ),
        ]

        bg_px = bytes((0x0F, 0x17, 0x2A, 255))
        for label, scene in cases:
            w, h = int(scene["width"]), int(scene["height"])
            with self.subTest(profile=label):
                raw1, err1 = render_scene_pipe(scene, fmt="raw", binary=exe, checksum=True, timeout=30.0)
                raw2, err2 = render_scene_pipe(scene, fmt="raw", binary=exe, checksum=True, timeout=30.0)
                self.assertEqual(len(raw1), w * h * 4)
                self.assertEqual(raw1, raw2)
                raw_sha = hashlib.sha256(raw1).hexdigest()
                self.assertIn(f"sha256:{raw_sha}", err1)
                self.assertEqual(err1, err2)

                png1, perr1 = render_scene_pipe(scene, fmt="png", binary=exe, checksum=True, timeout=30.0)
                png2, perr2 = render_scene_pipe(scene, fmt="png", binary=exe, checksum=True, timeout=30.0)
                self.assertEqual(png1, png2)
                png_sha = hashlib.sha256(png1).hexdigest()
                self.assertIn(f"sha256:{png_sha}", perr1)
                self.assertEqual(perr1, perr2)

                pw, ph, decoded_rgba = _parse_and_verify_png_rgba(png1)
                self.assertEqual((pw, ph), (w, h))
                self.assertEqual(decoded_rgba, raw1)

                # Non-blank ink coverage (> 5% pixels distinct from #0F172A background).
                total_px = w * h
                bg_count = sum(1 for off in range(0, len(raw1), 4) if raw1[off : off + 4] == bg_px)
                ink_ratio = (total_px - bg_count) / total_px
                self.assertGreater(ink_ratio, 0.05, f"{label} ink coverage too low: {ink_ratio:.4f}")

                # Exact pixel tolerance parity against neutral Caliber v2.1 reference compositor.
                ref = _reference_compose_rgba(scene)
                if raw1 == ref:
                    mad, peak = 0.0, 0
                else:
                    mad, peak = _mean_abs_channel_diff(raw1, ref)
                self.assertLessEqual(mad, 1.0, f"{label} mean abs channel diff={mad}")
                self.assertEqual(peak, 0, f"{label} max channel delta={peak} (expected exact parity)")

                if HAS_PIL:
                    from PIL import Image

                    with Image.open(io.BytesIO(png1)) as im:
                        self.assertEqual(im.size, (w, h))
                        self.assertEqual(im.mode, "RGBA")
                        self.assertEqual(im.tobytes(), raw1)

                if HAS_FFMPEG:
                    with tempfile.TemporaryDirectory() as td:
                        png_path = Path(td) / f"{label}.png"
                        raw_path = Path(td) / f"{label}.rgba"
                        png_path.write_bytes(png1)
                        raw_path.write_bytes(raw1)

                        probe = subprocess.run(
                            [
                                "ffprobe",
                                "-v",
                                "error",
                                "-select_streams",
                                "v:0",
                                "-show_entries",
                                "stream=width,height,pix_fmt",
                                "-of",
                                "csv=p=0:s=x",
                                str(png_path),
                            ],
                            capture_output=True,
                            text=True,
                            check=False,
                            shell=False,
                            timeout=30,
                        )
                        self.assertEqual(probe.returncode, 0, probe.stderr)
                        self.assertEqual(probe.stdout.strip(), f"{w}x{h}xrgba")

                        dec_png = subprocess.run(
                            [
                                "ffmpeg",
                                "-nostdin",
                                "-v",
                                "error",
                                "-i",
                                str(png_path),
                                "-f",
                                "rawvideo",
                                "-pix_fmt",
                                "rgba",
                                "-",
                            ],
                            capture_output=True,
                            check=False,
                            shell=False,
                            timeout=30,
                        )
                        self.assertEqual(dec_png.returncode, 0, dec_png.stderr.decode("utf-8", "replace"))
                        self.assertEqual(dec_png.stdout, raw1)

                        dec_raw = subprocess.run(
                            [
                                "ffmpeg",
                                "-nostdin",
                                "-v",
                                "error",
                                "-f",
                                "rawvideo",
                                "-pix_fmt",
                                "rgba",
                                "-s",
                                f"{w}x{h}",
                                "-i",
                                str(raw_path),
                                "-frames:v",
                                "1",
                                "-f",
                                "rawvideo",
                                "-pix_fmt",
                                "rgba",
                                "-",
                            ],
                            capture_output=True,
                            check=False,
                            shell=False,
                            timeout=30,
                        )
                        self.assertEqual(dec_raw.returncode, 0, dec_raw.stderr.decode("utf-8", "replace"))
                        self.assertEqual(dec_raw.stdout, raw1)


if __name__ == "__main__":
    unittest.main()
