---
name: thumbnails
description: >-
  Use when designing, picking, or QC'ing a YouTube custom thumbnail (1280x720)
  or a Shorts/Reels cover frame, including readability at 168x94, brand-mark
  integrity, and post-upload verification.
---

# Thumbnails and cover frames

## Use when
- The plan and script are approved: start thumbnail and cover drafts then, in parallel with matte and QA, and refresh them after the final render.
- Designing or exporting a custom thumbnail for a long-form YouTube video.
- Picking the cover frame for a YouTube Short, TikTok, or Reel.
- Reviewing contrast, crop, brand mark, or mixed Arabic/English typography on a cover frame before publishing.

## Long-form YouTube
- Every long-form upload gets a managed custom thumbnail.
- Size: **1280x720** (16:9). Design and review it so the headline and focal point stay readable at **168x94** (watch-page and suggested-video size).
- Use the real official brand mark file, never redrawn glyphs. Record the logo file's `sha256` when the brand mark appears in the thumbnail.
- No prices, private names, or debug/production labels on the thumbnail.
- After external upload (requires explicit owner yes naming channel and final text; Private/Unlisted first unless the owner says otherwise - Drive delivery is separate), verify `i.ytimg.com/vi/<id>/maxresdefault.jpg` returns HTTP 200 once Unlisted/Public (verify Private uploads inside Studio) and confirm visually that the served image is the custom upload rather than an auto-selected frame.

## Shorts and Reels
- YouTube Shorts desktop Studio often does not accept a custom thumbnail upload. Pick the **strongest frame** from the final render: hook title readable, face or character clear, no mid-blink, no mid-word caption, and clear of platform safe zones (`cards/aspects/framing-safe-zones.md`).
- Where a platform accepts a custom cover image, design it to remain legible at tiny feed-thumbnail sizes.
- After upload, confirm on the watch page that the chosen frame is what actually displays.

## Review
- Run a second pair of eyes on contrast, crop, and mixed Arabic/English alignment from the **exported image file**, not from the editor canvas or preview.
- Any external platform upload (even Unlisted/Private) requires explicit owner yes naming the channel and final text (private Google Drive delivery is unaffected). Keep external platform uploads **Unlisted/Private** first unless the owner explicitly says otherwise so the thumbnail and watch page can be verified before going public.

## Standard way of working

Shared invariants for every mode: [references/house/standard-way-of-working.md](../../references/house/standard-way-of-working.md). House numbers: [shared/house-standards.json](../../shared/house-standards.json).
