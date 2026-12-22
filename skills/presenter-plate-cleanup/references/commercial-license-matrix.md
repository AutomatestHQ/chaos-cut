# Commercial-Safe Open-Source AI Video Restoration & Relighting License Matrix

Strict SPDX license audit covering both **source code** and **pretrained model weights** for commercial video production, client work, monetized YouTube/TikTok channels, and commercial courses.

## 1. Approved 100% Commercial-Free Stack (`MIT` / `Apache-2.0` / `BSD-3-Clause` / `LGPL-2.1`)

| Stage / Capability | Tool or Model | Code License | Weights / Engine License | 6 GB VRAM Execution Notes |
| :--- | :--- | :--- | :--- | :--- |
| **Dense Surface Normals & Intrinsic Albedo/Shading** | **Marigold (LCM Normals / Depth / IID)** (`prs-eth/Marigold`) | `Apache-2.0` | `Apache-2.0` | Run 1-4 step LCM normal estimation (~2.6 GB FP16 VRAM) for flicker-free 2.5D PBR relighting. |
| **478-Point 3D Facial Mesh & Pose Normals** | **MediaPipe Face Landmarker** (`google-ai-edge/mediapipe`) | `Apache-2.0` | `Apache-2.0` (`3.8 MB`) | Real-time CPU/GPU 3D face orientation and eye/glasses ROI masking (< 100 MB RAM). |
| **Background-Conditioned Diffusion Relighting (UNUSED: relight is locked A0 BT.709 fix)** | **IC-Light (SD1.5 `fbc` / `fc`)** (`lllyasviel/IC-Light`) | `Apache-2.0` | `CreativeML OpenRAIL-M` (commercial permitted) | Legacy licence entry only; no relight model runs in REVAMP (`A0` BT.709 delight). |
| **Temporally Consistent Video Relighting (UNUSED: locked A0 BT.709 fix)** | **Light-A-Video** & **Relit-LiVE** | `Apache-2.0` | `Apache-2.0` (with SD1.5 OpenRAIL-M backbone) | Legacy licence entry only; no relight model runs. |
| **Confidence-Guided Foreground Matting** | **BEN2 Base** (`PramaLLC/BEN2`) | `MIT` | `MIT` (`BEN2_Base.pth` / ONNX) | High-precision hair and glasses temple cutouts at 1024px (~1.8 GB VRAM). |
| **High-Res Dichotomous Segmentation** | **BiRefNet / BiRefNet_lite** (`ZhengPeng7/BiRefNet`) | `MIT` | `MIT` | `BiRefNet_lite` runs fast on 6 GB VRAM with clean shoulder and curl boundaries. |
| **Real-Time Portrait Video Matting** | **MODNet** (`ZHKKKe/MODNet`) | `Apache-2.0` | `Apache-2.0` (official portrait checkpoints) | Fast trimap-free portrait alpha stream; pair with Guided Filter + `ViTMatte` hair refinement. |
| **Trimap Hair-Strand Alpha Refinement** | **ViTMatte Small** (`hustvl/ViTMatte`) | `Apache-2.0` | `Apache-2.0` | Refines `6px-12px` Morphological erosion/dilation unknown hair bands to sub-pixel strands. |
| **Temporal Video Object & Mask Tracking** | **SAM 2.1 Tiny / Base+** (`facebookresearch/sam2`) | `Apache-2.0` | `Apache-2.0` | Locks temporal mask consistency across fast hand gestures (note: SAM 3 uses a custom Meta license; prefer SAM 2.1 for pure Apache-2.0). |
| **Feature-Guided Linear HDR AI Denoising** | **Intel Open Image Denoise (`OIDN`)** (`OpenImageDenoise/oidn`) | `Apache-2.0` | `Apache-2.0` | Academy Award-winning U-Net denoiser accepting `albedo` + `normal` buffers to preserve pores. |
| **Super-Resolution (Shader-Only Default)** | **libplacebo (`vf_libplacebo` EWA Lanczos / CAS)** | `LGPL-2.1+` / `MIT` | Pure Vulkan GLSL shaders (0 training data) | Default 4x anime supersample (`upscale_x4.py`, `ewa_lanczos4sharpest`) and non-face detail; stock `Real-ESRGAN` pretrained weights moved to Section 2 (`DIV2K`/`Flickr2K`/`OST` taint). |
| **Temporal Video Super-Resolution** | **SeedVR2** (`extras` research only) | `Apache-2.0` | `Apache-2.0` | `BasicVSR++`/`SPyNet` (`FlyingChairs`) and `FlashVSR` (`>= 8 GB` OOM on 6 GB RTX 3060) moved to Section 2 (`#175`). |
| **Retro 4:3 B-Roll Shaders & Opt-in CC0 Neural Model (`--upscale-retro`)** | **`NVScaler.glsl`**, **`FSR.glsl`** (v1.0.2 compat rev `2623d743`), **`KrigBilateral.glsl`**, **`krig_nis_combined.glsl`** (runtime bundle), **`libplacebo oversample`**, **`pbrify-upscaler-dat2-v1`** (neural model, `extras`, opt-in) | `MIT` / `LGPL-3.0-or-later` / `LGPL-3.0-or-later AND MIT` / `CC0-1.0` | `0` training data (plain-text shaders) / `CC0-1.0` (`pbrify-dat2`) | Deterministic Vulkan shaders in `shared/shaders/retro/` (`SHA256SUMS.txt`). `pbrify-upscaler-dat2-v1` (`ambientCG + PolyHaven V2` CC0) requires `--only` and `spandrel` in GPU venv (`#175`). |
| **Vulkan GPU CAS, Tone-Mapping & Debanding** | **libplacebo (`vf_libplacebo`) + FidelityFX CAS** | `LGPL-2.1+` / `MIT` | Pure Vulkan GLSL compute shaders | 200+ fps GPU contrast-adaptive sharpening, `KrigBilateral` chroma upscaling, 16-bit debanding. |
| **Studio Color Management & ACES 2.0** | **OpenColorIO v2 (`OCIO`)** | `BSD-3-Clause` | `BSD-3-Clause` | Academy standard scene-linear Rec.2020 / ACEScg color transforms and `.cube`/`.clf` baking. |
| **Perceptual Speech Enhancement (48 kHz)** | **DeepFilterNet / DeepFilterNet3** (`Rikorose/DeepFilterNet`) | `MIT OR Apache-2.0` | `MIT OR Apache-2.0` | Rust `deep-filter` CLI with deep-filter --pf -a 24 (house key denoise.deepfilternet_cmd) (house, REVAMP) and `88/12` wet/dry studio voice parallel mix. |

