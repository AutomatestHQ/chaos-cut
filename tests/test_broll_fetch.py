#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Tests for shared/scripts/broll_fetch (#58): keyless fetch, Wikimedia & NASA adapters, default fallback order,
1920x1080@60 CFR conform, watermark/logo frame check, CLI entrypoint, licence_log_check and credits.md."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from PIL import Image, ImageDraw

REPO_ROOT = Path(__file__).resolve().parents[1]
BROLL_DIR = REPO_ROOT / "shared/scripts/broll_fetch"
sys.path.insert(0, str(BROLL_DIR))
import broll_api as broll_fetch  # noqa: E402
import broll_conform  # noqa: E402

LICENCE_CHECK = REPO_ROOT / "skills/no-source-documentary-broll/scripts/licence_log_check.py"
HAVE_FF = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))


@unittest.skipUnless(HAVE_FF, "ffmpeg required")
class TestBrollFetch58(unittest.TestCase):
    def setUp(self) -> None:
        base = REPO_ROOT / ".chaos-engine-state" / "logs"
        base.mkdir(parents=True, exist_ok=True)
        self.tmp = Path(tempfile.mkdtemp(prefix="broll-fetch-test-", dir=base))

    def tearDown(self) -> None:
        if self.tmp.exists():
            shutil.rmtree(self.tmp)

    def test_cli_runs_directly_without_import_error(self) -> None:
        r = subprocess.run([sys.executable, str(BROLL_DIR / "broll_cli.py"), "--help"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("--query", r.stdout)

    def test_keyless_end_to_end_passes_licence_log_check_and_writes_credits(self) -> None:
        env_backup = {k: os.environ.pop(k, None) for k in ("PEXELS_API_KEY", "PIXABAY_API_KEY")}
        try:
            self.assertEqual(broll_fetch.broll_fetch_chain(), ["wikimedia", "nasa", "own_cards"])
            self.assertEqual(broll_fetch.broll_fetch_chain(allow_network=False), ["own_cards"])
            out_dir = self.tmp / "project"
            res = broll_fetch.fetch(
                "ci pipeline automation",
                out_dir=out_dir,
                words_illustrated="automated pipeline",
                duration_s=2.0,
                allow_network=False,
            )
            self.assertEqual(res.adapter, "own_cards")
            self.assertTrue(res.file.is_file())
            self.assertTrue(res.frame_check["ok"], res.frame_check)

            # Verify conformed clip is 1920x1080, 60/1 CFR, muted, <= 3.0 s
            pr = json.loads(subprocess.check_output([
                "ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(res.file)
            ], text=True))
            v_streams = [s for s in pr["streams"] if s["codec_type"] == "video"]
            a_streams = [s for s in pr["streams"] if s["codec_type"] == "audio"]
            self.assertEqual(len(v_streams), 1)
            self.assertEqual(len(a_streams), 0, "B-roll must be muted")
            self.assertEqual((v_streams[0]["width"], v_streams[0]["height"]), (1920, 1080))
            self.assertEqual(v_streams[0]["r_frame_rate"], "60/1")
            self.assertLessEqual(float(pr["format"]["duration"]), 3.05)

            # Verify conform never uses minterpolate and enforces <= 3.0 s
            cmd = broll_conform.build_conform_cmd(res.file, self.tmp / "x.mp4", duration_s=3.0)
            self.assertNotIn("minterpolate", " ".join(cmd))
            with self.assertRaises(ValueError):
                broll_conform.build_conform_cmd(res.file, self.tmp / "x.mp4", duration_s=3.5)

            # Write licence outputs and run licence_log_check.py --write-credits
            paths = broll_fetch.write_licence_outputs(out_dir, [res.licence_row])
            self.assertTrue(paths["licences_csv"].is_file())
            self.assertTrue(paths["credits_md"].is_file())
            chk = subprocess.run(
                [sys.executable, str(LICENCE_CHECK), str(out_dir), "--write-credits"],
                capture_output=True, text=True,
            )
            self.assertEqual(chk.returncode, 0, chk.stdout + chk.stderr)
            self.assertIn("PASS", chk.stdout)
        finally:
            for k, v in env_backup.items():
                if v is not None:
                    os.environ[k] = v

    def test_mocked_wikimedia_nasa_and_fallback_chain_with_licence_filter(self) -> None:
        clean_jpg = self.tmp / "clean.jpg"
        Image.new("RGB", (640, 360), (24, 48, 72)).save(clean_jpg)

        def fake_dl(_url: str, dest: Path, **_kw) -> Path:
            shutil.copyfile(clean_jpg, dest)
            return dest

        def fake_wiki_json(_url: str, **_kw) -> dict:
            return {
                "query": {
                    "pages": {
                        "1": {
                            "title": "File:Blocked_NC.jpg",
                            "imageinfo": [{
                                "url": "https://upload.wikimedia.org/blocked.jpg",
                                "extmetadata": {"LicenseShortName": {"value": "CC BY-NC 4.0"}},
                            }],
                        },
                        "2": {
                            "title": "File:Server_Rack.jpg",
                            "imageinfo": [{
                                "url": "https://upload.wikimedia.org/server.jpg",
                                "descriptionurl": "https://commons.wikimedia.org/wiki/File:Server_Rack.jpg",
                                "extmetadata": {
                                    "LicenseShortName": {"value": "CC BY-SA 4.0"},
                                    "Artist": {"value": "<a>Jane Doe</a>"},
                                    "LicenseUrl": {"value": "https://creativecommons.org/licenses/by-sa/4.0/"},
                                },
                            }],
                        },
                    }
                }
            }

        out_dir = self.tmp / "wiki_proj"
        res = broll_fetch.fetch(
            "server rack",
            out_dir=out_dir,
            duration_s=1.0,
            adapters=["wikimedia"],
            http_get_json=fake_wiki_json,
            http_download=fake_dl,
        )
        self.assertEqual(res.adapter, "wikimedia")
        self.assertEqual(res.licence_row["author"], "Jane Doe")
        self.assertEqual(res.licence_row["licence"], "CC BY-SA 4.0")
        broll_fetch.write_licence_outputs(out_dir, [res.licence_row])
        chk = subprocess.run([sys.executable, str(LICENCE_CHECK), str(out_dir)], capture_output=True, text=True)
        self.assertEqual(chk.returncode, 0, chk.stdout + chk.stderr)

        # Default chain falls through empty wikimedia -> hits NASA -> succeeds without falling to own_cards
        def fake_wiki_empty_nasa_ok(url: str, **_kw) -> dict:
            if "wikimedia" in url:
                return {"query": {"pages": {}}}
            return {
                "collection": {
                    "items": [{
                        "data": [{"nasa_id": "PIA00001", "center": "JPL", "title": "Earth Horizon"}],
                        "links": [{"render": "image", "href": "https://images-assets.nasa.gov/image/PIA00001/PIA00001~orig.jpg"}],
                    }]
                }
            }

        nasa_dir = self.tmp / "nasa_proj"
        res_nasa = broll_fetch.fetch(
            "earth horizon",
            out_dir=nasa_dir,
            duration_s=1.0,
            http_get_json=fake_wiki_empty_nasa_ok,
            http_download=fake_dl,
        )
        self.assertEqual(res_nasa.adapter, "nasa")
        self.assertEqual(res_nasa.licence_row["licence"], "Public Domain (NASA)")
        broll_fetch.write_licence_outputs(nasa_dir, [res_nasa.licence_row])
        chk_n = subprocess.run([sys.executable, str(LICENCE_CHECK), str(nasa_dir)], capture_output=True, text=True)
        self.assertEqual(chk_n.returncode, 0, chk_n.stdout + chk_n.stderr)

        # Strict licence_filter rejecting CC0 causes own_cards to refuse cleanly
        with self.assertRaises(RuntimeError):
            broll_fetch.fetch("test", licence_filter=("Public Domain",), out_dir=self.tmp / "strict", allow_network=False)

    def test_frame_check_rejects_corner_logo_and_diagonal_watermark(self) -> None:
        clean = self.tmp / "frame_clean.png"
        Image.new("RGB", (640, 360), (20, 40, 60)).save(clean)
        self.assertTrue(broll_fetch.check_frame_clean(clean)["ok"])

        corner = self.tmp / "frame_corner_logo.png"
        im = Image.new("RGB", (640, 360), (20, 40, 60))
        d = ImageDraw.Draw(im)
        for x in range(520, 630, 4):
            for y in range(295, 350, 4):
                d.rectangle([(x, y), (x + 1, y + 1)], fill=(250, 250, 250))
        im.save(corner)
        r_corner = broll_fetch.check_frame_clean(corner)
        self.assertFalse(r_corner["ok"], r_corner)

        diag = self.tmp / "frame_diag_wm.png"
        im2 = Image.new("RGB", (640, 360), (40, 40, 40))
        d2 = ImageDraw.Draw(im2)
        for off in range(-360, 640, 16):
            d2.line([(off, 0), (off + 360, 360)], fill=(180, 180, 180), width=3)
        im2.save(diag)
        r_diag = broll_fetch.check_frame_clean(diag)
        self.assertFalse(r_diag["ok"], r_diag)


if __name__ == "__main__":
    unittest.main()
