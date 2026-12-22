#!/usr/bin/env python
# SPDX-License-Identifier: Apache-2.0
"""Steps 2-4 of the approved chain for an assembled narration: pink room-tone mix -> DeepFilterNet3 (24 dB limit) -> house loudness,
with the true-peak fallback (tightening retries).

usage: finish_chain.py --in full.24k.wav --out final.wav [--work DIR] [--mp3 final.mp3] [--chain-dir DIR] [--dfn-python PY] [--atten DB]
Run it with the Nano venv python ($ENDUB_ROOT/venv-nano/bin/python): it needs numpy and soundfile and calls chain_audio.py
(mix and level) in-process and dfn.py through the DFN3 venv python ($ENDUB_ROOT/venv-dfn3/bin/python) as a subprocess.

True-peak fallback (recorded, owner-visible): on the 3:16 ChaosEngine announcement the repo gate failed by 0.1 dB of true peak
(-1.4 against the house ceiling, house key loudness.true_peak_max_dbtp) because a longer file has more inter-sample peaks. The fix that
passed: level again from the DFN3 output with the limiter target lowered by 0.8 dB (a -2.3 ceiling, which measured -2.1 dBTP).
This script does that automatically when the first pass fails the gate and writes the fallback into final.report.json.
Gate = integrated loudness within +-0.5 LU of the house key loudness.integrated_lufs AND true peak at or below the house ceiling.
The MP3 (--mp3) is a convenience copy: lossy encoding shifts loudness by a few tenths of a LU (-14.3 measured), the WAV is the master."""
import argparse
import json
import re
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def house_node(dotted: str):
    """The raw value of a house key; stops if shared/house-standards.json cannot be found (no built-in copy of house numbers)."""
    cands = []
    if os.environ.get("ENDUB_HOUSE_STANDARDS"):
        cands.append(Path(os.environ["ENDUB_HOUSE_STANDARDS"]).expanduser())
    cands += [p / "shared" / "house-standards.json" for p in [HERE, *HERE.parents]]
    cands.append(Path(os.environ.get("ENDUB_ROOT", "~/ai/voice/english-dub-chain")).expanduser() / "house-standards.json")
    for c in cands:
        if c.is_file():
            node = json.loads(c.read_text(encoding="utf-8"))
            for part in dotted.split("."):
                node = node[part]
            return node
    raise SystemExit(f"shared/house-standards.json not found (set ENDUB_HOUSE_STANDARDS); cannot read {dotted}")


def house_value(dotted: str) -> float:
    return float(house_node(dotted))


def mp3_bitrate() -> str:
    """MP3 bitrate from house key encode.final.audio (for example "aac 192k 48 kHz")."""
    import re as _re
    m = _re.search(r"(\d+)k", str(house_node("encode.final.audio")))
    if not m:
        raise SystemExit("house key encode.final.audio has no bitrate")
    return m.group(1) + "k"