## 2. Strictly Excluded Non-Commercial & Copyleft Traps (DO NOT USE)

| Tool or Model | License Restriction | Exact Commercial Risk & Replacement |
| :--- | :--- | :--- |
| **CodeFormer** | `NTU S-Lab License 1.0` | **Non-commercial only.** Replace with `Lanczos` + `character_video_denoise.py` coherent pore-coring lock (never `Real-ESRGAN` on real faces). |
| **GFPGAN (`--face_enhance`)** | `Apache-2.0` code, **NVIDIA Source Code License-NC** face-prior weights | Pretrained StyleGAN2-FFHQ component carries non-commercial terms. Banned on all faces. |
| **BRIA RMBG-1.4 & RMBG-2.0** | `CC-BY-NC-4.0` / Bria Commercial License | **Non-commercial weights** without paid Bria enterprise contract. Replace with `BEN2 Base` (`MIT`) or `BiRefNet` (`MIT`). |
| **LBM Relighting (`jasperai/LBM_relighting`)** | `CC-BY-NC-4.0` | **Non-commercial only.** Replace with neutral ffmpeg `A0` shadow-only delight (`selfie-cam-restore`). |
| **RelightVid & NVIDIA UniRelight** | `CC-BY-NC-SA-4.0` / `NVIDIA OneWay-NC` | **Non-commercial only.** Replace with neutral ffmpeg `A0` gain only (no relight rig). |
| **RobustVideoMatting (`RVM`)** | `GPL-3.0` code + `VideoMatte240K` NC dataset restrictions | Viral GPL-3.0 copyleft + non-commercial training weights. Replace with `MODNet` (`Apache-2.0`), `BEN2` (`MIT`), or `BiRefNet` (`MIT`) + optical-flow EMA. |
| **IC-Light v2 (FLUX.1-dev variants)** | `FLUX.1 [dev] Non-Commercial License` | FLUX.1-dev weights prohibit commercial outputs without separate licensing. Use neutral ffmpeg `A0` gain only (no relight rig). |
| **Ultralytics YOLOv8/v11/v12** | `AGPL-3.0` | Viral AGPL-3.0 unless enterprise-licensed. Use `MediaPipe` (`Apache-2.0`) or `SAM 2.1` (`Apache-2.0`) for face/person localization. |
| **Stock Real-ESRGAN Weights (`realesr-general-x4v3`, `RealESRGAN_x4plus_anime_6B`)** | `BSD-3-Clause` code; **academic-dataset-tainted weights** (`DIV2K`/`Flickr2K`/`OST`) | ETH Zurich `DIV2K` is academic research only; upstream `xinntao/Real-ESRGAN` issues `#1015`/`#1016`/`#1018` unresolved. Opt-in archival repro only (`--allow-unverified-dataset-weights`). Use `libplacebo` Vulkan `ewa_lanczos4sharpest` (0 training data). |
| **Retro / Video Upscaling Traps & Hardware Exclusions (`#175`)** | `FHD81/media-enhancement` (`NOASSERTION` closed wrapper), `BasicVSR++`/`SPyNet` (`FlyingChairs` NC weights), `4x-UltraSharpV2` (`CC-BY-NC-SA-4.0`), `igv/FSRCNNX` (`GPL-3.0`); hardware-excluded: `FlashVSR` (`>= 8 GB` VRAM OOM) | License-blocked (closed/NC/copyleft) or hardware-excluded on 6 GB RTX 3060 (`FlashVSR`). Use `shared/shaders/retro/` (`NVScaler.glsl`, `FSR.glsl` v1.0.2, `KrigBilateral.glsl`, `krig_nis_combined.glsl`, `libplacebo oversample`) or opt-in CC0 neural model `pbrify-upscaler-dat2-v1`. |


