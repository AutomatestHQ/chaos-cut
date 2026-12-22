# Anime character resource package: specification v1.0

This document is self-contained. An agent or a person who has only this repository can, from here, build or commission an anime character, validate it, and render it talking at 60 fps. Every number that has a house value is written next to its house key in `shared/house-standards.json` (read it with `python3 shared/scripts/house_standards.py get <key>`); the file wins if this text ever differs.

Status: v1.0, 2026-12-12. Written for the owner (the owner) and every agent that may be asked "use an anime character in this video" (Grok Bot, Claude Code, Cursor, agy, Grok CLI, a human).

**Scope (owner decision 2026-12-12, house key anime.scope).** This package and the ambient background package are for Automatest and for school and course projects (the WW2 humanities video is the model). They are NOT for retro (the retro gaming channel) channel videos, which keep the pixel companion. An agent asked to use them in an retro video stops and asks the owner.

## 0. The flow in ten lines
1. A request names a character and a spoken line (voice WAV or script plus voice).
2. Look for `characters/<id>/character.json` in the project's character folder. If a validated, owner-approved package exists, skip to step 5.
3. If none exists: write the character brief (section 13), generate or draw the layered sheet, cut it into the layers of section 5, write `character.json` (section 7) and the provenance records (section 8).
4. `python3 skills/anime-character-package/scripts/validate_anime_package.py <package>` must pass. Send the owner the layer contact sheet (`package_contact_sheet.py`) and a 5 second test clip. Only the owner can set `status: approved`.
5. Master the voice, get the spoken words (aligned) and the mouth cues (section 10).
6. `build_anime_timeline.py` builds the acting timeline, `check_anime_timeline.py` gates it.
7. `render_fframes_package.sh` renders the character at 60 fps with fframes and muxes the voice. fframes never draws text.
8. Composite captions and text cards on top with Remotion or cairo (the existing caption path).
9. Run the QA of section 12 and the repo's `video-qa-gate`; let the owner judge on a phone.
10. Never publish, upload or post anything without the owner's explicit yes naming channel and final text.

## 1. Owner rules (non-negotiable)
- **No neural or AI lip-sync for anime characters** (owner 2026-12-11, widened 2026-12-12). Wav2Lip, MuseTalk, SadTalker, Ditto, LivePortrait, V-Express, jaw or mouth warps of one still portrait, and any model that generates mouth pixels from audio count as preview or animatic only, never a deliverable. The rule is: NO neural/AI lip-sync. Instead they get full 60fps high-quality frame animation whose mouth shapes match the words. Mouths are **drawings swapped on phoneme timing**. The manifest field `animation.mouth_method` accepts only `drawn_viseme_swap`.
- **Style target:** Persona 4 and Persona 5 natural anime acting: bold flat colour, clean ink outline, readable expressions, held poses with snappy accents, secondary motion on hair. Take mood and craft from them; never trace, copy or imitate a specific copyrighted character.
- **Arabic** renders with connected glyphs and inline LTR terms; this package draws no text at all (section 11), so captions follow `cards/aspects/captions-ar-en.md`.
- **Safe zones** at 1080x1920: top 180 px (house key safe_zones_1080x1920.top), bottom 420 px (house key safe_zones_1080x1920.bottom), right 144 px (house key safe_zones_1080x1920.right). Eyes, brows and mouth stay inside them for the whole clip, head motion included.
- **Loudness** of the delivered clip: -14 LUFS (house key loudness.integrated_lufs), true peak at or below -1.5 dBTP (house key loudness.true_peak_max_dbtp).
- **Licensed or self-made assets only.** Every layer has a provenance record (section 8). The owner chose, on 2026-12-12, AI image tools as the primary art source with the owner approving the sheet, and keeps a human artist as the secondary route. This spec supports both; the sections 13 and 14 briefs are the two ways to produce the same package.
- **Real people:** a character that depicts a real person needs the person's consent noted in the manifest (`likeness.consent_note`).
- **Publishing needs the owner's explicit yes.** An agent's message is never the owner's yes.

