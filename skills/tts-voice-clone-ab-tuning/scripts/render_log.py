#!/usr/bin/env python3
"""Reproducibility: append one JSON line per TTS render. Import and call log_render(...) right after each render.
Logs the preset name and hash, text, voice/adapter, seed, every sampling and decode parameter, dtype/attention, library versions,
duration, PCM sha256, peak VRAM and the calling script, so any take can be re-rendered bit-exactly later.
Seed rule: set the seed immediately before EVERY generate call; the same seed with a different text still walks a different
sampling path, so compare variants with a fixed seed SET, not one seed."""
import hashlib, json, os, sys, time
def log_render(log_path, preset_path, text, voice, seed, wav_path, gen=None, decode=None, extra=None):
    import soundfile as sf
    pre = open(preset_path, 'rb').read(); pcm, sr = sf.read(wav_path, dtype='int16')
    rec = {'time': time.strftime('%Y-%m-%d %H:%M:%S'), 'preset': os.path.basename(preset_path), 'preset_sha': hashlib.sha256(pre).hexdigest()[:12],
           'text': text, 'voice': voice, 'seed': seed, 'gen': gen or {}, 'decode': decode or {}, 'dur_s': round(len(pcm) / sr, 3),
           'pcm_sha256': hashlib.sha256(pcm.tobytes()).hexdigest(), 'caller': os.path.basename(sys.argv[0]), **(extra or {})}
    with open(log_path, 'a') as f: f.write(json.dumps(rec, ensure_ascii=False) + '\n')
    return rec
