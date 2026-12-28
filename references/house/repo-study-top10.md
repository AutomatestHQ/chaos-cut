# Video-skill repo study (top-10 ranking + Raycfu reel list), 2026-12-11

> Repo copy of the box study `retro-studio/research/revamp/REPOS.md`; per-repo cited digests stay on the box in `research/revamp/repo-digests/`. Evidence file: allowed to quote raw numbers (tests/test_cards.py ALLOWLIST).

Owner request (the owner, t29u): "research every single skill from these and fold the learned lessons into our workflow"; added scope: the second list in the Facebook reel `https://www.facebook.com/share/r/1Eeayd1AJN/` ("10 free github repos that turn Claude into your video editor", Raycfu, 31 s).

Method: every repo shallow-cloned to `research/revamp/repos-src/` (read-only reference copies, not vendored). Each repo was read by a dedicated read-only reader pass (README, every SKILL.md, the main reference docs, scripts and templates); the cited digests with file paths and exact numbers are in `research/revamp/repo-digests/<owner>_<repo>.txt` (evidence for every lesson below). I then verified the key claims against the source files and decided adopt / adapt / reject against the house rules in `FINDINGS.md`. Stars and licences read from the GitHub API on 2026-12-11 22:45 (UTC+2). No code was copied from any repo; adopted items are rules and numbers (ideas), credited by repo + path. The reel video and frames are in `research/revamp/reels/` (yt-dlp, no login needed).

Verdict key: ADOPT = folded into a card as is; ADAPT = folded with a house change; REJECT = not adopted, reason given. "Card" = the vp-revamp card now holding it.

## Name corrections (screenshot misreads)
- `mrmidev/claude-animated-shorts` -> **mromidev/claude-animated-shorts**
- `natehenkai/herk-edit-kit` -> **nateherkai/herk-edit-kit**
- Stars have grown since the screenshot (HyperFrames 91.5k -> 98.7k etc.); bang-motion (3.7k) now outranks Herk (3.5k).
- Reel names were given without owners; resolved by search (confidence noted per entry).

## Measured test (house value challenged by repos)
Encode A/B, 10 s of the Control v3 re-render plate (`rerender/render/video_plateonly.mp4`, lossless FFV1 reference), script `repo-tests/enc_ab.sh`, log `repo-tests/enc_ab.log`:

| Recipe (source) | kbit/s | SSIM All |
| --- | --- | --- |
| House: x264 slow, tune film, CRF 18, aq-mode 3 | 12 339 | 0.98791 |
| ghost-editor `finals.py`: slow, CRF 16, maxrate 20M | 13 857 (+12%) | 0.98865 (+0.0007) |
| claude-shorts `export.sh` YouTube: slow, ABR 12M | 10 824 | 0.98697 (-0.0009) |
| Herk / ffmpeg-skill: medium, CRF 18 | 9 798 | 0.98640 (-0.0015) |

Verdict: keep the house encode. CRF 16 buys +0.0007 SSIM (invisible) for +12% size before YouTube re-encodes anyway; the cheaper recipes lose more than they save on a grainless, denoised plate. (libvmaf is not built into the box ffmpeg; SSIM only.)

Not testable with our data: the "voice at frame 0" hook rule that every repo states. No repo cites measured retention for voice-first vs a silent visual cold open, and OpenMontage's own long-form sheet puts the visual hook at 0:00-0:03 and the verbal hook at 0:03-0:08, which is our rule. House rule kept; what we adopted is the compatible part (frame 0 never flat, text + motion hook inside the cold open by 0.5 s). Proper proof needs YouTube Studio "stayed to watch" on A/B uploads, which needs the owner's yes to publish.

---

## Top-10 ranking

