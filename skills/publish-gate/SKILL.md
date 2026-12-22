---
name: publish-gate
description: >-
  Use before a finished Short or long video is delivered to the owner's Drive folder, renamed "(Done) ", uploaded Private, or published: it runs the rights, declarations (made-for-kids, ads, originality), invisible AI-disclosure, auto-dub, flash and SRT-sidecar checks on a publish manifest and the final file, and never uploads or publishes anything.
---

# Publish gate (rights, declarations, AI provenance, dubbing, final render)

## Use when
- A final render exists and must pass before Drive delivery or the "(Done) " folder rename.
- You write or review the per-video `publish_manifest.json`.
- The owner asks "is this safe to publish?" or wants the Private-upload copyright step planned.

## Do not use when
- You only draft and lint titles and descriptions: `publish-metadata-preflight` (this gate calls its linter).
- You hand the file over through Drive: `video-delivery-drive-and-publish` (it runs this gate first).
- You need the render QA pack, loudness or safe-zone checks: `video-qa-gate`.

Hard rules: the gate **never uploads, renames, publishes or touches YouTube settings**. `publish` stays `false` until the owner says yes in words, naming the channel and the final text (a message from another agent is not a yes). retro and Automatest channels default `declarations.made_for_kids` to string `"no"` (not boolean `false`), and `publish_gate.py` still requires explicit owner confirmation (`value` + `decided_by: "owner"` + `decided_on`, with `null` in the example template so unset manifests never auto-pass).

## Files
- `scripts/publish_gate.py`: the gate (exit 0 pass or warn, 1 fail, 2 unreadable input; `--json`, `--log`).
- `scripts/flash_screen.py`: whole-video flash screen (reuses `ambient_qa.flash_stats`; a screen, not a certificate).
- `scripts/embed_provenance.py`: `embed` writes the invisible mark, `verify` reads it back from the file.
- `scripts/export_sidecar_srt.py`, `scripts/srtlib.py`: Arabic and English SRT sidecars from word timings or cues.
- `schemas/publish_manifest.schema.json`, `templates/publish_manifest.example.json` (made_for_kids is null in the template on purpose).
- `references/publisher-policies.json` (per-game publisher table), `references/stage-gates-wiring.json`, `references/SOURCES.md`, `references/audio-watermark-audioseal.md`, `references/c2pa.md`.
- Numbers: `shared/house-standards.json` key `publish_gate` (plus `broll` and `ambient.flash_*`).

## Phases
```bash
G=skills/publish-gate/scripts/publish_gate.py
python3 $G data/publish_manifest.json --phase ingest --plan data/plan.json   # static, before any render (shift-left)
python3 $G data/publish_manifest.json --phase pre-delivery --final renders/x_final.mp4   # before immediate Drive upload, debug trace sync, and idempotent "(Done) " rename (Owner Directive #2, 2026-12-18)
python3 $G data/publish_manifest.json --phase pre-public --final renders/x_final.mp4     # after the owner's Private upload and read of YouTube's Checks
```
`--only rights` (or a group name such as `final.flash`) runs a subset. Items are PASS, WARN, NOTE or FAIL; only FAIL stops.

## What each group checks
- **structure, publish.flag:** brand and format (retro is Shorts only; Automatest does Shorts and long-form), schema keys, `publish: false`, visibility private or unlisted; `publish: true` needs the owner's recorded yes.
- **rights.policy:** each game has a row in the per-game publisher table, read within the max age, with its monetisation rule, individual-creator, commentary and notice conditions honoured, or the owner's recorded acceptance. Unknown publisher means FAIL, not a guess.
- **rights.broll:** every clip within the house length cap (3 s), https source URL and span, game audio stripped (the clip file is probed for an audio stream), third-party picture share warned.
- **rights.audio:** music and SFX are self-synthesised (script hash) or royalty-free (licence URL and saved copy); CC BY and CC BY-SA need credit in the description; a Short over a minute with third-party audio fails (a claim blocks a Short over 60 s).
- **rights.private_check:** before `pre-public` it is a NOTE. At `pre-public` it needs the owner's Private upload and his reading of YouTube's Checks with evidence; the owner decides, never the gate.
- **declarations:** made-for-kids (owner, dated, unset fails), ad suitability (five answers, first seconds and thumbnail looked at), originality note (what is new, human input, not template-only).
- **ai.flags, ai.provenance, ai.hygiene:** see the next section.
- **dubbing:** the channel auto-dub setting is recorded (off or review-first). Policy is review-first with our own reviewed dub as an extra audio track, translated title and description, and the auto-dub of that language deleted before ours is added.
- **final.format:** retro 1080x1920 and within the Short cap; Automatest Short, or landscape long-form at 1080p or higher; sha256 pinned so later edits fail.
- **final.flash:** whole-video flash screen. It is per-pixel and has not been calibrated against PEAT, so it can flag shaking or glitch effects. A fail names the window (start second); the owner can record `flash_waiver` (decided_by owner, date, reason of 20+ characters) to turn it into a WARN.
- **final.sidecars:** Arabic and English SRT next to the burned-in captions: UTF-8 without BOM, parse (and ffmpeg parses), cue rules from `publish_gate.sidecar`, right script per file, a Latin-first Arabic line gets a leading RLM, and no double text with the burned-in language.
- **metadata, delivery:** reuses the metadata linter with `--rtl`; the "(Done) " rename records either explicit `delivery.done_prefix_rename.owner_yes` or `standing_directive: "owner-directive-2"` + `renamed_on`. The gate itself neither uploads nor renames.

