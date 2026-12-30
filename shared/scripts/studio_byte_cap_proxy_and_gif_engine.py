# SPDX-License-Identifier: Apache-2.0
"""ChaosCut Formula v9.3 Studio Byte-Cap Proxy & Size-Capped GIF Engine (clean-room)."""
from __future__ import annotations

import errno
import json
import math
import os
import re
import stat
import sys
from pathlib import Path
from typing import Any

_HOUSE_STANDARDS_PATH = Path(__file__).resolve().parents[1] / "house-standards.json"
_URI_SCHEME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:")
_WIN_DRIVE_RE = re.compile(r"^[A-Za-z]:[\\/]")


def _load_house_standards() -> dict[str, Any]:
    return json.loads(_HOUSE_STANDARDS_PATH.read_text(encoding="utf-8"))


def _compute_vram_guard_mib(hs: dict[str, Any]) -> int:
    try:
        import house_standards as _hs_mod  # type: ignore[import-not-found]
        return int(_hs_mod.vram_limits()["guard_mib"])
    except Exception:
        vram = hs["workstation"]["vram"]
        gate_mib = int(round(float(vram["peak_ceiling_gb"]) * float(vram["gate_mib_per_gb"])))
        return gate_mib - int(vram["guard_margin_mib"])


_HOUSE = _load_house_standards()
ROG_VRAM_LIMIT_MIB: int = _compute_vram_guard_mib(_HOUSE)
UNDERFILL_RATIO = 0.65
DEFAULT_AUDIO_TARGET_LUFS: float = float(_HOUSE["loudness"]["integrated_lufs"])
DEFAULT_AUDIO_TRUE_PEAK_DBTP: float = float(_HOUSE["loudness"]["true_peak_max_dbtp"])
_SAFE_RIGHT_PX = int(_HOUSE["safe_zones_1080x1920"]["right"])
CAPTION_SAFE_CENTER_XY = (
    int(round(float(_HOUSE["framing"]["screen_center_1080x1920"]["target_cx_px"]))),
    int(round(float(_HOUSE["framing"]["screen_center_1080x1920"]["target_cy_px"]))),
)
CAPTION_SAFE_X_RANGE = (_SAFE_RIGHT_PX, 1080 - _SAFE_RIGHT_PX)
PROTOCOL_WHITELIST_FLAGS: tuple[str, ...] = ("-protocol_whitelist", "file,pipe")
BT709_FLAGS: tuple[str, ...] = (
    "-colorspace", "bt709",
    "-color_primaries", "bt709",
    "-color_trc", "bt709",
    "-color_range", "tv",
)
# Compatible with AutomatestHQ/shaft#8722 [IMG-COMP-SHF-E1] and #8723 [MEDIA-GUARD-SHF-E2].
GIF_LADDER: tuple[tuple[int, int, int], ...] = (
    (640, 15, 256),
    (540, 15, 192),
    (480, 12, 160),
    (420, 12, 128),
    (360, 10, 96),
    (320, 10, 64),
)
_SUPPORTED_BACKENDS = frozenset({"rog_cuda", "cloud_cpu"})
_SUPPORTED_CODECS: dict[str, frozenset[str]] = {
    "rog_cuda": frozenset({"h264", "hevc"}),
    "cloud_cpu": frozenset({"h264", "av1"}),
}
_DARWIN_SYSTEM_SYMLINKS = frozenset({"/tmp", "/var", "/etc"})


