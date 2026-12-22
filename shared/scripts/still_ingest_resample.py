#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Bounded-header still ingest, ICC/EXIF geometry normalization, split Lanczos3/Mitchell resampling, and safe atomic PNG16 export.

Pure CPU NumPy/Pillow implementation (0 MiB VRAM).
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import io
import math
import os
from pathlib import Path
import re
import struct
import tempfile
from typing import Any
import zlib

import numpy as np
from PIL import Image, ImageCms

PROBE_PREFIX_BYTES = 1024 * 1024  # 1 MiB
MAX_FILE_BYTES = 1024**3  # 1 GiB
MAX_PIXELS = 250_000_000
MAX_EDGE = 65_535

_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_JPEG_SOF_MARKERS = frozenset({
    0xC0, 0xC1, 0xC2, 0xC3,
    0xC5, 0xC6, 0xC7,
    0xC9, 0xCA, 0xCB,
    0xCD, 0xCE, 0xCF,
})
_JPEG_STANDALONE_MARKERS = frozenset({0x01, 0xD0, 0xD1, 0xD2, 0xD3, 0xD4, 0xD5, 0xD6, 0xD7, 0xD8})
_SUPPORTED_MODES = frozenset({"RGB", "RGBA", "L", "LA", "I;16", "I;16L", "I;16B"})
_EXIF_TO_OPS: dict[int, tuple[bool, int]] = {
    1: (False, 0),
    2: (True, 0),
    3: (False, 180),
    4: (True, 180),
    5: (True, 270),
    6: (False, 90),
    7: (True, 90),
    8: (False, 270),
}
_RESERVED_NAMES = frozenset({
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
})
_SAFE_NAME_RE = re.compile(r"[^A-Za-z0-9._-]+")
_MULTI_UNDERSCORE_RE = re.compile(r"_+")


class StillIngestError(ValueError):
    """Raised when still header validation, decoding, color management, geometry, or export fails."""


@dataclass(frozen=True)
class StillHeader:
    format: str
    width: int
    height: int
    file_bytes: int
    exif_orientation: int = 1


@dataclass(frozen=True)
class StillExportResult:
    output_path: Path
    header: StillHeader
    width: int
    height: int
    has_alpha: bool
    alpha_stripped: bool
    straighten_zoom: float


def _validate_dimensions(width: int, height: int) -> None:
    if width <= 0 or height <= 0:
        raise StillIngestError(f"Invalid image dimensions: {width}x{height}")
    if width > MAX_EDGE or height > MAX_EDGE:
        raise StillIngestError(f"Dimension exceeds MAX_EDGE ({MAX_EDGE}): {width}x{height}")
    if width * height > MAX_PIXELS:
        raise StillIngestError(f"Pixel count exceeds MAX_PIXELS ({MAX_PIXELS}): {width}x{height}")


def _validate_exif_orientation(value: Any) -> int:
    try:
        orient = int(value)
    except (TypeError, ValueError) as exc:
        raise StillIngestError(f"Invalid EXIF orientation: {value!r}") from exc
    if orient not in _EXIF_TO_OPS:
        raise StillIngestError(f"EXIF orientation out of range (1..8): {orient}")
    return orient


def _tiff_scalar(endian: str, field_type: int, count: int, raw: bytes) -> int | None:
    if count != 1:
        return None
    if field_type == 1:  # BYTE
        return raw[0]
    if field_type == 3:  # SHORT
        return int(struct.unpack_from(endian + "H", raw, 0)[0])
    if field_type == 4:  # LONG
        return int(struct.unpack_from(endian + "I", raw, 0)[0])
    return None


def _parse_tiff_ifd0(data: bytes) -> tuple[int | None, int | None, int]:
    if len(data) < 8:
        raise StillIngestError("Truncated TIFF header")
    magic = data[:4]
    if magic == b"II*\x00":
        endian = "<"
    elif magic == b"MM\x00*":
        endian = ">"
    else:
        raise StillIngestError("Unsupported or invalid TIFF header")
    ifd_offset = int(struct.unpack_from(endian + "I", data, 4)[0])
    if ifd_offset < 8 or ifd_offset + 2 > len(data):
        raise StillIngestError("TIFF IFD0 offset out of bounded probe prefix")
    entry_count = int(struct.unpack_from(endian + "H", data, ifd_offset)[0])
    width: int | None = None
    height: int | None = None
    orientation = 1
    pos = ifd_offset + 2
    for _ in range(entry_count):
        if pos + 12 > len(data):
            raise StillIngestError("Truncated TIFF IFD0 entry inside bounded probe prefix")
        tag, field_type, count = struct.unpack_from(endian + "HHI", data, pos)
        val_raw = data[pos + 8:pos + 12]
        if tag == 256:
            width = _tiff_scalar(endian, field_type, count, val_raw)
        elif tag == 257:
            height = _tiff_scalar(endian, field_type, count, val_raw)
        elif tag == 274:
            parsed = _tiff_scalar(endian, field_type, count, val_raw)
            if parsed is not None:
                orientation = _validate_exif_orientation(parsed)
        pos += 12
    return width, height, orientation


def _parse_jpeg_header(prefix: bytes) -> tuple[int, int, int]:
    pos = 2
    length = len(prefix)
    orientation = 1
    while pos < length:
        if prefix[pos] != 0xFF:
            raise StillIngestError("Malformed JPEG marker stream")
        while pos < length and prefix[pos] == 0xFF:
            pos += 1
        if pos >= length:
            break
        marker = prefix[pos]
        pos += 1
        if marker in _JPEG_STANDALONE_MARKERS:
            continue
        if marker in (0xD9, 0xDA):
            raise StillIngestError("JPEG missing SOF dimension header before image data")
        if pos + 2 > length:
            raise StillIngestError("Truncated JPEG marker length inside bounded probe prefix")
        seg_len = int(struct.unpack_from(">H", prefix, pos)[0])
        if seg_len < 2 or pos + seg_len > length:
            raise StillIngestError("JPEG segment exceeds bounded probe prefix")
        seg_start = pos + 2
        if marker in _JPEG_SOF_MARKERS:
            if seg_len < 7:
                raise StillIngestError("Truncated JPEG SOF segment")
            height, width = struct.unpack_from(">HH", prefix, seg_start + 1)
            return int(width), int(height), orientation
        if marker == 0xE1 and seg_len >= 14 and prefix[seg_start:seg_start + 6] == b"Exif\x00\x00":
            try:
                _, _, orientation = _parse_tiff_ifd0(prefix[seg_start + 6:pos + seg_len])
            except StillIngestError:
                pass
        pos += seg_len
    raise StillIngestError("JPEG SOF dimension header not found within bounded probe prefix")


