"""Hermetic Typst plate compiler with a deterministic CPU raster fallback."""
from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
from pathlib import Path

from .harakat_guard import assert_unbroken_arabic_clusters

ROOT = Path(__file__).resolve().parents[3]
TEMPLATE_ROOT = ROOT / "templates" / "typst"
LOCKED_FONTS = ROOT / "shared" / "fonts"
NIGHT_NAVY = (0x0B, 0x10, 0x20, 255)
SHORTS_W, SHORTS_H = 1080, 1920
CENTER = (540, 960)


def plate_center(width: int = SHORTS_W, height: int = SHORTS_H) -> tuple[int, int]:
    return (width // 2, height // 2)


def compile_argv(
    entry_typ: Path,
    payload: dict,
    *,
    template_root: Path = TEMPLATE_ROOT,
    fonts_dir: Path = LOCKED_FONTS,
    pkg_dir: Path | None = None,
    fmt: str = "svg",
) -> list[str]:
    text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    if "text" in payload:
        assert_unbroken_arabic_clusters(str(payload["text"]))
    pkg = pkg_dir or (template_root / "packages")
    return [
        "typst",
        "compile",
        "--root",
        str(template_root),
        "--font-path",
        str(fonts_dir),
        "--ignore-system-fonts",
        "--ignore-embedded-fonts",
        "--package-path",
        str(pkg),
        "--input",
        f"payload={text}",
        "-f",
        fmt,
        str(entry_typ),
        "-",
    ]


def compile_typst(entry_typ: Path, payload: dict, **kwargs) -> bytes:
    argv = compile_argv(entry_typ, payload, **kwargs)
    binary = shutil.which("typst")
    if not binary:
        raise FileNotFoundError("typst is not installed; hermetic compile refused")
    proc = subprocess.run(argv, check=False, capture_output=True, shell=False, timeout=60)
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.decode("utf-8", "replace"))
    return proc.stdout


def raster_plate(
    *,
    width: int = SHORTS_W,
    height: int = SHORTS_H,
    caption_y: int | None = None,
    fill: tuple[int, int, int, int] = NIGHT_NAVY,
) -> bytes:
    """Deterministic Night Navy plate with a stationary caption slot. No system fonts."""
    cx, cy = plate_center(width, height)
    slot_y = height - 280 if caption_y is None else caption_y
    buf = bytearray(width * height * 4)
    fr, fg, fb, fa = fill
    pix = bytes((fr, fg, fb, fa))
    for i in range(0, len(buf), 4):
        buf[i : i + 4] = pix

    def put(x: int, y: int, rgba: tuple[int, int, int, int]) -> None:
        if 0 <= x < width and 0 <= y < height:
            o = (y * width + x) * 4
            buf[o : o + 4] = bytes(rgba)

    for d in range(-12, 13):
        put(cx + d, cy, (255, 255, 255, 255))
        put(cx, cy + d, (255, 255, 255, 255))
    for y in range(slot_y, min(height, slot_y + 96)):
        for x in range(80, width - 80):
            put(x, y, (18, 24, 48, 255))
    return bytes(buf)


def frame_digest(rgba: bytes) -> str:
    return hashlib.sha256(rgba).hexdigest()


def caption_slot_origin(height: int = SHORTS_H) -> tuple[int, int]:
    return (80, height - 280)
