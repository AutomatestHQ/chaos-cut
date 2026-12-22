---
name: brand-overlay-loader
description: >-
  Discover and load optional private brand overlays (from private brand brain
  repositories) when producing branded videos with ChaosCut, falling back to
  neutral open-source defaults when no overlay is configured.
---

# Brand Overlay Loader (Private Brain Linking)

ChaosCut ships brand-neutral by default so the public repository never embeds proprietary brand kits, personal voice/likeness assets, or private Google Drive folder IDs.

## Environment Variables
| Variable | Example | Purpose |
|---|---|---|
| `CHAOSCUT_BRAND_OVERLAY` | `/path/to/automatest-brain/brand/automatest` | Explicit path to any brand overlay directory (highest priority). |
| `AUTOMATEST_BRAIN_DIR` | `/path/to/automatest-brain` | Root of private `AutomatestHQ/automatest-brain` clone; resolves `brand/automatest/`. |
| `CHAOSCUT_BRAND_OVERLAY_PATH` | `/path/to/private-brain/brand/<brand>` | One or more brand overlay directories, separated by the OS path separator (`:` on Linux/macOS, `;` on Windows). Each entry is the overlay directory itself, not the brain root. |

## Loading Behavior (`shared/scripts/brand_overlay.py`)
1. If `CHAOSCUT_BRAND_OVERLAY` is set and exists, load `brand-kit.json` (or `brand.json`), logos, characters, skills, and cards from that directory.
2. Otherwise, if `brand_id` is `automatest` and `AUTOMATEST_BRAIN_DIR` is set, resolve `$AUTOMATEST_BRAIN_DIR/brand/automatest`.
3. Otherwise, look through the overlay directories listed in `CHAOSCUT_BRAND_OVERLAY_PATH` and use the first one whose folder name or brand kit identifies the requested `brand_id`. Without a `brand_id`, the first listed overlay directory is used (after `AUTOMATEST_BRAIN_DIR`).
4. If no overlay is configured, fall back cleanly to `shared/brand/brand.json` (neutral placeholder defaults). Runs without an overlay still succeed with zero private dependencies.