def _parse_webp_header(prefix: bytes) -> tuple[int, int]:
    length = len(prefix)
    pos = 12
    while pos + 8 <= length:
        fourcc = prefix[pos:pos + 4]
        chunk_size = int(struct.unpack_from("<I", prefix, pos + 4)[0])
        payload_start = pos + 8
        payload_end = payload_start + chunk_size
        if payload_end > length:
            raise StillIngestError("WebP chunk exceeds bounded probe prefix")
        payload = prefix[payload_start:payload_end]
        if fourcc == b"VP8X":
            if len(payload) < 10:
                raise StillIngestError("Truncated WebP VP8X chunk")
            width = 1 + int.from_bytes(payload[4:7], "little")
            height = 1 + int.from_bytes(payload[7:10], "little")
            return width, height
        if fourcc == b"VP8L":
            if len(payload) < 5 or payload[0] != 0x2F:
                raise StillIngestError("Invalid WebP VP8L chunk")
            bits = int(struct.unpack_from("<I", payload, 1)[0])
            width = (bits & 0x3FFF) + 1
            height = ((bits >> 14) & 0x3FFF) + 1
            return width, height
        if fourcc == b"VP8 ":
            if len(payload) < 10 or (payload[0] & 1) != 0 or payload[3:6] != b"\x9d\x01\x2a":
                raise StillIngestError("Invalid WebP VP8 keyframe chunk")
            width = int(struct.unpack_from("<H", payload, 6)[0]) & 0x3FFF
            height = int(struct.unpack_from("<H", payload, 8)[0]) & 0x3FFF
            return width, height
        pos = payload_end + (chunk_size & 1)
    raise StillIngestError("WebP dimensions not found within bounded probe prefix")


def probe_still_header(path: str | os.PathLike[str]) -> StillHeader:
    """Validate file size, magic bytes, and image dimensions using at most PROBE_PREFIX_BYTES."""
    with open(path, "rb") as fh:
        file_bytes = int(os.fstat(fh.fileno()).st_size)
        if file_bytes > MAX_FILE_BYTES:
            raise StillIngestError(f"File size exceeds MAX_FILE_BYTES ({MAX_FILE_BYTES}): {file_bytes}")
        prefix = fh.read(PROBE_PREFIX_BYTES)

    orientation = 1
    if prefix.startswith(_PNG_SIGNATURE):
        if len(prefix) < 24 or prefix[12:16] != b"IHDR":
            raise StillIngestError("Invalid or truncated PNG IHDR header")
        ihdr_len = int(struct.unpack_from(">I", prefix, 8)[0])
        if ihdr_len != 13:
            raise StillIngestError(f"Invalid PNG IHDR length: {ihdr_len}")
        width, height = struct.unpack_from(">II", prefix, 16)
        fmt = "PNG"
    elif prefix[:2] == b"\xff\xd8":
        width, height, orientation = _parse_jpeg_header(prefix)
        fmt = "JPEG"
    elif len(prefix) >= 12 and prefix[:4] == b"RIFF" and prefix[8:12] == b"WEBP":
        width, height = _parse_webp_header(prefix)
        fmt = "WEBP"
    elif prefix[:4] in (b"II*\x00", b"MM\x00*"):
        parsed_w, parsed_h, orientation = _parse_tiff_ifd0(prefix)
        if parsed_w is None or parsed_h is None:
            raise StillIngestError("TIFF IFD0 missing ImageWidth (256) or ImageLength (257)")
        width, height = parsed_w, parsed_h
        fmt = "TIFF"
    else:
        raise StillIngestError("Unsupported still image format (expected PNG, JPEG, WebP, or TIFF)")

    _validate_dimensions(int(width), int(height))
    return StillHeader(format=fmt, width=int(width), height=int(height), file_bytes=file_bytes, exif_orientation=orientation)


def _paeth(a: int, b: int, c: int) -> int:
    p = a + b - c
    pa = abs(p - a)
    pb = abs(p - b)
    pc = abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    if pb <= pc:
        return b
    return c


def _unfilter_png_rows(raw: bytes, height: int, row_bytes: int, bpp: int) -> np.ndarray:
    out = np.empty((height, row_bytes), dtype=np.uint8)
    stride = 1 + row_bytes
    for y in range(height):
        base = y * stride
        ftype = raw[base]
        src = np.frombuffer(raw, dtype=np.uint8, count=row_bytes, offset=base + 1)
        prev = out[y - 1] if y > 0 else None
        if ftype == 0:
            out[y] = src
        elif ftype == 2:
            if prev is None:
                out[y] = src
            else:
                out[y] = (src.astype(np.uint16) + prev.astype(np.uint16)).astype(np.uint8)
        elif ftype == 1:
            row = src.copy()
            for i in range(bpp, row_bytes):
                row[i] = (int(row[i]) + int(row[i - bpp])) & 0xFF
            out[y] = row
        elif ftype == 3:
            row = np.empty(row_bytes, dtype=np.uint8)
            for i in range(row_bytes):
                a = int(row[i - bpp]) if i >= bpp else 0
                b = int(prev[i]) if prev is not None else 0
                row[i] = (int(src[i]) + ((a + b) >> 1)) & 0xFF
            out[y] = row
        elif ftype == 4:
            row = np.empty(row_bytes, dtype=np.uint8)
            for i in range(row_bytes):
                a = int(row[i - bpp]) if i >= bpp else 0
                b = int(prev[i]) if prev is not None else 0
                c = int(prev[i - bpp]) if (prev is not None and i >= bpp) else 0
                row[i] = (int(src[i]) + _paeth(a, b, c)) & 0xFF
            out[y] = row
        else:
            raise StillIngestError(f"Unsupported PNG filter method: {ftype}")
    return out


