#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""earshot-sfx: render, check and log realistic foley / UI / whoosh / impact sounds from the pinned earshot install.

  earshot_sfx.py where                                  # which earshot binary + version is used
  earshot_sfx.py search "whoosh" [--domain motion]      # list catalogue designs (earshot sounds --search)
  earshot_sfx.py render --id whoosh1 --sound whoosh/soft --role whoosh --project DIR [--seed 0] [--dur S] [--want "words"]
  earshot_sfx.py check FILE.wav [FILE.wav ...] [--astats]   # validity + silence + clipping + sample rate; exit 0 pass, 1 fail

render writes DIR/public/sfx/<id>.wav, checks it, and appends a licence row to DIR/sfx.json (same file the Openverse fetcher writes).
The sound is rendered by code on this machine: the tool is MIT and the output is ours, no credit line is needed. No network, no model,
no GPU. Loudness: earshot peaks at about -1 dBFS; these are SFX stems, not masters. They go under the voice by the house role offsets
(sfx_mix.role_offset_db_vs_voice_p95) and the FINAL mix is mastered by skills/loudness-mastering (house loudness keys).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import date
from pathlib import Path

import numpy as np
import soundfile as sf

PIN_TAG = "v1.0.0"
PIN_COMMIT = "7a7f7c5c70d4a763a1eca4b3666af7c77e313f97"
REPO_URL = "https://github.com/Leonxlnx/earshot"
ROLES = ("ui", "whoosh", "impact")
SILENT_PEAK_DBFS = -50.0   # provisional: a peak below this is silence for a Short
CLIP_PEAK_DBFS = -0.1      # provisional: earshot peaks at about -1 dBFS, anything above is a processing fault
MAX_DUR_S = 6.0            # provisional: SFX stems, not beds; pass --max-dur for a longer ambience


def house() -> dict:
    for p in Path(__file__).resolve().parents:
        f = p / "shared" / "house-standards.json"
        if f.is_file():
            return json.loads(f.read_text(encoding="utf-8"))
    raise SystemExit("house-standards.json not found")


def earshot_bin() -> str:
    env = os.environ.get("EARSHOT_BIN")
    if env:
        return env
    home = Path(os.environ.get("EARSHOT_HOME") or Path.home() / "ai" / "tools" / "earshot")
    cand = home / "venv" / "bin" / "earshot"
    if cand.is_file():
        return str(cand)
    found = shutil.which("earshot")
    if found:
        return found
    raise SystemExit("earshot not installed: run skills/earshot-sfx/scripts/install_earshot.sh (see SKILL.md)")


def run_earshot(args: list[str], threads: int = 2) -> subprocess.CompletedProcess:
    return subprocess.run([earshot_bin(), "--threads", str(threads), *args], capture_output=True, text=True, timeout=900)


def db(x: float) -> float:
    return 20.0 * float(np.log10(max(x, 1e-9)))


def check_wav(path: str | Path, sample_rate: int | None = None, max_dur_s: float = MAX_DUR_S) -> list[dict]:
    """Findings for one rendered sound; empty list = pass."""
    out: list[dict] = []
    try:
        data, sr = sf.read(str(path), always_2d=True, dtype="float32")
    except Exception as e:  # unreadable or not audio
        return [{"check": "UNREADABLE", "message": str(e)[:160]}]
    if data.size == 0:
        return [{"check": "EMPTY", "message": "no samples"}]
    if not np.isfinite(data).all():
        out.append({"check": "NONFINITE", "message": "NaN or inf samples"})
        data = np.nan_to_num(data)
    peak = db(float(np.abs(data).max()))
    rms = db(float(np.sqrt((data ** 2).mean())))
    dur = data.shape[0] / sr
    if peak < SILENT_PEAK_DBFS:
        out.append({"check": "SILENT", "message": f"peak {peak:.1f} dBFS is below {SILENT_PEAK_DBFS}"})
    if peak > CLIP_PEAK_DBFS:
        out.append({"check": "CLIPPED", "message": f"peak {peak:.2f} dBFS is above {CLIP_PEAK_DBFS}"})
    want_sr = sample_rate or house()["qa_thresholds"]["audio_sample_rate_hz"]
    if sr != want_sr:
        out.append({"check": "SAMPLE_RATE", "message": f"{sr} Hz, house is {want_sr}"})
    if dur > max_dur_s:
        out.append({"check": "TOO_LONG", "message": f"{dur:.2f} s over {max_dur_s} s (SFX stem)"})
    if dur < 0.03:
        out.append({"check": "TOO_SHORT", "message": f"{dur:.3f} s"})
    # a file that is silent for its whole second half and loud for 20 ms is a click, still valid: only flag an all-DC or flat file
    if float(np.std(data)) < 1e-6:
        out.append({"check": "FLAT", "message": "no variation (DC or constant)"})
    out_meta = {"peak_dbfs": round(peak, 2), "rms_dbfs": round(rms, 2), "dur_s": round(dur, 3), "sample_rate": sr, "channels": int(data.shape[1])}
    if out:
        for f in out:
            f.setdefault("meta", out_meta)
    return out


def meta_wav(path: str | Path) -> dict:
    data, sr = sf.read(str(path), always_2d=True, dtype="float32")
    return {"peak_dbfs": round(db(float(np.abs(data).max())), 2), "rms_dbfs": round(db(float(np.sqrt((data ** 2).mean()))), 2),
            "dur_s": round(data.shape[0] / sr, 3), "sample_rate": sr, "channels": int(data.shape[1])}


