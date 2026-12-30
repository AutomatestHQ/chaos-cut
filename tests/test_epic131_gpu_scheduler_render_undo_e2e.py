#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""E2E tests for Epic #131: GPU thermal/VRAM pre-flight, companion protection, and atomic vN rollback."""
from __future__ import annotations

import hashlib
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / "scripts" / "render_undo_and_swarm_worktree.py"
sys.path.insert(0, str(REPO_ROOT))

from scripts import render_undo_and_swarm_worktree as mod  # noqa: E402


def _run_cli(args: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class Epic131GpuSchedulerRenderUndoE2E(unittest.TestCase):
    def setUp(self) -> None:
        self.limits = mod.load_workstation_limits()
        self.total_vram = int(self.limits["gpu_vram_ceiling_mib"])
        self.safe_temp = int(self.limits["resume_c"]) - 10
        self.safe_used = 1024
        self.safe_req = 1536

    def test_e2e_dry_run_makes_zero_disk_mutations(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            stage = root / "stage"
            store = root / "store"
            renders = root / "renders"
            stage.mkdir()
            timeline = stage / "timeline.json"
            timeline.write_text('{"scene":1}\n', encoding="utf-8")
            before_hash = _sha256_file(timeline)

            proc = _run_cli(
                [
                    "render-tx",
                    "--stage-dir",
                    str(stage),
                    "--store-dir",
                    str(store),
                    "--renders-dir",
                    str(renders),
                    "--vram-total-mib",
                    str(self.total_vram),
                    "--vram-used-mib",
                    str(self.safe_used),
                    "--requested-vram-mib",
                    str(self.safe_req),
                    "--cpu-temp-c",
                    str(self.safe_temp),
                    "--gpu-temp-c",
                    str(self.safe_temp),
                    "--dry-run",
                    "--json",
                ]
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            payload = json.loads(proc.stdout)
            self.assertTrue(payload["ok"])
            self.assertTrue(payload["dry_run"])
            self.assertEqual(payload["next_version"], 1)
            self.assertTrue(payload["preflight"]["ok"])
            self.assertFalse(store.exists())
            self.assertFalse(renders.exists())
            self.assertEqual(_sha256_file(timeline), before_hash)

    def test_e2e_commit_v1_then_mid_render_fail_and_keyboard_interrupt_preserve_v1(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            stage = root / "stage"
            store = root / "store"
            renders = root / "renders"
            ckpt = root / "resume.ckpt.json"
            stage.mkdir()
            timeline = stage / "timeline.json"
            captions = stage / "captions.srt"
            timeline.write_text('{"v":1,"cuts":[1,2]}\n', encoding="utf-8")
            captions.write_text("1\n00:00:00,000 --> 00:00:01,500\nhello\n", encoding="utf-8")
            orig_timeline = _sha256_file(timeline)
            orig_captions = _sha256_file(captions)

            # 1) Commit v1 via CLI.
            ok_proc = _run_cli(
                [
                    "render-tx",
                    "--stage-dir",
                    str(stage),
                    "--store-dir",
                    str(store),
                    "--renders-dir",
                    str(renders),
                    "--stage-name",
                    "ep131",
                    "--output-name",
                    "short.bin",
                    "--vram-total-mib",
                    str(self.total_vram),
                    "--vram-used-mib",
                    str(self.safe_used),
                    "--requested-vram-mib",
                    str(self.safe_req),
                    "--cpu-temp-c",
                    str(self.safe_temp),
                    "--gpu-temp-c",
                    str(self.safe_temp),
                    "--json",
                ]
            )
            self.assertEqual(ok_proc.returncode, 0, ok_proc.stdout + ok_proc.stderr)
            ok_data = json.loads(ok_proc.stdout)
            self.assertEqual(ok_data["version"], 1)
            v1_out = renders / "v1" / "short.bin"
            v1_manifest = renders / "v1" / "manifest.json"
            self.assertTrue(v1_out.is_file() and v1_manifest.is_file())
            v1_out_mode = stat.S_IMODE(os.stat(v1_out).st_mode)
            self.assertEqual(v1_out_mode & 0o222, 0)
            self.assertEqual(v1_out_mode & 0o400, 0o400)
            self.assertEqual(stat.S_IMODE(os.stat(v1_manifest).st_mode), 0o400)
            v1_out_sha = _sha256_file(v1_out)
            v1_manifest_sha = _sha256_file(v1_manifest)

            # 2) Simulated mid-render failure on v2 via CLI.
            fail_proc = _run_cli(
                [
                    "render-tx",
                    "--stage-dir",
                    str(stage),
                    "--store-dir",
                    str(store),
                    "--renders-dir",
                    str(renders),
                    "--checkpoint",
                    str(ckpt),
                    "--stage-name",
                    "ep131-v2-api_key=supersecret1234",
                    "--simulate-fail",
                    "--json",
                ]
            )
            self.assertEqual(fail_proc.returncode, mod.SIGINT_EXIT_CODE, fail_proc.stdout + fail_proc.stderr)
            fail_data = json.loads(fail_proc.stdout)
            self.assertFalse(fail_data["ok"])
            self.assertTrue(fail_data["preserved_versions"]["ok"])
            self.assertEqual(fail_data["preserved_versions"]["versions"], [1])
            self.assertIn(".tx-simulated-dirty.txt", fail_data["rollback"]["deleted_untracked"])
            self.assertFalse((renders / "v2").exists())
            self.assertEqual(list(renders.glob(".staging-*")), [])
            self.assertEqual(_sha256_file(v1_out), v1_out_sha)
            self.assertEqual(_sha256_file(v1_manifest), v1_manifest_sha)
            self.assertEqual(stat.S_IMODE(os.stat(ckpt).st_mode), 0o600)
            ckpt_raw = ckpt.read_text(encoding="utf-8")
            self.assertNotIn("supersecret1234", ckpt_raw)

            # 3) Python KeyboardInterrupt callback during v2 mutating JSON and deleting SRT.
            ckpt_kb = root / "kb.ckpt.json"

            def _interrupt_render(staging_dir: Path, _ver: int) -> None:
                (staging_dir / "half.bin").write_bytes(b"partial")
                timeline.write_text('{"v":999,"corrupt":true}\n', encoding="utf-8")
                captions.unlink()
                (stage / "leftover.txt").write_text("stray\n", encoding="utf-8")
                raise KeyboardInterrupt("user pressed ctrl-c")

            with self.assertRaises(mod.RenderTransactionAbortedError) as ctx:
                mod.atomic_render_transaction(
                    stage,
                    store,
                    renders,
                    _interrupt_render,
                    checkpoint_path=ckpt_kb,
                    stage_name="ep131-kb",
                )

            self.assertEqual(sorted(ctx.exception.rollback["restored"]), ["captions.srt", "timeline.json"])
            self.assertEqual(ctx.exception.rollback["deleted_untracked"], ["leftover.txt"])
            self.assertTrue(ctx.exception.preserved_versions["ok"])
            self.assertEqual(_sha256_file(timeline), orig_timeline)
            self.assertEqual(_sha256_file(captions), orig_captions)
            self.assertFalse((stage / "leftover.txt").exists())
            self.assertFalse((renders / "v2").exists())
            self.assertEqual(list(renders.glob(".staging-*")), [])
            self.assertEqual(stat.S_IMODE(os.stat(ckpt_kb).st_mode), 0o600)
            resumed = mod.load_stage_checkpoint(ckpt_kb, "cloud-cpu")
            self.assertEqual(resumed["exit_code"], mod.SIGINT_EXIT_CODE)

            # 4) Verify-versions CLI confirms v1 intact.
            vv_proc = _run_cli(["verify-versions", "--renders-dir", str(renders), "--json"])
            self.assertEqual(vv_proc.returncode, 0, vv_proc.stdout + vv_proc.stderr)
            vv_data = json.loads(vv_proc.stdout)
            self.assertTrue(vv_data["ok"])
            self.assertEqual(vv_data["versions"], [1])

    def test_e2e_preflight_refuses_thermal_vram_missing_sensor_and_llama_coder(self) -> None:
        cases = [
            (
                "cpu_pause",
                [
                    "--vram-total-mib", str(self.total_vram),
                    "--vram-used-mib", str(self.safe_used),
                    "--requested-vram-mib", str(self.safe_req),
                    "--cpu-temp-c", str(self.limits["pause_c"]),
                    "--gpu-temp-c", str(self.safe_temp),
                ],
                "thermal_pause_threshold_exceeded",
            ),
            (
                "gpu_abort",
                [
                    "--vram-total-mib", str(self.total_vram),
                    "--vram-used-mib", str(self.safe_used),
                    "--requested-vram-mib", str(self.safe_req),
                    "--cpu-temp-c", str(self.safe_temp),
                    "--gpu-temp-c", str(self.limits["abort_c"]),
                ],
                "thermal_abort_threshold_exceeded",
            ),
            (
                "vram_guard",
                [
                    "--vram-total-mib", str(self.total_vram),
                    "--vram-used-mib", str(self.limits["vram_guard_mib"]),
                    "--requested-vram-mib", "128",
                    "--cpu-temp-c", str(self.safe_temp),
                    "--gpu-temp-c", str(self.safe_temp),
                ],
                "vram_guard_exceeded",
            ),
            (
                "vram_ceiling",
                [
                    "--vram-total-mib", str(self.total_vram + 2048),
                    "--vram-used-mib", str(self.total_vram),
                    "--requested-vram-mib", "512",
                    "--cpu-temp-c", str(self.safe_temp),
                    "--gpu-temp-c", str(self.safe_temp),
                ],
                "gpu_vram_ceiling_exceeded",
            ),
            (
                "missing_cpu_sensor",
                [
                    "--vram-total-mib", str(self.total_vram),
                    "--vram-used-mib", str(self.safe_used),
                    "--requested-vram-mib", str(self.safe_req),
                    "--gpu-temp-c", str(self.safe_temp),
                ],
                "invalid_telemetry:cpu_temp_c",
            ),
            (
                "nan_gpu_sensor",
                [
                    "--vram-total-mib", str(self.total_vram),
                    "--vram-used-mib", str(self.safe_used),
                    "--requested-vram-mib", str(self.safe_req),
                    "--cpu-temp-c", str(self.safe_temp),
                    "--gpu-temp-c", "nan",
                ],
                "invalid_telemetry:gpu_temp_c",
            ),
            (
                "llama_coder_active",
                [
                    "--vram-total-mib", str(self.total_vram),
                    "--vram-used-mib", str(self.safe_used),
                    "--requested-vram-mib", str(self.safe_req),
                    "--cpu-temp-c", str(self.safe_temp),
                    "--gpu-temp-c", str(self.safe_temp),
                    "--llama-coder-active",
                ],
                "llama_coder_active_decision7_violation",
            ),
        ]
        for label, extra_args, expected_reason in cases:
            with self.subTest(case=label):
                proc = _run_cli(["preflight", *extra_args, "--json"])
                self.assertEqual(proc.returncode, mod.HOLD_EXIT_CODE, proc.stdout + proc.stderr)
                payload = json.loads(proc.stdout)
                self.assertFalse(payload["ok"])
                self.assertIn(expected_reason, payload["reasons"])

    def test_e2e_companion_service_protection_refusal_and_mid_render_rollback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            stage = root / "stage"
            store = root / "store"
            renders = root / "renders"
            ckpt = root / "companion.ckpt.json"
            stage.mkdir()
            (stage / "timeline.json").write_text('{"ok":1}\n', encoding="utf-8")

            # 1) Planned stop refusal for protected companion services (CLI exit 75, zero disk writes).
            for svc in sorted(mod.RESIDENT_COMPANION_SERVICES):
                with self.subTest(planned_stop=svc):
                    proc = _run_cli(
                        [
                            "render-tx",
                            "--stage-dir",
                            str(stage),
                            "--store-dir",
                            str(store),
                            "--renders-dir",
                            str(renders),
                            "--planned-stop",
                            f"{svc}.service",
                            "--json",
                        ]
                    )
                    self.assertEqual(proc.returncode, mod.HOLD_EXIT_CODE, proc.stdout + proc.stderr)
                    payload = json.loads(proc.stdout)
                    self.assertFalse(payload["ok"])
                    self.assertIn("protected_companion_service_stop_refused", payload["reasons"])
                    self.assertFalse(store.exists())
                    self.assertFalse(renders.exists())

            # 2) Commit v1 cleanly with undisturbed companion services.
            before_states = {
                "chaos-vr-companion": {"state": "active", "pid": 1101},
                "chaos-terminal": {"state": "active", "pid": 1102},
                "chaos-control-desktop": {"state": "active", "pid": 1103},
                "chaos-hub-tunnel": {"state": "active", "pid": 1104},
            }
            v1_proc = _run_cli(
                [
                    "render-tx",
                    "--stage-dir",
                    str(stage),
                    "--store-dir",
                    str(store),
                    "--renders-dir",
                    str(renders),
                    "--companion-before-json",
                    json.dumps(before_states),
                    "--companion-after-json",
                    json.dumps(before_states),
                    "--json",
                ]
            )
            self.assertEqual(v1_proc.returncode, 0, v1_proc.stdout + v1_proc.stderr)
            v1_out = renders / "v1" / "output.bin"
            v1_sha = _sha256_file(v1_out)

            # 3) Mid-render companion PID change / drop triggers full atomic rollback preserving v1.
            after_bad = dict(before_states)
            after_bad["chaos-hub-tunnel"] = {"state": "active", "pid": 9999}
            after_bad["chaos-vr-companion"] = {"state": "inactive", "pid": None}
            fail_proc = _run_cli(
                [
                    "render-tx",
                    "--stage-dir",
                    str(stage),
                    "--store-dir",
                    str(store),
                    "--renders-dir",
                    str(renders),
                    "--checkpoint",
                    str(ckpt),
                    "--companion-before-json",
                    json.dumps(before_states),
                    "--companion-after-json",
                    json.dumps(after_bad),
                    "--json",
                ]
            )
            self.assertEqual(fail_proc.returncode, mod.SIGINT_EXIT_CODE, fail_proc.stdout + fail_proc.stderr)
            fail_data = json.loads(fail_proc.stdout)
            self.assertFalse(fail_data["ok"])
            self.assertIn("protected_companion_service_disturbed", fail_data["reason"])
            self.assertTrue(fail_data["preserved_versions"]["ok"])
            self.assertEqual(fail_data["preserved_versions"]["versions"], [1])
            self.assertFalse((renders / "v2").exists())
            self.assertEqual(list(renders.glob(".staging-*")), [])
            self.assertEqual(_sha256_file(v1_out), v1_sha)
            self.assertEqual(stat.S_IMODE(os.stat(ckpt).st_mode), 0o600)

    def test_e2e_r1_one_sided_companion_symlink_and_inverted_thresholds_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            stage = root / "stage"
            store = root / "store"
            renders = root / "renders"
            stage.mkdir()
            (stage / "timeline.json").write_text('{"ok":1}\n', encoding="utf-8")

            sample = json.dumps({"chaos-hub-tunnel": {"state": "active", "pid": 10}})
            for label, extra in (
                ("before_only", ["--companion-before-json", sample]),
                ("after_only", ["--companion-after-json", sample]),
            ):
                with self.subTest(case=label):
                    proc = _run_cli(
                        [
                            "render-tx",
                            "--stage-dir",
                            str(stage),
                            "--store-dir",
                            str(store),
                            "--renders-dir",
                            str(renders),
                            *extra,
                            "--json",
                        ]
                    )
                    self.assertNotEqual(proc.returncode, 0, proc.stdout + proc.stderr)
                    payload = json.loads(proc.stdout)
                    self.assertFalse(payload["ok"])
                    self.assertFalse(renders.exists())

            # Symlink --companion-before-json refused.
            real_file = root / "companions.json"
            real_file.write_text(sample, encoding="utf-8")
            sym_file = root / "companions.link.json"
            sym_file.symlink_to(real_file)
            sym_proc = _run_cli(
                [
                    "render-tx",
                    "--stage-dir",
                    str(stage),
                    "--store-dir",
                    str(store),
                    "--renders-dir",
                    str(renders),
                    "--companion-before-json",
                    str(sym_file),
                    "--companion-after-json",
                    str(real_file),
                    "--json",
                ]
            )
            self.assertNotEqual(sym_proc.returncode, 0, sym_proc.stdout + sym_proc.stderr)
            self.assertFalse(json.loads(sym_proc.stdout)["ok"])
            self.assertFalse(renders.exists())

            # Inverted thermal thresholds in custom --house-standards fail closed.
            bad_hs = root / "bad-house.json"
            bad_hs.write_text(
                json.dumps(
                    {
                        "workstation": {
                            "gpu_vram_gb": 6,
                            "vram": {"peak_ceiling_gb": 4.8, "gate_mib_per_gb": 993.3, "guard_margin_mib": 28},
                            "thermal": {"pause_c": 80, "resume_c": 85, "abort_c": 94, "workers_when_shared": 3},
                        }
                    }
                ),
                encoding="utf-8",
            )
            bad_proc = _run_cli(
                [
                    "preflight",
                    "--requested-vram-mib",
                    "512",
                    "--vram-total-mib",
                    str(self.total_vram),
                    "--vram-used-mib",
                    "1024",
                    "--cpu-temp-c",
                    "50",
                    "--gpu-temp-c",
                    "50",
                    "--house-standards",
                    str(bad_hs),
                    "--json",
                ]
            )
            self.assertEqual(bad_proc.returncode, mod.HOLD_EXIT_CODE, bad_proc.stdout + bad_proc.stderr)
            self.assertFalse(json.loads(bad_proc.stdout)["ok"])

            # > 8 MiB file inside committed v1 passes verify-versions CLI via streaming SHA-256.
            large_bytes = mod.MAX_BLOB_BYTES + 1024 * 1024

            def _render_large(sdir: Path, _ver: int) -> None:
                p = sdir / "large.bin"
                with p.open("wb") as fh:
                    fh.seek(large_bytes - 1)
                    fh.write(b"\x33")

            tx = mod.atomic_render_transaction(stage, store, renders, _render_large, stage_name="e2e-large")
            self.assertEqual(stat.S_IMODE(os.stat(renders / "v1" / "manifest.json").st_mode), 0o400)
            vv = _run_cli(["verify-versions", "--renders-dir", str(renders), "--json"])
            self.assertEqual(vv.returncode, 0, vv.stdout + vv.stderr)
            vv_data = json.loads(vv.stdout)
            self.assertTrue(vv_data["ok"])
            self.assertEqual(vv_data["hashes"]["1"]["large.bin"], tx["files"]["large.bin"])


if __name__ == "__main__":
    unittest.main()
