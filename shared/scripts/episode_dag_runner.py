#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Deterministic Two-Lane CPU+GPU Episode Pack DAG Runner (`produce_unified_episode.py run-pack`, ChaosCut v4.2).

Serializes multi-episode workstation runs via a global `fcntl.flock` queue lock
(`~/.cache/chaos-cut/episode_queue.lock`) so 11-episode batch loops on the Linux GPU workstation
execute cleanly with zero GPU contention (strictly 1 GPU model in VRAM at a time, `nice -n 10`,
`<= 7` threads, `<= 4,740 MiB` VRAM ceiling, `workstation_preflight.py` thermal guard).

DAG Structure:
  - Stage 0 (`preflight_and_unpack`): Extract `.zip` or stage pack directory -> `validate_episode_pack_completeness` -> `workstation_preflight`.
  - Lane A (`audio_and_alignment_lane`): Studio `v1_voice_edit` dereverb (`--studio`, WPE off by default per 02b #162) -> CTC/ASR word alignment -> dynamic vocal-pocket BGM bus (`--voice-ref`).
  - Lane B (`gpu_video_lane`, strictly 1 GPU model at a time):
      `face_boxes.py` (cached `work/source_face_boxes.json`) ->
      `stream_matte.py` (`--batch-size 4 --fused-post`) ->
      `character_video_denoise.py` (`fastdvdnet-masked` 10-bit GPU-fused) ->
      `studio_camera_polish.py` (background-locked stabilization + tripod bypass + eyeglass Hermite knee) ->
      `light_wrap.py` (direct static PNG backdrop composite).
  - Stage Join (`layout_render_and_qa`):
      `auto_fit_face_layout.py --apply` ->
      `render_short.sh` (`--gl=angle-egl`, synthesized `ALPHA_RAW`, reused `source_face_boxes.json`, single-gen AAC) ->
      unified `.debug_report.{json,md}` telemetry output.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import contextlib
import fcntl
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import threading
import time
import zipfile
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parents[1]
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import house_standards  # noqa: E402
import lossy_generation  # noqa: E402
import pipeline_telemetry  # noqa: E402
import validate_episode_pack_completeness as pack_validator  # noqa: E402
import worktree_symlink_guard  # noqa: E402


DEFAULT_QUEUE_LOCK = Path.home() / ".cache" / "chaos-cut" / "episode_queue.lock"


def build_presenter_4node_grade_vf() -> str:
    """Return canonical 0/0 10/16-bit 4-node FFmpeg grade chain targeting 118..123 deg skin hue (delegates to selfie_cam_restore)."""
    scr_dir = str(REPO_ROOT / "skills/selfie-cam-restore/scripts")
    if scr_dir not in sys.path:
        sys.path.insert(0, scr_dir)
    import selfie_cam_restore as scr_mod  # noqa: E402

    return scr_mod.build_4node_grade_vf(include_finish=False)


class EpisodeQueueLock:
    """Process-wide exclusive `flock` serializing multi-episode `run-pack` invocations on shared workstation hardware."""

    def __init__(self, lock_path: Path = DEFAULT_QUEUE_LOCK, non_blocking: bool = False) -> None:
        self.lock_path = Path(lock_path)
        self.non_blocking = bool(non_blocking)
        self._fd: int | None = None
        self._prev_env: dict[str, str | None] = {}

    def __enter__(self) -> "EpisodeQueueLock":
        self.lock_path.parent.mkdir(parents=True, exist_ok=True)
        if self.lock_path.is_symlink():
            raise OSError(f"Refusing symlink episode queue lock: {self.lock_path}")
        open_flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(str(self.lock_path), open_flags, 0o600)
        flags = fcntl.LOCK_EX | (fcntl.LOCK_NB if self.non_blocking else 0)
        try:
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode):
                raise OSError(f"Refusing non-regular episode queue lock: {self.lock_path}")
            fcntl.flock(fd, flags)
            os.ftruncate(fd, 0)
            os.write(fd, f"pid={os.getpid()} acquired_at={time.time():.3f}\n".encode("utf-8"))
        except BlockingIOError as exc:
            os.close(fd)
            raise RuntimeError(f"Episode queue lock is currently held by another process: {self.lock_path}") from exc
        except BaseException:
            os.close(fd)
            raise
        self._fd = fd
        for k, v in (
            ("CHAOSCUT_QUEUE_LOCK_PATH", str(self.lock_path)),
            ("CHAOSCUT_QUEUE_LOCK_HELD", "1"),
        ):
            self._prev_env[k] = os.environ.get(k)
            os.environ[k] = v
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        for k, prev in self._prev_env.items():
            if prev is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = prev
        self._prev_env.clear()
        if self._fd is not None:
            try:
                fcntl.flock(self._fd, fcntl.LOCK_UN)
            finally:
                os.close(self._fd)
                self._fd = None


MAX_ZIP_EXTRACT_BYTES = 2 * 1024 * 1024 * 1024
_SLUG_RE = re.compile(r"^[A-Za-z0-9._-]+$")


