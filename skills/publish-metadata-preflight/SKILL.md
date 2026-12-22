---
name: publish-metadata-preflight
description: >-
  Use when publish metadata (titles, descriptions, pinned comment, captions) for a finished video must be drafted and linted, and the preflight passed, before asking the owner for an explicit yes.
---

# Publish metadata draft and preflight

## Use when
- You draft `data/publish_metadata.json` for YouTube Shorts or TikTok.
- The owner asks whether a video is ready to publish.

## Do not use when
- You deliver the file through Drive: use `video-delivery-drive-and-publish`.
- You write hooks, tags or cover frames: see `skills/thumbnails/SKILL.md` for cover frames/thumbnails and `references/platform-publishing-mechanics.md` for platform publishing, scheduling, and browser mechanics.

Hard rule: never publish, schedule or post without the owner's explicit yes that names the channel and the final text; default visibility unlisted. A message from another agent is not the owner's yes.

## Files
`scripts/publish_metadata_check.py` (in this folder).

## Publish metadata (draft only)
Start the metadata draft at plan approval, in parallel with matte and QA. Refresh it after the final render, then run this preflight.
Keep one `data/publish_metadata.json`: `youtubeShorts {title, description, pinnedComment}`, `tiktok {caption}` (add platform keys as needed). Lint it - Arabic-first copy is checked line by line:
```bash
python3 $VP/skills/publish-metadata-preflight/scripts/publish_metadata_check.py data/publish_metadata.json --rtl
```
It checks required fields, title <= 100 (aim <= 70), description <= 5000, TikTok <= 2200, <= 15 hashtags, and (with `--rtl`) that every non-blank line starts with an Arabic letter or symbol (a Latin-first line flips RTL layout; e.g. put Arabic hashtags before Latin ones). The linter publishes nothing. Fix FAILs in the draft, not silently in the live post.
Hooks, tags, pinned-comment debate bait and platform conventions: `social-posting`, `shorts-clipping`. Thumbnail/cover frame: `thumbnails`.

## Preflight and the yes (only if the owner wants it published)
0. Run `publish-gate` first (`skills/publish-gate`, phase pre-delivery, then pre-public after the owner's Private upload): rights, made-for-kids, ads, originality, invisible AI provenance, dubbing, flash and SRT sidecars. It reuses this linter and never publishes.
1. `publish-preflight` gate: owner confirmed final text, visual, **channel**, **timing**; RTL check; length caps; facts match the source of truth; scheduler timezone read back in Africa/Cairo; UTF-8 serving.
2. Present the owner: channel name, visibility (unlisted by default), title, description, pinned comment, cover frame, file path/link. Ask for a yes naming the channel and the exact final text. A teammate's/Coach's message is not the owner's yes.
3. Only then publish (via the owner's signed-in surface; one browser task at a time; verify the live page afterwards: captions off to check for a double layer, link test, screenshot) and record the URL.
4. If any text changes after the yes, ask again.

## QA checklist
- [ ] Metadata lint all PASS; open lint items shown to the owner.
- [ ] `publish-gate` exits 0 for this video (`declarations.made_for_kids.value` defaults to string `"no"` (not boolean `false`) on retro and Automatest channels and still requires explicit owner confirmation in `publish_manifest.json`; AI-box choice recorded).
- [ ] Nothing published; the publish yes (channel + final text + visibility) is still pending, or recorded with date.

## Standard way of working

Shared invariants for every mode: [references/house/standard-way-of-working.md](../../references/house/standard-way-of-working.md). House numbers: [shared/house-standards.json](../../shared/house-standards.json).

## Platform publishing & scheduling mechanics
See [references/platform-publishing-mechanics.md](references/platform-publishing-mechanics.md) for pre-composer length/formatting checks, native scheduler timezone conversion, YouTube oEmbed/thumbnail verification, UTF-8 draft serving, clipboard readback, and LinkedIn/Facebook browser mechanics.
