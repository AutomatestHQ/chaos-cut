# Pinned source window: INPUT-LIMITED re-gate of the real PR 20 take (2026-12-13)

Decision 2026-12-13 05:47 (Option B), following the owner's instruction of 2026-12-13: do the best with what we have, never reject on input quality. the owner pinned the Hollow Knight window at 24.15 s for content (03:30). When the owner or editor has fixed which source window is used, that window is the input.

Pin record (schema retro.source_window_pin.v1): source HollowKnig_024008_1.mp4, 24.15-30.15 s, pinned_by owner, reason content. The pinned scan reuses the whole-take 10 fps real-matte series (528 frames) and keeps only the windows inside the pin (2 windows, starting at 24.1 and 24.2 s; one sample of slack because the pin does not fall on a sampled frame).

| Gate | Pinned window | Whole take (previous report) | v3 gate |
|---|---|---|---|
| headroom | infeasible: eye line 353-471 px, 16 frames outside the band | feasible (window at 26.6 s) | WARN INPUT-LIMITED (measured: eye line too low on 60 of 180 frames, max 0.431 vs 0.42) |
| framing_stability | infeasible: head-top jitter 7.0 px vs 6 | feasible (3.0 px at 6.5 s) | WARN INPUT-LIMITED (measured 6.5 px vs 6.0) |
| alpha_vs_render | infeasible: 93.3 % of frames misaligned | infeasible | WARN INPUT-LIMITED (coverage 0.92-0.94 vs 0.95 on 95 % of judged frames) |

Gate result: 31 PASS, 3 WARN INPUT-LIMITED, 0 FAIL, exit 0. Each warning says the window 24.15-30.15 s was pinned for content and gives the shoot feedback. Thresholds unchanged. File pr20v3_final.mp4, sha256 first 16: 4cfad7a8501970a8, I -14.1 LUFS, true peak -1.9 dBTP. The gate output is pr20-real-render-2026-12-12.qa.txt; the pinned report is pr20-hk-pinned-feasibility-2026-12-13.json and the pin is pr20-hk-source-window-pin-2026-12-13.json.

Without the pin the result is the previous one (1 WARN INPUT-LIMITED, 2 FAIL, exit 1), see pr20-input-limited-2026-12-13.md.
