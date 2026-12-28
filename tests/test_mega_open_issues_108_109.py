#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Comprehensive unit & regression suite for Issue #108 (W1-W4) and Issue #109."""
from __future__ import annotations

import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
import wave
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

REPO_ROOT = Path(__file__).resolve().parents[1]
VP_PY = sys.executable

for rel in (
    "shared/scripts",
    "shared/scripts/broll_fetch",
    "skills/video-qa-gate/scripts",
    "skills/video-matting-flicker-free/scripts",
    "skills/matte-temporal-smoothing/scripts",
    "skills/remotion-vertical-short/scripts",
    "skills/word-captions-arabic-english/scripts",
    "skills/subtitle-asr-draft/scripts",
    "skills/publish-gate/scripts",
):
    p = str(REPO_ROOT / rel)
    if p not in sys.path:
        sys.path.insert(0, p)


def _load(name: str, rel: str):
    spec = importlib.util.spec_from_file_location(name, REPO_ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(mod)
    return mod


workstation_preflight = _load("workstation_preflight", "shared/scripts/workstation_preflight.py")
pvi = _load("podcast_voice_isolator", "shared/scripts/podcast_voice_isolator.py")
caption_contrast = _load("caption_contrast", "skills/video-qa-gate/scripts/caption_contrast.py")
text_alignment = _load("text_alignment", "skills/video-qa-gate/scripts/text_alignment.py")
chunk_words = _load("chunk_words", "skills/word-captions-arabic-english/scripts/chunk_words.py")
lint_deviations = _load("lint_deviations", "skills/subtitle-asr-draft/scripts/lint_deviations.py")
export_sidecar_srt = _load("export_sidecar_srt", "skills/publish-gate/scripts/export_sidecar_srt.py")
broll_check = _load("broll_frame_check", "shared/scripts/broll_fetch/broll_frame_check.py")
alpha_ema = _load("alpha_temporal_ema", "skills/matte-temporal-smoothing/scripts/alpha_temporal_ema.py")
matte_flicker = _load("matte_flicker", "skills/video-matting-flicker-free/scripts/matte_flicker.py")
alpha_cleanup = _load("alpha_cleanup", "skills/video-matting-flicker-free/scripts/alpha_cleanup.py")
source_feas = _load("source_feasibility", "skills/video-qa-gate/scripts/source_feasibility.py")
split_headroom = _load("split_headroom", "skills/video-qa-gate/scripts/split_headroom.py")
input_limited = _load("input_limited", "skills/video-qa-gate/scripts/input_limited.py")
alpha_comp = _load("alpha_compositor", "skills/remotion-vertical-short/scripts/alpha_compositor.py")
sync_logos = _load("sync_official_logos", "shared/scripts/sync_official_logos.py")
lint_tpl = _load("lint_remotion_templates", "skills/remotion-vertical-short/scripts/lint_remotion_templates.py")


def _write_pcm16_wav(path: Path, samples: np.ndarray, sr: int = 48000) -> None:
    clipped = np.clip(samples, -1.0, 1.0)
    pcm = (clipped * 32767.0).astype("<i2")
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())


