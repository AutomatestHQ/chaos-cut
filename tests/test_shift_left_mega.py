#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Regression & unit suite for Shift-Left Mega PR (closing Issues #35-#40)."""
from __future__ import annotations

import importlib.util
import json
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
sys.path.insert(0, str(REPO_ROOT / "skills/ambient-background-package/scripts"))
sys.path.insert(0, str(REPO_ROOT / "skills/publish-gate/scripts"))
sys.path.insert(0, str(REPO_ROOT / "skills/video-qa-gate/scripts"))
sys.path.insert(0, str(REPO_ROOT / "skills/remotion-vertical-short/scripts"))
sys.path.insert(0, str(REPO_ROOT / "skills/video-matting-flicker-free/scripts"))
sys.path.insert(0, str(REPO_ROOT / "skills/brand-kit-manifest/scripts"))


def _load(name: str, rel_path: str):
    spec = importlib.util.spec_from_file_location(name, REPO_ROOT / rel_path)
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(mod)
    return mod


preflight_render = _load("preflight_render", "skills/video-qa-gate/scripts/preflight_render.py")
pass_cache = _load("pass_cache", "skills/remotion-vertical-short/scripts/pass_cache.py")
brand_typo = _load("brand_typography_check", "skills/brand-kit-manifest/scripts/brand_typography_check.py")
caption_contrast = _load("caption_contrast", "skills/video-qa-gate/scripts/caption_contrast.py")
matte_stage_gate = _load("matte_stage_gate", "skills/video-matting-flicker-free/scripts/matte_stage_gate.py")
build_qa = _load("build_qa_checklist", "shared/scripts/build_qa_checklist.py")
ambient_qa = _load("ambient_qa", "skills/ambient-background-package/scripts/ambient_qa.py")
flash_screen = _load("flash_screen", "skills/publish-gate/scripts/flash_screen.py")
gdrive_lc = _load("gdrive_episode_lifecycle", "shared/scripts/gdrive_episode_lifecycle.py")


def _write_mkv_from_frames(path: Path, frames: list[np.ndarray], fps: int = 30, pix_fmt: str = "bgr24") -> None:
    h, w = frames[0].shape[:2]
    in_fmt = "gray" if frames[0].ndim == 2 else "rgb24"
    raw = b"".join(np.asarray(fr, dtype=np.uint8).tobytes() for fr in frames)
    subprocess.run(
        [
            "ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", in_fmt,
            "-s", f"{w}x{h}", "-r", str(fps), "-i", "-", "-c:v", "ffv1", "-pix_fmt", pix_fmt, str(path),
        ],
        input=raw,
        check=True,
    )