## 2. Package layout and naming
```
<characters-root>/<character-id>/          # id: lowercase letters, digits, hyphen
  character.json                           # the manifest (section 7), the only file a renderer needs besides layers/
  layers/                                  # one PNG per layer (section 5), flat folder
    body_base.png
    head_base.png
    hair_back.png  hair_front.png  hair_piece_<name>.png
    eyes_<set>_<state>.png
    brows_<set>.png
    mouth_<set>_<viseme>.png
    arms_<pose>.png            (optional)
  provenance/
    prompts-v1.md              # every prompt or the artist brief, verbatim (AI route: required)
    originals/                 # untouched generator or artist output, kept next to the cut layers
  refs/                        # likeness and style reference images (not shipped in a Short)
  contact-sheet.png            # generated by package_contact_sheet.py for the owner
  README.md                    # optional notes
```
- Layer **id** = `group.name` or `group.set.state` in lowercase with underscores, for example `mouth.smile.a`. File = `layers/<id with dots as underscores>.png`.
- The package folder is the unit of delivery. Large packages stay outside the repo (the repo keeps this spec, the schema, the template, the placeholder generator and tiny fixtures only).

## 3. Canvas, coordinates, anchors, pivots
- **Canvas** = delivery size times a supersample factor. Delivery is 1080x1920 (9:16). The minimum canvas is 1080x1920 (house key anime.package.canvas_min_px) and the recommended canvas is 2160x3840 (house key anime.package.canvas_recommended_px), supersample 2. Layers are authored at canvas size and box-filtered down once, in premultiplied alpha, before rendering.
- **Coordinates** are canvas pixels, origin top-left, x to the right, y down. Rotation is in degrees, positive clockwise.
- **Registration:** every layer is drawn on the SAME canvas in the neutral rest pose. A layer file may be cropped to its content; its `offset` [x, y] says where its top-left sits on the canvas. After placing every layer at its offset with no transform, the result must be the character in the neutral pose. No per-frame re-alignment exists, so mis-registered art shows as a jumping mouth. The validator tests this with the anchors below, within 3 percent of the canvas width (house key anime.package.registration_tol_pct_of_width).
- **Anchors** (in the manifest): `head_pivot` (base of the neck, where the head rotates), `body_pivot` (bottom centre of the body, where breathing scales), `mouth_center` (the lip line centre), `eyes_center` (midpoint between the eyes), `brows_center` (midpoint of the brows). Every mouth drawing must contain the mouth anchor, every eye drawing the eyes anchor, every brow drawing the brows anchor.
- **Piece pivots:** each `hair.piece_*` layer has a `pivot` (the root where the lock is attached) and optional `sway` {gain, w, z} (gain sign sets the swing direction, w and z are spring frequency and damping).
- **Transform tree:** body (breathing scale about `body_pivot`) holds body and arms. The head group (translate, then tilt about `head_pivot`) holds head, eyes, brows, mouth, front hair, pieces and extras; `hair.back` moves with the head but is drawn behind the body.

## 4. Draw order (back to front)
`hair.back` (plus any piece with `plane: back`) -> `body.base` -> arms -> `head.base` -> `head.blush` (optional) -> eyes -> brows -> mouth -> `hair.front` -> hair pieces -> extras. The layer field `z` sorts pieces and extras inside their stage.

## 5. Required and optional layers
Everything below is `required` unless marked optional. The validator enforces the required list.