def _decompress_bounded(data: bytes, expected_max: int, label: str) -> bytes:
    decomp = zlib.decompressobj()
    try:
        out = decomp.decompress(data, expected_max + 1)
        if not decomp.eof:
            raise StillIngestError(f"Compressed {label} exceeds safety bound")
        if len(out) > expected_max:
            raise StillIngestError(f"Decompressed {label} exceeds expected size")
        return out
    except zlib.error as exc:
        raise StillIngestError(f"Corrupt zlib stream in {label}: {exc}") from exc


def _read_png_ihdr_meta(path: str | os.PathLike[str]) -> tuple[int, int]:
    with open(path, "rb") as fh:
        hdr = fh.read(29)
    if len(hdr) < 29 or not hdr.startswith(_PNG_SIGNATURE) or hdr[12:16] != b"IHDR":
        raise StillIngestError("Invalid PNG IHDR chunk")
    return int(hdr[24]), int(hdr[25])  # bit_depth, color_type


def _decode_png_16(path: str | os.PathLike[str], header: StillHeader) -> tuple[np.ndarray, np.ndarray | None, bool, bytes | None, int]:
    width, height = header.width, header.height
    with open(path, "rb") as fh:
        data = fh.read(MAX_FILE_BYTES + 1)
    if len(data) > MAX_FILE_BYTES:
        raise StillIngestError(f"File size exceeds MAX_FILE_BYTES ({MAX_FILE_BYTES})")
    if not data.startswith(_PNG_SIGNATURE):
        raise StillIngestError("Invalid PNG signature")

    pos = 8
    color_type: int | None = None
    idat_parts: list[bytes] = []
    icc_bytes: bytes | None = None
    orientation = 1
    seen_iend = False
    while pos + 8 <= len(data):
        clen = int(struct.unpack_from(">I", data, pos)[0])
        ctype = data[pos + 4:pos + 8]
        cstart = pos + 8
        cend = cstart + clen
        if cend + 4 > len(data):
            raise StillIngestError("Truncated PNG chunk")
        payload = data[cstart:cend]
        if ctype == b"IHDR":
            w, h, bit_depth, ct, comp, flt, interlace = struct.unpack(">IIBBBBB", payload)
            if (int(w), int(h)) != (width, height):
                raise StillIngestError("PNG IHDR dimensions changed since header probe")
            if bit_depth != 16 or comp != 0 or flt != 0 or interlace != 0:
                raise StillIngestError(f"Unsupported 16-bit PNG variant (depth={bit_depth}, comp={comp}, filter={flt}, interlace={interlace})")
            if ct not in (0, 2, 4, 6):
                raise StillIngestError(f"Unsupported 16-bit PNG color_type: {ct}")
            color_type = int(ct)
        elif ctype == b"IDAT":
            idat_parts.append(payload)
        elif ctype == b"iCCP":
            nul = payload.find(b"\x00")
            if nul < 0 or nul + 2 > len(payload) or payload[nul + 1] != 0:
                raise StillIngestError("Invalid or corrupt PNG iCCP chunk")
            icc_bytes = _decompress_bounded(payload[nul + 2:], 16 * 1024 * 1024, "PNG iCCP")
        elif ctype == b"eXIf":
            _, _, orientation = _parse_tiff_ifd0(payload)
        elif ctype == b"IEND":
            seen_iend = True
            break
        pos = cend + 4

    if color_type is None or not idat_parts or not seen_iend:
        raise StillIngestError("Incomplete 16-bit PNG stream")
    channels = {0: 1, 2: 3, 4: 2, 6: 4}[color_type]
    row_bytes = width * channels * 2
    expected_len = height * (1 + row_bytes)
    raw = _decompress_bounded(b"".join(idat_parts), expected_len, "PNG IDAT")
    if len(raw) != expected_len:
        raise StillIngestError(f"PNG IDAT size mismatch: got {len(raw)}, expected {expected_len}")
    rows = _unfilter_png_rows(raw, height, row_bytes, channels * 2)
    arr = np.frombuffer(rows.tobytes(), dtype=">u2").astype(np.uint16).reshape(height, width, channels)
    is_gray = color_type in (0, 4)
    has_alpha = color_type in (4, 6)
    color = arr[..., 0] if is_gray else arr[..., :3]
    alpha = arr[..., -1].copy() if has_alpha else None
    return color.copy(), alpha, is_gray, icc_bytes, orientation


def _decode_with_pillow(path: str | os.PathLike[str], header: StillHeader) -> tuple[np.ndarray, np.ndarray | None, bool, int, bytes | None, int]:
    with Image.open(path) as im:
        if im.size != (header.width, header.height):
            raise StillIngestError(f"Decoded header dimensions {im.size} differ from probed {(header.width, header.height)}")
        if im.mode not in _SUPPORTED_MODES:
            raise StillIngestError(f"Unsupported image mode: {im.mode!r}")
        raw_orient = im.getexif().get(274, header.exif_orientation)
        orientation = _validate_exif_orientation(raw_orient)
        icc_bytes = im.info.get("icc_profile") if "icc_profile" in im.info else None
        im.load()
        mode = im.mode
        arr = np.asarray(im)

    if mode == "RGB":
        return arr.astype(np.uint8, copy=True), None, False, 8, icc_bytes, orientation
    if mode == "RGBA":
        return arr[..., :3].astype(np.uint8, copy=True), (arr[..., 3].astype(np.uint16) * 257), False, 8, icc_bytes, orientation
    if mode == "L":
        return arr.astype(np.uint8, copy=True), None, True, 8, icc_bytes, orientation
    if mode == "LA":
        return arr[..., 0].astype(np.uint8, copy=True), (arr[..., 1].astype(np.uint16) * 257), True, 8, icc_bytes, orientation
    return arr.astype(np.uint16, copy=True), None, True, 16, icc_bytes, orientation


