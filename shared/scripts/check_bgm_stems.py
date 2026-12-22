#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Measure produced BGM stems with ffmpeg ebur128 (with true peak) against house standards.

Fails (exit 1) when any stem's integrated loudness falls outside the house tolerance
around the target stem level (`bgm.under_voice_lufs` or `bgm.long_dialogue.bgm_stem_lufs`
with `--long-dialogue`) or when its true peak exceeds `loudness.true_peak_max_dbtp`.
All acoustic limits are read from `shared/house-standards.json` via `house_standards.py`.
"""
from __future__ import annotations

import argparse
import json
import math
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, List

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import house_standards  # noqa: E402

INTEGRATED_RE = re.compile(r"\bI:\s*(-?\d+(?:\.\d+)?)\s*LUFS")
TRUE_PEAK_RE = re.compile(r"\bPeak:\s*(-?\d+(?:\.\d+)?)\s*dB(?:FS|TP)")


def _summary_section(stderr: str) -> str:
    if "Summary:" in stderr:
        return stderr.split("Summary:")[-1]
    return stderr


def parse_ebur128_integrated(stderr: str) -> float:
    """Parse final integrated loudness (LUFS) from ffmpeg ebur128 stderr; raise if missing."""
    section = _summary_section(stderr)
    matches = INTEGRATED_RE.findall(section)
    if not matches:
        raise RuntimeError("Failed to parse integrated loudness (I:) from ffmpeg ebur128 output")
    val = float(matches[-1])
    if not math.isfinite(val):
        raise RuntimeError(f"Non-finite integrated loudness parsed from ffmpeg ebur128 output: {val!r}")
    return val


def parse_ebur128_summary(stderr: str) -> tuple[float, float]:
    """Parse (integrated_lufs, true_peak_dbtp) from ffmpeg ebur128=peak=true stderr; raise if missing."""
    section = _summary_section(stderr)
    integrated = parse_ebur128_integrated(section)
    tp_matches = TRUE_PEAK_RE.findall(section)
    if not tp_matches:
        raise RuntimeError("Failed to parse true peak (Peak:) from ffmpeg ebur128 output")
    true_peak = float(tp_matches[-1])
    if not math.isfinite(true_peak):
        raise RuntimeError(f"Non-finite true peak parsed from ffmpeg ebur128 output: {true_peak!r}")
    return integrated, true_peak


def measure_ebur128(path: Path, *, threads: int = 7) -> dict[str, float]:
    """Run ffmpeg ebur128=peak=true on an audio file and return integrated LUFS and true peak."""
    if not path.is_file():
        raise FileNotFoundError(f"Audio stem not found: {path}")
    t_cap = str(max(1, min(7, int(threads))))
    proc = subprocess.run(
        [
            "nice",
            "-n",
            "10",
            "ffmpeg",
            "-nostdin",
            "-hide_banner",
            "-nostats",
            "-threads",
            t_cap,
            "-filter_threads",
            t_cap,
            "-i",
            str(path),
            "-vn",
            "-af",
            "ebur128=peak=true",
            "-f",
            "null",
            "-",
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=180,
    )
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()
        raise RuntimeError(f"ffmpeg ebur128 failed on {path} (rc={proc.returncode}): {detail}")
    integrated, true_peak = parse_ebur128_summary(proc.stderr)
    return {"integrated_lufs": integrated, "true_peak_dbtp": true_peak}


def check_stem(path: Path, *, long_dialogue: bool = False) -> dict[str, Any]:
    """Measure one BGM stem and check integrated LUFS and true peak against house standards."""
    target_key = "bgm.long_dialogue.bgm_stem_lufs" if long_dialogue else "bgm.under_voice_lufs"
    target_lufs = float(house_standards.get(target_key))
    tol_lu = float(house_standards.get("qa_thresholds.loudness_tol_lu"))
    tp_max = float(house_standards.get("loudness.true_peak_max_dbtp"))

    errors: list[str] = []
    integrated: float | None = None
    true_peak: float | None = None
    try:
        measured = measure_ebur128(path)
        integrated = measured["integrated_lufs"]
        true_peak = measured["true_peak_dbtp"]
    except (OSError, RuntimeError) as exc:
        errors.append(str(exc))

    if integrated is not None and abs(integrated - target_lufs) > tol_lu:
        errors.append(
            f"integrated loudness {integrated:.2f} LUFS outside {target_key} "
            f"({target_lufs:.2f} +/- {tol_lu:.2f} LU)"
        )
    if true_peak is not None and true_peak > tp_max:
        errors.append(
            f"true peak {true_peak:.2f} dBTP exceeds loudness.true_peak_max_dbtp ({tp_max:.2f} dBTP)"
        )

    return {
        "path": str(path),
        "ok": len(errors) == 0,
        "target_key": target_key,
        "target_lufs": target_lufs,
        "tolerance_lu": tol_lu,
        "true_peak_max_dbtp": tp_max,
        "integrated_lufs": integrated,
        "true_peak_dbtp": true_peak,
        "errors": errors,
    }


def main(argv: List[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Verify BGM stem loudness and true peak against house standards.")
    ap.add_argument("stems", nargs="+", type=Path, help="One or more produced BGM stem audio files to measure.")
    ap.add_argument(
        "--long-dialogue",
        action="store_true",
        help="Check against bgm.long_dialogue.bgm_stem_lufs instead of bgm.under_voice_lufs.",
    )
    ap.add_argument("--json", action="store_true", help="Print JSON summary.")
    args = ap.parse_args(argv)

    results = [check_stem(stem, long_dialogue=args.long_dialogue) for stem in args.stems]
    all_ok = all(r["ok"] for r in results)

    if args.json:
        print(json.dumps({"ok": all_ok, "results": results}, indent=2))
    else:
        for r in results:
            if r["ok"]:
                print(
                    f"PASS {r['path']}: I={r['integrated_lufs']:.2f} LUFS "
                    f"(target {r['target_lufs']:.2f} +/- {r['tolerance_lu']:.2f}), "
                    f"TP={r['true_peak_dbtp']:.2f} dBTP (<= {r['true_peak_max_dbtp']:.2f})"
                )
            else:
                for err in r["errors"]:
                    print(f"FAIL {r['path']}: {err}", file=sys.stderr)
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
