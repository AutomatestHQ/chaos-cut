# SPDX-License-Identifier: Apache-2.0
"""Tests for shared/scripts/still_ingest_resample.py (#226)."""
from __future__ import annotations

import glob
import io
import os
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest import mock
import zlib

import numpy as np
from PIL import Image, ImageCms, ImageOps

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "shared/scripts"))
import still_ingest_resample as sir  # noqa: E402


def _chunk(tag: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)


def _make_png_header(w: int, h: int) -> bytes:
    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr)


def _make_jpeg_sof_header(w: int, h: int) -> bytes:
    # JPEG SOF0 stores 16-bit unsigned height and width (max 65535).
    sof0_payload = struct.pack(">BHHB", 8, h, w, 3) + b"\x01\x11\x00\x02\x11\x00\x03\x11\x00"
    return b"\xff\xd8\xff\xc0" + struct.pack(">H", len(sof0_payload) + 2) + sof0_payload


def _make_webp_vp8x_header(w: int, h: int) -> bytes:
    payload = b"\x00\x00\x00\x00" + (w - 1).to_bytes(3, "little") + (h - 1).to_bytes(3, "little")
    riff_body = b"WEBP" + b"VP8X" + struct.pack("<I", len(payload)) + payload
    return b"RIFF" + struct.pack("<I", len(riff_body)) + riff_body


def _make_webp_vp8l_header(w: int, h: int) -> bytes:
    bits = ((w - 1) & 0x3FFF) | (((h - 1) & 0x3FFF) << 14)
    payload = b"\x2f" + struct.pack("<I", bits)
    riff_body = b"WEBP" + b"VP8L" + struct.pack("<I", len(payload)) + payload + b"\x00"
    return b"RIFF" + struct.pack("<I", len(riff_body)) + riff_body


def _make_tiff_header(w: int, h: int, endian: str = "<", orientation: int = 1) -> bytes:
    magic = b"II*\x00" if endian == "<" else b"MM\x00*"
    ifd_off = 8
    entries = [
        (256, 4, 1, struct.pack(endian + "I", w)),
        (257, 4, 1, struct.pack(endian + "I", h)),
        (274, 3, 1, struct.pack(endian + "HH", orientation, 0)),
    ]
    body = struct.pack(endian + "H", len(entries))
    for tag, ftype, count, val in entries:
        body += struct.pack(endian + "HHI", tag, ftype, count) + val
    body += struct.pack(endian + "I", 0)
    return magic + struct.pack(endian + "I", ifd_off) + body


def _decode_png_16_simple(path: Path) -> tuple[np.ndarray, np.ndarray | None]:
    raw = path.read_bytes()
    assert raw.startswith(b"\x89PNG\r\n\x1a\n")
    pos = 8
    idat = bytearray()
    w = h = ct = bd = 0
    while pos < len(raw):
        clen = struct.unpack_from(">I", raw, pos)[0]
        ctype = raw[pos + 4:pos + 8]
        payload = raw[pos + 8:pos + 8 + clen]
        if ctype == b"IHDR":
            w, h, bd, ct, _, _, _ = struct.unpack(">IIBBBBB", payload)
        elif ctype == b"IDAT":
            idat.extend(payload)
        elif ctype == b"IEND":
            break
        pos += 12 + clen
    assert bd == 16 and ct in (2, 6)
    ch = 3 if ct == 2 else 4
    buf = zlib.decompress(bytes(idat))
    arr = np.frombuffer(buf, dtype=np.uint8).reshape(h, 1 + w * ch * 2)[:, 1:]
    px = np.frombuffer(arr.tobytes(), dtype=">u2").astype(np.uint16).reshape(h, w, ch)
    if ch == 3:
        return px, None
    return px[..., :3], px[..., 3]


def _find_gray_icc() -> bytes:
    for p in sorted(glob.glob("/usr/share/color/icc/**/*.icc", recursive=True)):
        try:
            prof = ImageCms.getOpenProfile(p)
            if str(prof.profile.xcolor_space).strip().upper() == "GRAY":
                return Path(p).read_bytes()
        except Exception:
            continue
    raise unittest.SkipTest("No system GRAY ICC profile available")


def _save_with_exif(pil: Image.Image, exif: Image.Exif) -> bytes:
    buf = io.BytesIO()
    pil.save(buf, format="TIFF", exif=exif.tobytes())
    return buf.getvalue()


