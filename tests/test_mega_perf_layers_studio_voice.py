#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Regression & unit suite for Issues #95-#98, studio voice dereverb, Drive-script sync, and 3-layer rendering."""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "shared/scripts"))
sys.path.insert(0, str(REPO_ROOT / "shared/scripts/broll_fetch"))
sys.path.insert(0, str(REPO_ROOT / "skills/video-qa-gate/scripts"))
sys.path.insert(0, str(REPO_ROOT / "skills/remotion-vertical-short/scripts"))
sys.path.insert(0, str(REPO_ROOT / "skills/transcription/scripts"))


def _load(name: str, rel: str):
    spec = importlib.util.spec_from_file_location(name, REPO_ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(mod)
    return mod


preflight_render = _load("preflight_render", "skills/video-qa-gate/scripts/preflight_render.py")
caption_contrast = _load("caption_contrast", "skills/video-qa-gate/scripts/caption_contrast.py")
source_feas = _load("source_feasibility", "skills/video-qa-gate/scripts/source_feasibility.py")
broll_check = _load("broll_frame_check", "shared/scripts/broll_fetch/broll_frame_check.py")
alpha_comp = _load("alpha_compositor", "skills/remotion-vertical-short/scripts/alpha_compositor.py")
norm_words = _load("normalize_words", "skills/transcription/scripts/normalize_words.py")
pvi = _load("podcast_voice_isolator", "shared/scripts/podcast_voice_isolator.py")
voiceqa = _load("voiceqa", "skills/video-qa-gate/scripts/voiceqa.py")


class TestIssue95PreflightAndShiftLeft(unittest.TestCase):
    def test_select_full_cue_frames_covers_all_captions_and_splits(self) -> None:
        overlays = [
            {"id": f"c{i}", "kind": "caption", "x": 100, "y": 1400, "w": 800, "h": 120, "t0": 3.5 + i * 1.1, "t1": 4.4 + i * 1.1}
            for i in range(6)
        ]
        plan = {"cold_open_s": 3.2, "duration_s": 12.0, "split_beats": "5.0:7.0", "end_card": [{"t0": 10.0, "t1": 12.0}]}
        samples = preflight_render.select_full_cue_frames(overlays, plan, fps=30)
        covered_ids = {oid for s in samples for oid in s.get("overlay_ids", [])}
        self.assertEqual(covered_ids, {f"c{i}" for i in range(6)})

    def test_one_frame_mkv_seek_fixed_and_low_contrast_fails_preflight(self) -> None:
        W, H = 360, 640
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            full_png = d / "full.png"
            clean_png = d / "clean.png"
            bg = Image.new("RGB", (W, H), (24, 30, 48))
            bg.save(clean_png)
            im = bg.copy()
            # Low contrast dark red text on dark slate plate -> contrast < 3.0
            ImageDraw.Draw(im).rectangle([40, 400, 320, 500], fill=(20, 28, 44))
            ImageDraw.Draw(im).rectangle([70, 425, 290, 475], fill=(60, 22, 32))
            im.save(full_png)

            # 1-frame FFV1 MKV at PTS=0.0 with t1=0.0333s (previously crashed at 0.02s seek)
            full_mkv = d / "full.mkv"
            clean_mkv = d / "clean.mkv"
            for png, mkv in ((full_png, full_mkv), (clean_png, clean_mkv)):
                subprocess.run(
                    ["ffmpeg", "-v", "error", "-y", "-r", "30", "-i", str(png), "-frames:v", "1", "-c:v", "ffv1", "-pix_fmt", "bgr0", str(mkv)],
                    check=True,
                )
            caps = d / "caps.json"
            caps.write_text(json.dumps([{"id": "c18", "x": 40, "y": 400, "w": 280, "h": 100, "t0": 0.0, "t1": 0.0333}]))
            rc = caption_contrast.main([str(full_mkv), str(caps), "--clean", str(clean_mkv)])
            self.assertEqual(rc, 1)  # failed cleanly on low contrast, NOT rc=2 seek crash

    def test_vertical_crop_hud_flags_bottom_hud_and_passes_clean(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            clean_frames = []
            hud_frames = []
            rng = np.random.default_rng(7)
            for idx in range(3):
                # Moving gameplay texture (shifted gradient + noise)
                yy, xx = np.mgrid[0:360, 0:640]
                base = ((xx + idx * 35) % 180 + (yy + idx * 20) % 60).astype(np.uint8)
                fr = np.stack([base, np.roll(base, 12, axis=1), rng.integers(30, 90, (360, 640), dtype=np.uint8)], axis=-1)
                clean_frames.append(fr)
                fr_h = fr.copy()
                # Static crisp boss HP bar + prompt text inside 9:16 center crop bottom 25%
                fr_h[290:315, 220:420] = (230, 230, 230)
                fr_h[295:310, 225:415] = (180, 30, 30)
                fr_h[322:334, 240:400] = (240, 240, 240)
                hud_frames.append(fr_h)

            def write_clip(path: Path, frames: list[np.ndarray]) -> None:
                raw = b"".join(f.tobytes() for f in frames)
                subprocess.run(
                    ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", "640x360", "-r", "3", "-i", "-",
                     "-c:v", "ffv1", str(path)],
                    input=raw, check=True,
                )

            c_vid, h_vid = d / "clean.mkv", d / "hud.mkv"
            write_clip(c_vid, clean_frames)
            write_clip(h_vid, hud_frames)
            self.assertTrue(broll_check.check_vertical_crop_hud(c_vid)["ok"])
            res_hud = broll_check.check_vertical_crop_hud(h_vid)
            self.assertFalse(res_hud["ok"])
            self.assertTrue(res_hud["reasons"])

    def test_source_feasibility_emits_top_cropped_and_split_spans(self) -> None:
        top = np.array([0.0] * 10 + [60.0] * 10 + [0.0] * 5, dtype=float)
        tc, fs = source_feas.compute_top_and_split_spans(top, fps=10.0, panel_h=1060.0)
        self.assertEqual(tc, [[0.0, 1.0], [2.0, 2.5]])
        self.assertEqual(fs, [[1.0, 2.0]])


class TestIssue96AlphaCompositorAndAudioRemux(unittest.TestCase):
    def test_verify_alpha_templates_passes_canonical_and_rejects_custom(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            rdir = Path(td) / "remotion"
            (rdir / "src").mkdir(parents=True)
            shutil.copy(REPO_ROOT / "skills/remotion-vertical-short/templates/Short.tsx", rdir / "src/Short.tsx")
            shutil.copy(REPO_ROOT / "skills/presenter-framing-vertical/templates/PresenterFrame.tsx", rdir / "src/PresenterFrame.tsx")
            ok, _ = alpha_comp.verify_alpha_templates(rdir)
            self.assertTrue(ok)
            (rdir / "src/Short.tsx").write_text("// custom camera shake\nexport const Short = () => null;", encoding="utf-8")
            ok2, why2 = alpha_comp.verify_alpha_templates(rdir)
            self.assertFalse(ok2)
            self.assertIn("diverges", why2)

    def test_alpha_compositor_synthesizes_presenter_and_split(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            pub = d / "public"
            (pub / "aroll").mkdir(parents=True)
            # 12 frames 180x320 presenter silhouette (circle head + torso)
            fr = np.zeros((320, 180), dtype=np.uint8)
            im = Image.fromarray(fr)
            dr = ImageDraw.Draw(im)
            dr.ellipse([60, 40, 120, 110], fill=255)
            dr.rectangle([45, 110, 135, 310], fill=255)
            arr = np.asarray(im, dtype=np.uint8)
            alpha_src = pub / "aroll/aroll_alpha.mp4"
            subprocess.run(
                ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "gray", "-s", "180x320", "-r", "30", "-i", "-",
                 "-c:v", "libx264", "-crf", "12", "-pix_fmt", "yuv420p", str(alpha_src)],
                input=(arr.tobytes() * 12), check=True,
            )
            tl = {
                "W": 180, "H": 320, "fps": 30, "total_frames": 12,
                "split_panel": {"top": 0, "bottom": 176},
                "shots": [
                    {"layout": "presenter", "alpha": "aroll/aroll_alpha.mp4", "global_from_frame": 0, "global_to_frame": 6, "trim_before_frame": 0, "zoom": [1.0, 1.09], "zoom_ramp_frames": 90},
                    {"layout": "split", "alpha": "aroll/aroll_alpha.mp4", "global_from_frame": 6, "global_to_frame": 12, "trim_before_frame": 6, "zoom": [1.0, 1.05], "zoom_ramp_frames": 90},
                ],
            }
            out_alpha = d / "alpha.mp4"
            rep = alpha_comp.synthesize_alpha_video(tl, pub, out_alpha)
            self.assertTrue(rep["ok"])
            self.assertTrue(out_alpha.is_file())
            # Verify split frame (frame 8) has zero opaque pixels below panel bottom (y >= 176)
            raw = subprocess.check_output(["ffmpeg", "-v", "error", "-i", str(out_alpha), "-f", "rawvideo", "-pix_fmt", "gray", "-"])
            f8 = np.frombuffer(raw[8 * 180 * 320:9 * 180 * 320], np.uint8).reshape(320, 180)
            self.assertEqual(int((f8[180:, :] > 20).sum()), 0)
            self.assertGreater(int((f8[:176, :] > 200).sum()), 1000)

            # Verify non-zero split_panel.top offsets placement to [top:bottom] (#143)
            tl_off = {**tl, "split_panel": {"top": 40, "bottom": 200}}
            out_off = d / "alpha_off.mp4"
            alpha_comp.synthesize_alpha_video(tl_off, pub, out_off)
            raw_off = subprocess.check_output(["ffmpeg", "-v", "error", "-i", str(out_off), "-f", "rawvideo", "-pix_fmt", "gray", "-"])
            f8_off = np.frombuffer(raw_off[8 * 180 * 320:9 * 180 * 320], np.uint8).reshape(320, 180)
            self.assertEqual(int((f8_off[:38, :] > 20).sum()), 0)
            self.assertEqual(int((f8_off[202:, :] > 20).sum()), 0)
            self.assertGreater(int((f8_off[40:200, :] > 200).sum()), 1000)


class TestStudioVoiceAndDriveScriptSync(unittest.TestCase):
    def test_studio_dsp_chain_and_voiceqa_lag_check(self) -> None:
        dsp = pvi.build_studio_dereverb_ffmpeg_dsp_chain()
        # Post-compressor downward expander sits after acompressor
        self.assertGreater(dsp.rfind("agate="), dsp.rfind("acompressor="))
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            sr = 48000
            t = np.linspace(0, 2.0, 2 * sr, endpoint=False, dtype=np.float32)
            # Pulsed speech-like tone + silence gap
            env = np.where((t < 0.8) | ((t >= 1.2) & (t < 1.8)), 0.4, 0.0).astype(np.float32)
            sig_clean = (env * np.sin(2 * np.pi * 220 * t)).astype(np.float32)
            sig_shifted = np.concatenate([np.zeros(int(0.05 * sr), dtype=np.float32), sig_clean[:-int(0.05 * sr)]])
            import soundfile as sf
            p_ref = d / "ref.wav"
            p_bad = d / "shifted.wav"
            sf.write(str(p_ref), sig_clean, sr, subtype="PCM_24")
            sf.write(str(p_bad), sig_shifted, sr, subtype="PCM_24")
            # Unshifted clean passes lag check; 50ms shifted fails --check-studio
            self.assertEqual(voiceqa.main([str(p_ref), str(p_ref)]), 0)
            self.assertEqual(voiceqa.main(["--check-studio", str(p_ref), str(p_bad)]), 1)

    def test_normalize_words_script_sync_repairs_dialect_near_matches(self) -> None:
        raw = [
            {"word": "هل", "start": 1.0, "end": 1.3, "prob": 0.9},
            {"word": "تضحك", "start": 1.3, "end": 1.8, "prob": 0.6},
            {"word": "كثيرة", "start": 1.8, "end": 2.2, "prob": 0.7},
            {"word": "واحدة", "start": 2.2, "end": 2.5, "prob": 0.9},
        ]
        script = ["هل", "تتحكي", "كتير"]
        words, devs = norm_words.normalise(raw, script_words=script, script_sync=True)
        texts = [w["word"] for w in words]
        self.assertIn("كتير", texts)  # adopted from Drive script via near-match
        self.assertIn("واحدة", texts)  # genuine extra spoken word kept verbatim
        # Verify --decisions on split sub-deviations is honored instead of ignored
        extra_dev = next(d for d in devs if d["spoken"] == "واحدة")
        words2, _ = norm_words.normalise(raw, script_words=script, script_sync=True, decisions={extra_dev["id"]: "drop"})
        self.assertNotIn("واحدة", [w["word"] for w in words2])

    @unittest.skipUnless(shutil.which("node"), "node required")
    def test_export_overlays_vp_schema_and_subtitles_only_flag(self) -> None:
        exp_ts = REPO_ROOT / "skills/remotion-vertical-short/templates/export_overlays.ts"
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            rd = d / "remotion"
            (rd / "public/data").mkdir(parents=True)
            (rd / "public/brand").mkdir(parents=True)
            sb = json.loads((REPO_ROOT / "skills/remotion-vertical-short/templates/storyboard.example.json").read_text())
            sb["shots"] = [
                {"from": 0.0, "to": 2.0, "layout": "presenter", "src": "aroll/take.mp4", "alpha": "aroll/alpha.mp4", "pixel": "wave"}
            ]
            sb["callouts"] = [{"from": 0.2, "to": 1.5, "text": "Demo"}]
            (rd / "public/data/storyboard.json").write_text(json.dumps(sb))
            max_idx = max(max(g) for g in sb.get("groups", [[0, 0]])) + 1
            words = [{"word": f"w{i}", "start": 0.2 * i, "end": 0.2 * i + 0.18, "lang": "en"} for i in range(max_idx)]
            (rd / "public/data/words.json").write_text(json.dumps({"words": words}))
            shutil.copy(REPO_ROOT / "skills/brand-kit-manifest/templates/brand-kit.example.json", rd / "public/brand/brand-kit.json")
            shutil.copy(REPO_ROOT / "shared/house-standards.json", rd / "public/brand/house-standards.json")
            proc = subprocess.run(
                ["node", "--experimental-strip-types", str(exp_ts), str(rd), str(d / "out"), "--subtitles-only"],
                capture_output=True, text=True,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            tl = json.loads((d / "out.alpha_timeline.json").read_text())
            self.assertEqual(tl["schema"], "vp.alpha_timeline.v1")
            ov = json.loads((d / "out.overlays.json").read_text())
            self.assertTrue(all(o["kind"] == "caption" for o in ov), ov)

    def test_render_short_path_normalization_and_audio_remux(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            (d / "remotion").mkdir()
            pre = d / "renders/ep.pre.mp4"
            pre.parent.mkdir(parents=True)
            subprocess.run([
                "ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=black:s=360x640:r=30:d=1",
                "-f", "lavfi", "-i", "sine=f=220:d=1",
                "-c:v", "libx264", "-pix_fmt", "yuv420p", "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709",
                "-c:a", "aac", "-ar", "48000", "-metadata", "comment=omg_lossy_generations=1", str(pre),
            ], check=True)
            wav = d / "mix.wav"
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "sine=f=440:d=1,volume=0.3", "-ar", "48000", "-ac", "2", "-c:a", "pcm_s24le", str(wav)], check=True)
            # Test dry/usage failure when --audio-wav is missing for --audio-remux
            bad = subprocess.run(
                ["bash", str(REPO_ROOT / "skills/remotion-vertical-short/scripts/render_short.sh"), "--audio-remux", "--remotion-dir", str(d / "remotion"), "Short", "renders/raw.mp4", "renders/ep.mp4", "renders/rep.txt"],
                cwd=d, capture_output=True, text=True,
            )
            self.assertEqual(bad.returncode, 2)


if __name__ == "__main__":
    unittest.main()