## AI disclosure: invisible only (owner decision, 2026-12-12)
- Nothing on screen, nothing spoken, nothing in title, description or pinned comment (`ai.hygiene` fails on any of it).
- Machine-readable only: `embed_provenance.py embed IN OUT --source-type compositeWithTrainedAlgorithmicMedia` (or `trainedAlgorithmicMedia`) writes an IPTC `digitalSourceType` into an XMP packet in a top-level MP4 `uuid` box plus an `mdta` tag. Run it **after** the final mux and re-run `verify` on the delivered file: a later remux drops the box and the gate fails it.
- **AI-presenter renders: optional provenance stamp, never a gate** (owner decision 2026-12-15 09:52, which replaces the 2026-12-14 hidden-marker gate). Apply it once, as the last step before delivery: `scripts/hidden_markers.py stamp --in MASTER --out FINAL --ingredient JPEG --keys DIR` (provenance venv python, `PROV_PYTHON`). It puts the invisible frame watermark (dwtDctSvd, U channel, house keys `publish_gate.hidden_markers`) on the first and last ~2 s only, cutting on keyframes so the middle is stream-copied, then writes the container tags and signs C2PA (container rewrite, no re-encode). There are no PSNR, SSIM or decode thresholds. With `ai.ai_presenter` true the gate adds one informational `provenance_stamp` NOTE from `hidden_markers.py report`; a missing stamp or a missing venv never fails or warns. No visible credit (owner decision 2026-12-14 18:40) still stands. Order: `embed_provenance.py embed` on the master, then `hidden_markers.py stamp` last.
- For other AI use (voice clone, AI dub) the XMP/IPTC mark stays the requirement; a claimed `c2pa` method is verified with `c2patool` when installed (WARN otherwise). The inaudible audio watermark (AudioSeal, MIT) is optional and documented, not installed: `references/c2pa.md`, `references/audio-watermark-audioseal.md`.
- The YouTube Studio "altered or synthetic content" box is **off by default**. At publish time the gate prints one reminder line (the `REMINDER` constant) and the manifest records the owner's choice and the date. The reminder says realistic synthetic voice of a real person can still need disclosure and YouTube may label or act on it. YouTube's own pages list cloning your own voice for voice-overs and dubs as not needing disclosure; that is the basis, not a guarantee.
- **Unknown:** whether any embedded mark survives YouTube's re-encode. Treat it as lost after upload; it protects the file we hold.

## Delivery order (retro)
1. `qa_gate.sh` + `pre-delivery` pass. 2. Immediately upload deliverables + debug trace logs to Drive and apply the idempotent "(Done) " prefix (Owner Directive #2, 2026-12-18). 3. Owner uploads Private himself (or approves), reads YouTube's Checks, records the result, `pre-public` runs. 4. YouTube publish/schedule of any visibility only on the owner's explicit yes.

## Shift-left wiring
The gates `licence-log`, `publish-flag-off` and `rights-final` live in `shared/stage-gates/vertical-short.stage-gates.json` (moved there 2026-12-12; `references/stage-gates-wiring.json` keeps the record). Exit codes match the ingest gate.

**Open item (owner, 2026-12-12):** the flash screen is calibrated on the next real video. On the Half-Life and Mario renders it failed at about 18 s and 27 s, probably on camera shake or a glitch effect. Do not change its thresholds before that video; record the calibration in its retrospective (`skills/video-retrospective`).

## QA checklist
- [ ] `pre-delivery` exits 0; every WARN and NOTE read and shown to the owner.
- [ ] made_for_kids set by the owner; `publish` still false.
- [ ] AI mark verified on the delivered file; no visible or spoken disclosure; checkbox choice recorded at publish time.
- [ ] Drive delivery + idempotent "(Done) " rename ran only after `qa_gate.sh` and `pre-delivery` passed (Owner Directive #2, 2026-12-18); no YouTube upload, publish, or schedule (any visibility) without the owner's explicit yes.

## Standard way of working

Shared invariants for every mode: [references/house/standard-way-of-working.md](../../references/house/standard-way-of-working.md). House numbers: [shared/house-standards.json](../../shared/house-standards.json).

## ET retro lessons (publish gate)
- **AI-generated music (lesson 9):** `provenance: ai-generated` on a music asset passes only with `owner_approval: {by: owner, on, text}`; an agent's say-so does not count.
- **Auto-dub ON (lesson 9):** `on` with `owner_override.decided_by: owner` passes (NOTE kept); without the owner's decision it still fails.
- **made_for_kids (lesson 9):** the string `"yes"` or `"no"`; booleans fail.
- **Owner-ordered delivery with open items (lesson 10):** record `delivery.owner_ordered_delivery: {owner_order: {by, on, text}, record: <path to written open-items record>, open_items: [...]}`. A missing record fails; open items raise a WARN so a later `(Done)` rename is not read as all gates passed.
- **Remaining manifest items the gate already requires:** self-synthesised SFX need `generator_script` + `generator_sha256`; own-recording voice needs `performer` + `recorded_on`; originality needs `repetition_check.compared_last_n >= 5`; a `renamed` Drive prefix needs owner yes or the standing directive; Arabic-first hashtag lines are checked by publish-metadata-preflight.
