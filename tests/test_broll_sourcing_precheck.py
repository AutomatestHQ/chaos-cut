#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Tests for B-roll sourcing-time pre-check, zero center-crop, and rejected-candidate log (#197)."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
from PIL import Image, ImageDraw

REPO_ROOT = Path(__file__).resolve().parents[1]
BROLL_DIR = REPO_ROOT / "shared" / "scripts" / "broll_fetch"
if str(BROLL_DIR) not in sys.path:
    sys.path.insert(0, str(BROLL_DIR))

import broll_adapters as ba  # noqa: E402
import broll_api  # noqa: E402
import broll_conform as bc  # noqa: E402
import broll_frame_check as bfc  # noqa: E402

HAVE_FF = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))


def _make_moving_clip(
    path: Path,
    *,
    w: int = 1280,
    h: int = 720,
    fps: int = 24,
    dur_s: float = 1.5,
    base_rgb: tuple[int, int, int] = (90, 110, 130),
    subtitle_bar: bool = False,
    corner_logo: bool = False,
    scene_cut: bool = False,
    static: bool = False,
) -> Path:
    n_frames = max(4, int(round(fps * dur_s)))
    raw_frames: list[bytes] = []
    yy, xx = np.mgrid[0:h, 0:w]
    for i in range(n_frames):
        if static:
            arr = np.empty((h, w, 3), dtype=np.uint8)
            arr[:, :, 0] = base_rgb[0]
            arr[:, :, 1] = base_rgb[1]
            arr[:, :, 2] = base_rgb[2]
        elif scene_cut and i >= n_frames // 2:
            arr = np.full((h, w, 3), (230, 40, 40), dtype=np.uint8)
        else:
            # Smooth non-wrapping motion pattern (avoids periodic standing-wave horizontal stripes)
            shift = i * 19
            phase_x = (xx + shift) * 0.025
            phase_y = (yy + shift * 0.7) * 0.021
            r = (base_rgb[0] + 35.0 * np.sin(phase_x + phase_y * 0.5)).clip(0, 255).astype(np.uint8)
            g = (base_rgb[1] + 35.0 * np.cos(phase_y - phase_x * 0.4)).clip(0, 255).astype(np.uint8)
            b = (base_rgb[2] + 30.0 * np.sin((phase_x - phase_y) * 0.8)).clip(0, 255).astype(np.uint8)
            arr = np.stack([r, g, b], axis=-1)
        if subtitle_bar or corner_logo:
            im = Image.fromarray(arr, mode="RGB")
            d = ImageDraw.Draw(im)
            if subtitle_bar:
                # Persistent high-contrast horizontal subtitle/HUD band across bottom 22%
                y0 = int(h * 0.80)
                for row in range(y0, y0 + 64, 6):
                    d.rectangle([(int(w * 0.10), row), (int(w * 0.90), row + 2)], fill=(250, 250, 250))
            if corner_logo:
                for cx in range(w - int(w * 0.17), w - 12, 6):
                    for cy in range(12, int(h * 0.12), 6):
                        d.rectangle([(cx, cy), (cx + 2, cy + 2)], fill=(255, 255, 255))
            arr = np.asarray(im, dtype=np.uint8)
        raw_frames.append(arr.tobytes())
    subprocess.run(
        [
            "ffmpeg", "-nostdin", "-v", "error", "-y",
            "-threads", "2", "-f", "rawvideo", "-pix_fmt", "rgb24",
            "-s", f"{w}x{h}", "-r", str(fps), "-i", "-",
            "-threads", "2", "-c:v", "ffv1", "-level", "3", str(path),
        ],
        input=b"".join(raw_frames),
        check=True,
        timeout=60,
    )
    return path


