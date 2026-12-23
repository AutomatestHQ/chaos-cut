---
name: selfie-cam-restore
description: Use when restoring, character-denoising, optical delighting, colour-grading, and safely upscaling degraded front-facing selfie-cam speaker video while locking eye, brow, lip, and beard stubble detail.
---
# Selfie-Cam Speaker Video Restore, Denoise, Delight & Safe Upscale

Opt-in commercial-safe restoration pipeline for noisy, low-light, or sub-HD front-facing selfie-cam speaker takes (`INPUT_RAW.mp4`).

> **House rules & thresholds live in `shared/house-standards.json` and [`cards/aspects/`](../../cards/aspects/denoise.md):** [`denoise`](../../cards/aspects/denoise.md), [`matting-cutout`](../../cards/aspects/matting-cutout.md), [`colour-correction`](../../cards/aspects/colour-correction.md), [`colour-grading`](../../cards/aspects/colour-grading.md), [`upscaling-resize`](../../cards/aspects/upscaling-resize.md), [`voice-cleanup`](../../cards/aspects/voice-cleanup.md), [`loudness-mastering`](../../cards/aspects/loudness-mastering.md), [`encoding-delivery`](../../cards/aspects/encoding-delivery.md), [`thermal-gpu-session`](../../cards/aspects/thermal-gpu-session.md).

## Use When / Do Not Use When

- **Use when:** A raw camera-original front-facing speaker clip has indoor Bayer chroma mottle, ISO luminance speckle, overhead brow/under-eye shadows, off-line skin cast, or sub-HD scale needing clean character restoration without plastic skin smoothing or facial hallucination.
- **Do not use when:** The source is an already-rendered deliverable (`pipeline_rendered=true` triggers raw-input lock `rc=2`), a messenger re-encode needing matting (rejected per house key `matte.source`), or pre-finalized podcast/studio voiceover audio (pass `--skip-audio`).

## Hard Invariants & Safety Gates

1. **Raw-Input Lock (`rc=2`):** Ingest camera originals only; verify via [`shared/scripts/lossy_generation.py`](../../shared/scripts/lossy_generation.py) and refuse `pipeline_rendered=true`. Never overwrite the source.
2. **100% Commercial-Safe SPDX Firewall (`rc=2`):** Permits only `MIT`, `Apache-2.0`, `BSD-3-Clause`, and external `FFmpeg` CLI (`opencv-python`, `mediapipe-face-landmarker` CPU when installed, `FaceDetectorYN`/YuNet, `birefnet`, `ben2-base`, `vitmatte-small`, `deepfilternet`). Refuses `GFPGAN`, `CodeFormer`, `RestoreFormer`, `Real-ESRGAN` on real faces, `InsightFace`, `RobustVideoMatting`, `MatAnyone`, `RMBG-1.4`/`2.0`, `YOLO`, `Facebook Denoiser`, temporal grain, colored cutout rims, and single-pass `loudnorm`.
3. **Standard 4-Zone Neural Denoise vs Experimental A/B Isolation:** 4-zone masked `FastDVDnet` (`fastdvdnet-masked`, `MIT`, `docs/setup/models.lock.json#fastdvdnet`) is the default speaker restoration backend (`house key picture.character_video_denoise`), auto-fetching missing locked weights via `scripts/setup/fetch_models.py --only fastdvdnet` (set `CHAOSCUT_NO_AUTO_FETCH=1` for offline/test opt-out) and failing fast without silent CPU `dis-wiener` fallback in production (pass `--allow-cpu-fallback` or set `CHAOSCUT_ALLOW_CPU_TESTS=1` only for CPU tests). `JingyunLiang/RVRT` (`CC-BY-NC-4.0`) is banned in `FORBIDDEN_TOOLS`; `FSRCNNX`, `SPAN-x2`, `libplacebo`, and unmasked uniform `FastDVDnet` (`house key picture.video_denoise`) stay **disabled by default** and require explicit `--experimental-ab` for isolated A/B evaluation only.
4. **ROG VRAM & Thermal Guardrails:** Schedule GPU passes through [`skills/gpu-watch`](../gpu-watch/SKILL.md) (`gpusched`) honoring `house_standards.vram_limits()`, `power-saver` profile, `nice -n 10`, `-threads 7`, emergency thermal pause/abort thresholds in [`cards/aspects/thermal-gpu-session.md`](../../cards/aspects/thermal-gpu-session.md), and atomic `.part` -> `ffprobe` -> rename -> `.done` via [`shared/scripts/stage_done.sh`](../../shared/scripts/stage_done.sh).

## Pipeline Stages

1. **Stage 0 (Probe & VFR-to-CFR Lossless Conform):** Probe geometry, frame rate, and transfer; apply `house key picture.hdr_tonemap_vf` if HLG/PQ, else conform directly via `house key picture.conform_vf` to lossless `FFV1` (`yuv444p10le`, `BT.709` 4-tuple).
2. **Stage 1 (Plane-Decoupled YCbCr Chroma Annihilation):** Run 3D `fftdnoiz` primarily on `Cb/Cr` (`planes=6`) with mild `Y` stabilization (`planes=1`) before flow estimation or matting.
3. **Stage 2 (Matting & 4-Zone Semantic Character Partition):**
   - Optional matte pass reuses [`shared/scripts/stream_matte.py`](../../shared/scripts/stream_matte.py) (`BiRefNet` -> unload -> `ViTMatte-small` under `gpusched`), [`skills/matte-temporal-smoothing/scripts/alpha_temporal_ema.py`](../matte-temporal-smoothing/scripts/alpha_temporal_ema.py), [`skills/video-matting-flicker-free/scripts/alpha_cleanup.py`](../video-matting-flicker-free/scripts/alpha_cleanup.py) (`--mode holes --fill-face-holes`), and [`skills/video-matting-flicker-free/scripts/matte_flicker.py`](../video-matting-flicker-free/scripts/matte_flicker.py).
   - **Matte input invariance:** Always extract RGB PNG frames for `stream_matte.py` directly from un-blurred single-frame `00_cfr_bt709.mkv` (never from `01_chroma_clean.mkv` whose `fftdnoiz prev=1:next=1` temporal blur softens dark-on-dark motion edges and can trigger single-frame BiRefNet cutouts).
   - CPU 4-zone partitioner (`YuNet` + optional `MediaPipe` landmarks + post-temporal Sobel beard/stubble density mask) emits soft weights `W_detail + W_skin + W_torso + W_bg = 1.0`.
