# Approved anime presenter avatar: v4 recipe and decision record

Owner-approved route for the Automatest presenter's anime avatar. Recorded 2026-12-07 (Africa/Cairo), synced here 2026-12-11.

## Decision trail (owner's words, blind or side-by-side reviews)
| Version | What changed | Owner verdict |
| :--- | :--- | :--- |
| v1 | 30 fps rig, 720p | "go ahead and optimize it please ... increase the number of frames per second to make it more animated and less choppy" |
| v2 | 60 fps springs, closer 1080x1080 crop, bigger mouth, gentle tilt and nod | "It looks good" (asked for 3 enhancements) |
| v3 | Real-ESRGAN x4 art, expression timeline (smile / see / focus), distinct F/V mouth, 2.5D yaw turns | "I would go for v2 honestly. I don't really like the turns. I love the sharper art and the expressions." |
| **v4** | v3 art and expressions with v2's tilt and nod, **yaw = 0 on every frame** | **"Perfect."** |

Rejected along the way: MuseTalk-style mouth repaint on realistic footage ("very poor"), LivePortrait with stock InsightFace (non-commercial face models, GPU), 2D/2.5D yaw head turns.

## Stack (local, commercial-safe; Vulkan GPU one-time x4 prep + CPU rig)
- Portrait: Grok Imagine image of the owner's own face; keep the original JPEG untouched (it carries the C2PA manifest). Per owner decision 2026-12-14 18:40 (replacing the 2026-12-07 on-screen rule), place no visible "Created with Grok" credit anywhere (not on avatar shots, not on the end card, not burned in); per owner decision 2026-12-15 09:52, hidden provenance markers (C2PA manifest, container/XMP metadata via `skills/publish-gate/scripts/embed_provenance.py`, and an optional invisible watermark on head/tail only via `skills/publish-gate/scripts/hidden_markers.py stamp`) are strictly non-gating (no thresholds, no full-video re-encode). The platform AI-disclosure checkbox at upload stays a separate owner decision. See `skills/ai-generated-asset-provenance`.
- One-time upscale: dataset-clean `libplacebo` Vulkan `ewa_lanczos4sharpest` (`LGPL-2.1+`, zero pretrained weights, A/B `docs/setup/ab-records/anime-upscale-x4-spdx-2026-12-20.json`); sample DOWN into the crop with `INTER_AREA`. (Historical v3/v4 prototype used `RealESRGAN_x4plus_anime_6B.pth`, reclassified in `#176` due to `DIV2K`/`Flickr2K`/`OST` academic-dataset taint; opt-in archival repro only via `--allow-unverified-dataset-weights`.)
- Mouth timing: Rhubarb Lip Sync 1.14 (MIT), exact text, `--extendedShapes GHX`; non-English adds `--recognizer phonetic`.
- Word gating: faster-whisper word times in CPU float32 (int8 garbled the cloned voice).
- Render: numpy + OpenCV layers (figure, clean background plate, clean-lip plate, eyes, brows, glasses, hair), parametric 4x-supersampled vector mouth, jaw warp, energy gate (120 ms silence closes the mouth), 95 ms minimum hold, 30 ms lead.
- Life layer: blinks every 3-5 s, glances in pauses, glasses glint sweep, brow raise and 3 px shoulder lift on stressed words, 0.6% breathing, hair on an underdamped spring.
- Motion (v4 = `--motion tilt`): 2D rotation about the chin pivot. Tilt `0.85 sin(2 pi t/5.3+0.4) + 0.35 sin(2 pi t/2.3+1.3) + 0.25 env`, nod `0.4 sin(2 pi t/3.1) + 1.3 env + 0.5 brow`, both through springs (omega 30). Measured range: tilt -0.99 to +1.15 deg, nod -0.35 to +1.74 px.
- 60 fps: critically damped springs sampled at 960 Hz (mouth) and 240 Hz (head).
- Audio: -14 LUFS (house key loudness.integrated_lufs), true peak <= -1.5 dBTP (house key loudness.true_peak_max_dbtp) (-1.5 dBTP (house key loudness.true_peak_max_dbtp) house gate, owner decision 2026-12-11, Shorts Director) by gain + limiter, no speed or pitch change (see the loudness reference).

## Measured v4 deliverable
1080x1080, 60 fps, 536 frames, 8.93 s, H.264 yuv420p bt709, AAC 48 kHz, -14.2 LUFS, TP -1.5 dBTP (house key loudness.true_peak_max_dbtp). Mouth lag -16.7 ms (mouth slightly ahead). Head speed max 0.60 px/frame. Render time about 25 s CPU.

## Re-render
```bash
# CONFIG_DIR: portrait.json (measured coordinates), art.jpg (original), art_x4.png, assets/ (prep.py output)
RHUBARB=/path/to/rhubarb \
  bash skills/anime-portrait-talking-rig/scripts/make_clip.sh CONFIG_DIR voice.wav "exact spoken text" out.mp4 expressions.json
python3 skills/anime-portrait-talking-rig/scripts/qa.py CONFIG_DIR/portrait.json out.mp4 mouth.json words.json master.wav 0.4 qa/
```
`--motion yaw` exists but is opt-in only; the owner rejected it.

## Known weak points
Subtle smile at full size (the squint is the clearest cue), F/V small at viewing size, faint eye ghost under closed lids, slightly flatter cel look after the upscale.

## Open next steps
Arabic speech through Rhubarb phonetic mode (untested); a test on a real course lesson.
