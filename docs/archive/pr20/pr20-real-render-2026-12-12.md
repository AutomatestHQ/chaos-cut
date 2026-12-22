# PR 20 real render at head (2026-12-12, round 12)

Condition 1 of the round-10 review: a real retro Short rendered through the repo's own path (render_short.sh then qa_gate.sh, QA_PROFILE=short), not a synthetic fixture.
The video is not committed. The gate output is: pr20-real-render-2026-12-12.qa.txt (next to this file). Round 12 replaces the round-11 render (28 PASS, 6 FAIL) with this one (31 PASS, 3 FAIL).

| Item | Value |
|---|---|
| Repo head the templates and scripts came from | the PR 20 branch (this commit's parent), ChaosEngine/revamp-epic |
| Take (A-roll) | Drive original HollowKnig_024008_1.mp4, 6 s from t=24.15 s, conformed to 1080x1920 30 fps (180 frames); real presenter, real voice |
| Matte | denoised plate, BiRefNet, ViTMatte-small, then alpha_temporal_ema.py (box 17, feather 1.2); 180 frames |
| Captions | faster-whisper medium word timestamps; Arabic with the inline LTR terms "Kickstarter" and "Hollow Knight" (ASR wrote them in Arabic letters; normalised to the approved Latin spelling) |
| B-roll | 3 SYNTHETIC dark pixelated gradients made with ffmpeg (no third-party footage); a placeholder, not a creative choice |
| Stinger | SYNTHETIC drawtext stinger on black |
| BGM and SFX | repo/owner assets (retro easter-eggs vocal-pocket stem, secret_unlocked, clue_shimmer, outro_chime) |
| Sprite | pixel companion, animated (f01 f03 f04 f05 f06 at 6 fps) |
| Render | Remotion 4.0.548, swangle, 3 passes (full, clean, alpha), conform, master_linear, export_overlays; CPU only, through gpusched, nice 19 |
| Output | 1080x1920, 30 fps CFR, 11.008 s, h264 + aac 190 kb/s |
| Loudness | I = -14.1 LUFS, true peak -1.9 dBTP, LRA 3.6 LU |
| File sha256 (first 16) | 4cfad7a8501970a8 |

## Gate result (31 PASS lines incl. the interim edge_halo, 3 FAIL, exit 1)

Re-run 2026-12-13 with the INPUT-LIMITED gate (the .qa.txt next to this file is that re-run): 31 PASS, 1 WARN INPUT-LIMITED (alpha_vs_render), 2 FAIL (headroom, framing_stability), exit 1; details in pr20-input-limited-2026-12-13.md. The list below is the round-12 first reading.

Thresholds are unchanged. Round 11 failures now PASS: caption_contrast (min 6.78 vs 3.0), text_alignment (12 checks, 0 failed), matte_flicker (face_alpha_min 0.9971 vs 0.98), split_headroom.

FAIL (honest findings, not hidden). All three come from the take's framing, not from the composition:

1. headroom: eye line too low on 60 of 180 frames (up to 0.444 vs max 0.42). Headroom itself is fine (0.054-0.092 vs floor 0.04).
2. framing_stability: head-top jitter 6.5 px vs limit 6.0.
3. alpha_vs_render: face-box coverage 0.92-0.94 vs 0.95 on 95 % of judged frames.

Why they cannot be cleared on this take without a decision (measured on all 528 frames at 10 fps and on the 180 frames of this window):

- CORRECTION (2026-12-13, see pr20-input-limited-2026-12-13.md): the round-12 text here said the presenter was filmed very close (0.28-0.38 of the panel, house typical 0.19) and that no 6 s window of the take could pass headroom. Both statements were wrong. Eye-to-hair-top is 361-396 px of the 1920 px frame (0.19 of the FRAME height), the same as the house reference; the panel is 1060 px, so the eye band (350-445 px) and the headroom floor (42 px) leave about 30 px of eye-line room while the eye line of this window moves 118 px. A whole-take 10 fps scan with the real matte (528 frames, 469 windows) finds a 6 s window (starting at 26.6 s) where the eye line stays in the band and a window (6.5 s) where the head-top jitter passes, so those two gates are not input-limited; only the face-box coverage gate is out of reach on every window of this take.
- A vertical plate lock (tried, then removed from the repo, kept under the render folder) fixes the eye line (421-445 px, 1 frame out by 0.4 px) but raises head-top jitter to 8-15 px, so it trades the headroom fail for a worse framing_stability fail. Scaling the person down is forbidden by house rule.
- A rectangle around a tilted, bearded face includes background at the chin corners: the YuNet box coverage is 0.91-0.95 on every frame of this window, and the wall-based proxy shows the same 7 % loss across the whole take. The matte itself is correct (matte_flicker passes with face_alpha_min 0.9971).

## What this round found and fixed in the repo (same PR)

- caption_contrast: the gate measured the dark plate and the caption text as one colour against the video behind the caption and reported 1.32. It now detects an opaque plate or outline and measures the text against the plate colour (thresholds unchanged; a plate with no text on it is reported missing, never a pass). Test: CaptionContrastPlate in tests/test_round11.py (7 tests).
- text_alignment: export_overlays.ts now exports the exact caption ink colours (text_colors, color_tol) so the checker ignores the plate border and shadow, and PhraseCaption.tsx wraps with text-wrap: balance (a 4+2 split fails line_balance, 3+3 passes). Arabic glyphs stay connected and LTR terms inline.
- matte_flicker face_alpha_min: cause was the silhouette heuristic face box counting the background corner of a tilted head as a face dip (0.9736 on this window). face_boxes.py tracks the YuNet face per frame and render_short.sh passes it as MATTE_FACE_BOXES (falls back with a WARN).
- The round-11 window (t=22.45) had a one-frame EMA corner ghost where a dark arm leaves a dark corner; the render uses t=24.15 with the full-resolution EMA settings.

## Not covered

Not a publishable video: the B-roll and stinger are synthetic, the take is 6 s. It is evidence that the render path and gate run end to end at the head. Nothing was uploaded or posted.
