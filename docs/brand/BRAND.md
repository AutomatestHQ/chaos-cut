# ChaosCut Identity - Caliber Design System v2.0

**ChaosCut** (*by [Automatest](https://www.automatest.org/)*) uses the **Caliber Design System v2.0** (`data-geometry="caliber-v1"`) across the Automatest and Chaos engineering suites.

The **ChaosCut** emblem is the **Split-Frame Razor**: an upper-left **Deep Navy (`#00335C`)** 16:10 cinema L-frame and lower-right **Anodized Titanium (`#526378`)** 16:10 cinema L-frame sliced diagonally by a **Cyber Garnet (`#C4162A`)** 45-degree razor cut blade on a universal **Calm Canvas (`#FFFFFF`)** tile.

## Color-Partition Law (Binding)

| Token | Hex | Contrast on `#FFFFFF` | Binding Scope |
| --- | --- | --- | --- |
| Calm Canvas | `#FFFFFF` | - | Universal opaque icon tile (`1px #CBD5E1` keyline on light surfaces) |
| Tile Keyline | `#CBD5E1` | - | Light-surface tile border and `favicon.svg` stroke |
| Deep Navy | `#00335C` | `12.90:1` AAA | Shared structural steel across Automatest, SHAFT, ChaosEngine, ChaosControl, ChaosTerminal, ChaosCut |
| Krypton Sapphire | `#005596` | `7.66:1` AAA | **Automation Signature - strictly exclusive to `SHAFT` emblems and the parent `Automatest` logo mark (`0%` in any `Chaos*` mark; non-SHAFT Automatest UI, Remotion, and templates use Deep Navy `#00335C` under Caliber v2.1)** |
| Cyber Garnet | `#C4162A` | `6.01:1` AA | **AI Signature - strictly exclusive to `Chaos*` products and parent `Automatest` (`0%` in `SHAFT`)** |
| Anodized Titanium | `#526378` | `6.15:1` AA | Chaos secondary machined metal (`0%` in `SHAFT` or `Automatest`) |
| Stealth Obsidian | `#0F172A` | `17.85:1` AAA | Dark canvas background and `ChaosHub` Variant 1 swept armored wings |

## Asset map

| Asset | Use |
| --- | --- |
| [`symbol-primary.svg`](symbol-primary.svg) | Canonical `caliber-v1` ChaosCut Split-Frame Razor mark on `#FFFFFF` tile |
| [`lockup-light.svg`](lockup-light.svg) | Horizontal lockup on Calm Canvas (`#FFFFFF`) with `#CBD5E1` keyline |
| [`lockup-dark.svg`](lockup-dark.svg) | Horizontal lockup on Stealth Obsidian (`#0F172A`) with `#FFFFFF`-plated tile |
| [`chaoscut-lockup-light.svg`](chaoscut-lockup-light.svg) | Legacy-path alias (byte-identical to `lockup-light.svg`) |
| [`chaoscut-lockup-dark.svg`](chaoscut-lockup-dark.svg) | Legacy-path alias (byte-identical to `lockup-dark.svg`) |
| [`favicon.svg`](favicon.svg) | Light browser tab icon (`#FFFFFF` + `#CBD5E1` keyline, mirrored to Remotion Studio `public/favicon.svg`) |
| [`chaoscut-hero.svg`](chaoscut-hero.svg) | Repository README hero banner (`1280x280`, reduced-motion-safe razor pulse) |
| [`chaoscut-pipeline.svg`](chaoscut-pipeline.svg) | Animated NLE / Stage-0 Pre-Conform / 4-Zone HD Remaster / Studio De-Echo diagram (`prefers-reduced-motion`) |
| [`palette.json`](palette.json) | Machine-readable Caliber v2.0 tokens (`schemaVersion: 4`) |
| [`brand-manifest.json`](brand-manifest.json) | SHA-256 and `viewBox` manifest for `docs/brand/` |

## Brand-Neutral Default & Private Overlays

ChaosCut ships strictly brand-neutral (`shared/brand/brand.json` = `Example Studio`). Production `Automatest` parent wordmarks and private brand kits load only via `CHAOSCUT_BRAND_OVERLAY`, `AUTOMATEST_BRAIN_DIR`, or `CHAOSCUT_BRAND_OVERLAY_PATH`. Locked episodes are never re-rendered (`rerender_locked_episodes: false`).

## Verification

```bash
python3 scripts/ci/check_caliber_brand.py
python3 shared/scripts/sync_official_logos.py --verify --json
python3 shared/scripts/brand_overlay.py --status
python3 shared/scripts/shift_left_preflight.py
```