class TestW1WorkstationPreflightAndCliGuards(unittest.TestCase):
    """W1: Thermal/scheduler preflight & shared POSIX CLI path guard across sibling scripts."""

    def test_workstation_preflight_blocks_quiet_policy_without_override(self) -> None:
        mock = {
            "is_workstation_host": True,
            "throttle_thermal_policy": 2,
            "power_profile": "power-saver",
            "gpuwatch_service_active": True,
            "fans_during_jobs_active": False,
            "in_gpusched_job": False,
            "gpuwatch_doctor_ok": True,
            "gpusched_action": "run",
        }
        r = workstation_preflight.check_workstation_preflight(mock=mock, which=lambda _: None)
        self.assertFalse(r["ok"])
        self.assertTrue(any("quiet thermal policy" in e for e in r["errors"]), r["errors"])

    def test_workstation_preflight_allows_active_omg_fans_and_never_switches_power_saver(self) -> None:
        mock = {
            "is_workstation_host": True,
            "throttle_thermal_policy": 2,
            "power_profile": "power-saver",
            "gpuwatch_service_active": True,
            "fans_during_jobs_active": True,
            "in_gpusched_job": True,
            "gpuwatch_doctor_ok": True,
            "gpusched_action": "run",
        }
        r = workstation_preflight.check_workstation_preflight(mock=mock, which=lambda _: None)
        self.assertTrue(r["ok"], r)
        src = (REPO_ROOT / "shared/scripts/workstation_preflight.py").read_text(encoding="utf-8")
        self.assertNotIn("powerprofilesctl set performance", src)
        self.assertEqual(r["power_profile"], "power-saver")

    def test_workstation_preflight_non_workstation_or_mock_sysfs(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            sys_root = Path(td)
            p = sys_root / "sys/devices/platform/asus-nb-wmi/throttle_thermal_policy"
            p.parent.mkdir(parents=True)
            p.write_text("0\n", encoding="utf-8")
            dmi = sys_root / "sys/class/dmi/id/product_name"
            dmi.parent.mkdir(parents=True)
            dmi.write_text("Linux Laptop Workstation RTX3060\n", encoding="utf-8")
            r = workstation_preflight.check_workstation_preflight(
                sys_root=sys_root,
                mock={"gpuwatch_service_active": True, "gpuwatch_doctor_ok": True, "gpusched_action": "run", "fans_during_jobs_active": False, "power_profile": "balanced"},
                which=lambda _: None,
            )
            self.assertTrue(r["is_workstation_host"])
            self.assertEqual(r["throttle_thermal_policy"], 0)
            self.assertTrue(r["ok"], r)

    def test_cli_path_guards_exit_2_with_zero_stray_cwd_files(self) -> None:
        scripts = [
            "skills/loudness-mastering/scripts/loudnorm_master.sh",
            "skills/loudness-mastering/scripts/measure_loudness.sh",
            "skills/loudness-mastering/scripts/peak_windows.sh",
            "skills/remotion-vertical-short/scripts/render_short.sh",
            "skills/video-qa-gate/scripts/luma_scan.sh",
            "skills/voice-cleanup-loudness/scripts/voice_chain.sh",
            "skills/bgm-vocal-pocket-mix/scripts/bgm_vocal_pocket.sh",
            "skills/video-qa-gate/scripts/qa_gate.sh",
            "skills/workstation-fan-control/scripts/fanlog.sh",
        ]
        bad_args_by_script = {
            "fanlog.sh": ["--bogus"],
        }
        with tempfile.TemporaryDirectory() as td:
            cwd = Path(td)
            for rel in scripts:
                sp = REPO_ROOT / rel
                args = bad_args_by_script.get(sp.name, ["--bogus"])
                r = subprocess.run(["bash", str(sp), *args], cwd=cwd, capture_output=True, text=True)
                self.assertEqual(r.returncode, 2, f"{rel} with {args}: rc={r.returncode}, stderr={r.stderr}")
                self.assertEqual(list(cwd.iterdir()), [], f"{rel} created stray files: {list(cwd.iterdir())}")
                # Numeric negative tokens must also fail exit 2 unless accepted after --
                if sp.name not in ("fanlog.sh",):
                    r_num = subprocess.run(["bash", str(sp), "-5"], cwd=cwd, capture_output=True, text=True)
                    self.assertEqual(r_num.returncode, 2, f"{rel} with '-5': rc={r_num.returncode}")
                    self.assertEqual(list(cwd.iterdir()), [])

    def test_render_short_removes_mv_force(self) -> None:
        src = (REPO_ROOT / "skills/remotion-vertical-short/scripts/render_short.sh").read_text(encoding="utf-8")
        non_comment = "\n".join(line for line in src.splitlines() if not line.lstrip().startswith("#"))
        self.assertIsNone(re.search(r"\bmv\s+-f\b", non_comment))


class TestW2AudioCaptionsAndArabicLint(unittest.TestCase):
    """W2: Zero-lag audio, quiet-room floor, #111111 YUV420p contrast, Handjet descenders, orphans, deviations, SRT."""

    def test_align_output_to_reference_recovers_zero_ms_lag(self) -> None:
        sr = 48000
        rng = np.random.default_rng(12)
        t = np.arange(sr * 2, dtype=np.float32) / sr
        ref = 0.25 * np.sin(2.0 * np.pi * 240.0 * t) + 0.01 * rng.normal(size=len(t)).astype(np.float32)
        # Shift denoised signal later by 960 samples (20 ms)
        delay = 960
        delayed = np.concatenate([np.zeros(delay, dtype=np.float32), ref[:-delay]])
        with tempfile.TemporaryDirectory() as td:
            out_wav = Path(td) / "den.wav"
            _write_pcm16_wav(out_wav, delayed, sr=sr)
            lag = pvi.align_output_to_reference(ref, out_wav, sr=sr)
            self.assertEqual(lag, delay)
            # Re-measure residual lag -> must now be 0 samples (0 ms)
            aligned, _ = sf_read_mono(out_wav)
            res_lag = pvi.align_output_to_reference(ref, out_wav, sr=sr)
            self.assertLessEqual(abs(res_lag), 1)
            self.assertEqual(len(aligned), len(ref))

    def test_quiet_room_guard_caps_atten_and_wet_dry(self) -> None:
        src = (REPO_ROOT / "skills/voice-cleanup-loudness/scripts/voice_chain.sh").read_text(encoding="utf-8")
        self.assertIn("-65.0", src)
        self.assertIn("align_output_to_reference", src)
        self.assertIn("QUIET_ROOM", src)

    def test_h264_yuv420p_111111_plate_passes_caption_contrast(self) -> None:
        W, H = 360, 640
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            png = d / "plate.png"
            clean_png = d / "clean.png"
            im_bg = Image.new("RGB", (W, H), (36, 44, 68))
            im_bg.save(clean_png)
            im = im_bg.copy()
            dr = ImageDraw.Draw(im)
            # Draw plate with #111111 (17, 17, 17) and white text
            dr.rectangle([40, 420, 320, 520], fill=(17, 17, 17), outline=(250, 204, 21), width=2)
            dr.rectangle([70, 445, 290, 495], fill=(248, 250, 252))
            im.save(png)
            mp4 = d / "plate.mp4"
            clean_mp4 = d / "clean.mp4"
            for src_p, dst_p in ((png, mp4), (clean_png, clean_mp4)):
                subprocess.run(
                    [
                        "ffmpeg", "-v", "error", "-y", "-r", "30", "-i", str(src_p),
                        "-frames:v", "1", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-colorspace", "bt709", str(dst_p),
                    ],
                    check=True,
                )
            caps = d / "caps.json"
            caps.write_text(json.dumps([{"id": "c1", "x": 40, "y": 420, "w": 280, "h": 100, "t0": 0.0, "t1": 0.033}]))
            rc = caption_contrast.main([str(mp4), str(caps), "--clean", str(clean_mp4)])
            self.assertEqual(rc, 0)

    def test_handjet_two_and_three_component_arabic_descender_baseline(self) -> None:
        # Word mask with 3 components: base stem + two lower dots / descender below baseline
        m = np.zeros((44, 80), dtype=bool)
        # Main flat-bottomed horizontal baseline bar at rows 18..26
        m[10:26, 8:72] = True
        # Two lower dot components + tall descender tail reaching row 42
        m[32:37, 20:26] = True
        m[34:39, 34:40] = True
        m[12:43, 56:64] = True
        base = text_alignment.word_baseline(m)
        # Must sit near the glyph baseline (~26), NOT dragged down to 39/43 by dots/descender
        self.assertLessEqual(base, 28)
        self.assertGreaterEqual(base, 24)

    def test_arabic_chunker_prevents_dangling_preposition_orphans(self) -> None:
        words = [
            {"word": "اللي", "start": 0.0, "end": 0.2},
            {"word": "بيحصل", "start": 0.22, "end": 0.45},
            {"word": "على", "start": 0.47, "end": 0.65},
            {"word": "الشاشة", "start": 0.68, "end": 0.95},
            {"word": "من", "start": 0.97, "end": 1.15},
            {"word": "الأول", "start": 1.17, "end": 1.50},
            {"word": "في", "start": 1.52, "end": 1.70},
            {"word": "اللعبة", "start": 1.72, "end": 2.10},
        ]
        groups = chunk_words.build_word_groups(words, max_words=3, pause_ms=400.0)
        self.assertTrue(groups)
        for a, b in groups[:-1]:
            last_txt = words[b]["word"]
            next_gap = words[b + 1]["start"] - words[b]["end"]
            if next_gap < 0.4:
                self.assertFalse(chunk_words.is_no_orphan_boundary(last_txt), f"Orphan {last_txt} at boundary {a}..{b}")

    def test_lint_deviations_catches_imperative_hamza_and_adlib_stems(self) -> None:
        payload = {
            "deviations": [
                {"id": "d1", "spoken": "أكتب الكود ده هنا", "t0": 1.0, "t1": 2.5},
                {"id": "d2", "spoken": "فاكر لما عملنا فاكرها تاني", "t0": 3.0, "t1": 5.0},
            ]
        }
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "deviations.json"
            p.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            rc = lint_deviations.main([str(p), "--fail-on-lint"])
            self.assertEqual(rc, 1)
            clean_p = Path(td) / "clean.json"
            clean_p.write_text(json.dumps({"deviations": [{"id": "d0", "spoken": "اكتب الكود هنا"}]}, ensure_ascii=False), encoding="utf-8")
            self.assertEqual(lint_deviations.main([str(clean_p), "--fail-on-lint"]), 0)

    def test_export_sidecar_srt_splits_dense_cues_without_dropping_words(self) -> None:
        cues = [export_sidecar_srt.S.Cue(0.0, 6.0, "ده نص طويل جدا جدا عشان نجرب تقسيم السطور من غير مسح كلمة واحدة وكمان كلمات زيادة عشان يعدي الحد")]
        orig_words = cues[0].text.split()
        built = export_sidecar_srt.build(cues, lang="ar", fps=30.0)
        self.assertGreaterEqual(len(built), 2)
        out_words = [
            tok.lstrip("\u200f")
            for c in built
            for tok in c.text.replace("\n", " ").split()
        ]
        self.assertEqual(out_words, orig_words)
        for c in built:
            dur = c.end - c.start
            plain = export_sidecar_srt.S.strip_marks(c.text.replace("\n", " "))
            self.assertLessEqual(len(plain) / dur, 17.0)


class TestW3BrollMattingFeasibilitySvg(unittest.TestCase):
    """W3: HUD lower-mid detection, split luma floor, dual-gate EMA + ghosts, rim close, series cache, inlim, freeze/zoom, SVG."""

    def test_broll_lower_mid_hud_and_dark_split_luma_floor(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            rng = np.random.default_rng(5)
            # 1) Lower-mid HUD bar at 0.65 frame height
            hud_vid = d / "hud_mid.mkv"
            dark_vid = d / "dark_split.mkv"
            clean_vid = d / "clean_bright.mkv"
            for name, kind in ((hud_vid, "hud"), (dark_vid, "dark"), (clean_vid, "clean")):
                raw_frames = []
                for idx in range(3):
                    yy, xx = np.mgrid[0:360, 0:640]
                    if kind == "dark":
                        base = (22 + ((xx + idx * 5) % 10)).astype(np.uint8)
                        arr = np.stack([base, base, base], axis=-1)
                    else:
                        base = (70 + ((xx + idx * 35) % 110) + ((yy + idx * 20) % 45)).astype(np.uint8)
                        arr = np.stack([base, np.roll(base, 12, axis=1), rng.integers(60, 140, (360, 640), dtype=np.uint8)], axis=-1)
                    if kind == "hud":
                        # Crisp static lower-mid HUD bar (rows 215..245 ~ 0.60..0.68 H) inside center 9:16 crop
                        arr[215:245, 220:420] = (240, 240, 240)
                        arr[222:238, 226:390] = (200, 30, 30)
                    raw_frames.append(arr)
                subprocess.run(
                    ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", "640x360", "-r", "3", "-i", "-", "-c:v", "ffv1", str(name)],
                    input=b"".join(f.tobytes() for f in raw_frames),
                    check=True,
                )
            res_hud = broll_check.check_vertical_crop_hud(hud_vid, check_luma_floor=True)
            self.assertFalse(res_hud["ok"])
            self.assertTrue(any("HUD" in r for r in res_hud["reasons"]), res_hud)

            res_dark = broll_check.check_vertical_crop_hud(dark_vid, check_luma_floor=True)
            self.assertFalse(res_dark["ok"])
            self.assertTrue(any("mean_YAVG" in r or "contrast" in r for r in res_dark["reasons"]), res_dark)

            res_ok = broll_check.check_vertical_crop_hud(clean_vid, check_luma_floor=True)
            self.assertTrue(res_ok["ok"], res_ok)

    def test_dual_gate_ema_prevents_trailing_hair_ghost_measured_by_matte_flicker(self) -> None:
        h, w = 120, 120
        prev_y = np.full((h, w), 0.08, dtype=np.float32)  # dark studio wall
        cur_y = prev_y.copy()
        prev_a = np.zeros((h, w), dtype=np.float32)
        cur_a = np.zeros((h, w), dtype=np.float32)
        # Solid torso
        prev_a[30:110, 40:80] = 1.0
        cur_a[30:110, 40:80] = 1.0
        # Dark hair shifts right by 20 px on dark wall (low source luma delta, big alpha delta)
        prev_a[20:55, 25:45] = 0.92
        cur_a[20:55, 45:65] = 0.92
        prev_y[20:55, 25:45] = 0.10
        cur_y[20:55, 45:65] = 0.10

        motion = np.abs(cur_y - prev_y) * 255.0
        out_dual = alpha_ema.gated_ema_step(prev_a, cur_a, motion, k=0.65, thr=6.0)
        # Naive un-gated EMA would smear hair across 25:45 at alpha ~0.598
        out_naive = 0.65 * prev_a + 0.35 * cur_a

        m_dual = matte_flicker.measure(
            [prev_a, out_dual],
            [(prev_y * 255).astype(np.uint8), (cur_y * 255).astype(np.uint8)],
            (0.30, 0.25, 0.35, 0.35),
            matte_flicker.thresholds(),
        )
        m_naive = matte_flicker.measure(
            [prev_a, out_naive],
            [(prev_y * 255).astype(np.uint8), (cur_y * 255).astype(np.uint8)],
            (0.30, 0.25, 0.35, 0.35),
            matte_flicker.thresholds(),
        )
        self.assertEqual(m_dual["trailing_ghost_islands_max"], 0, m_dual)
        self.assertGreaterEqual(m_naive["trailing_ghost_islands_max"], 1, m_naive)
        self.assertLess(float(out_dual[30, 30]), 0.05)

    def test_alpha_cleanup_closes_angled_glasses_outer_rim_hole(self) -> None:
        a = np.zeros((160, 120), dtype=np.float32)
        # Solid head disk
        yy, xx = np.mgrid[0:160, 0:120]
        head = ((xx - 60) / 36.0) ** 2 + ((yy - 60) / 42.0) ** 2 <= 1.0
        a[head] = 1.0
        # Carve an angled glasses lens cutout (inside face) with partial-alpha rim gap (0.35 >= 0.25 thr_rim)
        lens = ((xx - 76) ** 2 + (yy - 56) ** 2) <= 10 ** 2
        a[lens] = 0.0
        a[45:68, 84:90] = 0.37
        cleaned = alpha_cleanup.fill_glasses_roi(a, (0.25, 0.15, 0.50, 0.45), 120, 160, 120 / 540.0, glasses_close_px=5.5)
        self.assertGreater(float(cleaned[56, 76]), 0.8)

    def test_source_feasibility_auto_persists_series_file(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            ser_in = d / "in.series.json"
            ser_in.write_text(json.dumps({"eye": [400.0] * 10, "top": [250.0] * 10, "cov": [0.95] * 10}))
            out_json = d / "sf.json"
            rc = source_feas.main(["series", "--series", str(ser_in), "--fps", "30", "--window-s", "0.2", "--out", str(out_json)])
            self.assertEqual(rc, 0)
            rep = json.loads(out_json.read_text())
            self.assertEqual(rep["schema"], source_feas.SCHEMA)
            self.assertIn("series", out_json.read_text())

    def test_split_headroom_inlim_parity(self) -> None:
        sf_rep = {
            "schema": source_feas.SCHEMA,
            "scope": "whole_take",
            "window_s": 4.0,
            "thresholds": {"head_min": 53.0},
            "checks": {
                "headroom": {
                    "feasible": False,
                    "best_window": {"hair_top_px": [12.0, 20.0]},
                }
            },
            "feedback": ["headroom too tight"],
        }
        gate_out = json.dumps({
            "source_cropped_frames": 0,
            "failures": [{"frame": 10, "why": "headroom 12px < 5% of the panel (53px)", "headroom_px": 12, "min_px": 53.0}],
        })
        inlim, why = input_limited.decide("split_headroom", sf_rep, None, gate_out)
        self.assertTrue(inlim, why)

    def test_alpha_compositor_freeze_and_split_unzoomed_parity(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            # 2 synthetic 1080x1920 grayscale frames saved as FFV1 MKV
            f0 = np.full((1920, 1080), 40, dtype=np.uint8)
            f0[200:500, 300:700] = 220
            f1 = f0.copy()
            f1[200:500, 300:700] = 90  # changed on frame 1 so freeze vs non-freeze differs!
            pdir = d / "src"
            pdir.mkdir()
            Image.fromarray(f0).save(pdir / "000.png")
            Image.fromarray(f1).save(pdir / "001.png")
            src_mkv = d / "alpha.mkv"
            subprocess.run(
                ["ffmpeg", "-v", "error", "-y", "-r", "30", "-i", str(pdir / "%03d.png"), "-c:v", "ffv1", "-pix_fmt", "gray", str(src_mkv)],
                check=True,
            )
            tl_bad = {
                "W": 1080, "H": 1920, "fps": 30, "total_frames": 3, "split_panel": {"top": 0, "bottom": 1060},
                "shots": [{
                    "layout": "split", "alpha": "alpha.mkv", "global_from_frame": 0, "global_to_frame": 3,
                    "trim_before_frame": 0, "zoom": [1.0, 1.0], "freeze_at_frame": 0,
                }],
            }
            out_mkv = d / "comp.mkv"
            with self.assertRaises(ValueError):
                alpha_comp.synthesize_alpha_video(tl_bad, d, out_mkv)

            tl = {
                "W": 1080, "H": 1920, "fps": 30, "total_frames": 2, "split_panel": {"top": 0, "bottom": 1060},
                "shots": [{
                    "layout": "split", "alpha": "alpha.mkv", "global_from_frame": 0, "global_to_frame": 2,
                    "trim_before_frame": 0, "zoom": [1.0, 1.0],
                }],
            }
            alpha_comp.synthesize_alpha_video(tl, d, out_mkv)
            frames = alpha_comp._read_video_gray_frames(out_mkv)
            self.assertEqual(len(frames), 2)
            # Live moving frames (no freeze): frame 0 matches f0, frame 1 matches f1, split bottom == 0
            self.assertTrue(np.array_equal(frames[0][:1060, :], f0[:1060, :]))
            self.assertTrue(np.array_equal(frames[1][:1060, :], f1[:1060, :]))
            for fr in frames:
                self.assertTrue(np.all(fr[1060:, :] == 0))

    def test_invert_dark_svg_to_light_handles_all_shape_primitives(self) -> None:
        svg = (
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100">'
            '<path d="M0 0h10" fill="#000"/>'
            '<polygon points="0,0 10,0 5,10" fill="black"/>'
            '<rect x="1" y="1" width="5" height="5" style="fill:rgb(0,0,0);stroke:#222"/>'
            '<circle cx="10" cy="10" r="4"/>'
            '<ellipse cx="20" cy="20" rx="4" ry="2" fill="#181717"/>'
            '<polyline points="0,0 5,5" fill="#111111"/>'
            '<path d="M20 20h10" fill="#38BDF8"/>'
            "</svg>"
        )
        inv = sync_logos.invert_dark_svg_to_light(svg)
        self.assertEqual(inv.count("#F8FAFC"), 7)
        self.assertIn('fill="#38BDF8"', inv)


class TestW4RemotionTemplatesAndPortability109(unittest.TestCase):
    """W4 Remotion templates/lint + #109 portability contracts."""

    def test_lint_remotion_templates_passes_repo_templates(self) -> None:
        self.assertEqual(lint_tpl.lint_templates(REPO_ROOT), [])
        self.assertEqual(lint_tpl.main([]), 0)

    def test_lint_storyboard_rejects_duplicate_moods_and_short_sfx(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            sb_p = d / "sb.json"
            sfx_dir = d / "sfx"
            sfx_dir.mkdir()
            _write_pcm16_wav(sfx_dir / "whoosh.wav", np.zeros(48000 * 4, dtype=np.float32), sr=48000)  # 4.0 s
            sb_p.write_text(json.dumps({
                "shots": [
                    {"from": 0, "to": 2, "layout": "broll", "pixel": "curious"},
                    {"from": 2, "to": 4, "layout": "broll", "pixel": "curious"},
                ],
                "sfx": [[1.0, "whoosh", 0.5]],
                "sfx_durations": {"whoosh": 1.0},
            }))
            errs = lint_tpl.lint_storyboard(sb_p, sfx_dir)
            self.assertEqual(len(errs), 2, errs)

    def test_109_portability_contracts_and_preflight(self) -> None:
        r = subprocess.run([VP_PY, str(REPO_ROOT / "shared/scripts/shift_left_preflight.py")], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse((REPO_ROOT / "skills/video-producer").exists())
        self.assertEqual(list((REPO_ROOT / "references/house").glob("pr20-*")), [])
        cfg = json.loads((REPO_ROOT / "shared/portable-export.json").read_text(encoding="utf-8"))
        self.assertLessEqual(cfg["max_files"], 90)
        self.assertLessEqual(cfg["per_bundle_max_files"], 80)


def sf_read_mono(path: Path) -> tuple[np.ndarray, int]:
    import soundfile as sf
    y, sr = sf.read(str(path), dtype="float32")
    return (y.mean(axis=1) if y.ndim > 1 else y), sr


if __name__ == "__main__":
    unittest.main()
