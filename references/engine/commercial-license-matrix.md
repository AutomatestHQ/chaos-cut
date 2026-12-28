# Commercial-Safe SPDX License Matrix (ChaosCut by Automatest, v4.0.0)

Strict SPDX audit covering both **source code** and **pretrained weights** for commercial courses, client deliverables, and monetized channels.

## 1. Approved 100% Commercial-Free Stack (29 Tools/Shaders; stock Real-ESRGAN weights reclassified below)

| Category | Tool / Model | SPDX License | 6 GB VRAM Notes |
| :--- | :--- | :--- | :--- |
| **Hair & Portrait Alpha** | `ben2-base`, `birefnet`, `modnet`, `vitmatte-small`, `sam2.1-tiny` | `MIT` / `Apache-2.0` | Pair `BEN2`/`BiRefNet` with `ViTMatte Small` + `7px` RGB decontamination |
| **Normals & 3D Face Mesh** | `marigold-normals-lcm`, `mediapipe-face-landmarker` | `Apache-2.0` | MediaPipe runs strictly on CPU (`0 MB` GPU VRAM, 478 landmarks) |
| **Quotient Relighting (UNUSED: relight is the locked A0 BT.709 fix; no relight model runs)** | `ic-light-sd15-fbc`, `light-a-video` | `Apache-2.0` / `OpenRAIL-M` | Transfer low-frequency illumination ratio via guided filter (`r=12`) |
| **Denoise & Pore Detail** | `oidn`, `libplacebo-cas`, `libplacebo-ewa-lanczos`, `libplacebo-oversample`, `opencolorio-v2` | `Apache-2.0` / `LGPL-2.1+` / `BSD-3-Clause` | Real faces use `Lanczos` + `character_video_denoise.py` only (`cards/aspects/upscaling-resize.md`); anime portrait 4x supersample uses shader-based `libplacebo` (`ewa_lanczos4sharpest`, 0 training data, A/B `anime-upscale-x4-spdx-2026-12-20`) |
| **Retro 4:3 B-Roll Shaders & Extras Model (Opt-in `--upscale-retro`)** | `NVScaler.glsl`, `FSR.glsl` (v1.0.2 compat rev `2623d743`), `KrigBilateral.glsl`, `krig_nis_combined.glsl` (runtime bundle), `pbrify-upscaler-dat2-v1` (neural model, `extras`, opt-in) | `MIT` / `MIT` / `LGPL-3.0-or-later` / `LGPL-3.0-or-later AND MIT` / `CC0-1.0` | Deterministic plain-text Vulkan shaders (`0` training data) in `shared/shaders/retro/` (`SHA256SUMS.txt`), loaded at runtime by LGPL-2.1+ `libplacebo`; `pbrify-upscaler-dat2-v1` (`ambientCG` + `PolyHaven V2` CC0) gated behind `--only` and `spandrel` in GPU venv (`#175`) |
| **Latent Lip-Sync (V2V)** | `musetalk-1.5` (`TMElyralab/MuseTalk`) | `MIT` | `~4.45 GB` FP16 (`--use_float16 --batch_size 4`) on pre-baked studio plates; not live: MuseTalk off until the owner decides (owner-override only) |
| **Portrait Twin (I2V)** | `ditto-talkinghead-mediapipe`, `liveportrait-mediapipe` | `Apache-2.0` / `MIT` | Requires `mediapipe_insightface_swap.py` replacing stock `InsightFace` |
| **Voice Clone & ASR** | `chatterbox-tts`, `qwen3-tts`, `faster-whisper`, `deepfilternet3` | `MIT` / `Apache-2.0` | `Chatterbox Nano` runs at `0 GB` VRAM on CPU (`kokoro-82m` disabled due to transitive `espeak-ng` `GPL-3.0`) |
| **Local Cinema B-Roll** | `stable-diffusion-cpp` (`sd-cli`), `wan2.1-1.3b` | `MIT` / `Apache-2.0` | Fit 6 GB VRAM via `--vae-on-cpu --clip-on-cpu` or `--offload_model True --t5_cpu` |

