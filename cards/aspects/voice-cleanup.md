---
name: voice-cleanup
description: >-
  Use when a presenter's recorded voice needs denoise and de-reverb before editing: DeepFilterNet3 at the house strength, then the shaping chain; Demucs only for music bleed.
owns: [denoise.deepfilternet_cmd, denoise.deepfilternet_atten_lim_db, denoise.drop, denoise.podcast_atten_lim_db, denoise.scope]
owner: Shorts Director
---
# Aspect card: voice-cleanup

The ONLY place this aspect's rules and numbers live. Numbers are read from `shared/house-standards.json` (`python3 shared/scripts/house_standards.py get <key>`); cite the key, do not copy the value.

## Inputs
- Raw voice WAV (48 kHz)
- 10 s of room tone

## Params (house keys)
| Key | What |
| --- | --- |
| `denoise.deepfilternet_cmd` | the house DFN3 command |
| `denoise.deepfilternet_atten_lim_db` | attenuation cap |
| `denoise.drop` | stages removed from the chain |

## Rules
- Chain: DFN3 -> HPF 80 Hz -> cut 200-400 Hz by 2-4 dB -> 3:1 compressor (attack 10 ms, release 100 ms) -> presence +1 to +3 dB at 3-5 kHz -> de-ess 5-8 kHz on sibilants only -> master (loudness-mastering card).
- Keep room tone under J/L cuts. Generative restorers only for takes DFN3 can't save, blind A/B.

## Commands
```bash
HS="python3 shared/scripts/house_standards.py get"
$($HS denoise.deepfilternet_cmd) voice_raw.wav -o work/dfn/
python3 skills/video-qa-gate/scripts/voiceqa.py voice_raw.wav work/dfn/voice_raw.wav
python3 skills/video-qa-gate/scripts/reverbtail.py work/dfn/voice_raw.wav
```

## Do not use when
- Mastering the final mix: loudness-mastering card.
- TTS or cloned voices: the course producer's `tts-voice-clone-ab-tuning`.

## QA checks
- [ ] noise floor and reverb tail improve vs raw (`voiceqa.py`, `reverbtail.py`)
- [ ] listen to the quietest gaps: no room bed, no pumping
- [ ] 4-8 kHz balance not dulled

## Level 3 detail (scripts, templates, field lessons)
- `skills/voice-cleanup-loudness` (Demucs route, lessons)
- `shared/scripts/podcast_voice_isolator.py`
