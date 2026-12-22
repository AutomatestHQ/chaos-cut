# Matting candidates for flicker-free presenter video (checked 2026-12-12)

Licence = the repo's LICENSE file read via the GitHub API and the Hugging Face model card tag for weights.
Excluded by rule: GPL code (RobustVideoMatting) and non-commercial licences.

| # | Model / method | Code licence | Weights licence | Temporal approach | Verdict |
| --- | --- | --- | --- | --- | --- |
| 1 | BiRefNet (ZhengPeng7/BiRefNet) | MIT | MIT (HF) | none: per-frame segmentation | KEEP as coarse mask; needs temporal help (house shimmer 6.82 alone) |
| 2 | BEN2 (PramaLLC/BEN2) | MIT | MIT (HF) | none: per-frame, confidence-guided refiner | screened: ties BiRefNet as coarse mask |
| 3 | ViTMatte-small (hustvl/ViTMatte) | MIT | Apache-2.0 (HF vitmatte-small-composition-1k) | none: per-frame trimap refine | KEEP as refiner (current route) |
| 4 | SAM 2.1 (facebookresearch/sam2), tiny/small | Apache-2.0 | Apache-2.0 (HF) | memory-bank mask propagation across frames | screened: steady edges, drops a body region on one clip; re-seeding does not beat the route |
| 5 | Cutie (hkchengrex/Cutie) | MIT | GitHub release; no separate weights licence found | object-memory video segmentation | SKIPPED: weights licence not stated |
| 6 | XMem (hkchengrex/XMem) | MIT | GitHub release; verify | memory propagation (older than Cutie) | fallback only; Cutie supersedes it |
| 7 | SAMURAI (yangchris11/samurai) | Apache-2.0 | uses SAM 2 weights (Apache-2.0) | SAM 2 + motion-aware memory | optional if SAM 2 drifts on fast hands |
| 8 | MODNet (ZHKKKe/MODNet) | Apache-2.0 | Apache-2.0 | per-frame; one-frame delay trick | reference only: portrait quality below BiRefNet+ViTMatte |
| 9 | BackgroundMattingV2 (PeterL1n) | MIT | MIT | per-frame, needs a clean background plate | REJECT: needs a captured empty-room plate |
| 10 | Matte-Anything (hustvl) | MIT | depends on SAM/GroundingDINO/ViTMatte | per-image | reject as a pipeline; same parts as #3/#4 |
| 11 | MAGIC-ROTO (suryateja963) | MIT | uses SAM 3 (SAM License) | SAM 3 tracking + ViTMatte | REJECT until the SAM License is reviewed (custom Meta licence, not OSI) |
| 12 | SAM 3 (facebookresearch/sam3) | SAM License (custom) | SAM License | video tracking | HOLD: custom licence, needs owner review before use |
| 13 | MatAnyone / MatAnyone2 (pq-yang) | S-Lab License 1.0: NON-COMMERCIAL | same | consistent memory propagation | EXCLUDED (non-commercial) |
| 14 | SAM2Matting (FudanCVL) | CC BY-NC 4.0 | same | SAM 2-based video matting | EXCLUDED (non-commercial) |
| 15 | MaGGIe (hmchuong) | CC BY-NC 4.0 | same | temporal instance matting | EXCLUDED (non-commercial) |
| 16 | DEVA (hkchengrex) | CC BY-NC-SA 4.0 | same | decoupled video segmentation | EXCLUDED (non-commercial) |
| 17 | Generative Video Matting (aim-uofa/GVM) | NO LICENCE FILE (all rights reserved) | unclear | video diffusion prior | EXCLUDED (no licence) |
| 18 | RobustVideoMatting (PeterL1n) | GPL-3.0 | GPL-3.0 | recurrent ConvGRU | EXCLUDED (GPL, owner block 2026-12-11) |
| 19 | RMBG-1.4 / 2.0 (BRIA) | - | CC BY-NC / commercial paid | per-frame | EXCLUDED (repo licence audit) |
| 20 | Longpipe (HF Longpipe/longpipe) | MIT tag on HF (no repo checked) | MIT tag | ONNX, claims optical-flow smoothing | UNVETTED: new, zero downloads, provenance unknown; not used |

## Temporal stabilisers (no model licence risk: our code + OpenCV/ffmpeg)
| Method | Licence | Notes | Verdict |
| --- | --- | --- | --- |
| Motion-gated alpha EMA (house, alpha_temporal_ema.py, k 0.75) | ours | static-edge shimmer 4.20 -> 2.45 (2026-12-11) | KEEP: best stabiliser in screening |
| Optical-flow-guided alpha warp + blend (OpenCV DIS flow) | OpenCV Apache-2.0 | warp the previous alpha by flow, blend where the warp error is low | screened: worse than the EMA on every base |
| Hysteresis on the interior (hole fill from the propagated mask) | ours | kills flash frames in theory | screened: no gain over the EMA |
| Edge feather 0.6 px (house) | ours | hides sub-pixel crawl; too much = soft halo | KEEP |
