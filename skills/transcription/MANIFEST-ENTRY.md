# Manifest entry: transcription

For the skill-tree manifest (ChaosEngine/skill-tree). Self-contained folder: moving it needs only the two path constants listed under "Repo paths it reads".

| Field | Value |
| --- | --- |
| name | `transcription` |
| category | audio-speech (feeds captions, subtitles, dub, lip-sync timing) |
| owner | Shorts Director |
| reviewers | Orchestrator (test automation), Course Producer (ASR user) |
| depends on | `shared/house-standards.json` (keys `asr.*`, `workstation.thermal`, `workstation.vram`), `shared/scripts/house_standards.py` |
| soft dependency | GPU watcher `skills/gpu-watch` (contract: `references/gpu-gate-contract.md`); works without it (built-in gate) |
| used by | `word-captions-arabic-english`, `subtitle-asr-draft`, `meaning-first-dub-localization` (WER read-back), `anime-viseme-timing`, `tts-best-of-n-take-selection` |
| consumes | clean voice WAV, approved script (optional), glossary and prompt (optional) |
| produces | `words.raw.json`, `words.source.json`, `deviations.json`, ASR QA report |
| GPU | yes, gated (about 2.7 GB VRAM), CPU only on explicit `--device cpu` |
| tests | `tests/test_transcription.py` (CI, no models), `tests/test_transcription_smoke.py` (optional, `VP_ASR_SMOKE=1`) |
| Repo paths it reads | `shared/house-standards.json`, `shared/scripts/house_standards.py` |
| Router row | "Turn speech into word-timed Arabic/English text (ASR, gate, normalise, QA)" -> `skills/transcription` |
