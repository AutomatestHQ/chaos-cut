# Drive original, simulated WhatsApp copy, and what really drives matte flicker (2026-12-12)

Correction of an earlier reading: the 5x drop in flicker between the WhatsApp take and the Drive original was NOT caused by compression. A controlled test and a source-statistics check show it is the edge contrast of the take.

## Controlled test (same moment, only the compression differs)
Source: HollowKnig_024008_1.mp4 (Drive original, 1080x1920 H.264 ~17 Mbps), 12-17 s. A WhatsApp-style copy was made from the SAME file (720x1280 HEVC 2.55 Mbps, AAC 256k) and both went through the same route (denoise, BiRefNet + ViTMatte-small, house EMA k=0.75).

| | Drive original | simulated WhatsApp copy |
|---|---|---|
| edge_flicker_mean / p95 (540) | 1.74 / 3.43 | 1.66 / 2.81 |
| interior holes % / fog % max | 0.012 / 0 | 0.006 / 0 |
| face_alpha_min / face_dalpha_p95 | 0.999 / 0.043 | 0.999 / 0.068 |
| A0 composites (graded, over the retro background), PSNR between the two | 40.8 dB (SSIM 0.968) | |
| ingest gate (source-ingest) | WARN (audio peak -0.09 dBFS only) | FAIL (resolution below 1080x1920) |

Both pass every matte gate; by eye the matte edge is indistinguishable (the original keeps a little more skin texture).

## What differs on the real WhatsApp take (VID-20261207-WA0020.mp4)
Measured on the 540 gray frames: background mean Y, person mean Y, edge contrast (|mean Y inside the alpha edge ring - outside|), background temporal noise.

| take | bg Y | person Y | edge contrast Y | bg noise |
|---|---|---|---|---|
| WA0020 hands | 36.4 | 65.3 | 9.6 | 0.50 |
| WA0020 glasses | 34.2 | 61.8 | 8.3 | 0.13 |
| Drive HK original | 151.8 | 41.9 | 101.3 | 0.00 |
| HK simulated WA copy | 151.8 | 41.8 | 101.1 | 0.00 |

WA0020 is dark hair against a dark orange room: an edge contrast of about 9 grey levels. The Hollow Knight take is dark hair against a light wall: about 101. That, not the codec, is why A0 flickers 8.6 on WA0020 and 1.7 on the Hollow Knight take.

## Same-take original of WA0020
None exists in the shared retro Drive folder: all 18 videos were checked by duration (WA0020 is 40.47 s; only the Minecraft take is 40.43 s and it is a different take: frame difference about 65, audio correlation 0.02) and by a first-frame contact sheet. Every Drive original shows a light wall; none is a dark-room take.

## Policy and what stays
- A matte runs only on originals (policy, owner 2026-12-12; he will not use messenger copies again): the source-ingest gate is step 0 and fails WhatsApp copies on resolution. Reason: a 720x1280 copy has to be upscaled to the 1080x1920 delivery, which softens the edge the matte works on. This test did NOT show a measurable flicker difference from compression alone.
- The real flicker risk is low edge contrast (dark hair on a dark wall). Capture fix: light wall or a hair light; a candidate gate is an edge-contrast check on the first 5 s (not added, no real dark-wall original exists to calibrate on).
- Fog clean-up (alpha_cleanup.py, mode fog) stays an OPTIONAL fallback, documented as not expected to be used. On a clean source it changes nothing (edge flicker 1.74 vs 1.76); on the compressed WhatsApp clips it cut fog_pct_max (still 1.2 to 0.2, glasses 0.63 to 0.00, hands 0.76 to 0.70) and raised edge flicker slightly.
- Hair prior (alpha_cleanup.py mode fog_hair) is REJECTED: filling a head ellipse limited to the jittering core boundary raised edge flicker about 6x (10.2 vs 1.7 on the Drive clip, 21 to 27 on the WhatsApp clips) and flashes frames. Fixing dark hair needs capture contrast, not a prior.
- A6 (SAM 2.1 re-seeded) does not beat A0 on the clean source either (1.86 vs 1.74). Route stays BiRefNet + ViTMatte-small + house EMA.
- Full resolution is crisper but its flicker numbers are not comparable to the 540 thresholds; 540 is enough for the graded composite.

## Graded composite (A0 grade, no added light) and checks on the Drive original
A blind two-way pack (original vs simulated WhatsApp copy) was built and then dropped by the owner (2026-12-12). Checks on the Drive-original composite over the retro background: matte gates and fog gate pass (edge 1.74 / p95 3.43, 0 flash frames, holes 0.012 percent, fog 0); face luma ratio composite/source 0.981 (min frame 0.972, gate >= 0.97, so the A0 grade darkens the face by about 1.9 percent); matte-induced face light jitter 0.064 percent; head-top high-pass jitter p95 2.5 px (limit 6); the tracked face box starts at y=158 px, inside the top 180 px keep-out (presenter framing of this take, not a matte property).
workstation: peak CPU 87 C, peak GPU 48 C over all jobs; abort rule (90 C / 85 C for 30 s) never fired.