def astats(path: str | Path) -> dict:
    """ffmpeg astats cross-check (overall peak, RMS, NaN count)."""
    err = subprocess.run([*(["nice", "-n", "10"] if shutil.which("nice") else []), "ffmpeg", "-nostdin", "-hide_banner", "-nostats", "-filter_threads", "3", "-threads", "4", "-i", str(path), "-af", "astats=metadata=0:reset=0", "-f", "null", "-"],
                         capture_output=True, text=True, timeout=180).stderr
    over = err.split("Overall")[-1]
    g = lambda pat: (re.search(pat, over) or [None, None])[1]  # noqa: E731
    return {"peak_db": g(r"Peak level dB:\s+(-?[\d.]+|-inf)"), "rms_db": g(r"RMS level dB:\s+(-?[\d.]+|-inf)"), "nans": g(r"Number of NaNs:\s+(\d+)")}


def licence_row(sid: str, rel_file: str, sha: str, take: dict, role: str, want: str, ver: str) -> dict:
    return {"id": sid, "file": rel_file, "sha256": sha, "source": "earshot", "source_url": REPO_URL,
            "tool_version": ver, "tool_tag": PIN_TAG, "tool_commit": PIN_COMMIT,
            "licence": "MIT tool (Leonxlnx/earshot); sound rendered by code on this machine from a catalogue design, own work",
            "author": "own render", "credit": "", "credit_required": False,
            "design": take.get("id", ""), "want": want, "seed": take.get("seed", 0), "role": role,
            "onset_s": take.get("onset_s"), "peak_s": take.get("peak_s"), "dur_s": take.get("dur_s"), "peak_dbfs": take.get("peak_dbfs"),
            "retrieved": date.today().isoformat()}


def arg(argv: list[str], flag: str, default=None):
    return argv[argv.index(flag) + 1] if flag in argv else default


def cmd_where() -> int:
    b = earshot_bin()
    v = subprocess.run([b, "--version"], capture_output=True, text=True, timeout=30)
    print(b, (v.stdout or v.stderr).strip(), f"| pin {PIN_TAG} {PIN_COMMIT[:12]}")
    return 0


def cmd_search(argv: list[str]) -> int:
    q = argv[0]
    extra = ["--domain", arg(argv, "--domain")] if "--domain" in argv else []
    r = run_earshot(["sounds", "--search", q, *extra])
    sys.stdout.write(r.stdout)
    sys.stderr.write(r.stderr)
    return r.returncode


def cmd_render(argv: list[str]) -> int:
    sid, project = arg(argv, "--id"), arg(argv, "--project")
    sound, want, role = arg(argv, "--sound"), arg(argv, "--want"), arg(argv, "--role", "ui")
    if not sid or not project or not (sound or want):
        raise SystemExit("render needs --id, --project and --sound or --want")
    if role not in ROLES:
        raise SystemExit(f"--role must be one of {ROLES} (house sfx_mix.role_offset_db_vs_voice_p95)")
    if not re.fullmatch(r"[A-Za-z0-9_-]+", sid):
        raise SystemExit("--id: letters, digits, _ and - only")
    proj = Path(project)
    dest = proj / "public" / "sfx" / f"{sid}.wav"
    dest.parent.mkdir(parents=True, exist_ok=True)
    args = ["make", "-o", str(dest), "--json", "--seed", arg(argv, "--seed", "0")]
    if sound:
        args += ["--sound", sound]
    if "--dur" in argv:
        args += ["--dur", arg(argv, "--dur")]
    if want:
        args.append(want)
    r = run_earshot(args)
    if r.returncode != 0:
        sys.stderr.write(r.stderr or r.stdout)
        return r.returncode
    j = json.loads(r.stdout)
    take = (j.get("takes") or [{}])[0]
    findings = check_wav(dest, max_dur_s=float(arg(argv, "--max-dur", MAX_DUR_S)))
    if findings:
        print(json.dumps({"id": sid, "findings": findings}, indent=1))
        print("FAIL")
        return 1
    ver = subprocess.run([earshot_bin(), "--version"], capture_output=True, text=True, timeout=30)
    sha = hashlib.sha256(dest.read_bytes()).hexdigest()
    row = licence_row(sid, str(dest.relative_to(proj)), sha, take, role, want or sound or "", (ver.stdout or ver.stderr).strip())
    pj = proj / "sfx.json"
    rows = json.loads(pj.read_text(encoding="utf-8")) if pj.exists() else []
    rows = [x for x in rows if x.get("id") != sid] + [row]
    pj.write_text(json.dumps(rows, indent=1, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(row, indent=1, ensure_ascii=False))
    print("PASS")
    return 0


def cmd_check(argv: list[str]) -> int:
    files = [a for a in argv if not a.startswith("--")]
    bad = 0
    for f in files:
        fnd = check_wav(f, max_dur_s=float(arg(argv, "--max-dur", MAX_DUR_S)))
        line = {"file": f, "meta": meta_wav(f) if Path(f).exists() and not any(x["check"] in ("UNREADABLE", "EMPTY") for x in fnd) else None, "findings": fnd}
        if "--astats" in argv:
            line["astats"] = astats(f)
        print(json.dumps(line, ensure_ascii=False))
        bad += bool(fnd)
    print("PASS" if not bad and files else "FAIL")
    return 0 if not bad and files else 1


def main(argv: list[str]) -> int:
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return 0
    cmd, rest = argv[0], argv[1:]
    return {"where": lambda: cmd_where(), "search": lambda: cmd_search(rest), "render": lambda: cmd_render(rest), "check": lambda: cmd_check(rest)}[cmd]()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
