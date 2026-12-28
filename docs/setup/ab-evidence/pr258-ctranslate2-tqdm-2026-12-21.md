# Pull request 258 dependency check (2026-12-21)

Owner ask: update the shift-left version locks so pull request 258 can accept its updates, then merge when green.

Runs were on the GPU workstation through the GPU queue. Each ctranslate2 side used its own Python environment. tqdm stayed 4.70.1 during the speech check, so only ctranslate2 changed. The locked large-v3 model was the verified local copy. Raw log: `~/ai/pr258-ab/logs/asr_ab.log`.

| Entry | Old | New | Test | Result |
|-|-|-|-|-|
| ctranslate2 | 4.9.3 | 4.9.4 | transcribe.py large-v3 int8_float16 on CUDA, 40 s English plus 35 s Arabic, 2 runs each | 125 plus 72 words, text and every timestamp identical. Peak VRAM 2119 MiB English and 2279 MiB Arabic on 4.9.4. |
| tqdm | 4.70.1 | 4.70.2 | import and a fixed 5-step progress bar | same bar text. Nano freeze stays 4.70.1. |

Wall times are not used as the pass mark. The laptop CPU was busy, and the second runs took 24.48 s and 24.72 s on English.

Records: `docs/setup/ab-records/ctranslate2-4.9.4-2026-12-21.json` and `docs/setup/ab-records/requirements-lock-ctranslate2-4.9.4-tqdm-4.70.2-2026-12-21.json`.