4. **Stage 3 (4-Zone FastDVDnet / Motion-Compensated Temporal Denoise & Pore-Coring Lock):** Prefers 4-zone spatially masked `FastDVDnet` (`fastdvdnet-masked`, auto-fetching missing `docs/setup/models.lock.json#fastdvdnet` weights via `shared/scripts/model_autofetch.py` unless `CHAOSCUT_NO_AUTO_FETCH=1`) over legacy `fftdnoiz` on speaker A-roll; fails fast in production without silent CPU `dis-wiener` fallback (`dis-wiener` 5-frame `DISOpticalFlow` + `INTER_CUBIC` + joint photometric/forward-backward occlusion gating + pure-OpenCV guided spatial filter with `0%` blur in `W_detail` + 3-frame temporal-median pore-coring lock runs only with `--allow-cpu-fallback`, `CHAOSCUT_ALLOW_CPU_TESTS=1`, `CHAOSCUT_STRICT_GPU=0`, `--device cpu`, or `--backend dis-wiener`).
5. **Stage 4 (Optical Delighting, 4-Node Skin Grade & Edge Composite):** `A0` low-frequency log-luma face delight (`house key post_light.qa`, zero synthetic rims) -> house 4-node FFmpeg grade targeting `house key picture.face_luma_target_8bit` and `house key picture.skin_hue_target_deg` -> when compositing a replacement studio background, run [`skills/matte-temporal-smoothing/scripts/light_wrap.py`](../matte-temporal-smoothing/scripts/light_wrap.py) (`--protect-dark`, neutral luma-only wrap) before finish vignette (`dither=0`).
6. **Stage 5 (Identity-Locked Upscale & Region-Weighted CAS LAST):** Lanczos spatial/chroma resize (respecting `house key camera.effective_upscale_max` unless `--input-limited` is passed) followed by AMD FidelityFX CAS blended by `W_detail / W_torso / W_skin / W_bg` and hard-capped by `house key picture.sharpen_max`.
7. **Stage 6 & 7 (Voice Clarity, Single Delivery Encode & QA Gate):** For raw camera audio, invoke [`skills/voice-cleanup-loudness/scripts/dfn_denoise.py`](../voice-cleanup-loudness/scripts/dfn_denoise.py), vocal-pocket shaping, and [`skills/loudness-mastering/scripts/master_linear.sh`](../loudness-mastering/scripts/master_linear.sh); encode once via `house key encode.final`; verify with [`scripts/selfie_restore_qa.py`](scripts/selfie_restore_qa.py).

## Usage

```bash
python3 skills/selfie-cam-restore/scripts/selfie_cam_restore.py run \
  --input INPUT_RAW.mp4 \
  --work-dir work/selfie_restore \
  --output OUTPUT_MASTER.mp4 \
  --alpha work/02_alpha_clean.mkv \
  --bg work/studio_bg.mkv

python3 skills/selfie-cam-restore/scripts/selfie_restore_qa.py \
  --raw work/selfie_restore/00_cfr_bt709.mkv \
  --restored OUTPUT_MASTER.mp4 \
  --alpha work/02_alpha_clean.mkv \
  --json output/selfie_restore_qa.json \
  --crops output/selfie_restore_crops_2x.jpg
```

## Seamless Elliptical 4-Zone Masks, Dark-Beard Anchor & O(1)-Disk CPU Failover

- **Seamless Elliptical Face/Neck Partition & Dark-Hair Luma Anchor (`Y_lin > 0.10`):** Build `W_skin` from overlapping `cv2.ellipse` face and neck regions feathered with `GaussianBlur(sigma=10..18)` rather than `cv2.rectangle` neck boxes, and gate `A0` optical delight by `smoothstep(0.06, 0.14, Y_linear)` so dark beards and hairlines never show horizontal exposure seams. Never apply bare global `hqdn3d + unsharp` on speaker footage (which sharpens dark-fabric grain); apply region-weighted `CAS` strictly LAST.
- **13x O(1)-Disk Authorized CPU Failover (`--allow-cpu-fallback`):** Pre-allocate normalized coordinate grids once per worker, apply H.264 `deblock=filter=weak:block=4` + zero-luma chroma preclean (`hqdn3d=0.0:8.0:0.0:9.5`), run `YuNet` at `360x640` (`stride=3`), quarter-res `270x480` `A0` guided illumination (`radius=9`), and causal-IIR `Y_clean[t-1]` + lookahead `Y[t+1]` `DISOpticalFlow` Wiener across 2 parallel chunk workers (`~0.70 s/frame`, `< 300 MB` scratch vs `25 GB` FFV1).