## 3. Digital Twin, Lip-Sync, Voice Cloning & Local Cinema Optics Matrix (`< 4.8 GB` Peak VRAM)

| Stage / Capability | Approved Commercial-Free Tool | SPDX License | 6 GB VRAM Execution & Mandatory Guardrails |
| :--- | :--- | :--- | :--- |
| **Video-to-Video Latent Lip-Sync** | **MuseTalk 1.5** (`TMElyralab/MuseTalk`; owner-override only, off until the owner decides) | `MIT` | ~3.8–4.5 GB FP16 (`--use_float16 --batch_size 4`). Pre-bake Formula v8.0 studio plates once via `realtime_inference --preparation True`. |
| **Photo-to-Twin Full Head Motion** | **Ditto** (`antgroup/ditto-talkinghead`) + **MediaPipe Swap** | `Apache-2.0` | ~4.2–4.6 GB FP16/TensorRT. **Must** replace stock `InsightFace` `buffalo_l` cropper with `mediapipe_insightface_swap.py` (`Apache-2.0`, CPU `0 MB` VRAM). |
| **Expression & Micro-Acting Retargeting** | **LivePortrait** (`KlingAIResearch/LivePortrait`) + **MediaPipe Swap** | `MIT` + `Apache-2.0` | ~3.5–4.5 GB FP16. **Must** replace `src/utils/face_analysis_diy.py` (`InsightFace`) with `MediaPipeFaceAnalysisDIY`. |
| **Zero-Shot Voice Cloning & Neural TTS** | **Chatterbox Nano** (`MIT`; Turbo is owner-override only, rejected by ear 2026-12-11), **Qwen3-TTS** (`Apache-2.0`), **Kokoro-82M** (`Apache-2.0`) | `MIT` / `Apache-2.0` | `Chatterbox Nano` & `Kokoro-82M` run on CPU (`0 GB` VRAM); exit TTS subprocess before Pass 2 video inference and clean visemes via `DeepFilterNet3 `deep-filter --pf -a 24` (house key denoise.deepfilternet_cmd) (house, REVAMP)`. |
| **Cinema Optics B-Roll & Cutaways** | **stable-diffusion.cpp** (`sd-cli`) & **Wan 2.1 1.3B** | `MIT` / `Apache-2.0` | Fit 6 GB VRAM with `--vae-on-cpu --clip-on-cpu` (`sd-cli`) or `--offload_model True --t5_cpu` (`Wan 2.1 1.3B`). Note: `WanGP` wrapper uses *WanGP Community License 2.0* (commercial output sales permitted with attribution; hosted SaaS resale restricted). |
| **BANNED Lip-Sync / Detector Traps** | **Wav2Lip**, **V-Express**, stock **InsightFace `buffalo_l`** | **Non-Commercial Only** | `Wav2Lip` (BBC LRS2 NC restriction), `V-Express` (NC weights), and `InsightFace buffalo_l` (`det_10g.onnx`/`2d106det.onnx` academic-only) are **strictly blocked**. |