def _stage_pack_into_workdir(pack_path: Path, workdir: Path) -> Path:
    """Unpack `episode_pack.zip` or copy an episode directory into `workdir/pack` safely (rejecting zip-slip & symlinks)."""
    pack_dst = workdir / "pack"
    pack_dst.mkdir(parents=True, exist_ok=True)
    dst_root = pack_dst.resolve()

    if pack_path.is_symlink():
        raise ValueError(f"Episode pack symlink rejected: {pack_path}")

    if pack_path.is_file() and zipfile.is_zipfile(pack_path):
        total_bytes = 0
        with zipfile.ZipFile(pack_path, "r") as zf:
            names = [zi.filename for zi in zf.infolist() if not zi.is_dir()]
            # Strip single common top-level directory inside zip if present
            top_parts = {Path(n).parts[0] for n in names if Path(n).parts}
            strip_prefix = ""
            if len(top_parts) == 1:
                only = next(iter(top_parts))
                if all(Path(n).parts[0] == only and len(Path(n).parts) > 1 for n in names):
                    strip_prefix = only + "/"
            for zi in zf.infolist():
                if zi.is_dir():
                    continue
                if ((zi.external_attr >> 16) & 0o170000) == 0o120000:
                    raise ValueError(f"Zip symlink member rejected: {zi.filename!r}")
                rel_name = zi.filename[len(strip_prefix) :] if (strip_prefix and zi.filename.startswith(strip_prefix)) else zi.filename
                if not rel_name or rel_name.startswith("/") or ".." in Path(rel_name).parts:
                    raise ValueError(f"Unsafe zip member rejected: {zi.filename!r}")
                target = (pack_dst / rel_name).resolve()
                if not target.is_relative_to(dst_root):
                    raise ValueError(f"Zip-slip path rejected: {zi.filename!r}")
                target.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(zi, "r") as src_f, open(target, "wb") as out_f:
                    while True:
                        chunk = src_f.read(65_536)
                        if not chunk:
                            break
                        total_bytes += len(chunk)
                        if total_bytes > MAX_ZIP_EXTRACT_BYTES:
                            raise ValueError(f"Episode pack zip exceeds {MAX_ZIP_EXTRACT_BYTES} B extraction cap")
                        out_f.write(chunk)
        return pack_dst

    if pack_path.is_dir():
        for root_dir, dirnames, filenames in os.walk(pack_path, followlinks=False):
            base = Path(root_dir)
            for entry in [*dirnames, *filenames]:
                if (base / entry).is_symlink():
                    raise ValueError(f"Symlink inside episode pack rejected: {base / entry}")
        shutil.copytree(pack_path, pack_dst, dirs_exist_ok=True, symlinks=True)
        return pack_dst

    raise FileNotFoundError(f"Episode pack must be an existing directory or .zip archive: {pack_path}")


def _discover_raw_take(workdir: Path, pack_dir: Path, explicit_raw: Path | None = None) -> Path | None:
    if explicit_raw is not None:
        return explicit_raw if explicit_raw.is_file() else None
    for folder in (workdir / "inputs", pack_dir / "inputs", pack_dir):
        if not folder.is_dir():
            continue
        vids = sorted(
            p for p in folder.iterdir()
            if p.is_file()
            and p.suffix.lower() in (".mp4", ".mov", ".mkv")
            and not p.name.startswith("retro - ")
            and "broll" not in p.name.lower()
        )
        if vids:
            return vids[0]
    return None


