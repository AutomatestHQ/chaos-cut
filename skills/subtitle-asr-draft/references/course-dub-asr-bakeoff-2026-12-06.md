# Course-Dub ASR Bake-Off & Source Plumbing Lessons (2026-12-06)

Measured comparison on a 30 s Egyptian-Arabic + English technical lecture sample from the `course-dub` plumbing run, feeding [`SKILL.md`](../SKILL.md) and [`cards/aspects/captions-ar-en.md`](../../../cards/aspects/captions-ar-en.md).

## 1. 6-Model Code-Switching Bake-Off (30 s Sample)
| Model / Config | Outcome on Mixed Arabic + English | Key Failure or Win |
|---|---|---|
| `faster-whisper large-v3` (no prompt) | **Rejected** | Silently **translated** English closing ("Okay? Good job. You have bragging rights.") into broken Arabic (`لديك أرواح تفرح`). |
| `faster-whisper` turbo | **Rejected** | Dropped trailing English sentences (`ايه? ايه? انا شكرا`). |
| `Qwen3-ASR-1.7B` | **Rejected** | Hallucinated Spanish (`mismo.`) and corrupted Arabic phrases into pseudo-English (`The daragan of Sah`). |
| `Seif-Eldeen/whisper-medium-arabic-codeswitched-ct2` | **Usable baseline** | Preserved inline English clauses (`is not the most important thing...`, `now it's up to you`, `screenshot`) inside Arabic sentences. |
| `faster-whisper large-v3` + dialect & glossary `initial_prompt` | **Usable fallback** | Preserved English phrases that the unprompted run dropped or mistranslated. |
| RAWI `qwencleo-asr` (2026-12-11 trial) | **Usable draft (text-only)** | Preserved Latin terms (`WER ~0.20`), but emits no timestamps or punctuation; merge word times from Whisper. |

## 2. Plumbing Source & Hardware Lessons
- **Source selection:** An early YouTube Arabic clip gave poor Egyptian-Arabic ASR for pipeline plumbing; a local 1080p Zoom recording (`1920x1070`) produced clean speech segments. Always keep plumbing test references (`v0-B-long-33s`) strictly separate from the production cloning reference (`ref/c09.wav`).
- **Thermal safety during CPU ASR:** A subsequent heavy CPU ASR pass hit `Tctl 97 C` and had to be aborted immediately (`course-dub/ROLLBACK.md`, 2026-12-11). Always run heavy ASR/TTS passes under `shared/scripts/rog_gpu_job.sh` / `thermal_watch.sh` (`rog.thermal.*`) and prefer GPU `int8_float16` (`asr.gpu.*`).
