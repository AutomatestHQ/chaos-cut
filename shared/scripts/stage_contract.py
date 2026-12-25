#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Provider-neutral stage contract with hash stamps, local profile, deterministic 30 s chunks and hygiene check (#57).

Every stage reads/writes under one episode folder and records `stages/<stage>.done.json`:
  - stage, capability (cpu | gpu-optional | network), host_class
  - started_at, finished_at (ISO-8601 with UTC offset)
  - inputs {relpath: sha256}, outputs {relpath: sha256}
  - tool_versions {tool: version}
Re-runs only when an input hash changes or a declared output is missing/modified.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import platform
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable

ALLOWED_CAPABILITIES = ("cpu", "gpu-optional", "network")
VDC_STATES = ("measured", "not_measured", "unverified")
DEFAULT_CHUNK_S = 30.0
DEFAULT_CONCURRENCY = 4


class StageContractError(RuntimeError):
    """Raised when stage input fingerprints, output identity, or VDC checks fail closed."""

    def __init__(self, reason: str, message: str) -> None:
        super().__init__(f"{reason}: {message}")
        self.reason = reason


def sha256_head_tail(path: str | Path, chunk_bytes: int = 65536) -> str:
    """Fast head+tail+size SHA-256 fingerprint for plan-input drift detection."""
    if isinstance(chunk_bytes, bool) or not isinstance(chunk_bytes, int) or chunk_bytes < 1:
        raise ValueError(f"chunk_bytes must be a positive non-bool integer, got {chunk_bytes!r}")
    p = Path(path)
    st = p.stat()
    size = st.st_size
    h = hashlib.sha256()
    h.update(f"size:{size}\n".encode("ascii"))
    with open(p, "rb") as fh:
        if size <= chunk_bytes * 2:
            h.update(fh.read())
        else:
            h.update(fh.read(chunk_bytes))
            fh.seek(max(0, size - chunk_bytes))
            h.update(fh.read(chunk_bytes))
    return h.hexdigest()


def output_identity(path: str | Path) -> str:
    """Return '{size}:{mtime_ns}' identity stamp for a stage output file."""
    st = Path(path).stat()
    return f"{st.st_size}:{st.st_mtime_ns}"


def input_fingerprint(path: str | Path) -> dict[str, Any]:
    """Return size + sha256_head_tail fingerprint dict for a stage input."""
    p = Path(path)
    return {"size": p.stat().st_size, "sha256_head_tail": sha256_head_tail(p)}


