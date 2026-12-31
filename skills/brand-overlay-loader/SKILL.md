---
name: brand-overlay-loader
description: Use when discovering and loading optional private brand overlays in ChaosCut, falling back cleanly to neutral defaults.
---

# Brand Overlay Loader (Public Neutral Mode & Private Brain Linking)

ChaosCut ships brand-neutral by default so the public repository never embeds proprietary brand kits, personal voice/likeness assets, or private Google Drive folder IDs.

## Two Execution Modes

| Mode | When Active | What Loads | Private Repo / Google Drive Dependency |
|---|---|---|---|
| **1. Public Neutral Mode (Default)** | `CHAOSCUT_BRAND_OVERLAY`, `AUTOMATEST_BRAIN_DIR`, and `CHAOSCUT_BRAND_OVERLAY_PATH` are unset | `shared/brand/brand.json` (`Example Studio`), bundled OFL fonts, public aspect/media cards, and neutral templates | **Zero** (never reads sibling brain checkouts or private Drive assets implicitly) |
| **2. Private Overlay Mode (Opt-In)** | Any overlay variable below points to an authorized local brain checkout | Brand kit (`brand-kit.json` / `brand.json`), official SHA-256 logos, character packages, brand skills, media cards, and episode packs | Resolved strictly from the configured local brain checkout(s); Drive pull/push stays gated on `--owner-asked` |

## Environment Variables (Shared With `AutomatestHQ/chaos-engine`)
| Variable | Example | Purpose |
|---|---|---|
| `CHAOSCUT_BRAND_OVERLAY` | `/path/to/private-brain/brand/<slug>` | Explicit single brand overlay directory or brain root (highest priority). |
| `AUTOMATEST_BRAIN_DIR` | `/path/to/automatest-brain` | Root of private `AutomatestHQ/automatest-brain` clone; resolves `brand/automatest/`. |
| `CHAOSCUT_BRAND_OVERLAY_PATH` | `/path/to/automatest-brain:/path/to/retro-brain` | One or more `<private-brain>/brand/<slug>` overlay directories **or** `<private-brain>` checkout roots (auto-expanded across `brand/*`), separated by the OS path separator (`:` on Linux/macOS, `;` on Windows). Also read natively by `AutomatestHQ/chaos-engine` alongside `CHAOS_ENGINE_SKILL_OVERLAY_PATH`. |

## Resolution Order & Verification (`shared/scripts/brand_overlay.py`)
1. If `CHAOSCUT_BRAND_OVERLAY` is set and exists, load `brand-kit.json` (or `brand.json`), logos, characters, skills, and cards from that overlay (expanding `brand/*` if pointed at a brain root).
2. Otherwise, if `brand_id` is `automatest` and `AUTOMATEST_BRAIN_DIR` is set, resolve `$AUTOMATEST_BRAIN_DIR/brand/automatest`.
3. Otherwise, inspect the entries in `CHAOSCUT_BRAND_OVERLAY_PATH` (expanding any `<brain>` root to `<brain>/brand/*`) and pick the first overlay matching `brand_id` (`automatest`, `retro` / `omg`, or custom slug). Without `brand_id`, `AUTOMATEST_BRAIN_DIR` wins first, else the first entry in `CHAOSCUT_BRAND_OVERLAY_PATH`.
4. Legacy paths (`skills/<name>/SKILL.md`, `cards/media-types/<card>.md`, `shared/characters/<rig>`, `episodes/<slug>`) resolve transparently via `shared/scripts/brand_overlay_paths.py` (`legacy_path`), including `<overlay>/skills/*`, `<overlay>/from-chaos-cut/**`, and `<brain>/skills/*`.
5. If no overlay variable is set, fall back cleanly to `shared/brand/brand.json` (`Example Studio`, `_overlay_source = "neutral-default"`).
6. Versioned contract (`brand-overlay/v1`): external overlays declaring `"schema": "brand-overlay/v1"` (or loaded with `strict_schema=True` / `CHAOSCUT_BRAND_OVERLAY_STRICT=1`) are validated fail-closed against `shared/schemas/brand_overlay.v1.schema.json`, covering Caliber v2.1 dual-theme palettes, motion curves (`reducedMotionMs: 0`, `rtlLogical: true`), and RTL font mappings without embedding proprietary brand tokens in ChaosCut.
7. Check active resolution or validate an overlay manifest at any time:
   - `python3 shared/scripts/brand_overlay.py --status [--brand automatest|retro]`
   - `python3 shared/scripts/brand_overlay.py --validate /path/to/brand-kit.json [--require-caliber-v21]`
   - `python3 shared/scripts/brand_overlay.py --resolve skills/<skill-name>/SKILL.md`
