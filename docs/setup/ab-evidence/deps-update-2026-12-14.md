# Dependency update A/B evidence (2026-12-14)

Owner ask (pt176u): update every entry the weekly report flagged and keep the repo in sync. All runs on the GPU workstation (RTX 3060 Laptop 6 GB, driver 595.112.07) through gpusched, fans at 100 % during jobs. New venvs and node_modules only; the old ones stay as the A side and as rollback. Raw logs and outputs: `~/ai/deps-update-2026-12-14/` on the GPU workstation (`logs/`, `ab/`, `remotion-*/`, `gitleaks/`).

| Entry | Old | New | Test | Result |
|-|-|-|-|-|
| ctranslate2 | 4.9.2 | 4.9.3 | transcribe.py large-v3 int8_float16 on CUDA, 40 s English + 35 s Arabic, 2 runs each; again inside the combined cu13 media-gpu venv | 157 + 81 words, text and every timestamp identical (WER 0, drift 0 ms); warm wall 8.9 vs 9.4 s (en); peak VRAM 2199 vs 2423 MiB (en), 2295 vs 2487 MiB (ar) |
| fonttools | 4.65.0 | 4.69.1 | tests.test_typography (21), brand_typography_check on 4 kits, caption_typography_check on 7 fixture specs, table dump of 9 repo fonts | all outputs and exit codes byte-identical |
| gitleaks | 8.24.3 | 8.30.1 | official release checksum, scan of the checkout, control scan of a bare mirror with all refs with and without .gitleaksignore | 0 findings both; control: the one reviewed false positive is found without the ignore and suppressed with it, on both versions. CI now also pins the tarball sha256 |
| torch / torchaudio / torchvision / transformers (media-gpu) | 2.6.0+cu124 / 2.6.0 / 0.21.0 / 5.2.0 | 2.15.0+cu132 / 2.11.1 / 0.29.2 / 5.27.1 | ctc_align.py en + ar, stream_matte.py (BiRefNet + ViTMatte) on 6 presenter frames, GPU | CTC word times identical (157 en, 81 ar); matte alpha PSNR >= 73.6 dB, mean diff <= 0.0009/255, <= 0.0065 % pixels differ by > 2/255; CTC ar 11.5 vs 13.2 s, VRAM 2081 vs 2413 MiB; matte 18.1 vs 18.7 s, 3173 vs 3181 MiB |
| cuda-runtime (media-gpu) | 12.4 (cu124) | 13.2 (cu13 PyPI wheels) | same as above; ctranslate2 on CUDA in the same venv with no LD_LIBRARY_PATH | works, identical ASR output |
| nvidia-ml-py | 12.575.51 | 13.620.70 | raw pynvml calls + skills/gpu-watch gpuwatch.device.detect() | identical answers |
| remotion + @remotion/* , react, react-dom, @types/react, typescript | 4.0.548, 19.2.0, 19.2.2, 5.9.3 | 4.0.549, 19.3.1, 19.3.3, 7.0.2 | template typecheck + compositions, Handjet opener project stills (5) and a 60-frame clip with SFX, camera-fx goldens | stills SSIM 1.0 / PSNR inf, clip video and audio md5 equal, goldens equal. TS 7 needed `types: ["node"]` in the template tsconfig (TS 6+ no longer auto-includes @types); passes on 5.9.3 too |

Held back:
- Nano venv torch 2.6.0 / torchaudio 2.6.0 / transformers 5.2.0: chatterbox-tts 0.1.7 pins exactly these on Python < 3.14, and a TTS change would need the owner's blind ear A/B. Unchanged.
- earshot: no newer release. The report's 1.2.2 is the unrelated PyPI project `earshot` (pykeio voice activity detection); Leonxlnx/earshot's latest release is still v1.0.0. check_updates.py now checks the GitHub source for git-installed Python entries.
- realesrgan-x4plus-anime-6b: Real-ESRGAN v0.3.0 (2022) ships no files; the anime 6B weights exist only in v0.2.2.4. check_updates.py now ignores a newer release that does not ship the pinned file.

Records: `docs/setup/ab-records/*-2026-12-14.json` (method benchmark_regression, result pass).