| Group | Layer ids | What it is |
| --- | --- | --- |
| body | `body.base` | shoulders, torso and neck, clothes. No head. Neck overlap hidden under the head. |
| head | `head.base` | face skin, ears, jaw. **No eyes, brows, mouth, nose shading that moves, or front hair.** A small nose is fine. |
| head | `head.blush` | optional cheek blush, faded in on smiles |
| hair | `hair.back` | hair mass behind the head and neck |
| hair | `hair.front` | fringe and any hair in front of the face; does not cover eyes or brows (they are drawn below it) unless the fringe is meant to |
| hair | `hair.piece_<name>` (at least one) | loose locks, ahoge, earring, ribbon: separate drawings that swing with spring motion. A character with none sets `animation.no_secondary_hair: true` |
| eyes | `eyes.neutral.open`, `.half`, `.closed` | both eyes in ONE drawing (pair), same registration, same line weight |
| eyes | `eyes.smile.arc` | happy closed arcs for smiling emotions |
| eyes | `eyes.shout.open` | wide or angry open eyes for the shout emotion |
| eyes | `eyes.neutral.look_left`, `look_right` | optional glance drawings; without them gaze is expressed by head motion only |
| eyes | other `eyes.<set>.<state>` | optional emotion variants; a missing state falls back to neutral |
| brows | `brows.neutral`, `brows.raised`, `brows.furrowed` | both brows in one drawing each. optional `brows.sad` etc. |
| mouth | `mouth.<set>.rest`, `.m`, `.i`, `.e`, `.a`, `.o`, `.u`, `.fv` | the 8 core viseme drawings, for each of the sets `neutral`, `smile` (smiling talk) and `shout` (wide, loud). That is 24 mouth drawings. Any other set (sad, surprised) must also be complete. |
| mouth | `mouth.<set>.l` | optional tongue-up shape for Rhubarb H; without it H uses `e` |
| arms | `arms.rest`, `arms.<pose>` | optional hand and arm keyposes swapped per beat (`arm_pose` in a beat). They move with the body. |
| extras | any | optional effects (sweat drop, anger mark); drawn last, static unless a future renderer animates them |

**Emotions** are bundles in the manifest: `neutral` (mouth set neutral, eyes neutral, brows neutral), `smile` (mouths smile, eyes smile, brows raised) and `shout` (mouths shout, eyes shout, brows furrowed) are required; add others by naming their sets.

**Mouth shapes, what to draw** (Rhubarb letters in brackets; Preston Blair and Japanese anime practice):
| Drawing | Rhubarb | Shape |
| --- | --- | --- |
| rest | X | relaxed closed line |
| m | A | lips pressed shut: p, b, m. Must read as clearly closed and different from rest (firmer line, slight chin push) |
| i | B | slightly open, teeth visible: ee, consonants |
| e | C | mid open: eh, plus the in-between shape |
| a | D | wide open: ah |
| o | E | rounded, medium: oh |
| u | F | small pursed ring: oo, w |
| fv | G | upper teeth on lower lip: f, v. Clearly unlike m |
| l | H | optional: tongue behind teeth: l |
In Japanese TV anime three drawings (closed, half, open) carry most dialogue; this repo draws eight because our framing is a close-up, where timing and variety are judged harder.

## 6. File format
- **PNG, RGBA, 8 bit per channel, straight (non-premultiplied) alpha**, sRGB. Embed an sRGB profile or none (none is read as sRGB; the validator warns). No other profile.
- Anti-aliased edges, no halo from a removed background, no baked-in background anywhere; the canvas outside the art is fully transparent.
- No text in any layer.
- Registration is identical for all drawings of a swap group (see section 3).
- Keep identical ink line weight on every layer (manifest `line_art.ink_width_px`; tolerance in house key anime.package.line_weight_tol_pct) and use the manifest palette (at least house key anime.package.palette_adherence_pct_min percent of opaque pixels near a palette colour). Both are warnings that become errors under `--strict`; the owner's eye is the real test.

## 7. The manifest `character.json`
Schema: `skills/anime-character-package/schemas/character-manifest.schema.json` (JSON Schema 2020-12). Template: `skills/anime-character-package/templates/character.manifest.example.json`. The validator checks the schema with the `jsonschema` package when installed and with a built-in checker otherwise.

Top-level keys: `schema_version` ("1.0"), `status` (draft or approved), `placeholder` (optional boolean), `owner_exemption` (optional object), `character` (id, name, role, description, style_refs, likeness), `voice` (language ar, ar-EG, en, mixed-ar-en; phoneme_route), `canvas`, `palette` (ink, skin, skin_shadow, hair, accent required, more allowed), `line_art`, `anchors`, `animation` (mouth_method, fps, renderer), `viseme_map`, `emotions`, `layers` (list), `provenance` (records), `owner_decisions`.

