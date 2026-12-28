# INPUT-LIMITED gate on the real PR 20 take (2026-12-13)

Owner rule (the owner, 2026-12-13): do the best with the footage we have and never reject a video because of its input quality; a fail our own processing causes still blocks. Thresholds are unchanged.
This file records what the new gate does on the real render pr20v3_final.mp4 (sha256 first 16: 4cfad7a8501970a8; 1080x1920, 30 fps, 11.008 s; I -14.1 LUFS, true peak -1.9 dBTP, LRA 3.6 LU). The video is not committed. The gate output is pr20-real-render-2026-12-12.qa.txt (re-run at this commit).

## How the proof works

source_feasibility.py scans the WHOLE take (HollowKnig_024008_1.mp4, 528 frames sampled at 10 fps, the same denoised plate and the real BiRefNet + ViTMatte matte as the render) and, for each of the three source-framing gates, asks whether ANY 6.0 s window (the Short's longest presenter run), with a constant upward shift of the crop as the only reframing (no scale-down), can pass. 469 windows were checked. A gate fail is turned into WARN INPUT-LIMITED only when no window can pass AND the gate's own output shows only that framing failure.

| Gate | Best window in the take | Feasible somewhere? | v3 result |
|---|---|---|---|
| headroom (eye line 350-445 px, hair top >= 42 px in the 1060 px panel) | 26.6 s: eye line 353-443 px, hair top 45-81 px (shift 0-2.6 px) | yes, by 1.8-3.6 px at 10 fps sampling | FAIL (ours to fix) |
| framing_stability (head-top jitter <= 6 px) | 6.5 s: 3.0 px | yes | FAIL (ours to fix) |
| alpha_vs_render (face box covered >= 0.95 on 90 % of frames) | 16.4 s: 33.3 % of frames misaligned, median coverage 0.954 | no | WARN INPUT-LIMITED |

The v3 window (24.15 s, fixed by the owner for the content): eye line 353-471 px (band 350-445), hair top 55-98 px, head-top jitter 6.5 px at 30 fps (7.0 px at 10 fps), face-box coverage under 0.95 on 93 % of the sampled frames.

alpha_vs_render stays INPUT-LIMITED only because the vertical alpha misalignment (top ratio) is on 4 of the 60 judged frames (6.7 %, under the same 10 % limit) while the coverage failure is on 57. More than 10 % of frames with a vertical misalignment, a frame-count mismatch, a missing presenter or a crash would block.

## Gate at this commit (31 PASS, 1 WARN INPUT-LIMITED, 2 FAIL, exit 1)

- WARN INPUT-LIMITED alpha_vs_render: measured numbers printed (coverage 0.92-0.94 vs 0.95 on 95 % of judged frames) with shoot feedback: film a little further back with the head upright (a tilted face leaves background in the face box corners at the chin).
- FAIL headroom: eye line too low on 60 of 180 frames (max 0.444 vs 0.42). The scan finds a window (26.6 s) where it can pass, so by the rule it is not input-limited.
- FAIL framing_stability: 6.5 px vs 6.0. The scan finds a window (6.5 s) where it passes, so it is not input-limited.
- Everything else PASS (caption_contrast 6.78, text_alignment 12 checks, matte_flicker face_alpha_min 0.9971, loudness, true peak, safe zones, face_keepout).

The strict rule therefore does not clear this render: two of the three framing fails are about WHERE in the take the Short starts, not about what the camera could do. Whether to extend the rule to windows the owner has fixed for content reasons is an owner decision (pinned-window scope: feasibility measured only over the window the Short uses; shift only).

## Corrections to the round-12 evidence

The round-12 text said the presenter was filmed very close (0.28-0.38 of the panel, house typical 0.19) and that no 6 s window of the take could pass headroom. Both were wrong: eye-to-hair-top is 0.19 of the FRAME height (361-396 px of 1920 px), as in the house reference; the panel is 1060 px, so the eye band plus the headroom floor leave about 30 px of eye-line room. A dark-hair proxy had overstated the hair top by about 30 px; the real matte shows windows that pass headroom and framing_stability.

## Heat and runs

All jobs ran on the GPU workstation through gpusched, nice 19. Peak Tctl: whole-take sampling 90 C (momentary, below the 30 s abort), GPU matte 86 C CPU / 57 C GPU, scan 79 C, re-gates 84 C. Nothing was uploaded or posted.
