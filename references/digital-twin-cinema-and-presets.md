# 4-Pass `<= 4.8 GB` Digital Twin Lip-Sync, MediaPipe Swap & 6x6 Cinema Studio Optics

> **REVAMP 2026-12-11 (Level 3, history):** where this page differs from `shared/house-standards.json` or `references/house/revamp-quality-findings.md`, the house file wins: temporal denoise before sharpening, CAS 0.15 last, no LUT darkening the face, no added grain, Lanczos (not Real-ESRGAN) on real faces, DeepFilterNet3 `deep-filter --pf -a 24` (house key denoise.deepfilternet_cmd), final x264 slow/film/CRF 18 (house key encode.final.crf).

## 1. Sequential 4-Pass Digital Twin Execution (`rog_digital_twin_runner.py`)

- **Pre-Bake Studio Base Plates (`bake-plates`):** Studio-grade 8 to 12 `10-15s` presenter loops (`neutral-front`, `explain-left`, `emphasis-nod`, `listening-loop`, `closing-cta`) planned once via the 12-stage restoration planner (`restore_and_relight_presenter.py plan-12stage`). By default `bake-plates` excludes `MuseTalk 1.5 --preparation True` latent caching per owner quality verdict (`skills/avatar-realistic-musetalk-rejected/SKILL.md`); pass `--include-musetalk-latents` only with explicit owner re-approval.
- **Pass 1 - Voice Clone & Dry 16 kHz Viseme Stem (`0.0 - 3.5 GB` VRAM, exits cleanly):** `Chatterbox Nano` (CPU `0 GB`), `Chatterbox Turbo` (owner-override only: rejected by ear 2026-12-11, `--owner-override`), or `Qwen3-TTS` (`3.5 GB`, `Apache-2.0`) followed by `DeepFilterNet3 `deep-filter --pf -a 24` (house key denoise.deepfilternet_cmd) (house, REVAMP)` producing both a dry `16 kHz` mono viseme WAV and an `85/15` -14 LUFS (house key loudness.integrated_lufs) `48 kHz` master stem.
- **Pass 2 - Portrait Animation or Opt-In Lip-Sync (`4.45 - 4.60 GB` FP16 VRAM, exits cleanly):** `Ditto` (`Apache-2.0`, `4.60 GB`) / `LivePortrait` (`MIT`) on still portraits patched with CPU `MediaPipeFaceAnalysisDIY` (`0 MB` GPU VRAM). `MuseTalk 1.5` (`MIT`, `--use_float16 --batch_size 4`, `4.45 GB`) is **rejected by default for realistic footage** (`skills/avatar-realistic-musetalk-rejected/SKILL.md`) and requires explicit owner re-approval. Ditto/LivePortrait: not for anime characters (owner 2026-12-12).
- **Pass 3 - Spatial Upscale & Face Detail (`0 GB` VRAM):** `Lanczos` (`ffmpeg -vf scale=...:flags=lanczos`) + `character_video_denoise.py` / `selfie-cam-restore`; `realesr-general-x4v3` is **not used on real faces** (`cards/aspects/upscaling-resize.md`).
- **Pass 4 - Optical Finish & Final Encode (`0.40 GB` VRAM):** `libplacebo` `cas=strength=0.15` (`house key picture.sharpen_last_vf`) last, after `fftdnoiz` + 16-bit deband (no added grain: REVAMP decision), muxed to `house key encode.final` H.264 `yuv420p` + `48 kHz` AAC.

## 2. Apache-2.0 CPU MediaPipe Swap (`mediapipe_insightface_swap.py`)

Replaces non-commercial `InsightFace buffalo_l` (`det_10g.onnx` + `2d106det.onnx`) with Google's `Apache-2.0` MediaPipe 478-landmark CPU detector:
- Projects 478 3D landmarks to standard 5-point ArcFace (`468, 473, 1, 61, 291`) and 106-point 2D contour indices.
- Computes $SO(2)$ rotation + scale (`2.2x` expansion) similarity crop matrices without shear distortion, paired with inverse feathered jaw paste-back and `38%` DC-preserving high-pass mouth residual recovery.

## 3. Cinema Studio 6x6 Camera & Lens Matrix (`compile-cinema-prompt`)

6 camera bodies (`full_frame_cine_digital`, `grand_format_70mm_film`, `studio_digital_s35`, `classic_16mm_film`, `modular_8k_digital`, `large_format_vista`) x 6 cinema lenses (`compact_anamorphic`, `70s_cinema_prime`, `extreme_macro`, `creative_tilt`, `cooke_warm_prime`, `clinical_aspherical`) targeting local 6 GB `sd-cli` (`--vae-on-cpu --clip-on-cpu`) and `Wan 2.1 1.3B` (`--offload_model True --t5_cpu`).

## 4. ROG Workstation Pre-Flight & Bootstrap Spec

See `references/rog-workstation-preflight-and-twin-bootstrap.md` for measured thermal/fan-curve tuning (`powerprofilesctl set power-saver`, `asus_custom_fan_curve`), `llama-coder.service` stop/restore, `gh` HTTPS cloning, ephemeral `uvx --from yt-dlp yt-dlp`, and `uv venv --seed` MediaPipe verification.

## Owner verdict and routing note (added 2026-12-11, Course Producer)

- This is avatar family (a), `skills/avatar-realistic-digital-twin`. It is the owner's choice per deliverable, not the default.
- Recorded verdict: MuseTalk-style mouth repaint on the owner's real footage looked very poor and was rejected. Do not run Pass 2 for a deliverable unless the owner explicitly chose this route.
- For an illustrated presenter use family (b) `skills/anime-portrait-talking-rig` (approved v4); for a sprite companion use family (c) `skills/avatar-pixel-companion`.
- **Mandatory Anime & Cartoon Rule (Owner Decision 2026-12-11):** Neural lip-sync (`Ditto`, `LivePortrait`, `MuseTalk`, `Wav2Lip`, `SadTalker`) is **strictly banned on all animated, anime, and cartoon characters**. Always use `skills/anime-portrait-talking-rig` (`60 fps` real synthesized anime frames synchronized frame-by-frame with Rhubarb + `float32` verbatim word timings and `qa.py` sync-lag verification). O12 resolved (owner 2026-12-12): for anime characters the rule is NO neural/AI lip-sync. Instead they get full 60fps high-quality frame animation whose mouth shapes match the words.
