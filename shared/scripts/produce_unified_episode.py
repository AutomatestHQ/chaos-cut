#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""
ChaosCut by Automatest - Unified Single-Entrypoint Studio Orchestrator (native stack only) (`produce_unified_episode.py`, v4.0.0)

Unifies the standard way of working across `the upstream repository` under one canonical 7-stage DAG:
  Stage 1 (`PreflightRawLock`)     - Hard-blocks any previously rendered `v1` draft/output (`pipeline_rendered=true`,
                                     `retro - *`, `prev_v1*`, `raw_render*`, or `output/` path); enforces raw camera input!
  Stage 2 (`SharedPodcastAudio`)   - Runs the 10-stage 48 kHz Podcast Voice Isolation & De-Reverb chain ONCE from raw footage
                                     (`0%` dry room bleed) + continuous master at the house loudness / true-peak targets, `-26.5 LUFS` BGM bus.
  Stage 3 (`BackendAdapterOptical`)- Native stack only (owner decision 2026-12-11: the ArtCraft Crafting Apps are removed from the workflow;
                                     ffmpeg/OpenCV/Python and Remotion do every job): Python/ONNX `BEN2 + ViTMatte` +
                                     `prepare_presenter_matte_v3.py` variational decontamination -> ProRes 4444.
  Stage 4 (`SharedBBoxGeometry`)   - Runs `BBoxProbe` (`headTopY`, `sternumAnchorY`, `torsoBottomSolidY`) and solves exact
                                     bottom-anchored / desk-ledge transforms (`0.0px` floating chest gap across all 4 modes!).
  Stage 5 (`SharedRemotionUI`)     - Renders identical Remotion composition (`toneMapped={false}`, zero `drop-shadow`,
                                     no added grain (REVAMP), `<bdi>` RTL Arabic) into:
                                     `retro - <Topic> Short (v2 native).mp4`.
  Stage 6 (`StudioMaster18PointQC`)- Verifies zero outer-halo glow, zero floating torso gap, house loudness / true-peak targets,
                                     and zero unmentioned third-party/developer logos.
