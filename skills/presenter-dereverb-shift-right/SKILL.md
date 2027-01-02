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

- Enable `shared/scripts/postmux_echo_gate.py` `rc=0` enforcement via `CHAOSCUT_REQUIRE_POSTMUX_ECHO=1` + `CHAOSCUT_STRICT_WPE=1` (with `POSTMUX_ECHO_TELEMETRY_JSON`) in `qa_gate.sh`, and `--check-postmux-echo` (or manifest `verify_postmux_echo: true`) in `publish_gate.py`, unless `--explicit-echo-exempt` / `EXPLICIT_NO_WPE_REASON` is passed with recorded justification.
