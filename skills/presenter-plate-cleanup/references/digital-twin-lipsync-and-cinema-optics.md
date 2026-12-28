# Commercial-Safe 6 GB VRAM Digital Twin, Lip-Sync, MediaPipe Swap & Cinema Studio Optics

> **REVAMP 2026-12-11 (Level 3, history):** where this page differs from `shared/house-standards.json` or `references/house/revamp-quality-findings.md`, the house file wins: temporal denoise before sharpening, CAS 0.15 last, no LUT darkening the face, no added grain, Lanczos (not Real-ESRGAN) on real faces, DeepFilterNet3 `deep-filter --pf -a 24` (house key denoise.deepfilternet_cmd), final x264 slow/film/CRF 18 (house key encode.final.crf).

## 1. Multi-Plate Pre-Baked Digital Twin Architecture (`<= 4.8 GB` Peak VRAM)

Never diffuse an entire human body from a single still image for routine episodes on 6 GB VRAM (slow multi-hour renders and color/identity drift). Instead, record **8–12 reusable 10–15s base loops** (`neutral-front`, `explain-left`, `emphasis-nod`, `listening-loop`, `explain-right`, `emphasis-gesture`, `thoughtful-pause`, `closing-cta`), master them **once** through the 12-stage Formula v8.0 commercial-free AI restoration stack (no relight rig), and (MuseTalk is owner-override only: off until the owner decides) pre-compute `MuseTalk 1.5` (`MIT`) avatar latents on disk.

### Four Sequential GPU-Unloading Passes (`digital_twin_runner.py`)

1. **Pass 1 — Voice Clone & Dry Viseme Stem (`0.0–3.5 GB` VRAM, exits on completion):**
   - Synthesize narration via `Chatterbox Nano` (`MIT`, CPU `0 GB` VRAM), `Chatterbox Turbo` (owner-override only: rejected by ear 2026-12-11), or `Qwen3-TTS` (`Apache-2.0`), then terminate the subprocess to free 100% VRAM.
   - Run `DeepFilterNet3` (deep-filter --pf -a 24 (house key denoise.deepfilternet_cmd) (house, REVAMP)) to emit **(a)** a dry `16 kHz` mono viseme-driver WAV (eliminating room reverb before Whisper/HuBERT audio encoding for crisp `P/B/M` and `F/V` lip closure) and **(b)** an `85%` wet / `15%` dry -14 LUFS` (house key loudness.integrated_lufs) (`TP <= -1.5 dBTP (house key loudness.true_peak_max_dbtp)) `48 kHz` broadcast voice master.
2. **Pass 2 — Latent Lip-Sync or Single-Portrait Motion (`4.2–4.6 GB` FP16 VRAM, exits on completion):**
   - **Video-to-Video (`MuseTalk 1.5`, `MIT`; owner-override only: off until the owner decides, `--owner-override`):** `--use_float16 --batch_size 4` over pre-baked Formula v8.0 studio plates.
   - **Photo-to-Video (`Ditto`, `Apache-2.0`):** Motion-space diffusion driving LivePortrait keypoints with `--detector mediapipe` (`MediaPipeFaceAnalysisDIY` on CPU, `0 MB` GPU VRAM). Ditto/LivePortrait: not for anime characters (owner 2026-12-12).
3. **Pass 3 — BSD-3-Clause High-Pass Lower-Face Pore & Beard Recovery (`~2.2 GB` VRAM):**
   - **Never** invoke `--face_enhance` (`GFPGAN` / `CodeFormer`) or `Real-ESRGAN` on real faces (`cards/aspects/upscaling-resize.md`: SSIM 0.935 vs Lanczos 0.966). Run `Lanczos` + `character_video_denoise.py` coherent pore-coring so eyes and rectangular eyeglasses remain sharp and identity-locked.
4. **Pass 4 — Optical Polish & Broadcast Mux (`~0.4 GB` VRAM):**
   - Apply Vulkan `libplacebo` (cas=strength=0.15 (house key picture.sharpen_last_vf) last, after `fftdnoiz` (REVAMP), 16-bit deband) (no added grain: REVAMP decision, measured) and mux the `48 kHz` `85/15` broadcast voice master (`house key encode.final`, `cards/aspects/encoding-delivery.md`).

## 2. Commercial-Safe `Apache-2.0` MediaPipe Swap for `InsightFace` (`buffalo_l`)

Stock `LivePortrait` (`src/utils/face_analysis_diy.py`) and `Ditto` (`avatar_registrar.py`) bundle `InsightFace` `buffalo_l` (`det_10g.onnx` + `2d106det.onnx`), which is restricted to non-commercial research. Replace it via `patch_ditto_liveportrait_mediapipe.sh` and `mediapipe_insightface_swap.py`:

- Pins the `Apache-2.0` MediaPipe `face_landmarker.task` (`478` 3D landmarks) to `BaseOptions.Delegate.CPU` (`0 MB` GPU VRAM).
- Maps `478` landmarks deterministically to exact `106`-point `2d106det` (`0..32` jaw contour with chin `16 -> MP 152`, iris centers `38 -> MP 468` & `88 -> MP 473`, mouth corners `52 -> MP 61` & `61 -> MP 291`, nose tip `86 -> MP 1`) and `5`-point ArcFace keypoints with bilateral mirror equivariance.
- Computes $SO(2)$ roll-canceling `2.2x` (`vy_ratio=-0.125`) similarity crop matrices (`M_o2c`, `M_c2o`) and raised-cosine + Gaussian jaw-feathered inverse paste-back (`feathered_jaw_paste_back`) with zero border seams.

## 3. Cinema Studio Camera/Lens Prompt Matrix & Frosted Active-Pill Subtitles

- **Deterministic Cinema Optics Compiler (`compile-cinema-prompt`):** Pairs virtual camera bodies (`full_frame_cine_digital`, `grand_format_70mm_film`, `studio_digital_s35`, `classic_16mm_film`, `modular_8k_digital`, `large_format_vista`) with cinema glass (`compact_anamorphic`, `70s_cinema_prime`, `extreme_macro`, `creative_tilt`, `cooke_warm_prime`, `clinical_aspherical`), focal length, and aperture into structured `sd-cli` (`stable-diffusion.cpp`) or `Wan 2.1 1.3B` local 6 GB VRAM commands.
- **Word-Level Frosted-Pill Subtitles (`emit-active-pill-captions` + `ActivePillCaption.tsx`):** Converts `faster-whisper` word-level JSON timestamps into 2–4 word frosted-glass translucent pills (`rgba(16, 20, 28, 0.84)`, `backdrop-filter: blur(12px)`) with spring-popped `1.08x` `#FFD54F` active word highlights and automatic RTL Arabic / LTR English direction detection.
