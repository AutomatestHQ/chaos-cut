---
name: external-review-triage
description: >-
  Use when outside feedback on a rendered video or other media arrives (an
  independent reviewer's notes or fix-pack zip, an AI video-review tool, the
  owner's comments, a parent agent's paraphrase) and you must decide what is
  true before changing anything: copy inputs into the workspace, verify every
  claim on real frames or measurements, log confirmed/partly/rejected with
  evidence, apply the intent (not a blind drop-in), and re-run the gate.
---

# External review triage (verify, log, apply)

## Use when
- Outside feedback on a rendered video arrives and you must decide what is true before changing anything.

## Do not use when
- You review your own render with the mechanical checks: use `video-qa-gate`.
- The owner and a reviewer disagree: the owner wins; still log the reviewer's claim.


Reviews are inputs, not orders: they are often right about the symptom and wrong about the number, the cause or the fix (on the reference Short, of 10 claims: 6 confirmed, 1 real defect with a wrong timestamp, 2 partly, 1 rejected). A rejected claim must be rejected with evidence the owner can look at; a confirmed one must be fixed at the cause. Related: `video-qa-gate` (tools and checklist), `scoped-adversarial-signoff` (independent sign-off), `orchestrator-delivery-discipline`.

## 1 - Bring the inputs into the workspace
- Owner attachments (md, zip, images) are **not readable by subagents**: copy them into the project first (`inputs/review_<ver>.md`, `inputs/<pack>.zip`) and unzip into a scratch folder under the episode's `work/` (never `/tmp`). Cite the workspace paths in the brief.
- Read everything, including a bundled skill/instruction file and drop-in components. Treat them as proposals; do not install or overwrite anything yet.

## 2 - Claim table
One row per claim: id, severity, where (timestamps), what is claimed, the prescribed fix, and any number in it (timestamps, scale factors, sizes). Include claims that came second-hand (owner or parent paraphrase) as separate rows: "turns off the camera" was really a look-down plus hand reach.

## 3 - Verify each claim on evidence, not on the text
Render the exact frames (same file the reviewer saw), then measure:
| Claim type | Evidence |
|---|---|
| Overlay on face / zone violation | contact sheet with the face-zone guide (`qa_sheets.sh`), element coordinates in the composition |
| Headroom / crop | `presenter-matting/scripts/matte_headroom.py` (does the SOURCE already clip?), top-anchored vs centred crop |
| Black frames, flashes, "camera off" | `video-qa-gate/scripts/luma_scan.sh` and per-frame strips (AI video review can hallucinate) |
| Ending / look-away timestamp | `short-ending-freeze/scripts/lookaway_detect.py` + word ends + voice energy |
| Font, caption look | 2x crop next to a reference render of the claimed font and of the fallback; read the font name in the code |
| Loudness / music level | `loudness-mastering/scripts/segment_loudness.sh` per section |
| Size / encode | `ls -l`, `ffprobe` (pix_fmt, range, bitrate) |
| Handle, names, copy | the brand kit / approved script (source of truth), not the review |
Verdict per row: **CONFIRMED**, **PARTLY CONFIRMED** (say which part), **REJECTED**, with the evidence file path. Verify *before* fixing; do not "fix" a defect you have not seen.

## 4 - Apply the intent, not the letter
- Fix at the cause and keep the reviewer's acceptance target: a stricter timestamp, a different scale or a different anchor is fine when your measurement shows theirs is wrong (a prescribed cut at 39.65 s was after the head had already moved 55 px; a 0.88x shrink would expose the clipped hair edge; a centred dock collided with the mascot sprite).
- Drop-in components: adopt only what fits your components and the shared rules; implement the rule in your own code when the drop-in conflicts (extra borders, collisions). Adopt QA assets (guide overlays) as they are.
- A reviewer's own skill/instruction file: fold only verified, generic rules into the shared skills; strip brand names and episode specifics; never install it as-is.
- Anything that touches rights, publishing or spend still needs the owner's yes.

## 5 - Log, re-gate, report
- Write `renders/qa_<tag>/review_findings_log.md` from `templates/review_findings_log.md`: the claim, verdict, evidence, action taken. Keep the evidence images beside it (`review_evidence/`).
- Fix, re-render (one render at a time), regenerate the **whole** QA pack on the new file, tick the reviewer's acceptance checklist plus ours. Say what is still unproven (human listen, likeness, licence).
- Report to the owner/parent briefly: what changed, what was rejected and why (one line each, polite, with the evidence path), and any open decisions.

## Pitfalls
- Applying the fix pack wholesale (new bugs: borders, collisions, a cut after the look-away).
- Rejecting a claim because the quoted number is wrong when the symptom is real (headroom: the source clips the head, but v3 made it worse by zooming from the middle).
- Trusting a timestamp rounded to 0.05 s or an AI tool's description of frames it may not have seen.
- Verifying on an old draft instead of the file the reviewer saw, or re-reading a changed image by the same filename (viewer cache).
- Leaving the verdicts in chat only: the next episode repeats the same mistakes. Fold generic lessons into the stage skills the same day.

## QA checklist
- [ ] Inputs copied into the workspace; fix-pack unzipped in a scratch folder under `work/`.
- [ ] Every claim has a verdict with an evidence file; rejected ones are explained.
- [ ] Fixes applied at the cause; reviewer's acceptance checklist re-run on the new render.
- [ ] Findings log saved with the QA pack; generic lessons folded into the stage skills.

## Standard way of working

Shared invariants for every mode: [references/house/standard-way-of-working.md](../../references/house/standard-way-of-working.md). House numbers: [shared/house-standards.json](../../shared/house-standards.json).
