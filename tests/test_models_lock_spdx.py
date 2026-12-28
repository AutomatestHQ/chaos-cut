#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""SPDX dataset-provenance checks for models.lock.json, doctor.py, _lock.py, and upscale_x4.py (#176)."""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[1]
UPSCALE_SCRIPT = REPO_ROOT / "skills/anime-portrait-talking-rig/scripts/upscale_x4.py"
DOCTOR_SCRIPT = REPO_ROOT / "scripts/setup/doctor.py"
LOCK_MOD_PATH = REPO_ROOT / "scripts/setup/_lock.py"
LOCK_PATH = REPO_ROOT / "docs/setup/models.lock.json"
AB_RECORD_PATH = REPO_ROOT / "docs/setup/ab-records/anime-upscale-x4-spdx-2026-12-20.json"


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


class TestModelsLockSpdx(unittest.TestCase):
    def setUp(self) -> None:
        self.lock = json.loads(LOCK_PATH.read_text(encoding="utf-8"))
        self.doctor = _load_module("doctor_spdx_test", DOCTOR_SCRIPT)
        self.lock_mod = _load_module("_lock_spdx_test", LOCK_MOD_PATH)

    def test_no_tainted_models_in_default_commercial_profiles(self) -> None:
        taint_re = self.doctor.TAINTED_SPDX_RE
        for section in ("models", "binaries"):
            for model in self.lock.get(section, []):
                profs = set(model.get("profiles", []))
                blob = " ".join(str(model.get(k, "")) for k in ("licence", "weights_licence", "dataset_provenance"))
                hit = taint_re.search(blob)
                if profs & {"minimal", "gpu"}:
                    self.assertIsNone(hit, msg=f"Default commercial {section} entry {model['id']} has tainted token: {blob}")
                elif hit:
                    self.assertTrue(self.doctor._valid_opt_in_flag(model.get("opt_in_flag")),
                                    msg=f"Tainted extras entry {model['id']} missing valid --opt_in_flag")
                    self.assertTrue(model.get("dataset_provenance"),
                                    msg=f"Tainted extras entry {model['id']} missing dataset_provenance")

    def test_realesrgan_and_raft_reclassified_and_skipped_in_bulk_fetch(self) -> None:
        by_id = {m["id"]: m for m in self.lock["models"]}
        esr = by_id["realesrgan-x4plus-anime-6b"]
        self.assertEqual(esr["profiles"], ["extras"])
        self.assertIn("DIV2K", esr["dataset_provenance"])
        self.assertIn("Flickr2K", esr["dataset_provenance"])
        self.assertIn("OST", esr["dataset_provenance"])
        self.assertEqual(esr["opt_in_flag"], "--allow-unverified-dataset-weights")
        self.assertIn("UNVERIFIED-ACADEMIC-DATASET-TAINT", esr["weights_licence"])

        raft = by_id["raft-small"]
        self.assertEqual(raft["profiles"], ["extras"])
        self.assertIn("FlyingChairs", raft["dataset_provenance"])
        self.assertEqual(raft["opt_in_flag"], "--experimental-ab")

        # Bulk profile selection skips opt_in_flag entries; explicit --only still selects them.
        bulk_extras = {e["id"] for _, e in self.lock_mod.selected(self.lock, "extras")}
        bulk_all = {e["id"] for _, e in self.lock_mod.selected(self.lock, "all")}
        self.assertNotIn("realesrgan-x4plus-anime-6b", bulk_extras)
        self.assertNotIn("raft-small", bulk_all)
        explicit = {e["id"] for _, e in self.lock_mod.selected(self.lock, "extras", {"realesrgan-x4plus-anime-6b"})}
        self.assertEqual(explicit, {"realesrgan-x4plus-anime-6b"})

    def test_ab_record_and_license_matrices_aligned(self) -> None:
        rec = json.loads(AB_RECORD_PATH.read_text(encoding="utf-8"))
        self.assertEqual(rec["result"], "pass")
        self.assertTrue(rec["blind"])
        self.assertTrue(rec.get("authorized_by"))
        self.assertIn("answer_key_revealed_after_judging", rec)
        self.assertIn("ewa_lanczos4sharpest", rec["metrics"]["owner_pick"])
        for rel in (
            "references/engine/commercial-license-matrix.md",
            "references/commercial-license-matrix.md",
            "skills/presenter-plate-cleanup/references/commercial-license-matrix.md",
        ):
            txt = (REPO_ROOT / rel).read_text(encoding="utf-8")
            sec1, sec2 = txt.split("## 2.", 1)
            for forbidden in ("realesrgan-x4v3", "realesr-general-x4v3", "realesrgan-x4plus-anime-6b", "RealESRGAN_x4plus_anime_6B"):
                self.assertNotIn(forbidden, sec1, msg=f"{forbidden} still in Section 1 of {rel}")
            self.assertIn("DIV2K", sec2, msg=f"Missing DIV2K disclosure in Section 2 of {rel}")

    def test_doctor_flags_tainted_models_binaries_and_passes_real_lock(self) -> None:
        self.doctor.ROWS.clear()
        self.doctor.check_model_dataset_spdx(self.lock, "gpu")
        statuses = {r["check"]: r["status"] for r in self.doctor.ROWS}
        self.assertEqual(statuses.get("spdx-dataset-audit"), "PASS")
        self.assertFalse(any(s == "FAIL" for s in statuses.values()), msg=str(self.doctor.ROWS))

        self.doctor.ROWS.clear()
        fake_lock = {
            "models": [
                {"id": "bad-default", "profiles": ["gpu"], "licence": "BSD-3-Clause", "dataset_provenance": "DIV2K academic only"},
                {"id": "bad-whitespace-flag", "profiles": ["extras"], "licence": "BSD-3-Clause", "dataset_provenance": "Flickr2K", "opt_in_flag": "   "},
                {"id": "bad-bool-flag", "profiles": ["extras"], "licence": "BSD-3-Clause", "dataset_provenance": "Flickr2K", "opt_in_flag": True},
                {"id": "negated-clean", "profiles": ["gpu"], "licence": "CC0-1.0", "dataset_provenance": "without DIV2K, pure CC0"},
                {"id": "ok-extras-optin", "profiles": ["extras"], "licence": "BSD-3-Clause", "dataset_provenance": "DIV2K", "opt_in_flag": "--allow-unverified-dataset-weights"},
            ],
            "binaries": [
                {"id": "bad-bin", "profiles": ["minimal"], "licence": "AGPL-3.0"},
            ],
        }
        self.doctor.check_model_dataset_spdx(fake_lock, "gpu")
        by_check = {r["check"]: r["status"] for r in self.doctor.ROWS}
        self.assertEqual(by_check["spdx-dataset:bad-default"], "FAIL")
        self.assertEqual(by_check["spdx-dataset:bad-whitespace-flag"], "FAIL")
        self.assertEqual(by_check["spdx-dataset:bad-bool-flag"], "FAIL")
        self.assertEqual(by_check["spdx-dataset:bad-bin"], "FAIL")
        self.assertNotIn("spdx-dataset:negated-clean", by_check)
        self.assertNotIn("spdx-dataset-audit", by_check)
        self.assertEqual(by_check["spdx-dataset:ok-extras-optin"], "WARN")
        self.assertFalse(self.doctor._valid_opt_in_flag("---bad"))
        self.assertFalse(self.doctor._valid_opt_in_flag("--bad flag"))
        self.assertTrue(self.doctor._valid_opt_in_flag("--experimental-ab"))

    def test_model_autofetch_refuses_opt_in_flag_without_allow_opt_in(self) -> None:
        maf = _load_module("model_autofetch_spdx_test", REPO_ROOT / "shared/scripts/model_autofetch.py")
        res = maf.ensure_locked_weights("raft-small", lock_path=LOCK_PATH, allow_opt_in=False)
        self.assertFalse(res.ok)
        self.assertTrue(res.skipped)
        self.assertIn("opt_in_flag", res.fallback_reason)

    def test_upscale_x4_gate_and_thread_cap(self) -> None:
        up = _load_module("upscale_x4_test", UPSCALE_SCRIPT)
        with mock.patch("os.cpu_count", return_value=16):
            self.assertEqual(up.capped_thread_count(), 7)
            self.assertEqual(up.capped_thread_count(12), 7)
            self.assertEqual(up.capped_thread_count(3), 3)
            self.assertEqual(up.capped_thread_count(0), 1)
            self.assertEqual(up.capped_thread_count(-4), 1)

        # Help works without importing torch; abbreviations disabled
        res = subprocess.run([sys.executable, str(UPSCALE_SCRIPT), "--help"], capture_output=True, text=True, timeout=15)
        self.assertEqual(res.returncode, 0, msg=res.stderr)
        self.assertIn("--allow-unverified-dataset-weights", res.stdout)

        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "in.png"
            dst = Path(td) / "out_x4.png"
            link = Path(td) / "in_link.png"
            fake_w = Path(td) / "RealESRGAN_x4plus_anime_6B.pth"
            src.write_bytes(b"png-stub")
            link.symlink_to(src)
            fake_w.write_bytes(b"stub")

            # Strict GPU overrides CHAOSCUT_ALLOW_CPU_TESTS
            with mock.patch.dict(os.environ, {"CHAOSCUT_ALLOW_CPU_TESTS": "1", "CHAOSCUT_STRICT_GPU": "1"}, clear=False):
                self.assertFalse(up._cpu_fallback_allowed(False))
                self.assertTrue(up._cpu_fallback_allowed(True))
            with mock.patch.dict(os.environ, {"CHAOSCUT_ALLOW_CPU_TESTS": "true"}, clear=False):
                os.environ.pop("CHAOSCUT_STRICT_GPU", None)
                self.assertTrue(up._cpu_fallback_allowed(False))

            # Refuse abbreviated safety flags
            r_abbr = subprocess.run([sys.executable, str(UPSCALE_SCRIPT), str(src), str(dst), str(fake_w), "--allow-u"],
                                    capture_output=True, text=True, timeout=15)
            self.assertNotEqual(r_abbr.returncode, 0)

            # Refuse in-place overwrite (direct, symlink) and directory output
            for bad_out in (str(src), str(link), td):
                r_bad = subprocess.run([sys.executable, str(UPSCALE_SCRIPT), str(src), bad_out],
                                       capture_output=True, text=True, timeout=15)
                self.assertEqual(r_bad.returncode, 2, msg=f"Expected exit 2 for out={bad_out}: {r_bad.stderr}")

            # Refuse tainted weights without explicit opt-in flag
            r_blocked = subprocess.run([sys.executable, str(UPSCALE_SCRIPT), str(src), str(dst), str(fake_w)],
                                       capture_output=True, text=True, timeout=15)
            self.assertEqual(r_blocked.returncode, 2)
            self.assertIn("DIV2K", r_blocked.stderr)
            self.assertFalse(dst.exists())

            # Mock Vulkan failure: fail fast without fallback flag, verify filter/output -threads & temp cleanup
            calls: list[list[str]] = []

            def fake_fail(cmd, **kwargs):
                calls.append(cmd)
                return subprocess.CompletedProcess(cmd, 1, "", "Error initializing vulkan hw_device")

            with mock.patch.dict(os.environ, {"CHAOSCUT_ALLOW_CPU_TESTS": "0", "CHAOSCUT_STRICT_GPU": "1"}, clear=False):
                with mock.patch("subprocess.run", side_effect=fake_fail):
                    with self.assertRaises(RuntimeError) as ctx:
                        up._run_libplacebo_x4(src, dst, 5, False)
            self.assertIn("Owner Directive #3", str(ctx.exception))
            self.assertEqual(len(calls), 2)
            self.assertIn("-filter_threads", calls[0])
            self.assertEqual(calls[0][calls[0].index("-filter_threads") + 1], "5")
            self.assertEqual(calls[0].count("-threads"), 2)
            t_idxs = [i for i, tok in enumerate(calls[0]) if tok == "-threads"]
            self.assertEqual([calls[0][i + 1] for i in t_idxs], ["5", "5"])
            self.assertEqual(list(Path(td).glob(".out_x4.*")), [])

            # Non-Vulkan input error fails fast in 1 call (no disable_multiplane retry or CPU fallback)
            non_vk_calls: list[list[str]] = []

            def fake_bad_input(cmd, **kwargs):
                non_vk_calls.append(cmd)
                return subprocess.CompletedProcess(cmd, 1, "", "Invalid data found when processing input")

            with mock.patch("subprocess.run", side_effect=fake_bad_input):
                with self.assertRaises(RuntimeError) as ctx2:
                    up._run_libplacebo_x4(src, dst, 5, True)
            self.assertEqual(len(non_vk_calls), 1)
            self.assertIn("input/output", str(ctx2.exception))

            if not (shutil.which("ffmpeg") and shutil.which("ffprobe")):
                self.skipTest("ffmpeg/ffprobe unavailable for end-to-end 4x render check")

            # End-to-end clean invocation under explicit CPU test env produces 4x PNG (64x64)
            subprocess.run(
                ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
                 "-f", "lavfi", "-i", "color=c=blue:s=16x16", "-frames:v", "1", "-update", "1", str(src)],
                check=True, timeout=15,
            )
            env = dict(os.environ, CHAOSCUT_ALLOW_CPU_TESTS="1")
            env.pop("CHAOSCUT_STRICT_GPU", None)
            r_ok = subprocess.run([sys.executable, str(UPSCALE_SCRIPT), str(src), str(dst)],
                                  capture_output=True, text=True, env=env, timeout=60)
            self.assertEqual(r_ok.returncode, 0, msg=r_ok.stderr)
            self.assertTrue(dst.is_file() and dst.stat().st_size > 0)
            self.assertIn("done ", r_ok.stdout)
            probe = subprocess.run(
                ["ffprobe", "-v", "error", "-select_streams", "v:0",
                 "-show_entries", "stream=width,height", "-of", "csv=p=0", str(dst)],
                capture_output=True, text=True, check=True, timeout=15,
            )
            self.assertEqual(probe.stdout.strip(), "64,64")

    def test_two_axis_schema_and_blocked_matrix_entries_227(self) -> None:
        self.doctor.ROWS.clear()
        self.doctor.check_model_two_axis_licences(self.lock, "gpu")
        statuses = {r["check"]: r["status"] for r in self.doctor.ROWS}
        self.assertEqual(statuses.get("two-axis-licence-audit"), "PASS")
        self.assertFalse(any(s == "FAIL" for s in statuses.values()), msg=str(self.doctor.ROWS))

        by_id = {m["id"]: m for m in self.lock["models"]}
        # Confirm both string (Wave 3) and structured dict provenance coexist in models.lock.json.
        self.assertIsInstance(by_id["chatterbox-nano"]["dataset_provenance"], str)
        self.assertIsInstance(by_id["fastdvdnet"]["dataset_provenance"], dict)
        self.assertIn("datasets", by_id["fastdvdnet"]["dataset_provenance"])
        self.assertIn("commercial_status", by_id["fastdvdnet"]["dataset_provenance"])

        # Synthetic negative cases: UNSTATED never inherits code_licence; NC_BLOCKED fails.
        fake_lock = {
            "models": [
                {
                    "id": "unstated-wl",
                    "profiles": ["gpu"],
                    "code_licence": "MIT",
                    "weights_licence": "UNSTATED",
                    "dataset_provenance": {"datasets": ["clean-set"], "commercial_status": "PERMISSIVE"},
                },
                {
                    "id": "missing-wl-inherits-trap",
                    "profiles": ["minimal"],
                    "code_licence": "Apache-2.0",
                    "dataset_provenance": "clean corpus",
                },
                {
                    "id": "nc-blocked-dict",
                    "profiles": ["gpu"],
                    "code_licence": "MIT",
                    "weights_licence": "MIT",
                    "dataset_provenance": {"datasets": ["opaque"], "commercial_status": "NC_BLOCKED"},
                },
                {
                    "id": "bad-parity",
                    "profiles": ["extras"],
                    "reference_parity": {"max_abs_diff": -0.1},
                    "accept_required": "yes",
                },
                {
                    "id": "tainted-dict-ds",
                    "profiles": ["gpu"],
                    "code_licence": "MIT",
                    "weights_licence": "MIT",
                    "dataset_provenance": {"datasets": ["DIV2K"], "commercial_status": "PERMISSIVE"},
                },
                {
                    "id": "valid-dict",
                    "profiles": ["gpu"],
                    "code_licence": "MIT",
                    "weights_licence": "MIT",
                    "dataset_provenance": {"datasets": ["CC0-set"], "commercial_status": "PERMISSIVE"},
                    "accept_required": False,
                    "reference_parity": {"max_abs_diff": 1e-4},
                },
            ],
            "binaries": [],
        }
        self.doctor.ROWS.clear()
        self.doctor.check_model_two_axis_licences(fake_lock, "gpu")
        by_check = {r["check"]: r["status"] for r in self.doctor.ROWS}
        self.assertEqual(by_check["weights-licence:unstated-wl"], "FAIL")
        self.assertEqual(by_check["weights-licence:missing-wl-inherits-trap"], "FAIL")
        self.assertEqual(by_check["dataset-provenance:nc-blocked-dict"], "FAIL")
        self.assertEqual(by_check["lock-schema:bad-parity"], "FAIL")
        self.assertNotIn("weights-licence:valid-dict", by_check)
        self.assertNotIn("dataset-provenance:valid-dict", by_check)

        self.doctor.ROWS.clear()
        self.doctor.check_model_dataset_spdx(fake_lock, "gpu")
        spdx_checks = {r["check"]: r["status"] for r in self.doctor.ROWS}
        self.assertEqual(spdx_checks["spdx-dataset:nc-blocked-dict"], "FAIL")
        self.assertEqual(spdx_checks["spdx-dataset:tainted-dict-ds"], "FAIL")

        matrix_txt = (REPO_ROOT / "references/engine/commercial-license-matrix.md").read_text(encoding="utf-8")
        self.assertNotIn("\u2014", matrix_txt)
        for token in (
            "Phhofm", "4xBHI_dat2_real", "4xNomosWebPhoto", "1xDeJPG",
            "2x_Text2HD", "CC-BY-SA-4.0", "tint",
            "Kandinsky ImageSR 2.0", "4,774 MiB", "5,551 MiB", "4,740 MiB",
        ):
            self.assertIn(token, matrix_txt)

    def test_fetch_models_disk_preflight_and_safe_safetensors_227(self) -> None:
        fm = _load_module("fetch_models_227_test", REPO_ROOT / "scripts/setup/fetch_models.py")
        with tempfile.TemporaryDirectory(dir=REPO_ROOT) as td:
            root = Path(td)
            lock_p = root / "lock.json"
            lock_p.write_text(json.dumps({
                "models": [{
                    "id": "m-stage",
                    "kind": "url",
                    "licence": "MIT",
                    "profiles": ["minimal"],
                    "target_dir": str(root / "out"),
                    "conversion_output_bytes": 200,
                    "files": [{
                        "path": "a.bin",
                        "url": "https://example.invalid/a.bin",
                        "sha256": "0" * 64,
                        "size": 100,
                    }],
                }],
                "binaries": [],
                "fonts": [],
            }), encoding="utf-8")
            opener_calls = 0

            def fake_opener(req):
                nonlocal opener_calls
                opener_calls += 1
                raise AssertionError("opener must not be called when disk preflight fails")

            # Short by 1 byte -> rc=2 before any network I/O
            need = 100 + 200 + fm.STAGING_FREE_FLOOR_BYTES
            fake_usage_short = type("U", (), {"free": need - 1})()
            logs: list[str] = []
            rc = fm.main(["--lock", str(lock_p), "--only", "m-stage"], opener=fake_opener, log=logs.append,
                         disk_usage_fn=lambda _p: fake_usage_short)
            self.assertEqual(rc, 2, logs)
            self.assertEqual(opener_calls, 0)
            self.assertTrue(any("disk-preflight" in line for line in logs), logs)

            # Safe safetensors conversion helper
            class _FakeTensor:
                def __init__(self, shape):
                    self.shape = shape

                def is_contiguous(self):
                    return True

            torch_calls = []

            class _FakeTorch:
                def __init__(self, state):
                    self._state = state

                def load(self, path, map_location=None, weights_only=False):
                    torch_calls.append((path, map_location, weights_only))
                    return self._state

            src = root / "model.pt"
            dst = root / "model.safetensors"
            src.write_bytes(b"pt-stub")

            # Key mismatch leaves 0 temp files and no destination
            with self.assertRaises(ValueError):
                fm.convert_checkpoint_to_safetensors(
                    src, dst, {"w": (2, 2)},
                    torch_mod=_FakeTorch({"wrong": _FakeTensor((2, 2))}),
                    save_file_fn=lambda _t, p: Path(p).write_bytes(b"bad"),
                )
            self.assertFalse(dst.exists())
            self.assertEqual(list(root.glob(".model.safetensors.*.tmp")), [])

            # Shape mismatch leaves 0 temp files and no destination
            with self.assertRaises(ValueError):
                fm.convert_checkpoint_to_safetensors(
                    src, dst, {"w": (2, 2)},
                    torch_mod=_FakeTorch({"w": _FakeTensor((2, 3))}),
                    save_file_fn=lambda _t, p: Path(p).write_bytes(b"bad"),
                )
            self.assertFalse(dst.exists())
            self.assertEqual(list(root.glob(".model.safetensors.*.tmp")), [])

            # BaseException during write removes temp file and leaves no destination
            def _boom(_t, p):
                Path(p).write_bytes(b"partial")
                raise KeyboardInterrupt("simulated interrupt")

            with self.assertRaises(KeyboardInterrupt):
                fm.convert_checkpoint_to_safetensors(
                    src, dst, {"w": (2, 2)},
                    torch_mod=_FakeTorch({"w": _FakeTensor((2, 2))}),
                    save_file_fn=_boom,
                )
            self.assertFalse(dst.exists())
            self.assertEqual(list(root.glob(".model.safetensors.*.tmp")), [])

            # Success atomically moves into dst with weights_only=True
            out = fm.convert_checkpoint_to_safetensors(
                src, dst, {"w": (2, 2)},
                torch_mod=_FakeTorch({"w": _FakeTensor((2, 2))}),
                save_file_fn=lambda _t, p: Path(p).write_bytes(b"ok-safetensors"),
            )
            self.assertEqual(out, dst)
            self.assertEqual(dst.read_bytes(), b"ok-safetensors")
            self.assertEqual(list(root.glob(".model.safetensors.*.tmp")), [])
            self.assertTrue(all(wo is True and ml == "cpu" for _, ml, wo in torch_calls))

    def test_workstation_gpu_job_prefs_yield_and_guard_227(self) -> None:
        helper = REPO_ROOT / "shared/scripts/workstation_gpu_job.sh"
        th = json.loads(subprocess.check_output(["bash", str(helper), "thresholds"], text=True))
        self.assertEqual(th["gpu_backend_pref"], "cuda,vulkan")
        self.assertEqual(th["cpu_pause_c"], 90)
        self.assertEqual(th["cpu_abort_c"], 95)
        self.assertEqual(th["vram_guard_mib"], 4740)
        self.assertEqual(th["max_threads"], 7)

        with tempfile.TemporaryDirectory() as td:
            logd = Path(td) / "logs"
            stub_bin = Path(td) / "bin"
            stub_bin.mkdir()
            fan = stub_bin / "fan.sh"
            fan.write_text('#!/usr/bin/env bash\nwhile [ $# -gt 0 ] && [ "$1" != -- ]; do shift; done; shift; exec "$@"\n')
            fan.chmod(0o755)
            tw = stub_bin / "tw.sh"
            tw.write_text("#!/usr/bin/env bash\nexit 0\n")
            tw.chmod(0o755)
            env = {
                **os.environ,
                "WORKSTATION_GPU_JOB_NO_QUEUE": "1",
                "WORKSTATION_GPU_JOB_FAN_SESSION": str(fan),
                "WORKSTATION_GPU_JOB_THERMAL_WATCH": str(tw),
                "OMP_NUM_THREADS": "16",
            }
            for bad_ms in ("-1", "1.5", "abc"):
                r = subprocess.run(
                    ["bash", str(helper), "run", "--name", "t", "--logd", str(logd),
                     "--device", "cpu", "--inter-tile-yield-ms", bad_ms, "--", "true"],
                    capture_output=True, text=True, env=env, timeout=15,
                )
                self.assertEqual(r.returncode, 2, msg=f"expected rc=2 for yield={bad_ms}: {r.stderr}")

            # Over-guard VRAM request fails closed with rc=2
            r_vram = subprocess.run(
                ["bash", str(helper), "run", "--name", "t", "--logd", str(logd),
                 "--device", "cuda", "--vram", "4741", "--", "true"],
                capture_output=True, text=True, env=env, timeout=15,
            )
            self.assertEqual(r_vram.returncode, 2, r_vram.stderr)

            # Valid yield exports env, backend pref, thread cap <= 7, and nice -n 10
            probe_cmd = (
                'printf "%s|%s|%s|%s\\n" "$CHAOSCUT_GPU_BACKEND_PREF" '
                '"$CHAOSCUT_INTER_TILE_YIELD_MS" "$OMP_NUM_THREADS" "$(nice)"'
            )
            r_ok = subprocess.run(
                ["bash", str(helper), "run", "--name", "t", "--logd", str(logd),
                 "--device", "cpu", "--inter-tile-yield-ms", "25", "--", "bash", "-c", probe_cmd],
                capture_output=True, text=True, env=env, timeout=15,
            )
            self.assertEqual(r_ok.returncode, 0, r_ok.stderr)
            pref, yield_ms, omp, niceness = r_ok.stdout.strip().splitlines()[-1].split("|")
            self.assertEqual(pref, "cuda,vulkan")
            self.assertEqual(yield_ms, "25")
            self.assertLessEqual(int(omp), 7)
            self.assertGreaterEqual(int(niceness), 10)


if __name__ == "__main__":
    unittest.main()
