#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Unit tests for scripts.render_undo_and_swarm_worktree."""
from __future__ import annotations

import json
import os
import signal
import stat
import sys
import tempfile
import time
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
            os.chmod(st / "timeline.json", 0o644)
            (st / "cap.srt").write_text("1\n00:00:00,000 --> 00:00:01,000\nhi\n", "utf-8")
            (st / "plate.mp4").write_bytes(b"VIDEO")
            (st / ".env").write_text("DUMMY=1", "utf-8")
            for sec_name in (
                "client_secret.json",
                "oauth_token.json",
                "secrets.yaml",
                "secrets.yml",
                "aws_credentials.json",
                "refresh_token.json",
                "service_account.json",
                "prod.env.txt",
                "id_ed25519",
            ):
                (st / sec_name).write_text("placeholder", "utf-8")
            (st / "secret.pfx").write_bytes(b"PFX")
            snap = mod.snapshot_stage_files(st, store)
            self.assertEqual(sorted(snap.files), ["cap.srt", "timeline.json"])
            self.assertIn("secrets.yaml", snap.skipped_forbidden)
            self.assertIn("service_account.json", snap.skipped_forbidden)
            self.assertIn("prod.env.txt", snap.skipped_forbidden)
            self.assertEqual(stat.S_IMODE(os.stat(snap.manifest_path).st_mode), 0o600)
            (st / "timeline.json").write_text('{"v":99}', "utf-8")
            (st / "cap.srt").unlink()
            (st / "extra.txt").write_text("junk", "utf-8")
            (st / "untracked_secret.json").write_text("{}", "utf-8")
            res = mod.rollback_stage_files(Path(snap.manifest_path), expected_stage_dir=st)
            self.assertEqual(sorted(res["restored"]), ["cap.srt", "timeline.json"])
            self.assertEqual(res["deleted_untracked"], ["extra.txt"])
            self.assertEqual(res["skipped"], [])
            self.assertTrue((st / "plate.mp4").exists() and (st / ".env").exists())
            self.assertTrue((st / "secrets.yaml").exists() and (st / "untracked_secret.json").exists())
            self.assertEqual((st / "timeline.json").read_text("utf-8"), '{"v":1}')
            self.assertEqual(stat.S_IMODE(os.stat(st / "timeline.json").st_mode), 0o644)

    def test_snapshot_and_rollback_refuse_symlinks_dotgit_nested_store_and_tampering(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            st = root / "stage"
            store = root / "store"
            victim = root / "victim"
            outside = root / "outside.txt"
            st.mkdir()
            victim.mkdir()
            (victim / "notes.md").write_text("keep", "utf-8")
            outside.write_text("outside", "utf-8")
            (st / "ok.txt").write_text("clean", "utf-8")
            (st / "link.txt").symlink_to(outside)

            with self.assertRaises(ValueError):
                mod.snapshot_stage_files(st, root / ".git" / "undo")
            with self.assertRaises(ValueError):
                mod.snapshot_stage_files(st, st)
            with self.assertRaises(ValueError):
                mod.snapshot_stage_files(st, st / "nested_store")

            store.mkdir(mode=0o755)
            os.chmod(store, 0o755)
            snap = mod.snapshot_stage_files(st, store)
            self.assertEqual(stat.S_IMODE(os.stat(store).st_mode), 0o755)
            self.assertEqual(list(snap.files), ["ok.txt"])

            mod.rollback_stage_files(Path(snap.manifest_path))
            self.assertTrue((st / "link.txt").is_symlink() and outside.exists())

            mpath = Path(snap.manifest_path)
            orig = json.loads(mpath.read_text("utf-8"))

            # Empty stage_dir must fail closed instead of resolving to CWD.
            empty_stage = dict(orig, stage_dir="", files={})
            mpath.write_text(json.dumps(empty_stage), "utf-8")
            with self.assertRaises(ValueError):
                mod.rollback_stage_files(mpath)

            # Tampered stage_dir refused when expected_stage_dir is supplied.
            tampered_stage = dict(orig, stage_dir=str(victim), files={})
            mpath.write_text(json.dumps(tampered_stage), "utf-8")
            with self.assertRaises(ValueError):
                mod.rollback_stage_files(mpath, expected_stage_dir=st)
            self.assertTrue((victim / "notes.md").exists())

            # Non-canonical manifest key a/./b.txt must fail closed, never delete a/b.txt.
            (st / "a").mkdir()
            (st / "a" / "b.txt").write_text("keep", "utf-8")
            tampered_rel = dict(orig, files={"a/./b.txt": orig["files"]["ok.txt"]})
            mpath.write_text(json.dumps(tampered_rel), "utf-8")
            with self.assertRaises(ValueError):
                mod.rollback_stage_files(mpath)
            self.assertTrue((st / "a" / "b.txt").exists())

            # Tampered digest traversal must fail closed.
            tampered_digest = dict(orig, files={"ok.txt": "../../etc/passwd"})
            mpath.write_text(json.dumps(tampered_digest), "utf-8")
            with self.assertRaises(ValueError):
                mod.rollback_stage_files(mpath)

            # Loose manifest permissions must fail closed.
            mpath.write_text(json.dumps(orig), "utf-8")
            os.chmod(mpath, 0o644)
            with self.assertRaises(PermissionError):
                mod.rollback_stage_files(mpath)

            # Symlink checkpoint must fail closed.
            cp_link = root / "cp_link.json"
            cp_link.symlink_to(outside)
            with self.assertRaises(PermissionError):
                mod.load_stage_checkpoint(cp_link, "cloud-cpu")

    def test_snapshot_preserves_oversized_text_skips_fifo_and_verifies_blob(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            st = Path(tmp) / "stage"
            store = Path(tmp) / "store"
            st.mkdir()
            (st / "small.txt").write_text("ok", "utf-8")
            (st / "huge.txt").write_bytes(b"x" * (mod.MAX_BLOB_BYTES + 1))
            has_fifo = hasattr(os, "mkfifo")
            if has_fifo:
                os.mkfifo(st / "pipe.txt")
            snap = mod.snapshot_stage_files(st, store)
            self.assertEqual(list(snap.files), ["small.txt"])
            res = mod.rollback_stage_files(Path(snap.manifest_path))
            self.assertEqual(res["deleted_untracked"], [])
            self.assertTrue((st / "huge.txt").exists())
            if has_fifo:
                self.assertTrue((st / "pipe.txt").exists())

            digest = snap.files["small.txt"]
            blob = Path(snap.manifest_path).parent / "blobs" / digest
            blob.write_bytes(b"corrupted")
            (st / "small.txt").unlink()
            with self.assertRaises(ValueError):
                mod.rollback_stage_files(Path(snap.manifest_path))

    def test_sigint_checkpoint_0600_redacted_linear_and_schema_checked(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cp = Path(tmp) / "stage.ckpt.json"
            fake_pem = "-----BEGIN " + "PGP PRIVATE KEY BLOCK-----\nMIIE\n-----END " + "PGP PRIVATE KEY BLOCK-----"
            fake_ghp = "gh" + "p_" + ("a" * 20)
            fake_tok = "tok" + "en"
            fake_pw = "pass" + "word"
            fake_api = "api_" + "key"
            fake_aws = "AWS_" + "SECRET_ACCESS_KEY"
            fake_skl = "sk_" + "live_" + ("z" * 16)
            w = mod.write_stage_checkpoint(
                cp,
                stage_name=f"s4 {fake_tok}={'dummy' + 'val1234'}",
                runtime_profile="workstation-gpu",
                completed_steps=["task-description-long-name", "disk-usage-checkpoint-step", f"step {fake_ghp}"],
                exit_code=130,
                notes=(
                    f"{'Bea' + 'rer'} {'abcd1234' + 'efgh5678'} {'Bas' + 'ic'} {'YWJjZGVm' + 'Z2hpamts'} "
                    f'{{"{fake_api}": "{"dummy" + "secret99"}"}} {fake_pw}="my multi word phrase" '
                    f"{fake_aws}={'dummy' + 'awsval99'} {fake_skl} {'https://'}:{'empty' + 'pw99'}@example.com {fake_pem}"
                ),
            )
            self.assertEqual(w["exit_code"], 130)
            self.assertNotIn("dummyval1234", str(w["stage_name"]))
            self.assertIn("task-description-long-name", w["completed_steps"])
            self.assertIn("disk-usage-checkpoint-step", w["completed_steps"])
            self.assertNotIn(fake_ghp, str(w["completed_steps"]))
            for leaked in ("dummysecret99", "multi word phrase", "dummyawsval99", fake_skl, "emptypw99", "MIIE", "YWJjZGVmZ2hpamts"):
                self.assertNotIn(leaked, str(w["notes"]))
            self.assertEqual(stat.S_IMODE(os.stat(cp).st_mode), 0o600)
            self.assertEqual(mod.load_stage_checkpoint(cp, "cloud-cpu")["resumed_on"], "cloud-cpu")

            # Linear time on repeated unclosed PEM headers (no ReDoS).
            t0 = time.monotonic()
            out = mod.redact_secrets(("-----BEGIN " + "PRIVATE KEY-----") * 2000)
            self.assertIn("[REDACTED_PRIVATE_KEY]", out)
            self.assertLess(time.monotonic() - t0, 0.5)

            # Empty schema and float exit_code rejected.
            bad_cp = Path(tmp) / "bad.ckpt.json"
            bad_cp.write_text("{}", "utf-8")
            os.chmod(bad_cp, 0o600)
            with self.assertRaises(ValueError):
                mod.load_stage_checkpoint(bad_cp, "cloud-cpu")
            bad_cp.write_text(
                json.dumps({"stage_name": "s", "runtime_profile": "workstation-gpu", "completed_steps": [], "exit_code": 130.0}),
                "utf-8",
            )
            with self.assertRaises(ValueError):
                mod.load_stage_checkpoint(bad_cp, "cloud-cpu")

            # install_sigint_handler invokes callback or raises SystemExit(130).
            prev = signal.getsignal(signal.SIGINT)
            try:
                called: list[str] = []
                mod.install_sigint_handler(lambda: called.append("yes"))
                h = signal.getsignal(signal.SIGINT)
                assert callable(h)
                h(signal.SIGINT, None)
                self.assertEqual(called, ["yes"])

                mod.install_sigint_handler(None)
                h_exit = signal.getsignal(signal.SIGINT)
                assert callable(h_exit)
                with self.assertRaises(SystemExit) as ctx:
                    h_exit(signal.SIGINT, None)
                self.assertEqual(ctx.exception.code, 130)
            finally:
                signal.signal(signal.SIGINT, prev)

            os.chmod(cp, 0o644)
            with self.assertRaises(PermissionError):
                mod.load_stage_checkpoint(cp, "cloud-cpu")
            with self.assertRaises(ValueError):
                mod.write_stage_checkpoint(cp, stage_name="s4", runtime_profile="invalid-rt", completed_steps=[])

    def test_swarm_planner_unique_ro_assets_ref_safety_and_floors(self) -> None:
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
                max_concurrency=2,
            )
            self.assertNotEqual(plans[0].branch_name, plans[1].branch_name)
            self.assertTrue(
                all(
                    p.shared_assets_mode == "ro" and p.media_duplication_bytes == 0 and not p.auto_approve
                    for p in plans
                )
            )
            for bad_branch in (
                "forge-task-1",
                "FORGE-TASK-1",
                "Task-1",
                "@",
                "--upload-pack=evil",
                "-D",
                "foo.lock",
                "foo.LOCK",
                "swarm/a@{0}",
                "swarm/a\u202eb",
                "a^b~1",
                "main",
                "HEAD",
                "a:b",
                "a*b",
                "foo/",
                "foo//bar",
            ):
                with self.assertRaises(ValueError, msg=bad_branch):
                    mod.plan_swarm_worktrees(
                        r / "wt",
                        assets,
                        ["v1"],
                        free_disk_bytes=10**10,
                        branch_override={"v1": bad_branch},
                    )
            for bad_rid in ("", "-exec", "../escape"):
                with self.assertRaises(ValueError, msg=bad_rid):
                    mod.plan_swarm_worktrees(r / "wt", assets, ["v1"], run_id=bad_rid, free_disk_bytes=10**10)
            with self.assertRaises(ValueError):
                mod.plan_swarm_worktrees(r / "wt", assets, ["a", "A"], run_id="r26", free_disk_bytes=10**10)
            # D/F prefix collisions with existing_branches (including refs/heads/).
            with self.assertRaises(ValueError):
                mod.plan_swarm_worktrees(
                    r / "wt",
                    assets,
                    ["v1"],
                    run_id="r26",
                    free_disk_bytes=10**10,
                    existing_branches=["refs/heads/swarm/r26"],
                )
            with self.assertRaises(ValueError):
                mod.plan_swarm_worktrees(
                    r / "wt",
                    assets,
                    ["v1"],
                    run_id="r26",
                    free_disk_bytes=10**10,
                    existing_branches=["swarm/r26/v1/extra"],
                )
            with self.assertRaises(ValueError):
                mod.plan_swarm_worktrees(
                    r / "wt",
                    assets,
                    ["v1", "v2", "v3"],
                    free_disk_bytes=10**10,
                    max_concurrency=2,
                )
            with self.assertRaises(ValueError):
                mod.plan_swarm_worktrees(assets, assets, ["v1"], run_id="r26", free_disk_bytes=10**10)
            with self.assertRaises(FileNotFoundError):
                mod.plan_swarm_worktrees(r / "wt", r / "missing", ["v1"], free_disk_bytes=10**10)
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
