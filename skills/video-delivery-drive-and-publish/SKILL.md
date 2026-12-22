---
name: video-delivery-drive-and-publish
description: >-
  Use when handing a finished video to the owner through a Google Drive folder with a link (including an anyone-with-link public link only when asked), without publishing to any platform.
---

# Delivery: Drive folder, upload and link

> **Rules and numbers live in the aspect card** [`cards/aspects/encoding-delivery.md`](../../cards/aspects/encoding-delivery.md) (REVAMP card restructure, 2026-12-11). This page keeps the scripts, templates and field lessons for that aspect; where it differs from the card, the card and `shared/house-standards.json` win.

## Use when
- The owner asks for the finished video in a Drive folder and a link.
- You must check the access level of a delivered file.

## Do not use when
- You prepare publish titles, descriptions or a preflight: use `publish-metadata-preflight`.
- The QA gate is not clean: use `video-qa-gate` first.
- Outside review notes are not yet triaged: use `external-review-triage`.


Hard rules (repeat them to yourself):
- **Uploading to Drive for the owner is delivery; posting to YouTube/TikTok/Instagram/LinkedIn/Facebook is publishing.** Never publish, schedule or post without the owner's explicit yes that **names the channel and the final text**. Default visibility **unlisted**. Gate: `think-first` (Coach `coach-think-first`) then `publish-preflight` (Coach `coach-publish-preflight`).
- A **public (anyone-with-link) link** is created only when the owner asked for it (e.g. to share with a friend/client). Say clearly who can open it. Never share more than the owner asked.
- Never put tokens, passwords or one-time codes in chat or files. Sign-in/2FA steps go to the owner (sign-in skill).
- Messages sent as the owner (email/Slack) are drafted for the owner's approval, not sent unasked (`send-on-behalf`).

## Step 0 - Publish gate
Run `skills/publish-gate` with `--phase pre-delivery --final <file>` before the upload. It must exit 0 (alongside `qa_gate.sh`, warnings shown to the owner) **before** immediate Drive upload, debug trace sync, and the idempotent "(Done) " prefix (Owner Directive #2, 2026-12-18); the gate itself neither uploads nor renames. YouTube upload, publish, or schedule (any visibility) still requires the owner's explicit yes naming the channel and final text.

## Step 1 - QA first & immediate Drive upload + debug trace sync + `(Done) ` prefix
Do not deliver before `video-qa-gate` is clean or its open items are listed. Deliver the **final** file (e.g. `renders/<name>_final.mp4`), plus `publish_metadata.json`, QA contact sheets, and **all debug trace logs** (`*.debug_report.json`, `*.debug_report.md`, `*.telemetry.json`, `*.qa.txt`, `*.log`, `*.jsonl`, `*.trace.json`, `*.trace.log`). Not raw intermediates.

**Standing Drive delivery rule (owner directive, 2026-12-18):**
1. **Upload immediately after finishing:** as soon as `qa_gate.sh` and `publish-gate --phase pre-delivery` pass (and the owner's standing or explicit upload ask is in place), run `shared/scripts/gdrive_episode_lifecycle.py complete "<FOLDER_URL>" --workdir "<WORKDIR>" --owner-asked` immediately without waiting for a separate reminder.
2. **Sync and update all debug trace logs on every iteration:** upload every debug trace log into the **same** Google Drive episode folder alongside deliverables. On every new iteration (`push --overwrite-telemetry --owner-asked` or `complete --owner-asked`), `upload_resumable` PATCHes existing trace/telemetry filenames in-place without duplicating files or touching `raw_*`.
3. **Idempotent `(Done) ` folder prefix after upload:** immediately after the upload succeeds, `complete` calls `prefix_folder_name(folder_id, prefix="(Done) ")` to rename the Drive folder with `"(Done) "` (without duplicating `"(Done) "` if already prefixed).

## Step 2 - Drive: folder, upload, link (built-in connector tools)
1. **Create a folder named for the channel/brand** (the owner asked for "a new folder for this channel"): Google Drive connector `create_folder` (name e.g. `<Brand> - Shorts`, parent: root unless told). Note the returned folder id/URL (keep ids out of reusable skills; put them in the task note).
2. **Upload the final render** into that folder with the built-in `UploadFile` tool (box file -> Google Drive, target folder id). Optionally upload `publish_metadata.json` and the QA contact sheets. Verify by listing/searching the folder and reading the file size and mime type.
3. **Link sharing, fastest path:** if the brand folder already exists and is already "anyone with the link: Viewer", a file uploaded into it with `UploadFile` **inherits** that access: no browser step. Verify with the Drive connector's `get_file_permissions` and a **signed-out** fetch (`curl -sIL` on the share link, expect 200 and no sign-in redirect). Name versions plainly (`<Brand> #NN - <topic> Short (v4 final).mp4`) and upload only the file the owner asked for.
   **Otherwise:** the connector's `share_file` can add specific people but **cannot create "anyone with the link"**. For a public link, use the **browser step**: a `computerUse` browser subagent signed in to the owner's Drive opens the folder -> Share -> General access -> change "Restricted" to **"Anyone with the link"**, role **Viewer** -> Copy link -> Done. Then verify from the outside: fetch the link signed-out (or `WebFetch`) and check it shows the folder/file, and re-open the Share dialog to read back "Anyone with the link: Viewer". Sharing the folder covers files inside it (inherit). If the browser/sign-in is blocked, hand the owner the private folder link and the exact 4 clicks instead; do not route around the block.
4. Drive may show "No preview available" while it is still processing the video; re-check after a few minutes, and tell the owner.
5. Open publish-copy questions (title wording, numbers in the copy, promises about the next episode, likeness/licence confirmations) go in the same message as open items, not silently fixed. Reply to the owner with: folder link, what is inside (file names, sizes, duration), the access level in words ("anyone with the link can view"), measured numbers (LUFS/TP), open items. No raw ids needed beyond the URL.

## Pitfalls
- Treating "make it a public link" as permission to publish. It is not.
- `share_file` with `anyone`-type roles silently not producing a public link: always read back the Share dialog.
- Sharing the parent/root folder by mistake: create the channel folder first, share only that.
- Uploading intermediates (raw/pre renders) or private source footage into a public folder.
- Pasting Drive ids/emails into reusable notes.

## QA checklist
- [ ] `publish-gate` pre-delivery passed before upload and before the "(Done) " rename.
- [ ] Final deliverables + all debug trace logs (`*.log`, `*.jsonl`, `*.trace.*`, `*.debug_report.*`, `*.telemetry.json`, `*.qa.txt`) uploaded immediately and updated in-place on new iterations; Drive folder idempotently prefixed with `(Done) ` after upload.
- [ ] Final file only (+ optional QA pack) in the folder; sizes/duration verified.
- [ ] Access level read back and tested signed-out (if public was requested).
- [ ] Nothing published to any platform.

## Standard way of working

Shared invariants for every mode: [references/house/standard-way-of-working.md](../../references/house/standard-way-of-working.md). House numbers: [shared/house-standards.json](../../shared/house-standards.json).
