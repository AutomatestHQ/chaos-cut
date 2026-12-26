# Caliber Duo v1.0.0 (`shared/fonts/caliber-duo/`)

Verified subset imported from `AutomatestHQ/automatest-brain@7e3674ec` (`brand/caliber-v2/fonts/`, `SPDX-License-Identifier: MIT OR OFL-1.1`).
Existing Arabic and pixel fonts in `shared/fonts/` (`Handjet`, `Press Start 2P`, `Pixelify Sans`, `IBM Plex Sans Arabic`, `IBM Plex Sans`, `IBM Plex Mono`, `fonts-manifest.json`) remain unchanged.

## Bundled Verified Files

- `CaliberDisplay-SemiBold.woff2` (`3480 B`, SHA-256 `83b6920ba5acbdad10f682b60ff8e4a8c27f4c7cea34f96962f5195db43547ec`)
- `CaliberText-Medium.woff2` (`3952 B`, SHA-256 `17bac170c7a0a3197c4520844452e5ae56e72536401a2b5cd0e386385f67b350`)
- `CaliberText-Regular.woff2` (`4832 B`, SHA-256 `6f0f5df375a4bb02c858ca0442a0f302f4a0cb47788824372b03003c928bdbe5`)
- `caliber-duo.css` (declares only the 3 verified `@font-face` rules; no remote URLs)
- `caliber-duo-font-manifest.json` (`caliber-font-manifest/v1`, includes `pendingUpstream`)

## Pending Upstream Owner Assets (`Related to #61`)

- **`CaliberDisplay-Bold.woff2` omitted (corrupt on Drive):** Drive ID `1L1TP2_GBbolctWyJ8m7n-CFrv9ADqkaK` is `3503 B` (`sha256: 61f8be32360ab158285d273a5773b129aada0bdc92cb972f8ed1bafe78a798c0`), 1 byte short of WOFF2 header/manifest `3504 B` (`d3b3cecc85144a915fd491552df144804591939157b4354d8febcc92c3b3ce31`), and fails Brotli decompression. Its `@font-face` rule is omitted from `caliber-duo.css` until a clean upload lands.
- **`.ttf` masters absent from Drive:** `CaliberDisplay-Bold.ttf`, `CaliberDisplay-SemiBold.ttf`, `CaliberText-Regular.ttf`.

Verify with:

```bash
python3 scripts/ci/check_caliber_brand.py
python3 -m unittest tests/test_caliber_duo_fonts.py
```