"""
from __future__ import annotations

import argparse
import hashlib
from importlib import metadata as importlib_metadata
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable


def _pkg_version() -> str:
    for dist_name in ("chaos-cut", "video-producer"):
        try:
            return importlib_metadata.version(dist_name)
        except importlib_metadata.PackageNotFoundError:
            continue
    return "4.0.0"

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parents[1]
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import podcast_voice_isolator as podcast_dsp
import house_standards  # noqa: E402
import prepare_presenter_matte_v3 as matte_v3
import worktree_symlink_guard  # noqa: E402
import brand_overlay_paths  # noqa: E402  (episode packs may live in a private brand overlay)

FORBIDDEN_DRAFT_NAME_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"^retro\s*-", re.I),
    re.compile(r"v\d+\s*(final|artcraft|native|draft)", re.I),
    re.compile(r"(prev_v\d+|raw_render|presenter_relit|presenter_cutout)", re.I),
)


def sha256_prefix(path: Path, max_bytes: int = 8 * 1024 * 1024) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        h.update(fh.read(max_bytes))
    return h.hexdigest()[:16]


def sha256_file(path: Path) -> str:
    """Stream full SHA-256 hex digest of a file."""
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            buf = fh.read(1024 * 1024)
            if not buf:
                break
            h.update(buf)
    return h.hexdigest()


def compute_props_sha256(props: dict[str, Any] | str | Path) -> str:
    """Compute canonical SHA-256 for render props (dict, JSON file, or raw string)."""
    if isinstance(props, Path) or (isinstance(props, str) and Path(props).is_file()):
        return sha256_file(Path(props))
    if isinstance(props, str):
        return hashlib.sha256(props.encode("utf-8")).hexdigest()
    payload = json.dumps(props, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def compute_code_tree_hash(paths: Path | list[Path]) -> str:
    """Compute deterministic SHA-256 across one or more source files/directories."""
    targets = [paths] if isinstance(paths, Path) else list(paths)
    skip_dirs = {"__pycache__", ".git", ".worktrees", ".staging"}
    files: list[tuple[str, Path]] = []
    for idx, root in enumerate(targets):
        if root.is_file():
            files.append((f"{idx}:{root.name}", root))
        elif root.is_dir():
            for p in sorted(root.rglob("*")):
                if any(part in skip_dirs for part in p.parts) or p.suffix == ".pyc":
                    continue
                if p.is_file():
                    files.append((f"{idx}:{root.name}/{p.relative_to(root).as_posix()}", p))
    h = hashlib.sha256()
    for rel, fp in sorted(files, key=lambda item: item[0]):
        h.update(rel.encode("utf-8"))
        h.update(b"\0")
        h.update(sha256_file(fp).encode("ascii"))
        h.update(b"\n")
    return h.hexdigest()


def chunk_key(code_tree_hash: str, props_sha256: str, frame_range: tuple[int, int]) -> str:
    """Return deterministic SHA-256 cache key for a render chunk."""
    code_h = str(code_tree_hash).strip().lower()
    props_h = str(props_sha256).strip().lower()
    if not code_h or not props_h:
        raise ValueError("code_tree_hash and props_sha256 must be non-empty strings")
    start_f, end_f = int(frame_range[0]), int(frame_range[1])
    if start_f < 0 or end_f < start_f:
        raise ValueError(f"Invalid frame_range: {(start_f, end_f)!r}")
    material = f"{code_h}:{props_h}:{start_f}-{end_f}".encode("utf-8")
    return hashlib.sha256(material).hexdigest()


def plan_chunks(total_frames: int, chunk_size: int) -> list[tuple[int, int]]:
    """Split [0, total_frames) into half-open (start, end) chunk ranges."""
    total = int(total_frames)
    size = int(chunk_size)
    if total <= 0 or size <= 0:
        raise ValueError(f"total_frames ({total}) and chunk_size ({size}) must be > 0")
    return [(st, min(total, st + size)) for st in range(0, total, size)]


def _write_json_atomic(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.part")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def run_resumable_chunk_render(
    chunks_dir: Path,
    code_tree_hash: str,
    props_sha256: str,
    frame_ranges: list[tuple[int, int]],
    render_chunk_fn: Callable[[tuple[int, int], Path, str], None],
    *,
    manifest_path: Path | None = None,
    verify_fn: Callable[[Path], bool] | None = None,
) -> dict[str, Any]:
    """Render video chunks with SHA-256 manifest reuse across interruptions or thermal pauses."""
    chunks_dir.mkdir(parents=True, exist_ok=True)
    eff_manifest = manifest_path if manifest_path is not None else (chunks_dir / "chunks_manifest.json")
    manifest: dict[str, Any] = {"schema": "chaoscut.chunk_manifest.v1", "chunks": {}}
    if eff_manifest.is_file():
        try:
            loaded = json.loads(eff_manifest.read_text(encoding="utf-8"))
            if isinstance(loaded, dict) and isinstance(loaded.get("chunks"), dict):
                manifest = loaded
        except (OSError, json.JSONDecodeError):
            manifest = {"schema": "chaoscut.chunk_manifest.v1", "chunks": {}}

    entries: dict[str, Any] = manifest["chunks"]
    rendered: list[str] = []
    reused: list[str] = []
    ordered_chunks: list[dict[str, Any]] = []

    for idx, fr in enumerate(frame_ranges):
        key = chunk_key(code_tree_hash, props_sha256, fr)
        seg_path = chunks_dir / f"chunk_{idx:04d}_{key[:12]}.mp4"
        existing = entries.get(key)
        can_reuse = False
        if isinstance(existing, dict) and existing.get("verified") is True:
            rec_path = Path(str(existing.get("path", "")))
            if rec_path.is_file() and rec_path.stat().st_size > 0:
                if sha256_file(rec_path) == existing.get("sha256"):
                    if verify_fn is None or bool(verify_fn(rec_path)):
                        seg_path = rec_path
                        can_reuse = True
        if can_reuse:
            reused.append(key)
            ordered_chunks.append({"index": idx, "key": key, "frame_range": [fr[0], fr[1]], "path": str(seg_path), "reused": True})
            continue

        part_path = chunks_dir / f".chunk_{idx:04d}_{key[:12]}.part.mp4"
        part_path.unlink(missing_ok=True)
        try:
            render_chunk_fn((int(fr[0]), int(fr[1])), part_path, key)
            if not part_path.is_file() or part_path.stat().st_size <= 0:
                raise RuntimeError(f"Chunk {idx} ({key[:12]}) did not produce a non-empty output")
            if verify_fn is not None and not verify_fn(part_path):
                raise RuntimeError(f"Chunk {idx} ({key[:12]}) failed chunk verification")
            os.replace(part_path, seg_path)
        except Exception:
            part_path.unlink(missing_ok=True)
            raise

        digest = sha256_file(seg_path)
        size_b = seg_path.stat().st_size
        entries[key] = {
            "path": str(seg_path),
            "sha256": digest,
            "size_bytes": size_b,
            "frame_range": [int(fr[0]), int(fr[1])],
            "code_tree_hash": str(code_tree_hash).strip().lower(),
            "props_sha256": str(props_sha256).strip().lower(),
            "verified": True,
        }
        _write_json_atomic(eff_manifest, manifest)
        rendered.append(key)
        ordered_chunks.append({"index": idx, "key": key, "frame_range": [fr[0], fr[1]], "path": str(seg_path), "reused": False})

    return {
        "ok": True,
        "manifest": str(eff_manifest),
        "rendered": rendered,
        "reused": reused,
        "chunks": ordered_chunks,
    }


def _validate_slug(slug: str) -> str:
    clean = str(slug).strip()
    if not clean or "/" in clean or "\\" in clean or ".." in clean or not re.fullmatch(r"[A-Za-z0-9._-]+", clean):
        raise ValueError(f"Invalid export slug: {slug!r}")
    return clean


def cleanup_staging_dir(staging_dir: Path, candidate: Path | None = None) -> None:
    """Safely remove a candidate inside '.staging' and rmdir '.staging' only when empty."""
    if staging_dir.name != ".staging":
        raise ValueError(f"Refusing to remove non-.staging directory: {staging_dir}")
    if candidate is not None:
        if candidate.parent != staging_dir:
            raise ValueError(f"Refusing to remove candidate outside .staging: {candidate}")
        candidate.unlink(missing_ok=True)
        if staging_dir.exists():
            try:
                staging_dir.rmdir()
            except OSError:
                pass
    elif staging_dir.exists():
        shutil.rmtree(staging_dir)


def atomic_swap_export(
    slug: str,
    final_export: Path,
    render_fn: Callable[[Path], Any],
    qa_gate: Callable[[Path], bool | int] | list[str] | tuple[str, ...],
    *,
    timeout_s: float = 300.0,
) -> dict[str, Any]:
    """Render candidate to .staging/<slug>.candidate.mp4 and os.replace only after QA gate exits 0."""
    safe_slug = _validate_slug(slug)
    staging_dir = final_export.parent / ".staging"
    candidate = staging_dir / f"{safe_slug}.candidate.mp4"
    final_export.parent.mkdir(parents=True, exist_ok=True)
    staging_dir.mkdir(parents=True, exist_ok=True)
    candidate.unlink(missing_ok=True)
    prior_sha = sha256_file(final_export) if final_export.is_file() else None

    try:
        render_fn(candidate)
    except Exception:
        cleanup_staging_dir(staging_dir, candidate)
        raise

    if not candidate.is_file() or candidate.stat().st_size <= 0:
        cleanup_staging_dir(staging_dir, candidate)
        return {
            "ok": False,
            "swapped": False,
            "reason": "candidate_missing_or_empty",
            "finalExport": str(final_export),
            "priorSha256": prior_sha,
            "stagingCleaned": not staging_dir.exists(),
        }

    gate_rc = 1
    gate_stderr = ""
    try:
        if callable(qa_gate):
            res = qa_gate(candidate)
            if isinstance(res, bool):
                passed = res
                gate_rc = 0 if res else 1
            elif isinstance(res, int):
                passed = res == 0
                gate_rc = res
            else:
                passed = bool(res)
                gate_rc = 0 if passed else 1
        else:
            cmd = [str(tok).replace("{candidate}", str(candidate)) for tok in qa_gate]
            if not any(str(candidate) == tok for tok in cmd) and not any("{candidate}" in str(tok) for tok in qa_gate):
                cmd.append(str(candidate))
            proc = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=timeout_s)
            gate_rc = proc.returncode
            gate_stderr = (proc.stderr or "").strip()[-400:]
            passed = gate_rc == 0
    except Exception:
        cleanup_staging_dir(staging_dir, candidate)
        raise

    if not passed:
        cleanup_staging_dir(staging_dir, candidate)
        return {
            "ok": False,
            "swapped": False,
            "reason": "qa_gate_failed",
            "finalExport": str(final_export),
            "priorSha256": prior_sha,
            "gateExitCode": gate_rc,
            "gateStderr": gate_stderr,
            "stagingCleaned": not staging_dir.exists(),
        }

    os.replace(candidate, final_export)
    cleanup_staging_dir(staging_dir, candidate)
    return {
        "ok": True,
        "swapped": True,
        "finalExport": str(final_export),
        "priorSha256": prior_sha,
        "newSha256": sha256_file(final_export),
        "gateExitCode": 0,
        "stagingCleaned": not staging_dir.exists(),
    }


def detect_remotion_browser_executable() -> str | None:
    """Honor REMOTION_BROWSER_EXECUTABLE, else a Linux Chrome/Chromium (avoids the bundled headless shell segfault)."""
    import os
    explicit = os.environ.get("REMOTION_BROWSER_EXECUTABLE", "").strip()
    if explicit:
        return explicit
    for cand in ("/usr/bin/google-chrome",):
        if Path(cand).is_file() and os.access(cand, os.X_OK):
            return cand
    for name in ("google-chrome", "chromium", "chromium-browser"):
        found = shutil.which(name)
        if found:
            return found
    return None


def doctor_native_stack() -> tuple[int, dict[str, Any]]:
    """Native stack needs ffmpeg, ffprobe and node; there are no other required binaries."""
    found = {n: shutil.which(n) for n in ("ffmpeg", "ffprobe", "node")}
    missing = [n for n, v in found.items() if v is None]
    return (0 if not missing else 2), {"ok": not missing, "executionEngine": "native-ffmpeg-remotion", "missingRequiredBinaries": missing, "binaries": found}


def verify_raw_camera_source(
    source_mp4: Path,
    expected_raw_filename: str = "",
    probe_metadata: bool = True,
) -> dict[str, Any]:
    """
    Hard provenance lock: guarantees v2+ is ALWAYS built from raw camera footage, NEVER from a v1 rendered draft!
    """
    if not source_mp4.is_file():
        raise FileNotFoundError(f"Raw camera source not found: {source_mp4}")

    resolved = source_mp4.resolve()
    blocked_dirs = ("output", "out", "drafts", "renders")
    if source_mp4.parent.name.lower() in blocked_dirs or resolved.parent.name.lower() in blocked_dirs:
        raise ValueError(f"BLOCKED DRAFT INPUT: {source_mp4} lives inside an output/drafts directory!")

    for cand_name in (source_mp4.name, resolved.name):
        for pat in FORBIDDEN_DRAFT_NAME_PATTERNS:
            if pat.search(cand_name):
                raise ValueError(f"BLOCKED DRAFT INPUT: {cand_name!r} matches rendered draft filename pattern!")

    if expected_raw_filename and source_mp4.name != expected_raw_filename:
        raise ValueError(
            f"RAW SOURCE MISMATCH: expected raw camera file {expected_raw_filename!r}, got {source_mp4.name!r}"
        )

    tags: dict[str, str] = {}
    duration_sec = 0.0
    if probe_metadata and shutil.which("ffprobe"):
        pr = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration:format_tags", "-of", "json", str(resolved)],
            capture_output=True,
            text=True,
            check=True,
            timeout=30,
        )
        info = json.loads(pr.stdout or "{}").get("format", {})
        duration_sec = float(info.get("duration") or 0.0)
        tags = {str(k).lower(): str(v) for k, v in (info.get("tags") or {}).items()}
        if tags.get("pipeline_rendered", "").lower() == "true":
            raise ValueError(f"BLOCKED DRAFT INPUT: {source_mp4} carries container tag pipeline_rendered=true!")

    return {
        "verifiedRawSource": str(source_mp4.resolve()),
        "filename": source_mp4.name,
        "sha256Prefix8MiB": sha256_prefix(source_mp4),
        "durationSec": round(duration_sec, 3),
    }


def build_unified_v2_execution_plan(
    episode_slug: str,
    workdir: Path,
    stack: str = "native",
    version_label: str = "v2",
    repo_root: Path = REPO_ROOT,
    conform_only: bool = False,
) -> dict[str, Any]:
    ep_cfg_path = brand_overlay_paths.episode_pack_dir(episode_slug, repo_root) / "data/episode_config.json"
    if not ep_cfg_path.is_file():
        ep_cfg_path = workdir / "episode/data/episode_config.json"
    cfg = json.loads(ep_cfg_path.read_text(encoding="utf-8"))
    raw_name = cfg["driveSourceFilename"]
    topic = cfg["gameTitleEn"].title() if cfg["gameTitleEn"].isupper() else cfg["gameTitleEn"]
    raw_mp4 = workdir / "inputs" / raw_name

    if stack != "native":
        raise ValueError(f"--stack {stack} is not supported: only the native stack exists (the ArtCraft Crafting Apps were removed, owner decision 2026-12-11).")
    stacks_to_run = ["native"]
    outputs: dict[str, dict[str, str]] = {}
    for st in stacks_to_run:
        final_stem = f"retro - {topic} Short ({version_label} {st})"
        outputs[st] = {
            "presenterProRes4444": str(workdir / f"public/assets/presenter_{version_label}_{st}_4444.mov"),
            "bboxJson": str(workdir / f"public/assets/presenter_{version_label}_{st}_bbox.json"),
            "finalMp4": str(workdir / f"output/{final_stem}.mp4"),
            "contactSheetPng": str(workdir / f"output/qa_contact_sheet_{version_label}_{st}.png"),
            "debugReportJson": str(workdir / f"output/{final_stem}.debug_report.json"),
            "debugReportMd": str(workdir / f"output/{final_stem}.debug_report.md"),
        }

    plan: dict[str, Any] = {
        "schema": "video-producer.unified-dag.v3.0",
        "episodeSlug": episode_slug,
        "versionLabel": version_label,
        "requestedStack": stack,
        "stacksExecuted": stacks_to_run,
        "conformOnly": conform_only,
        "stageTimingTelemetry": {
            "schema": "chaoscut.episode_debug_report.v1",
            "path": outputs["native"]["debugReportJson"],
            "markdownPath": outputs["native"]["debugReportMd"],
            "legacyWorkPath": str(workdir / f"work/stage_timing_telemetry_{version_label}.json"),
        },
        "renderConformPolicy": {
            "remotionIntermediate": "h264 " + " ".join(a for a in str(house_standards.get("encode.remotion_raw.mp4")).split() if a.startswith(("--crf", "--pixel"))) + " (or ProRes 4444 .mov)",
            "conformPass": "-vf scale=out_color_matrix=bt709:out_range=tv,format=yuv420p " + str(house_standards.get("encode.final.ffmpeg_args")) + " " + " ".join(house_standards.encode_rate_cap(30)),
            "browserExecutable": detect_remotion_browser_executable(),
            "temporalNoiseFilterRemoved": True,
        },
        "rawSourceContract": {
            "requiredRawPath": str(raw_mp4),
            "expectedRawFilename": raw_name,
            "rejectRenderedDrafts": True,
        },
        "sharedStages": {
            "podcastAudioIsolation": {
                "script": str(SCRIPT_DIR / "podcast_voice_isolator.py"),
                "dryRoomBleedRatio": 0.0,
                "pipeline": "MossFormer2_SE_48K (15s chunks, NARA-WPE off) -> DeepFilterNet3 (--pf, house denoise.podcast_atten_lim_db) -> 10-stage float64 Podcast EQ/DeEsser/SerialComp -> 2-pass linear master to house loudness / true peak, 192kHz oversampled alimiter",
                "outputMasterVoiceWav": str(workdir / "audio/presenter_voice_podcast_isolated_14lufs.wav"),
                "outputContinuousBusWav": str(workdir / "public/audio/master_mix_48k.wav"),
            },
            "zeroGlowAndFramingContract": {
                "cssDropShadow": "none",
                "outerColoredRimGlowIntensity": 0.0,
                "intermediateAlphaCodec": "prores_ks -profile:v 4 -pix_fmt yuva444p10le -alpha_bits 16 (BT.709 4-tuple, straight-alpha PNG handoff, toneMapped=false)",
                "bottomAnchorRule": "transformOrigin 50% 100%, +2px subpixel bleed, BBoxProbe solid alpha>=0.85 docking or y=1580 opaque studio desk ledge (0.0px floating chest gap)",
                "sharedSensorGrain": 0.0,
            },
        },
        "backendPlans": {
            "native": {
                "gradeControls": dict(matte_v3.NEUTRAL_GRADE_CONTROLS),
                "delightAndGrade": "A0 delight (apply_a0_delight_ycrcb) + 0/0 4-node grade (picture.grade_balance_vf + picture.grade_look_vf + picture.grade_skin_vf, targeting picture.skin_hue_target_deg 118..123 deg)",
                "mattingEngine": "BEN2 (MIT) + ViTMatte-Small (Apache-2.0) + prepare_presenter_matte_v3.py / fused_matte_post.py",
                "singleInteriorCas": float(house_standards.get("picture.sharpen_max")),
            },
        },
        "retrospectiveGate": {
            "mandatory": bool(house_standards.get("retro.mandatory")),
            "checkScript": str(repo_root / "skills/video-retrospective/scripts/retro_check.py"),
            "trendScript": str(repo_root / "skills/video-retrospective/scripts/retro_trend.py"),
        },
        "deliverables": outputs,
    }
    return plan


MODES = ["retro-shorts", "automatest-shorts", "automatest-training", "other-shorts", "other-longform"]


def check_mode_stack(mode: str, stack: str) -> None:
    """Only the native stack exists (issue #18; the ArtCraft apps were removed 2026-12-11). Any other stack is refused for every mode."""
    if stack != "native":
        raise ValueError(
            f"--stack {stack} is not supported for {mode}: only the native stack exists (issue #18, owner decision 2026-12-11). Use --stack native."
        )


def build_presenter_4node_grade_vf() -> str:
    """Return canonical 0/0 10/16-bit 4-node FFmpeg grade chain targeting 118..123 deg skin hue (delegates to selfie_cam_restore)."""
    scr_dir = str(Path(__file__).resolve().parents[2] / "skills/selfie-cam-restore/scripts")
    if scr_dir not in sys.path:
        sys.path.insert(0, scr_dir)
    import selfie_cam_restore as scr_mod  # noqa: E402

    return scr_mod.build_4node_grade_vf(include_finish=False)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="ChaosCut by Automatest - Unified Native-Stack Video Orchestrator")
    ap.add_argument("--version", action="version", version=f"%(prog)s {_pkg_version()}")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_lock = sub.add_parser("verify-raw")
    p_lock.add_argument("source_mp4", type=Path)
    p_lock.add_argument("--expected-name", default="")

    p_plan = sub.add_parser("plan")
    p_plan.add_argument("--episode", required=True)
    p_plan.add_argument("--workdir", type=Path, required=True)
    p_plan.add_argument("--stack", choices=["native", "artcraft", "both"], default="native")
    p_plan.add_argument("--mode", choices=MODES, default=None, help="content track (issue #18); the native stack is the only one")
    p_plan.add_argument("--version-label", default="v2")
    p_plan.add_argument("--conform-only", action="store_true")

    p_doc = sub.add_parser("doctor")
    p_doc.add_argument("--stack", choices=["native", "artcraft", "both"], default="native")
    p_doc.add_argument("--mode", choices=MODES, default=None, help="content track (issue #18); the native stack is the only one")

    p_rp = sub.add_parser("run-pack", help="Execute deterministic ChaosCut v4.2 two-lane CPU+GPU DAG with global episode_queue.lock")
    p_rp.add_argument("--pack", type=Path, required=True, help="Episode pack directory or episode_pack.zip")
    p_rp.add_argument("--workdir", type=Path, required=True, help="Local episode scratch directory")
    p_rp.add_argument("--episode", default="", help="Optional episode slug override")
    p_rp.add_argument("--raw-take", type=Path, default=None, help="Explicit raw presenter camera take")
    p_rp.add_argument("--lock-file", type=Path, default=None, help="Override ~/.cache/chaos-cut/episode_queue.lock")
    p_rp.add_argument("--non-blocking-lock", action="store_true", help="Fail immediately if queue lock is held")
    p_rp.add_argument("--single-lane", action="store_true", help="Disable concurrent CPU-audio + GPU-video lane overlap")
    p_rp.add_argument("--birefnet-batch", type=int, default=4)
    p_rp.add_argument("--birefnet-stride", type=int, default=1)
    p_rp.add_argument("--comp", default="Short")
    p_rp.add_argument("--skip-rog-preflight", action="store_true")
    p_rp.add_argument("--allow-cpu-fallback", action="store_true", help="Allow CPU fallback for unit tests only")
    p_rp.add_argument("--dry-run", action="store_true")
    p_rp.add_argument("--retro-yaml", type=Path, default=None, help="Optional retro.yaml to validate via skills/video-retrospective")
    p_rp.add_argument("--require-retro", action="store_true", help="Fail if retro.yaml is missing")
    p_rp.add_argument("--append-retro", action="store_true", help="Append verified retro.yaml to lessons/metrics logs")

    p_ret = sub.add_parser("retro", help="Validate and optionally append a video retrospective via skills/video-retrospective")
    p_ret.add_argument("retro_yaml", type=Path)
    p_ret.add_argument("--append", action="store_true")
    p_ret.add_argument("--repo-root", type=Path, default=REPO_ROOT)

    p_ck = sub.add_parser("chunk-key", help="Compute deterministic SHA-256 chunk cache key")
    p_ck.add_argument("--code-tree-hash", required=True)
    p_ck.add_argument("--props-sha256", required=True)
    p_ck.add_argument("--start", type=int, required=True)
    p_ck.add_argument("--end", type=int, required=True)

    p_sw = sub.add_parser("swap-export", help="Render candidate into .staging/ and atomically swap only after QA gate exits 0")
    p_sw.add_argument("--slug", required=True)
    p_sw.add_argument("--final", type=Path, required=True)
    p_sw.add_argument("--render-cmd", required=True, help="Command producing {candidate}")
    p_sw.add_argument("--gate-cmd", required=True, help="QA gate command validating {candidate}")
    p_sw.add_argument("--timeout", type=float, default=300.0)

    p_demo = sub.add_parser("demo", help="Synthesize a zero-asset 1080x1920 30 fps Example Studio sample Short on CPU")
    p_demo.add_argument("--out", type=Path, required=True, help="Output .mp4 path")
    p_demo.add_argument("--duration-sec", type=float, default=5.0, help="Demo duration in seconds (default: 5)")
    p_demo.add_argument("--dry-run", action="store_true", help="Return demo render plan without invoking ffmpeg")

    p_ib = sub.add_parser("init-brand", help="Scaffold a customizable CHAOSCUT_BRAND_OVERLAY directory")
    p_ib.add_argument("--out", type=Path, required=True, help="Target overlay directory")
    p_ib.add_argument("--id", required=True, help="Brand slug (lowercase letters, digits, hyphens)")
    p_ib.add_argument("--name", required=True, help="Display name for the studio or brand")

    args = ap.parse_args(argv)
    try:
        if args.cmd in ("plan", "doctor"):
            check_mode_stack(getattr(args, "mode", None) or "any mode", args.stack)
        if args.cmd == "verify-raw":
            res = verify_raw_camera_source(args.source_mp4, expected_raw_filename=args.expected_name)
            print(json.dumps(res, indent=2))
            return 0
        if args.cmd == "plan":
            worktree_symlink_guard.repair_shared_symlinks(args.workdir, REPO_ROOT)
            pl = build_unified_v2_execution_plan(
                args.episode,
                args.workdir,
                stack=args.stack,
                version_label=args.version_label,
                conform_only=args.conform_only,
            )
            print(json.dumps(pl, indent=2))
            return 0
        if args.cmd == "doctor":
            code, rep = doctor_native_stack()
            print(json.dumps({"requestedStack": args.stack, **rep}, indent=2))
            return code
        if args.cmd == "retro":
            rc_cmd = [
                sys.executable,
                str(args.repo_root / "skills/video-retrospective/scripts/retro_check.py"),
                str(args.retro_yaml),
                "--repo", str(args.repo_root),
            ]
            if args.append:
                rc_cmd.append("--append")
            subprocess.run(rc_cmd, check=True, timeout=180)
            tr_proc = subprocess.run(
                [
                    sys.executable,
                    str(args.repo_root / "skills/video-retrospective/scripts/retro_trend.py"),
                    "--repo", str(args.repo_root),
                    "--json",
                ],
                capture_output=True,
                text=True,
                check=False,
                timeout=180,
            )
            print(json.dumps({"ok": True, "retro": str(args.retro_yaml), "appended": bool(args.append), "trend": json.loads(tr_proc.stdout) if tr_proc.returncode == 0 and tr_proc.stdout.strip() else None}, indent=2))
            return 0
        if args.cmd == "chunk-key":
            key = chunk_key(args.code_tree_hash, args.props_sha256, (args.start, args.end))
            print(json.dumps({"ok": True, "chunkKey": key, "frameRange": [args.start, args.end]}, indent=2))
            return 0
        if args.cmd == "swap-export":
            r_tmpl = shlex.split(args.render_cmd)
            g_tmpl = shlex.split(args.gate_cmd)

            def _run_render(cand: Path) -> None:
                rcmd = [tok.replace("{candidate}", str(cand)) for tok in r_tmpl]
                subprocess.run(rcmd, check=True, timeout=args.timeout)

            res = atomic_swap_export(args.slug, args.final, _run_render, g_tmpl, timeout_s=args.timeout)
            print(json.dumps(res, indent=2))
            return 0 if res["ok"] else 1
        if args.cmd == "demo":
            import oss_onboarding

            res = oss_onboarding.run_demo(args.out, duration_sec=args.duration_sec, repo_root=REPO_ROOT, dry_run=args.dry_run)
            print(json.dumps(res, indent=2))
            return 0 if res["ok"] else 1
        if args.cmd == "init-brand":
            import oss_onboarding

            res = oss_onboarding.init_brand(args.out, args.id, args.name, repo_root=REPO_ROOT)
            print(json.dumps(res, indent=2))
            return 0
        if args.cmd == "run-pack":
            worktree_symlink_guard.repair_shared_symlinks(args.workdir, REPO_ROOT)
            import episode_dag_runner as edr
            lock_p = args.lock_file if args.lock_file is not None else edr.DEFAULT_QUEUE_LOCK
            rep = edr.run_episode_pack(
                args.pack,
                args.workdir,
                episode_slug=args.episode,
                raw_take=args.raw_take,
                lock_path=lock_p,
                non_blocking_lock=args.non_blocking_lock,
                two_lane=not args.single_lane,
                birefnet_batch=args.birefnet_batch,
                birefnet_stride=args.birefnet_stride,
                comp_id=args.comp,
                skip_rog_preflight=args.skip_rog_preflight,
                allow_cpu_fallback=args.allow_cpu_fallback,
                dry_run=args.dry_run,
                retro_yaml=args.retro_yaml,
                require_retro=args.require_retro,
                append_retro=args.append_retro,
            )
            print(json.dumps(rep, indent=2))
            return 0
    except (ValueError, FileNotFoundError, KeyError, RuntimeError, json.JSONDecodeError) as exc:
        print(json.dumps({"ok": False, "error": str(exc), "errorType": type(exc).__name__}), file=sys.stderr)
        return 2
    return 1


if __name__ == "__main__":
    sys.exit(main())
