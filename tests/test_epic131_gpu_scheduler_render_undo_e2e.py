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

    def test_e2e_epic151_brand_overlay_v1_schema_neutral_fallback_and_strict_rejection(self) -> None:
        shared_scripts = str(REPO_ROOT / "shared" / "scripts")
        if shared_scripts not in sys.path:
            sys.path.insert(0, shared_scripts)
        import brand_overlay  # noqa: E402

        schema_path = REPO_ROOT / "shared" / "schemas" / "brand_overlay.v1.schema.json"
        self.assertTrue(schema_path.is_file(), "missing brand_overlay.v1.schema.json")
        schema_doc = json.loads(schema_path.read_text(encoding="utf-8"))
        self.assertEqual(schema_doc["properties"]["schema"]["const"], "brand-overlay/v1")
        schema_raw_lc = schema_path.read_text(encoding="utf-8").lower()
        self.assertNotIn("omg-brain", schema_raw_lc)
        self.assertNotIn("automatest-brain", schema_raw_lc)

        # 1) Neutral fallback when no overlay env var is mounted.
        clean_env = {
            k: v
            for k, v in os.environ.items()
            if k not in ("CHAOSCUT_BRAND_OVERLAY", "AUTOMATEST_BRAIN_DIR", "CHAOSCUT_BRAND_OVERLAY_PATH", "CHAOSCUT_BRAND_OVERLAY_STRICT")
        }
        r_status = subprocess.run(
            [sys.executable, str(REPO_ROOT / "shared/scripts/brand_overlay.py"), "--status"],
            cwd=REPO_ROOT,
            env=clean_env,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        self.assertEqual(r_status.returncode, 0, r_status.stdout + r_status.stderr)
        st = json.loads(r_status.stdout)
        self.assertFalse(st["active"])
        self.assertEqual(st["mode"], "neutral-default")
        self.assertEqual(st["brand_name"], "Example Studio")

        valid_v1 = {
            "schema": "brand-overlay/v1",
            "designSystem": "caliber-v2.1",
            "brandId": "neutral-caliber-demo",
            "brandName": "Neutral Caliber Demo",
            "shortName": "NCD",
            "palettes": {
                "light": {
                    "canvas": "#FFFFFF",
                    "raised": "#F8FAFC",
                    "ink": "#0F172A",
                    "border": "#CBD5E1",
                    "accent": "#334155",
                },
                "dark": {
                    "canvas": "#0F172A",
                    "raised": "#162033",
                    "ink": "#F8FAFC",
                    "border": "#64748B",
                    "accent": "#94A3B8",
                },
            },
            "fonts": {
                "latinPrimary": "IBM Plex Sans",
                "arabicPrimary": "IBM Plex Sans Arabic",
                "mono": "IBM Plex Mono",
                "rtl": {
                    "direction": "rtl",
                    "fontFamily": "IBM Plex Sans Arabic",
                    "logicalAlignment": "start",
                    "fallbackStack": ["IBM Plex Sans", "sans-serif"],
                },
            },
            "motion": {
                "curves": {
                    "enter": [0.22, 1.0, 0.36, 1.0],
                    "exit": [0.4, 0.0, 1.0, 1.0],
                    "standard": {"type": "spring", "stiffness": 280, "damping": 26, "mass": 1.0},
                },
                "reducedMotionMs": 0,
                "rtlLogical": True,
            },
            "assets": {"logosDir": "logos", "skillsDir": "skills"},
        }

        with tempfile.TemporaryDirectory() as tmp:
            ov_dir = Path(tmp) / "caliber-demo"
            ov_dir.mkdir()
            kit_path = ov_dir / "brand-kit.json"
            kit_path.write_text(json.dumps(valid_v1), encoding="utf-8")

            # 2) Valid brand-overlay/v1 passes CLI --validate --require-caliber-v21 and strict loader.
            r_val = subprocess.run(
                [
                    sys.executable,
                    str(REPO_ROOT / "shared/scripts/brand_overlay.py"),
                    "--validate",
                    str(kit_path),
                    "--require-caliber-v21",
                ],
                cwd=REPO_ROOT,
                env=clean_env,
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            self.assertEqual(r_val.returncode, 0, r_val.stdout + r_val.stderr)
            self.assertTrue(json.loads(r_val.stdout)["ok"])

            old_env = {k: os.environ.get(k) for k in ("CHAOSCUT_BRAND_OVERLAY", "CHAOSCUT_BRAND_OVERLAY_STRICT")}
            try:
                os.environ["CHAOSCUT_BRAND_OVERLAY"] = str(ov_dir)
                os.environ["CHAOSCUT_BRAND_OVERLAY_STRICT"] = "1"
                loaded = brand_overlay.load_brand_kit(strict_schema=True)
                self.assertEqual(loaded["brandId"], "neutral-caliber-demo")
                self.assertEqual(loaded["palettes"]["dark"]["canvas"], "#0F172A")

                # 3) Strict invalid-overlay rejections fail closed.
                invalid_mutations = [
                    ("bad_schema", lambda d: d.__setitem__("schema", "brand-overlay/v2")),
                    ("banned_legacy_hex", lambda d: d["palettes"]["dark"].__setitem__("accent", "#06080D")),
                    ("banned_sapphire", lambda d: d["palettes"]["light"].__setitem__("accent", "#005596")),
                    ("non_obsidian_dark", lambda d: d["palettes"]["dark"].__setitem__("canvas", "#111111")),
                    ("bad_wcag_border", lambda d: d["palettes"]["dark"].__setitem__("border", "#334155")),
                    ("nonzero_reduced_motion", lambda d: d["motion"].__setitem__("reducedMotionMs", 150)),
                    ("rtl_logical_false", lambda d: d["motion"].__setitem__("rtlLogical", False)),
                    ("bad_rtl_dir", lambda d: d["fonts"]["rtl"].__setitem__("direction", "ltr")),
                    ("missing_exit_curve", lambda d: d["motion"]["curves"].pop("exit")),
                    ("unknown_root_key", lambda d: d.__setitem__("drive_folder_id", "secret")),
                    ("path_traversal_asset", lambda d: d["assets"].__setitem__("logosDir", "../outside")),
                    ("dot_asset", lambda d: d["assets"].__setitem__("logosDir", ".")),
                    ("zones_px_not_object", lambda d: d.__setitem__("zonesPx", "invalid")),
                    ("overlay_note_not_string", lambda d: d.__setitem__("_overlay_note", 123)),
                    ("null_optional_design_sys", lambda d: d.__setitem__("designSystem", None)),
                    ("null_optional_short_name", lambda d: d.__setitem__("shortName", None)),
                    ("whitespace_brand_name", lambda d: d.__setitem__("brandName", "   ")),
                    ("bezier_x1_out_of_range", lambda d: d["motion"]["curves"].__setitem__("enter", [1.5, 0.0, 0.5, 1.0])),
                ]
                # Cross-check schema document loader parity.
                loaded_schema = brand_overlay.load_brand_overlay_v1_schema()
                self.assertEqual(loaded_schema["properties"]["schema"]["const"], "brand-overlay/v1")
                self.assertEqual(
                    loaded_schema["$defs"]["motionCurve"]["oneOf"][0]["prefixItems"][0]["maximum"], 1
                )
                for label, mut in invalid_mutations:
                    with self.subTest(invalid_overlay=label):
                        bad = json.loads(json.dumps(valid_v1))
                        mut(bad)
                        kit_path.write_text(json.dumps(bad), encoding="utf-8")
                        with self.assertRaises(brand_overlay.BrandOverlaySchemaError):
                            brand_overlay.load_brand_kit(strict_schema=True)
                        r_bad = subprocess.run(
                            [
                                sys.executable,
                                str(REPO_ROOT / "shared/scripts/brand_overlay.py"),
                                "--validate",
                                str(kit_path),
                                "--require-caliber-v21",
                            ],
                            cwd=REPO_ROOT,
                            env=clean_env,
                            capture_output=True,
                            text=True,
                            timeout=30,
                            check=False,
                        )
                        self.assertNotEqual(r_bad.returncode, 0, f"CLI accepted invalid overlay {label}")
                        self.assertFalse(json.loads(r_bad.stdout)["ok"])
            finally:
                for k, v in old_env.items():
                    if v is None:
                        os.environ.pop(k, None)
                    else:
                        os.environ[k] = v

    def test_e2e_epic151_gpu_scheduler_telemetry_bridge_pause_resume_and_l1_budget(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            stage = root / "stage"
            store = root / "store"
            renders = root / "renders"
            tel_log = root / "gpu_telemetry.jsonl"
            heavy_lock = root / "ce-heavy-build.lock"
            stage.mkdir()
            (stage / "timeline.json").write_text('{"scene":1}\n', encoding="utf-8")

            # 1) gpusched pause/resume hysteresis CLI transitions: run -> pause -> hysteresis hold -> resume -> abort.
            pause_c = float(self.limits["pause_c"])
            resume_c = float(self.limits["resume_c"])
            abort_c = float(self.limits["abort_c"])
            mid_c = (pause_c + resume_c) / 2.0

            p_run = _run_cli(["pause-resume", "--cpu-temp-c", str(resume_c - 5), "--gpu-temp-c", str(resume_c - 5), "--json"])
            self.assertEqual(p_run.returncode, 0, p_run.stdout + p_run.stderr)
            self.assertEqual(json.loads(p_run.stdout)["action"], "run")

            p_pause = _run_cli(["pause-resume", "--cpu-temp-c", str(pause_c), "--gpu-temp-c", str(resume_c), "--json"])
            self.assertEqual(p_pause.returncode, mod.HOLD_EXIT_CODE)
            self.assertEqual(json.loads(p_pause.stdout)["action"], "pause")

            p_hyst = _run_cli(["pause-resume", "--cpu-temp-c", str(mid_c), "--gpu-temp-c", str(resume_c - 2), "--currently-paused", "--json"])
            self.assertEqual(p_hyst.returncode, mod.HOLD_EXIT_CODE)
            hyst_data = json.loads(p_hyst.stdout)
            self.assertEqual(hyst_data["action"], "pause")
            self.assertIn("thermal_hysteresis_hold", hyst_data["reasons"])

            p_res = _run_cli(["pause-resume", "--cpu-temp-c", str(resume_c), "--gpu-temp-c", str(resume_c - 1), "--currently-paused", "--json"])
            self.assertEqual(p_res.returncode, 0, p_res.stdout + p_res.stderr)
            res_data = json.loads(p_res.stdout)
            self.assertEqual(res_data["action"], "resume")
            self.assertTrue(res_data["resume_eligible"])

            p_abort = _run_cli(["pause-resume", "--cpu-temp-c", str(abort_c), "--gpu-temp-c", str(resume_c), "--json"])
            self.assertEqual(p_abort.returncode, mod.HOLD_EXIT_CODE)
            self.assertEqual(json.loads(p_abort.stdout)["action"], "abort")

            # 2) render-tx held cleanly when gpusched pause is active (exit 75, zero render mutations, JSONL logged).
            held = _run_cli(
                [
                    "render-tx",
                    "--stage-dir", str(stage),
                    "--store-dir", str(store),
                    "--renders-dir", str(renders),
                    "--gpusched-lease-id", "lease-151-a",
                    "--gpusched-pause-active",
                    "--heavy-lock-path", str(heavy_lock),
                    "--telemetry-log", str(tel_log),
                    "--json",
                ]
            )
            self.assertEqual(held.returncode, mod.HOLD_EXIT_CODE, held.stdout + held.stderr)
            self.assertFalse(renders.exists())
            self.assertEqual(stat.S_IMODE(os.stat(tel_log).st_mode), 0o600)

            # 3) Clean commit v1 with telemetry bridge + heavy-build mutex, followed by interrupted v2 rollback.
            ok_tx = _run_cli(
                [
                    "render-tx",
                    "--stage-dir", str(stage),
                    "--store-dir", str(store),
                    "--renders-dir", str(renders),
                    "--vram-total-mib", str(self.total_vram),
                    "--vram-used-mib", str(self.safe_used),
                    "--requested-vram-mib", str(self.safe_req),
                    "--cpu-temp-c", str(self.safe_temp),
                    "--gpu-temp-c", str(self.safe_temp),
                    "--gpusched-lease-id", "lease-151-b",
                    "--heavy-lock-path", str(heavy_lock),
                    "--telemetry-log", str(tel_log),
                    "--json",
                ]
            )
            self.assertEqual(ok_tx.returncode, 0, ok_tx.stdout + ok_tx.stderr)
            ok_payload = json.loads(ok_tx.stdout)
            self.assertEqual(ok_payload["scheduler_telemetry"]["schema"], mod.GPU_SCHEDULER_TELEMETRY_SCHEMA)
            self.assertEqual(ok_payload["scheduler_telemetry"]["gpusched"]["lease_id"], "lease-151-b")
            self.assertEqual(ok_payload["scheduler_telemetry"]["heavy_build_mutex"]["lock_path"], str(heavy_lock))

            fail_tx = _run_cli(
                [
                    "render-tx",
                    "--stage-dir", str(stage),
                    "--store-dir", str(store),
                    "--renders-dir", str(renders),
                    "--gpusched-lease-id", "lease-151-c",
                    "--heavy-lock-path", str(heavy_lock),
                    "--telemetry-log", str(tel_log),
                    "--simulate-fail",
                    "--json",
                ]
            )
            self.assertEqual(fail_tx.returncode, mod.SIGINT_EXIT_CODE, fail_tx.stdout + fail_tx.stderr)
            events = [json.loads(line) for line in tel_log.read_text(encoding="utf-8").splitlines() if line.strip()]
            self.assertEqual([e["event"] for e in events], ["pause", "admit", "commit", "rollback"])
            self.assertTrue(all(e["schema"] == mod.GPU_SCHEDULER_TELEMETRY_SCHEMA for e in events))

            # 3b) Post-commit telemetry failure MUST NOT roll back stage_dir or falsely abort committed v2.
            sym_tel = root / "sym_telemetry.jsonl"
            real_target = root / "outside.txt"
            real_target.write_text("keep", encoding="utf-8")
            sym_tel.symlink_to(real_target)
            stage_after = stage / "timeline.json"
            stage_after.write_text('{"scene":2}\n', encoding="utf-8")

            def _render_v2(sdir: Path, _ver: int) -> None:
                (sdir / "out2.bin").write_bytes(b"v2-ok")
                stage_after.write_text('{"scene":2,"committed":true}\n', encoding="utf-8")

            post_res = mod.atomic_render_transaction(
                stage,
                store,
                renders,
                _render_v2,
                stage_name="post-commit-tel-warn",
                heavy_lock_path=heavy_lock,
                telemetry_log_path=sym_tel,
            )
            self.assertTrue(post_res["ok"])
            self.assertEqual(post_res["version"], 2)
            self.assertIn("telemetry_warning", post_res)
            self.assertTrue((renders / "v2" / "out2.bin").is_file())
            self.assertIn('"committed":true', stage_after.read_text(encoding="utf-8"))

            # 3c) heavy_lock_path aliasing renders_dir/.tx.lock (arg or env var) fails closed; single-sensor abort stays abort.
            with self.assertRaises(ValueError):
                mod.atomic_render_transaction(
                    stage, store, renders, _render_v2, heavy_lock_path=renders / mod._TX_LOCK_NAME
                )
            old_hlp_env = os.environ.get("CE_HEAVY_BUILD_LOCK_PATH")
            try:
                os.environ["CE_HEAVY_BUILD_LOCK_PATH"] = str(renders / mod._TX_LOCK_NAME)
                with self.assertRaises(ValueError):
                    mod.atomic_render_transaction(stage, store, renders, _render_v2)
            finally:
                if old_hlp_env is None:
                    os.environ.pop("CE_HEAVY_BUILD_LOCK_PATH", None)
                else:
                    os.environ["CE_HEAVY_BUILD_LOCK_PATH"] = old_hlp_env

            # Secret-named extra key must redact value cleanly without corrupting JSONL syntax.
            sec_tel = root / "secret_redaction_telemetry.jsonl"
            mod.emit_gpu_telemetry_event(
                sec_tel, {"event": "probe", "extra": {"token": "supersecretvalue1234", "safe": "ok"}}
            )
            parsed_sec = json.loads(sec_tel.read_text(encoding="utf-8").strip())
            self.assertEqual(parsed_sec["extra"]["token"], "[REDACTED]")
            self.assertEqual(parsed_sec["extra"]["safe"], "ok")

            single_abort = mod.evaluate_gpusched_pause_resume(cpu_temp_c=None, gpu_temp_c=abort_c)
            self.assertEqual(single_abort["action"], "abort")
            self.assertIn("thermal_abort_threshold_exceeded", single_abort["reasons"])

            # 4) Verify export_portable_skills.py maintains L1 description budget and per-bundle file caps.
            export_out = root / "portable-out"
            r_exp = subprocess.run(
                [sys.executable, str(REPO_ROOT / "scripts/export_portable_skills.py"), "--out", str(export_out)],
                cwd=REPO_ROOT,
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )
            self.assertEqual(r_exp.returncode, 0, r_exp.stdout + r_exp.stderr)
            r_l1 = subprocess.run(
                [sys.executable, str(REPO_ROOT / "scripts/ci/check_l1_skill_budget.py"), "--json"],
                cwd=REPO_ROOT,
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            self.assertEqual(r_l1.returncode, 0, r_l1.stdout + r_l1.stderr)
            l1_rep = json.loads(r_l1.stdout)
            self.assertEqual(l1_rep["errors"], [])
            self.assertLessEqual(l1_rep["total_description_bytes"], l1_rep["max_description_bytes"])


if __name__ == "__main__":
    unittest.main()