def _trilinear_lut_apply(src_01: np.ndarray, lut: np.ndarray) -> np.ndarray:
    n = lut.shape[0]
    scaled = np.clip(src_01, 0.0, 1.0) * float(n - 1)
    idx0 = np.minimum(np.floor(scaled).astype(np.int32), n - 2)
    frac = scaled - idx0.astype(np.float32)
    r0, g0, b0 = idx0[..., 0], idx0[..., 1], idx0[..., 2]
    fr, fg, fb = frac[..., 0:1], frac[..., 1:2], frac[..., 2:3]
    c000 = lut[r0, g0, b0]
    c001 = lut[r0, g0, b0 + 1]
    c010 = lut[r0, g0 + 1, b0]
    c011 = lut[r0, g0 + 1, b0 + 1]
    c100 = lut[r0 + 1, g0, b0]
    c101 = lut[r0 + 1, g0, b0 + 1]
    c110 = lut[r0 + 1, g0 + 1, b0]
    c111 = lut[r0 + 1, g0 + 1, b0 + 1]
    c00 = c000 + (c001 - c000) * fb
    c01 = c010 + (c011 - c010) * fb
    c10 = c100 + (c101 - c100) * fb
    c11 = c110 + (c111 - c110) * fb
    c0 = c00 + (c10 - c00) * fr
    c1 = c01 + (c11 - c01) * fr
    return c0 + (c1 - c0) * fg


def convert_to_srgb_u16(
    color: np.ndarray,
    *,
    is_gray: bool,
    bit_depth: int,
    icc_bytes: bytes | None,
) -> np.ndarray:
    """Convert 3-ch RGB or 1-ch Gray image to 16-bit sRGB/BT.709 using Pillow ImageCms (RELATIVE_COLORIMETRIC + BPC)."""
    if icc_bytes is None:
        if bit_depth == 8:
            u16 = color.astype(np.uint16) * 257
        elif bit_depth == 16:
            u16 = color.astype(np.uint16, copy=True)
        else:
            raise StillIngestError(f"Unsupported bit depth: {bit_depth}")
        return np.repeat(u16[..., None], 3, axis=-1) if is_gray else u16

    if not icc_bytes:
        raise StillIngestError("Invalid or corrupt ICC profile: empty bytes")
    try:
        src_profile = ImageCms.getOpenProfile(io.BytesIO(icc_bytes))
        cs = str(src_profile.profile.xcolor_space).strip().upper()
    except (ImageCms.PyCMSError, OSError, ValueError, AttributeError) as exc:
        raise StillIngestError(f"Invalid or corrupt ICC profile: {exc}") from exc

    if cs not in ("RGB", "GRAY"):
        raise StillIngestError(f"Unsupported ICC color space: {cs!r}")
    if (is_gray and cs != "GRAY") or (not is_gray and cs != "RGB"):
        raise StillIngestError(f"ICC color space {cs!r} does not match image channels (is_gray={is_gray})")

    dst_profile = ImageCms.createProfile("sRGB")
    try:
        transform = ImageCms.buildTransform(
            src_profile,
            dst_profile,
            "L" if is_gray else "RGB",
            "RGB",
            renderingIntent=ImageCms.Intent.RELATIVE_COLORIMETRIC,
            flags=ImageCms.Flags.BLACKPOINTCOMPENSATION,
        )
    except (ImageCms.PyCMSError, OSError, ValueError) as exc:
        raise StillIngestError(f"Failed to build ICC transform: {exc}") from exc

    if bit_depth == 8:
        pil_in = Image.fromarray(color.astype(np.uint8, copy=False), mode="L" if is_gray else "RGB")
        converted = np.asarray(ImageCms.applyTransform(pil_in, transform), dtype=np.uint16)
        return converted * 257

    if bit_depth == 16:
        if is_gray:
            ramp = np.arange(256, dtype=np.uint8).reshape(1, 256)
            curve_u8 = np.asarray(ImageCms.applyTransform(Image.fromarray(ramp, mode="L"), transform), dtype=np.float32)[0]
            curve_01 = curve_u8 / 255.0
            xp = np.linspace(0.0, 65535.0, 256, dtype=np.float32)
            flat = color.astype(np.float32).ravel()
            out = np.stack([np.interp(flat, xp, curve_01[:, c]) for c in range(3)], axis=-1)
            return np.clip(np.rint(out.reshape(color.shape + (3,)) * 65535.0), 0.0, 65535.0).astype(np.uint16)
        # 52^3 grid uses exact multiples of 5 across 0..255 so Pillow ImageCms nodes hit exact integers.
        n = 52
        grid = np.linspace(0, 255, n, dtype=np.uint8)
        rr, gg, bb = np.meshgrid(grid, grid, grid, indexing="ij")
        lattice = np.stack([rr, gg, bb], axis=-1).reshape(n * n, n, 3)
        lut_u8 = np.asarray(ImageCms.applyTransform(Image.fromarray(lattice, mode="RGB"), transform), dtype=np.float32)
        lut_01 = (lut_u8 / 255.0).reshape(n, n, n, 3)
        out_01 = _trilinear_lut_apply(color.astype(np.float32) / 65535.0, lut_01)
        return np.clip(np.rint(out_01 * 65535.0), 0.0, 65535.0).astype(np.uint16)

    raise StillIngestError(f"Unsupported bit depth: {bit_depth}")