class TestBrollZeroCenterCrop(unittest.TestCase):
    def test_conform_commands_emit_no_crop_filter_when_allow_cropping_false(self) -> None:
        cmd_def = bc.build_conform_cmd("in.mp4", "out.mp4", src_w=1280, src_h=720, allow_cpu_fallback=True, fps=30)
        vf_def = cmd_def[cmd_def.index("-vf") + 1]
        self.assertNotIn("crop=", vf_def)
        self.assertIn("force_original_aspect_ratio=decrease", vf_def)
        self.assertIn("lutyuv=", vf_def)
        self.assertNotIn("eq=", vf_def)

        cmd_split = bc.build_split_conform_cmd("in.mp4", "out.mp4", src_w=1920, src_h=1080, allow_cpu_fallback=True)
        vf_split = cmd_split[cmd_split.index("-vf") + 1]
        self.assertNotIn("crop=", vf_split)

        with self.assertRaises(ValueError):
            bc.build_split_conform_cmd("in.mp4", "out.mp4", src_w=1920, src_h=1080, crop_zoom=1.25, allow_cpu_fallback=True)

        # Thread sum stays <= 7 on all conform builders
        for cmd in (cmd_def, cmd_split):
            thr_sum = sum(
                int(cmd[i + 1])
                for i, tok in enumerate(cmd[:-1])
                if tok in ("-threads", "-filter_threads", "-filter_complex_threads") and cmd[i + 1].isdigit()
            )
            self.assertLessEqual(thr_sum, 7, f"thread budget exceeded ({thr_sum}): {cmd}")

    def test_find_clean_vertical_crop_refuses_when_allow_cropping_false(self) -> None:
        res = bfc.find_clean_vertical_crop("does_not_even_need_to_exist.mp4")
        self.assertFalse(res["ok"])
        self.assertIn("cropped_or_nonstandard_aspect", res["codes"])

    def test_skill_doc_documents_precheck_and_has_no_emdash_or_gpl_eq(self) -> None:
        skill = (REPO_ROOT / "skills/broll-fair-use-sourcing/SKILL.md").read_text(encoding="utf-8")
        self.assertIn("--precheck", skill)
        self.assertIn("rejected_candidates.json", skill)
        self.assertIn("max(val-16,0)", skill)
        self.assertIn("(house key broll.max_clip_s)", skill)
        self.assertNotIn("\u2014", skill)
        self.assertNotIn("eq=", skill)