def _discover_static_backdrop(pack_dir: Path) -> Path | None:
    for rel in ("assets/backgrounds", "remotion/public/backgrounds", "backgrounds"):
        d = pack_dir / rel
        if d.is_dir():
            imgs = sorted(p for p in d.iterdir() if p.is_file() and p.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp"))
            if imgs:
                return imgs[0]
    return None


def _discover_bgm_candidates(audio_dir: Path) -> list[Path]:
    """Return sorted complete BGM stems, excluding symlinks and *.part / *.part.<ext> files."""
    if not audio_dir.is_dir():
        return []
    exts = {".wav", ".m4a", ".mp4"}
    cands: list[Path] = []
    for p in audio_dir.rglob("*"):
        if p.is_symlink() or not p.is_file():
            continue
        low = p.name.lower()
        if low.endswith(".part") or p.stem.lower().endswith(".part"):
            continue
        if p.suffix.lower() in exts:
            cands.append(p)
    return sorted(cands)


def _resolve_render_audio_wav(remotion_dir: Path, work_sub: Path) -> Path | None:
    """Resolve the lossless 24-bit PCM audio track for `render_short.sh --audio-wav` (single-gen AAC)."""
    for cand in (
        remotion_dir / "public/audio_bus_48k.wav",
        remotion_dir / "public/audio/master_mix_48k.wav",
        work_sub / "audio_bus_48k.wav",
        work_sub / "voice_clean_14lufs.wav",
    ):
        if cand.is_file():
            return cand
    return None


def build_dag_spec(
    episode_slug: str,
    pack_dir: Path,
    workdir: Path,
    *,
    raw_take: Path | None = None,
    lock_path: Path = DEFAULT_QUEUE_LOCK,
    two_lane: bool = True,
    birefnet_batch: int = 4,
    birefnet_stride: int = 1,
) -> dict[str, Any]:
    """Build deterministic ChaosCut v4.2 two-lane CPU+GPU DAG manifest for `run-pack`."""
    work_sub = workdir / "work"
    out_dir = workdir / "output"
    backdrop = _discover_static_backdrop(pack_dir)
    final_mp4 = out_dir / f"{episode_slug}_v4_2_final.mp4"
    debug_json = out_dir / f"{episode_slug}_v4_2_final.debug_report.json"
    remotion_dir = pack_dir / "remotion"
    audio_wav_hint = _resolve_render_audio_wav(remotion_dir, work_sub) or (work_sub / "voice_clean_14lufs.wav")

    return {
        "schema": "chaoscut.episode_dag.v4.2",
        "episode": episode_slug,
        "packDir": str(pack_dir),
        "workdir": str(workdir),
        "queueLockPath": str(lock_path),
        "twoLaneConcurrency": bool(two_lane),
        "gpuMutexEnforced": True,
        "strictGpuEnforced": True,
        "rawTake": str(raw_take) if raw_take else None,
        "staticBackdropPng": str(backdrop) if backdrop else None,
        "lanes": {
            "preflight": [
                {"id": "validate_pack", "script": str(SCRIPT_DIR / "validate_episode_pack_completeness.py")},
                {"id": "workstation_preflight", "script": str(SCRIPT_DIR / "workstation_preflight.py")},
            ],
            "lane_a_audio_cpu": [
                {
                    "id": "voice_cleanup_studio_v1",
                    "script": str(REPO_ROOT / "skills/voice-cleanup-loudness/scripts/voice_chain.sh"),
                    "flags": ["--studio", "--telemetry-report", str(debug_json)],
                    "out": str(work_sub / "voice_clean_14lufs.wav"),
                },
                {
                    "id": "dynamic_vocal_pocket_bgm",
                    "script": str(REPO_ROOT / "skills/bgm-vocal-pocket-mix/scripts/bgm_vocal_pocket.sh"),
                    "flags": ["--voice-ref", str(work_sub / "voice_clean_14lufs.wav")],
                    "out": str(work_sub / "bgm_pocket_25lufs.wav"),
                },
            ],
            "lane_b_video_gpu": [
                {
                    "id": "face_boxes_once",
                    "script": str(REPO_ROOT / "skills/video-matting-flicker-free/scripts/face_boxes.py"),
                    "out": str(work_sub / "source_face_boxes.json"),
                },
                {
                    "id": "stream_matte_b4_fused",
                    "script": str(SCRIPT_DIR / "stream_matte.py"),
                    "flags": [
                        "--device", "cuda:0",
                        "--batch-size", str(birefnet_batch),
                        "--birefnet-stride", str(birefnet_stride),
                        "--fused-post",
                        "--telemetry-report", str(debug_json),
                    ],
                    "out": str(work_sub / "presenter_alpha_fused.mkv"),
                },
                {
                    "id": "gpu_fused_fastdvdnet_10bit",
                    "script": str(REPO_ROOT / "skills/temporal-denoise/scripts/character_video_denoise.py"),
                    "flags": [
                        "denoise-video",
                        "--backend", "fastdvdnet-masked",
                        "--require-neural",
                        "--device", "cuda:0",
                        "--face-boxes", str(work_sub / "source_face_boxes.json"),
                        "--telemetry-report", str(debug_json),
                    ],
                    "out": str(work_sub / "presenter_denoised_10bit.mkv"),
                },
                {
                    "id": "studio_camera_polish",
                    "script": str(REPO_ROOT / "skills/presenter-matting/scripts/studio_camera_polish.py"),
                    "flags": ["--device", "cuda:0"],
                    "out": str(work_sub / "presenter_polished_rgb.mkv"),
                },
                {
                    "id": "direct_png_light_wrap",
                    "script": str(REPO_ROOT / "skills/matte-temporal-smoothing/scripts/light_wrap.py"),
                    "flags": ["--device", "cuda:0", "--no-clean"],
                    "out": str(work_sub / "presenter_wrapped_ffv1.mkv"),
                },
            ],
            "join_layout_render_qa": [
                {
                    "id": "auto_fit_face_layout",
                    "script": str(REPO_ROOT / "skills/presenter-framing-vertical/scripts/auto_fit_face_layout.py"),
                    "flags": ["--apply", "--face-boxes", str(work_sub / "source_face_boxes_full.json")],
                },
                {
                    "id": "remotion_angle_egl_and_qa",
                    "script": str(REPO_ROOT / "skills/remotion-vertical-short/scripts/render_short.sh"),
                    "flags": ["--remotion-dir", str(remotion_dir), "--audio-wav", str(audio_wav_hint)],
                    "env": {"REMOTION_GL": "angle-egl", "CHAOSCUT_STRICT_GPU": "1", "MATTE_FACE_BOXES": str(work_sub / "source_face_boxes.json"), "LAYOUT_FACE_BOXES": str(work_sub / "source_face_boxes_full.json")},
                    "out": str(final_mp4),
                },
            ],
            "post_delivery_retro": [
                {
                    "id": "retro_check",
                    "script": str(REPO_ROOT / "skills/video-retrospective/scripts/retro_check.py"),
                    "flags": ["--append"],
                },
                {
                    "id": "retro_trend",
                    "script": str(REPO_ROOT / "skills/video-retrospective/scripts/retro_trend.py"),
                    "flags": ["--json"],
                },
            ],
        },
        "deliverables": {
            "finalMp4": str(final_mp4),
            "debugReportJson": str(debug_json),
            "debugReportMd": str(out_dir / f"{episode_slug}_v4_2_final.debug_report.md"),
        },
    }


def _release_gpusched_lease(bin_path: str, lid: str, exc_type: Any) -> bool:
    """Release a gpusched lease; raise on clean exit failure, log-only if an exception is active."""
    try:
        rel = subprocess.run([bin_path, "release", lid], capture_output=True, text=True, timeout=30, check=False)
    except (OSError, subprocess.SubprocessError) as rel_exc:
        err_msg = json.dumps({"ok": False, "error": "gpusched_release_failed", "lease_id": lid, "detail": str(rel_exc)})
        print(err_msg, file=sys.stderr)
        if exc_type is None:
            raise RuntimeError(err_msg) from rel_exc
        return False
    if rel.returncode != 0:
        err_msg = json.dumps({
            "ok": False,
            "error": "gpusched_release_failed",
            "lease_id": lid,
            "returncode": rel.returncode,
            "stderr": (rel.stderr or "").strip()[:300],
        })
        print(err_msg, file=sys.stderr)
        if exc_type is None:
            raise RuntimeError(err_msg)
    return False


def run_episode_pack(
    pack_path: Path,
    workdir: Path,
    *,
    episode_slug: str = "",
    raw_take: Path | None = None,
    lock_path: Path = DEFAULT_QUEUE_LOCK,
    non_blocking_lock: bool = False,
    two_lane: bool = True,
    birefnet_batch: int = 4,
    birefnet_stride: int = 1,
    comp_id: str = "Short",
    skip_workstation_preflight: bool = False,
    allow_cpu_fallback: bool = False,
    dry_run: bool = False,
    retro_yaml: Path | None = None,
    require_retro: bool = False,
    append_retro: bool = False,
) -> dict[str, Any]:
    """Acquire `~/.cache/chaos-cut/episode_queue.lock`, validate pack, and execute (or dry-run) the v4.2 DAG."""
    t0 = time.monotonic()
    if retro_yaml is not None and not Path(retro_yaml).is_file():
        raise FileNotFoundError(f"Explicit retrospective file not found: {retro_yaml}")
    slug = episode_slug.strip() or pack_path.stem.replace("_episode_pack", "").replace("-episode-pack", "")
    if not slug or slug in (".", "..") or not _SLUG_RE.fullmatch(slug):
        raise ValueError(f"Invalid episode slug: {slug!r}")
    workdir = Path(workdir).resolve()
    workdir.mkdir(parents=True, exist_ok=True)
    worktree_symlink_guard.repair_shared_symlinks(workdir, REPO_ROOT)

    with EpisodeQueueLock(lock_path=lock_path, non_blocking=non_blocking_lock):
        staged_pack = _stage_pack_into_workdir(pack_path, workdir)
        val_rep = pack_validator.validate_pack(staged_pack)
        if not val_rep["ok"]:
            raise ValueError(f"Episode pack failed completeness preflight ({val_rep['error_count']} errors): {val_rep['errors']}")

        discovered_raw = _discover_raw_take(workdir, staged_pack, explicit_raw=raw_take)
        dag = build_dag_spec(
            slug,
            staged_pack,
            workdir,
            raw_take=discovered_raw,
            lock_path=lock_path,
            two_lane=two_lane,
            birefnet_batch=birefnet_batch,
            birefnet_stride=birefnet_stride,
        )
        if dry_run:
            return {
                "ok": True,
                "dryRun": True,
                "lockAcquired": str(lock_path),
                "packValidation": val_rep,
                "dag": dag,
                "durationSec": round(time.monotonic() - t0, 3),
            }

        if not skip_workstation_preflight:
            subprocess.run([sys.executable, str(SCRIPT_DIR / "workstation_preflight.py")], check=True, timeout=120)
        else:
            print("WARN [NON-DELIVERABLE]: skip_workstation_preflight=True bypassed workstation_preflight.py", file=sys.stderr)

        if discovered_raw is None or not discovered_raw.is_file():
            raise FileNotFoundError(
                f"No raw camera take found in {workdir / 'inputs'} or {staged_pack}; pass --raw-take PATH or run gdrive-episode-lifecycle pull first."
            )

        gpusched_lease_id: str | None = None
        gs_bin = shutil.which("gpusched")
        acq_timeout_raw = os.environ.get("GPUSCHED_ACQUIRE_TIMEOUT_S", "1800").strip()
        try:
            acq_timeout_s = int(acq_timeout_raw)
        except ValueError as exc:
            raise ValueError(f"Invalid GPUSCHED_ACQUIRE_TIMEOUT_S={acq_timeout_raw!r}: must be a positive integer") from exc
        if acq_timeout_s <= 0:
            raise ValueError(f"Invalid GPUSCHED_ACQUIRE_TIMEOUT_S={acq_timeout_s}: must be > 0")

        with contextlib.ExitStack() as lease_stack:
            if gs_bin and not allow_cpu_fallback and not os.environ.get("GPUSCHED_JOB") and not os.environ.get("GPUSCHED_LEASE_ID"):
                gpuwatch_active = False
                try:
                    svc = subprocess.run(
                        ["systemctl", "--user", "is-active", "gpuwatch.service"],
                        capture_output=True, text=True, timeout=5, check=False,
                    )
                    gpuwatch_active = svc.returncode == 0 and svc.stdout.strip() == "active"
                    if svc.returncode not in (0, 3, 4):
                        print(
                            json.dumps({
                                "ok": False,
                                "warning": "gpuwatch_probe_error",
                                "returncode": svc.returncode,
                                "stderr": (svc.stderr or "").strip()[:200],
                            }),
                            file=sys.stderr,
                        )
                except subprocess.TimeoutExpired as exc:
                    err_payload = {
                        "ok": False,
                        "error": "gpusched_timeout",
                        "cmd": exc.cmd if isinstance(exc.cmd, (str, list)) else str(exc.cmd),
                        "timeout_s": exc.timeout,
                        "hint": "check `gpuwatch status` and release any orphan gpusched lease before retrying",
                    }
                    print(json.dumps(err_payload), file=sys.stderr)
                    raise RuntimeError(
                        f"GPU scheduler command timed out after {exc.timeout}s; refusing to run unleased"
                    ) from exc
                except (OSError, subprocess.SubprocessError) as probe_exc:
                    print(
                        json.dumps({"ok": False, "warning": "gpuwatch_probe_failed", "detail": str(probe_exc)}),
                        file=sys.stderr,
                    )
                if gpuwatch_active:
                    try:
                        acq = subprocess.run(
                            [gs_bin, "acquire", "--name", f"episode_dag_{slug}", "--vram", "2560", "--cpu"],
                            capture_output=True, text=True,
                            timeout=acq_timeout_s,
                            check=False,
                        )
                        if acq.returncode != 0 or not acq.stdout.strip():
                            raise RuntimeError(
                                f"gpusched acquire exited {acq.returncode}: {(acq.stderr or '').strip()[:300]}"
                            )
                        parsed_acq = json.loads(acq.stdout.strip().splitlines()[-1])
                        raw_lid = parsed_acq.get("lease_id") if isinstance(parsed_acq, dict) else None
                        if not isinstance(raw_lid, str) or not raw_lid.strip():
                            raise ValueError("gpusched acquire output missing non-empty lease_id")
                        gpusched_lease_id = raw_lid.strip()
                        lease_stack.push(
                            lambda exc_type, _exc, _tb, b=gs_bin, lid=gpusched_lease_id: _release_gpusched_lease(b, lid, exc_type)
                        )
                    except subprocess.TimeoutExpired as exc:
                        err_payload = {
                            "ok": False,
                            "error": "gpusched_timeout",
                            "cmd": exc.cmd if isinstance(exc.cmd, (str, list)) else str(exc.cmd),
                            "timeout_s": exc.timeout,
                            "hint": "check `gpuwatch status` and release any orphan gpusched lease before retrying",
                        }
                        print(json.dumps(err_payload), file=sys.stderr)
                        raise RuntimeError(
                            f"GPU scheduler command timed out after {exc.timeout}s; refusing to run unleased"
                        ) from exc
                    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as acq_exc:
                        err_payload = {
                            "ok": False,
                            "error": "gpusched_acquire_failed",
                            "detail": str(acq_exc),
                            "hint": "gpuwatch.service is active; fix gpusched before retrying",
                        }
                        print(json.dumps(err_payload), file=sys.stderr)
                        raise RuntimeError(
                            f"gpusched acquire failed while gpuwatch.service is active; refusing to run unleased: {acq_exc}"
                        ) from acq_exc

            _rep = _run_episode_pack_body(
                slug=slug,
                staged_pack=staged_pack,
                workdir=workdir,
                discovered_raw=discovered_raw,
                val_rep=val_rep,
                dag=dag,
                lock_path=lock_path,
                two_lane=two_lane,
                birefnet_batch=birefnet_batch,
                birefnet_stride=birefnet_stride,
                comp_id=comp_id,
                allow_cpu_fallback=allow_cpu_fallback,
                retro_yaml=retro_yaml,
                require_retro=require_retro,
                append_retro=append_retro,
                gpusched_lease_id=gpusched_lease_id,
                t0=t0,
            )
            _rep["non_deliverable_workstation_preflight_skipped"] = bool(skip_workstation_preflight)
            return _rep


def _run_episode_pack_body(
    *,
    slug: str,
    staged_pack: Path,
    workdir: Path,
    discovered_raw: Path,
    val_rep: dict[str, Any],
    dag: dict[str, Any],
    lock_path: Path,
    two_lane: bool,
    birefnet_batch: int,
    birefnet_stride: int,
    comp_id: str,
    allow_cpu_fallback: bool,
    retro_yaml: Path | None,
    require_retro: bool,
    append_retro: bool,
    gpusched_lease_id: str | None,
    t0: float,
) -> dict[str, Any]:

        work_sub = workdir / "work"
        out_dir = workdir / "output"
        work_sub.mkdir(parents=True, exist_ok=True)
        out_dir.mkdir(parents=True, exist_ok=True)
        debug_json = Path(dag["deliverables"]["debugReportJson"])
        gpu_mutex = threading.Lock()
        telemetry_lock = threading.Lock()

        def _rec_stage(
            st_name: str,
            *,
            duration_s: float,
            backend: str,
            compute_backend: str,
            status: str = "ok",
            resources: dict[str, Any] | None = None,
            settings: dict[str, Any] | None = None,
            metrics: dict[str, Any] | None = None,
        ) -> None:
            with telemetry_lock:
                r = pipeline_telemetry.PipelineTelemetryRecorder(
                    debug_json, episode_slug=slug, final_output=dag["deliverables"]["finalMp4"]
                )
                r.record_stage(
                    st_name,
                    duration_s=duration_s,
                    status=status,
                    backend=backend,
                    compute_backend=compute_backend,
                    resources=resources,
                    settings=settings,
                    metrics=metrics,
                )
                r.save()

        def _run_sampled(st_name: str, cmd: list[str], *, backend: str, compute_backend: str, settings: dict[str, Any] | None = None) -> None:
            sampler = pipeline_telemetry.StageResourceSampler(compute_backend=compute_backend).start()
            t_s0 = time.monotonic()
            st_status = "ok"
            try:
                subprocess.run(cmd, check=True, timeout=1800)
            except Exception:
                st_status = "fail"
                raise
            finally:
                res_s = sampler.stop()
                _rec_stage(
                    st_name,
                    duration_s=time.monotonic() - t_s0,
                    backend=backend,
                    compute_backend=compute_backend,
                    status=st_status,
                    resources=res_s,
                    settings=settings,
                )

        with telemetry_lock:
            init_rec = pipeline_telemetry.PipelineTelemetryRecorder(
                debug_json,
                episode_slug=slug,
                final_output=dag["deliverables"]["finalMp4"],
                run_config={"two_lane": two_lane, "allow_cpu_fallback": allow_cpu_fallback, "comp_id": comp_id},
            )
            init_rec.record_stage(
                "pack_and_ingest_preflight",
                duration_s=round(time.monotonic() - t0, 4),
                backend="pack_validator+source_discovery",
                compute_backend="cpu",
                metrics={"pack_errors": val_rep.get("error_count", 0)},
            )
            init_rec.record_quality_gate(
                "shift_left_preflight",
                verdict="PASS" if val_rep.get("ok") else "FAIL",
                stage="preflight",
                metrics={"error_count": val_rep.get("error_count", 0)},
            )
            init_rec.save()

        voice_raw = work_sub / "voice_extracted.wav"
        voice_clean = work_sub / "voice_clean_14lufs.wav"
        bgm_pocket = work_sub / "bgm_pocket_25lufs.wav"
        face_boxes = work_sub / "source_face_boxes.json"
        face_boxes_full = work_sub / "source_face_boxes_full.json"
        alpha_raw = work_sub / "presenter_alpha_raw.mkv"
        alpha_fused = work_sub / "presenter_alpha_fused.mkv"
        denoised_mkv = work_sub / "presenter_denoised_10bit.mkv"
        delighted_mkv = work_sub / "presenter_delighted_10bit.mkv"
        graded_mkv = work_sub / "presenter_graded_10bit.mkv"
        polished_fg = work_sub / "presenter_polished_rgb.mkv"
        polished_alpha = work_sub / "presenter_polished_alpha.mkv"
        fg_decontam = work_sub / "presenter_decontam_10bit.mkv"
        alpha_decontam = work_sub / "presenter_alpha_decontam.mkv"
        wrapped_mkv = work_sub / "presenter_wrapped_ffv1.mkv"

        def _run_lane_a() -> dict[str, Any]:
            t_a0 = time.monotonic()
            voice_telem = work_sub / "voice_telemetry.json"
            # Preserve source channels for stereo telemetry (Lane A runs voice_chain.sh --studio; WPE stays opt-in via
            # podcast_voice_isolator.py --use-wpe; non-studio voice_chain.sh downmixes mono internally).
            _run_sampled(
                "audio_extract_raw",
                ["nice", "-n", "10", "ffmpeg", "-nostdin", "-v", "error", "-y", "-threads", "7", "-i", str(discovered_raw), "-vn", "-threads", "7", "-ar", str(int(house_standards.get("qa_thresholds.audio_sample_rate_hz"))), "-c:a", "pcm_s24le", str(voice_raw)],
                backend="ffmpeg-pcm_s24le",
                compute_backend="cpu",
            )
            # Route Lane A through the owner-approved v1_voice_edit studio chain (#149: 01 A > B; WPE off by default per 02b #162).
            _run_sampled(
                "audio_studio_dereverb",
                [
                    "bash",
                    str(REPO_ROOT / "skills/voice-cleanup-loudness/scripts/voice_chain.sh"),
                    "--studio",
                    "--telemetry-report", str(debug_json),
                    "--telemetry-json", str(voice_telem),
                    "--",
                    str(voice_raw),
                    str(voice_clean),
                    "0",
                ],
                backend="voice_chain.sh",
                compute_backend="hybrid" if not allow_cpu_fallback else "cpu",
            )
            _run_sampled(
                "shift_left_studio_voice_qa",
                [
                    sys.executable,
                    str(REPO_ROOT / "skills/video-qa-gate/scripts/voiceqa.py"),
                    "--check-studio",
                    "--allow-no-wpe",
                    "--telemetry", str(voice_telem),
                    str(voice_raw),
                    str(voice_clean),
                ],
                backend="voiceqa-cpu",
                compute_backend="cpu",
            )
            # Carve BGM dynamically against cleaned voice if pack carries a BGM stem
            bgm_cands = _discover_bgm_candidates(staged_pack / "audio")
            if bgm_cands:
                _run_sampled(
                    "bgm_vocal_pocket",
                    [
                        "bash",
                        str(REPO_ROOT / "skills/bgm-vocal-pocket-mix/scripts/bgm_vocal_pocket.sh"),
                        "--voice-ref", str(voice_clean),
                        "--",
                        str(bgm_cands[0]),
                        str(bgm_pocket),
                    ],
                    backend="bgm_vocal_pocket.sh",
                    compute_backend="cpu",
                )
            return {"laneA_sec": round(time.monotonic() - t_a0, 3), "voiceClean": str(voice_clean)}

        def _ensure_cfr_plate(src_video: Path, work_dir: Path) -> Path:
            cfr_script = REPO_ROOT / "skills/video-qa-gate/scripts/cfr_check.py"
            cfr_max = str(house_standards.get("qa_thresholds.cfr_max_jitter_frames"))
            probe_res = subprocess.run(
                [sys.executable, str(cfr_script), str(src_video), "--max-jitter", cfr_max],
                capture_output=True, text=True, check=False, timeout=120,
            )
            if probe_res.returncode == 0:
                return src_video
            cfr_out = work_dir / "presenter_cfr.mkv"
            conform_vf = str(house_standards.get("picture.conform_vf"))
            _run_sampled(
                "vfr_to_cfr_conform",
                [
                    "nice", "-n", "10", "ffmpeg", "-nostdin", "-v", "error", "-y", "-threads", "7", "-filter_threads", "7", "-i", str(src_video),
                    "-threads", "7", "-vf", conform_vf, "-c:v", "ffv1", "-level", "3", "-pix_fmt", "yuv444p10le",
                    "-an", str(cfr_out),
                ],
                backend="ffv1-cfr-conform",
                compute_backend="cpu",
            )
            return cfr_out

        def _run_lane_b() -> dict[str, Any]:
            t_b0 = time.monotonic()
            dev_flag = "cpu" if allow_cpu_fallback else "cuda:0"
            comp_dev = "cpu" if allow_cpu_fallback else "gpu"
            plate_input = _ensure_cfr_plate(discovered_raw, work_sub)
            _run_sampled(
                "face_boxes_track",
                [
                    sys.executable, str(REPO_ROOT / "skills/video-matting-flicker-free/scripts/face_boxes.py"),
                    str(plate_input), str(face_boxes), "--full-out", str(face_boxes_full),
                ],
                backend="yunet-opencv",
                compute_backend="cpu",
            )
            with gpu_mutex:
                _run_sampled(
                    "stream_matte",
                    [
                        sys.executable, str(SCRIPT_DIR / "stream_matte.py"),
                        "--in-video", str(plate_input),
                        "--alpha-out", str(alpha_raw),
                        "--device", dev_flag,
                        "--batch-size", str(birefnet_batch),
                        "--birefnet-stride", str(birefnet_stride),
                        "--telemetry-report", str(debug_json),
                    ],
                    backend="birefnet+vitmatte",
                    compute_backend=comp_dev,
                )
            with gpu_mutex:
                denoise_cmd = [
                    sys.executable, str(REPO_ROOT / "skills/temporal-denoise/scripts/character_video_denoise.py"),
                    "denoise-video",
                    "--in", str(plate_input),
                    "--out", str(denoised_mkv),
                    "--alpha", str(alpha_raw),
                    "--face-boxes", str(face_boxes_full),
                    "--backend", "fastdvdnet-masked",
                    "--device", dev_flag,
                    "--telemetry-report", str(debug_json),
                ]
                denoise_cmd.extend(["--allow-cpu-fallback"] if allow_cpu_fallback else ["--require-neural"])
                _run_sampled(
                    "character_video_denoise",
                    denoise_cmd,
                    backend="fastdvdnet-masked",
                    compute_backend=comp_dev,
                )
            # Apply A0 low-frequency shadow delight + 0/0 16-bit 4-node skin-line grade via sampled subprocesses
            _run_sampled(
                "a0_delight",
                [
                    sys.executable, str(REPO_ROOT / "skills/selfie-cam-restore/scripts/selfie_cam_restore.py"),
                    "delight-a0",
                    "--input", str(denoised_mkv),
                    "--output", str(delighted_mkv),
                    "--face-boxes", str(face_boxes_full),
                ],
                backend="a0-delight-yuv444p10le",
                compute_backend="cpu",
            )
            grade_vf = build_presenter_4node_grade_vf()
            _run_sampled(
                "presenter_4node_grade",
                [
                    "nice", "-n", "10", "ffmpeg", "-nostdin", "-v", "error", "-y", "-threads", "7", "-filter_threads", "7", "-sws_dither", "none",
                    "-i", str(delighted_mkv), "-threads", "7", "-vf", grade_vf,
                    "-c:v", "ffv1", "-level", "3", "-pix_fmt", "yuv444p10le",
                    "-color_range", "tv", "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709",
                    "-an", str(graded_mkv),
                ],
                backend="16bit-4node-yuv444p10le",
                compute_backend="cpu",
            )
            _run_sampled(
                "studio_camera_polish",
                [
                    sys.executable, str(REPO_ROOT / "skills/presenter-matting/scripts/studio_camera_polish.py"),
                    "--fg-in", str(graded_mkv),
                    "--fg-out", str(polished_fg),
                    "--alpha-in", str(alpha_raw),
                    "--alpha-out", str(polished_alpha),
                    "--face-boxes", str(face_boxes_full),
                    "--device", dev_flag,
                ],
                backend="studio_camera_polish-bg-locked",
                compute_backend=comp_dev,
            )
            _run_sampled(
                "shift_left_jitter_gate",
                [
                    sys.executable, str(REPO_ROOT / "skills/video-qa-gate/scripts/jitter_gate.py"),
                    str(plate_input),
                    str(polished_fg),
                    "--face-boxes", str(face_boxes_full),
                    "--polish-manifest", str(polished_fg.with_suffix(".polish_manifest.json")),
                    "--out", str(work_sub / "jitter_vs_raw.json"),
                ],
                backend="jitter_gate-cpu",
                compute_backend="cpu",
            )
            _run_sampled(
                "fused_matte_post",
                [
                    sys.executable, str(REPO_ROOT / "skills/video-matting-flicker-free/scripts/fused_matte_post.py"),
                    "--alpha-in", str(polished_alpha),
                    "--alpha-out", str(alpha_decontam),
                    "--fg-in", str(polished_fg),
                    "--fg-out", str(fg_decontam),
                    "--device", dev_flag,
                ],
                backend="fused_matte_post-7px-decontam",
                compute_backend=comp_dev,
            )
            backdrop = _discover_static_backdrop(staged_pack)
            if backdrop is not None:
                _run_sampled(
                    "light_wrap_composite",
                    [
                        sys.executable, str(REPO_ROOT / "skills/matte-temporal-smoothing/scripts/light_wrap.py"),
                        str(fg_decontam),
                        str(alpha_decontam),
                        str(backdrop),
                        str(wrapped_mkv),
                        "--device", dev_flag,
                        "--protect-dark",
                        "--no-clean",
                    ],
                    backend="light_wrap-no-clean",
                    compute_backend=comp_dev,
                )
            remotion_aroll = staged_pack / "remotion/public/aroll/aroll_studio.mp4"
            if wrapped_mkv.is_file() and remotion_aroll.parent.is_dir():
                use_nv = not allow_cpu_fallback and house_standards.nvenc_available()
                stage_cmd = lossy_generation.build_pre_remotion_stage_cmd(
                    wrapped_mkv,
                    remotion_aroll,
                    lossless=False,
                    use_nvenc=use_nv,
                )
                _run_sampled(
                    "pre_remotion_aroll_stage",
                    stage_cmd,
                    backend="h264_nvenc-constqp" if use_nv else "libx264-constqp",
                    compute_backend="gpu" if use_nv else "cpu",
                )
            return {"laneB_sec": round(time.monotonic() - t_b0, 3), "denoised": str(denoised_mkv)}

        if two_lane:
            with ThreadPoolExecutor(max_workers=2) as pool:
                fa = pool.submit(_run_lane_a)
                fb = pool.submit(_run_lane_b)
                res_a = fa.result()
                res_b = fb.result()
        else:
            res_a = _run_lane_a()
            res_b = _run_lane_b()

        remotion_dir = staged_pack / "remotion"
        sb_json = remotion_dir / "public/data/storyboard.json"
        kit_json = remotion_dir / "public/brand/brand-kit.json"
        if sb_json.is_file() and kit_json.is_file() and face_boxes_full.is_file():
            _run_sampled(
                "auto_fit_face_layout",
                [
                    sys.executable,
                    str(REPO_ROOT / "skills/presenter-framing-vertical/scripts/auto_fit_face_layout.py"),
                    "--storyboard", str(sb_json),
                    "--brand-kit", str(kit_json),
                    "--face-boxes", str(face_boxes_full),
                    "--apply",
                ],
                backend="auto_fit_face_layout",
                compute_backend="cpu",
            )

        rendered = False
        audio_wav = _resolve_render_audio_wav(remotion_dir, work_sub)
        if remotion_dir.is_dir() and (remotion_dir / "package.json").is_file():
            env = dict(os.environ)
            env["RENDER_LOCK"] = str(lock_path)
            env["CHAOSCUT_QUEUE_LOCK_HELD"] = "1"
            if gpusched_lease_id:
                env["GPUSCHED_LEASE_ID"] = gpusched_lease_id
            env["MATTE_FACE_BOXES"] = str(face_boxes)
            env["LAYOUT_FACE_BOXES"] = str(face_boxes_full)
            env["JITTER_FACE_BOXES"] = str(face_boxes_full)
            polish_man = polished_fg.with_suffix(".polish_manifest.json")
            if polish_man.is_file():
                env["POLISH_MANIFEST_JSON"] = str(polish_man)
            env["DEBUG_REPORT_JSON"] = str(debug_json)
            env["SELFIE_RESTORE_RAW"] = str(discovered_raw)
            if voice_raw.is_file():
                env["VOICE_RAW"] = str(voice_raw)
            if voice_clean.is_file():
                env["VOICE_CLEAN_STEM"] = str(voice_clean)
            voice_telem = work_sub / "voice_telemetry.json"
            if voice_telem.is_file():
                env["VOICE_TELEMETRY_JSON"] = str(voice_telem)
            precomp_plate = fg_decontam if fg_decontam.is_file() else (polished_fg if polished_fg.is_file() else graded_mkv)
            if precomp_plate.is_file():
                env["SELFIE_RESTORE_PLATE"] = str(precomp_plate)
                env["VQ_TARGET"] = str(precomp_plate)
            if not allow_cpu_fallback:
                env.setdefault("REMOTION_GL", "angle-egl")
                env["CHAOSCUT_STRICT_GPU"] = "1"
            raw_mp4 = work_sub / f"{slug}_raw_render.mp4"
            final_mp4 = Path(dag["deliverables"]["finalMp4"])
            qa_rep = out_dir / "qa_gate_report.txt"
            render_cmd = [
                "bash",
                str(REPO_ROOT / "skills/remotion-vertical-short/scripts/render_short.sh"),
                "--remotion-dir", str(remotion_dir),
            ]
            if audio_wav is not None:
                render_cmd.extend(["--audio-wav", str(audio_wav)])
            if allow_cpu_fallback:
                render_cmd.extend(["--allow-cpu-fallback", "--allow-swangle"])
            render_cmd.extend([
                "--",
                comp_id,
                str(raw_mp4),
                str(final_mp4),
                str(qa_rep),
            ])
            subprocess.run(
                render_cmd,
                env=env,
                check=True,
                timeout=1800,
            )
            rendered = True

        # Rollout opt-in: require_retro=False skips silently only when retro.yaml is absent;
        # callers in strict release flows pass --require-retro to enforce cards/aspects/video-retrospective.md.
        retro_res: dict[str, Any] = {"checked": False, "skipped": True, "non_deliverable_until_retro": True, "next_action": "RUN_VIDEO_RETROSPECTIVE"}
        retro_cand = retro_yaml
        if retro_cand is not None and not retro_cand.is_file():
            raise FileNotFoundError(f"Explicit retrospective file not found: {retro_cand}")
        if retro_cand is None:
            for cand in (staged_pack / "retro.yaml", REPO_ROOT / "episodes" / slug / "retro.yaml"):
                if cand.is_file():
                    retro_cand = cand
                    break
        if retro_cand is not None and retro_cand.is_file():
            t_r0 = time.monotonic()
            rc_cmd = [
                sys.executable,
                str(REPO_ROOT / "skills/video-retrospective/scripts/retro_check.py"),
                str(retro_cand),
                "--repo", str(REPO_ROOT),
            ]
            if append_retro:
                rc_cmd.append("--append")
            subprocess.run(rc_cmd, check=True, timeout=900)
            tr_proc = subprocess.run(
                [
                    sys.executable,
                    str(REPO_ROOT / "skills/video-retrospective/scripts/retro_trend.py"),
                    "--repo", str(REPO_ROOT),
                    "--json",
                ],
                capture_output=True,
                text=True,
                check=False,
                timeout=120,
            )
            retro_res = {
                "checked": True,
                "skipped": False,
                "retroYaml": str(retro_cand),
                "appended": bool(append_retro),
                "trendOk": tr_proc.returncode == 0,
            }
            with telemetry_lock:
                r_ret = pipeline_telemetry.PipelineTelemetryRecorder(
                    debug_json, episode_slug=slug, final_output=dag["deliverables"]["finalMp4"]
                )
                r_ret.record_stage(
                    "video_retrospective",
                    duration_s=round(time.monotonic() - t_r0, 3),
                    backend="retro_check+retro_trend",
                    compute_backend="cpu",
                )
                r_ret.record_quality_gate(
                    "video_retrospective",
                    verdict="PASS" if tr_proc.returncode == 0 else "WARN",
                    stage="retro",
                    metrics={"trendOk": tr_proc.returncode == 0},
                )
                r_ret.save()
        elif require_retro:
            raise FileNotFoundError(
                f"Mandatory video retrospective missing for {slug}: pass --retro-yaml or add episodes/{slug}/retro.yaml"
            )

        total_s = round(time.monotonic() - t0, 3)
        rec = pipeline_telemetry.PipelineTelemetryRecorder(debug_json, episode_slug=slug, final_output=dag["deliverables"]["finalMp4"])
        rec.save(explicit_total_s=total_s)
        return {
            "ok": True,
            "dryRun": False,
            "episode": slug,
            "rendered": rendered,
            "audioWav": str(audio_wav) if audio_wav is not None else None,
            "laneA": res_a,
            "laneB": res_b,
            "retro": retro_res,
            "debugReportJson": str(debug_json),
            "durationSec": total_s,
        }