def srgb_u16_to_linear_f32(rgb_u16: np.ndarray) -> np.ndarray:
    c = np.clip(rgb_u16.astype(np.float32) / 65535.0, 0.0, 1.0)
    return np.where(c <= 0.04045, c / 12.92, np.power((c + 0.055) / 1.055, 2.4)).astype(np.float32)


def linear_f32_to_srgb_u16(rgb_lin: np.ndarray) -> np.ndarray:
    c = np.clip(rgb_lin.astype(np.float32), 0.0, 1.0)
    enc = np.where(c <= 0.0031308, c * 12.92, 1.055 * np.power(c, 1.0 / 2.4) - 0.055)
    return np.clip(np.rint(enc * 65535.0), 0.0, 65535.0).astype(np.uint16)


def _decontaminate_zero_alpha_rgb(rgb_lin: np.ndarray, alpha_lin: np.ndarray | None, passes: int) -> np.ndarray:
    if alpha_lin is None:
        return rgb_lin
    valid = alpha_lin > 0.0
    if bool(valid.all()):
        return rgb_lin
    if not bool(valid.any()):
        return np.zeros_like(rgb_lin, dtype=np.float32)

    work = np.where(valid[..., None], rgb_lin, 0.0).astype(np.float32, copy=True)
    w_map = np.where(valid, alpha_lin, 0.0).astype(np.float32, copy=True)
    for _ in range(max(1, passes)):
        if bool(valid.all()):
            break
        w_pad = np.pad(w_map, ((1, 1), (1, 1)), mode="constant", constant_values=0.0)
        c_pad = np.pad(work * w_map[..., None], ((1, 1), (1, 1), (0, 0)), mode="constant", constant_values=0.0)
        h, w = w_map.shape
        w_sum = np.zeros((h, w), dtype=np.float32)
        c_sum = np.zeros((h, w, 3), dtype=np.float32)
        n_cnt = np.zeros((h, w), dtype=np.float32)
        for dy in (0, 1, 2):
            for dx in (0, 1, 2):
                if dy == 1 and dx == 1:
                    continue
                nw = w_pad[dy:dy + h, dx:dx + w]
                w_sum += nw
                c_sum += c_pad[dy:dy + h, dx:dx + w]
                n_cnt += (nw > 0.0).astype(np.float32)
        fill = (~valid) & (w_sum > 0.0)
        if not bool(fill.any()):
            break
        safe_w = np.where(fill, w_sum, 1.0)
        work = np.where(fill[..., None], c_sum / safe_w[..., None], work)
        w_map = np.where(fill, w_sum / np.maximum(n_cnt, 1.0), w_map)
        valid = valid | fill
    return work


def _mitchell_weights(x: np.ndarray, b: float = 1.0 / 3.0, c: float = 1.0 / 3.0) -> np.ndarray:
    ax = np.abs(x)
    ax2 = ax * ax
    ax3 = ax2 * ax
    k1 = ((12.0 - 9.0 * b - 6.0 * c) * ax3 + (-18.0 + 12.0 * b + 6.0 * c) * ax2 + (6.0 - 2.0 * b)) / 6.0
    k2 = ((-b - 6.0 * c) * ax3 + (6.0 * b + 30.0 * c) * ax2 + (-12.0 * b - 48.0 * c) * ax + (8.0 * b + 24.0 * c)) / 6.0
    return np.where(ax < 1.0, k1, np.where(ax < 2.0, k2, 0.0))


def _lanczos3_weights(x: np.ndarray) -> np.ndarray:
    ax = np.abs(x)
    return np.where(ax < 3.0, np.sinc(x) * np.sinc(x / 3.0), 0.0)


def _cover_zoom_factor(width: int, height: int, angle_deg: float) -> float:
    if abs(angle_deg) <= 1e-9 or width <= 1 or height <= 1:
        return 1.0
    rad = math.radians(angle_deg)
    ca = abs(math.cos(rad))
    sa = abs(math.sin(rad))
    hw = 0.5 * float(width - 1)
    hh = 0.5 * float(height - 1)
    return ca + max(hh / hw, hw / hh) * sa


def _sample_mitchell_2d(plane: np.ndarray, sx: np.ndarray, sy: np.ndarray) -> np.ndarray:
    h, w = plane.shape[:2]
    ix = np.floor(sx).astype(np.int32)
    iy = np.floor(sy).astype(np.int32)
    fx = sx - ix.astype(np.float64)
    fy = sy - iy.astype(np.float64)

    wx = np.stack([_mitchell_weights(fx - d) for d in (-1, 0, 1, 2)], axis=0).astype(np.float32)
    wy = np.stack([_mitchell_weights(fy - d) for d in (-1, 0, 1, 2)], axis=0).astype(np.float32)
    wx /= np.maximum(wx.sum(axis=0, keepdims=True), 1e-8)
    wy /= np.maximum(wy.sum(axis=0, keepdims=True), 1e-8)

    if plane.ndim == 2:
        acc = np.zeros(sx.shape, dtype=np.float32)
        for j, dy in enumerate((-1, 0, 1, 2)):
            yy = np.clip(iy + dy, 0, h - 1)
            row_acc = np.zeros(sx.shape, dtype=np.float32)
            for i, dx in enumerate((-1, 0, 1, 2)):
                xx = np.clip(ix + dx, 0, w - 1)
                row_acc += plane[yy, xx] * wx[i]
            acc += row_acc * wy[j]
        return acc

    acc = np.zeros(sx.shape + (plane.shape[2],), dtype=np.float32)
    for j, dy in enumerate((-1, 0, 1, 2)):
        yy = np.clip(iy + dy, 0, h - 1)
        row_acc = np.zeros(sx.shape + (plane.shape[2],), dtype=np.float32)
        for i, dx in enumerate((-1, 0, 1, 2)):
            xx = np.clip(ix + dx, 0, w - 1)
            row_acc += plane[yy, xx] * wx[i][..., None]
        acc += row_acc * wy[j][..., None]
    return acc