def measure(path: str) -> tuple[float, float]:
    """Integrated loudness (LUFS) and true peak (dBTP) of any audio file, via ffmpeg ebur128."""
    r = subprocess.run(["ffmpeg", "-nostdin", "-hide_banner", "-i", str(path), "-af", "ebur128=peak=true", "-f", "null", "-"],
                       capture_output=True, text=True, timeout=180).stderr
    sm = r[r.rindex("Summary"):]
    return float(re.search(r"I:\s+(-?[0-9.]+) LUFS", sm).group(1)), float(re.search(r"Peak:\s+(-?[0-9.]+) dBFS", sm).group(1))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--in", dest="inp", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--work", default=None)
    ap.add_argument("--mp3", default=None)
    ap.add_argument("--chain-dir", default=os.environ.get("NARR_CHAIN_DIR") or str(HERE.parent / "english_dub_chain"))
    root = Path(os.environ.get("ENDUB_ROOT", "~/ai/voice/english-dub-chain")).expanduser()
    ap.add_argument("--dfn-python", default=os.environ.get("ENDUB_DFN_PYTHON") or str(root / "venv-dfn3" / "bin" / "python"))
    ap.add_argument("--atten", type=float, default=None, help="default: house key denoise.deepfilternet_atten_lim_db")
    ap.add_argument("--fallback-drop-db", type=float, default=0.8, help="how far to lower the limiter target on each retry")
    ap.add_argument("--fallback-steps", type=int, default=3, help="maximum tightening retries (0.8, 1.6, 2.4 dB lower by default)")
    a = ap.parse_args()

    chain = Path(a.chain_dir)
    if not (chain / "chain_audio.py").is_file():
        raise SystemExit(f"chain_audio.py not found in {chain} (set --chain-dir or NARR_CHAIN_DIR)")
    sys.path.insert(0, str(chain))
    os.environ.setdefault("ENDUB_ROOT", str(root))
    import chain_audio  # the approved mix and level code; the same module the single-line driver uses

    lufs = house_value("loudness.integrated_lufs")
    tp = house_value("loudness.true_peak_max_dbtp")
    atten = a.atten if a.atten is not None else house_value("denoise.deepfilternet_atten_lim_db")
    out = Path(a.out).resolve()
    work = Path(a.work or out.with_suffix(".work")).resolve()
    work.mkdir(parents=True, exist_ok=True)
    mix, dfn = work / "mix48k.wav", work / "dfn3.wav"

    chain_audio.mix(a.inp, str(mix))
    subprocess.run(["nice", "-n", "10", a.dfn_python, str(chain / "dfn.py"), str(mix), str(dfn), str(atten)], check=True, timeout=1800)

    attempts = []
    steps = [tp - i * a.fallback_drop_db for i in range(a.fallback_steps + 1)]     # tightening only: the gate itself never moves
    for ceiling in steps:
        li, pk = chain_audio.level(str(dfn), str(out), lufs, ceiling)
        ok = abs(li - lufs) <= 0.5 and pk <= tp
        attempts.append({"limiter_target_dbtp": round(ceiling, 2), "lufs": li, "true_peak_dbtp": pk, "gate_pass": ok})
        if ok:
            break
    passed = attempts[-1]["gate_pass"]
    rep = {"out": str(out), "target_lufs": lufs, "true_peak_max_dbtp": tp, "attenuation_limit_db": atten,
           "attempts": attempts, "gate_pass": passed,
           "fallback": "true-peak limiter target tightened" if len(attempts) > 1 and passed else None}
    if a.mp3:
        if passed:
            subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", str(out), "-codec:a", "libmp3lame", "-b:a", mp3_bitrate(), a.mp3], check=True, timeout=900)
            m_i, m_tp = measure(a.mp3)
            mp3_ok = abs(m_i - lufs) <= 0.5 and m_tp <= tp
            rep["mp3"] = {"path": a.mp3, "lufs": m_i, "true_peak_dbtp": m_tp, "gate_pass": mp3_ok,
                          "note": "convenience copy, measured separately; lossy encoding shifts loudness and true peak. The wav is the master."}
            if not mp3_ok:
                print(f"MP3 GATE FAILED I={m_i} TP={m_tp}: the wav passed, do not deliver the mp3", file=sys.stderr)
        else:
            rep["mp3"] = {"path": a.mp3, "written": False, "note": "not written: the wav failed the level gate"}
            Path(a.mp3).unlink(missing_ok=True)
    out.with_suffix(".report.json").write_text(json.dumps(rep, indent=1) + "\n", encoding="utf-8")
    print("FINISH " + json.dumps(rep))
    if not passed:
        print("LEVEL GATE FAILED after the fallback steps: do not deliver; shorten the file or report to the owner", file=sys.stderr)
        return 3
    if isinstance(rep.get("mp3"), dict) and rep["mp3"].get("gate_pass") is False:
        return 5
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