def validate_vdc_checks(vdc_checks: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """Validate VDC 3-state rows (measured | not_measured | unverified); fail closed on not_measured."""
    if not vdc_checks:
        return []
    validated: list[dict[str, Any]] = []
    for idx, row in enumerate(vdc_checks):
        if not isinstance(row, dict):
            raise StageContractError("vdc_invalid", f"vdc_checks[{idx}] must be a mapping")
        state = str(row.get("state") or "")
        name = str(row.get("name") or f"check_{idx}")
        if state not in VDC_STATES:
            raise StageContractError(
                "vdc_invalid_state",
                f"VDC check {name!r} has invalid state {state!r}; expected one of {VDC_STATES}",
            )
        if state == "not_measured":
            reason = str(row.get("reason") or "required measurement was not performed")
            raise StageContractError("vdc_not_measured", f"VDC check {name!r} is not_measured: {reason}")
        validated.append(dict(row))
    return validated


def check_plan_inputs(
    episode_dir: str | Path,
    expected_fingerprints: dict[str, dict[str, Any]],
) -> None:
    """Fail closed with plan_inputs_changed if upstream stage artifacts changed without invalidation."""
    ep_root = Path(episode_dir).resolve()
    for rel_key, expected in expected_fingerprints.items():
        if not isinstance(rel_key, str) or not rel_key.strip():
            raise StageContractError("plan_inputs_invalid_path", f"Invalid input key: {rel_key!r}")
        if Path(rel_key).is_absolute():
            raise StageContractError("plan_inputs_invalid_path", f"Absolute input path forbidden: {rel_key!r}")
        if not isinstance(expected, dict):
            raise StageContractError("plan_inputs_invalid", f"Expected fingerprint mapping for {rel_key!r}")
        p = (ep_root / rel_key).resolve()
        try:
            p.relative_to(ep_root)
        except ValueError as exc:
            raise StageContractError(
                "plan_inputs_invalid_path",
                f"Input path {rel_key!r} escapes episode_dir {ep_root}",
            ) from exc
        if not p.is_file():
            raise StageContractError("plan_inputs_changed", f"Missing upstream input {rel_key}")
        actual = input_fingerprint(p)
        if (
            actual["size"] != expected.get("size")
            or actual["sha256_head_tail"] != expected.get("sha256_head_tail")
        ):
            raise StageContractError(
                "plan_inputs_changed",
                f"Upstream input {rel_key} changed (expected {expected}, got {actual})",
            )

_HOME_PATH_RE = re.compile(r"(?:^|[\s'\"=])(" + "/" + r"home/|" + "/" + r"Users/|" + "/" + r"media/)[A-Za-z0-9._-]+")
_SECRET_RE = re.compile(
    r"(?:gh" + r"p_|github" + r"_pat_|AI" + r"za|x" + r"ox)[0-9A-Za-z_-]{20,}"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----"
)
_DRIVE_ID_ASSIGN_RE = re.compile(r"(?i)\b(?:drive_folder_id|gdrive_folder_id|folder_id)\s*[:=]\s*['\"]?[A-Za-z0-9_-]{25,}['\"]?")


def sha256_file(path: str | Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _now_iso_offset() -> str:
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def detect_host_class() -> str:
    env_cls = os.environ.get("VP_HOST_CLASS", "").strip()
    if env_cls:
        return env_cls
    sys_name = platform.system().lower()
    mach = platform.machine().lower()
    return f"{sys_name}-{mach}"


def _rel(base: Path, p: Path) -> str:
    try:
        return p.resolve().relative_to(base.resolve()).as_posix()
    except ValueError:
        return p.name


def load_local_profile(profile_path: str | Path | None = None) -> dict[str, Any]:
    """Load host-specific config from an untracked profile.local.yaml plus environment overrides."""
    profile: dict[str, Any] = {
        "host_class": detect_host_class(),
        "run_wrapper": "",
        "work_root": "",
        "drive_folder_id": "",
        "tools": {},
        "env_keys_present": [],
    }
    if profile_path is not None:
        pp = Path(profile_path)
        if pp.is_file():
            import yaml
            raw = yaml.safe_load(pp.read_text(encoding="utf-8")) or {}
            if not isinstance(raw, dict):
                raise ValueError(f"profile must be a mapping: {pp}")
            profile.update(raw)
    if os.environ.get("VP_HOST_CLASS"):
        profile["host_class"] = os.environ["VP_HOST_CLASS"].strip()
    if os.environ.get("RUN_WRAPPER"):
        profile["run_wrapper"] = os.environ["RUN_WRAPPER"].strip()
    if os.environ.get("VP_WORK_ROOT"):
        profile["work_root"] = os.environ["VP_WORK_ROOT"].strip()
    if os.environ.get("VP_DRIVE_FOLDER_ID"):
        profile["drive_folder_id"] = os.environ["VP_DRIVE_FOLDER_ID"].strip()
    profile["env_keys_present"] = sorted(
        k for k in ("PEXELS_API_KEY", "PIXABAY_API_KEY", "PROVENANCE_KEYS") if os.environ.get(k, "").strip()
    )
    return profile


def plan_chunks(
    duration_s: float,
    *,
    fps: int = 60,
    chunk_s: float = DEFAULT_CHUNK_S,
    concurrency: int = DEFAULT_CONCURRENCY,
    seed: int = 42,
) -> dict[str, Any]:
    """Deterministic frame-ordered chunk plan at fixed chunk_s boundaries with seeded RNG."""
    if duration_s <= 0 or fps <= 0 or chunk_s <= 0 or concurrency <= 0:
        raise ValueError("duration_s, fps, chunk_s and concurrency must be positive")
    total_frames = int(round(duration_s * fps))
    frames_per_chunk = max(1, int(round(chunk_s * fps)))
    chunks: list[dict[str, Any]] = []
    idx = 0
    f0 = 0
    while f0 < total_frames:
        f1 = min(f0 + frames_per_chunk, total_frames)
        chunk_seed = int(hashlib.sha256(f"{seed}:{idx}:{f0}:{f1}".encode()).hexdigest()[:8], 16)
        chunks.append({
            "index": idx,
            "start_frame": f0,
            "end_frame": f1,
            "start_s": round(f0 / fps, 6),
            "end_s": round(f1 / fps, 6),
            "seed": chunk_seed,
        })
        idx += 1
        f0 = f1
    return {
        "schema": "video-producer/chunks/v1",
        "fps": fps,
        "duration_s": round(total_frames / fps, 6),
        "total_frames": total_frames,
        "chunk_s": chunk_s,
        "concurrency": concurrency,
        "seed": seed,
        "frame_ordered": True,
        "chunks": chunks,
    }


def _stamp_path(episode_dir: Path, stage: str) -> Path:
    return episode_dir / "stages" / f"{stage}.done.json"


def stage_is_fresh(
    episode_dir: str | Path,
    stage: str,
    inputs: list[str | Path],
    outputs: list[str | Path],
) -> tuple[bool, dict[str, Any] | None]:
    ep = Path(episode_dir)
    sp = _stamp_path(ep, stage)
    if not sp.is_file():
        return False, None
    try:
        stamp = json.loads(sp.read_text(encoding="utf-8"))
    except Exception:
        return False, None
    in_paths = [Path(p) for p in inputs]
    out_paths = [Path(p) for p in outputs]
    if any(not p.is_file() for p in in_paths) or any(not p.is_file() for p in out_paths):
        return False, stamp
    cur_in = {_rel(ep, p): sha256_file(p) for p in in_paths}
    cur_out = {_rel(ep, p): sha256_file(p) for p in out_paths}
    cur_out_id = {_rel(ep, p): output_identity(p) for p in out_paths}
    recorded_out_id = stamp.get("output_identity")
    if isinstance(recorded_out_id, dict) and recorded_out_id != cur_out_id:
        return False, stamp
    if stamp.get("inputs") == cur_in and stamp.get("outputs") == cur_out:
        return True, stamp
    return False, stamp


def run_stage(
    *,
    episode_dir: str | Path,
    stage: str,
    capability: str,
    inputs: list[str | Path],
    outputs: list[str | Path],
    action: Callable[[], None],
    tool_versions: dict[str, str] | None = None,
    host_class: str | None = None,
    expected_input_fingerprints: dict[str, dict[str, Any]] | None = None,
    vdc_checks: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Run stage only on input/output hash change, then atomically write stages/<stage>.done.json."""
    if capability not in ALLOWED_CAPABILITIES:
        raise ValueError(f"invalid capability {capability!r}; expected one of {ALLOWED_CAPABILITIES}")
    ep = Path(episode_dir)
    in_paths = [Path(p) for p in inputs]
    out_paths = [Path(p) for p in outputs]
    for p in in_paths:
        if not p.is_file():
            raise FileNotFoundError(f"stage {stage}: missing input {p}")
    if expected_input_fingerprints:
        check_plan_inputs(ep, expected_input_fingerprints)
    validated_vdc = validate_vdc_checks(vdc_checks)

    fresh, existing = stage_is_fresh(ep, stage, in_paths, out_paths)
    if fresh and existing is not None:
        return {"stage": stage, "skipped": True, "stamp": existing}

    started = _now_iso_offset()
    in_hashes = {_rel(ep, p): sha256_file(p) for p in in_paths}
    in_fps = {_rel(ep, p): input_fingerprint(p) for p in in_paths}
    action()
    missing_out = [str(p) for p in out_paths if not p.is_file()]
    if missing_out:
        raise RuntimeError(f"stage {stage} finished without writing outputs: {missing_out}")
    out_hashes = {_rel(ep, p): sha256_file(p) for p in out_paths}
    out_ids = {_rel(ep, p): output_identity(p) for p in out_paths}
    finished = _now_iso_offset()

    stamp = {
        "schema": "video-producer/stage-stamp/v1",
        "stage": stage,
        "capability": capability,
        "host_class": host_class or detect_host_class(),
        "started_at": started,
        "finished_at": finished,
        "inputs": in_hashes,
        "input_fingerprints": in_fps,
        "outputs": out_hashes,
        "output_identity": out_ids,
        "vdc_checks": validated_vdc,
        "tool_versions": dict(tool_versions or {"python": platform.python_version()}),
    }
    sp = _stamp_path(ep, stage)
    sp.parent.mkdir(parents=True, exist_ok=True)
    tmp = sp.with_suffix(f".{os.getpid()}.tmp")
    try:
        tmp.write_text(json.dumps(stamp, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        os.replace(tmp, sp)
    finally:
        if tmp.exists():
            tmp.unlink()
    return {"stage": stage, "skipped": False, "stamp": stamp}


def check_tracked_hygiene(files: list[Path], base: Path) -> list[str]:
    """Fail on drive IDs, home/media paths, private keys, or tracked profile.local.yaml."""
    hits: list[str] = []
    for p in files:
        rel = p.relative_to(base).as_posix() if p.is_relative_to(base) else str(p)
        if p.name == "profile.local.yaml" or p.name == "local.env":
            hits.append(f"{rel}: untracked local profile must never be committed")
            continue
        if p.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp", ".ttf", ".otf", ".wav", ".mp4", ".mkv", ".mov"}:
            continue
        txt = p.read_text(encoding="utf-8", errors="ignore")
        if _SECRET_RE.search(txt):
            hits.append(f"{rel}: secret/token pattern matched")
        if _HOME_PATH_RE.search(txt):
            hits.append(f"{rel}: private home/media path matched")
        if _DRIVE_ID_ASSIGN_RE.search(txt):
            hits.append(f"{rel}: hard-coded Drive folder ID assignment matched")
    return hits


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("run", help="Run a shell command under the hash-stamp stage contract")
    r.add_argument("--episode", required=True)
    r.add_argument("--stage", required=True)
    r.add_argument("--capability", choices=ALLOWED_CAPABILITIES, default="cpu")
    r.add_argument("--input", action="append", default=[])
    r.add_argument("--output", action="append", required=True)
    r.add_argument("--profile", default=None)
    r.add_argument("--cmd", required=True, help="Shell command to execute if stage is stale")

    c = sub.add_parser("plan-chunks", help="Write a deterministic 30 s chunk manifest")
    c.add_argument("--duration", type=float, required=True)
    c.add_argument("--fps", type=int, default=60)
    c.add_argument("--chunk-s", type=float, default=DEFAULT_CHUNK_S)
    c.add_argument("--concurrency", type=int, default=DEFAULT_CONCURRENCY)
    c.add_argument("--seed", type=int, default=42)
    c.add_argument("--out", default=None)

    g = sub.add_parser("check-hygiene", help="Fail if tracked files contain home paths, drive IDs, or secrets")
    g.add_argument("root")

    a = ap.parse_args(argv)
    if a.cmd == "plan-chunks":
        plan = plan_chunks(a.duration, fps=a.fps, chunk_s=a.chunk_s, concurrency=a.concurrency, seed=a.seed)
        out = json.dumps(plan, indent=2)
        if a.out:
            Path(a.out).parent.mkdir(parents=True, exist_ok=True)
            Path(a.out).write_text(out + "\n", encoding="utf-8")
        else:
            print(out)
        return 0

    if a.cmd == "check-hygiene":
        root = Path(a.root).resolve()
        try:
            ls = subprocess.check_output(["git", "ls-files"], cwd=root, text=True, timeout=30)
            files = [root / line for line in ls.splitlines() if line.strip() and (root / line).is_file()]
        except subprocess.TimeoutExpired:
            raise
        except Exception:
            files = [p for p in root.rglob("*") if p.is_file() and ".git" not in p.parts]
        hits = check_tracked_hygiene(files, root)
        for h in hits:
            print("FAIL", h)
        return 0 if not hits else 1

    prof = load_local_profile(a.profile)

    def _exec() -> None:
        env = dict(os.environ)
        if prof.get("run_wrapper"):
            env["RUN_WRAPPER"] = str(prof["run_wrapper"])
        res = subprocess.run(["bash", "-euo", "pipefail", "-c", a.cmd], env=env, timeout=1800)
        if res.returncode != 0:
            raise SystemExit(res.returncode)

    res = run_stage(
        episode_dir=a.episode,
        stage=a.stage,
        capability=a.capability,
        inputs=a.input,
        outputs=a.output,
        action=_exec,
        host_class=str(prof["host_class"]),
    )
    print(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