def _straighten_cover_zoom(
    rgb_lin: np.ndarray,
    alpha_lin: np.ndarray | None,
    angle_deg: float,
) -> tuple[np.ndarray, np.ndarray | None, float]:
    h, w = rgb_lin.shape[:2]
    zoom = _cover_zoom_factor(w, h, angle_deg)
    if abs(angle_deg) <= 1e-9:
        return rgb_lin, alpha_lin, 1.0
    rgb_src = _decontaminate_zero_alpha_rgb(rgb_lin, alpha_lin, passes=4)
    rad = math.radians(angle_deg)
    cos_t = math.cos(rad)
    sin_t = math.sin(rad)
    cx = 0.5 * float(w - 1)
    cy = 0.5 * float(h - 1)
    u = np.arange(w, dtype=np.float64) - cx
    rgb_out = np.empty_like(rgb_lin, dtype=np.float32)
    alpha_out = np.empty_like(alpha_lin, dtype=np.float32) if alpha_lin is not None else None
    chunk = 64
    for y0 in range(0, h, chunk):
        y1 = min(h, y0 + chunk)
        v = np.arange(y0, y1, dtype=np.float64) - cy
        uu, vv = np.meshgrid(u, v)
        sx = cx + (uu * cos_t + vv * sin_t) / zoom
        sy = cy + (-uu * sin_t + vv * cos_t) / zoom
        rgb_out[y0:y1] = np.clip(_sample_mitchell_2d(rgb_src, sx, sy), 0.0, 1.0)
        if alpha_out is not None and alpha_lin is not None:
            alpha_out[y0:y1] = np.clip(_sample_mitchell_2d(alpha_lin, sx, sy), 0.0, 1.0)
    return rgb_out, alpha_out, zoom


def _mirror_and_turn(arr: np.ndarray, mirror_h: bool, rotate_cw: int) -> np.ndarray:
    out = arr[:, ::-1] if mirror_h else arr
    if rotate_cw == 90:
        out = np.rot90(out, k=-1)
    elif rotate_cw == 180:
        out = np.rot90(out, k=2)
    elif rotate_cw == 270:
        out = np.rot90(out, k=1)
    elif rotate_cw != 0:
        raise StillIngestError(f"rotate_cw must be one of 0, 90, 180, 270; got {rotate_cw}")
    return np.ascontiguousarray(out)


def apply_geometry(
    rgb_lin: np.ndarray,
    alpha_lin: np.ndarray | None,
    *,
    exif_orientation: int = 1,
    mirror_h: bool = False,
    rotate_cw: int = 0,
    straighten_deg: float = 0.0,
    crop: tuple[int, int, int, int] | None = None,
) -> tuple[np.ndarray, np.ndarray | None, float]:
    """Apply EXIF upright then mirror -> 90/180/270 CW turn -> cover-zoom straighten (-45..+45) -> crop."""
    orient = _validate_exif_orientation(exif_orientation)
    if rotate_cw not in (0, 90, 180, 270):
        raise StillIngestError(f"rotate_cw must be one of 0, 90, 180, 270; got {rotate_cw}")
    if not math.isfinite(straighten_deg) or straighten_deg < -45.0 or straighten_deg > 45.0:
        raise StillIngestError(f"straighten_deg must be finite and within [-45, 45]; got {straighten_deg}")

    ex_mirror, ex_rot = _EXIF_TO_OPS[orient]
    rgb = _mirror_and_turn(rgb_lin, ex_mirror, ex_rot)
    alpha = _mirror_and_turn(alpha_lin, ex_mirror, ex_rot) if alpha_lin is not None else None

    rgb = _mirror_and_turn(rgb, mirror_h, rotate_cw)
    alpha = _mirror_and_turn(alpha, mirror_h, rotate_cw) if alpha is not None else None

    rgb, alpha, zoom = _straighten_cover_zoom(rgb, alpha, float(straighten_deg))

    if crop is not None:
        if len(crop) != 4:
            raise StillIngestError(f"crop must be (left, top, right, bottom); got {crop!r}")
        left, top, right, bottom = (int(v) for v in crop)
        h, w = rgb.shape[:2]
        if not (0 <= left < right <= w and 0 <= top < bottom <= h):
            raise StillIngestError(f"Invalid crop box {crop!r} for image size {w}x{h}")
        rgb = np.ascontiguousarray(rgb[top:bottom, left:right])
        alpha = np.ascontiguousarray(alpha[top:bottom, left:right]) if alpha is not None else None

    return rgb, alpha, zoom


def _build_1d_taps(src_size: int, dst_size: int, radius: float, kernel_fn) -> tuple[np.ndarray, np.ndarray]:
    scale = float(src_size) / float(dst_size)
    inv_scale = min(1.0, float(dst_size) / float(src_size))
    support = radius * max(1.0, scale)
    centers = (np.arange(dst_size, dtype=np.float64) + 0.5) * scale - 0.5
    left = np.floor(centers - support).astype(np.int64)
    right = np.ceil(centers + support).astype(np.int64)
    max_taps = int((right - left + 1).max())
    offsets = np.arange(max_taps, dtype=np.int64)[None, :]
    raw_idx = left[:, None] + offsets
    valid = raw_idx <= right[:, None]
    w = kernel_fn((centers[:, None] - raw_idx.astype(np.float64)) * inv_scale)
    w = np.where(valid, w, 0.0)
    w_sum = w.sum(axis=1, keepdims=True)
    w = np.where(np.abs(w_sum) > 1e-12, w / w_sum, 0.0).astype(np.float32)
    idx = np.clip(raw_idx, 0, src_size - 1).astype(np.int32)
    return idx, w


