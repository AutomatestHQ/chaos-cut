#!/usr/bin/env python3
"""Word timings for the expression/head timeline: faster-whisper (MIT) on CPU.
Use float32: int8 on a busy CPU garbled a cloned voice and silently dropped words.
Usage: words.py in.wav out.json [model=small.en] [language=en]"""
import json, sys
from pathlib import Path
import numpy as np
from faster_whisper import WhisperModel

_SHARED_SCRIPTS = str(Path(__file__).resolve().parents[3] / "shared" / "scripts")
if _SHARED_SCRIPTS not in sys.path:
    sys.path.insert(0, _SHARED_SCRIPTS)
import ffmpeg_pcm  # noqa: E402


def decode_audio_16k_mono_f32(audio_path: str) -> np.ndarray:
    """Pre-decode media to 16 kHz mono np.float32 PCM via shared ffmpeg_pcm so faster-whisper bypasses PyAV metadata_errors."""
    return ffmpeg_pcm.decode_audio_16k_mono_f32(audio_path)


def main() -> None:
    model = sys.argv[3] if len(sys.argv) > 3 else 'small.en'; lang = sys.argv[4] if len(sys.argv) > 4 else 'en'
    audio_f32 = decode_audio_16k_mono_f32(sys.argv[1])
    m = WhisperModel(model, device='cpu', compute_type='float32')
    segs, _ = m.transcribe(audio_f32, word_timestamps=True, language=lang, beam_size=5)
    with open(sys.argv[2], 'w', encoding='utf-8') as fh:
        json.dump([{'w': w.word, 's': round(w.start, 2), 'e': round(w.end, 2)} for s in segs for w in s.words], fh, indent=1)


if __name__ == "__main__":
    main()