def _require_positive_finite(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite positive number, got {value!r}")
    fval = float(value)
    if not math.isfinite(fval) or fval <= 0.0:
        raise ValueError(f"{name} must be a finite positive number, got {value!r}")
    return fval


def _require_positive_int(value: Any, name: str, *, min_value: int = 1) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < min_value:
        raise ValueError(f"{name} must be an integer >= {min_value}, got {value!r}")
    return value


def _validate_safe_path_str(raw: str | os.PathLike[str], label: str) -> str:
    s = os.fspath(raw)
    if not isinstance(s, str):
        raise ValueError(f"{label} must be a string path")
    if not s or not s.strip():
        raise ValueError(f"{label} must not be empty")
    if any(ord(c) < 32 or ord(c) == 127 for c in s):
        raise ValueError(f"{label} contains disallowed control character")
    if s.startswith("-"):
        raise ValueError(f"{label} must not start with '-' (FFmpeg flag injection rejected)")
    s_lead = s.lstrip()
    if _URI_SCHEME_RE.match(s_lead) and not _WIN_DRIVE_RE.match(s_lead):
        raise ValueError(f"{label} must not contain a URI/protocol scheme (FFmpeg protocol injection rejected): {s!r}")
    return s


def _check_no_ancestor_symlinks(path: Path, label: str) -> None:
    raw_p = path if path.is_absolute() else Path(os.getcwd()) / path
    skip = _DARWIN_SYSTEM_SYMLINKS if sys.platform == "darwin" else frozenset()
    cur = Path(raw_p.anchor)
    for part in raw_p.parts[1:]:
        if part in ("", "."):
            continue
        cur = cur / part
        if str(cur) in skip:
            continue
        if os.path.islink(cur):
            raise ValueError(f"CWE-59 symlink rejected in {label}: {cur}")
        if part == "..":
            cur = Path(os.path.normpath(str(cur)))


def _same_file_inode(a: Path, b: Path) -> bool:
    try:
        sa = os.lstat(a)
        sb = os.lstat(b)
    except OSError:
        return False
    return (sa.st_dev, sa.st_ino) == (sb.st_dev, sb.st_ino)


def should_promote_sharper(encoded_bytes: int, cap_bytes: int) -> bool:
    """Return True when a UI/code/slide encode underfills cap_bytes (< 65%) for ladder promotion."""
    if isinstance(encoded_bytes, bool) or isinstance(cap_bytes, bool):
        return False
    if not isinstance(encoded_bytes, (int, float)) or not isinstance(cap_bytes, (int, float)):
        return False
    enc_f = float(encoded_bytes)
    cap_f = float(cap_bytes)
    if not math.isfinite(enc_f) or not math.isfinite(cap_f):
        return False
    if cap_f <= 0.0 or enc_f < 0.0:
        return False
    return (enc_f / cap_f) < UNDERFILL_RATIO


def _even(n: int) -> int:
    return max(2, int(n) & ~1)


def _check_regular_nofollow(path: Path) -> None:
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(str(path), flags)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise ValueError(f"CWE-59 symlink rejected: {path}") from exc
        if exc.errno == errno.ENOENT:
            return
        raise
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise ValueError(f"non-regular file rejected: {path}")
    finally:
        os.close(fd)


def _validate_pass_log_prefix(
    pass_log_prefix: str | os.PathLike[str],
    src: Path,
    dst: Path,
) -> str:
    raw = _validate_safe_path_str(pass_log_prefix, "pass_log_prefix")
    if raw.endswith(("/", os.sep)):
        raise ValueError(f"pass_log_prefix must be a file prefix, not a directory: {raw!r}")
    pref = Path(raw)
    if not pref.name or pref.name.startswith("-"):
        raise ValueError(f"pass_log_prefix basename must not start with '-': {pref.name!r}")
    _check_no_ancestor_symlinks(pref, "pass_log_prefix")
    _check_regular_nofollow(pref)
    pref_res = pref.resolve(strict=False)
    src_res = src.resolve(strict=False)
    dst_res = dst.resolve(strict=False)
    if pref_res in (src_res, dst_res) or _same_file_inode(pref, src) or _same_file_inode(pref, dst):
        raise ValueError("pass_log_prefix must not collide with src_path or dst_path")
    for sidecar_suffix in ("-0.log", "-0.log.mbtree", "-0.log.temp"):
        sc = Path(f"{raw}{sidecar_suffix}")
        _check_no_ancestor_symlinks(sc, "pass_log_prefix sidecar")
        _check_regular_nofollow(sc)
        sc_res = sc.resolve(strict=False)
        if sc_res in (src_res, dst_res) or _same_file_inode(sc, src) or _same_file_inode(sc, dst):
            raise ValueError("pass_log_prefix sidecar collides with src_path or dst_path")
    return raw


def validate_non_destructive_paths(
    src_path: str | os.PathLike[str],
    dst_path: str | os.PathLike[str],
    cap_mb: float,
    *,
    kind: str = "proxy",
) -> dict[str, Any]:
    if kind not in ("proxy", "gif"):
        raise ValueError(f"unsupported kind: {kind!r}")
    cap_mb_f = _require_positive_finite(cap_mb, "cap_mb")
    src_str = _validate_safe_path_str(src_path, "src_path")
    dst_str = _validate_safe_path_str(dst_path, "dst_path")
    src = Path(src_str)
    dst = Path(dst_str)
    _check_no_ancestor_symlinks(src, "source")
    _check_no_ancestor_symlinks(dst, "destination")
    if src.resolve(strict=False) == dst.resolve(strict=False) or _same_file_inode(src, dst):
        raise ValueError("refusing in-place overwrite of archival Studio Master")
    _check_regular_nofollow(src)
    _check_regular_nofollow(dst)
    cap_tag = f"{int(cap_mb_f) if cap_mb_f.is_integer() else cap_mb_f}mb"
    expected_suffix = f".shrunk.{cap_tag}.mp4" if kind == "proxy" else ".teaser.gif"
    if not dst.name.endswith(expected_suffix):
        raise ValueError(f"destination must end with {expected_suffix!r}, got {dst.name!r}")
    return {
        "ok": True,
        "src": src_str,
        "dst": dst_str,
        "expected_suffix": expected_suffix,
        "non_destructive": True,
    }


def build_proxy_ffmpeg_argv(
    src_path: str | os.PathLike[str],
    dst_path: str | os.PathLike[str],
    *,
    cap_mb: float,
    video_bps: int,
    width: int,
    height: int,
    fps: float,
    backend: str = "rog_cuda",
    codec: str = "h264",
    vram_budget_mib: int = ROG_VRAM_LIMIT_MIB,
    cpu_affinity_mask: str = "0x0F",
    strip_metadata: bool = True,
    pass_num: int | None = None,
    pass_log_prefix: str | None = None,
    protect_pixel_sprite: bool = False,
) -> dict[str, Any]:
    validated = validate_non_destructive_paths(src_path, dst_path, cap_mb, kind="proxy")
    src_str = validated["src"]
    dst_str = validated["dst"]
    video_bps_i = _require_positive_int(video_bps, "video_bps")
    width_i = _require_positive_int(width, "width", min_value=2)
    height_i = _require_positive_int(height, "height", min_value=2)
    fps_f = _require_positive_finite(fps, "fps")
    if backend not in _SUPPORTED_BACKENDS:
        raise ValueError(f"unsupported backend: {backend}")
    if codec not in _SUPPORTED_CODECS[backend]:
        raise ValueError(f"unsupported codec {codec!r} for backend {backend!r}")
    vram_i = _require_positive_int(vram_budget_mib, "vram_budget_mib")
    if vram_i > ROG_VRAM_LIMIT_MIB:
        raise ValueError(f"VRAM budget {vram_i} MiB exceeds ROG limit {ROG_VRAM_LIMIT_MIB} MiB")
    if pass_num is not None:
        if isinstance(pass_num, bool) or pass_num not in (1, 2):
            raise ValueError(f"unsupported pass_num: {pass_num!r}")
        if backend != "cloud_cpu":
            raise ValueError("pass_num is only supported for cloud_cpu backend")
        if codec == "av1":
            raise ValueError("2-pass libx264 flags unsupported for libsvtav1; omit pass_num for AV1")
    safe_pass_log: str | None = None
    if pass_num in (1, 2):
        if pass_log_prefix is None:
            raise ValueError("pass_log_prefix required for 2-pass cloud_cpu encode")
        safe_pass_log = _validate_pass_log_prefix(pass_log_prefix, Path(src_str), Path(dst_str))
    elif pass_log_prefix is not None:
        safe_pass_log = _validate_pass_log_prefix(pass_log_prefix, Path(src_str), Path(dst_str))
    w, h = _even(width_i), _even(height_i)
    maxrate_bps = int(math.floor(video_bps_i * 1.12))
    bufsize_bps = maxrate_bps * 2
    argv: list[str] = ["ffmpeg", "-hide_banner", "-nostdin", "-y"]
    argv += list(PROTOCOL_WHITELIST_FLAGS)
    if backend == "rog_cuda":
        argv += ["-hwaccel", "cuda", "-hwaccel_output_format", "cuda"]
    argv += ["-i", src_str, "-map", "0:v:0"]
    if backend == "rog_cuda":
        scale_filter = f"scale_cuda=w={w}:h={h}:interp_algo=lanczos:format=nv12:passthrough=0,setsar=1"
        vcodec = "hevc_nvenc" if codec == "hevc" else "h264_nvenc"
        aq_flags = (
            ["-temporal-aq", "1"]
            if codec == "hevc"
            else ["-spatial-aq", "0"]
        )
        argv += [
            "-vf", scale_filter,
            "-r", f"{fps_f:g}",
            "-c:v", vcodec,
            "-preset", "p5",
            "-tune", "hq",
            "-rc", "vbr",
            "-multipass", "fullres",
            "-rc-lookahead", "32",
            "-bf", "3",
            "-b_ref_mode", "middle",
            *aq_flags,
            "-b:v", str(video_bps_i),
            "-maxrate", str(maxrate_bps),
            "-bufsize", str(bufsize_bps),
        ]
    else:
        flags = "neighbor" if protect_pixel_sprite else "lanczos"
        scale_filter = f"scale={w}:{h}:flags={flags}"
        vcodec = "libsvtav1" if codec == "av1" else "libx264"
        argv += [
            "-vf", scale_filter,
            "-r", f"{fps_f:g}",
            "-c:v", vcodec,
        ]
        if vcodec == "libx264":
            argv += ["-pix_fmt", "yuv420p"]
        argv += [
            "-b:v", str(video_bps_i),
            "-maxrate", str(maxrate_bps),
            "-bufsize", str(bufsize_bps),
        ]
        if pass_num in (1, 2):
            assert safe_pass_log is not None
            argv += ["-pass", str(pass_num), "-passlogfile", safe_pass_log]
    if pass_num == 1:
        argv += ["-an", "-f", "null", os.devnull]
    else:
        argv += ["-map", "0:a:0?", "-c:a", "copy"]
        argv += list(BT709_FLAGS)
        if strip_metadata:
            argv += ["-map_metadata", "-1"]
        argv += ["-movflags", "+faststart", dst_str]
    return {
        "argv": argv,
        "shell": False,
        "backend": backend,
        "audio_stream_copy": pass_num != 1,
        "bt709_locked": pass_num != 1,
        "protocol_whitelist": "file,pipe",
        "underfill_ratio": UNDERFILL_RATIO,
        "metadata_stripped": bool(strip_metadata and pass_num != 1),
        "vram_budget_mib": vram_i if backend == "rog_cuda" else 0,
        "cpu_affinity_mask": cpu_affinity_mask,
        "caption_safe_center_xy": CAPTION_SAFE_CENTER_XY,
        "caption_safe_x_range": CAPTION_SAFE_X_RANGE,
        "auto_crop": False,
    }


def plan_size_capped_gif_stages(
    cap_bytes: int,
    duration_s: float,
    *,
    pixel_art: bool = False,
    safety_margin: float = 0.95,
) -> dict[str, Any]:
    cap_bytes_i = _require_positive_int(cap_bytes, "cap_bytes")
    duration_f = _require_positive_finite(duration_s, "duration_s")
    margin_f = _require_positive_finite(safety_margin, "safety_margin")
    if margin_f > 1.0:
        raise ValueError(f"safety_margin must be in (0, 1.0], got {safety_margin!r}")
    safe_cap = int(math.floor(cap_bytes_i * margin_f))
    bytes_per_sec = safe_cap / duration_f
    # Heuristic LZW budget per pixel-frame (pixel art compresses tighter with neighbor scaling)
    bpf = 0.045 if pixel_art else 0.085
    selected = GIF_LADDER[-1]
    for w, fps, max_colors in GIF_LADDER:
        h = _even(round(w * 9 / 16))
        est_bytes_per_sec = w * h * fps * bpf * (max_colors / 256.0)
        if est_bytes_per_sec <= bytes_per_sec:
            selected = (w, fps, max_colors)
            break
    w, fps, max_colors = selected
    return {
        "cap_bytes": cap_bytes_i,
        "safe_cap_bytes": safe_cap,
        "width": w,
        "fps": fps,
        "max_colors": max_colors,
        "scale_flags": "neighbor" if pixel_art else "lanczos",
        "dither": "none" if pixel_art else "sierra2_4a",
        "uses_external_gifski": False,
    }


def build_gif_ffmpeg_argv(
    src_path: str | os.PathLike[str],
    dst_path: str | os.PathLike[str],
    palette_path: str | os.PathLike[str],
    *,
    cap_mb: float,
    duration_s: float,
    pixel_art: bool = False,
) -> dict[str, Any]:
    validated = validate_non_destructive_paths(src_path, dst_path, cap_mb, kind="gif")
    src_str = validated["src"]
    dst_str = validated["dst"]
    pal_str = _validate_safe_path_str(palette_path, "palette_path")
    src = Path(src_str)
    dst = Path(dst_str)
    pal = Path(pal_str)
    if pal.suffix.lower() != ".png":
        raise ValueError(f"palette_path must end with '.png', got {pal.name!r}")
    _check_no_ancestor_symlinks(pal, "palette")
    _check_regular_nofollow(pal)
    pal_res = pal.resolve(strict=False)
    if (
        pal_res in (src.resolve(strict=False), dst.resolve(strict=False))
        or _same_file_inode(pal, src)
        or _same_file_inode(pal, dst)
    ):
        raise ValueError("palette_path must not collide with src_path or dst_path")
    cap_mb_f = _require_positive_finite(cap_mb, "cap_mb")
    plan = plan_size_capped_gif_stages(int(cap_mb_f * 1024 * 1024), duration_s, pixel_art=pixel_art)
    sf = plan["scale_flags"]
    w, fps, colors, dither = plan["width"], plan["fps"], plan["max_colors"], plan["dither"]
    base_vf = f"fps={fps},scale={w}:-2:flags={sf}"
    pass1 = [
        "ffmpeg", "-hide_banner", "-nostdin", "-y", *PROTOCOL_WHITELIST_FLAGS, "-i", src_str,
        "-vf", f"{base_vf},palettegen=stats_mode=diff:max_colors={colors}",
        pal_str,
    ]
    pass2 = [
        "ffmpeg", "-hide_banner", "-nostdin", "-y", *PROTOCOL_WHITELIST_FLAGS, "-i", src_str, "-i", pal_str,
        "-lavfi", f"{base_vf} [x]; [x][1:v] paletteuse=dither={dither}",
        "-loop", "0", dst_str,
    ]
    return {"plan": plan, "pass1_argv": pass1, "pass2_argv": pass2, "shell": False}
