#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Self-contained synthetic 3-second offline studio plate generator & Thumbnail v5.0 safe-grid renderer.

Zero copyrighted media, zero external downloads, zero hardcoded house literals.
Reads all delivery, loudness, safe-zone, and caption contracts from shared/house-standards.json.
"""
from __future__ import annotations

import json
import math
import subprocess
import sys
from pathlib import Path
from typing import Any

import numpy as np
import soundfile as sf
from PIL import Image, ImageDraw, ImageFont

REPO_ROOT = Path(__file__).resolve().parents[2]
SHARED_SCRIPTS = REPO_ROOT / "shared" / "scripts"
if str(SHARED_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SHARED_SCRIPTS))

import house_standards  # noqa: E402
import universal_safegrid_thumbnail_engine as thumb_engine  # noqa: E402

# Caliber v2.1 Obsidian-First palette (zero legacy #005596 or 33-hex blocklist colors)
CALIBER_CANVAS_HEX = "#0F172A"
CALIBER_SURFACE_HEX = "#162033"
CALIBER_BORDER_HEX = "#64748B"  # WCAG 2.2 SC 1.4.11 >= 3:1 non-text contrast on #0F172A
CALIBER_TEXT_HEX = "#FFFFFF"
CALIBER_ACCENT_HEX = "#4ADE32"


def _hex_to_rgb(hex_color: str) -> tuple[int, int, int]:
    cleaned = hex_color.lstrip("#")
    return (int(cleaned[0:2], 16), int(cleaned[2:4], 16), int(cleaned[4:6], 16))


def _relative_luminance(hex_color: str) -> float:
    def _lin(channel_8bit: int) -> float:
        s = channel_8bit / 255.0
        return s / 12.92 if s <= 0.03928 else ((s + 0.055) / 1.055) ** 2.4

    r, g, b = _hex_to_rgb(hex_color)
    return 0.2126 * _lin(r) + 0.7152 * _lin(g) + 0.0722 * _lin(b)


def wcag_contrast_ratio(hex_fg: str, hex_bg: str) -> float:
    l1 = _relative_luminance(hex_fg)
    l2 = _relative_luminance(hex_bg)
    hi, lo = max(l1, l2), min(l1, l2)
    return (hi + 0.05) / (lo + 0.05)


def _synthesize_speech_plate_wav(wav_path: Path, duration_s: float = 3.0) -> dict[str, Any]:
    """Synthesize a clean 3-second stereo speech-envelope WAV with a real trimmable middle pause."""
    sr = int(house_standards.get("qa_thresholds.audio_sample_rate_hz"))
    n_samples = int(round(duration_s * sr))
    t = np.arange(n_samples, dtype=np.float64) / float(sr)

    # Deterministic low-level synthetic room tone (~ -42 dBFS) so pause_holes never sees digital zero
    rng = np.random.default_rng(1492026)
    noise = rng.standard_normal(n_samples)
    # Mild 3-tap low-pass smoothing to mimic warm studio room tone
    room = np.convolve(noise, np.array([0.25, 0.5, 0.25]), mode="same")
    room = room / (np.sqrt(np.mean(room**2)) + 1e-12) * (10.0 ** (-42.0 / 20.0))

    signal = room.copy()
    speech_windows = (
        (0.12, 0.84, 220.0),
        (1.66, 2.86, 260.0),
    )
    fade_n = max(1, int(round(0.015 * sr)))
    for start_s, end_s, f0 in speech_windows:
        i0 = max(0, int(round(start_s * sr)))
        i1 = min(n_samples, int(round(end_s * sr)))
        if i1 <= i0:
            continue
        seg_t = t[i0:i1] - start_s
        # Natural syllable-like amplitude envelope over harmonic voice-band carriers
        mod = 0.72 + 0.28 * np.sin(2.0 * math.pi * 4.5 * seg_t)
        tone = (
            0.55 * np.sin(2.0 * math.pi * f0 * seg_t)
            + 0.30 * np.sin(2.0 * math.pi * (2.0 * f0) * seg_t)
            + 0.15 * np.sin(2.0 * math.pi * (3.0 * f0) * seg_t)
        )
        env = np.ones(i1 - i0, dtype=np.float64)
        fn = min(fade_n, (i1 - i0) // 2)
        if fn > 0:
            ramp = 0.5 * (1.0 - np.cos(np.linspace(0.0, math.pi, fn)))
            env[:fn] = ramp
            env[-fn:] = ramp[::-1]
        # Peak ~ -8 dBFS (safe margin below ingest.audio.peak_warn_dbfs)
        signal[i0:i1] += 0.36 * mod * env * tone

    stereo = np.stack([signal, signal], axis=1).astype(np.float32)
    wav_path.parent.mkdir(parents=True, exist_ok=True)
    sf.write(str(wav_path), stereo, sr, subtype="PCM_24")
    return {"sample_rate": sr, "duration_s": duration_s, "speech_windows": speech_windows}


def generate_synthetic_plate(work_dir: Path, duration_s: float = 3.0) -> dict[str, Any]:
    """Generate a self-contained 3s 1080x1920 30fps BT.709 MP4 + 48kHz WAV + bilingual words JSON."""
    work_dir = Path(work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)

    width = int(house_standards.get("delivery.short_width"))
    height = int(house_standards.get("delivery.short_height"))
    fps = int(house_standards.get("delivery.short_fps"))
    sr = int(house_standards.get("qa_thresholds.audio_sample_rate_hz"))
    min_stereo_lossy_bps = int(house_standards.get("ingest.audio.lossy_bitrate_warn_bps")) * 2
    raw_audio_bitrate = str(max(min_stereo_lossy_bps + 64_000, 256_000))
    warn_vbr = int(house_standards.get("ingest.video.bitrate_warn_bps_1080x1920_30"))
    target_vbr = max(warn_vbr + 600_000, 8_600_000)

    raw_wav = work_dir / "raw_voice.wav"
    raw_mp4 = work_dir / "raw_take.mp4"
    words_src = work_dir / "words.source.json"

    _synthesize_speech_plate_wav(raw_wav, duration_s=duration_s)

    # Smooth non-strobing synthetic motion pattern (zero black, zero freeze, zero flash violations)
    # Encoded as 1080x1920 CFR 30fps BT.709 yuv420p at bitrate above ingest.video.bitrate_warn_bps_1080x1920_30
    v_filter = f"testsrc2=size={width}x{height}:rate={fps}:duration={duration_s:.3f}"
    cmd = [
        "ffmpeg",
        "-nostdin",
        "-v",
        "error",
        "-y",
        "-f",
        "lavfi",
        "-i",
        v_filter,
        "-i",
        str(raw_wav),
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-pix_fmt",
        "yuv420p",
        "-r",
        str(fps),
        "-b:v",
        str(target_vbr),
        "-minrate",
        str(target_vbr),
        "-maxrate",
        str(target_vbr),
        "-bufsize",
        str(target_vbr),
        "-x264-params",
        f"nal-hrd=cbr:filler=1:vbv-maxrate={target_vbr // 1000}:vbv-bufsize={target_vbr // 1000}:colorprim=bt709:transfer=bt709:colormatrix=bt709",
        "-color_range",
        "tv",
        "-colorspace",
        "bt709",
        "-color_primaries",
        "bt709",
        "-color_trc",
        "bt709",
        "-c:a",
        "aac",
        "-b:a",
        raw_audio_bitrate,
        "-ar",
        str(sr),
        "-movflags",
        "+faststart",
        "-shortest",
        str(raw_mp4),
    ]
    subprocess.run(cmd, check=True, timeout=60)

    # Bilingual Arabic + inline English words aligned to the two speech bursts (with an Arabic
    # preposition 'في' at index 2 — the exact max_words=3 chunk boundary — to exercise
    # chunk_words.py orphan-prevention repair, while staying below max_chars_per_s after trim).
    words = [
        {"word": "أهلاً", "start": 0.14, "end": 0.36, "probability": 0.99},
        {"word": "بكم", "start": 0.38, "end": 0.56, "probability": 0.98},
        {"word": "في", "start": 0.58, "end": 0.80, "probability": 0.97},
        {"word": "كاليبر", "start": 1.68, "end": 2.06, "probability": 0.98},
        {"word": "Lab", "start": 2.08, "end": 2.38, "probability": 0.99},
        {"word": "هنا.", "start": 2.40, "end": 2.84, "probability": 0.97},
    ]
    words_src.write_text(
        json.dumps({"language": "ar", "duration_s": duration_s, "words": words}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return {
        "raw_mp4": raw_mp4,
        "raw_wav": raw_wav,
        "words_source": words_src,
        "width": width,
        "height": height,
        "fps": fps,
        "duration_s": duration_s,
    }


def generate_hot_true_peak_mp4(out_mp4: Path, duration_s: float = 2.0) -> Path:
    """Generate a real 1080x1920 30fps MP4 whose audio exceeds loudness.true_peak_max_dbtp (~0 dBTP)."""
    width = int(house_standards.get("delivery.short_width"))
    height = int(house_standards.get("delivery.short_height"))
    fps = int(house_standards.get("delivery.short_fps"))
    sr = int(house_standards.get("qa_thresholds.audio_sample_rate_hz"))
    audio_bitrate = str(house_standards.get("encode.final.audio")).split()[1]
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        "ffmpeg",
        "-nostdin",
        "-v",
        "error",
        "-y",
        "-f",
        "lavfi",
        "-i",
        f"color=c=0x0F172A:s={width}x{height}:r={fps}:d={duration_s:.3f}",
        "-f",
        "lavfi",
        "-i",
        f"aevalsrc=0.96*sin(2*PI*440*t)|0.96*sin(2*PI*440*t):s={sr}:d={duration_s:.3f}",
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-pix_fmt",
        "yuv420p",
        "-color_range",
        "tv",
        "-colorspace",
        "bt709",
        "-color_primaries",
        "bt709",
        "-color_trc",
        "bt709",
        "-c:a",
        "aac",
        "-b:a",
        audio_bitrate,
        "-ar",
        str(sr),
        "-movflags",
        "+faststart",
        "-shortest",
        str(out_mp4),
    ]
    subprocess.run(cmd, check=True, timeout=60)
    return out_mp4


def shorts_tiktok_occlusion_zones() -> dict[str, thumb_engine.Rect]:
    """Return YouTube Shorts / TikTok UI occlusion zones from house safe_zones_1080x1920."""
    w = int(house_standards.get("delivery.short_width"))
    h = int(house_standards.get("delivery.short_height"))
    sz = house_standards.get("safe_zones_1080x1920")
    top = int(sz["top"])
    bottom = int(sz["bottom"])
    right = int(sz["right"])
    left = int(sz["left"])
    zones: dict[str, thumb_engine.Rect] = {
        "shorts_tiktok_top_bar": thumb_engine.Rect(0, 0, w, top),
        "shorts_tiktok_bottom_chrome": thumb_engine.Rect(0, h - bottom, w, h),
        "shorts_tiktok_right_rail": thumb_engine.Rect(w - right, 0, w, h),
    }
    if left > 0:
        zones["shorts_tiktok_left_margin"] = thumb_engine.Rect(0, 0, left, h)
    return zones


def render_thumbnail_v5_png(spec: dict[str, Any], out_png: Path) -> dict[str, Any]:
    """Render a real 1080x1920 Caliber v2.1 Thumbnail v5.0 safe-grid PNG using repo IBM Plex / Caliber Duo fonts."""
    geom = spec["geometry"]
    width = int(geom["width"])
    height = int(geom["height"])
    rects = geom["rects"]
    min_cap_px = int(house_standards.get("captions.min_px_1080"))

    img = Image.new("RGB", (width, height), _hex_to_rgb(CALIBER_CANVAS_HEX))
    draw = ImageDraw.Draw(img)

    primary_font_path = Path(spec["fonts"]["primary"])
    display_font_path = Path(spec["fonts"]["displayFallback"])
    hook_font_px = min_cap_px
    logo_font_px = min_cap_px
    bug_font_px = max(24, min_cap_px // 2)
    font_pill = ImageFont.truetype(str(primary_font_path), hook_font_px)
    font_bug = ImageFont.truetype(str(display_font_path), bug_font_px)
    font_logo = ImageFont.truetype(str(display_font_path), logo_font_px)

    text_fits: dict[str, bool] = {}

    def _draw_box(
        elem_name: str,
        rect_dict: dict[str, int],
        label: str,
        font: ImageFont.FreeTypeFont,
        accent_dot: bool = False,
    ) -> None:
        x0, y0, x1, y1 = int(rect_dict["x0"]), int(rect_dict["y0"]), int(rect_dict["x1"]), int(rect_dict["y1"])
        draw.rounded_rectangle(
            [x0, y0, x1, y1],
            radius=16,
            fill=_hex_to_rgb(CALIBER_SURFACE_HEX),
            outline=_hex_to_rgb(CALIBER_BORDER_HEX),
            width=3,
        )
        pad_left = 12
        pad_right = 12
        if accent_dot:
            draw.ellipse([x0 + 18, (y0 + y1) // 2 - 8, x0 + 34, (y0 + y1) // 2 + 8], fill=_hex_to_rgb(CALIBER_ACCENT_HEX))
            pad_left = 44
        bbox = draw.textbbox((0, 0), label, font=font)
        tw = bbox[2] - bbox[0]
        th = bbox[3] - bbox[1]
        avail_w = max(0, (x1 - x0) - pad_left - pad_right)
        avail_h = max(0, (y1 - y0) - 8)
        text_fits[elem_name] = (tw <= avail_w) and (th <= avail_h)
        tx = x0 + pad_left + max(0, (avail_w - tw) // 2) - bbox[0]
        ty = y0 + 4 + max(0, (avail_h - th) // 2) - bbox[1]
        draw.text((tx, ty), label, font=font, fill=_hex_to_rgb(CALIBER_TEXT_HEX))

    _draw_box("brandCornerBug", rects["brandCornerBug"], str(spec.get("brandName") or "DEMO")[:10], font_bug, accent_dot=True)
    _draw_box("topicLogo", rects["topicLogo"], str((spec.get("logoFirewall") or {}).get("display_label") or "DEMO"), font_logo)
    _draw_box("hookPill", rects["hookPill"], str(spec.get("hookText") or "DEMO HOOK"), font_pill)

    out_png.parent.mkdir(parents=True, exist_ok=True)
    img.save(str(out_png), format="PNG")
    return {
        "png_path": out_png,
        "hook_pill_font_px": hook_font_px,
        "topic_logo_font_px": logo_font_px,
        "brand_bug_font_px": bug_font_px,
        "text_fits": text_fits,
    }


def verify_thumbnail_v5_shorts_tiktok_contract(
    spec: dict[str, Any],
    png_path: Path | None = None,
    *,
    render_meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Verify Thumbnail v5.0 safe-grid, YouTube Shorts/TikTok UI occlusion guards, and typography legibility."""
    errors: list[str] = []
    ev = thumb_engine.evaluate_thumbnail_safegrid(spec)
    if not ev.passed:
        errors.extend(ev.errors)

    geom = spec.get("geometry") or {}
    rects_raw = geom.get("rects") or {}
    occlusion_zones = shorts_tiktok_occlusion_zones()
    for elem_name in ("brandCornerBug", "topicLogo", "hookPill"):
        r_dict = rects_raw.get(elem_name)
        if not isinstance(r_dict, dict):
            errors.append(f"shorts_tiktok_occlusion.{elem_name}: missing rect")
            continue
        elem_rect = thumb_engine.Rect(int(r_dict["x0"]), int(r_dict["y0"]), int(r_dict["x1"]), int(r_dict["y1"]))
        for z_name, z_rect in occlusion_zones.items():
            if elem_rect.intersects(z_rect):
                errors.append(
                    f"shorts_tiktok_occlusion.{elem_name}.vs.{z_name}: "
                    f"elem={elem_rect.to_dict()} overlaps {z_name}={z_rect.to_dict()}"
                )

    # Caliber v2.1 typography legibility & contrast contracts
    min_cap_px = int(house_standards.get("captions.min_px_1080"))
    min_contrast = float(house_standards.get("captions.min_contrast_ratio"))
    pill = rects_raw.get("hookPill") or {}
    pill_h = int(pill.get("y1", 0)) - int(pill.get("y0", 0))
    if pill_h < min_cap_px:
        errors.append(f"typography.hook_pill_height: {pill_h} < {min_cap_px} (house captions.min_px_1080)")
    if render_meta is not None:
        hook_font_px = int(render_meta.get("hook_pill_font_px", 0))
        if hook_font_px < min_cap_px:
            errors.append(f"typography.hook_pill_font_px: {hook_font_px} < {min_cap_px} (house captions.min_px_1080)")
        fits_map = render_meta.get("text_fits") or {}
        for elem_name in ("brandCornerBug", "topicLogo", "hookPill"):
            if fits_map.get(elem_name) is not True:
                errors.append(f"typography.text_overflow.{elem_name}: rendered text bbox exceeds box bounds")
    text_contrast = wcag_contrast_ratio(CALIBER_TEXT_HEX, CALIBER_SURFACE_HEX)
    border_contrast = wcag_contrast_ratio(CALIBER_BORDER_HEX, CALIBER_CANVAS_HEX)
    if text_contrast < max(4.5, min_contrast):
        errors.append(f"typography.wcag_aa_text_contrast: {text_contrast:.2f} < 4.5")
    if border_contrast < 3.0:
        errors.append(f"typography.wcag_sc1411_border_contrast: {border_contrast:.2f} < 3.0")

    pixel_metrics: dict[str, Any] = {}
    if png_path is not None:
        if not png_path.is_file():
            errors.append(f"thumbnail.png_missing: {png_path}")
        else:
            with Image.open(png_path) as im:
                rgb = im.convert("RGB")
                arr = np.asarray(rgb)
            expected_w = int(geom.get("width", 0))
            expected_h = int(geom.get("height", 0))
            if (rgb.width, rgb.height) != (expected_w, expected_h):
                errors.append(f"thumbnail.png_size: {rgb.width}x{rgb.height} != {expected_w}x{expected_h}")
            else:
                canvas_rgb = np.array(_hex_to_rgb(CALIBER_CANVAS_HEX), dtype=np.uint8)
                all_pixel_zones = dict(occlusion_zones)
                for ex_name, ex_d in (geom.get("exclusions") or {}).items():
                    if isinstance(ex_d, dict):
                        all_pixel_zones[str(ex_name)] = thumb_engine.Rect(
                            int(ex_d["x0"]), int(ex_d["y0"]), int(ex_d["x1"]), int(ex_d["y1"])
                        )
                for z_name, z_rect in all_pixel_zones.items():
                    x0 = max(0, min(expected_w, z_rect.x0))
                    y0 = max(0, min(expected_h, z_rect.y0))
                    x1 = max(0, min(expected_w, z_rect.x1))
                    y1 = max(0, min(expected_h, z_rect.y1))
                    region = arr[y0:y1, x0:x1]
                    bleed_px = int(np.count_nonzero(np.any(region != canvas_rgb, axis=-1)))
                    pixel_metrics[f"{z_name}_bleed_px"] = bleed_px
                    if bleed_px > 0:
                        errors.append(f"thumbnail.pixel_occlusion.{z_name}: {bleed_px} non-canvas pixels inside UI occlusion zone")
                if isinstance(pill, dict) and pill_h > 0:
                    px0, py0, px1, py1 = int(pill["x0"]), int(pill["y0"]), int(pill["x1"]), int(pill["y1"])
                    pill_region = arr[py0:py1, px0:px1]
                    bright_ink = int(np.count_nonzero(np.mean(pill_region, axis=-1) > 180.0))
                    pixel_metrics["hook_pill_ink_px"] = bright_ink
                    if bright_ink < 100:
                        errors.append(f"thumbnail.hook_pill_legible_ink: only {bright_ink} bright text pixels rendered")

    return {
        "passed": len(errors) == 0,
        "errors": errors,
        "text_contrast_ratio": round(text_contrast, 2),
        "border_contrast_ratio": round(border_contrast, 2),
        "pixel_metrics": pixel_metrics,
    }