class TestIssue35And38Preflight(unittest.TestCase):
    def test_select_representative_frames_covers_layouts(self) -> None:
        overlays = [
            {"id": "caption1", "kind": "caption", "x": 144, "y": 1400, "w": 792, "h": 140, "t0": 3.5, "t1": 5.5},
            {"id": "caption2", "kind": "caption", "x": 144, "y": 990, "w": 792, "h": 140, "t0": 6.5, "t1": 8.5},
            {"id": "sprite1", "kind": "sprite", "x": 64, "y": 990, "w": 230, "h": 230, "t0": 8.8, "t1": 9.8},
        ]
        plan = {"cold_open_s": 3.2, "duration_s": 12.0, "split_beats": "6.0:9.0", "end_card": [{"t0": 10.0, "t1": 12.0}]}
        samples = preflight_render.select_representative_frames(overlays, plan, fps=30)
        kinds = {s["kind"] for s in samples}
        self.assertIn("cold_open", kinds)
        self.assertIn("caption_presenter", kinds)
        self.assertIn("caption_split", kinds)
        self.assertIn("overlay_extra", kinds)
        self.assertIn("end_card", kinds)

    def test_safe_zone_and_split_seam_pass_and_fail(self) -> None:
        good_ov = [{"id": "c1", "kind": "caption", "x": 144, "y": 990, "w": 792, "h": 140, "t0": 4.0, "t1": 6.0}]
        bad_ov = [{"id": "c1", "kind": "caption", "x": 144, "y": 1600, "w": 792, "h": 140, "t0": 4.0, "t1": 6.0}]
        self.assertTrue(preflight_render.check_safe_zones(good_ov)["ok"])
        self.assertFalse(preflight_render.check_safe_zones(bad_ov)["ok"])

        plan = {"split_panel": "0:1060", "split_beats": "4.0:6.0"}
        self.assertTrue(preflight_render.check_split_caption_seam(good_ov, plan)["ok"])
        bad_seam_cap = [{"id": "c2", "kind": "caption", "x": 144, "y": 1350, "w": 792, "h": 140, "t0": 4.0, "t1": 6.0}]
        self.assertFalse(preflight_render.check_split_caption_seam(bad_seam_cap, plan)["ok"])

    def test_paired_stills_catches_face_overlap_and_low_contrast(self) -> None:
        W, H = 360, 640
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            prefix = d / "pre"
            overlays = [
                {"id": "cap1", "kind": "caption", "x": 60, "y": 120, "w": 240, "h": 100, "t0": 0.0, "t1": 2.0},
            ]
            plan = {"cold_open_s": 0.0, "duration_s": 2.0}
            Path(f"{prefix}.overlays.json").write_text(json.dumps(overlays))
            Path(f"{prefix}.captions.json").write_text(json.dumps(overlays))
            Path(f"{prefix}.plan.json").write_text(json.dumps(plan))
            Path(f"{prefix}.text_regions.json").write_text(json.dumps({"regions": []}))

            alpha_png = d / "alpha.png"
            clean_png = d / "clean.png"
            full_png = d / "full.png"
            al = Image.new("L", (W, H), 0)
            ImageDraw.Draw(al).ellipse([110, 90, 250, 280], fill=255)
            ImageDraw.Draw(al).rectangle([90, 280, 270, 560], fill=255)
            al.save(alpha_png)

            bg = Image.new("RGB", (W, H), (24, 30, 48))
            bg.save(clean_png)
            full_im = bg.copy()
            # Paint caption right on top of the head box -> overlay_face_overlap MUST FAIL
            ImageDraw.Draw(full_im).rectangle([60, 120, 300, 220], fill=(20, 20, 20))
            ImageDraw.Draw(full_im).rectangle([100, 150, 260, 190], fill=(240, 240, 240))
            full_im.save(full_png)

            res = preflight_render.check_paired_stills(
                [{"label": "overlap_bad", "t_s": 0.5, "full": str(full_png), "clean": str(clean_png), "alpha": str(alpha_png)}],
                Path(f"{prefix}.overlays.json"),
                Path(f"{prefix}.captions.json"),
            )
            self.assertFalse(res["ok"])
            self.assertFalse(res["samples"][0]["checks"]["overlay_face_overlap"]["ok"])

    def test_motion_micro_clip_and_vbv_probe(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            static_p = d / "static.mkv"
            anim_p = d / "anim.mkv"
            f0 = np.full((320, 180, 3), 60, dtype=np.uint8)
            _write_mkv_from_frames(static_p, [f0] * 10, fps=30)
            frames_anim = []
            for i in range(10):
                fr = f0.copy()
                fr[40:140, 20 + i * 10:60 + i * 10] = 220
                frames_anim.append(fr)
            _write_mkv_from_frames(anim_p, frames_anim, fps=30)

            self.assertFalse(preflight_render.check_motion_micro_clip(static_p, "cold_open")["ok"])
            self.assertTrue(preflight_render.check_motion_micro_clip(anim_p, "cold_open")["ok"])

            # 2-second VBV conform probe
            big = np.full((640, 360, 3), 40, dtype=np.uint8)
            seq = []
            for i in range(60):
                fr = big.copy()
                fr[(i * 7) % 500:(i * 7) % 500 + 40, (i * 5) % 260:(i * 5) % 260 + 40] = 210
                seq.append(fr)
            raw2s = d / "raw2s.mkv"
            _write_mkv_from_frames(raw2s, seq, fps=30)
            vbv = preflight_render.check_vbv_conform_probe(raw2s, fps=30.0)
            self.assertTrue(vbv["ok"], vbv)
            self.assertGreater(vbv["bitrate_bps"], 0)
            self.assertEqual(vbv["limit_bps"], 12000000)


class TestIssue36PassCache(unittest.TestCase):
    def _make_remotion_dir(self, root: Path) -> Path:
        rdir = root / "remotion"
        (rdir / "public/brand").mkdir(parents=True)
        (rdir / "public/data").mkdir(parents=True)
        (rdir / "public/aroll").mkdir(parents=True)
        (rdir / "public/audio/sfx").mkdir(parents=True)
        (rdir / "src").mkdir(parents=True)

        (rdir / "public/aroll/take.mkv").write_bytes(b"fake-take-video-bytes" * 100)
        (rdir / "public/aroll/take_alpha.mkv").write_bytes(b"fake-alpha-video-bytes" * 100)
        (rdir / "public/audio/bgm.wav").write_bytes(b"RIFF0000WAVEfmt ")
        (rdir / "public/audio/voice_edit.wav").write_bytes(b"RIFF0000WAVEfmt ")
        (rdir / "public/brand/brand-kit.json").write_text('{"video":{"width":1080,"height":1920,"fps":30}}')
        (rdir / "public/brand/house-standards.json").write_text("{}")
        sb = {
            "cold_frames": 96, "overlap_frames": 6, "speech_frames": 300, "outro_frames": 60,
            "title": "Demo", "hook_text_frame0": "Demo",
            "groups": [[0, 1]],
            "shots": [{"from": 0.0, "to": 10.0, "layout": "presenter", "src": "aroll/take.mkv", "alpha": "aroll/take_alpha.mkv", "pixel": "idle"}],
            "sfx": [], "duck": [],
        }
        (rdir / "public/data/storyboard.json").write_text(json.dumps(sb))
        (rdir / "public/data/words.json").write_text('{"words":[{"word":"hi","start":0.1,"end":0.4,"lang":"en"}]}')
        (rdir / "src/Short.tsx").write_text("export const Short = () => null;")
        (rdir / "src/PresenterFrame.tsx").write_text("export const PresenterFrame = () => null;")
        (rdir / "src/PhraseCaption.tsx").write_text("export const PhraseCaption = () => null;")
        (rdir / "src/PixelCharacter.tsx").write_text("export const SpriteTrack = () => null;")
        return rdir

    def test_overlay_only_edit_preserves_clean_and_alpha_digests(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            rdir = self._make_remotion_dir(d)
            clean_vid = d / "raw.clean.mp4"
            alpha_vid = d / "raw.alpha.mp4"
            clean_vid.write_bytes(b"rendered-clean")
            alpha_vid.write_bytes(b"rendered-alpha")
            clean_cache = d / "raw.clean.mp4.digest.json"
            alpha_cache = d / "raw.alpha.mp4.digest.json"
            pass_cache.write_cache(rdir, "Short", "clean", clean_cache)
            pass_cache.write_cache(rdir, "Short", "alpha", alpha_cache)

            # Edit overlay-only TSX + words.json + storyboard groups/pixel -> both caches MUST HIT
            (rdir / "src/PhraseCaption.tsx").write_text("export const PhraseCaption = () => 'changed';")
            (rdir / "src/PixelCharacter.tsx").write_text("export const SpriteTrack = () => 'changed';")
            (rdir / "public/data/words.json").write_text('{"words":[{"word":"bye","start":0.2,"end":0.5,"lang":"en"}]}')
            sb = json.loads((rdir / "public/data/storyboard.json").read_text())
            sb["groups"] = [[0, 0]]
            sb["shots"][0]["pixel"] = "wave"
            (rdir / "public/data/storyboard.json").write_text(json.dumps(sb))

            self.assertTrue(pass_cache.check_cache(rdir, "Short", "clean", clean_cache, clean_vid)[0])
            self.assertTrue(pass_cache.check_cache(rdir, "Short", "alpha", alpha_cache, alpha_vid)[0])

            # Edit A-roll src media -> clean MISSES while alpha still HITS
            (rdir / "public/aroll/take.mkv").write_bytes(b"new-take-video-bytes" * 120)
            self.assertFalse(pass_cache.check_cache(rdir, "Short", "clean", clean_cache, clean_vid)[0])
            self.assertTrue(pass_cache.check_cache(rdir, "Short", "alpha", alpha_cache, alpha_vid)[0])

            # Edit PresenterFrame.tsx -> alpha MISSES
            (rdir / "src/PresenterFrame.tsx").write_text("export const PresenterFrame = () => 'moved';")
            self.assertFalse(pass_cache.check_cache(rdir, "Short", "alpha", alpha_cache, alpha_vid)[0])


class TestIssue37BorderInkCollisionAndContrast(unittest.TestCase):
    def test_brand_kit_border_ink_collision_rejected_and_distinct_accepted(self) -> None:
        base_kit = json.loads((REPO_ROOT / "skills/brand-kit-manifest/templates/brand-kit.retro.example.json").read_text())
        bad_err, _ = brand_typo.check_caption_border_collision({**base_kit, "colors": {**base_kit["colors"], "line": "#FCE030"}})
        self.assertTrue(bad_err, "yellowish border matching gold ink must fail collision check")
        ok_err, _ = brand_typo.check_caption_border_collision(base_kit)
        self.assertEqual(ok_err, [])

    def test_caption_contrast_handles_colored_outer_border_with_and_without_border_px(self) -> None:
        W, H = 400, 140
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            clean_p = d / "clean.mkv"
            full_p = d / "full.mkv"
            bg = np.full((H, W, 3), 120, dtype=np.uint8)
            _write_mkv_from_frames(clean_p, [bg] * 4, fps=30)

            im = Image.fromarray(bg.copy())
            dr = ImageDraw.Draw(im)
            # 4 px bright cyan border + dark slate plate + bright white block "text" inside
            dr.rectangle([40, 20, 359, 119], fill=(56, 189, 248))
            dr.rectangle([44, 24, 355, 115], fill=(17, 17, 17))
            for bx in range(70, 320, 32):
                dr.rectangle([bx, 50, bx + 18, 90], fill=(255, 255, 255))
            _write_mkv_from_frames(full_p, [np.array(im)] * 4, fps=30)

            caps_with = d / "caps_with.json"
            caps_with.write_text(json.dumps([{"id": "c1", "x": 40, "y": 20, "w": 320, "h": 100, "t0": 0.0, "t1": 0.04, "border_px": 4}]))
            caps_no = d / "caps_no.json"
            caps_no.write_text(json.dumps([{"id": "c1", "x": 40, "y": 20, "w": 320, "h": 100, "t0": 0.0, "t1": 0.04}]))

            self.assertEqual(caption_contrast.main([str(full_p), str(caps_with), "--clean", str(clean_p)]), 0)
            self.assertEqual(caption_contrast.main([str(full_p), str(caps_no), "--clean", str(clean_p)]), 0)

    @unittest.skipUnless(shutil.which("node"), "node required")
    def test_export_overlays_outputs_border_px_and_inset(self) -> None:
        T = REPO_ROOT / "skills/remotion-vertical-short/templates"
        with tempfile.TemporaryDirectory() as t:
            rd = Path(t) / "remotion"
            (rd / "public/data").mkdir(parents=True)
            (rd / "public/brand").mkdir(parents=True)
            sb = json.loads((T / "storyboard.example.json").read_text())
            (rd / "public/data/storyboard.json").write_text(json.dumps(sb))
            max_idx = max(max(g) for g in sb.get("groups", [[0, 0]])) + 1
            words = [{"word": f"w{i}", "start": 0.2 * i, "end": 0.2 * i + 0.18, "lang": "en"} for i in range(max_idx)]
            (rd / "public/data/words.json").write_text(json.dumps({"words": words}))
            shutil.copy(REPO_ROOT / "skills/brand-kit-manifest/templates/brand-kit.retro.example.json", rd / "public/brand/brand-kit.json")
            shutil.copy(REPO_ROOT / "shared/house-standards.json", rd / "public/brand/house-standards.json")
            proc = subprocess.run(["node", "--experimental-strip-types", str(T / "export_overlays.ts"), str(rd), str(Path(t) / "out")], capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            caps = json.loads((Path(t) / "out.captions.json").read_text())
            regs = json.loads((Path(t) / "out.text_regions.json").read_text())["regions"]
            self.assertGreater(caps[0]["border_px"], 0)
            self.assertEqual(caps[0]["border_px"], regs[0]["inset"])


class TestIssue39MatteGateSchemaAndWiring(unittest.TestCase):
    def test_stage_gates_matte_sample_and_preview_render_are_existing(self) -> None:
        spec = json.loads((REPO_ROOT / "shared/stage-gates/vertical-short.stage-gates.json").read_text())
        by_id = {g["id"]: g for s in spec["stages"] for g in s["gates"]}
        self.assertEqual(by_id["matte-sample"]["status"], "existing")
        self.assertIn("matte_stage_gate.py", by_id["matte-sample"]["check"]["command"])
        self.assertEqual(by_id["preview-render"]["status"], "existing")
        self.assertIn("preflight_render.py", by_id["preview-render"]["check"]["command"])

    def test_qa_yaml_layer_validation_accepts_valid_and_rejects_invalid(self) -> None:
        house = build_qa.load_json(build_qa.HOUSE_PATH)
        reg = build_qa.load_registry()
        dirs = build_qa.skill_dirs()
        with tempfile.TemporaryDirectory() as td:
            sk_dir = Path(td) / "demo-skill"
            sk_dir.mkdir()
            p = sk_dir / "qa.yaml"
            doc_ok = {
                "schema": build_qa.SCHEMA_ID,
                "skill": "demo-skill",
                "items": [{
                    "id": "demo-skill.smoke_check",
                    "title": "Smoke",
                    "description": "Smoke check with layer.",
                    "kind": "manual",
                    "severity": "major",
                    "stage": "render",
                    "layer": "smoke",
                    "manual": {"how": "Inspect.", "evidence": "Log."},
                }],
            }
            self.assertEqual(build_qa.validate_decl(doc_ok, p, house, reg, dirs), [])
            doc_bad = {
                **doc_ok,
                "items": [{**doc_ok["items"][0], "layer": "bogus_layer"}],
            }
            errs = build_qa.validate_decl(doc_bad, p, house, reg, dirs)
            self.assertTrue(any("layer" in e for e in errs), errs)

    def test_matte_stage_gate_passes_clean_and_fails_face_hole(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            fb_p = d / "fb.json"
            fb_p.write_text(json.dumps([[0.30, 0.20, 0.40, 0.30]] * 6))
            src_fr = np.full((240, 135, 3), 120, dtype=np.uint8)
            al_good = np.zeros((240, 135), dtype=np.uint8)
            al_good[28:222, 23:112] = 128  # soft edge band for matte_flicker edge metrics
            al_good[30:220, 25:110] = 255
            al_bad = al_good.copy()
            al_bad[62:92, 48:88] = 0  # enclosed eyeglasses hole inside tracked face box

            src_p = d / "src.mkv"
            good_p = d / "good.mkv"
            bad_p = d / "bad.mkv"
            _write_mkv_from_frames(src_p, [src_fr] * 6, fps=30)
            _write_mkv_from_frames(good_p, [al_good] * 6, fps=30, pix_fmt="gray")
            _write_mkv_from_frames(bad_p, [al_bad] * 6, fps=30, pix_fmt="gray")

            rc_ok, rep_ok = matte_stage_gate.run_matte_stage_gate(good_p, src_p, face_boxes=fb_p, size="135x240")
            self.assertEqual(rc_ok, 0, rep_ok)
            rc_bad, rep_bad = matte_stage_gate.run_matte_stage_gate(bad_p, src_p, face_boxes=fb_p, size="135x240")
            self.assertEqual(rc_bad, 1, rep_bad)


class TestIssue40FlashScreenAndSrtDelivery(unittest.TestCase):
    def test_concurrent_flash_screen_passes_scrolling_tiles_and_fails_strobes(self) -> None:
        # 1) Scrolling 16-bit checkerboard -> PASS
        f_scr = np.full((60, 160, 90, 3), 80, dtype=np.uint8)
        yy, xx = np.mgrid[0:80, 0:90]
        for t in range(60):
            chk = (((yy // 8) + ((xx + t * 4) // 8)) % 2) * 200 + 20
            f_scr[t, 80:160, :, :] = chk[..., None]
        st_scr = ambient_qa.concurrent_flash_stats(f_scr, 30)
        self.assertLessEqual(st_scr["area_pct_over_house"], 0.0, st_scr)
        self.assertLessEqual(st_scr["global_flashes_per_s"], 2.0, st_scr)

        # 2) Full-frame 5 Hz strobe -> FAIL
        f_full = np.zeros((60, 160, 90, 3), dtype=np.uint8)
        for t in range(60):
            f_full[t] = 240 if (t // 3) % 2 == 0 else 15
        st_full = ambient_qa.concurrent_flash_stats(f_full, 30)
        self.assertGreater(st_full["global_flashes_per_s"], 3.0, st_full)

        # 3) Partial 35% horizontal 5 Hz strobe -> FAIL
        f_part = np.full((60, 160, 90, 3), 80, dtype=np.uint8)
        for t in range(60):
            f_part[t, 96:152, :] = 240 if (t // 3) % 2 == 0 else 15
        st_part = ambient_qa.concurrent_flash_stats(f_part, 30)
        self.assertGreaterEqual(st_part["area_pct_over_wcag"], 25.0, st_part)

        # 4) Counter-phase 33%/33% 5 Hz strobe -> FAIL
        f_cph = np.full((60, 160, 90, 3), 120, dtype=np.uint8)
        for t in range(60):
            hi = (t // 3) % 2 == 0
            f_cph[t, :, :30] = 240 if hi else 15
            f_cph[t, :, 60:] = 15 if hi else 240
        st_cph = ambient_qa.concurrent_flash_stats(f_cph, 30)
        self.assertGreaterEqual(st_cph["area_pct_over_wcag"], 25.0, st_cph)

        # 5) Scrolling checkerboard + 35% 5 Hz strobe -> FAIL
        f_both = f_scr.copy()
        for t in range(60):
            if (t // 3) % 2 == 0:
                f_both[t, 96:152, :] = np.minimum(255, f_both[t, 96:152, :].astype(int) + 160).astype(np.uint8)
            else:
                f_both[t, 96:152, :] = (f_both[t, 96:152, :] // 4).astype(np.uint8)
        st_both = ambient_qa.concurrent_flash_stats(f_both, 30)
        self.assertGreaterEqual(st_both["area_pct_over_wcag"], 25.0, st_both)

    def test_complete_episode_workspace_uploads_srt_sidecars(self) -> None:
        class _DummyClient:
            pass

        with tempfile.TemporaryDirectory() as td:
            wd = Path(td)
            out = wd / "output"
            out.mkdir()
            for name in ("final.mp4", "qa_contact_sheet.png", "publish_metadata.json", "ar.srt", "en.srt", "raw_intermediate.mp4"):
                (out / name).write_bytes(b"x")
            res = gdrive_lc.complete_episode_workspace(_DummyClient(), "folder123", wd, dry_run=True)
            uploaded = set(res["wouldUpload"])
            self.assertIn("ar.srt", uploaded)
            self.assertIn("en.srt", uploaded)
            self.assertIn("final.mp4", uploaded)
            self.assertNotIn("raw_intermediate.mp4", uploaded)


if __name__ == "__main__":
    unittest.main()
