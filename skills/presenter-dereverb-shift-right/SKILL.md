---
name: presenter-dereverb-shift-right
description: Remove room echo from presenter voice tracks, remux onto rendered videos with -c:v copy, and enforce post-mux echo QA gates. Do not use for BGM composition.
license: MIT
metadata:
  author: AutomatestHQ
  tags: [dereverb, audio-qa, postmux, remux, voiceqa]
---

# Presenter De-Reverb & Shift-Right Post-Mux QA

Suppress room slapback and late reverb tails on presenter tracks, restore `-58 dBFS` `80-7500 Hz` room tone after neural denoise, remux losslessly via `ffmpeg -c:v copy`, and verify pause-tail decay through `shared/scripts/postmux_echo_gate.py`.

## Validation Gate

- Require `shared/scripts/postmux_echo_gate.py` `rc=0` in both `qa_gate.sh` and `publish_gate.py` unless `--explicit-echo-exempt` is passed with recorded justification.
