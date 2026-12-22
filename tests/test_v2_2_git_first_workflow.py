#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from overlay_support import overlay_path
from unittest import mock
from PIL import Image, ImageDraw

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "shared/scripts"))

import gdrive_episode_lifecycle as lifecycle
import prepare_episode_media as media


class TestFormulaV9PrivateGitWorkflow(unittest.TestCase):
    def test_all_skills_tracked_in_private_repo(self) -> None:
        self.assertTrue((REPO_ROOT / "SKILL.md").is_file(), "Missing root video-producer SKILL.md")
        self.assertIn("name: video-producer", (REPO_ROOT / "SKILL.md").read_text(encoding="utf-8"))
        expected = {
            "shorts-producer",
            "brand-overlay-loader",
            "presenter-plate-cleanup",
        }
        for sk in expected:
            skill_md = REPO_ROOT / "skills" / sk / "SKILL.md"
            self.assertTrue(skill_md.is_file(), f"Missing tracked skill: {skill_md}")

    def test_zero_oauth_or_pat_secrets_tracked_in_repo(self) -> None:
        forbidden_patterns = ("GOCSPX-", "ghp_", "github_pat_", "gdrive_desktop_client_secret.json")
        for p in REPO_ROOT.rglob("*"):
            if not p.is_file() or ".git" in p.parts or p.name == "test_v2_2_git_first_workflow.py":
                continue
            self.assertNotIn("client_secret", p.name.lower(), f"Forbidden secret filename: {p}")
            if p.suffix.lower() in {".py", ".md", ".json", ".sh", ".tsx", ".toml", ".yml", ".yaml"}:
                txt = p.read_text(encoding="utf-8", errors="ignore")
                for pat in forbidden_patterns:
                    self.assertNotIn(pat, txt, f"Secret token {pat} leaked in {p}")

    def test_closed_hole_and_warm_glow_chroma_key(self) -> None:
        # Draw a red ring with an enclosed #FF00FF center hole + warm red/magenta outer halo
        im = Image.new("RGBA", (64, 64), (255, 0, 255, 255))
        dr = ImageDraw.Draw(im)
        dr.ellipse((10, 10, 54, 54), fill=(255, 40, 175, 255))  # warm glow over magenta
        dr.ellipse((16, 16, 48, 48), fill=(210, 28, 36, 255))   # solid red ring
        dr.ellipse((26, 26, 38, 38), fill=(255, 0, 255, 255))   # enclosed interior #FF00FF cutout!
        out = media.chroma_key_strict_ff00ff(im, unmix_glow="warm")
        # Outer background transparent
        self.assertEqual(out.getpixel((2, 2))[3], 0)
        # Enclosed center hole MUST also be 100% transparent (closed-hole fix!)
        self.assertEqual(out.getpixel((32, 32))[3], 0)
        # Solid red ring stays opaque crimson without blue spill
        rr, rg, rb, ra = out.getpixel((20, 32))
        self.assertGreater(ra, 240)
        self.assertGreater(rr, 180)
        self.assertLess(rb, 95)

    def test_legacy_drive_package_matcher_and_trash_spec(self) -> None:
        self.assertTrue(lifecycle.is_legacy_drive_package_name("omg_portable_skill_package_v8.zip"))
        self.assertTrue(lifecycle.is_legacy_drive_package_name("omg_portable_skill_package_v7_3.superseded"))
        self.assertTrue(lifecycle.is_legacy_drive_package_name("omg_control_all_in_one_v8.zip"))
        self.assertTrue(lifecycle.is_legacy_drive_package_name("_TRASH_ME_superseded_packages"))
        self.assertFalse(lifecycle.is_legacy_drive_package_name("controlbui_021347_2.mp4"))
        self.assertFalse(lifecycle.is_legacy_drive_package_name("retro - Control Short (v1 final).mp4"))
        spec = lifecycle.build_trash_request_spec("https://drive.google.com/drive/folders/EXAMPLE_DRIVE_FOLDER_ID_000000000")
        self.assertEqual(spec["method"], "PATCH")
        self.assertEqual(spec["body"], {"trashed": True})

    def test_git_episode_overlay_stages_control_pack(self) -> None:
        overlay_path('episodes/control-oldest-house')
        with tempfile.TemporaryDirectory() as td:
            res = lifecycle.overlay_git_episode_workspace(Path(td), REPO_ROOT, episode_slug="control-oldest-house")
            self.assertTrue((Path(td) / "episode/data/episode_config.json").is_file())
            self.assertTrue((Path(td) / "shared/scripts/gdrive_episode_lifecycle.py").is_file())
            cfg = json.loads((Path(td) / "episode/data/episode_config.json").read_text(encoding="utf-8"))
            self.assertEqual(cfg["gameTitleEn"], "CONTROL")
            self.assertNotIn("Remedy Entertainment", cfg["logoPolicy"]["allowedLogos"])

    def test_lifecycle_dry_run_and_non_temp_cleanup_safety(self) -> None:
        class _FakeClient:
            def __init__(self) -> None:
                self.mutations: list[str] = []

            def list_children(self, folder_id: str) -> list[dict[str, str]]:
                if folder_id == "root-omg":
                    return [{"id": "pkg-1", "name": "omg_portable_skill_package_v8.zip", "mimeType": "application/zip"}]
                return [
                    {"id": "doc-1", "name": "Script", "mimeType": "application/vnd.google-apps.document"},
                    {"id": "vid-1", "name": "cam_raw.mp4", "mimeType": "video/mp4"},
                ]

            def trash_file(self, file_id: str) -> dict[str, object]:
                self.mutations.append(f"trash:{file_id}")
                return {"id": file_id, "trashed": True}

            def export_doc_text(self, *_a: object, **_k: object) -> None:
                self.mutations.append("export")

            def download_binary(self, *_a: object, **_k: object) -> None:
                self.mutations.append("download")

            def upload_resumable(self, *_a: object, **_k: object) -> dict[str, str]:
                self.mutations.append("upload")
                return {"name": "out.mp4"}

            def prefix_folder_name(self, *_a: object, **_k: object) -> dict[str, str]:
                self.mutations.append("rename")
                return {"name": "(Done) Ep"}

        fake = _FakeClient()
        omg_root_id = "1AbCdEfGhIjKlMnOpQr"
        ep_folder_id = "1XyZaBcDeFgHiJkLmNo"

        class _IdAwareClient(_FakeClient):
            def list_children(self, folder_id: str) -> list[dict[str, str]]:
                if folder_id == omg_root_id:
                    return [{"id": "pkg-1", "name": "omg_portable_skill_package_v8.zip", "mimeType": "application/zip"}]
                return [
                    {"id": "doc-1", "name": "Script", "mimeType": "application/vnd.google-apps.document"},
                    {"id": "vid-1", "name": "cam_raw.mp4", "mimeType": "video/mp4"},
                ]

        fake = _IdAwareClient()
        purge_res = lifecycle.purge_drive_skill_packages(fake, omg_root_id=omg_root_id, dry_run=True)
        self.assertTrue(purge_res["dryRun"])
        self.assertEqual(purge_res["wouldTrashCount"], len(lifecycle.KNOWN_QUARANTINE_IDS) + 1)

        with tempfile.TemporaryDirectory() as td:
            wdir = Path(td) / "ep_work"
            (wdir / "output").mkdir(parents=True, exist_ok=True)
            (wdir / "output/final.mp4").write_bytes(b"mp4")
            pull_res = lifecycle.pull_raw_episode_from_drive(fake, ep_folder_id, wdir, omg_root_id=omg_root_id, dry_run=True)
            self.assertTrue(pull_res["dryRun"])
            self.assertEqual(len(pull_res["wouldDownload"]), 2)

            comp_dry = lifecycle.complete_episode_workspace(fake, ep_folder_id, wdir, cleanup=True, dry_run=True)
            self.assertTrue(comp_dry["dryRun"])
            self.assertEqual(comp_dry["wouldUpload"], ["final.mp4"])
            self.assertEqual(fake.mutations, [])

            # Non-temp workdir must NEVER be deleted even with cleanup=True
            # a clone under /tmp makes REPO_ROOT a temp dir; then use a directory outside the temp dir (Orchestrator round 9 P2)
            base = REPO_ROOT if not REPO_ROOT.resolve().is_relative_to(Path(tempfile.gettempdir()).resolve()) else Path.home()
            repo_sub = base / ".tmp_test_non_temp_cleanup_guard"
            repo_sub.mkdir(parents=True, exist_ok=True)
            try:
                comp_real = lifecycle.complete_episode_workspace(fake, ep_folder_id, repo_sub, cleanup=True, dry_run=False)
                self.assertTrue(repo_sub.is_dir())
                self.assertFalse(comp_real["cleanedTemp"])
                self.assertTrue(comp_real["cleanupSkipped"])
            finally:
                repo_sub.rmdir()

            out_buf = io.StringIO()
            with mock.patch.object(lifecycle, "resolve_access_token", return_value="fake-tok"), \
                 mock.patch.object(lifecycle, "DriveClient", return_value=fake), \
                 contextlib.redirect_stdout(out_buf):
                rc = lifecycle.main(["purge-packages", "--retro-root", omg_root_id, "--dry-run"])
            self.assertEqual(rc, 0)
            self.assertTrue(json.loads(out_buf.getvalue())["dryRun"])


if __name__ == "__main__":
    unittest.main()
