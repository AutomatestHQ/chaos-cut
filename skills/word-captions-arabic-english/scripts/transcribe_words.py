#!/usr/bin/env python3
"""faster-whisper word timestamps -> RAW token json (never edited by hand; normalise into a separate file).
Usage: transcribe_words.py AUDIO.wav OUT.raw.json [--model M] [--lang ar] [--compute-type T] [--threads N] [--prompt "..."] [--device auto|cuda|cpu]
Default profile = house key `asr` (REVAMP 2026-12-11): GPU large-v3 int8_float16 when CUDA is usable, else CPU medium float32 (see asr_profile.py).
Feed it the Demucs-cleaned voice, 16 kHz+ mono/stereo WAV. Settings are deliberately deterministic (temperature 0, no VAD, no context carry-over).
LESSON: on a 6-8 GB CPU box `large-v3` float32 was OOM-killed and `large-v3` int8 produced garbage Arabic; `medium` float32 worked, hence the CPU fallback. Compare against the approved script before trusting any run."""
import argparse, json, os, sys
from pathlib import Path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "../../../shared/scripts"))
import ffmpeg_pcm  # noqa: E402
import heavy_build_lock  # noqa: E402
import house_standards  # noqa: E402
from asr_profile import pick  # noqa: E402
from utf8_word_offsets import ingest_caption_words  # noqa: E402


def decode_audio_16k_mono_f32(audio_path: str):
    """Pre-decode media to 16 kHz mono np.float32 PCM via shared ffmpeg_pcm so faster-whisper bypasses PyAV metadata_errors."""
    return ffmpeg_pcm.decode_audio_16k_mono_f32(audio_path)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("audio", nargs="?"); ap.add_argument("out")
    ap.add_argument("--model", default=None); ap.add_argument("--lang", default="ar")
    ap.add_argument("--compute-type", default=None); ap.add_argument("--device", default="auto")
    ap.add_argument("--allow-cpu-fallback", action="store_true", help="Allow CPU medium fallback when CUDA/VRAM is unavailable (tests only)")
    ap.add_argument("--threads", type=int, default=max(1, (os.cpu_count() or 2) - 1)); ap.add_argument("--prompt", default="")
    ap.add_argument("--beam", type=int, default=5)
    ap.add_argument("--from-byte-offsets", help="Remap a provider JSON whose word offsets are UTF-8 bytes, then write OUT.raw.json")
    a = ap.parse_args()
    if a.from_byte_offsets:
        payload = json.loads(Path(a.from_byte_offsets).read_text(encoding="utf-8"))
        mapped = ingest_caption_words(payload)
        with open(a.out, "w", encoding="utf-8") as fh:
            json.dump(mapped, fh, ensure_ascii=False, indent=1)
        print("byte offsets remapped ->", a.out)
        return
    if not a.audio:
        raise SystemExit("transcribe_words: AUDIO.wav is required unless --from-byte-offsets is set")
    prof = pick(a.device, a.model, a.compute_type); a.model, a.compute_type, a.device = prof["model"], prof["compute_type"], prof["device"]
    explicit_device = any(arg == "--device" or arg.startswith("--device=") for arg in sys.argv[1:])
    if a.device == "cpu" and not explicit_device and not a.allow_cpu_fallback and house_standards.is_strict_gpu_mode():
        raise SystemExit(
            f"transcribe_words: GPU unavailable/busy ({prof.get('reason', 'no CUDA')}) and silent CPU fallback is refused in production; "
            "use skills/transcription/scripts/transcribe.py --wait N or pass --device cpu / --allow-cpu-fallback."
        )
    with heavy_build_lock.heavy_build_lock(apply_nice=True):
        try:
            audio_f32 = decode_audio_16k_mono_f32(a.audio)
        except ffmpeg_pcm.AudioDecodeError as exc:
            print(f"ERROR: failed to decode {a.audio}: {exc}", file=sys.stderr)
            raise SystemExit(2) from exc
        from faster_whisper import WhisperModel
        m = WhisperModel(a.model, device=a.device, compute_type=a.compute_type, cpu_threads=a.threads)
        segs, info = m.transcribe(audio_f32, language=a.lang, word_timestamps=True, temperature=0.0, beam_size=a.beam,
                                  vad_filter=False, condition_on_previous_text=False, initial_prompt=a.prompt or None)
        words = []
        for s in segs:
            print(f"[{s.start:.2f}-{s.end:.2f}] {s.text}")
            for w in (s.words or []):
                token = w.word.strip()
                if not token:
                    continue
                words.append({"word": token, "start": round(w.start, 3), "end": round(w.end, 3), "prob": round(w.probability, 3)})
        with open(a.out, "w", encoding="utf-8") as fh:
            json.dump({"schemaVersion": "1.0", "model": f"faster-whisper {a.model} {a.compute_type} ({a.device})", "language": a.lang, "words": words},
                      fh, ensure_ascii=False, indent=1)
        print(len(words), "raw tokens ->", a.out)


if __name__ == "__main__":
    main()
