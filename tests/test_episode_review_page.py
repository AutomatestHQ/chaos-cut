#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Tests for shared/scripts/episode_review_page.py (#FFM-CUT-E1)."""
from __future__ import annotations

import json
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "shared" / "scripts"))
import episode_review_page as erp  # noqa: E402
import house_standards  # noqa: E402


class TestEpisodeReviewPage(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="review-page-test-"))

    def tearDown(self) -> None:
        if self.tmp.exists():
            shutil.rmtree(self.tmp)

    def test_offline_html_safe_zones_rtl_and_overwrite_guard(self) -> None:
        ep = self.tmp / "ep-demo"
        (ep / "stages").mkdir(parents=True)
        video = ep / "final.mp4"
        video.write_bytes(b"fake-mp4")
        wave = ep / "waveform.png"
        wave.write_bytes(b"fake-png")

        plan = {
            "clips": [
                {"id": "C1", "start_s": 0.0, "end_s": 4.2, "label": "Hook"},
                {"id": "C2", "start_s": 4.2, "end_s": 10.0, "label": "Demo"},
            ],
            "captions": [
                {"id": "T1", "start_s": 0.5, "end_s": 2.4, "lang": "AR/EN", "text": "أهلاً بكم في ChaosCut"},
                {"id": "T2", "start_s": 2.5, "end_s": 4.1, "lang": "EN", "text": "Deterministic 9:16 pipeline"},
            ],
        }
        (ep / "plan.json").write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")
        (ep / "stages" / "master.done.json").write_text(
            json.dumps({"measured": {"integrated_lufs": -14.1, "true_peak_dbtp": -1.6}}),
            encoding="utf-8",
        )

        out_html = erp.write_review_page(ep, video_path=video, waveform_path=wave, orientation="9:16")
        self.assertEqual(out_html, ep / "review" / "index.html")
        content = out_html.read_text(encoding="utf-8")

        # Zero external network URLs
        self.assertIsNone(re.search(r"""(?:src|href)\s*=\s*['"](?:https?:|//)""", content, re.I))
        self.assertNotIn("http://", content)
        self.assertNotIn("https://", content)

        # Safe zones match shared/house-standards.json exactly
        sz = house_standards.get("safe_zones_1080x1920")
        self.assertIn(f'data-top="{sz["top"]}"', content)
        self.assertIn(f'data-bottom="{sz["bottom"]}"', content)
        self.assertIn(f'data-left="{sz["left"]}"', content)
        self.assertIn(f'data-right="{sz["right"]}"', content)

        # RTL/LTR auto-direction and AR/EN cue + multi-mark buttons + loudness header
        self.assertIn('dir="auto"', content)
        self.assertIn("أهلاً بكم في ChaosCut", content)
        self.assertIn('data-mark="C1"', content)
        self.assertIn('data-mark="T1"', content)
        self.assertIn("-14.1 LUFS", content)
        self.assertIn("-1.6 dBTP", content)

        # Overwrite guard refuses without overwrite=True
        with self.assertRaises(FileExistsError):
            erp.write_review_page(ep, video_path=video, orientation="9:16", overwrite=False)

        out2 = erp.write_review_page(ep, video_path=video, orientation="16:9", overwrite=True)
        self.assertIn('data-orientation="16:9"', out2.read_text(encoding="utf-8"))

    def test_csp_xss_url_sanitization_and_dangling_symlink_refusal(self) -> None:
        ep = self.tmp / "ep-sec"
        (ep / "stages").mkdir(parents=True)
        (ep / "review").mkdir(parents=True)
        video = ep / "final.mp4"
        video.write_bytes(b"fake-mp4")

        plan = {
            "clips": [
                {"id": "C1", "start_s": 0.0, "end_s": 1.0, "thumb": "javascript:alert(1)"},
                {"id": "C2", "start_s": 1.0, "end_s": 2.0, "thumb": "  https://evil.example/x.png"},
                {"id": "C3", "start_s": 2.0, "end_s": 3.0, "thumb": "../../escape.png"},
            ],
            "captions": [],
        }
        master = {"measured": {"integrated_lufs": '"><script>alert(1)</script>', "true_peak_dbtp": float("nan")}}
        html_doc = erp.build_review_html(episode_slug="ep-sec", video_rel="../final.mp4", plan=plan, master_stamp=master)
        self.assertIn('http-equiv="Content-Security-Policy"', html_doc)
        self.assertNotIn("<script>alert(1)</script>", html_doc)
        self.assertNotIn("javascript:alert(1)", html_doc)
        self.assertNotIn("evil.example", html_doc)
        self.assertNotIn("../../escape.png", html_doc)

        for bad_url in (
            "javascript:alert(1)",
            "./javascript:alert(1)",
            "./data:text/html,<h1>x</h1>",
            "a/../https://evil.example/x.mp4",
            "%2e%2e/%2e%2e/etc/passwd",
            "%252e%252e/%252e%252e/etc/passwd",
            "\nfinal.mp4",
            "  https://x/a.mp4",
            "//cdn/x.mp4",
            "\\\\srv\\x",
            "/etc/passwd",
            "../../a.mp4",
            "a\nb.mp4",
            ".",
            "..",
        ):
            with self.assertRaises(ValueError, msg=f"Should reject {bad_url!r}"):
                erp._sanitize_local_rel_url(bad_url)

        with self.assertRaises(ValueError):
            erp._fmt_ts(float("nan"))

        dangling = ep / "review" / "index.html"
        dangling.symlink_to(self.tmp / "nonexistent-target.html")
        with self.assertRaises(ValueError):
            erp.write_review_page(ep, video_path=video, overwrite=True)

        # Nested ancestor symlink inside episode dir escaping outside episode root
        outside = self.tmp / "outside_dir"
        outside.mkdir()
        (ep / "sym").symlink_to(outside)
        with self.assertRaises(ValueError):
            erp.write_review_page(ep, video_path=video, out_path=ep / "sym" / "nested" / "index.html", overwrite=True)


if __name__ == "__main__":
    unittest.main()