## 2. Strictly Blocked Non-Commercial, Copyleft & Dataset-Tainted Traps (27 Models / Repos + Hardware Exclusions)

- **Lip-Sync & Face Detectors:** `wav2lip` (BBC LRS2 non-commercial dataset), `sadtalker` (rejected neural lip-sync + NC/mixed weights), `v-express` (NC weights), `insightface-buffalo_l` (`det_10g.onnx` / `2d106det.onnx` academic-only), `ditto-stock-insightface`, `liveportrait-stock-insightface`, `ultralytics-yolo` (`AGPL-3.0`).
- **Face Enhancers, Matting & Relighting:** `codeformer` (`NTU S-Lab-1.0-NC`), `gfpgan` (`NVIDIA-NC` FFHQ prior), `rmbg-1.4` / `rmbg-2.0` (`CC-BY-NC-4.0`), `lbm-relighting` (`CC-BY-NC-4.0`), `relightvid` (`CC-BY-NC-SA-4.0`), `unirelight` (`NVIDIA-OneWay-NC`), `rvm` / `robustvideomatting` (`GPL-3.0` + NC dataset), `ic-light-flux-dev` (`FLUX.1-dev-NC`).
- **Audio Traps:** `uvr-deecho-dereverb` (unverified model zoo), `mdx-net` (unverified model zoo), `voicefixer` (44.1 kHz vocoder drift), `facebook-denoiser` (`CC-BY-NC-4.0`).
- **Academic-Dataset-Tainted Pretrained Weights (`BSD-3-Clause` code, restricted weights):** `realesrgan-x4v3` (`realesr-general-x4v3.pth`) and `realesrgan-x4plus-anime-6b` (`RealESRGAN_x4plus_anime_6B.pth`). While `xinntao/Real-ESRGAN` source code is `BSD-3-Clause`, official pretrained weights were trained on `DIV2K` (ETH Zurich: academic research purpose only), `Flickr2K` (NC research), and `OST` (ImageNet-derived NC risk); upstream issues `#1015`, `#1016`, `#1018` remain unresolved. Reclassified out of default commercial profiles; opt-in archival repro only (`--allow-unverified-dataset-weights`). Use dataset-clean `libplacebo` Vulkan `ewa_lanczos4sharpest` (0 training data) for 4x anime supersample.
- **Retro / Video Upscaling License Traps (`#175`):** `FHD81/media-enhancement` (closed/no-SPDX `NOASSERTION` wrapper, `reject` in `references/house/repo-study-top10.md`), `BasicVSR++` / `SPyNet` (`FlyingChairs` research/non-commercial optical flow weights), `4x-UltraSharpV2` (`CC-BY-NC-SA-4.0`), `igv/FSRCNNX` (`GPL-3.0` copyleft shader). Hardware-excluded (not a license trap): `FlashVSR` (`>= 8 GB` VRAM OOM on 6 GB RTX 3060).
- **Blocked / Rejected Upscaler & SR Entries (`#227`, `RPX-CC-S4`):**
  - `Phhofm` scrapes (`4xBHI_dat2_real`, `4xNomosWebPhoto`, `1xDeJPG`): **BLOCKED / REJECTED** (third-party model scrapes with unstated/unverified weights redistribution rights and dataset provenance; `UNSTATED` `weights_licence` never inherits code licence).
  - `2x_Text2HD`: **BLOCKED / REJECTED** (`CC-BY-SA-4.0` copyleft/share-alike licence incompatible with clean commercial packaging + confirmed dark/less-red tint bug).
  - `Kandinsky ImageSR 2.0`: **BLOCKED / REJECTED** (`4,774 MiB` process / `5,551 MiB` whole-card tile-1 autotune spike exceeding workstation's `4,740 MiB` VRAM guard + undisclosed training dataset).