**Placeholder packages and owner exemption:** Set `"placeholder": true` on the top-level manifest or on any entry in `layers[]` when a character or layer uses shape-only or temporary placeholder art. Provenance records whose `kind` or `source` is `"placeholder"` or `"shape-only"` are also treated as placeholder. `validate_anime_package.py` refuses any placeholder package for deliverables (exits non-zero) unless the manifest records `"owner_exemption": {"by": "<owner>", "date": "YYYY-MM-DD", "note": "<reason>"}` with all three fields non-empty.

**Viseme map** (fixed in v1.0, the schema enforces it): X -> rest, A -> m, B -> i, C -> e, D -> a, E -> o, F -> u, G -> fv, H -> l (or e when no l drawing exists).

**Arabic and English sounds to mouths** (proposal from articulatory basics; Ouni and Ouni 2007 confirm only that Arabic consonant visibility depends on the vowel context):
| Sound | Examples | Mouth |
| --- | --- | --- |
| open vowels: fatha, alif, long a | ـَ ا | a (D) |
| kasra, ya, English ee | ـِ ي | i (B) |
| Egyptian e | بيكم | e (C) |
| damma, waw, w | ـُ و | u (F) |
| Egyptian o | يوم | o (E) |
| bilabials | ب م, p b m | m (A) closed |
| labiodentals | ف, f v | fv (G) |
| interdentals and l | ث ذ ظ ل | e or l (H) |
| pharyngeals and glottals, invisible at the lips | ع ح ء ه ق | hold the neighbouring vowel |
| emphatics | ص ض ط ظ | as the plain consonant |

