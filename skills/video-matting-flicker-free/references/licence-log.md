# Licence log: models and tools used by video-matting-flicker-free (checked 2026-12-12)

Rule: commercial-safe only. GPL, non-commercial, no-licence and custom licences are excluded (see candidates.md for the excluded list). Licence = HF model card tag via the HF API and the repo LICENSE file via the GitHub API.

| Model / tool | Used for | Code licence | Weights licence | Revision actually run |
|---|---|---|---|---|
| BiRefNet (ZhengPeng7/BiRefNet) | coarse mask (A0, A6 seeds) | MIT | MIT (HF tag) | e2bf8e4460fc8fa32bba5ea4d94b3233d367b0e4 |
| ViTMatte-small (hustvl/vitmatte-small-composition-1k) | refiner (all arms) | MIT | Apache-2.0 (HF tag) | 6a58ad7646403c1df626fbd746900aec7361ea1d |
| BEN2 (PramaLLC/BEN2) | coarse mask arm A1 (screened, not the route) | MIT | MIT (HF tag) | e48a20765fb421d19dcdb0bf3cc61e802ca5ec8f |
| SAM 2.1 hiera-small (facebook/sam2.1-hiera-small) | propagated mask arms A2, A6 (screened, not the route) | Apache-2.0 | Apache-2.0 (HF tag) | ee5bba1d82bb8749febdf90f45e84b687142ba03 |
| YuNet 2023mar (opencv_zoo, face_detection_yunet_2023mar.onnx) | per-frame face box for the face gates | MIT (models/face_detection_yunet/LICENSE) | MIT | sha256 8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4 |
| OpenCV (DIS optical flow, remap, distance transform) | flow experiment, clean-up, metrics | Apache-2.0 | n/a | |
| transformers, torch, numpy | model loading and metrics | Apache-2.0, BSD-3, BSD-3 | n/a | |
| ffmpeg / x264 / x265 | decode, FFV1, encodes (external tools, not linked into the repo) | LGPL/GPL builds, run as separate processes | n/a | |

Not used (blocked): RobustVideoMatting (GPL-3.0), MatAnyone, SAM2Matting, MaGGIe, DEVA (non-commercial), RMBG, GVM (no licence), SAM 3 (custom licence, owner review needed), Cutie (weights licence not stated, skipped). BiRefNet and ViTMatte hashes are pinned in shared/models-manifest.json.