### 1. HyperFrames - https://github.com/heygen-com/hyperframes
98.7k stars, **Apache-2.0**. HeyGen's HTML+GSAP -> deterministic MP4 framework; nine skills (contract, CLI, registry, media-use, reverse-any-video, style sampling, Figma, slideshow, Remotion port).
- ADOPT: frame 0 is the thumbnail, never black/logo-only; hook by ~0.5 s (visual) -> `retention-editing` (`story.md`, `types/vertical.md`).
- ADOPT: `dead_stretch` >3 s fails; `blank_span`, `sweep_static` -> `retention-editing` / `qa-gate` (`review.md`).
- ADOPT: caption groups 2-3 / 3-5 / 4-6 words by energy; break on pauses >=150 ms; read-hold 0.5 s + 0.3 s/word, last line 2 s -> `captions-ar-en` (`captions.md`, `lint-validate-inspect.md`).
- ADOPT: Arabic never animated per letter (letters join only inside one element) -> `captions-ar-en` (`motion.md`).
- ADOPT: exits 40-50% shorter than entrances; word stagger 60-120 ms; next element at 30-50% of previous; springs chosen by damping ratio, never on opacity/colour; "busy -> remove a third" -> `motion-graphics-beats` (`motion.md`, `review.md`).
- ADOPT: review loop: seam frames +/-0.2 s, phone sheet 360 px, notes `t=4.2s . where . problem -> change`, P0/P1/P2, never a /10 score -> `qa-gate`.
- ADOPT: SFX first transient one frame after the picture -> `loudness-mastering`.
- ADOPT: times are frame/fps floored (2.766666, not 2.767) -> `motion-graphics-beats`.
- ADAPT: previews with `-g <fps>` so seeking does not freeze -> `qa-gate` (preview only; final keeps the house encode).
- REJECT: 90%/80% action/title-safe (smaller than our 180/420/144 box); allowed true peak -1 dBTP and limiter -1 (house is stricter); grain/LUT film looks on the whole frame incl. faces; Real-ESRGAN with no face exception; `generate --type lipsync` (mouth-warp); HeyGen catalog music bed (not royalty-free/self-synth); proxy encode recipe (measured above).

### 2. OpenMontage - https://github.com/OpenMontageInc/OpenMontage
87.0k stars, **AGPL-3.0** -> ideas only, no code. Agentic studio: 12 pipelines, stage-director markdown, self-review, checkpoints.
- ADOPT (evidence for house rule): long-form sheet "0:00-0:03 visual hook, 0:03-0:08 verbal hook", "first frame must match thumbnail" (`skills/creative/long-form.md`) -> supports silent cold open; cited in `retention-editing`.
- ADOPT: explainer budgets (one concept per scene, new visual every 3-5 s, 1-3 s silence after a key insight) -> `explainer-structure` (`skills/creative/storytelling.md`).
- ADAPT: pacing "visual change every 1-3 s, no static hold >3 s" -> already house (`retention-editing` change every 2-3 s; dead stretch key).
- REJECT: short-form "voice starts immediately at 0-1 s" (house cold open; no measured proof); B-roll 5-8 s and 35-50% of runtime (fair use is <=3 s); "film grain" in every cinematic prompt; quoted retention statistics (unsourced numbers, not used as evidence).

### 3. Video Shotcraft - https://github.com/Vincentwei1021/video-shotcraft
26.5k stars, **Apache-2.0**. Remotion product promos: 124 shot recipe cards, beat sync, sound design, JianYing export.
- ADOPT (pattern): one recipe card per shot type with fixed params is the same "card" architecture we just built; confirms the shape. Beat-sync rule (cuts on the beat grid, fps*60/BPM) -> `motion-graphics-beats` rule "cuts and actions on beats" via HyperFrames wording.
- REJECT: product-promo camera language (orbit/macro product shots) - not our content; CRF/encode defaults (Remotion CRF only, measured above).

