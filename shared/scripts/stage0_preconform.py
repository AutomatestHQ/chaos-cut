#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Stage-0 pause/filler pre-conform. Does not change locked voice DSP defaults."""
from __future__ import annotations

import argparse
import json
import math
import os
import shutil
import subprocess
import sys
import wave
from pathlib import Path

import numpy as np

FADE_MS = 30
PACKED_LIMIT = 16 * 1024
FILLERS = {"umm", "uh", "um", "er", "ah"}


def _read_wav(path: Path) -> tuple[np.ndarray, int]:
    with wave.open(str(path), "rb") as wf:
        sr = wf.getframerate()
        n = wf.getnframes()
        ch = wf.getnchannels()
        sw = wf.getsampwidth()
        raw = wf.readframes(n)
    if sw != 2:
        raise ValueError("stage0 expects 16-bit PCM wav")
    data = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    if ch > 1:
        data = data.reshape(-1, ch).mean(axis=1)
    return data, sr


def _write_wav(path: Path, samples: np.ndarray, sr: int) -> None:
    pcm = np.clip(np.rint(samples * 32767.0), -32768, 32767).astype(np.int16)
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())


def cosine_fade(samples: np.ndarray, sr: int, fade_ms: int = FADE_MS) -> np.ndarray:
    n = max(1, int(round(sr * fade_ms / 1000.0)))
    n = min(n, samples.size // 2)
    if n <= 1:
        return samples
    out = samples.copy()
    ramp = 0.5 - 0.5 * np.cos(np.linspace(0.0, math.pi, n, dtype=np.float32))
    out[:n] *= ramp
    out[-n:] *= ramp[::-1]
    return out


def pack_takes(words: list[dict], *, noise_floor_db: float = -48.0) -> str:
    lines = [f"# takes_packed noise_floor_db={noise_floor_db:.1f}"]
    for w in words:
        token = str(w.get("word") or "").strip()
        t0 = float(w.get("start") or 0.0)
        t1 = float(w.get("end") or t0)
        lines.append(f"[{t0:.3f}-{t1:.3f}] S0 {token}")
    text = "\n".join(lines) + "\n"
    raw = text.encode("utf-8")
    if len(raw) > PACKED_LIMIT:
        raise ValueError(f"takes_packed.md is {len(raw)} bytes; limit is {PACKED_LIMIT}")
    return text


def drop_fillers_and_long_pauses(words: list[dict], *, max_pause_ms: int = 450) -> list[dict]:
    kept = []
    prev_end = None
    for w in words:
        token = str(w.get("word") or "").strip().lower().strip(".,!?")
        if token in FILLERS:
            continue
        start = float(w.get("start") or 0.0)
        end = float(w.get("end") or start)
        if prev_end is not None and (start - prev_end) * 1000.0 > max_pause_ms:
            start = prev_end + (max_pause_ms / 1000.0)
            end = max(end, start + 0.04)
        kept.append({**w, "start": start, "end": end})
        prev_end = end
    return kept


def cut_boundary_flags(words: list[dict], *, max_pause_ms: int = 450) -> list[str]:
    flags = []
    for a, b in zip(words, words[1:]):
        gap = (float(b["start"]) - float(a["end"])) * 1000.0
        if gap > max_pause_ms:
            flags.append(f"silence_gap_ms={gap:.1f}")
        if float(a["end"]) > float(b["start"]) + 1e-3:
            flags.append("overlap_cut")
    return flags


def timeline_view(samples: np.ndarray, sr: int, words: list[dict], out_png: Path, width: int = 1568) -> None:
    from PIL import Image, ImageDraw

    width = min(int(width), 1568)
    height = 180
    img = Image.new("RGB", (width, height), (16, 18, 24))
    draw = ImageDraw.Draw(img)
    if samples.size:
        step = max(1, samples.size // width)
        for x in range(width):
            sl = samples[x * step:(x + 1) * step]
            if sl.size == 0:
                continue
            amp = float(np.max(np.abs(sl)))
            y = int((1.0 - amp) * (height // 2))
            draw.line((x, height // 2 - (height // 2 - y), x, height // 2 + (height // 2 - y)), fill=(80, 180, 220))
    dur = max(samples.size / float(sr), 1e-6)
    for w in words:
        x = int(float(w["start"]) / dur * (width - 1))
        draw.line((x, 0, x, height - 1), fill=(240, 200, 80))
    out_png.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_png)


def _house(key: str) -> str:
    root = Path(__file__).resolve().parents[2]
    proc = subprocess.run(
        [sys.executable, str(root / "shared" / "scripts" / "house_standards.py"), "get", key],
        check=True, capture_output=True, text=True, timeout=30,
    )
    return proc.stdout.strip()


def denoise_speech(src: Path, dst: Path) -> None:
    """Stage-0 DeepFilterNet3 cleanup. Uses the house attenuation limit and never the locked studio DSP chain."""
    cli = shutil.which("deep-filter")
    if not cli:
        raise FileNotFoundError("deep-filter is required for Stage-0 denoise; refusing a silent skip")
    atten = _house("denoise.deepfilternet_atten_lim_db")
    dst.parent.mkdir(parents=True, exist_ok=True)
    out_dir = dst.parent / (dst.stem + "_dfn")
    out_dir.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [cli, str(src), "--pf", "--atten-lim-db", atten, "-o", str(out_dir)],
        check=True, timeout=300,
    )
    produced = sorted(out_dir.glob("*.wav"))
    if not produced:
        raise RuntimeError("deep-filter wrote no wav")
    shutil.copyfile(produced[0], dst)


def transcribe_words(wav: Path) -> list[dict]:
    """Local faster-whisper word times. Production refuses a CPU fallback."""
    allow_cpu = os.environ.get("CHAOSCUT_ALLOW_CPU_TESTS") == "1"
    model_name = os.environ.get("CHAOSCUT_STAGE0_ASR_MODEL") or ("tiny" if allow_cpu else "large-v3")
    device = "cpu" if allow_cpu else "cuda"
    try:
        from faster_whisper import WhisperModel
    except ImportError as exc:
        raise RuntimeError("faster-whisper is required for Stage-0 transcription") from exc
    if device == "cuda":
        import torch
        if not torch.cuda.is_available():
            raise RuntimeError("CUDA GPU unavailable for Stage-0 faster-whisper; refusing silent CPU fallback")
    _here = str(Path(__file__).resolve().parent)
    if _here not in sys.path:
        sys.path.insert(0, _here)
    import ffmpeg_pcm

    samples = ffmpeg_pcm.decode_audio_16k_mono_f32(wav)
    model = WhisperModel(model_name, device=device, compute_type="float32" if allow_cpu else "float16")
    segments, _info = model.transcribe(samples, word_timestamps=True, temperature=0.0)
    words = []
    for seg in segments:
        for w in seg.words or []:
            words.append({"word": w.word.strip(), "start": float(w.start), "end": float(w.end)})
    del model
    return words


def conform_wav(src: Path, words: list[dict], dst: Path) -> dict:
    samples, sr = _read_wav(src)
    kept = drop_fillers_and_long_pauses(words)
    pieces = []
    for w in kept:
        a = max(0, int(float(w["start"]) * sr))
        b = min(samples.size, int(float(w["end"]) * sr))
        if b <= a:
            continue
        pieces.append(cosine_fade(samples[a:b], sr))
    out = np.concatenate(pieces) if pieces else np.zeros(1, dtype=np.float32)
    _write_wav(dst, out, sr)
    return {"sample_rate": sr, "kept_words": len(kept), "samples": int(out.size), "fade_ms": FADE_MS}


def audit_terminal_capture_edges(
    frame_rgb: "np.ndarray",
    *,
    border_px: int = 2,
    bright_luma_min: float = 180.0,
    max_edge_bright_ratio: float = 0.15,
) -> dict:
    """Detect clipped terminal glyphs/borders touching outer capture edges (Stage-0 preflight)."""
    import math

    arr = np.asarray(frame_rgb, dtype=np.float32)
    if arr.ndim != 3 or arr.shape[2] < 3 or arr.shape[0] == 0 or arr.shape[1] == 0:
        raise ValueError(f"frame_rgb must be a non-empty HxWx3 array, got shape {arr.shape!r}")
    if not np.isfinite(arr[..., :3]).all():
        raise ValueError("frame_rgb contains non-finite (NaN/Inf) pixel values")
    if isinstance(border_px, bool) or not isinstance(border_px, int) or border_px < 1:
        raise ValueError(f"border_px must be a positive int, got {border_px!r}")
    if isinstance(bright_luma_min, bool) or not isinstance(bright_luma_min, (int, float)):
        raise ValueError(f"bright_luma_min must be a finite real number, got {bright_luma_min!r}")
    try:
        luma_min = float(bright_luma_min)
    except (TypeError, ValueError, OverflowError):
        raise ValueError(f"bright_luma_min must be finite, got {bright_luma_min!r}") from None
    if not math.isfinite(luma_min):
        raise ValueError(f"bright_luma_min must be finite, got {bright_luma_min!r}")
    if isinstance(max_edge_bright_ratio, bool) or not isinstance(max_edge_bright_ratio, (int, float)):
        raise ValueError(f"max_edge_bright_ratio must be a finite real number, got {max_edge_bright_ratio!r}")
    try:
        max_ratio = float(max_edge_bright_ratio)
    except (TypeError, ValueError, OverflowError):
        raise ValueError(f"max_edge_bright_ratio must be finite, got {max_edge_bright_ratio!r}") from None
    if not math.isfinite(max_ratio) or max_ratio < 0.0 or max_ratio > 1.0:
        raise ValueError(f"max_edge_bright_ratio must be in [0.0, 1.0], got {max_edge_bright_ratio!r}")

    luma = 0.2126 * arr[..., 0] + 0.7152 * arr[..., 1] + 0.0722 * arr[..., 2]
    bh = min(border_px, arr.shape[0])
    bw = min(border_px, arr.shape[1])
    edges = {
        "top": float((luma[:bh, :] >= luma_min).mean()),
        "bottom": float((luma[-bh:, :] >= luma_min).mean()),
        "left": float((luma[:, :bw] >= luma_min).mean()),
        "right": float((luma[:, -bw:] >= luma_min).mean()),
    }
    clipped = [k for k, v in edges.items() if v > max_ratio]
    return {"ok": not clipped, "clipped_edges": clipped, "edge_bright_ratios": edges}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--wav", type=Path, required=True)
    ap.add_argument("--words", type=Path)
    ap.add_argument("--out-wav", type=Path, required=True)
    ap.add_argument("--packed", type=Path, required=True)
    ap.add_argument("--timeline", type=Path, required=True)
    ap.add_argument("--edl", type=Path, required=True)
    ap.add_argument("--denoise", action="store_true")
    ap.add_argument("--transcribe", action="store_true")
    a = ap.parse_args(argv)
    wav = a.wav
    if a.denoise:
        cleaned = a.out_wav.with_name(a.out_wav.stem + ".denoised.wav")
        denoise_speech(wav, cleaned)
        wav = cleaned
    if a.words is None and not a.transcribe:
        raise SystemExit("stage0 needs --words or --transcribe")
    if a.transcribe:
        words = transcribe_words(wav)
    else:
        payload = json.loads(a.words.read_text(encoding="utf-8"))
        words = payload["words"] if isinstance(payload, dict) else payload
    kept = drop_fillers_and_long_pauses(words)
    a.packed.write_text(pack_takes(kept), encoding="utf-8")
    samples, sr = _read_wav(wav)
    timeline_view(samples, sr, kept, a.timeline)
    info = conform_wav(wav, words, a.out_wav)
    edl = [{"t0": w["start"], "t1": w["end"], "take_id": "S0", "layout": "presenter", "zoom": 1.0} for w in kept]
    a.edl.write_text(json.dumps({"cuts": edl, "flags": cut_boundary_flags(kept), **info}, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
