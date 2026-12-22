# Provenance

Commercial matting allowlist for issue 265. Pins are Hugging Face 40-hex revisions already recorded in `docs/setup/models.lock.json` where present.

| Model | Revision | Licence | Peak MiB | Status |
| --- | --- | --- | --- | --- |
| ZhengPeng7/BiRefNet_lite-matting | 7eb42d5a026708c6e032cf862a071c81aaf5fbdc | MIT | 2048 | allowed |
| ZhengPeng7/BiRefNet-matting at 1024 | 0dcc78392cd6f4b4f67d0d144a8459e1e2060223 | MIT | 3277 | allowed |
| PramaLLC/BEN2 | e48a20765fb421d19dcdb0bf3cc61e802ca5ec8f | MIT | 1800 | allowed |
| PramaLLC/BEN3 | blocked | custom DINO flow-down | n/a | firewalled |
| facebookresearch/dinov3 | blocked | Meta DINO License | n/a | firewalled |
| ZhengPeng7/BiRefNet_HR-matting at 2048 | blocked | MIT weights, VRAM over cap | 5110 | firewalled |

`trust_remote_code` stays false. Production loads refuse pickle `.pth` / `.ckpt` weights.