@unittest.skipUnless(HAVE_FF, "ffmpeg and ffprobe required")
class TestBrollSourcingPrecheck(unittest.TestCase):
    def setUp(self) -> None:
        base = REPO_ROOT / ".chaos-engine-state" / "logs"
        base.mkdir(parents=True, exist_ok=True)
        self.tmp = Path(tempfile.mkdtemp(prefix="broll-precheck-test-", dir=base))

    def tearDown(self) -> None:
        if self.tmp.exists():
            shutil.rmtree(self.tmp)

    def test_clean_clip_passes_and_cli_json_works(self) -> None:
        good = _make_moving_clip(self.tmp / "good.mkv", w=1280, h=720, dur_s=1.2)
        res = broll_api.precheck_broll_candidate(good, duration_s=1.2, beat_duration_s=1.2)
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["codes"], [])

        proc = subprocess.run(
            [sys.executable, str(BROLL_DIR / "broll_frame_check.py"), str(good), "--precheck", "--duration", "1.2", "--json"],
            capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        data = json.loads(proc.stdout)
        self.assertTrue(data["ok"], data)

    def test_rejects_cropped_static_dark_subtitled_watermarked_cut_and_long_windows(self) -> None:
        rej_log = self.tmp / "rejected_candidates.json"

        cropped = _make_moving_clip(self.tmp / "cropped.mkv", w=900, h=800, dur_s=1.0)
        r_crop = bfc.precheck_broll_candidate(cropped, duration_s=1.0, rejected_log_path=rej_log)
        self.assertFalse(r_crop["ok"])
        self.assertIn("cropped_or_nonstandard_aspect", r_crop["codes"])

        static_c = _make_moving_clip(self.tmp / "static.mkv", w=1280, h=720, dur_s=1.0, static=True)
        r_stat = bfc.precheck_broll_candidate(static_c, duration_s=1.0, rejected_log_path=rej_log)
        self.assertFalse(r_stat["ok"])
        self.assertIn("static_or_frozen", r_stat["codes"])

        dark_c = _make_moving_clip(self.tmp / "dark.mkv", w=1280, h=720, dur_s=1.0, base_rgb=(10, 10, 10), static=True)
        r_dark = bfc.precheck_broll_candidate(dark_c, duration_s=1.0, rejected_log_path=rej_log)
        self.assertFalse(r_dark["ok"])
        self.assertIn("luma_below_floor", r_dark["codes"])
        luma_meta = r_dark["checks"]["luma"]
        self.assertIn("lutyuv=", luma_meta["recommended_luma_lift_filter"])
        self.assertIn("max(val-16,0)", luma_meta["recommended_luma_lift_filter"])
        self.assertNotIn("eq=", luma_meta["recommended_luma_lift_filter"])

        sub_c = _make_moving_clip(self.tmp / "subtitled.mkv", w=1280, h=720, dur_s=1.0, subtitle_bar=True)
        r_sub = bfc.precheck_broll_candidate(sub_c, duration_s=1.0, rejected_log_path=rej_log)
        self.assertFalse(r_sub["ok"])
        self.assertIn("hud_or_subtitle_bar", r_sub["codes"])

        wm_c = _make_moving_clip(self.tmp / "watermark.mkv", w=1280, h=720, dur_s=1.0, corner_logo=True)
        r_wm = bfc.precheck_broll_candidate(wm_c, duration_s=1.0, rejected_log_path=rej_log)
        self.assertFalse(r_wm["ok"])
        self.assertIn("watermark_corner", r_wm["codes"])

        cut_c = _make_moving_clip(self.tmp / "cut.mkv", w=1280, h=720, dur_s=1.0, scene_cut=True)
        r_cut = bfc.precheck_broll_candidate(cut_c, duration_s=1.0, rejected_log_path=rej_log)
        self.assertFalse(r_cut["ok"])
        self.assertIn("internal_scene_cut", r_cut["codes"])

        # > 3.0 s window and beat mismatch
        r_long = bfc.precheck_broll_candidate(cut_c, duration_s=3.5, beat_duration_s=2.0, rejected_log_path=rej_log)
        self.assertFalse(r_long["ok"])
        self.assertIn("window_too_long", r_long["codes"])

        r_beat = bfc.check_window_length(2.0, beat_duration_s=3.5)
        self.assertFalse(r_beat["ok"])
        self.assertIn("beat_too_long", r_beat["codes"])

        r_short = bfc.check_window_length(1.5, beat_duration_s=2.5)
        self.assertFalse(r_short["ok"])
        self.assertIn("window_shorter_than_beat", r_short["codes"])

        # Rejected-candidates JSON persisted all rejected entries with named codes (deduplicated)
        rows = bfc.load_rejected_candidates(rej_log)
        self.assertGreaterEqual(len(rows), 7)
        logged_codes = {c for r in rows for c in r["codes"]}
        for expected in (
            "cropped_or_nonstandard_aspect",
            "static_or_frozen",
            "luma_below_floor",
            "hud_or_subtitle_bar",
            "watermark_corner",
            "internal_scene_cut",
            "window_too_long",
        ):
            self.assertIn(expected, logged_codes)

    def test_fetch_persists_rejections_and_skips_in_next_round(self) -> None:
        out_dir = self.tmp / "proj"
        rej_log = out_dir / "rejected_candidates.json"
        bad_url = "https://www.pexels.com/video/bad-1/"
        good_url = "https://www.pexels.com/video/good-2/"
        good_clip = _make_moving_clip(self.tmp / "good_src.mkv", w=1280, h=720, dur_s=1.2)
        downloaded_urls: list[str] = []

        def fake_json(_url: str, **_kw) -> dict:
            return {
                "videos": [
                    {
                        "url": bad_url,
                        "duration": 5,
                        "width": 720,
                        "height": 1280,
                        "user": {"name": "BadUser"},
                        "video_files": [{"link": "https://cdn.example/bad.mp4", "width": 720, "height": 1280}],
                    },
                    {
                        "url": good_url,
                        "duration": 5,
                        "width": 1280,
                        "height": 720,
                        "user": {"name": "GoodUser"},
                        "video_files": [{"link": "https://cdn.example/good.mp4", "width": 1280, "height": 720}],
                    },
                ]
            }

        def fake_dl(url: str, dest: Path, **_kw) -> Path:
            downloaded_urls.append(url)
            shutil.copyfile(good_clip, dest)
            return dest

        with mock.patch.dict(os.environ, {"PEXELS_API_KEY": "test-key"}, clear=False):
            res = ba.fetch(
                "gameplay loop",
                out_dir=out_dir,
                duration_s=1.0,
                adapters=["pexels"],
                http_get_json=fake_json,
                http_download=fake_dl,
                allow_cpu_fallback=True,
                rejected_log_path=rej_log,
            )
        self.assertEqual(res.adapter, "pexels")
        self.assertEqual(res.licence_row["source_url"], good_url)
        # Portrait/cropped candidate was rejected BEFORE download
        self.assertEqual(downloaded_urls, ["https://cdn.example/good.mp4"])
        rows = bfc.load_rejected_candidates(rej_log)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["source_url"], bad_url)
        self.assertIn("cropped_or_nonstandard_aspect", rows[0]["codes"])

        # Pre-reject good_url in log and confirm subsequent round never re-picks or re-downloads it
        bfc.record_rejected_candidate(rej_log, {
            "source_url": good_url, "adapter": "pexels", "src_in": 0.0, "duration_s": 1.0,
            "codes": ["internal_scene_cut"], "reasons": ["internal_scene_cut: manual block"],
        })
        downloaded_urls.clear()
        with mock.patch.dict(os.environ, {"PEXELS_API_KEY": "test-key"}, clear=False):
            with self.assertRaises(RuntimeError):
                ba.fetch(
                    "gameplay loop",
                    out_dir=out_dir,
                    duration_s=1.0,
                    adapters=["pexels"],
                    http_get_json=fake_json,
                    http_download=fake_dl,
                    allow_cpu_fallback=True,
                    rejected_log_path=rej_log,
                )
        self.assertEqual(downloaded_urls, [])

        # Overlong > 3.0 s window fails immediately before any adapter HTTP call
        with self.assertRaises(ValueError):
            ba.fetch(
                "too long",
                out_dir=out_dir,
                duration_s=3.5,
                adapters=["pexels"],
                http_get_json=lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("must not call network")),
                http_download=fake_dl,
                rejected_log_path=rej_log,
            )


if __name__ == "__main__":
    unittest.main()
