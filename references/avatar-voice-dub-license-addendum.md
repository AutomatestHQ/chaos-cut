# Licence addendum: anime avatar, voice clone and dub tools

Additive to `references/commercial-license-matrix.md` (updated 2026-12-20 per `#176`: stock Real-ESRGAN weights moved to `BLOCKED_MODELS` in `rog_digital_twin_runner.py`). Every row below was used in an owner-approved deliverable or a recorded blind test. Re-check weights licences before each publish.

## Approved (used, commercial use allowed)
| Tool / weights | Licence | Where used |
| :--- | :--- | :--- |
| Rhubarb Lip Sync 1.14 (bundled deps MIT / BSD / Boost) | MIT | `skills/anime-portrait-talking-rig` mouth timing, CPU |
| FFmpeg `libplacebo` Vulkan `ewa_lanczos4sharpest` | LGPL-2.1+ | default one-time x4 anime supersample (0 training data, A/B `anime-upscale-x4-spdx-2026-12-20`) |
| OpenCV | Apache-2.0 | rig layers, warps, QA |
| NumPy | BSD-3-Clause | rig, metrics |
| PyTorch | BSD-3-Clause style | TTS, LoRA training (and legacy opt-in repro only) |
| faster-whisper / Whisper weights | MIT | word times, ASR WER |
| Qwen3-TTS 1.7B (code + weights) | Apache-2.0 | fallback course voice "V" with LoRA |
| Chatterbox Nano (resemble-ai/chatterbox code commit ab55923c, weights chatterbox-nano 71ccd1d0) | MIT (code and weights) | default course English dub voice (2026-12-11); retired upstream since Aug 2026, pin the commit; inaudible Perth watermark on every output, keep it |
| Chatterbox Turbo 350M (weights chatterbox-turbo 749d1c1a) | MIT (code and weights) | tested against Nano in a blind M/N pair and rejected by the owner's ear (2026-12-11); same retired upstream status |
| DeepFilterNet3 (deepfilternet 0.5.6) | MIT / Apache-2.0 | post-denoise of the default English dub mix (attenuation limit 24 dB), owner-approved 2026-12-11 |
| PEFT (LoRA) | Apache-2.0 | adapter training |
| SpeechBrain ECAPA speaker embeddings | Apache-2.0 | voice similarity screening |
| FFmpeg / libx264 | LGPL / GPL tools | encode; produced videos are not covered |
| Pillow (measuring), matplotlib (QA plots) | HPND / PSF-style | tooling only |

## Tried and rejected for quality (licence OK, owner said no)
| Tool | Licence | Why rejected |
| :--- | :--- | :--- |
| RVC v2 voice conversion | MIT | lost blind A/B: intonation unchanged, two words less clear |
| MuseTalk-style mouth repaint on realistic footage | MIT | owner judged it very poor |

## Avoided for licence
- Stock Real-ESRGAN pretrained weights (`RealESRGAN_x4plus_anime_6B.pth`, `realesr-general-x4v3.pth`): code is `BSD-3-Clause`, but weights carry `DIV2K` (academic-only) / `Flickr2K` (NC research) / `OST` (ImageNet-derived) taint (`xinntao/Real-ESRGAN` issues `#1015`/`#1016`/`#1018`). Opt-in archival repro only (`--allow-unverified-dataset-weights`). Default anime 4x supersample uses dataset-clean `libplacebo` Vulkan `ewa_lanczos4sharpest`.
- F5-TTS weights: CC-BY-NC (code MIT). Check the weights card, not only the code.
- LivePortrait / Ditto with stock InsightFace: non-commercial face models. This repo's MediaPipe swap removes that blocker, and per owner decision 2026-12-11 neural lip-sync (`Ditto`, `LivePortrait`, `MuseTalk`, `Wav2Lip`, `SadTalker`) is **permanently disallowed for all animated, anime, and cartoon characters**; use `skills/anime-portrait-talking-rig` (`60 fps` real synthesized anime frames synchronized frame-by-frame). O12 resolved (owner 2026-12-12): for anime characters the rule is NO neural/AI lip-sync. Instead they get full 60fps high-quality frame animation whose mouth shapes match the words.

## Generated assets
- Grok Imagine portrait: owner owns output, commercial use allowed per FAQ; the acceptable-use policy forbids stripping provenance (brand guidelines mention a legible "Created with Grok" attribution). Owner decision (2026-12-14 18:40, replacing the 2026-12-07 on-screen rule): keep the original JPEG with its C2PA manifest untouched and place no visible "Created with Grok" credit anywhere (not on avatar shots, not on the end card, not burned in); every delivered render carries hidden provenance markers instead: C2PA manifest (`digitalSourceType` `trainedAlgorithmicMedia`, with the original JPEG as an ingredient), container/XMP metadata (`skills/publish-gate/scripts/embed_provenance.py`), and an invisible watermark. The platform AI-disclosure checkbox at upload stays a separate owner decision. Fallback (not chosen): Z-Image-Turbo (Apache-2.0) local redraw. Method: `skills/ai-generated-asset-provenance`.

## Open (owner decision pending)
- RobustVideoMatting: this repo blocks it as `GPL-3.0 + NC`; an earlier presenter-matting skill used it with the licence recorded. Not resolved here. (RVM blocked by owner decision 2026-12-11; route: BEN2/BiRefNet + ViTMatte, Shorts Director)