### 4. FFmpeg Skill - https://github.com/kajisho5/ffmpeg-skill
16.0k stars, **MIT**. 41 FFmpeg tools with a machine contract + MCP server.
- ADOPT: `check.py --content` warns on a flat first frame (feed shows frame 0) -> `retention-editing`.
- ADOPT: Arabic via `drawtext` only joins with libfribidi; libass (ASS) shapes correctly -> `captions-ar-en` (`references/gotchas.md`).
- ADOPT: never rewrite cue text to fit; hold a cue >=1.0 s -> already covered (script-aligned captions; read-hold key).
- ADAPT: pacing profiles (sns-short keeps 90-180 ms silences, pads 30/60 ms) -> folded as "keep breath, never speed the voice" in `retention-editing` (we use Herk's measured breath values).
- REJECT: tool re-encodes at x264 medium CRF 18 (measured: -0.0015 SSIM); 60->30 fps conform for gameplay B-roll (it says itself it is choppy for fast motion).

### 5. Remotion Skills - https://github.com/remotion-dev/skills
9.2k stars, **no licence file** (Remotion itself is under its company licence; our Remotion licence item is still open) -> ideas only. Authoritative for Remotion practice.
- ADOPT: `useCurrentFrame()` + `interpolate()`/`spring()` only; no CSS transitions/Tailwind animate; `<ThreeCanvas>` without `useFrame()`; transitions shorten timelines, overlays do not; `calculateMetadata`; `@remotion/media` -> `motion-graphics-beats`.
- ADOPT: `arabic-text.md` (dir=rtl, animate words, ZWJ for per-letter, avoid letterSpacing/textTransform, Noto Naskh) -> `captions-ar-en`.
- ADOPT: one focal thing per scene -> `explainer-structure`.
- REJECT: example layout insets 80/100 px (smaller than house box); `lut()` and noise textures on footage (no LUT on faces, no grain); meme SFX list (vine-boom etc., not royalty-free); `modnet` matting (house is BiRefNet -> ViTMatte, measured).

### 6. Animated Shorts - https://github.com/mromidev/claude-animated-shorts (screenshot read "mrmidev")
6.8k stars, **MIT**. three.js + Remotion 2D-characters-in-3D story Shorts.
- ADOPT: story beat order (absurd fact -> setting in 1-2 lines -> 3-4 escalating actions -> snap -> analogy -> rule -> callback; never narrate what is visible) -> `explainer-structure`.
- ADOPT (supports house): mouths are static expressions, no talking-mouth lipsync -> consistent with the no-mouth-warp rule.
- ADAPT: reactions land 0-3 frames before the word -> captions `lead_frames` / motion on the word.
- REJECT: voice at frame 1-4 (house cold open); master -15 LUFS / -1.2 dBTP (house -14 / -1.5); render at `--scale 1.3333` to 1440x2560 then upload (not tested; noted as a candidate experiment, see "Open").

### 7. Anything2Explainer - https://github.com/Vincentwei1021/anything2explainer
4.0k stars, **PolyForm Noncommercial 1.0.0** -> ideas only (no code; commercial channel).
- ADOPT (idea): one persistent world/camera, chapter progress bar, open inside a situation not a definition, ending reframes the opening -> `explainer-structure`.
- ADOPT (idea): fully still >3 s is a defect -> `retention.dead_stretch_max_s`.
- REJECT: 1280x720 canvas and its safe area; no-box single-frame captions in Chinese typography.

### 8. Herk Edit Kit - https://github.com/nateherkai/herk-edit-kit (screenshot read "natehenkai")
3.5k stars, **MIT** (AIS brand assets excluded). Talking-head -> HyperFrames edit; 15 skills.
- ADOPT: hook gate ("in the first 3 s is someone convinced to watch to the end?"), build three openings -> `retention.openings_to_compare`.
- ADOPT: silence cuts keep breath 0.14-0.24 s by context; never speed the voice; jump-cut air with real room tone 4-8 frames, 10 ms fades -> `retention.jump_cut_air`.
- ADOPT: captions 1-3 words, on screen 2 frames before the word, accent face on a minority of chunks, never two in a row, never over mouth/chin -> `captions-ar-en`.
- ADOPT: measure loudness on the encoded file; mono meter reads ~3 dB low -> `loudness-mastering`.
- ADOPT: graphics enter 0.15-0.25 s ahead of the word; open-loop re-show -> `explainer-structure`.
- REJECT: "grain overlay - always" and a fixed CSS face grade (contrast 1.08/saturate 1.08) on every short (house: no grain, gentle measured grade); safe zone text to y=1600 (inside bottom 420); mix limiter -1.2 dB; licensed/third-party music.

### 9. Bang Motion - https://github.com/bangtutorial/bang-motion
3.7k stars, **MIT**. Browser motion graphics (openers, bumpers, kinetic type, five explainer styles), single index.html.
- ADOPT: "anti-PPT": one shot one statement, on-screen lines <=5 words, a claim over 6 words is a bug -> callout rule in `explainer-structure` (one focal thing) and caption groups.
- ADOPT: cold-open menu: in medias res (object already moving at frame 1), "sound first" hit then picture, giant edge-cropped word -> fits our silent-voice cold open (SFX allowed, voice not) -> `retention-editing` frame-0 rule.
- ADAPT: camera always breathes (+/-4-5% per scene, sine in/out) -> our punch-in cap stays; slow push on holds is allowed inside it.
- REJECT: GSAP `back.out(1.9-2)` overshoot as default (too cartoony for brand beats; allowed only for pixel companion gags).

### 10. Video Talkcraft - https://github.com/Vincentwei1021/video-talkcraft
2.8k stars, **PolyForm Noncommercial 1.0.0** -> ideas only.
- ADOPT (idea): one hero per beat; demote old elements before the next anchor; at most 3 element groups on screen -> `motion-graphics-beats` (one effect per beat already house).
- ADOPT (idea): exits always lighter than entrances -> `motion.exit_to_entrance_ratio`.
- REJECT: "no naked cut" 12-16 frame overlaps everywhere (our talking-head Shorts are hard-cut by measured reference: ghost-editor 113/119 hard cuts); single slow camera curve only (conflicts with our beat punch-ins, which we keep).

## Reel list (Raycfu, FB reel) - items 2 (FFmpeg Skill) and 9 (HyperFrames) are already above

### R1. Ghost Editor - https://github.com/kurbaitaev/ghost-editor (resolved by search; description matches)
1.3k stars, **MIT**. Raw talking-head take -> one reel, 19 styles, HyperFrames.
- ADOPT: talking-head budgets: face on screen >=65%, full-screen B-roll <=25%, <=3 inserts/min, <=2 punchy transitions, hide jumps by shot-size change not zoom-on-every-cut -> `retention.*`.
- ADOPT: SFX role offsets vs voice p95 (ui -14, whoosh -12, impact -8 dB), 6-12 hits/min max, never the same meme twice, never on a word; duck 0.25 s before speech, release 0.4 s -> `sfx_mix.*`.
- ADOPT: caption OCR check >=48 px and >=3:1 contrast; one keyword per phrase -> `captions.*`.
- ADOPT: approval sheet (frame 0, 1.5 s, every cut and beat) before the final render; QA at most 3 rounds then stop -> `qa_review.*`.
- ADOPT (supports house): denoise is speech-only DeepFilterNet; no upscaling faces; "plate must run to the end, check the last 0.4 s for the loop".
- REJECT: hook text at frame 0 with voice (house cold open); CRF 16 final (measured); film grain looks; meme SFX ripped from YouTube; Instagram-default safe box (top 220/right 130 differs from house).

### R2. Claude Shorts - https://github.com/AgriciDaniel/claude-shorts (resolved by search)
800 stars, **MIT**. Long video -> scored 9:16 shorts; faster-whisper, Remotion captions, platform export.
- ADOPT: segment scoring rubric (hook 30, coherence 25, emotion 20, value 15, payoff 10; >30% filler penalised; never start mid-sentence) -> `retention-editing` (for long-form -> Shorts mining).
- ADOPT: mechanical validate (exact 1080x1920, h264, audio present not silent, duration and size caps) -> `qa-gate`.
- ADOPT (supports house): faster-whisper large-v3, word timestamps, CUDA float16 (our ASR card already measured this).
- REJECT: hook overlay at y=40 and captions at bottom 350 (inside our unsafe bands); export `loudnorm` TP -1 and ABR 12M (measured); stream-copy cuts (keyframe-inaccurate).

### R3. MotionClone - https://github.com/blixvip/MotionClone (resolved: the MIT HyperFrames "rebuild a reference video as an editable project" repo; `LPengYang/MotionClone` is an unrelated ICLR research model)
715 stars, **MIT**.
- ADOPT (workflow idea): reverse-engineer a reference motion piece into an editable composition, then render a side-by-side comparison against the original to prove the match -> noted for `motion-graphics-beats` Level 3 as the way to study a reference stinger; not a card rule.
- REJECT: draws audio at t=0 (cold open); linear interpolation of sampled frames as the final motion (fine for cloning, not for brand beats).

### R4. Motion Skills - https://github.com/iart-ai/motion-skills (resolved by search: "50 skills for motion graphics, animation and video"; matches "animated text, moving charts and explainer videos"; medium confidence)
2.9k stars, **MIT**.
- ADOPT: explainer split problem ~20 / solution ~15 / how ~45 / payoff+CTA ~20; VO ~2.0-2.3 words/s -> `explainer.words_per_s` and beat order.
- ADOPT: talking-head rhythm: open and close on the speaker; no speaker-only stretch longer than ~8 s; overlay text is key words not the sentence; visual lead ~6 frames -> `retention-editing` / `explainer.graphics_lead_s`.
- ADOPT: stills-before-encode review -> same as our approval sheet.
- REJECT: launch-film "say the name in the first 2 s" for Shorts (voice cold-open conflict).

### R5. yt-dlp - https://github.com/yt-dlp/yt-dlp
214.7k stars, **Unlicense**. Downloader.
- ADOPT (tool, already in use for research): used for this reel. Rule unchanged: downloads only for research/reference or <=3 s fair-use clips, logged in the licence log (`broll-licensing`).

### R6. Whisper - https://github.com/openai/whisper
114.5k stars, **MIT**.
- Already house: faster-whisper (CTranslate2 port of Whisper) with the measured GPU profile in the `captions-ar-en` card. No change. Ghost-editor's anti-hallucination settings (no_speech 0.6, compression ratio 2.2, hallucination_silence 1.0) noted as a candidate for the ASR card after a WER check.

### R7. Three.js Skills - https://github.com/CloudAI-X/threejs-skills (top-starred "threejs skills" repo; matches "up-to-date 3D knowledge for scenes, lighting and camera moves")
5.1k stars, **MIT**. 13 Three.js API skills; no video/editing content.
- ADOPT (narrow): for `@remotion/three` scenes use frame-driven animation (Remotion rule wins over its `useFrame`/clock examples); tone mapping + sRGB output so 3D renders match the brand palette -> covered by the Remotion rule in `motion-graphics-beats`.
- REJECT: film-grain postprocessing pass; anything realtime-only (OrbitControls, clocks).

### R8. Awesome Claude Video Skills - https://github.com/zhuyansen/awesome-claude-video-skills
3.7k stars, **CC0** list (each entry has its own licence). Index of ~180 repos; used here to resolve the reel names. Candidates worth a later look (not studied in depth this round): `aaksa/facecammaxxing` (text behind head, talking-head), `echris6/motion-video-kit` (independent review loop), `ghost1412/shorts-generator` (speaker-switch reframing).

## Open / next experiments (not decided)
- Render at 1440x2560 for upload (mromidev): may raise YouTube's quality tier for Shorts; needs a test upload -> needs the owner's yes.
- Whisper anti-hallucination thresholds: WER check on ep01/ep02 before adopting.
- Voice-at-frame-0 vs silent cold open: only YouTube Studio retention on real uploads can settle it.

## Addendum (2026-12-20): `FHD81/media-enhancement` (`#175`) - REJECT
- **Pinned source:** `https://github.com/FHD81/media-enhancement` @ `2f4524b5458458474bdd9bcd3ae26231980d94b0` (`v1.8.12`, `NOASSERTION` closed-source freeware).
- **Verdict:** **REJECT** for `chaos-cut` on Linux workstation RTX 3060 6 GB.
  - Ships closed-source Windows binaries (`NOASSERTION`) plus restricted NVIDIA VideoFX `1.3.0`; Linux NGX reports `VSR_Available=0`.
  - Depends on RTX 40/50 VFG lock and AI frame interpolation (banned; `broll_conform.py` uses frame duplication only).
- **Newly blocked traps audited alongside `#175` / `#176`:**
  - `BasicVSR++` / `SPyNet` (`FlyingChairs` prohibits commercial use)
  - `4x-UltraSharpV2` (`CC-BY-NC-SA-4.0`, mixed into `PBRify` V3/V4)
  - `igv/FSRCNNX` (`GPL-3.0`)
  - `FlashVSR` (`>= 8 GB` VRAM, OOM on 6 GB RTX 3060)
- **Approved Linux replacement:** Opt-in `--upscale-retro` in `shared/scripts/broll_fetch/broll_conform.py` using LGPL-2.1+ pre-clean + SHA-256-pinned `shared/shaders/retro/` (`KrigBilateral.glsl` `LGPL-3.0-or-later`, `NVScaler.glsl` `MIT`, `krig_nis_combined.glsl` `LGPL-3.0-or-later AND MIT`, `FSR.glsl` `MIT` v1.0.2 `libplacebo.so.338`-compatible revision) + optional `extras`-profile `4x-PBRify_UpscalerDAT2_V1.pth` (`CC0-1.0`, `ambientCG + PolyHaven V2`, pretrained on Kim2091 CC0 `4x-DAT2_mssim_Pretrain`).
- **Reopen trigger:** Only if upstream releases open-source commercial-permissive (`MIT`/`Apache-2.0`/`BSD`) Linux-native source without non-commercial weights or AI frame interpolation.
