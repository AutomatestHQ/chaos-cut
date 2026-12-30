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
from unittest import mock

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

    def test_load_workstation_limits_derives_from_house_standards(self) -> None:
        limits = mod.load_workstation_limits()
        self.assertEqual(
            limits["vram_gate_mib"],
            int(round(limits["peak_ceiling_gb"] * limits["gate_mib_per_gb"])),
        )
        self.assertEqual(
            limits["vram_guard_mib"],
            int(round(limits["vram_gate_mib"] - limits["guard_margin_mib"])),
        )
        self.assertEqual(
            limits["gpu_vram_ceiling_mib"],
            int(round(limits["gpu_vram_gb"] * 1024)),
        )
        self.assertLess(limits["resume_c"], limits["pause_c"])
        self.assertLess(limits["pause_c"], limits["abort_c"])

        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "bad.json"
            bad.write_text('{"workstation": {}}', "utf-8")
            with self.assertRaises(KeyError):
                mod.load_workstation_limits(bad)

            non_finite = Path(tmp) / "bad2.json"
            non_finite.write_text(
                json.dumps(
                    {
                        "workstation": {
                            "gpu_vram_gb": True,
                            "vram": {"peak_ceiling_gb": 4.8, "gate_mib_per_gb": 993.3, "guard_margin_mib": 28},
                            "thermal": {"pause_c": 89, "resume_c": 82, "abort_c": 94, "workers_when_shared": 3},
                        }
                    }
                ),
                "utf-8",
            )
            with self.assertRaises(ValueError):
                mod.load_workstation_limits(non_finite)

    def test_verify_companion_services_undisturbed(self) -> None:
        self.assertEqual(
            mod.RESIDENT_COMPANION_SERVICES,
            frozenset({"chaos-vr-companion", "chaos-terminal", "chaos-control-desktop", "chaos-hub-tunnel"}),
        )
        before = {
            "chaos-vr-companion.service": {"state": "active", "pid": 101},
            "chaos-terminal": {"active": True, "pid": 102},
            "chaos-control-desktop": {"state": "active", "pid": 103},
            "chaos-hub-tunnel.service": {"state": "active", "pid": 104},
            "unrelated-job": {"state": "active", "pid": 200},
        }
        ok = mod.verify_companion_services_undisturbed(
            before,
            dict(before, **{"unrelated-job": {"state": "inactive", "pid": None}}),
            planned_stop_services=("unrelated-job.service",),
        )
        self.assertTrue(ok["ok"])
        self.assertEqual(ok["refused_stops"], [])
        self.assertEqual(ok["disturbed"], [])

        refused = mod.verify_companion_services_undisturbed(
            before,
            planned_stop_services=("chaos-hub-tunnel.service", "chaos-terminal"),
        )
        self.assertFalse(refused["ok"])
        self.assertEqual(refused["refused_stops"], ["chaos-hub-tunnel", "chaos-terminal"])
        self.assertIn("protected_companion_service_stop_refused", refused["reasons"])

        dropped = dict(before)
        dropped["chaos-vr-companion.service"] = {"state": "inactive", "pid": None}
        dropped["chaos-control-desktop"] = {"state": "active", "pid": 999}
        res = mod.verify_companion_services_undisturbed(before, dropped)
        self.assertFalse(res["ok"])
        self.assertIn("protected_companion_service_disturbed", res["reasons"])
        disturbed_map = {d["service"]: d["reason"] for d in res["disturbed"]}
        self.assertEqual(disturbed_map["chaos-vr-companion"], "stopped_or_inactive")
        self.assertEqual(disturbed_map["chaos-control-desktop"], "pid_changed")

    def test_check_gpu_preflight_fail_closed_matrix(self) -> None:
        lim = mod.load_workstation_limits()
        total = lim["gpu_vram_ceiling_mib"]
        ok = mod.check_gpu_preflight(
            vram_total_mib=total,
            vram_used_mib=1000,
            requested_vram_mib=2000,
            cpu_temp_c=lim["resume_c"] - 5,
            gpu_temp_c=lim["resume_c"] - 10,
        )
        self.assertTrue(ok["ok"])
        self.assertEqual(ok["reasons"], [])

        # Missing / bool / NaN / inf / negative / non-positive values fail closed.
        for kw in (
            dict(vram_total_mib=None, vram_used_mib=100, requested_vram_mib=500, cpu_temp_c=50, gpu_temp_c=50),
            dict(vram_total_mib=total, vram_used_mib=float("nan"), requested_vram_mib=500, cpu_temp_c=50, gpu_temp_c=50),
            dict(vram_total_mib=total, vram_used_mib=100, requested_vram_mib=500, cpu_temp_c=float("inf"), gpu_temp_c=50),
            dict(vram_total_mib=total, vram_used_mib=100, requested_vram_mib=500, cpu_temp_c=True, gpu_temp_c=50),
            dict(vram_total_mib=total, vram_used_mib=-1, requested_vram_mib=500, cpu_temp_c=50, gpu_temp_c=50),
            dict(vram_total_mib=total, vram_used_mib=100, requested_vram_mib=0, cpu_temp_c=50, gpu_temp_c=50),
            dict(vram_total_mib=0, vram_used_mib=0, requested_vram_mib=500, cpu_temp_c=50, gpu_temp_c=50),
        ):
            r = mod.check_gpu_preflight(**kw)
            self.assertFalse(r["ok"], kw)
            self.assertTrue(any(x.startswith("invalid_telemetry:") for x in r["reasons"]), r)

        # VRAM guard exceeded, total exceeded, and ceiling exceeded.
        over_guard = mod.check_gpu_preflight(
            vram_total_mib=total,
            vram_used_mib=lim["vram_guard_mib"],
            requested_vram_mib=10,
            cpu_temp_c=50,
            gpu_temp_c=50,
        )
        self.assertFalse(over_guard["ok"])
        self.assertIn("vram_guard_exceeded", over_guard["reasons"])

        over_ceiling = mod.check_gpu_preflight(
            vram_total_mib=total + 2048,
            vram_used_mib=total,
            requested_vram_mib=512,
            cpu_temp_c=50,
            gpu_temp_c=50,
        )
        self.assertFalse(over_ceiling["ok"])
        self.assertIn("gpu_vram_ceiling_exceeded", over_ceiling["reasons"])

        over_total = mod.check_gpu_preflight(
            vram_total_mib=2048,
            vram_used_mib=1500,
            requested_vram_mib=800,
            cpu_temp_c=50,
            gpu_temp_c=50,
        )
        self.assertFalse(over_total["ok"])
        self.assertIn("vram_total_exceeded", over_total["reasons"])

        # Thermal pause and abort thresholds.
        paused = mod.check_gpu_preflight(
            vram_total_mib=total,
            vram_used_mib=500,
            requested_vram_mib=500,
            cpu_temp_c=lim["pause_c"],
            gpu_temp_c=50,
        )
        self.assertFalse(paused["ok"])
        self.assertIn("thermal_pause_threshold_exceeded", paused["reasons"])

        aborted = mod.check_gpu_preflight(
            vram_total_mib=total,
            vram_used_mib=500,
            requested_vram_mib=500,
            cpu_temp_c=50,
            gpu_temp_c=lim["abort_c"],
        )
        self.assertFalse(aborted["ok"])
        self.assertIn("thermal_abort_threshold_exceeded", aborted["reasons"])

        # Decision #7 llama-coder active refusal & explicit opt-in override.
        lc_refused = mod.check_gpu_preflight(
            vram_total_mib=total,
            vram_used_mib=500,
            requested_vram_mib=500,
            cpu_temp_c=50,
            gpu_temp_c=50,
            llama_coder_active=True,
        )
        self.assertFalse(lc_refused["ok"])
        self.assertIn("llama_coder_active_decision7_violation", lc_refused["reasons"])

        lc_allowed = mod.check_gpu_preflight(
            vram_total_mib=total,
            vram_used_mib=500,
            requested_vram_mib=500,
            cpu_temp_c=50,
            gpu_temp_c=50,
            llama_coder_active=True,
            allow_active_llama_coder=True,
        )
        self.assertTrue(lc_allowed["ok"])

        # Companion stop refusal.
        comp_refused = mod.check_gpu_preflight(
            vram_total_mib=total,
            vram_used_mib=500,
            requested_vram_mib=500,
            cpu_temp_c=50,
            gpu_temp_c=50,
            planned_stop_services=("chaos-hub-tunnel",),
        )
        self.assertFalse(comp_refused["ok"])
        self.assertIn("protected_companion_service_stop_refused", comp_refused["reasons"])

    def test_version_discovery_allocation_and_tamper_detection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            renders = root / "renders"
            self.assertEqual(mod.discover_versions(renders), [])
            self.assertEqual(mod.allocate_next_version(renders), (1, renders / "v1"))

            stage = root / "stage"
            store = root / "store"
            stage.mkdir()
            (stage / "timeline.json").write_text('{"frame":1}', "utf-8")

            tx1 = mod.atomic_render_transaction(
                stage,
                store,
                renders,
                lambda sdir, ver: (sdir / "clip.bin").write_bytes(f"v{ver}".encode("utf-8")),
                stage_name="ep01",
            )
            self.assertTrue(tx1["ok"])
            self.assertEqual(tx1["version"], 1)
            clip_mode = stat.S_IMODE(os.stat(renders / "v1" / "clip.bin").st_mode)
            self.assertEqual(clip_mode & 0o222, 0)
            self.assertEqual(clip_mode & 0o400, 0o400)
            self.assertEqual(stat.S_IMODE(os.stat(renders / "v1" / "manifest.json").st_mode), 0o400)
            self.assertEqual(mod.discover_versions(renders), [1])
            self.assertEqual(mod.allocate_next_version(renders), (2, renders / "v2"))

            verified = mod.verify_immutable_versions(renders, expected_hashes={1: tx1["files"]})
            self.assertTrue(verified["ok"])
            self.assertEqual(verified["versions"], [1])

            # Adding an untrusted extra file fails verification.
            extra = renders / "v1" / "extra.txt"
            extra.write_text("tamper", "utf-8")
            bad_extra = mod.verify_immutable_versions(renders)
            self.assertFalse(bad_extra["ok"])
            extra.unlink()

            # Mutating committed output fails verification.
            clip = renders / "v1" / "clip.bin"
            os.chmod(clip, 0o644)
            clip.write_bytes(b"corrupt")
            bad_hash = mod.verify_immutable_versions(renders)
            self.assertFalse(bad_hash["ok"])

            # Symlink renders_dir refused.
            sym_renders = root / "sym_renders"
            sym_renders.symlink_to(renders)
            with self.assertRaises(PermissionError):
                mod.discover_versions(sym_renders)
            with self.assertRaises(PermissionError):
                mod.allocate_next_version(sym_renders)

    def test_atomic_render_transaction_dry_run_and_disjoint_guards(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            stage = root / "stage"
            store = root / "store"
            renders = root / "renders"
            stage.mkdir()
            (stage / "plan.json").write_text('{"ok":true}', "utf-8")

            dry = mod.atomic_render_transaction(stage, store, renders, dry_run=True)
            self.assertTrue(dry["ok"])
            self.assertTrue(dry["dry_run"])
            self.assertEqual(dry["next_version"], 1)
            self.assertFalse(store.exists())
            self.assertFalse(renders.exists())

            with self.assertRaises(ValueError):
                mod.atomic_render_transaction(stage, store, stage / "renders")
            with self.assertRaises(ValueError):
                mod.atomic_render_transaction(stage, store, root / ".git" / "renders")
            with self.assertRaises(ValueError):
                mod.atomic_render_transaction(stage, store, store / "nested")

            # Empty render output aborts cleanly and rolls back stage changes.
            def _empty_render(_sdir: Path, _ver: int) -> None:
                (stage / "plan.json").write_text('{"dirty":true}', "utf-8")
                (stage / "scratch.txt").write_text("temp", "utf-8")

            with self.assertRaises(mod.RenderTransactionAbortedError) as ctx:
                mod.atomic_render_transaction(stage, store, renders, _empty_render)
            self.assertEqual((stage / "plan.json").read_text("utf-8"), '{"ok":true}')
            self.assertFalse((stage / "scratch.txt").exists())
            self.assertFalse((renders / "v1").exists())
            self.assertEqual(list(renders.glob(".staging-*")), [])
            self.assertIn("plan.json", ctx.exception.rollback["restored"])
            self.assertIn("scratch.txt", ctx.exception.rollback["deleted_untracked"])

    def test_r1_fixes_streaming_large_media_modes_and_noreplace_lock(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            stage = root / "stage"
            store = root / "store"
            renders = root / "renders"
            stage.mkdir()
            (stage / "timeline.json").write_text('{"v":1}', "utf-8")

            large_size = mod.MAX_BLOB_BYTES + 1024 * 1024  # 9 MiB

            def _render_large(sdir: Path, _ver: int) -> None:
                out = sdir / "large.bin"
                with out.open("wb") as fh:
                    fh.seek(large_size - 1)
                    fh.write(b"\x5a")
                os.chmod(out, 0o644)
                priv = sdir / "private.json"
                priv.write_text('{"ok":true}', "utf-8")
                os.chmod(priv, 0o600)

            tx = mod.atomic_render_transaction(stage, store, renders, _render_large, stage_name="large-ep")
            self.assertTrue(tx["ok"])
            self.assertEqual(tx["version"], 1)
            self.assertEqual(stat.S_IMODE(os.stat(renders / "v1" / "manifest.json").st_mode), 0o400)
            self.assertEqual(stat.S_IMODE(os.stat(renders / "v1" / "large.bin").st_mode), 0o444)
            self.assertEqual(stat.S_IMODE(os.stat(renders / "v1" / "private.json").st_mode), 0o400)
            self.assertTrue((renders / ".tx.lock").is_file())
            self.assertEqual(mod.discover_versions(renders), [1])

            verified = mod.verify_immutable_versions(renders, expected_hashes={1: tx["files"]})
            self.assertTrue(verified["ok"], verified["errors"])
            self.assertEqual(verified["versions"], [1])

            # rename_noreplace must refuse to replace an existing directory.
            existing = renders / "dst"
            existing.mkdir()
            (existing / "keep.txt").write_text("safe", "utf-8")
            src = renders / "src"
            src.mkdir()
            (src / "new.txt").write_text("new", "utf-8")
            with self.assertRaises(FileExistsError):
                mod._rename_noreplace_in_dir(renders, "src", "dst")
            self.assertEqual((existing / "keep.txt").read_text("utf-8"), "safe")
            self.assertTrue((src / "new.txt").exists())

    def test_r1_fixes_validation_cleanup_oserror_and_contradictory_states(self) -> None:
        # Bare string and non-str elements rejected in planned_stop_services.
        with self.assertRaises(ValueError):
            mod.verify_companion_services_undisturbed({}, planned_stop_services="chaos-hub-tunnel")
        with self.assertRaises(ValueError):
            mod.verify_companion_services_undisturbed({}, planned_stop_services=[123])  # type: ignore[list-item]
        with self.assertRaises(ValueError):
            mod.check_gpu_preflight(
                vram_total_mib=6144,
                vram_used_mib=500,
                requested_vram_mib=500,
                cpu_temp_c=50,
                gpu_temp_c=50,
                planned_stop_services="chaos-hub-tunnel",
            )

        # Contradictory active/state and duplicate normalized keys rejected.
        with self.assertRaises(ValueError):
            mod.verify_companion_services_undisturbed({"chaos-hub-tunnel": {"active": False, "state": "active"}})
        with self.assertRaises(ValueError):
            mod.verify_companion_services_undisturbed(
                {"chaos-hub-tunnel": {"active": True}, "chaos-hub-tunnel.service": {"active": True}}
            )

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            stage = root / "stage"
            store = root / "store"
            renders = root / "renders"
            ckpt = root / "cleanup-err.ckpt.json"
            stage.mkdir()
            (stage / "plan.json").write_text('{"clean":true}', "utf-8")

            # Bare string inside preflight_telemetry["planned_stop_services"].
            with self.assertRaises(ValueError):
                mod.atomic_render_transaction(
                    stage,
                    store,
                    renders,
                    preflight_telemetry={
                        "vram_total_mib": 6144,
                        "vram_used_mib": 500,
                        "requested_vram_mib": 500,
                        "cpu_temp_c": 50,
                        "gpu_temp_c": 50,
                        "planned_stop_services": "chaos-hub-tunnel",
                    },
                )

            # One-sided companion args rejected when not dry_run.
            with self.assertRaises(ValueError):
                mod.atomic_render_transaction(stage, store, renders, companion_before={"chaos-hub-tunnel": {"active": True}})
            with self.assertRaises(ValueError):
                mod.atomic_render_transaction(stage, store, renders, companion_after_fn=lambda: {})

            # Inverted thermal thresholds and negative guard_margin_mib rejected.
            bad_cfg = root / "bad_limits.json"
            for label, override in (
                ("inverted_thermal", {"thermal": {"pause_c": 80, "resume_c": 85, "abort_c": 94, "workers_when_shared": 3}}),
                ("neg_guard_margin", {"vram": {"peak_ceiling_gb": 4.8, "gate_mib_per_gb": 993.3, "guard_margin_mib": -5}}),
                ("guard_non_positive", {"vram": {"peak_ceiling_gb": 4.8, "gate_mib_per_gb": 993.3, "guard_margin_mib": 99999}}),
                ("zero_workers", {"thermal": {"pause_c": 89, "resume_c": 82, "abort_c": 94, "workers_when_shared": 0}}),
            ):
                base_ws = {
                    "gpu_vram_gb": 6,
                    "vram": {"peak_ceiling_gb": 4.8, "gate_mib_per_gb": 993.3, "guard_margin_mib": 28},
                    "thermal": {"pause_c": 89, "resume_c": 82, "abort_c": 94, "workers_when_shared": 3},
                }
                base_ws.update(override)
                bad_cfg.write_text(json.dumps({"workstation": base_ws}), "utf-8")
                with self.subTest(bad_limits=label):
                    with self.assertRaises(ValueError):
                        mod.load_workstation_limits(bad_cfg)

            # _load_json_arg refuses symlinks and non-object entry values.
            real_json = root / "real.json"
            real_json.write_text('{"svc":{"active":true}}', "utf-8")
            sym_json = root / "sym.json"
            sym_json.symlink_to(real_json)
            with self.assertRaises(PermissionError):
                mod._load_json_arg(str(sym_json))
            with self.assertRaises(ValueError):
                mod._load_json_arg('{"svc":"not-an-object"}')

            # Staging cleanup OSError must not skip rollback, version check, or 0600 checkpoint.
            def _dirty_fail(_sdir: Path, _ver: int) -> None:
                (stage / "plan.json").write_text('{"dirty":true}', "utf-8")
                (stage / "stray.txt").write_text("leftover", "utf-8")
                raise RuntimeError("boom")

            with mock.patch.object(mod, "_remove_staging_dir_safe", side_effect=OSError("simulated EACCES")):
                with self.assertRaises(mod.RenderTransactionAbortedError) as ctx:
                    mod.atomic_render_transaction(
                        stage,
                        store,
                        renders,
                        _dirty_fail,
                        checkpoint_path=ckpt,
                        stage_name="cleanup-err",
                    )

            self.assertEqual((stage / "plan.json").read_text("utf-8"), '{"clean":true}')
            self.assertFalse((stage / "stray.txt").exists())
            self.assertIn("plan.json", ctx.exception.rollback["restored"])
            self.assertIn("stray.txt", ctx.exception.rollback["deleted_untracked"])
            self.assertTrue(ctx.exception.preserved_versions["ok"])
            self.assertIn("staging_cleanup_error", ctx.exception.reason)
            self.assertEqual(stat.S_IMODE(os.stat(ckpt).st_mode), 0o600)
            cp_data = mod.load_stage_checkpoint(ckpt, "cloud-cpu")
            self.assertIn("staging_cleanup_error", str(cp_data["notes"]))

    def test_r2_fixes_strict_bool_pid_type_fcntl_guard_and_merged_stops(self) -> None:
        # Strict bool check for llama_coder_active / allow_active_llama_coder in check_gpu_preflight.
        for kw in (
            dict(llama_coder_active="false"),
            dict(llama_coder_active=1),
            dict(allow_active_llama_coder="false"),
            dict(allow_active_llama_coder=0),
        ):
            with self.subTest(preflight_bool=kw):
                with self.assertRaises(ValueError):
                    mod.check_gpu_preflight(
                        vram_total_mib=6144,
                        vram_used_mib=500,
                        requested_vram_mib=500,
                        cpu_temp_c=50,
                        gpu_temp_c=50,
                        **kw,  # type: ignore[arg-type]
                    )

        # Bool vs int pid (1 vs True) must be treated as pid_changed.
        res = mod.verify_companion_services_undisturbed(
            {"chaos-hub-tunnel": {"state": "active", "pid": 1}},
            {"chaos-hub-tunnel": {"state": "active", "pid": True}},
        )
        self.assertFalse(res["ok"])
        self.assertEqual(res["disturbed"][0]["reason"], "pid_changed")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            stage = root / "stage"
            store = root / "store"
            renders = root / "renders"
            stage.mkdir()
            (stage / "plan.json").write_text('{"ok":true}', "utf-8")

            # Strict bool check inside atomic_render_transaction preflight_telemetry.
            with self.assertRaises(ValueError):
                mod.atomic_render_transaction(
                    stage,
                    store,
                    renders,
                    preflight_telemetry={
                        "vram_total_mib": 6144,
                        "vram_used_mib": 500,
                        "requested_vram_mib": 500,
                        "cpu_temp_c": 50,
                        "gpu_temp_c": 50,
                        "llama_coder_active": True,
                        "allow_active_llama_coder": "false",
                    },
                )

            # Missing fcntl raises NotImplementedError cleanly inside _acquire_tx_lock.
            renders.mkdir()
            with mock.patch.object(mod, "fcntl", None):
                with self.assertRaises(NotImplementedError):
                    mod._acquire_tx_lock(renders)

            # merged_stops passed to post-render verify_companion_services_undisturbed.
            seen_stops: list[tuple[str, ...]] = []
            orig_verify = mod.verify_companion_services_undisturbed

            def _spy_verify(before, after=None, *, planned_stop_services=()):  # type: ignore[no-untyped-def]
                if after is not None:
                    seen_stops.append(tuple(planned_stop_services))
                return orig_verify(before, after, planned_stop_services=planned_stop_services)

            with mock.patch.object(mod, "verify_companion_services_undisturbed", side_effect=_spy_verify):
                mod.atomic_render_transaction(
                    stage,
                    store,
                    renders,
                    lambda sdir, _ver: (sdir / "out.bin").write_bytes(b"ok"),
                    preflight_telemetry={
                        "vram_total_mib": 6144,
                        "vram_used_mib": 500,
                        "requested_vram_mib": 500,
                        "cpu_temp_c": 50,
                        "gpu_temp_c": 50,
                        "planned_stop_services": ["extra-svc"],
                    },
                    companion_before={"chaos-hub-tunnel": {"state": "active", "pid": 42}},
                    companion_after_fn=lambda: {"chaos-hub-tunnel": {"state": "active", "pid": 42}},
                    planned_stop_services=["base-svc"],
                )
            self.assertEqual(seen_stops, [("base-svc", "extra-svc")])


if __name__ == "__main__":
    unittest.main()
