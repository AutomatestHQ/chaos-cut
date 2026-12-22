# Commercial-Safe SPDX License Matrix (ChaosCut by Automatest, v4.0.0)

Strict SPDX audit covering both **source code** and **pretrained weights** for commercial Udemy courses, consulting deliverables, and monetized channels.

## 1. Approved 100% Commercial-Free Stack (29 Tools/Shaders; stock Real-ESRGAN weights reclassified below)

| Category | Tool / Model IDs | SPDX License | 6 GB VRAM Execution Profile |
| :--- | :--- | :--- | :--- |
| **Hair & Portrait Alpha** | `ben2-base`, `birefnet`, `modnet`, `vitmatte-small`, `sam2.1-tiny` | `MIT` / `Apache-2.0` | Pair `BEN2`/`BiRefNet` with `ViTMatte Small` + `7px` RGB decontamination |
| **Normals & 3D Face Mesh** | `marigold-normals-lcm`, `mediapipe-face-landmarker` | `Apache-2.0` | MediaPipe runs strictly on CPU (`0 MB` GPU VRAM, 478 landmarks) |
| **Quotient Relighting (UNUSED: relight is the locked A0 BT.709 fix; no relight model runs)** | `ic-light-sd15-fbc`, `light-a-video` | `Apache-2.0` / `OpenRAIL-M` | Low-frequency illumination ratio via guided filter (`r=12`, `35%` mix) |
| **Denoise & Pore Detail** | `oidn`, `libplacebo-cas`, `libplacebo-ewa-lanczos`, `libplacebo-oversample`, `opencolorio-v2` | `Apache-2.0` / `LGPL-2.1+` / `BSD-3-Clause` | Real faces use `Lanczos` + `character_video_denoise.py` only (`cards/aspects/upscaling-resize.md`); anime portrait 4x supersample uses shader-based `libplacebo` (`ewa_lanczos4sharpest`, 0 training data, A/B `anime-upscale-x4-spdx-2026-12-20`) |
| **Retro 4:3 B-Roll Shaders & Extras Model (Opt-in `--upscale-retro`)** | `NVScaler.glsl`, `FSR.glsl` (v1.0.2 compat rev `2623d743`), `KrigBilateral.glsl`, `krig_nis_combined.glsl` (runtime bundle), `pbrify-upscaler-dat2-v1` (neural model, `extras`, opt-in) | `MIT` / `MIT` / `LGPL-3.0-or-later` / `LGPL-3.0-or-later AND MIT` / `CC0-1.0` | Deterministic plain-text Vulkan shaders (`0` training data) in `shared/shaders/retro/` (`SHA256SUMS.txt`), loaded at runtime by LGPL-2.1+ `libplacebo`; `pbrify-upscaler-dat2-v1` (`ambientCG` + `PolyHaven V2` CC0) gated behind `--only` and `spandrel` (`#175`) |
| **Latent Lip-Sync (V2V)** | `musetalk-1.5` | `MIT` | `~4.45 GB` FP16 (`--use_float16 --batch_size 4`) on pre-baked studio plates; not live: MuseTalk off until the owner decides (owner-override only) |
| **Portrait Twin (I2V)** | `ditto-talkinghead-mediapipe`, `liveportrait-mediapipe` | `Apache-2.0` / `MIT` | Uses `mediapipe_insightface_swap.py` replacing stock `InsightFace` |
| **Voice Clone & ASR** | `chatterbox-tts`, `qwen3-tts`, `faster-whisper`, `deepfilternet3` | `MIT` / `Apache-2.0` | `Chatterbox Nano` runs at `0 GB` VRAM on CPU (`kokoro-82m` disabled due to transitive `espeak-ng` `GPL-3.0`) |
| **Local Cinema B-Roll** | `stable-diffusion-cpp`, `wan2.1-1.3b` | `MIT` / `Apache-2.0` | `--vae-on-cpu --clip-on-cpu` or `--offload_model True --t5_cpu` |

## 2. Strictly Blocked Non-Commercial, Copyleft & Dataset-Tainted Traps (27 Models / Repos + Hardware Exclusions)

- **Lip-Sync & Detectors:** `wav2lip` (LRS2 NC), `sadtalker` (rejected neural lip-sync + NC/mixed weights), `v-express` (NC weights), `insightface-buffalo_l` (academic NC), `ditto-stock-insightface`, `liveportrait-stock-insightface`, `ultralytics-yolo` (`AGPL-3.0`).
- **Face Enhancers, Matting & Relighting:** `codeformer` (`S-Lab-1.0-NC`), `gfpgan` (`NVIDIA-NC`), `rmbg-1.4`, `rmbg-2.0` (`CC-BY-NC-4.0`), `lbm-relighting` (`CC-BY-NC-4.0`), `relightvid` (`CC-BY-NC-SA-4.0`), `unirelight` (`NVIDIA-OneWay-NC`), `rvm`, `robustvideomatting` (`GPL-3.0` + NC), `ic-light-flux-dev` (`FLUX.1-dev-NC`).
- **Audio Traps:** `uvr-deecho-dereverb` (unverified model zoo), `mdx-net` (unverified model zoo), `voicefixer` (44.1 kHz vocoder drift), `facebook-denoiser` (`CC-BY-NC-4.0`).
- **Academic-Dataset-Tainted Weights (`BSD-3-Clause` code, restricted weights):** `realesrgan-x4v3` (`realesr-general-x4v3.pth`), `realesrgan-x4plus-anime-6b` (`RealESRGAN_x4plus_anime_6B.pth`). Official pretrained weights trained on `DIV2K` (academic-only), `Flickr2K` (NC research), and `OST` (ImageNet-derived); upstream `xinntao/Real-ESRGAN` issues `#1015`/`#1016`/`#1018` unresolved. Opt-in archival repro only (`--allow-unverified-dataset-weights`).
- **Retro / Video Upscaling License Traps (`#175`):** `FHD81/media-enhancement` (`NOASSERTION` closed wrapper, `reject`), `BasicVSR++` / `SPyNet` (`FlyingChairs` NC weights), `4x-UltraSharpV2` (`CC-BY-NC-SA-4.0`), `igv/FSRCNNX` (`GPL-3.0`). Hardware-excluded (not a license trap): `FlashVSR` (`>= 8 GB` VRAM OOM on 6 GB RTX 3060).
