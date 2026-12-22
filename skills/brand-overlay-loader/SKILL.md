---
name: brand-overlay-loader
description: >-
  Discover and load optional private brand overlays (such as automatest-brain
  or omg-brain) when producing branded videos with ChaosCut, falling back to
  neutral open-source defaults when no overlay is configured.
---

# Brand Overlay Loader (Private Brain Linking)

ChaosCut ships brand-neutral by default so the public repository never embeds proprietary brand kits, personal voice/likeness assets, or private Google Drive folder IDs.

## Environment Variables
| Variable | Example | Purpose |
|---|---|---|
| `CHAOSCUT_BRAND_OVERLAY` | `/path/to/automatest-brain/brand/automatest` | Explicit path to any brand overlay directory (highest priority). |
| `AUTOMATEST_BRAIN_DIR` | `/path/to/automatest-brain` | Root of private `AutomatestHQ/automatest-brain` clone; resolves `brand/automatest/`. |
| `OMG_BRAIN_DIR` | `/path/to/omg-brain` | Root of private `AutomatestHQ/omg-brain` clone; resolves `brand/omg/`. |

## Loading Behavior (`shared/scripts/brand_overlay.py`)
1. If `CHAOSCUT_BRAND_OVERLAY` is set and exists, load `brand-kit.json` (or `brand.json`), logos, characters, skills, and cards from that directory.
2. Otherwise, if `brand_id` is `automatest` and `AUTOMATEST_BRAIN_DIR` is set, resolve `$AUTOMATEST_BRAIN_DIR/brand/automatest`.
3. Otherwise, if `brand_id` is `retro` and `OMG_BRAIN_DIR` is set, resolve `$OMG_BRAIN_DIR/brand/omg`.
4. If no overlay is configured, fall back cleanly to `shared/brand/brand.json` (neutral placeholder defaults). Runs without an overlay still succeed with zero private dependencies.