## 8. Provenance and licence
Every layer names a provenance record (`layers[].provenance`); a record lists the layers it covers (`applies_to`, ids or globs).
- `ai_generated`: tool, tool_version, date, prompt_file (the exact prompts, saved in the package), original_files (untouched outputs), licence (quoted terms for commercial use of output), terms_url, terms_checked (date), c2pa_checked (run `skills/ai-generated-asset-provenance/scripts/c2pa_probe.py` on every original). Follow `skills/ai-generated-asset-provenance` for the terms reading and the credit text; the old credit_required and credit_text fields are retired (the validator ignores them and warns; the locked v4final2 manifest still carries credit_required until the re-lock in issue #71 renames it), and under the owner's hidden-marker decision (2026-12-14 18:40) place no visible credit on the character and carry the provenance as hidden markers (C2PA manifest, container metadata) as that skill describes.
- `human_drawn` or `hybrid`: artist, date, licence or work-for-hire note, source files (PSD, CLIP, Krita) kept in `provenance/originals/`.
- `third_party_licensed`: terms_url and terms_checked; check `references/commercial-license-matrix.md`.
- `synthetic_test_fixture`: placeholder art for tests only.
- `synthetic_test_fixture` (the provenance `make_placeholder_package.py` writes) is treated the same way; only tests pass `--allow-fixture`. `owner_exemption` is written by the owner or on the owner's written instruction only: an agent never writes it on its own, `date` must be YYYY-MM-DD and `note` should link the owner message (issue or comment URL).
- `placeholder` or `shape-only` (in provenance `kind` or `source`, or boolean `placeholder: true` on the manifest or any layer): refused by `validate_anime_package.py` for deliverables unless `owner_exemption` (`by`, `date`, `note`, all non-empty) is recorded in `character.json`.
- `approved_by_owner` is true only after the owner approved that exact sheet; `status: approved` requires every record to be approved. An agent must never set these on its own.
- Never include anyone's trademarked character, studio art, or a likeness without consent.

## 9. Acting rules (60 fps, drawings on anime cadence)
Numbers are house keys under `anime.*`; sources are in section 16.
- **Cadence:** the file is 60 fps (house key anime.fps). Camera, head, breathing and hair move every frame. Drawings (mouth, eyes, brows) change at anime cadence: a mouth is held at least 4 frames (house key anime.mouth_min_hold_frames), 67 ms at 60 fps, about 8 frames median in the prototype. Never morph or warp a mouth; swap drawings.
- **In-between:** on a closed to wide jump (rest or m to a, and back) the first 2 frames (house key anime.mouth_inbetween_frames) of the new shape are the mid-open `e` drawing. Bilabial m is never skipped: a short m is extended, not removed.
- **Lead:** mouth targets lead the audio by 30 ms (house key anime.mouth_lead_ms).
- **Close after silence:** after 120 ms of silence (house key anime.mouth_close_silence_ms), measured as the frame energy more than 38 dB below the peak (house key anime.mouth_silence_db_below_peak), the mouth goes to rest. Outside any spoken word the mouth rests.
- **Keyposes per beat:** split the line into beats on pauses of at least 120 ms (house key anime.beat_pause_ms). Each beat has one keypose (head tilt, lean, brow, gaze, emotion, optional arm pose). Move into a pose with anticipation and an underdamped spring (overshoot, then settle), not a sine drift. Questions get a tilt and raised brows toward the end.
- **Nods:** the loudest 3 words (house key anime.nod_top_n_words) get a down-up head nod of 7 px (house key anime.nod_px); the first of them also gets a brow flick.
- **Blinks:** one every 2 to 3 s (house key anime.blink_interval_s) while talking, never a gap above 4 s (house key anime.blink_gap_max_s), placed in pauses and at beat changes, never inside a stressed word. A blink is half, half, closed x3, half x3 frames (house key anime.blink_sequence).
- **Breathing and idle:** a slow chest cycle (period about 3.4 s) plus a visible inhale before a phrase that follows a pause of 0.4 s or more. The head never freezes: a silent character needs a listening loop (see `cards/aspects/character-animation.md`).
- **Secondary motion:** hair pieces lag the head through springs with overshoot (follow-through).
- **Smoothness:** no head step above 1.0 deg or 3 px in a single frame (house keys anime.head_step_max_deg, anime.head_step_max_px).
- **Gaze:** glances on thought words and at beat changes; return to camera on the punchline.
- **Smear frames** for fast head snaps are an optional extra drawing; never smear a mouth.

## 10. Audio and timing
1. **Voice:** the recorded or cloned voice, mastered to the loudness in section 1, never sped up. Use `skills/anime-portrait-talking-rig/scripts/master_audio.sh` or `skills/loudness-mastering`.
2. **Words, aligned to what was spoken:** CTC forced alignment (`skills/word-captions-arabic-english/scripts/ctc_align.py`, house key captions.forced_alignment) or Whisper words. JSON list of `{word,start,end}` (the repo's `{w,s,e}` is accepted).
3. **Mouth cues:** Rhubarb Lip Sync 1.14 (MIT, offline): `rhubarb -q -f json -d dialog.txt --extendedShapes GHX -o mouth.json voice.wav`. English: give the exact dialog text. Arabic or mixed: add `--recognizer phonetic` (the script `build_anime_timeline.py --dialog` does it from the manifest `voice.language`).
   - **Unverified:** Rhubarb's phonetic recogniser on Egyptian Arabic has not been checked against a native transcription (one prototype line gave 32 cues, no f/v, plausible but unconfirmed). A text-driven Arabic mapper (letters plus diacritics, timed inside the CTC word spans) is the planned next experiment. Until then the owner's eye and ear decide, and the QA below only measures timing, not phonetic correctness.
4. **Gates in the timeline builder:** a cue only shows inside a spoken word (word span minus 40 ms before, plus 20 ms after), the energy gate closes the mouth in silence, the minimum hold is enforced, the in-between rule is applied.
5. `build_anime_timeline.py` writes `timeline.json` (per-frame layer ids for mouth, eye, brow and arm, head and body transforms, hair piece rotations, blinks, beats, cues, words, audio envelope).

## 11. Render path
- **Renderer: fframes 1.4.4, CPU backend**, for the character rig only: layer compositing, swaps, transforms and acting at 60 fps. Decided by the owner on 2026-12-12 (house key anime.renderer). Evidence: `research/fframe/EVALUATION.md` and the anime prototype comparison in `research/anime-acting/REPORT.md` section 6 (both in the retro-studio workspace, not the repo): the same 315 frame rig rendered in 3.0 s including encode against 6.7 s for the cairo path, SSIM 0.995 and PSNR 42.1 dB between the two outputs.
- **fframes never renders subtitles or any other text** (house key anime.renderer.text_rule). The generated markup is checked for text elements and the build stops if one appears. **Captions and text cards stay on Remotion (or cairo) and are composited on top of the fframes video.** Reason: fframes puts mixed Arabic and English in the wrong order unless every line is wrapped in bidi isolates (EVALUATION.md), and the repo's caption path (`skills/word-captions-arabic-english`, the Remotion `PhraseCaption`/`ActivePillCaption` components) already handles it.
- **Per-line build:** timeline values are baked into generated Rust, so each new line is a codegen plus a `cargo build --release` (about 10 s for a warm build). The toolchain, where it lives and the rebuild steps are in `skills/anime-character-package/references/FFRAMES-BUILD.md`.
- **Layers** are box-filtered from canvas to delivery size once, in premultiplied alpha (`package_media.py`), so fframes places 1x sprites and never has to downsample line art.
- **Intermediate encode:** CRF 16 x264 from fframes is generation 1 of the lossy count (house key qa_thresholds.generation_rule); muxing audio copies the video stream. The final Short encode is generation 2.
- **Preview:** `preview_anime_frames.py` draws chosen frames with Pillow using the same transforms (PSNR about 41 dB against the fframes output on the placeholder package, which is encode loss only). Use it for stills, strips and CI, not for delivery.
- **Other routes, not adopted:** Remotion/cairo drawing the rig (works, slower, was the prototype path); Live2D, Spine, Inochi2D, VRM and Blender as future owner-approved rigs. **Open owner decision, not decided here: whether Live2D's automatic audio-to-mouth (Motion-sync, CRI LipSync) counts as allowed.** It is automatic audio-driven parameter animation, not pixel generation, but it is automatic lip-sync. Keep `owner_decisions.live2d_crilipsync_allowed` at `pending` and do not use it until the owner answers.

## 12. QA acceptance criteria
A render is not shown to the owner until all of these pass. Run order: validator, timeline check, render, video checks, contact sheet.
| # | Check | Pass rule | Tool |
| --- | --- | --- | --- |
| 1 | Package valid | validator exit 0 (warnings read and explained) | `validate_anime_package.py` |
| 2 | All visemes present | 24 core mouth drawings plus the eye, brow, hair and body layers of section 5 | validator |
| 3 | Registration | anchors inside every swap drawing within tolerance; identical drawings flagged | validator and contact sheet |
| 4 | No warped frames | mouths and eyes are only swapped layers, never transformed per drawing; the contact sheet shows undistorted drawings at 2x | timeline structure plus `preview_anime_frames.py` |
| 5 | Minimum hold | every mouth run at least 4 frames, except the 2 frame in-between | `check_anime_timeline.py` |
| 6 | Closes in silence | rest or m within the gate plus one hold of silence | check |
| 7 | Bilabials close | every A cue of 3 frames or more shows m or rest | check |
| 8 | Mouth/audio offset | between -80 ms and +40 ms, positive meaning the mouth is late (house key anime.mouth_sync_offset_ms_range), and the openness-to-energy correlation at least 0.3 (house key anime.mouth_sync_corr_min). Provisional until the owner calibrates on real packages | check |
| 9 | Blinks and motion | no blink gap above 4 s, no head pop | check |
| 10 | Safe zones | eyes, brows and mouth anchors, with head motion, inside the safe area | check (with `--package`) |
| 11 | Frame rate and size | 1080x1920 at 60 fps, duration equals the voice | `ffprobe` |
| 12 | Loudness | -14 LUFS (house key loudness.integrated_lufs), tolerance house key qa_thresholds.loudness_tol_lu, true peak at or below -1.5 dBTP (house key loudness.true_peak_max_dbtp) | `skills/loudness-mastering` ebur128 |
| 13 | No text in the character render | the generated markup has no text element | codegen check |
| 14 | Captions and gate | captions composited on top, then `video-qa-gate` on the final | repo gate |
| 15 | Eyes and ears | the owner watches on a phone at 0.25x for sync and at 1x for acting | owner |

Never present a render as final: say "for your approval".

## 13. Art generation brief, AI route (primary, owner decision 2026-12-12)
The owner approves the sheet; the agent produces it. Goal: one consistent character, then every layer registered on the same canvas.

**Method (consistency first):**
1. **Reference gathering:** collect the likeness references (several photos or existing portraits of the real person, front and 3/4, with and without glasses or beard as relevant) and write the style note (Persona 4/5 mood: bold colour, ink line, cel shading). Record the file names under `character.likeness.reference_files`.
2. **Master portrait:** generate one front-facing bust, neutral expression, mouth closed, eyes open, flat even lighting, plain flat background, no text, no watermark. Pick one by eye with the owner. This image fixes the palette, line weight, proportions and face. Save it untouched in `provenance/originals/`.
3. **Variants by edit, never from scratch:** feed the master as the reference image and ask the tool to change ONLY one thing (an expression, a mouth shape, an eye state), keeping the framing, pose, line weight and colours identical. Use the tool's image edit or reference mode. If it only offers text-to-image, generate with the master in the reference slot and a fixed seed; accept only results that overlay the master within the registration tolerance.
4. **Separate layers by cutting, not by asking for transparency:** AI tools return opaque images. Produce each asset on a flat key colour that appears nowhere in the character (for example pure green #00ff00 or the flat plain grey of the master background), then remove it with a deterministic colour key plus despill and a 1 px choke. Do not use a matting model listed in the commercial firewall of AGENTS.md. For face parts (eyes, brows, mouths) cut a feathered patch around the part from the aligned edit; for hair pieces cut the lock along its ink outline and rebuild what is behind it.
5. **Align and verify:** align every variant to the master with a translation-only registration on a region the edit did not touch; reject any variant that needs a shift above the tolerance or rotated or scaled. Then run the validator and look at the contact sheet at 2x.
6. **Never** ask a model to animate, to lip-sync, or to generate video of the character.

**Copy-paste prompts** (replace the angle brackets; keep the wording of the constants):
- Master: `Front-facing head-and-shoulders portrait of <character description, outfit, hair, glasses/beard>, Persona 5 style anime illustration: bold clean black ink outline of even weight, flat cel shading with one hard shadow tone, saturated limited palette (<palette>), large readable eyes, neutral relaxed expression, mouth closed, eyes open looking at the viewer, flat even lighting, perfectly plain flat <colour> background, no text, no logo, no watermark, no extra characters, centred, 4:5 framing with space above the head.`
- Likeness add-on (real person): `Caricature the person in the reference photos as an anime character: keep the hair shape, face shape, <glasses/beard/skin tone> recognisable; do not copy any existing anime character.`
- Mouth variant: `Edit the reference image. Change ONLY the mouth to <shape description>. Keep the face, eyes, brows, hair, outline weight, colours, framing and background pixel-identical. No other changes.` Shape descriptions: rest = "relaxed closed line"; m = "lips pressed firmly shut"; i = "slightly open, upper teeth visible, wide"; e = "half open, tongue not visible"; a = "wide open, teeth and tongue visible"; o = "round medium open"; u = "small tight round pursed"; fv = "upper teeth resting on the lower lip"; smile set = "same shape but smiling, corners raised"; shout set = "same shape but larger, mouth stretched open, intense".
- Eye variant: `Edit the reference image. Change ONLY the eyes to <open | half-closed with heavy lids | fully closed as a calm curved line | happy closed arcs ^ ^ | wide angry open | looking left | looking right>. Keep everything else identical.`
- Brow variant: `Edit the reference image. Change ONLY the eyebrows to <neutral | raised high | furrowed and angled down toward the nose>. Keep everything else identical.`
- Hair back or piece: `Edit the reference image. Show ONLY <the hair behind the head | the left side lock | the ahoge> on a flat <key colour> background; remove the face and everything else; keep the hair shape, colour and outline identical and in the same position.`
- Body only: `Edit the reference image. Remove the head and hair completely, showing only the neck, shoulders and clothes on a flat <key colour> background, same position and size.`
Save every prompt actually used, verbatim and in order, as `provenance/prompts-v1.md`. Record the tool, model and version, date and a quote of the output terms.

## 14. Art brief, human artist route (secondary)
Give the artist this text, the master reference and the palette.
- **Deliverable:** a layered file (PSD, KRA or CLIP) on a canvas of 2160x3840 px, sRGB, transparent background, plus the flat PNG export of each layer named as in section 2. Source files are delivered too.
- **Character:** <description and references>. Style: Persona 4 and 5 bust portraits: bold ink line of constant weight (<n> px at this canvas), flat cel shading with a single shadow tone, limited saturated palette (give hex codes). Original design only; no copied characters.
- **Layers:** body (no head); head (no eyes, brows, mouth or front hair); hair back; hair front; at least one loose hair lock or accessory as its own layer with its attachment point marked; eyes as a left+right pair in one layer: open, half, closed, happy arc, wide open, look left, look right; brows as a pair: neutral, raised, furrowed; 8 mouth drawings (rest, m, i, e, a, o, u, fv) in each of three sets (neutral, smile, shout); optional tongue-up l, blush, hand and arm poses.
- **Registration:** all layers drawn in the same neutral pose on the same canvas, so stacking them with no movement gives the finished character. Mouth, eye and brow drawings must overlay the same spot. Do not flatten or merge layers; do not bake in a background or text.
- **Rights:** work for hire or a written licence for commercial video use by the channel; the artist's name and the date go in the provenance record.
- **Review:** the owner reviews the contact sheet; two revision rounds are included.

## 14a. Real motion only (hard rule)
Anime characters move with **real animated frames at 60 fps**: drawn layers, drawing swaps (mouths, eyes, expressions) and rigid transforms of whole layers. Banned, as for ambient backgrounds: mesh or displacement warping of a still, liquify or ripple filters, AI frame interpolation or morphing between drawings or stills, Ken Burns zoom or stretch used as animation, depth-map 2.5D warps, and upscaled or low-quality frames. Held or duplicated frames beyond the declared drawing cadence are not allowed. A manifest entry that names a warp or distortion transform is rejected. The scope stays Automatest and school or course projects: the validator rejects `scope.brand: retro` and `--for-brand retro` (house key anime.scope). Ambient backgrounds for retro are a separate package (`skills/ambient-background-package`).

## 15. Open questions (owner decisions pending)
The list below is tracked with status, team input and candidate A/B arms in `references/OPEN_DECISIONS.md`.
1. Live2D automatic audio-to-mouth (Motion-sync, CRI LipSync): allowed or not. Pending; not used.
2. Calibration of the provisional thresholds (mouth offset window, correlation floor, head step, palette and line-weight warnings) on the first approved package.
3. Whether the Rhubarb phonetic route is good enough for Egyptian Arabic, or the text-driven Arabic mapper should be built first.
4. A durable home for the fframes toolchain (it lives in a research folder today; see FFRAMES-BUILD.md).

## 16. Sources
- Mouth drawings and timing: CGWORLD.jp 口パク; fantasist.org G-03 (mouth sync) and D-03 (コマ打ち, on 1s, 2s, 3s); Film Art, Inoue Toshiyuki on timing.
- Rhubarb Lip Sync README (shapes A to H and X, extended shapes, recognisers): https://github.com/DanielSWolf/rhubarb-lip-sync
- Blinks (about 17 per minute at rest, 26 in conversation): Bentivoglio et al. 1997, Mov Disord. Brows are communicative, not pitch by-products: Cavé et al. 1996. Head motion aids speech perception: Munhall et al. 2004. Gaze: Lee, Badler and Badler 2002.
- Sound-to-picture tolerance: ITU-R BT.1359-1 (detectable when sound leads by about 45 ms or lags by about 125 ms).
- Persona look: Famitsu CEDEC+KYUSHU 2017 session; Production I.G; Guilty Gear Xrd GDC talk (limited animation, held poses).
- Full list with links, and what could not be verified: `research/anime-acting/REPORT.md` in the retro-studio workspace.