def _resample_axis(arr: np.ndarray, axis: int, dst_size: int, radius: float, kernel_fn) -> np.ndarray:
    src_size = arr.shape[axis]
    if src_size == dst_size:
        return arr
    idx, w = _build_1d_taps(src_size, dst_size, radius, kernel_fn)
    out_shape = list(arr.shape)
    out_shape[axis] = dst_size
    out = np.zeros(out_shape, dtype=np.float32)
    chunk = 64
    if axis == 0:
        for i0 in range(0, dst_size, chunk):
            i1 = min(dst_size, i0 + chunk)
            sl = arr[idx[i0:i1]]
            wt = w[i0:i1]
            if arr.ndim == 3:
                out[i0:i1] = (sl * wt[:, :, None, None]).sum(axis=1)
            else:
                out[i0:i1] = (sl * wt[:, :, None]).sum(axis=1)
    else:
        for i0 in range(0, dst_size, chunk):
            i1 = min(dst_size, i0 + chunk)
            sl = arr[:, idx[i0:i1]]
            wt = w[i0:i1]
            if arr.ndim == 3:
                out[:, i0:i1] = (sl * wt[None, :, :, None]).sum(axis=2)
            else:
                out[:, i0:i1] = (sl * wt[None, :, :]).sum(axis=2)
    return out


def resample_split_planes(
    rgb_lin: np.ndarray,
    alpha_u16: np.ndarray | None,
    target_size: tuple[int, int],
) -> tuple[np.ndarray, np.ndarray | None, bool]:
    """Resample RGB via Lanczos3 (linear, zero-alpha decontaminated) and non-opaque alpha via Mitchell-Netravali (B=1/3, C=1/3)."""
    tw, th = int(target_size[0]), int(target_size[1])
    _validate_dimensions(tw, th)
    sh, sw = rgb_lin.shape[:2]

    non_opaque = alpha_u16 is not None and int(alpha_u16.min()) < 65535
    alpha_stripped = alpha_u16 is not None and not non_opaque

    if non_opaque and alpha_u16 is not None:
        alpha_lin = alpha_u16.astype(np.float32) / 65535.0
        # Cover the whole transparent field so Lanczos cannot pull keyed RGB into the edge.
        passes = max(int(sh), int(sw), 4)
        rgb_src = _decontaminate_zero_alpha_rgb(rgb_lin, alpha_lin, passes=passes)
    else:
        alpha_lin = None
        rgb_src = rgb_lin

    rgb_rs = _resample_axis(rgb_src, 1, tw, 3.0, _lanczos3_weights)
    rgb_rs = _resample_axis(rgb_rs, 0, th, 3.0, _lanczos3_weights)

    alpha_u16_out: np.ndarray | None = None
    if non_opaque and alpha_lin is not None:
        a_rs = _resample_axis(alpha_lin, 1, tw, 2.0, _mitchell_weights)
        a_rs = _resample_axis(a_rs, 0, th, 2.0, _mitchell_weights)
        a_rs = np.clip(a_rs, 0.0, 1.0)
        # Straight-alpha export: refill RGB under near-zero alpha from nearby opaque colour.
        rgb_rs = _decontaminate_zero_alpha_rgb(rgb_rs, a_rs, passes=max(int(th), int(tw), 4))
        alpha_u16_out = np.clip(np.rint(a_rs * 65535.0), 0.0, 65535.0).astype(np.uint16)

    rgb_u16_out = linear_f32_to_srgb_u16(rgb_rs)
    return rgb_u16_out, alpha_u16_out, alpha_stripped


def _png_chunk(tag: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)


def encode_png_16(rgb_u16: np.ndarray, alpha_u16: np.ndarray | None = None) -> bytes:
    """Encode 16-bit lossless RGB (3-ch) or straight RGBA (4-ch) PNG."""
    h, w = rgb_u16.shape[:2]
    if alpha_u16 is not None:
        if alpha_u16.shape != (h, w):
            raise StillIngestError("Alpha shape does not match RGB shape")
        data = np.concatenate([rgb_u16.astype(np.uint16, copy=False), alpha_u16[..., None].astype(np.uint16, copy=False)], axis=-1)
        color_type = 6
    else:
        data = rgb_u16.astype(np.uint16, copy=False)
        color_type = 2
    be = data.astype(">u2").view(np.uint8).reshape(h, w * data.shape[2] * 2)
    scanlines = np.concatenate([np.zeros((h, 1), dtype=np.uint8), be], axis=1)
    ihdr = struct.pack(">IIBBBBB", w, h, 16, color_type, 0, 0, 0)
    srgb_chunk = _png_chunk(b"sRGB", b"\x01")  # ICC relative colorimetric intent
    idat = _png_chunk(b"IDAT", zlib.compress(scanlines.tobytes(), level=3))
    return _PNG_SIGNATURE + _png_chunk(b"IHDR", ihdr) + srgb_chunk + idat + _png_chunk(b"IEND", b"")


def sanitize_basename(name: str) -> str:
    """Sanitize an export filename to a safe basename ending in .png with no traversal or control chars."""
    if not isinstance(name, str):
        raise StillIngestError("Export name must be a string")
    cleaned = "".join(ch for ch in name if ord(ch) >= 0x20 and ord(ch) != 0x7F)
    cleaned = cleaned.replace("\\", "/").split("/")[-1]
    stem = cleaned.rsplit(".", 1)[0] if "." in cleaned else cleaned
    while ".." in stem:
        stem = stem.replace("..", "")
    stem = _SAFE_NAME_RE.sub("_", stem)
    stem = _MULTI_UNDERSCORE_RE.sub("_", stem).strip("._- ")
    if not stem or stem.upper() in _RESERVED_NAMES:
        stem = "still"
    if len(stem) > 120:
        stem = stem[:120].rstrip("._- ") or "still"
    return f"{stem}.png"


def _fsync_dir(dir_path: str) -> None:
    dir_fd = os.open(dir_path, os.O_RDONLY)
    try:
        os.fsync(dir_fd)
    finally:
        os.close(dir_fd)


