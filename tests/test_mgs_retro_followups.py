#!/usr/bin/env python3
"""Follow-up gates for issues 182, 229, 230, 232, 233, 234, 235."""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from overlay_support import overlay_path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "shared/scripts"))
sys.path.insert(0, str(ROOT / "skills/video-matting-flicker-free/scripts"))
sys.path.insert(0, str(ROOT / "skills/video-qa-gate/scripts"))
import delivery_checklist as dc  # noqa: E402
import lint_frame_accumulation as lint  # noqa: E402
import matte_flicker as mf  # noqa: E402
import sprite_cutout_repair as repair  # noqa: E402
import text_alignment as ta  # noqa: E402

LOOP = ROOT / "shared/scripts/production_loop.py"
PLAN = ROOT / "skills/video-qa-gate/scripts/plan_gate.py"


class TestFollowups(unittest.TestCase):
    def test_third_defect_attempt_returns_editorial_cover(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            qa = d / "qa.txt"
            qa.write_text("FAIL matte_flicker: flash\n", encoding="utf-8")
            state = d / "state.json"
            actions = []
            for version in (1, 2):
                args = ["triage", "--state", str(state), "--stage", "qa", "--version", str(version),
                        "--qa-report", str(qa), "--job-id", "j", "--json"]
                if version > 1:
                    args += ["--root-cause", "corner dropout"]
                # preflight evidence is required when a QA report is supplied
                pf = d / "pf.json"
                pf.write_text(json.dumps({"ok": True}), encoding="utf-8")
                args += ["--preflight", str(pf)]
                proc = subprocess.run([sys.executable, str(LOOP), *args], capture_output=True, text=True)
                actions.append(json.loads(proc.stdout)["next_action"])
            self.assertEqual(actions[0], "FIX_AND_RERENDER")
            self.assertEqual(actions[1], "EDITORIAL_COVER")

    def test_hidden_frames_are_excluded_and_holds_are_listed(self) -> None:
        alphas = [np.full((32, 32), 0.9, np.float32) for _ in range(6)]
        lumas = [np.full((32, 32), 40, np.float32) for _ in range(6)]
        visible = [True, True, False, False, True, True]
        report = mf.measure(alphas, lumas, visible=visible)
        self.assertEqual(report["excluded_frames"], 2)
        self.assertTrue(report["hidden_frame_holds"])

    def test_arabic_question_mark_does_not_shift_baseline(self) -> None:
        mask = np.zeros((40, 80), dtype=bool)
        mask[8:32, 8:28] = True
        mask[8:32, 36:56] = True
        # Short punctuation whose ink ends above the letter baseline.
        mask[6:18, 62:70] = True
        base = ta.word_baseline(mask)
        self.assertGreaterEqual(base, 30)
        shifted = np.zeros_like(mask)
        shifted[12:36, 8:28] = True
        shifted[12:36, 36:56] = True
        shifted[6:18, 62:70] = True
        self.assertNotEqual(ta.word_baseline(shifted), base)

    def test_plan_stamp_detects_storyboard_edit(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            plan = d / "plan.json"
            sb = d / "storyboard.json"
            stamp = d / "stamp.json"
            plan.write_text("{}", encoding="utf-8")
            sb.write_text("{}", encoding="utf-8")
            stamp.write_text(json.dumps({
                "schema": "chaoscut/plan-gate-stamp/v1",
                "plan_sha256": __import__("hashlib").sha256(plan.read_bytes()).hexdigest(),
                "storyboard_sha256": __import__("hashlib").sha256(sb.read_bytes()).hexdigest(),
            }), encoding="utf-8")
            ok = subprocess.run([sys.executable, str(PLAN), "--check-stamp", str(stamp), "--plan", str(plan), "--storyboard", str(sb)])
            self.assertEqual(ok.returncode, 0)
            sb.write_text('{"shots":[]}', encoding="utf-8")
            stale = subprocess.run([sys.executable, str(PLAN), "--check-stamp", str(stamp), "--plan", str(plan), "--storyboard", str(sb)], capture_output=True, text=True)
            self.assertEqual(stale.returncode, 1)

    def test_frame_accumulation_lint_and_delivery_checklist(self) -> None:
        bad = "import cv2\ncap = cv2.VideoCapture('x')\nframes = []\nwhile True:\n    ok, fr = cap.read()\n    frames.append(fr)\n"
        self.assertTrue(lint.scan_source(bad))
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            self.assertTrue(dc.check(d))
            (d / "data").mkdir()
            (d / "data/publish_metadata.json").write_text("{}", encoding="utf-8")
            (d / "thumbnail.png").write_bytes(b"x")
            (d / "cover.png").write_bytes(b"x")
            self.assertEqual(dc.check(d), [])

    def test_windowed_repair_keeps_every_frame(self) -> None:
        import shutil
        if not shutil.which("ffmpeg"):
            self.skipTest("ffmpeg required")
        sys.path.insert(0, str(ROOT / "shared/scripts"))
        from frame_stream import windowed_frames
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "clip.mkv"
            subprocess.run(
                ["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=s=64x64:r=10:d=1",
                 "-pix_fmt", "yuv420p", "-c:v", "ffv1", str(src)],
                check=True, timeout=30,
            )
            centers = [idx for idx, _window in windowed_frames(src, 3)]
            self.assertEqual(centers, list(range(10)))

    def test_shipped_character_frames_pass_cutout_hygiene(self) -> None:
        sys.path.insert(0, str(ROOT / "skills/video-qa-gate/scripts"))
        import sprite_motion_check
        from PIL import Image
        frames = list((ROOT / "episodes").glob("*/assets/sprites/pixel_companion_*/frames/*.png"))
        if not frames:
            overlay_path("episodes/sonic-why-blue")
        self.assertTrue(frames)
        for path in frames:
            bad, _ = sprite_motion_check.check_sprite_assets([str(path)])
            hard = [e for e in bad if "unique RGB colors" not in e]
            self.assertEqual(hard, [], path.name)
            alpha = np.asarray(Image.open(path).convert("RGBA"))[..., 3]
            self.assertEqual(int(((alpha > 0) & (alpha < 255)).sum()), 0, path.name)

    def test_split_seam_replay_reports_callout_and_sprite_collisions(self) -> None:
        sys.path.insert(0, str(ROOT / "skills/video-qa-gate/scripts"))
        import motion_density_check
        import plan_gate

        def _inputs(storyboard: dict, overlays: list) -> plan_gate.PlanInputs:
            return plan_gate.PlanInputs(storyboard=storyboard, overlays=overlays, plan={"timing": {"total_s": 40.0}})

        # 4f: split moves the caption to y 946, where it meets a callout at y 866-982.
        sb_4f = {"shots": [{"from": 36.2, "to": 38.905, "layout": "split"}]}
        ov_4f = [
            {"id": "caption30", "kind": "caption", "x": 144, "y": 1261, "w": 792, "h": 160, "t0": 36.2, "t1": 38.9},
            {"id": "callout_c6", "kind": "callout", "x": 160, "y": 866, "w": 700, "h": 116, "t0": 36.2, "t1": 38.9},
        ]
        seam_ov = plan_gate._overlays_with_seam_captions(_inputs(sb_4f, ov_4f), ov_4f)
        md_fails, _stats = motion_density_check.check_motion_density(
            {"duration_s": 40.0, "cold_open_s": 3.2, "presenter": [], "sfx": []},
            seam_ov,
            profile="generic",
        )
        md_text = " ".join(md_fails)
        self.assertIn("callout_c6", md_text)
        self.assertIn("caption30@seam", md_text)

        # 4g: the same seam relocation overlaps a presenter sprite.
        sb_4g = {"shots": [{"from": 12.0, "to": 18.0, "layout": "split"}]}
        ov_4g = [
            {"id": "caption21", "kind": "caption", "x": 144, "y": 1261, "w": 792, "h": 160, "t0": 12.0, "t1": 18.0},
            {"id": "sprite_shot9", "kind": "sprite", "x": 40, "y": 1000, "w": 200, "h": 200, "t0": 12.0, "t1": 18.0},
        ]
        ov = plan_gate.check_sprite_caption_overlap_gate(_inputs(sb_4g, ov_4g))
        self.assertFalse(ov["ok"], ov)
        ov_text = " ".join(f["message"] for f in ov["failures"])
        self.assertIn("sprite_shot9", ov_text)
        self.assertIn("caption21@seam", ov_text)

        # A sprite that ends before the split must not be judged against the seam box.
        sb_ok = {"shots": [{"from": 10.8, "to": 22.8, "layout": "split"}]}
        ov_ok = [
            {"id": "cap1", "kind": "caption", "x": 144, "y": 1300, "w": 792, "h": 160, "t0": 3.2, "t1": 37.0},
            {"id": "spr1", "kind": "sprite", "x": 40, "y": 1080, "w": 200, "h": 200, "t0": 3.2, "t1": 10.0},
        ]
        self.assertTrue(plan_gate.check_sprite_caption_overlap_gate(_inputs(sb_ok, ov_ok))["ok"])

    def test_dropout_scan_flags_bottom_left_edge_span(self) -> None:
        sys.path.insert(0, str(ROOT / "skills/video-matting-flicker-free/scripts"))
        import matte_dropout_scan as scan

        frames = []
        for i in range(40):
            alpha = np.full((64, 64), 220, dtype=np.uint8)
            if i in (16, 17, 18):
                alpha[48:, :16] = 0
            frames.append(alpha)
        report = scan.scan_alpha_frames(frames)
        flagged = {row["frame"] for row in report["flags"] if row["region"] == "bottom_left"}
        self.assertTrue({16, 17, 18}.issubset(flagged), report)
        self.assertTrue(report["edge_cluster"])

    def test_render_scripts_do_not_hardcode_tmp_scratch(self) -> None:
        roots = [ROOT / "skills", ROOT / "shared" / "scripts"]
        hits = []
        for base in roots:
            for path in base.rglob("*"):
                if path.suffix not in {".sh", ".py"} or not path.is_file():
                    continue
                text = path.read_text(encoding="utf-8", errors="ignore")
                if "TMPDIR=/tmp" in text or 'TMPDIR="/tmp' in text or "TMPDIR='/tmp" in text:
                    hits.append(str(path.relative_to(ROOT)))
        self.assertEqual(hits, [])

    def test_repair_helper_closes_debris(self) -> None:
        arr = np.zeros((16, 16, 4), dtype=np.uint8)
        arr[4:12, 4:12] = (20, 40, 80, 255)
        arr[7, 7] = (20, 40, 80, 0)
        fixed = repair.repair_rgba(arr)
        self.assertEqual(int(fixed[7, 7, 3]), 255)


if __name__ == "__main__":
    unittest.main()
