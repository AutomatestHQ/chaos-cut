#!/usr/bin/env python
"""Steps 2 and 4 of the chain (numpy + soundfile + system ffmpeg).
  mix   IN24k.wav OUT48k.wav   room tone + fades + highpass 60 Hz, levelled to the house loudness (same recipe as approved mix14/mix_var; single-line adaptation: 0.25 s lead, 0.5 s tail of room tone)
  level IN.wav OUT.wav         linear gain + alimiter until integrated loudness = target (+-0.05 LU) and measured true peak <= gate minus 0.1 dB (limiter ceiling lowered per pass), then the true-peak gate
Room tone: synthetic pink noise at -58 dBFS, fixed RNG seed 20261206 (as approved)."""
import sys, subprocess, re, os, numpy as np, soundfile as sf
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import endub_house  # house loudness and true peak (shared/house-standards.json)
HOUSE_I = float(endub_house.get("loudness.integrated_lufs")); HOUSE_TP = float(endub_house.get("loudness.true_peak_max_dbtp")); SR = str(int(endub_house.get("qa_thresholds.audio_sample_rate_hz")))
def ff(*a): subprocess.run(["nice", "-n", "10", "ffmpeg", "-nostdin", "-v", "error", "-y", "-threads", "4", *a], check=True, timeout=900)
def meas(p):
    r = subprocess.run(["ffmpeg", "-nostdin", "-hide_banner", "-i", p, "-af", "ebur128=peak=true", "-f", "null", "-"], capture_output=True, text=True, timeout=180).stderr
    sm = r[r.rindex("Summary"):]
    return float(re.search(r"I:\s+(-?[0-9.]+) LUFS", sm).group(1)), float(re.search(r"Peak:\s+(-?[0-9.]+) dBFS", sm).group(1)), float(re.search(r"LRA:\s+(-?[0-9.]+) LU", sm).group(1))
TP_MARGIN_DB = 0.1   # aim this far below the true-peak gate: ebur128 prints one decimal and the gate compares that printed value
def level(inp, out, I=None, TP=None):
    """Linear gain + alimiter, iterated on BOTH loudness and measured true peak. alimiter limits sample peaks only, so its output can
    overshoot between samples (measured +0.9 dB on two of four 2026-12-14 lines: -1.4 dBTP against the gate). Each pass therefore lowers
    the limiter ceiling by the measured overshoot above (gate - margin) and re-aims the gain; the gate itself is never changed."""
    I = HOUSE_I if I is None else I; TP = HOUSE_TP if TP is None else TP
    cur = meas(inp)[0]; g = I - cur; ceil_db = TP - 0.8; aim = TP - TP_MARGIN_DB
    for it in range(14):
        ff("-i", inp, "-af", f"volume={g}dB,alimiter=limit={10 ** (ceil_db / 20)}:attack=5:release=60:level=disabled", "-ar", SR, "-ac", "1", out)
        li, pk, lra = meas(out)
        if abs(li - I) <= 0.05 and pk <= aim: break
        if pk > aim: ceil_db -= (pk - aim) + 0.05
        g += I - li
    print(f"LEVEL {os.path.basename(out)} pre_I={cur} gain={g:.2f} ceil_db={ceil_db:.2f} iters={it+1} I={li} TP={pk} LRA={lra}"); return li, pk
def mix(inp, out, lead=0.25, tail=0.5, bed_db=-58.0, I=None, TP=None):
    I = HOUSE_I if I is None else I; TP = HOUSE_TP if TP is None else TP
    IN_SR = 24000; w, sr = sf.read(inp, dtype="float32"); assert sr == IN_SR
    n = int((len(w) / IN_SR + lead + tail) * IN_SR)
    rng = np.random.default_rng(20261206); sp = np.fft.rfft(rng.standard_normal(n)); fq = np.fft.rfftfreq(n, 1 / IN_SR); fq[0] = 1
    sp *= 1 / np.sqrt(fq); sp[fq < 80] = 0; sp[fq > 7500] *= np.exp(-(fq[fq > 7500] - 7500) / 1500)
    bed = np.fft.irfft(sp, n).astype(np.float32); bed *= 10 ** ((bed_db - 20 * np.log10(np.sqrt((bed ** 2).mean()) + 1e-9)) / 20); m = bed.copy()
    fi, fo = int(0.006 * IN_SR), int(0.015 * IN_SR); seg = w.copy()
    if len(seg) > fi + fo: seg[:fi] *= np.linspace(0, 1, fi); seg[-fo:] *= np.linspace(1, 0, fo)
    a = int(lead * IN_SR); m[a:a + len(seg)] += seg
    tmp = out + ".tmp.wav"; sf.write(tmp, m, IN_SR); pre = out + ".pre.wav"
    ff("-i", tmp, "-af", "highpass=f=60", "-ar", SR, "-ac", "1", pre); level(pre, out, I, TP); os.remove(tmp); os.remove(pre)
if __name__ == "__main__":
    cmd = sys.argv[1]
    if cmd == "mix": mix(sys.argv[2], sys.argv[3])
    elif cmd == "level":
        li, pk = level(sys.argv[2], sys.argv[3])
        if abs(li - HOUSE_I) > 0.5 or pk > HOUSE_TP: sys.exit(f"LEVEL GATE FAILED I={li} TP={pk}")
    elif cmd == "qa":
        import audio_qa
        raise SystemExit(audio_qa.main(sys.argv[2:]))
    else: sys.exit("unknown cmd")