class _BoundedReadFile:
    """Wraps a real file object and records total bytes read."""

    def __init__(self, real_fh):
        self._fh = real_fh
        self.total_read = 0

    def fileno(self) -> int:
        return self._fh.fileno()

    def read(self, size: int = -1) -> bytes:
        assert size >= 0, "unbounded read attempted"
        data = self._fh.read(size)
        self.total_read += len(data)
        return data

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return self._fh.__exit__(*args)


class TestBoundedHeaderProbe(unittest.TestCase):
    def test_rejects_oversize_headers_within_1mib_without_decode(self) -> None:
        cases = [
            ("huge.png", _make_png_header(70000, 70000), "MAX_EDGE"),
            ("huge_area.png", _make_png_header(20000, 20000), "MAX_PIXELS"),
            ("huge.jpg", _make_jpeg_sof_header(65535, 65535), "MAX_PIXELS"),
            ("huge.webp", _make_webp_vp8x_header(70000, 70000), "MAX_EDGE"),
            ("huge_vp8l.webp", _make_webp_vp8l_header(16384, 16384), "MAX_PIXELS"),
            ("huge_le.tif", _make_tiff_header(70000, 70000, "<"), "MAX_EDGE"),
            ("huge_be.tif", _make_tiff_header(70000, 70000, ">"), "MAX_EDGE"),
        ]
        with tempfile.TemporaryDirectory() as td:
            for name, hdr, needle in cases:
                p = Path(td) / name
                p.write_bytes(hdr + b"\x00" * (2 * 1024 * 1024))
                wrapped_holder: list[_BoundedReadFile] = []
                real_open = open

                def _spy_open(path_arg, mode="r", *args, **kwargs):
                    fh = real_open(path_arg, mode, *args, **kwargs)
                    if Path(path_arg) == p and mode == "rb":
                        w = _BoundedReadFile(fh)
                        wrapped_holder.append(w)
                        return w
                    return fh

                with mock.patch("builtins.open", side_effect=_spy_open), mock.patch.object(Image, "open", side_effect=AssertionError("Image.open must not run")):
                    with self.assertRaises(sir.StillIngestError) as ctx:
                        sir.probe_still_header(p)
                self.assertIn(needle, str(ctx.exception), name)
                self.assertEqual(len(wrapped_holder), 1, name)
                self.assertLessEqual(wrapped_holder[0].total_read, sir.PROBE_PREFIX_BYTES, name)

    def test_rejects_file_over_max_file_bytes_without_reading(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "tiny.png"
            p.write_bytes(_make_png_header(16, 16))
            fake_stat = mock.MagicMock(st_size=sir.MAX_FILE_BYTES + 1)
            with mock.patch("os.fstat", return_value=fake_stat), mock.patch.object(Image, "open", side_effect=AssertionError("Image.open must not run")):
                with self.assertRaises(sir.StillIngestError) as ctx:
                    sir.probe_still_header(p)
            self.assertIn("MAX_FILE_BYTES", str(ctx.exception))


class TestGeometryAndICC(unittest.TestCase):
    def test_exif_orientations_match_pillow_reference(self) -> None:
        base = np.arange(3 * 4 * 3, dtype=np.uint8).reshape(3, 4, 3)
        base_f = base.astype(np.float32) / 255.0
        for orient in range(1, 9):
            pil = Image.fromarray(base, mode="RGB")
            exif = pil.getexif()
            exif[274] = orient
            pil_with_exif = Image.open(io.BytesIO(_save_with_exif(pil, exif)))
            expected = np.asarray(ImageOps.exif_transpose(pil_with_exif), dtype=np.float32) / 255.0
            got, alpha, zoom = sir.apply_geometry(base_f, None, exif_orientation=orient)
            self.assertIsNone(alpha)
            self.assertEqual(zoom, 1.0)
            np.testing.assert_allclose(got, expected, atol=1e-6, err_msg=f"EXIF {orient}")

    def test_geometry_order_mirror_rotate_straighten_crop(self) -> None:
        h, w = 20, 30
        yy, xx = np.mgrid[0:h, 0:w]
        rgb = np.stack([xx / float(w - 1), yy / float(h - 1), np.full((h, w), 0.5)], axis=-1).astype(np.float32)
        alpha = np.ones((h, w), dtype=np.float32)

        got_rgb, got_alpha, zoom = sir.apply_geometry(
            rgb, alpha, mirror_h=True, rotate_cw=90, straighten_deg=12.0, crop=(2, 3, 18, 25)
        )
        self.assertGreater(zoom, 1.0)
        self.assertEqual(got_rgb.shape, (22, 16, 3))
        self.assertEqual(got_alpha.shape, (22, 16))
        np.testing.assert_allclose(got_alpha, 1.0, atol=1e-6)

        mt_rgb, _, _ = sir.apply_geometry(rgb, None, mirror_h=True, rotate_cw=90)
        tm_rgb = np.rot90(rgb, k=-1)[:, ::-1]
        self.assertFalse(np.allclose(mt_rgb, tm_rgb))
        np.testing.assert_allclose(mt_rgb, np.rot90(rgb[:, ::-1], k=-1), atol=1e-6)

        with self.assertRaises(sir.StillIngestError):
            sir.apply_geometry(rgb, None, straighten_deg=46.0)
        with self.assertRaises(sir.StillIngestError):
            sir.apply_geometry(rgb, None, straighten_deg=-46.0)

    def test_icc_rgb_gray_and_failures(self) -> None:
        rgb_u8 = np.array([[[255, 0, 0], [0, 128, 255]]], dtype=np.uint8)
        srgb_icc = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
        out_rgb = sir.convert_to_srgb_u16(rgb_u8, is_gray=False, bit_depth=8, icc_bytes=srgb_icc)
        self.assertEqual(out_rgb.dtype, np.uint16)
        self.assertEqual(out_rgb.shape, (1, 2, 3))

        gray_icc = _find_gray_icc()
        gray_u8 = np.array([[0, 128, 255]], dtype=np.uint8)
        out_gray = sir.convert_to_srgb_u16(gray_u8, is_gray=True, bit_depth=8, icc_bytes=gray_icc)
        self.assertEqual(out_gray.shape, (1, 3, 3))
        self.assertEqual(int(out_gray[0, 0, 0]), 0)
        self.assertEqual(int(out_gray[0, 2, 0]), 65535)

        rgb_u16 = np.array([[[0, 32768, 65535], [16384, 49152, 65535]]], dtype=np.uint16)
        out_rgb16 = sir.convert_to_srgb_u16(rgb_u16, is_gray=False, bit_depth=16, icc_bytes=srgb_icc)
        self.assertEqual(out_rgb16.dtype, np.uint16)
        self.assertEqual(out_rgb16.shape, (1, 2, 3))
        gray_u16 = np.array([[0, 32768, 65535]], dtype=np.uint16)
        out_gray16 = sir.convert_to_srgb_u16(gray_u16, is_gray=True, bit_depth=16, icc_bytes=gray_icc)
        self.assertEqual(out_gray16.dtype, np.uint16)
        self.assertEqual(out_gray16.shape, (1, 3, 3))

        with self.assertRaises(sir.StillIngestError):
            sir.convert_to_srgb_u16(rgb_u8, is_gray=False, bit_depth=8, icc_bytes=b"corrupt")
        with self.assertRaises(sir.StillIngestError):
            sir.convert_to_srgb_u16(rgb_u8, is_gray=False, bit_depth=8, icc_bytes=b"")
        with self.assertRaises(sir.StillIngestError):
            sir.convert_to_srgb_u16(rgb_u8, is_gray=False, bit_depth=8, icc_bytes=gray_icc)

        with tempfile.TemporaryDirectory() as td:
            cmyk = Path(td) / "cmyk.tif"
            Image.fromarray(np.zeros((8, 8, 4), dtype=np.uint8), mode="CMYK").save(cmyk, format="TIFF")
            with self.assertRaises(sir.StillIngestError) as ctx:
                sir.ingest_and_resample_still(cmyk, td, (8, 8), desired_name="out.png")
            self.assertIn("Unsupported image mode", str(ctx.exception))


class TestSplitResamplingAndExport(unittest.TestCase):
    def test_alpha_mitchell_no_ringing_no_fringe_and_opaque_strip(self) -> None:
        rgb_u16 = np.zeros((32, 32, 3), dtype=np.uint16)
        rgb_u16[:, :16] = [65535, 65535, 65535]
        rgb_u16[:, 16:] = [65535, 0, 65535]
        alpha_u16 = np.zeros((32, 32), dtype=np.uint16)
        alpha_u16[:, :16] = 65535

        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "edge16.png"
            out_dir = Path(td) / "out"
            src.write_bytes(sir.encode_png_16(rgb_u16, alpha_u16))
            res = sir.ingest_and_resample_still(src, out_dir, (24, 24), desired_name="edge_out.png")
            self.assertTrue(res.has_alpha)
            self.assertFalse(res.alpha_stripped)
            out_rgb, out_alpha = _decode_png_16_simple(res.output_path)
            assert out_alpha is not None
            self.assertEqual(int(out_rgb[..., 0].min()), 65535)
            self.assertEqual(int(out_rgb[..., 1].min()), 65535)
            self.assertEqual(int(out_rgb[..., 2].min()), 65535)
            self.assertGreaterEqual(int(out_alpha.min()), 0)
            self.assertLessEqual(int(out_alpha.max()), 65535)
            self.assertLess(float(np.abs(out_alpha[:, :6].astype(np.float64) - 65535.0).max()) / 65535.0, 0.5 / 255.0)
            self.assertLess(float(out_alpha[:, -6:].astype(np.float64).max()) / 65535.0, 0.5 / 255.0)

            grad = np.tile(np.linspace(0, 65535, 32, dtype=np.uint16)[None, :], (16, 1))
            grad_rgb = np.full((16, 32, 3), 32768, dtype=np.uint16)
            gsrc = Path(td) / "grad.png"
            gsrc.write_bytes(sir.encode_png_16(grad_rgb, grad))
            gres = sir.ingest_and_resample_still(gsrc, out_dir, (24, 12), desired_name="grad_out.png")
            _, g_alpha = _decode_png_16_simple(gres.output_path)
            assert g_alpha is not None
            expected_mid = (np.arange(24, dtype=np.float64) + 0.5) * (32.0 / 24.0) - 0.5
            expected_mid = np.clip(expected_mid, 0.0, 31.0) / 31.0
            got_mid = g_alpha[6, :].astype(np.float64) / 65535.0
            self.assertLess(float(np.abs(got_mid[2:-2] - expected_mid[2:-2]).max()), 0.5 / 255.0)

            op_src = Path(td) / "opaque.png"
            op_src.write_bytes(sir.encode_png_16(grad_rgb, np.full((16, 32), 65535, dtype=np.uint16)))
            op_res = sir.ingest_and_resample_still(op_src, out_dir, (16, 8), desired_name="opaque_out.png")
            self.assertFalse(op_res.has_alpha)
            self.assertTrue(op_res.alpha_stripped)
            _, op_alpha = _decode_png_16_simple(op_res.output_path)
            self.assertIsNone(op_alpha)

    def test_sanitize_collision_numbering_and_temp_cleanup(self) -> None:
        self.assertEqual(sir.sanitize_basename("../../evil\x00/My Photo..png"), "My_Photo.png")
        self.assertEqual(sir.sanitize_basename(".."), "still.png")

        rgb = np.full((4, 4, 3), 12345, dtype=np.uint16)
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            src = root / "src.png"
            src.write_bytes(sir.encode_png_16(rgb))
            out_dir = root / "out"
            out_dir.mkdir()

            with self.assertRaises(sir.StillIngestError):
                sir.export_still_atomic(src, root, "src.png", rgb)

            link_path = out_dir / "hero.png"
            os.symlink(src, link_path)
            with self.assertRaises(sir.StillIngestError):
                sir.export_still_atomic(src, out_dir, "hero.png", rgb)
            link_path.unlink()

            src_link = root / "alias.png"
            os.symlink(src, src_link)
            with self.assertRaises(sir.StillIngestError):
                sir.export_still_atomic(src_link, root, "src.png", rgb)

            p1 = sir.export_still_atomic(src, out_dir, "shot.png", rgb)
            p2 = sir.export_still_atomic(src, out_dir, "shot.png", rgb)
            self.assertEqual(p1.name, "shot.png")
            self.assertEqual(p2.name, "shot-2.png")
            for idx in range(3, 1000):
                (out_dir / f"shot-{idx}.png").write_bytes(b"x")
            with self.assertRaises(sir.StillIngestError) as ctx:
                sir.export_still_atomic(src, out_dir, "shot.png", rgb)
            self.assertIn("-999", str(ctx.exception))
            self.assertEqual(list(out_dir.glob("*.tmp")), [])

            with mock.patch("os.link", side_effect=OSError("boom")):
                with self.assertRaises(OSError):
                    sir.export_still_atomic(src, out_dir, "clean.png", rgb)
            self.assertEqual(list(out_dir.glob("*.tmp")), [])


if __name__ == "__main__":
    unittest.main()
