#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Regression tests for ChaosCut Backlog Mega PR:
  1. `episode_dag_runner.py` `--audio-wav` wiring + strict GPU flags.
  2. `gdrive_episode_lifecycle.py` OAuth HTTP 400 -> `rclone` fallback, `RcloneDriveClient`, diagnostics, and `--owner-asked` / `--dry-run`.
  3. Full-GPU / Zero-Silent-CPU production enforcement across NVENC, `--gl=angle-egl`, denoise, matting, light-wrap, polish, and ASR.
  4. Grouped `.github/dependabot.yml` parity.
"""
from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import numpy as np
import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
SHARED_SCRIPTS = REPO_ROOT / "shared/scripts"
if str(SHARED_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SHARED_SCRIPTS))


def _load_mod(name: str, rel_path: str):
    path = REPO_ROOT / rel_path
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


import episode_dag_runner as edr  # noqa: E402
import gdrive_episode_lifecycle as gdl  # noqa: E402
import house_standards as hs  # noqa: E402
import stream_matte  # noqa: E402

broll_conform = _load_mod("broll_conform_mega_t", "shared/scripts/broll_fetch/broll_conform.py")
comp_10b = _load_mod("comp_10b_mega_t", "skills/remotion-vertical-short/scripts/direct_10bit_compositor.py")
preflight_render = _load_mod("preflight_render_mega_t", "skills/video-qa-gate/scripts/preflight_render.py")
char_denoise = _load_mod("char_denoise_mega_t", "skills/temporal-denoise/scripts/character_video_denoise.py")
fused_matte = _load_mod("fused_matte_mega_t", "skills/video-matting-flicker-free/scripts/fused_matte_post.py")
light_wrap = _load_mod("light_wrap_mega_t", "skills/matte-temporal-smoothing/scripts/light_wrap.py")
cam_polish = _load_mod("cam_polish_mega_t", "skills/presenter-matting/scripts/studio_camera_polish.py")
selfie_restore = _load_mod("selfie_restore_mega_t", "skills/selfie-cam-restore/scripts/selfie_cam_restore.py")


def _load_transcribe_words():
    """Load transcribe_words safely even on GPU-less CI runners lacking faster_whisper."""
    if importlib.util.find_spec("faster_whisper") is not None:
        return _load_mod("transcribe_words_mega_t", "skills/word-captions-arabic-english/scripts/transcribe_words.py")
    stub = SimpleNamespace(WhisperModel=mock.MagicMock())
    with mock.patch.dict(sys.modules, {"faster_whisper": stub}):
        return _load_mod("transcribe_words_mega_t", "skills/word-captions-arabic-english/scripts/transcribe_words.py")


class TestEpisodeDagAudioWavAndStrictGpu(unittest.TestCase):
    def _make_minimal_pack(self, root: Path, *, with_master_bus: bool = False) -> tuple[Path, Path]:
        pack = root / "pack"
        for d in ("assets/backgrounds", "assets/sprites/pixel_companion_test", "assets/broll", "audio/bgm", "data", "plan", "remotion"):
            (pack / d).mkdir(parents=True, exist_ok=True)
        (pack / "assets/backgrounds/bg.png").write_bytes(b"png")
        (pack / "assets/sprites/pixel_companion_test/manifest.json").write_text('{"frames": ["f0.png"]}', encoding="utf-8")
        (pack / "assets/broll/clip1.mp4").write_bytes(b"mp4")
        (pack / "audio/bgm/bgm_test.m4a").write_bytes(b"m4a")
        (pack / "data/episode_config.json").write_text(
            json.dumps({
                "schemaVersion": "omg-short/v1",
                "slug": "test-ep",
                "rawTake": "take.mp4",
                "broll": {"clips": ["assets/broll/clip1.mp4"]},
                "audio": {"music": {"name": "bgm_test"}},
            }),
            encoding="utf-8",
        )
        (pack / "data/publish_metadata.json").write_text('{"title": "Test"}', encoding="utf-8")
        (pack / "plan/plan.yaml").write_text("episode: test-ep\n", encoding="utf-8")
        (pack / "remotion/package.json").write_text('{"name": "remotion-test"}', encoding="utf-8")
        if with_master_bus:
            (pack / "remotion/public").mkdir(parents=True, exist_ok=True)
            (pack / "remotion/public/audio_bus_48k.wav").write_bytes(b"RIFFbus")
        raw_take = root / "raw_take.mp4"
        raw_take.write_bytes(b"raw")
        return pack, raw_take

    def test_run_episode_pack_wires_audio_wav_and_strict_gpu_flags(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            pack, raw_take = self._make_minimal_pack(root, with_master_bus=False)
            workdir = root / "work_ep"
            lock_file = root / "q.lock"
            recorded_cmds: list[tuple[list[str], dict[str, str] | None]] = []

            def fake_run(cmd, env=None, check=False, **kwargs):
                cmd_list = [str(c) for c in cmd]
                recorded_cmds.append((cmd_list, dict(env) if env else None))
                # Simulate Lane A producing voice_clean_14lufs.wav
                if any("voice_chain.sh" in c for c in cmd_list):
                    out_wav = Path(cmd_list[-2])
                    out_wav.parent.mkdir(parents=True, exist_ok=True)
                    out_wav.write_bytes(b"RIFFvoice")
                return SimpleNamespace(returncode=0, stdout="", stderr="")

            with mock.patch.object(edr.subprocess, "run", side_effect=fake_run):
                rep = edr.run_episode_pack(
                    pack,
                    workdir,
                    episode_slug="test-ep",
                    raw_take=raw_take,
                    lock_path=lock_file,
                    two_lane=False,
                    skip_workstation_preflight=True,
                )

            self.assertTrue(rep["ok"])
            self.assertTrue(rep["rendered"])
            expected_voice = str((workdir / "work/voice_clean_14lufs.wav").resolve())
            self.assertEqual(rep["audioWav"], expected_voice)

            render_calls = [(c, e) for c, e in recorded_cmds if any("render_short.sh" in tok for tok in c)]
            self.assertEqual(len(render_calls), 1)
            rcmd, renv = render_calls[0]
            self.assertIn("--audio-wav", rcmd)
            self.assertEqual(rcmd[rcmd.index("--audio-wav") + 1], expected_voice)
            assert renv is not None
            self.assertEqual(renv.get("REMOTION_GL"), "angle-egl")
            self.assertEqual(renv.get("CHAOSCUT_STRICT_GPU"), "1")

            denoise_calls = [c for c, _ in recorded_cmds if any("character_video_denoise.py" in tok for tok in c)]
            self.assertEqual(len(denoise_calls), 1)
            self.assertIn("--require-neural", denoise_calls[0])
            self.assertEqual(denoise_calls[0][denoise_calls[0].index("--device") + 1], "cuda:0")

            # Master audio bus inside remotion/public takes precedence over voice_clean_14lufs.wav
            pack2, raw2 = self._make_minimal_pack(root / "p2", with_master_bus=True)
            recorded_cmds.clear()
            with mock.patch.object(edr.subprocess, "run", side_effect=fake_run):
                rep2 = edr.run_episode_pack(
                    pack2,
                    root / "w2",
                    episode_slug="test-ep-2",
                    raw_take=raw2,
                    lock_path=lock_file,
                    two_lane=False,
                    skip_workstation_preflight=True,
                )
            expected_bus = str((root / "w2/pack/remotion/public/audio_bus_48k.wav").resolve())
            self.assertEqual(rep2["audioWav"], expected_bus)

            dag = edr.build_dag_spec("test-ep", pack, workdir, raw_take=raw_take, lock_path=lock_file)
            self.assertTrue(dag["strictGpuEnforced"])
            join_flags = dag["lanes"]["join_layout_render_qa"][1]["flags"]
            self.assertIn("--audio-wav", join_flags)


class TestGdriveOAuth400RcloneFallback(unittest.TestCase):
    def test_http_400_oauth_refresh_falls_back_to_authenticated_rclone(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tok_file = Path(td) / "gdrive_oauth.json"
            tok_file.write_text(
                json.dumps({"refresh_token": "rtok-test", "client_id": "cid-test", "client_secret": "csec-test"}),
                encoding="utf-8",
            )
            err_body = io.BytesIO(b'{"error":"invalid_grant","error_description":"Token has been expired or revoked."}')
            http_400 = urllib.error.HTTPError(gdl.OAUTH_TOKEN_URL, 400, "Bad Request", {}, err_body)

            stderr = io.StringIO()
            with mock.patch.object(gdl.urllib.request, "urlopen", side_effect=http_400), \
                 mock.patch.object(gdl, "rclone_remote_is_ready", return_value=(True, "ok")), \
                 contextlib.redirect_stderr(stderr):
                client = gdl.resolve_drive_client(tok_file, auto_auth=False, transport="auto", rclone_remote="gdrive")

            self.assertIsInstance(client, gdl.RcloneDriveClient)
            self.assertEqual(client.remote, "gdrive:")
            self.assertIn("falling back to authenticated rclone remote gdrive:", stderr.getvalue())

            # When both OAuth and rclone fail, diagnostic is crystal clear and leaks zero secrets
            http_400_b = urllib.error.HTTPError(
                gdl.OAUTH_TOKEN_URL, 400, "Bad Request", {}, io.BytesIO(b'{"error":"invalid_grant"}'),
            )
            with mock.patch.object(gdl.urllib.request, "urlopen", side_effect=http_400_b), \
                 mock.patch.object(gdl, "rclone_remote_is_ready", return_value=(False, "remote not found")):
                with self.assertRaises(SystemExit) as ctx:
                    gdl.resolve_drive_client(tok_file, auto_auth=False, transport="auto", rclone_remote="gdrive:")
            msg = str(ctx.exception)
            self.assertIn("HTTP 400", msg)
            self.assertIn("invalid_grant", msg)
            self.assertIn("rclone config reconnect gdrive:", msg)
            self.assertNotIn("rtok-test", msg)
            self.assertNotIn("csec-test", msg)

    def test_rclone_drive_client_operations_and_owner_asked_gate(self) -> None:
        # --transport rclone STILL enforces --owner-asked before calling rclone
        with mock.patch.object(gdl, "rclone_remote_is_ready") as ready_mock, \
             contextlib.redirect_stderr(io.StringIO()):
            rc = gdl.main(["--transport", "rclone", "complete", "1FakeFolderId0001", "--workdir", "w"])
        self.assertEqual(rc, 2)
        ready_mock.assert_not_called()

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            local_mp4 = root / "final.mp4"
            local_mp4.write_bytes(b"mp4-data")
            calls: list[list[str]] = []

            def fake_subproc(cmd, **kwargs):
                c = [str(x) for x in cmd]
                calls.append(c)
                if c[:2] == ["rclone", "lsjson"]:
                    return SimpleNamespace(
                        returncode=0,
                        stdout=json.dumps([
                            {"ID": "doc-1", "Name": "Episode Script", "MimeType": "application/vnd.google-apps.document", "IsDir": False},
                            {"ID": "vid-1", "Name": "cam.mp4", "MimeType": "video/mp4", "Size": 123, "IsDir": False},
                        ]),
                        stderr="",
                    )
                if c[:3] == ["rclone", "backend", "copyid"]:
                    if "--drive-export-formats" in c:
                        out_dir = Path(c[-1].rstrip("/"))
                        (out_dir / "Episode Script.txt").write_text("arabic script\n", encoding="utf-8")
                    else:
                        dst = Path(c[-1])
                        dst.parent.mkdir(parents=True, exist_ok=True)
                        dst.write_bytes(b"raw-cam")
                    return SimpleNamespace(returncode=0, stdout="", stderr="")
                if c[:2] == ["rclone", "copyto"]:
                    return SimpleNamespace(returncode=0, stdout="", stderr="")
                if c[:2] == ["rclone", "about"]:
                    return SimpleNamespace(returncode=0, stdout="{}", stderr="")
                if c[:3] == ["rclone", "config", "dump"]:
                    return SimpleNamespace(returncode=0, stdout=json.dumps({"gdrive": {"token": json.dumps({"access_token": "tok-mem"})}}), stderr="")
                return SimpleNamespace(returncode=0, stdout="", stderr="")

            client = gdl.RcloneDriveClient("gdrive:")
            with mock.patch.object(gdl.subprocess, "run", side_effect=fake_subproc):
                children = client.list_children("1FakeFolderId0001")
                self.assertEqual([x["name"] for x in children], ["Episode Script", "cam.mp4"])

                dl = client.download_binary("1FakeFileId000001", root / "dl/cam.mp4")
                self.assertEqual(dl.read_bytes(), b"raw-cam")

                doc_out = client.export_doc_text("1FakeDocId0000001", root / "dl/script.txt")
                self.assertEqual(doc_out.read_text(encoding="utf-8"), "arabic script\n")

                up = client.upload_resumable("1FakeFolderId0001", local_mp4)
                self.assertEqual(up["name"], "final.mp4")
                self.assertTrue(any(c[:2] == ["rclone", "copyto"] and "--ignore-times" in c for c in calls))

                with mock.patch.object(gdl.DriveClient, "prefix_folder_name", return_value={"id": "1FakeFolderId0001", "name": "(Done) Ep", "changed": True}) as pf:
                    ren = client.prefix_folder_name("1FakeFolderId0001", prefix="(Done) ")
                self.assertTrue(ren["changed"])
                pf.assert_called_once()

        # Reject CLI flag injection in rclone remote names and positional operands
        for bad_remote in ("--config=/tmp/evil", "-x", "gdrive:sub", "a/b", "..", ""):
            with self.assertRaises(ValueError):
                gdl._normalize_rclone_remote(bad_remote)
        with self.assertRaises(ValueError):
            gdl._guard_rclone_operand("--malicious", "file_id")


class TestFullGpuZeroSilentCpuEnforcement(unittest.TestCase):
    def test_nvenc_and_strict_gpu_rejects_silent_cpu_fallback_everywhere(self) -> None:
        with mock.patch.dict(os.environ, {"CHAOSCUT_ALLOW_CPU_TESTS": "0", "CHAOSCUT_STRICT_GPU": "1"}):
            # 1. house_standards NVENC + hwaccel
            with mock.patch.object(hs, "nvenc_available", return_value=False):
                with self.assertRaises(RuntimeError):
                    hs.resolve_final_encode_args(30.0, allow_cpu_fallback=False)
                cpu_args = hs.resolve_final_encode_args(30.0, allow_cpu_fallback=True)
                self.assertIn("libx264", cpu_args)

            with mock.patch.object(hs, "nvenc_available", return_value=True):
                gpu_args = hs.resolve_final_encode_args(30.0, allow_cpu_fallback=False)
                self.assertIn("h264_nvenc", gpu_args)
                self.assertIn("-maxrate", gpu_args)

            with mock.patch.object(hs, "cuda_available", return_value=False):
                with self.assertRaises(RuntimeError):
                    hs.hwaccel_decode_args(allow_cpu_fallback=False)
                self.assertEqual(hs.hwaccel_decode_args(allow_cpu_fallback=True), [])

            # 2. direct_10bit_compositor refuses silent libx264 fallback
            with tempfile.TemporaryDirectory() as td:
                d = Path(td)
                bp, ov = d / "bp.mkv", d / "ov.mov"
                bp.write_bytes(b"x"); ov.write_bytes(b"x")
                with mock.patch.object(comp_10b, "_probe_fps", return_value=30.0), \
                     mock.patch.object(hs, "nvenc_available", return_value=False):
                    with self.assertRaises(RuntimeError):
                        comp_10b.composite_10bit_single_pass(bp, ov, d / "out.mp4", allow_cpu_fallback=False)

            # 3. preflight_render refuses silent swangle & silent libx264
            with tempfile.TemporaryDirectory() as td:
                d = Path(td)
                rdir = d / "remotion"
                (rdir / "public/data").mkdir(parents=True)
                (rdir / "public/brand").mkdir(parents=True)
                raw_clip = d / "raw.mp4"; raw_clip.write_bytes(b"x")
                with mock.patch.object(hs, "nvenc_available", return_value=False):
                    with self.assertRaises(RuntimeError):
                        preflight_render.check_vbv_conform_probe(raw_clip, allow_cpu_fallback=False)
                with mock.patch.object(preflight_render, "check_plan_and_geometry", return_value={"ok": True}), \
                     mock.patch.object(preflight_render.shutil, "which", return_value=None):
                    out_pf = d / "pf"
                    out_pf.mkdir()
                    (out_pf / "preflight.plan.json").write_text('{"duration_s": 2.0}', encoding="utf-8")
                    (out_pf / "preflight.overlays.json").write_text('[{"id":"c1","kind":"caption","t0":0.5,"t1":1.5,"x":10,"y":10,"w":100,"h":40}]', encoding="utf-8")
                    with self.assertRaises(RuntimeError):
                        preflight_render.run_remotion_preflight(rdir, "Short", out_pf, allow_swangle=False)

            # 4. render_short.sh refuses silent --gl=swangle when nvidia-smi absent
            with tempfile.TemporaryDirectory() as td:
                d = Path(td)
                (d / "remotion").mkdir()
                clean_env = {
                    k: v for k, v in os.environ.items()
                    if k not in ("CHAOSCUT_ALLOW_CPU_TESTS", "REMOTION_GL", "ALLOW_SWANGLE", "ALLOW_CPU_FALLBACK")
                }
                clean_env["CHAOSCUT_ALLOW_CPU_TESTS"] = "0"
                clean_env["PATH"] = "/usr/bin:/bin"
                # Hide nvidia-smi via a wrapper bin dir
                fake_bin = d / "bin"; fake_bin.mkdir()
                for tool in ("bash", "python3", "dirname", "mkdir", "cp", "uname", "ffprobe", "ffmpeg"):
                    found = __import__("shutil").which(tool)
                    if found:
                        (fake_bin / tool).symlink_to(found)
                clean_env["PATH"] = str(fake_bin)
                proc = subprocess.run(
                    [
                        "bash", str(REPO_ROOT / "skills/remotion-vertical-short/scripts/render_short.sh"),
                        "--remotion-dir", str(d / "remotion"),
                        "Short", str(d / "raw.mp4"), str(d / "final.mp4"), str(d / "rep.txt"),
                    ],
                    env=clean_env,
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(proc.returncode, 2, proc.stderr)
                self.assertIn("swangle", proc.stderr.lower())

            # 5. character_video_denoise, stream_matte, fused_matte_post, light_wrap, studio_camera_polish, transcribe_words
            with tempfile.TemporaryDirectory() as td:
                d = Path(td)
                vid = d / "v.mkv"; vid.write_bytes(b"v")
                with mock.patch.object(char_denoise, "_probe_video", return_value=(64, 64, 30.0)), \
                     mock.patch.object(char_denoise, "try_create_fastdvdnet_session", return_value=(None, "no CUDA")):
                    with self.assertRaises(char_denoise.CharacterDenoiseRefusal):
                        char_denoise.process_video_stream(vid, d / "out.mkv", allow_cpu_fallback=False)

            fake_torch_nocuda = SimpleNamespace(cuda=SimpleNamespace(is_available=lambda: False))
            with mock.patch.dict(sys.modules, {"torch": fake_torch_nocuda}):
                with self.assertRaises(RuntimeError):
                    stream_matte.guided_upsample_alpha_to_full_res(
                        np.zeros((8, 8), dtype=np.uint8),
                        np.zeros((16, 16, 3), dtype=np.uint8),
                        strict_gpu=True,
                    )
                with self.assertRaises(RuntimeError):
                    fused_matte.FusedMattePostState(device="auto", allow_cpu_fallback=False)
                with self.assertRaises(RuntimeError):
                    light_wrap.resolve_light_wrap_device("auto", allow_cpu_fallback=False)
                with self.assertRaises(RuntimeError):
                    cam_polish.resolve_gpu_first_device("auto", allow_cpu_fallback=False)

            transcribe_words = _load_transcribe_words()
            with mock.patch.object(transcribe_words, "pick", return_value={"model": "medium", "compute_type": "float32", "device": "cpu", "reason": "no CUDA"}), \
                 mock.patch.object(sys, "argv", ["transcribe_words.py", "a.wav", "o.json"]):
                with self.assertRaises(SystemExit) as tw_ctx:
                    transcribe_words.main()
                self.assertIn("silent CPU fallback", str(tw_ctx.exception))

            # --device=cpu equals-syntax is treated as explicit opt-in (does not trigger implicit fallback refusal)
            with mock.patch.object(transcribe_words, "pick", return_value={"model": "medium", "compute_type": "float32", "device": "cpu", "reason": "explicit cpu"}), \
                 mock.patch.object(transcribe_words, "decode_audio_16k_mono_f32", side_effect=RuntimeError("reached decode")), \
                 mock.patch.object(sys, "argv", ["transcribe_words.py", "a.wav", "o.json", "--device=cpu"]):
                with self.assertRaises(RuntimeError) as eq_ctx:
                    transcribe_words.main()
                self.assertEqual(str(eq_ctx.exception), "reached decode")

            # 6. broll_conform & selfie_cam_restore refuse silent CPU fallback in strict GPU mode
            with mock.patch.object(hs, "nvenc_available", return_value=False):
                with self.assertRaises(RuntimeError):
                    broll_conform.build_conform_cmd("in.mp4", "out.mp4", duration_s=2.0, allow_cpu_fallback=False)

            with tempfile.TemporaryDirectory() as td:
                d = Path(td)
                fake_proc = SimpleNamespace(stdout=io.BytesIO(b""), kill=lambda: None, wait=lambda: 0)
                with mock.patch.object(selfie_restore, "_ffprobe_dims_fps", return_value=(64, 64, 30.0, 1)), \
                     mock.patch.object(selfie_restore.subprocess, "Popen", return_value=fake_proc), \
                     mock.patch.object(selfie_restore.cvd_mod, "try_create_fastdvdnet_session", return_value=(None, "no CUDA")):
                    with self.assertRaises(selfie_restore.RestorationRefusal):
                        selfie_restore.stage3_temporal_and_delight_and_cas(
                            d / "in.mkv", d / "den.mkv", d / "del.mkv", d / "z.npz", allow_cpu_fallback=False,
                        )

        # 7. CHAOSCUT_STRICT_GPU=1 wins over CHAOSCUT_ALLOW_CPU_TESTS=1 across Python, bash, and MJS
        with mock.patch.dict(os.environ, {"CHAOSCUT_ALLOW_CPU_TESTS": "1", "CHAOSCUT_STRICT_GPU": "1"}):
            self.assertTrue(hs.is_strict_gpu_mode())
            with tempfile.TemporaryDirectory() as td:
                d = Path(td)
                rdir = d / "remotion"
                (rdir / "public/data").mkdir(parents=True)
                (rdir / "public/brand").mkdir(parents=True)
                out_pf = d / "pf"; out_pf.mkdir()
                (out_pf / "preflight.plan.json").write_text('{"duration_s": 2.0}', encoding="utf-8")
                (out_pf / "preflight.overlays.json").write_text('[{"id":"c1","kind":"caption","t0":0.5,"t1":1.5,"x":10,"y":10,"w":100,"h":40}]', encoding="utf-8")
                with mock.patch.object(preflight_render, "check_plan_and_geometry", return_value={"ok": True}), \
                     mock.patch.object(preflight_render.shutil, "which", return_value=None):
                    with self.assertRaises(RuntimeError):
                        preflight_render.run_remotion_preflight(rdir, "Short", out_pf, allow_swangle=False)


class TestDependabotConfigParity(unittest.TestCase):
    def test_grouped_weekly_dependabot_config_present(self) -> None:
        dep_path = REPO_ROOT / ".github/dependabot.yml"
        self.assertTrue(dep_path.is_file())
        cfg = yaml.safe_load(dep_path.read_text(encoding="utf-8"))
        self.assertEqual(cfg["version"], 2)
        ecosystems = {u["package-ecosystem"]: u for u in cfg["updates"]}
        self.assertIn("github-actions", ecosystems)
        self.assertIn("pip", ecosystems)
        self.assertIn("npm", ecosystems)
        for u in cfg["updates"]:
            self.assertEqual(u["schedule"]["interval"], "weekly")
            self.assertTrue(u.get("groups"), f"Missing group in {u}")


if __name__ == "__main__":
    unittest.main()
