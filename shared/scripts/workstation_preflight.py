#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Shift-left workstation thermal, fan/governor policy, and gpusched/gpuwatch preflight (Issue #108 W1).

Works without root or live systemd (degrades cleanly on non-workstation/CI hosts; supports injectable
sysfs root or --mock-json for deterministic testing). Never auto-switches to `performance`.
Exit 0 = pass, 1 = preflight fail (with actionable fix-next), 2 = bad usage.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_HOUSE = REPO_ROOT / "shared/house-standards.json"
DEFAULT_WORKSTATION_PROFILE = REPO_ROOT / "skills/gpu-watch/profiles/linux-laptop-rtx3060-6gb.json"
THROTTLE_POLICY_REL = "sys/devices/platform/asus-nb-wmi/throttle_thermal_policy"
DMI_PRODUCT_REL = "sys/class/dmi/id/product_name"


def _read_text(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8", errors="ignore").strip()
    except OSError:
        return None


def _run_cmd(cmd: list[str], run=subprocess.run, timeout: int = 10) -> tuple[int, str, str]:
    try:
        p = run(cmd, capture_output=True, text=True, timeout=timeout, check=False)
        return int(p.returncode), (p.stdout or "").strip(), (p.stderr or "").strip()
    except (OSError, subprocess.SubprocessError) as exc:
        return 127, "", str(exc)


def check_workstation_preflight(
    *,
    house_path: Path = DEFAULT_HOUSE,
    profile_path: Path = DEFAULT_WORKSTATION_PROFILE,
    sys_root: Path = Path("/"),
    mock: dict[str, Any] | None = None,
    which=shutil.which,
    run=subprocess.run,
    env: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Evaluate workstation thermal/governor/scheduler readiness and return structured report."""
    env_map = os.environ if env is None else env
    house = json.loads(Path(house_path).read_text(encoding="utf-8"))
    prof = json.loads(Path(profile_path).read_text(encoding="utf-8"))

    watch_cfg = (house.get("workstation") or {}).get("watch") or {}
    house_gov = bool(watch_cfg.get("governor_enabled", False))
    prof_gov = bool(prof.get("governor", True))
    never_auto = set((watch_cfg.get("power") or {}).get("never_auto") or ["performance"])
    gpu_profile = str((watch_cfg.get("power") or {}).get("gpu_job_profile") or "power-saver")

    errors: list[str] = []
    warnings: list[str] = []
    fix_next: list[str] = []

    if house_gov != prof_gov:
        errors.append(
            f"governor policy mismatch: house workstation.watch.governor_enabled={house_gov} "
            f"!= {Path(profile_path).name} governor={prof_gov}"
        )
        fix_next.append(
            "Align workstation.watch.governor_enabled in shared/house-standards.json with "
            "skills/gpu-watch/profiles/linux-laptop-rtx3060-6gb.json"
        )

    m = dict(mock or {})
    if not m and env_map.get("VP_WORKSTATION_PREFLIGHT_MOCK_JSON"):
        m = json.loads(Path(env_map["VP_WORKSTATION_PREFLIGHT_MOCK_JSON"]).read_text(encoding="utf-8"))

    dmi_prod = m.get("dmi_product")
    if dmi_prod is None:
        dmi_prod = _read_text(Path(sys_root) / DMI_PRODUCT_REL) or ""
    throttle_raw = m.get("throttle_thermal_policy")
    if throttle_raw is None:
        throttle_raw = _read_text(Path(sys_root) / THROTTLE_POLICY_REL)
    throttle_val = int(throttle_raw) if throttle_raw is not None and str(throttle_raw).lstrip("-").isdigit() else None

    is_workstation_host = (
        bool(m.get("is_workstation_host"))
        if "is_workstation_host" in m
        else (throttle_val is not None)
    )

    power_profile = m.get("power_profile")
    if power_profile is None and which("powerprofilesctl"):
        rc, out, _ = _run_cmd(["powerprofilesctl", "get"], run=run)
        if rc == 0 and out:
            power_profile = out.splitlines()[0].strip()

    if power_profile and power_profile in never_auto:
        errors.append(
            f"forbidden power profile '{power_profile}' active (workstation.watch.power.never_auto={sorted(never_auto)})"
        )
        fix_next.append(f"powerprofilesctl set {gpu_profile}  # never auto-switch to performance")

    gpuwatch_active = m.get("gpuwatch_service_active")
    if gpuwatch_active is None:
        if which("systemctl"):
            rc, out, _ = _run_cmd(["systemctl", "--user", "is-active", "gpuwatch.service"], run=run)
            gpuwatch_active = (rc == 0 and out.strip() == "active")
        else:
            gpuwatch_active = False

    fans_svc_active = m.get("fans_during_jobs_active")
    if fans_svc_active is None:
        if which("systemctl"):
            rc, out, _ = _run_cmd(["systemctl", "--user", "is-active", "retro-fans-during-jobs.service"], run=run)
            fans_svc_active = (rc == 0 and out.strip() == "active")
        else:
            fans_svc_active = False

    doctor_ok: bool | None = m.get("gpuwatch_doctor_ok")
    doctor_out = str(m.get("gpuwatch_doctor_output") or "")
    snapshot_fresh: bool | None = m.get("snapshot_fresh")
    sched_action = m.get("gpusched_action")
    sched_reason = str(m.get("gpusched_reason") or "")

    if gpuwatch_active:
        gw_bin = m.get("gpuwatch_cmd") or which("gpuwatch")
        gs_bin = m.get("gpusched_cmd") or which("gpusched")
        if snapshot_fresh is None and doctor_ok is None and not gw_bin:
            gw_pkg = str(REPO_ROOT / "skills/gpu-watch/scripts")
            if gw_pkg not in sys.path:
                sys.path.insert(0, gw_pkg)
            try:
                from gpuwatch import sched as gw_sched  # noqa: E402
                snapshot_fresh = gw_sched.read_snapshot(gw_sched.state_dir()) is not None
            except Exception:
                snapshot_fresh = None
        if snapshot_fresh is False:
            errors.append("gpuwatch snapshot is missing or stale")
            fix_next.append("Run 'systemctl --user restart gpuwatch.service' or 'gpuwatch status' before queuing jobs")
        if doctor_ok is None and gw_bin:
            rc, out, err = _run_cmd([gw_bin, "doctor"], run=run)
            doctor_ok = (rc == 0)
            doctor_out = out or err
        if doctor_ok is False:
            errors.append(f"gpuwatch doctor failed: {doctor_out or 'exit non-zero'}")
            fix_next.append("Run 'gpuwatch doctor' and ensure sensors/snapshot are healthy before rendering")

        if sched_action is None and gs_bin:
            rc, out, err = _run_cmd([gs_bin, "decide", "--name", "preflight", "--vram", "0", "--cpu"], run=run)
            try:
                dec = json.loads((out or "").splitlines()[-1])
                sched_action = dec.get("action") or ("run" if rc == 0 else "hold")
                sched_reason = str(dec.get("reason") or "")
            except Exception:
                sched_action = "run" if rc == 0 else "hold"
                sched_reason = out or err
        if sched_action in ("hold", "wait", "abort", "pause"):
            errors.append(f"gpusched decide blocked execution ({sched_action}): {sched_reason}")
            fix_next.append("Wait for thermal/RAM/GPU headroom or run 'gpuwatch protect' to inspect active holds")
    elif is_workstation_host:
        errors.append("gpuwatch.service is not active on GPU workstation host (fail-closed: never run jobs without scheduler)")
        fix_next.append("Start gpuwatch.service (e.g. 'systemctl --user start gpuwatch.service') before queuing jobs")

    # E8: TMPDIR must live on a POSIX filesystem (ext4/tmpfs), never NTFS/fuseblk/exfat (crashes headless Chrome)
    tmpdir_val = str(m.get("tmpdir") if "tmpdir" in m else (env_map.get("TMPDIR") or "")).strip()
    tmpdir_fstype = str(m.get("tmpdir_fstype") or "").strip().lower()
    if tmpdir_val and not tmpdir_fstype and which("df"):
        rc_df, out_df, _ = _run_cmd(["df", "-T", tmpdir_val], run=run)
        if rc_df == 0:
            df_lines = [ln.strip() for ln in out_df.splitlines() if ln.strip()]
            if len(df_lines) >= 2:
                parts = df_lines[-1].split()
                if len(parts) >= 2:
                    tmpdir_fstype = parts[1].lower()
    if tmpdir_fstype in ("ntfs", "ntfs3", "fuseblk", "vfat", "exfat"):
        errors.append(
            f"TMPDIR '{tmpdir_val or '<env>'}' is on non-POSIX filesystem '{tmpdir_fstype}' "
            "(crashes headless Chrome/Remotion); set TMPDIR to an ext4 or tmpfs path"
        )
        fix_next.append("export TMPDIR=\"${CHAOSCUT_SCRATCH_DIR:-$PWD/work/scratch}\"  # ext4 scratch, never the root disk")

    in_gpusched_job = bool(m.get("in_gpusched_job")) if "in_gpusched_job" in m else bool(
        env_map.get("GPUSCHED_JOB") or env_map.get("GPUSCHED_LEASE_ID")
    )

    if is_workstation_host and throttle_val == 2:
        if not house_gov and not (fans_svc_active and in_gpusched_job):
            errors.append(
                "Linux GPU workstation is in quiet thermal policy (throttle_thermal_policy=2) with "
                f"governor.enabled={house_gov}, fans_during_jobs={fans_svc_active}, in_gpusched_job={in_gpusched_job}"
            )
            fix_next.append(
                "Route heavy render/matte through 'gpusched run --name <job> ...' (with retro-fans-during-jobs.service active) "
                "or 'bash skills/workstation-fan-control/scripts/fan_session.sh --fan render --name <job> -- <cmd>'"
            )
        elif not in_gpusched_job and gpuwatch_active:
            warnings.append("throttle_thermal_policy=2 (quiet) outside gpusched lease; submit via gpusched run")

    return {
        "ok": not errors,
        "is_workstation_host": is_workstation_host,
        "dmi_product": dmi_prod,
        "governor_enabled": house_gov and prof_gov,
        "house_governor_enabled": house_gov,
        "profile_governor_enabled": prof_gov,
        "power_profile": power_profile,
        "throttle_thermal_policy": throttle_val,
        "gpuwatch_service_active": bool(gpuwatch_active),
        "fans_during_jobs_active": bool(fans_svc_active),
        "in_gpusched_job": in_gpusched_job,
        "gpuwatch_doctor_ok": doctor_ok,
        "gpusched_action": sched_action,
        "errors": errors,
        "warnings": warnings,
        "fix_next": fix_next,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--house", type=Path, default=DEFAULT_HOUSE)
    ap.add_argument("--profile", type=Path, default=DEFAULT_WORKSTATION_PROFILE)
    ap.add_argument("--sys-root", type=Path, default=Path("/"))
    ap.add_argument("--mock-json", type=Path, help="Optional mock telemetry JSON for non-root/CI verification")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    mock = json.loads(a.mock_json.read_text(encoding="utf-8")) if a.mock_json else None
    rep = check_workstation_preflight(house_path=a.house, profile_path=a.profile, sys_root=a.sys_root, mock=mock)
    if a.json:
        print(json.dumps(rep, indent=2))
    else:
        status = "PASS" if rep["ok"] else "FAIL"
        print(
            f"{status} workstation_preflight (workstation={rep['is_workstation_host']}, governor={rep['governor_enabled']}, "
            f"power={rep['power_profile'] or 'n/a'}, throttle={rep['throttle_thermal_policy']}, "
            f"gpuwatch={rep['gpuwatch_service_active']})"
        )
        for w in rep["warnings"]:
            print(f"  WARN: {w}", file=sys.stderr)
        for e in rep["errors"]:
            print(f"  ERROR: {e}", file=sys.stderr)
        for fx in rep["fix_next"]:
            print(f"  fix-next: {fx}", file=sys.stderr)
    return 0 if rep["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