def export_still_atomic(
    src_path: str | os.PathLike[str],
    out_dir: str | os.PathLike[str],
    desired_name: str,
    rgb_u16: np.ndarray,
    alpha_u16: np.ndarray | None = None,
) -> Path:
    """Atomically write PNG16 to out_dir without overwriting existing files or colliding with source."""
    os.makedirs(out_dir, exist_ok=True)
    target_dir = os.path.realpath(out_dir)
    src_real = os.path.realpath(src_path)
    safe_name = sanitize_basename(desired_name)
    stem = safe_name[:-4]
    payload = encode_png_16(rgb_u16, alpha_u16)

    fd, tmp_path_str = tempfile.mkstemp(prefix=".still_ingest_", suffix=".tmp", dir=target_dir)
    tmp_path: str | None = tmp_path_str
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(payload)
            fh.flush()
            os.fsync(fh.fileno())

        candidates = [f"{stem}.png", *(f"{stem}-{idx}.png" for idx in range(2, 1000))]
        for fname in candidates:
            cand = os.path.join(target_dir, fname)
            if os.path.commonpath([target_dir, os.path.abspath(cand)]) != target_dir:
                raise StillIngestError(f"Sanitized output path escaped target directory: {cand}")
            if os.path.realpath(cand) == src_real:
                raise StillIngestError(f"Output collides with source file: {cand}")
            try:
                os.link(tmp_path, cand)
            except FileExistsError:
                if os.path.realpath(cand) == src_real:
                    raise StillIngestError(f"Output collides with source file: {cand}")
                continue
            os.unlink(tmp_path)
            tmp_path = None
            _fsync_dir(target_dir)
            return Path(cand)

        raise StillIngestError(f"Exhausted never-overwrite suffix range (-2..-999) for {safe_name}")
    except BaseException:
        if tmp_path is not None:
            try:
                os.unlink(tmp_path)
            except FileNotFoundError:
                pass
        raise


def ingest_and_resample_still(
    src_path: str | os.PathLike[str],
    out_dir: str | os.PathLike[str],
    target_size: tuple[int, int],
    *,
    desired_name: str | None = None,
    mirror_h: bool = False,
    rotate_cw: int = 0,
    straighten_deg: float = 0.0,
    crop: tuple[int, int, int, int] | None = None,
) -> StillExportResult:
    """End-to-end bounded ingest, ICC/EXIF/geometry normalization, split resampling, and safe atomic export."""
    header = probe_still_header(src_path)
    _validate_dimensions(int(target_size[0]), int(target_size[1]))

    if header.format == "PNG" and _read_png_ihdr_meta(src_path)[0] == 16:
        color, alpha_u16, is_gray, icc_bytes, exif_orient = _decode_png_16(src_path, header)
        bit_depth = 16
    else:
        color, alpha_u16, is_gray, bit_depth, icc_bytes, exif_orient = _decode_with_pillow(src_path, header)

    rgb_u16 = convert_to_srgb_u16(color, is_gray=is_gray, bit_depth=bit_depth, icc_bytes=icc_bytes)
    rgb_lin = srgb_u16_to_linear_f32(rgb_u16)
    alpha_lin = (alpha_u16.astype(np.float32) / 65535.0) if alpha_u16 is not None else None

    rgb_geo, alpha_geo, zoom = apply_geometry(
        rgb_lin,
        alpha_lin,
        exif_orientation=exif_orient,
        mirror_h=mirror_h,
        rotate_cw=rotate_cw,
        straighten_deg=straighten_deg,
        crop=crop,
    )
    alpha_geo_u16 = (
        np.clip(np.rint(np.clip(alpha_geo, 0.0, 1.0) * 65535.0), 0.0, 65535.0).astype(np.uint16)
        if alpha_geo is not None
        else None
    )

    out_rgb_u16, out_alpha_u16, alpha_stripped = resample_split_planes(rgb_geo, alpha_geo_u16, target_size)
    out_name = desired_name if desired_name is not None else Path(src_path).name
    out_path = export_still_atomic(src_path, out_dir, out_name, out_rgb_u16, out_alpha_u16)
    return StillExportResult(
        output_path=out_path,
        header=header,
        width=int(out_rgb_u16.shape[1]),
        height=int(out_rgb_u16.shape[0]),
        has_alpha=out_alpha_u16 is not None,
        alpha_stripped=alpha_stripped,
        straighten_zoom=zoom,
    )


def _parse_crop(raw: str | None) -> tuple[int, int, int, int] | None:
    if raw is None:
        return None
    parts = [p.strip() for p in raw.split(",")]
    if len(parts) != 4:
        raise StillIngestError(f"--crop must be left,top,right,bottom; got {raw!r}")
    return int(parts[0]), int(parts[1]), int(parts[2]), int(parts[3])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Bounded-header still ingest and split Lanczos3/Mitchell PNG16 export.")
    parser.add_argument("--in", dest="src", required=True, help="Source still path (PNG/JPEG/WebP/TIFF)")
    parser.add_argument("--out-dir", dest="out_dir", required=True, help="Target output directory")
    parser.add_argument("--name", dest="name", default=None, help="Desired output basename")
    parser.add_argument("--width", type=int, required=True, help="Target width in pixels")
    parser.add_argument("--height", type=int, required=True, help="Target height in pixels")
    parser.add_argument("--mirror-h", action="store_true", help="Mirror horizontally before CW turn")
    parser.add_argument("--rotate-cw", type=int, default=0, choices=(0, 90, 180, 270), help="CW turn in degrees")
    parser.add_argument("--straighten-deg", type=float, default=0.0, help="Cover-zoom straighten angle in [-45, 45]")
    parser.add_argument("--crop", default=None, help="Optional post-straighten crop box: left,top,right,bottom")
    args = parser.parse_args(argv)
    res = ingest_and_resample_still(
        args.src,
        args.out_dir,
        (args.width, args.height),
        desired_name=args.name,
        mirror_h=args.mirror_h,
        rotate_cw=args.rotate_cw,
        straighten_deg=args.straighten_deg,
        crop=_parse_crop(args.crop),
    )
    print(f"{res.output_path} ({res.width}x{res.height}, alpha={res.has_alpha}, stripped={res.alpha_stripped})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
