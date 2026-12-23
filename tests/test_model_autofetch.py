#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Mocked offline unit tests for shared runtime weight auto-fetch and denoise/restore/matte integration."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "shared/scripts"))
sys.path.insert(0, str(REPO_ROOT / "skills/temporal-denoise/scripts"))
sys.path.insert(0, str(REPO_ROOT / "skills/selfie-cam-restore/scripts"))

import character_video_denoise as cvd  # noqa: E402
import model_autofetch  # noqa: E402
import selfie_cam_restore as scr  # noqa: E402
import stream_matte as sm  # noqa: E402
import sys as _sys
if str(Path(__file__).resolve().parent) not in _sys.path:
    _sys.path.insert(0, str(Path(__file__).resolve().parent))
from overlay_support import overlay_path  # private brand overlay fallback


class TestModelAutofetch(unittest.TestCase):
    def _write_temp_lock(self, root: Path, payload: bytes, sha_override: str | None = None) -> tuple[Path, Path]:
        models_dir = root / "models"
        sha = sha_override or hashlib.sha256(payload).hexdigest()
        lock_path = root / "models.lock.json"
        lock_path.write_text(
            json.dumps(
                {
                    "models": [
                        {
                            "id": "fastdvdnet",
                            "kind": "url",
                            "licence": "MIT",
                            "profiles": ["gpu"],
                            "target_dir": "${VP_MODELS_DIR}/fastdvdnet",
                            "files": [
                                {
                                    "path": "model.pth",
                                    "url": "https://example.invalid/model.pth",
                                    "sha256": sha,
                                    "size": len(payload),
                                }
                            ],
                        }
                    ],
                    "binaries": [],
                    "fonts": [],
                }
            ),
            encoding="utf-8",
        )
        return lock_path, models_dir

    def test_missing_weight_autofetches_once_and_skips_when_cached(self) -> None:
        payload = b"fastdvdnet-locked-weights" * 32
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            lock_path, models_dir = self._write_temp_lock(root, payload)
            fake_fetch = root / "fetch_models.py"
            fake_fetch.write_text("# mock\n", encoding="utf-8")
            env = {"VP_MODELS_DIR": str(models_dir)}
            calls: list[list[str]] = []

            def fake_runner(cmd, **_kw):
                calls.append(list(cmd))
                dest = models_dir / "fastdvdnet/model.pth"
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(payload)
                return types.SimpleNamespace(returncode=0, stdout="PASS fastdvdnet\n", stderr="")

            res1 = model_autofetch.ensure_locked_weights(
                "fastdvdnet", lock_path=lock_path, fetch_script=fake_fetch, env=env, runner=fake_runner
            )
            self.assertTrue(res1.ok, res1.fallback_reason)
            self.assertTrue(res1.fetched)
            self.assertFalse(res1.skipped)
            self.assertEqual(res1.paths, (models_dir / "fastdvdnet/model.pth",))
            self.assertEqual(len(calls), 1)
            self.assertIn("--only", calls[0])
            self.assertIn("fastdvdnet", calls[0])

            # Second invocation sees verified file on disk and skips subprocess completely
            res2 = model_autofetch.ensure_locked_weights(
                "fastdvdnet", lock_path=lock_path, fetch_script=fake_fetch, env=env, runner=fake_runner
            )
            self.assertTrue(res2.ok)
            self.assertFalse(res2.fetched)
            self.assertEqual(len(calls), 1)

    def test_offline_opt_out_skips_fetch_and_returns_fallback_reason(self) -> None:
        payload = b"weights"
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            lock_path, models_dir = self._write_temp_lock(root, payload)
            fake_fetch = root / "fetch_models.py"
            fake_fetch.write_text("# mock\n", encoding="utf-8")
            called = False

            def fail_if_called(*_a, **_kw):
                nonlocal called
                called = True
                return types.SimpleNamespace(returncode=0, stdout="", stderr="")

            res = model_autofetch.ensure_locked_weights(
                "fastdvdnet",
                lock_path=lock_path,
                fetch_script=fake_fetch,
                env={"VP_MODELS_DIR": str(models_dir), "CHAOSCUT_NO_AUTO_FETCH": "1"},
                runner=fail_if_called,
            )
            self.assertFalse(called)
            self.assertFalse(res.ok)
            self.assertTrue(res.skipped)
            self.assertIn("CHAOSCUT_NO_AUTO_FETCH=1", res.fallback_reason)

    def test_failed_fetch_or_sha_mismatch_returns_fallback_reason(self) -> None:
        payload = b"weights"
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            lock_path, models_dir = self._write_temp_lock(root, payload)
            fake_fetch = root / "fetch_models.py"
            fake_fetch.write_text("# mock\n", encoding="utf-8")
            env = {"VP_MODELS_DIR": str(models_dir)}

            def failing_runner(*_a, **_kw):
                return types.SimpleNamespace(returncode=1, stdout="", stderr="FAIL fastdvdnet: download error <urlopen error offline>")

            res_net = model_autofetch.ensure_locked_weights(
                "fastdvdnet", lock_path=lock_path, fetch_script=fake_fetch, env=env, runner=failing_runner
            )
            self.assertFalse(res_net.ok)
            self.assertFalse(res_net.skipped)
            self.assertIn("Auto-fetch failed", res_net.fallback_reason)
            self.assertIn("offline", res_net.fallback_reason)

            def bad_sha_runner(*_a, **_kw):
                dest = models_dir / "fastdvdnet/model.pth"
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(b"corrupt")
                return types.SimpleNamespace(returncode=0, stdout="", stderr="")

            res_sha = model_autofetch.ensure_locked_weights(
                "fastdvdnet", lock_path=lock_path, fetch_script=fake_fetch, env=env, runner=bad_sha_runner
            )
            self.assertFalse(res_sha.ok)
            self.assertIn("verification failed", res_sha.fallback_reason)

            def timeout_runner(*_a, **_kw):
                raise subprocess.TimeoutExpired(cmd="fetch_models.py", timeout=5)

            res_to = model_autofetch.ensure_locked_weights(
                "fastdvdnet", lock_path=lock_path, fetch_script=fake_fetch, env=env, runner=timeout_runner
            )
            self.assertFalse(res_to.ok)
            self.assertIn("Auto-fetch failed", res_to.fallback_reason)

    def test_is_auto_fetch_disabled_variants(self) -> None:
        for val in ("1", "true", "TRUE", "yes", "on"):
            self.assertTrue(model_autofetch.is_auto_fetch_disabled({"CHAOSCUT_NO_AUTO_FETCH": val}), val)
        for val in ("", "0", "false", "no", "off", "random"):
            self.assertFalse(model_autofetch.is_auto_fetch_disabled({"CHAOSCUT_NO_AUTO_FETCH": val}), val)

    def test_cvd_corrupted_weights_repair_and_explicit_override_fallback(self) -> None:
        fake_torch = types.SimpleNamespace(cuda=types.SimpleNamespace(is_available=lambda: True))
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            corrupt_pth = d / "models/fastdvdnet/model.pth"
            corrupt_pth.parent.mkdir(parents=True, exist_ok=True)
            corrupt_pth.write_bytes(b"corrupt")

            # Corrupted default locked path triggers repair via ensure_locked_weights and proceeds
            fake_sess = mock.MagicMock()
            with mock.patch.dict(sys.modules, {"torch": fake_torch}), \
                 mock.patch.dict(os.environ, {"VP_MODELS_DIR": str(d / "models"), "FASTDVDNET_WEIGHTS": ""}), \
                 mock.patch.object(cvd, "resolve_fastdvdnet_weights_path", side_effect=[RuntimeError("size mismatch"), corrupt_pth]), \
                 mock.patch.object(
                     cvd.model_autofetch,
                     "ensure_locked_weights",
                     return_value=model_autofetch.AutoFetchResult(
                         ok=True, model_id="fastdvdnet", paths=(corrupt_pth,), fetched=True, skipped=False
                     ),
                 ) as mock_repair, \
                 mock.patch.object(cvd, "FastDVDnetStreamingSession", return_value=fake_sess):
                sess, reason = cvd.try_create_fastdvdnet_session(device="auto")
            self.assertIs(sess, fake_sess)
            self.assertEqual(reason, "")
            mock_repair.assert_called_once_with("fastdvdnet")

            # Corrupted default path with opt-out returns clean fallback reason without uncaught RuntimeError
            with mock.patch.dict(sys.modules, {"torch": fake_torch}), \
                 mock.patch.dict(os.environ, {"VP_MODELS_DIR": str(d / "models"), "FASTDVDNET_WEIGHTS": "", "CHAOSCUT_NO_AUTO_FETCH": "1"}):
                sess_bad, reason_bad = cvd.try_create_fastdvdnet_session(device="cpu")
            self.assertIsNone(sess_bad)
            self.assertIn("CHAOSCUT_NO_AUTO_FETCH=1", reason_bad)

            # Explicit --weights or FASTDVDNET_WEIGHTS missing/corrupt does not trigger auto-fetch and returns clean reason
            with mock.patch.dict(sys.modules, {"torch": fake_torch}), \
                 mock.patch.object(cvd.model_autofetch, "ensure_locked_weights") as mock_no_fetch:
                sess_exp, reason_exp = cvd.try_create_fastdvdnet_session(weights_path=corrupt_pth, device="cpu")
            self.assertIsNone(sess_exp)
            self.assertIn("mismatch", reason_exp)
            mock_no_fetch.assert_not_called()

            with mock.patch.dict(sys.modules, {"torch": fake_torch}), \
                 mock.patch.dict(os.environ, {"FASTDVDNET_WEIGHTS": str(d / "missing_custom.pth"), "VP_MODELS_DIR": str(d / "empty")}), \
                 mock.patch.object(cvd.model_autofetch, "ensure_locked_weights") as mock_no_env_fetch:
                sess_env, reason_env = cvd.try_create_fastdvdnet_session(device="cpu")
            self.assertIsNone(sess_env)
            self.assertIn("not found", reason_env)
            mock_no_env_fetch.assert_not_called()

    def test_cvd_try_create_fastdvdnet_session_autofetches_once_and_respects_opt_out(self) -> None:
        fake_torch = types.SimpleNamespace(cuda=types.SimpleNamespace(is_available=lambda: True))
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            fetched_pth = d / "models/fastdvdnet/model.pth"
            fetched_pth.parent.mkdir(parents=True, exist_ok=True)
            fetched_pth.write_bytes(b"ok")
            fake_sess = mock.MagicMock()

            with mock.patch.dict(sys.modules, {"torch": fake_torch}), \
                 mock.patch.object(cvd, "resolve_fastdvdnet_weights_path", side_effect=[None, fetched_pth]), \
                 mock.patch.object(
                     cvd.model_autofetch,
                     "ensure_locked_weights",
                     return_value=model_autofetch.AutoFetchResult(
                         ok=True, model_id="fastdvdnet", paths=(fetched_pth,), fetched=True, skipped=False
                     ),
                 ) as mock_fetch, \
                 mock.patch.object(cvd, "FastDVDnetStreamingSession", return_value=fake_sess) as mock_sess:
                sess, reason = cvd.try_create_fastdvdnet_session(device="auto")
            self.assertIs(sess, fake_sess)
            self.assertEqual(reason, "")
            mock_fetch.assert_called_once_with("fastdvdnet")
            mock_sess.assert_called_once()

            # Offline opt-out skips fetch and falls back with reason
            with mock.patch.dict(sys.modules, {"torch": fake_torch}), \
                 mock.patch.dict(os.environ, {"VP_MODELS_DIR": str(d / "empty_models"), "FASTDVDNET_WEIGHTS": "", "CHAOSCUT_NO_AUTO_FETCH": "1"}):
                sess2, reason2 = cvd.try_create_fastdvdnet_session(device="cpu")
            self.assertIsNone(sess2)
            self.assertIn("CHAOSCUT_NO_AUTO_FETCH=1", reason2)

    @unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg required")
    def test_cvd_and_selfie_cam_restore_fall_back_cleanly_on_failed_fetch_with_telemetry(self) -> None:
        fake_torch = types.SimpleNamespace(cuda=types.SimpleNamespace(is_available=lambda: True))
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            src = d / "in.mkv"
            out_cvd = d / "out_cvd.mkv"
            rep_json = d / "denoise.debug_report.json"
            subprocess.run(
                [
                    "ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=0x606060:s=64x64:r=30",
                    "-frames:v", "3", "-c:v", "ffv1", "-pix_fmt", "yuv444p10le", str(src),
                ],
                check=True,
            )

            fail_res = model_autofetch.AutoFetchResult(
                ok=False,
                model_id="fastdvdnet",
                paths=(),
                fetched=False,
                skipped=False,
                fallback_reason="Auto-fetch failed for 'fastdvdnet': network unreachable",
            )
            with mock.patch.dict(sys.modules, {"torch": fake_torch}), \
                 mock.patch.dict(os.environ, {"VP_MODELS_DIR": str(d / "no_models"), "FASTDVDNET_WEIGHTS": ""}), \
                 mock.patch.object(cvd.model_autofetch, "ensure_locked_weights", return_value=fail_res):
                rep = cvd.process_video_stream(src, out_cvd, telemetry_report=rep_json)
            self.assertTrue(rep["ok"])
            self.assertEqual(rep["requested_backend"], "fastdvdnet-masked")
            self.assertEqual(rep["backend"], "dis-wiener")
            self.assertIn("network unreachable", rep["fallback_reason"])
            telem = json.loads(rep_json.read_text(encoding="utf-8"))
            self.assertEqual(telem["stages"][0]["backend"], "dis-wiener")
            self.assertIn("network unreachable", telem["stages"][0]["fallback_reason"])

            # selfie_cam_restore Stage 3 records fallback_reason cleanly when opted out
            with mock.patch.dict(sys.modules, {"torch": fake_torch}), \
                 mock.patch.dict(os.environ, {"VP_MODELS_DIR": str(d / "no_models"), "FASTDVDNET_WEIGHTS": "", "CHAOSCUT_NO_AUTO_FETCH": "1"}):
                s3_rep = scr.stage3_temporal_and_delight_and_cas(
                    src, d / "03_den.mkv", d / "03_del.mkv", d / "03_zones.npz", apply_delight=False,
                )
            self.assertEqual(s3_rep["backend"], "dis-wiener")
            self.assertIn("CHAOSCUT_NO_AUTO_FETCH=1", s3_rep["fallback_reason"])

    def test_stream_matte_invokes_autofetch_and_degrades_gracefully(self) -> None:
        from PIL import Image

        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            in_dir = d / "in"
            out_dir = d / "out"
            in_dir.mkdir()
            Image.new("RGB", (32, 32), (20, 40, 60)).save(in_dir / "f0001.png")

            seen_ids: list[str] = []

            def fake_ensure(model_id: str, **_kw):
                seen_ids.append(model_id)
                return model_autofetch.AutoFetchResult(
                    ok=False,
                    model_id=model_id,
                    paths=(),
                    fetched=False,
                    skipped=True,
                    fallback_reason=f"auto-fetch skipped for {model_id}",
                )

            with mock.patch.object(sm.model_autofetch, "ensure_locked_weights", side_effect=fake_ensure), \
                 mock.patch.object(sm, "_load_birefnet_predictor", return_value=lambda im: im.convert("L")), \
                 mock.patch.object(sm, "_load_vitmatte_refiner", return_value=lambda rgb, c: c):
                rep = sm.stream_matte_frames(in_dir, out_dir, device="cpu")
            self.assertEqual(seen_ids, ["birefnet", "vitmatte-small"])
            self.assertTrue(rep["ok"])
            self.assertEqual(len(rep["autofetchWarnings"]), 2)

            # _load_birefnet_predictor enforces local_files_only when auto-fetch is disabled and falls back to VP_MODELS_DIR
            seen_fp: list[tuple[tuple, dict]] = []

            class _FakeModel:
                def to(self, *_a):
                    return self

                def eval(self):
                    return self

            def _fp(*a, **kw):
                seen_fp.append((a, kw))
                if len(seen_fp) == 1:
                    raise OSError("not in HF cache")
                return _FakeModel()

            fake_trf = types.SimpleNamespace(
                AutoModelForImageSegmentation=types.SimpleNamespace(from_pretrained=_fp)
            )
            fake_tv = types.SimpleNamespace(transforms=mock.MagicMock())
            local_biref = d / "models/hf/ZhengPeng7--BiRefNet"
            with mock.patch.dict(os.environ, {"CHAOSCUT_NO_AUTO_FETCH": "1"}), \
                 mock.patch.object(sm, "_local_verified_dir", return_value=local_biref), \
                 mock.patch.dict(sys.modules, {"torch": mock.MagicMock(), "torchvision": fake_tv, "torchvision.transforms": fake_tv.transforms, "transformers": fake_trf}):
                sm._load_birefnet_predictor("cpu")
            self.assertEqual(seen_fp[0][0][0], "ZhengPeng7/BiRefNet")
            self.assertTrue(seen_fp[0][1].get("local_files_only"))
            self.assertEqual(seen_fp[1][0][0], str(local_biref))
            self.assertTrue(seen_fp[1][1].get("local_files_only"))

    @unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg required")
    def test_stream_matte_video_dry_run_skips_autofetch_and_nondry_runs_once(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            in_vid = d / "in.mkv"
            out_alpha = d / "alpha.mkv"
            subprocess.run(
                [
                    "ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=0x404040:s=32x32:r=30",
                    "-frames:v", "2", "-c:v", "ffv1", str(in_vid),
                ],
                check=True,
            )

            seen_dry: list[str] = []
            with mock.patch.object(sm.model_autofetch, "ensure_locked_weights", side_effect=lambda mid, **_kw: seen_dry.append(mid)):
                dry_rep = sm.stream_matte_video(in_vid, out_alpha, device="cpu", dry_run=True)
            self.assertTrue(dry_rep["dryRun"])
            self.assertEqual(seen_dry, [])

            seen_live: list[str] = []

            def fake_live(mid: str, **_kw):
                seen_live.append(mid)
                return model_autofetch.AutoFetchResult(
                    ok=False, model_id=mid, paths=(), fetched=False, skipped=True, fallback_reason=f"skipped {mid}"
                )

            with mock.patch.object(sm.model_autofetch, "ensure_locked_weights", side_effect=fake_live), \
                 mock.patch.object(sm, "_load_birefnet_predictor", return_value=lambda im: im.convert("L")), \
                 mock.patch.object(sm, "_load_vitmatte_refiner", return_value=lambda rgb, c: c):
                live_rep = sm.stream_matte_video(in_vid, out_alpha, device="cpu", dry_run=False)
            self.assertTrue(live_rep["ok"])
            self.assertEqual(seen_live, ["birefnet", "vitmatte-small"])
            self.assertEqual(len(live_rep["autofetchWarnings"]), 2)

    def test_docs_and_house_standards_agree_on_fastdvdnet_and_autofetch(self) -> None:
        hs = json.loads((REPO_ROOT / "shared/house-standards.json").read_text(encoding="utf-8"))
        self.assertEqual(hs["picture"]["character_video_denoise"]["default_backend"], "fastdvdnet-masked")
        selfie_skill = (REPO_ROOT / "skills/selfie-cam-restore/SKILL.md").read_text(encoding="utf-8")
        self.assertNotIn("`FastDVDnet`, `RVRT`", selfie_skill)
        self.assertIn("fastdvdnet-masked", selfie_skill)
        self.assertIn("--experimental-ab", selfie_skill)
        for rel in (
            "AGENTS.md",
            "SKILL.md",
            "cards/aspects/denoise.md",
            "skills/temporal-denoise/SKILL.md",
            "skills/selfie-cam-restore/SKILL.md",
            "skills/brand-video-pipeline/SKILL.md",
            "skills/omg-shorts/SKILL.md",
        ):
            p = overlay_path(rel) if rel.startswith("skills/omg-shorts/") else REPO_ROOT / rel
            txt = p.read_text(encoding="utf-8")
            ref = p.parent / "references" / "detailed-spec.md"
            if p.name == "SKILL.md" and ref.is_file():
                txt = txt + "\n" + ref.read_text(encoding="utf-8")
            self.assertIn("FastDVDnet", txt, rel)
            self.assertIn("CHAOSCUT_NO_AUTO_FETCH", txt, rel if rel != "SKILL.md" else "SKILL.md")


if __name__ == "__main__":
    unittest.main()
