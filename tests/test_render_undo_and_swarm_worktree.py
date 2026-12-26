#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Unit tests for scripts.render_undo_and_swarm_worktree."""
from __future__ import annotations

import json
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts import render_undo_and_swarm_worktree as mod  # noqa: E402


class RenderUndoAndSwarmWorktreeTest(unittest.TestCase):
    def test_snapshot_skips_media_env_and_rolls_back_untracked(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            st = Path(tmp) / "stage"
            store = Path(tmp) / "store"
            st.mkdir()
            (st / "timeline.json").write_text('{"v":1}', "utf-8")
            (st / "cap.srt").write_text("1\n00:00:00,000 --> 00:00:01,000\nhi\n", "utf-8")
            (st / "plate.mp4").write_bytes(b"VIDEO")
            (st / ".env").write_text("API_KEY=placeholder", "utf-8")
            (st / "id_ed25519").write_text("not-a-real-key", "utf-8")
            (st / "secret.pfx").write_bytes(b"PFX")
            snap = mod.snapshot_stage_files(st, store)
            self.assertEqual(sorted(snap.files), ["cap.srt", "timeline.json"])
            self.assertEqual(sorted(snap.skipped_forbidden), [".env", "id_ed25519", "plate.mp4", "secret.pfx"])
            self.assertEqual(stat.S_IMODE(os.stat(snap.manifest_path).st_mode), 0o600)
            (st / "timeline.json").write_text('{"v":99}', "utf-8")
            (st / "cap.srt").unlink()
            (st / "extra.txt").write_text("junk", "utf-8")
            res = mod.rollback_stage_files(Path(snap.manifest_path))
            self.assertEqual(sorted(res["restored"]), ["cap.srt", "timeline.json"])
            self.assertEqual(res["deleted_untracked"], ["extra.txt"])
            self.assertTrue((st / "plate.mp4").exists() and (st / ".env").exists())
            self.assertEqual((st / "timeline.json").read_text("utf-8"), '{"v":1}')

    def test_snapshot_and_rollback_refuse_symlinks_dotgit_and_tampered_manifest(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            st = root / "stage"
            store = root / "store"
            outside = root / "outside.txt"
            st.mkdir()
            outside.write_text("outside", "utf-8")
            (st / "ok.txt").write_text("clean", "utf-8")
            (st / "link.txt").symlink_to(outside)

            with self.assertRaises(ValueError):
                mod.snapshot_stage_files(st, root / ".git" / "undo")

            snap = mod.snapshot_stage_files(st, store)
            self.assertEqual(list(snap.files), ["ok.txt"])

            # Symlink untracked file must never be unlinked during rollback.
            mod.rollback_stage_files(Path(snap.manifest_path))
            self.assertTrue((st / "link.txt").is_symlink() and outside.exists())

            # Tampered digest traversal must fail closed.
            mpath = Path(snap.manifest_path)
            data = json.loads(mpath.read_text("utf-8"))
            data["files"]["ok.txt"] = "../../etc/passwd"
            mpath.write_text(json.dumps(data), "utf-8")
            with self.assertRaises(ValueError):
                mod.rollback_stage_files(mpath)

            # Symlink checkpoint must fail closed.
            cp_link = root / "cp_link.json"
            cp_link.symlink_to(outside)
            with self.assertRaises(PermissionError):
                mod.load_stage_checkpoint(cp_link, "cloud-cpu")

    def test_snapshot_skips_oversized_text_and_verifies_blob_integrity(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            st = Path(tmp) / "stage"
            store = Path(tmp) / "store"
            st.mkdir()
            (st / "small.txt").write_text("ok", "utf-8")
            (st / "huge.txt").write_bytes(b"x" * (mod.MAX_BLOB_BYTES + 1))
            snap = mod.snapshot_stage_files(st, store)
            self.assertEqual(list(snap.files), ["small.txt"])
            digest = snap.files["small.txt"]
            blob = Path(snap.manifest_path).parent / "blobs" / digest
            blob.write_bytes(b"corrupted")
            (st / "small.txt").unlink()
            with self.assertRaises(ValueError):
                mod.rollback_stage_files(Path(snap.manifest_path))

    def test_sigint_checkpoint_0600_redacted_gpu_to_cpu(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cp = Path(tmp) / "stage.ckpt.json"
            fake_key = "-----BEGIN RSA " + "PRIVATE KEY-----\nMIIE\n-----END RSA " + "PRIVATE KEY-----"
            w = mod.write_stage_checkpoint(
                cp,
                stage_name="s4",
                runtime_profile="rog-gpu",
                completed_steps=["ingest", "dereverb"],
                exit_code=130,
                notes=f"Bearer abcd1234efgh5678 API_KEY=supersecret99 {fake_key}",
            )
            self.assertEqual(w["exit_code"], 130)
            self.assertNotIn("supersecret99", str(w["notes"]))
            self.assertNotIn("MIIE", str(w["notes"]))
            self.assertEqual(stat.S_IMODE(os.stat(cp).st_mode), 0o600)
            self.assertEqual(mod.load_stage_checkpoint(cp, "cloud-cpu")["resumed_on"], "cloud-cpu")
            os.chmod(cp, 0o644)
            with self.assertRaises(PermissionError):
                mod.load_stage_checkpoint(cp, "cloud-cpu")
            with self.assertRaises(ValueError):
                mod.write_stage_checkpoint(
                    cp,
                    stage_name="s4",
                    runtime_profile="invalid-rt",
                    completed_steps=[],
                )

    def test_swarm_planner_unique_ro_assets_and_disk_floor(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            r = Path(tmp)
            assets = r / "brand"
            assets.mkdir()
            plans = mod.plan_swarm_worktrees(
                r / "wt",
                assets,
                ["ar-s", "en-s"],
                run_id="r26",
                free_disk_bytes=10**10,
            )
            self.assertNotEqual(plans[0].branch_name, plans[1].branch_name)
            self.assertTrue(
                all(
                    p.shared_assets_mode == "ro" and p.media_duplication_bytes == 0 and not p.auto_approve
                    for p in plans
                )
            )
            with self.assertRaises(ValueError):
                mod.plan_swarm_worktrees(
                    r / "wt",
                    assets,
                    ["v1"],
                    free_disk_bytes=10**10,
                    branch_override={"v1": "forge-task-1"},
                )
            with self.assertRaises(ValueError):
                mod.plan_swarm_worktrees(r / "wt", assets, ["v1"], run_id="../escape", free_disk_bytes=10**10)
            with self.assertRaises(RuntimeError):
                mod.plan_swarm_worktrees(r / "wt", assets, ["v1"], free_disk_bytes=512, min_free_disk_bytes=4096)
            with self.assertRaises(RuntimeError):
                mod.plan_swarm_worktrees(
                    r / "wt",
                    assets,
                    ["v1"],
                    free_disk_bytes=10**10,
                    free_inodes=10,
                    min_free_inodes=100,
                )


if __name__ == "__main__":
    unittest.main()
