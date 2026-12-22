#!/usr/bin/env python3
"""Word timings for the expression/head timeline: faster-whisper (MIT) on CPU.
Use float32: int8 on a busy CPU garbled a cloned voice and silently dropped words.
Usage: words.py in.wav out.json [model=small.en] [language=en]"""
import json, shutil, subprocess, sys
import numpy as np
from faster_whisper import WhisperModel


def decode_audio_16k_mono_f32(audio_path: str) -> np.ndarray:
    """Pre-decode media to 16 kHz mono float32 PCM so faster-whisper bypasses PyAV metadata_errors."""
    proc = subprocess.run(
        [*(["nice", "-n", "10"] if shutil.which("nice") else []), "ffmpeg", "-nostdin", "-v", "error", "-threads", "7", "-i", audio_path, "-f", "f32le", "-acodec", "pcm_f32le", "-ac", "1", "-ar", "16000", "-"],
        capture_output=True,
        check=True,
        timeout=900,
    )
    return np.frombuffer(proc.stdout, dtype=np.float32).copy()


def main() -> None:
    model = sys.argv[3] if len(sys.argv) > 3 else 'small.en'; lang = sys.argv[4] if len(sys.argv) > 4 else 'en'
    audio_f32 = decode_audio_16k_mono_f32(sys.argv[1])
    m = WhisperModel(model, device='cpu', compute_type='float32')
    segs, _ = m.transcribe(audio_f32, word_timestamps=True, language=lang, beam_size=5)
    with open(sys.argv[2], 'w', encoding='utf-8') as fh:
        json.dump([{'w': w.word, 's': round(w.start, 2), 'e': round(w.end, 2)} for s in segs for w in s.words], fh, indent=1)


if __name__ == "__main__":
    main()
