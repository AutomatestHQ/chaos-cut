# Screening summary: parts B and C (2026-12-12)

14 arms on the three WhatsApp-take clips, 540x960, metrics from the GPU workstation (metrics.json, metrics_pf.json). Score: sum of normalised metric/threshold ratios plus 5 per flash frame (lower is better); fails = number of gate failures over the 3 clips.

| Arm | Description | static box (fails, score) | per-frame box (fails, score) |
| --- | --- | --- | --- |
| A0raw | BiRefNet + ViTMatte | 14, 103.0 | 12, 97.9 |
| A0 | + house EMA | 10, 12.5 | 8, 7.64 |
| A1 | BEN2 coarse + ViTMatte + EMA | 10, 12.3 | 8, 7.06 |
| A2 | SAM 2.1 small propagated + ViTMatte + EMA | 11, 34.3 | 11, 29.9 |
| A4_A0 / A4_A1 / A4_A2 | + optical-flow warp blend | 10, 16.5 / 9, 17.3 / 12, 41.2 | 8, 11.4 / 7, 11.6 / 11, 36.3 |
| A5_A0 / A5_A1 / A5_A2 | + flow + hysteresis | 10, 16.6 / 10, 16.2 / 12, 42.8 | 8, 11.4 / 8, 10.7 / 11, 38.0 |
| A6 | SAM 2.1 re-seeded from BiRefNet every 15 frames + EMA | - | 8, 25.0 |

Findings
- The house EMA is the best stabiliser on every base; flow-guided blends and hysteresis are worse than the EMA.
- BEN2 (A1) ties the current route A0; SAM 2.1 has steady edges but drops a body region on the glasses clip (interior holes up to 12 percent); re-seeding it (A6) does not beat A0 or A1.
- The tracked per-frame face box fixes the face gates (the static box was wrong whenever the presenter moved).
- Full resolution (1080x1920 ViTMatte) did not help on the WhatsApp take: A0 10.3, A1 11.4, A6 8.0 mean edge flicker.
- Visible causes on that take, by eye on a light background: terraced semi-transparent fog in the room next to dark hair, lost dark hair, blocky notches in A0.
- Fog clean-up cut the fog and the hair prior was rejected (see drive-original-2026-12-12.md). The owner rejected both blind-pack arms of the WhatsApp take ("they all look horrible"); the cause is the take's edge contrast, not the model.
The source frames, scripts and metric files stay on the GPU workstation; this page was re-created from them.
