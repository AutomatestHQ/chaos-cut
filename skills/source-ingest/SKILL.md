---
name: source-ingest
description: >-
  Use when a raw take arrives (presenter video or audio-only), before transcription, speech trimming, cleanup or matting: find the pending job in the shared Drive folder, probe codec, resolution, fps and VFR, rotation, colour, audio format, level and clipping, detect messenger recompression, checksum the original, and give pass, warn or fail with fix hints.
---

# Source ingest gate (shift-left stage: ingest)

Cheap check on arrival, before any expensive stage. It implements the planned ingest gates "source-probe" (input layer) and "source-level" (metric layer) of the shift-left declaration (docs/skill-map/SHIFT_LEFT.md). It runs before skills/transcription, the speech-trim skill and skills/voice-cleanup-loudness.

Thresholds are house keys "ingest.*" in shared/house-standards.json (owner card: cards/aspects/lighting-capture.md). Do not hard-code them.

**Provisional thresholds (2026-12-12).** Every "ingest.*" threshold is a first guess (house key ingest.provisional = true). Treat a fail as a strong warning that a person reviews, not as a hard stop, until the thresholds have been checked on two real takes and the owner confirms them; the promotion runs through skills/video-retrospective.

## Default source: a Drive job folder

The default source type is a shared Google Drive folder with one subfolder per job. The convention is brand-agnostic and is written in [references/drive-folder-source.md](references/drive-folder-source.md). The Drive folder id of a brand lives only in that brand's kit (sources.drive_folder_id).

Short form:
1. List the root folder read-only: rclone lsf -R --format "pitsi" --drive-root-folder-id DRIVE_FOLDER_ID gdrive: > intake/drive_listing.txt (or the Drive connector, read only).
2. Pending jobs are subfolders without the "(Done) " prefix. Match the prefix loosely: case, and any number of spaces, including the double space seen on one folder.
3. A pending job folder holds the raw take or takes and a script document (a Google Doc, often named "Untitled document"). Read the Doc to get the approved script for transcription.
4. Copy the take into the episode inputs folder. Never change, move, rename or delete anything on Drive.
5. Folders with the same title are flagged as duplicates and never merged. A person decides which one is current.

Other sources, in this order: the original camera file sent as a WhatsApp Document or by another file transfer, then anything else. A normal WhatsApp chat video is a recompressed copy.

## Intake workflow

| # | Step | Video take | Audio-only take |
| --- | --- | --- | --- |
| 1 | Keep the original | copy into inputs/, then chmod a-w is optional; the gate never writes to it | same |
| 2 | Checksum | sha256 before and after the check; both must match | same |
| 3 | Probe | ffprobe: codec, stored and display size, rotation, r and average fps, frame timing (VFR or CFR), video bitrate, pixel format, colour range, space and transfer, duration | ffprobe: codec, sample rate, channels, bitrate, duration |
| 4 | Level and clipping | decode the audio to float; peak dBFS, RMS dBFS, clipped samples, longest run of clipped samples in one channel | same |
| 5 | Messenger signatures | WhatsApp-style name (VID-, AUD- or PTT-date-WAnnnn); a "beam" box right after ftyp, seen only on the WhatsApp copies on the box | WhatsApp audio names (AUD-, PTT-) |
| 6 | Verdict | pass, warn or fail per check, with a reason and a fix hint; file verdict is the worst check | same |
| 7 | Report | intake_report.json and intake_report.md in --out-dir, for QA to quote | same |
| 8 | Source feasibility | for presenter video takes, run `skills/video-qa-gate/scripts/source_feasibility.py scan` when `--alpha` is supplied (writing `<out-dir>/data/source_feasibility.json`, or `--feasibility-out`); without `--alpha`, report `deferred` (warn) so the scan is never silently skipped; opt out only with `--skip-feasibility` | skipped (no video) |

~~~bash
S=skills/source-ingest/scripts
# list Drive read-only, then check the downloaded take of one pending job
python3 $S/ingest_probe.py episodes/<slug>/inputs --listing intake/drive_listing.txt --brand-kit shared/brand/brand.json --out-dir episodes/<slug>/intake --log .chaos-engine-state/logs/ingest.log
# presenter take with real matte alpha: also writes episodes/<slug>/data/source_feasibility.json
python3 $S/ingest_probe.py take.mp4 --alpha take.alpha.mkv --feasibility-window-s 6.0 --feasibility-out episodes/<slug>/data/source_feasibility.json --out-dir episodes/<slug>/intake
# audio-only source
python3 $S/ingest_probe.py take.wav --kind audio --out-dir intake
~~~

`source_feasibility.py` lives under `skills/video-qa-gate/scripts/source_feasibility.py` (not `skills/source-ingest/scripts/`). It requires a real presenter matte (`--alpha ALPHA.mkv`, never a brightness proxy). When `--alpha` is passed to `ingest_probe.py` on a presenter video:
- On success, `source_feasibility.json` is written to `--feasibility-out` (default `<out-dir>/data/source_feasibility.json`) and verified as valid `retro.source_feasibility.v1` JSON.
- If `--alpha` is missing on disk, multiple presenter videos are paired with one `--alpha`, or `source_feasibility.py` exits non-zero or writes invalid JSON, `ingest_probe.py` records `source_feasibility=fail` and exits 1 (never silent failure).
- If no `--alpha` is provided yet on a presenter video and `--skip-feasibility` is not set, `ingest_probe.py` records `source_feasibility=warn` (`status: "deferred"`) with the follow-up command to run after matting.
- Use `--skip-feasibility` only to explicitly opt out. Optional flags: `--feasibility-window-s`, `--feasibility-fps`, `--feasibility-panel-h`, `--feasibility-pin`.

Exit codes: 0 pass or warn, 1 any fail (any warn too with --strict), 2 usage or missing tool.

## Verdicts

- fail: stop and fix before spending time on later stages. Typical causes: the picture is below the delivery size, the video bitrate is far too low, there is no audio, the audio is silent, the audio is clipped, the sample rate is very low, or the file is unreadable. The fix hint says to ask for the original camera file.
- warn: continue, but write it in the hand-off. Typical causes: VFR (conform once), fps other than 30 or 60, missing colour tags or HDR, landscape framing, peak very close to full scale, quiet audio, a messenger signature on a file that is otherwise good.
- pass: nothing to note.
- Rotation metadata alone is not a warning. Phone originals are stored landscape with a rotation flag, and the gate judges the display size.

## Asking for originals

Send the presenter [references/capture-guide-originals.md](references/capture-guide-originals.md) (Egyptian Arabic and English). It is a file only; the owner decides whether and when to send it.

## After delivery: local cleanup (owner rule, 2026-12-12)

- No backups are kept.
- When work on a new video starts, the previous video's local working files are cleaned entirely, but only after its Drive delivery is verified: the final Short, publish_metadata.json and the QA contact sheet are listed in that job's Drive folder, with matching sizes or hashes.
- Every removal goes through the safe-delete check first, and needs the owner's yes. Never delete anything from Drive.
- This skill only documents the step. It deletes nothing.

## QA

See [qa.yaml](qa.yaml). Tests: tests/test_source_ingest.py.
