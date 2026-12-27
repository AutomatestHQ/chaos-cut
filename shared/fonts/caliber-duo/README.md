# Caliber Duo v1.0.0 (`shared/fonts/caliber-duo/`)

Complete verified suite imported from `AutomatestHQ/automatest-brain@8357f02afd8453cc0a6086ac72e4dbbb25ba45bb` (`brand/caliber-v2/fonts/`, `SPDX-License-Identifier: MIT OR OFL-1.1`).
Existing Arabic and pixel fonts in `shared/fonts/` (`Handjet`, `Press Start 2P`, `Pixelify Sans`, `IBM Plex Sans Arabic`, `IBM Plex Sans`, `IBM Plex Mono`, `fonts-manifest.json`) remain unchanged.

## Bundled Verified Files

- `CaliberDisplay-Bold.woff2` (`3504 B`, SHA-256 `d3b3cecc85144a915fd491552df144804591939157b4354d8febcc92c3b3ce31`)
- `CaliberDisplay-SemiBold.woff2` (`3480 B`, SHA-256 `83b6920ba5acbdad10f682b60ff8e4a8c27f4c7cea34f96962f5195db43547ec`)
- `CaliberText-Medium.woff2` (`3952 B`, SHA-256 `17bac170c7a0a3197c4520844452e5ae56e72536401a2b5cd0e386385f67b350`)
- `CaliberText-Regular.woff2` (`4832 B`, SHA-256 `6f0f5df375a4bb02c858ca0442a0f302f4a0cb47788824372b03003c928bdbe5`)
- `CaliberDisplay-Bold.ttf` (`8076 B`, SHA-256 `d2bb192e105cab655f994dc8d05ffd6c05692679c4cf8ea3a56c7c1ff9d10103`)
- `CaliberDisplay-SemiBold.ttf` (`8152 B`, SHA-256 `c7505163ccbb416bfc1d366fe00483146a7d4f8127d4315f1409f775fc848871`)
- `CaliberText-Medium.ttf` (`9404 B`, SHA-256 `e6764964dd36e892f7decf14a3fcdc3b09761014796e950bb8c7bd76226e63d6`)
- `CaliberText-Regular.ttf` (`10464 B`, SHA-256 `a090ddf5f2051a67bf31ba1a3b27a580e80c64980e3b3d00f3855a20ad346891`)
- `caliber-duo.css` (declares all 4 verified `@font-face` rules; preserves `'JetBrains Mono'` mono token; no remote URLs)
- `caliber-duo-font-manifest.json` (`caliber-font-manifest/v1`, no `pendingUpstream`)

Verify with:

```bash
python3 scripts/ci/check_caliber_brand.py
python3 -m unittest tests/test_caliber_duo_fonts.py
```
