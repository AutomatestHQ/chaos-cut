# Motion and "no reference footage" generation: research and adoption (2026-12-12)

Owner requests t121u to t123u: adopt the video-generation skills from two Facebook reels for Automatest B-roll, SHAFT and ChaosEngine tutorials and installs, launch and feature videos, and animated title openers. retro is Shorts-only; Automatest has Shorts and long-form. Stack: Remotion 1080x1920, Handjet only, house safe zones, Arabic RTL with inline LTR, house loudness target. Nothing was posted, commented or messaged anywhere; the reels were not re-opened (their content came from the delegating brief). Repo data below was read from GitHub on 2026-12-12 (API fields: licence, stars, last push).

## Decision in one paragraph
Adopt two **methods** and write our own code for them; vendor no third-party code.
1. The public "Cinematic Skill" method (story, owner gates, licensed images, voice-timed hits, one continuous camera, self-review) becomes `skills/no-source-documentary-broll`, built on Remotion with a Wikimedia Commons licence gate.
2. A Remotion title opener in Handjet, Arabic-safe, seek-safe, with a lint that audits any borrowed animation code, becomes `skills/motion-title-openers`. The libraries in the five-repo reel are excellent for Latin SaaS motion, but their text effects split per letter, which breaks Arabic joins (measured below), and their look is not Handjet.

## Source 1: Nick Saraev's "Cinematic Skill"
- The reel text (as briefed): one prompt gives a narrated documentary: research, script, free archive photos, voice-over, one cinematic camera move, maps, stamps and numbers on the exact word, SFX, music, captions.
- Nick's link, `go.nicksaraev.com/cinematic`, opens his paid community page (Maker School) and shows no repo or file ([page](https://go.nicksaraev.com/cinematic)). Nothing was joined, bought or messaged.
- A public skill with the same name and every feature of the reel exists: **Moh4696/cinematic-skill**, MIT ([repo](https://github.com/Moh4696/cinematic-skill), README: "Narrated cinematic films, built entirely from code"; writes script, finds public-domain photos with licences, one continuous camera move, stamps/highlighters/numbers on the narrator's word, SFX, optional score, captions). Third-party write-ups point to it: [OHREN_Lab](https://ohrenlab.com/resources/claude-documentary-cinematic-skill/), [artea.in guide](https://www.artea.in/blog/how-to-make-a-documentary-video-from-any-topic-with-claude-free-skill-no-video-credits-needed). I could not prove that it is the file Nick shares by DM; treat it as "the same method, public, MIT".
- Fit: its engine is Python + Skia, 16:9 (draft size 1280x720), fonts Bebas Neue and friends, no RTL, no vertical. CPU only, so it would run on the GPU workstation, but it does not meet our stack. Verdict: **adopt the method, re-implement on Remotion** (done: `no-source-documentary-broll`).

## Source 2: Artem Novitckii, "5 free GitHub repos that turn Claude into a motion designer"
His resources page lists the video of 10 Dec 2026 and names: cinetic, reanimate, motionmaxxing and librosa (page: [novitckii.com/resources](https://www.novitckii.com/resources/)). The fifth repo is not named in the text I could read (likely a video/audio tool; WhisperX appears next to librosa in third-party indexes). The "192 ready-made animations" in the reel is cinetic 2's own motion library ([cinetic README](https://github.com/Leonxlnx/cinetic)), not a sixth repo. A different post by another creator lists seven repos ([guide](https://guides.aicreativeos.com/guides/claude-motion-repos/)); I did not mix them in.

## Candidates

Verdicts: ADOPT-METHOD (we write our own code, credit logged), REFERENCE (read, no code taken), HOLD (licence problem), SKIP.
"workstation" = runs on the RTX 3060 Laptop 6 GB. Remotion pieces render in headless Chrome and are CPU-bound for flat 2D motion; WebGL or three.js pieces also use the GPU.

| # | Name and URL | Licence | Last push, stars | Remotion | Fit with our pipeline | workstation | Verdict |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | [Leonxlnx/cinetic](https://github.com/Leonxlnx/cinetic) (directing skill + Remotion kit + 192 pieces) | MIT (LICENSE and skill LICENSE.txt) | 2026-11-29, 1.8k | Yes, pins 4.0.545 (we pin 4.0.548), React 19 | Launch-film directing method is exactly right for SHAFT and ChaosEngine launches. Kit is Latin-only, Inter/Geist fonts, three.js/r3f dependencies, SaaS UI oriented. `BlurSweep` splits per letter and fails our lint (below). 43 type pieces, 20 contain a per-glyph split. | Yes (2D); its 3D pieces need WebGL | ADOPT-METHOD: beats, one world, joins, motion rules go into our launch/tutorial work. No code vendored. Single pieces may be ported per word after the lint. |
| 2 | [Tejashmakwana/motionmaxxing](https://github.com/Tejashmakwana/motionmaxxing) | Apache-2.0 (NOTICE; bundles GSAP 3.12.5 under the GreenSock Standard Licence, "not open source", plus three.js MIT, Inter OFL) | 2026-10-06, 2.1k | No: HyperFrames HTML + GSAP runtime | Good ideas (scripted look/lint gates, eases measured from 53 films); different renderer; its own KNOWN-LIMITS: WebGL renders at about 7 to 11 fps, "early release". | Chrome WebGL, slow | REFERENCE. Do not vendor GSAP. Belongs next to the orchestrator's `avatar-hyperframes-character-eval`, not our Remotion line. |
| 3 | [NiazMorshed2007/reanimate](https://github.com/NiazMorshed2007/reanimate) | MIT | 2026-10-31, 3.8k | Outputs React/CSS/GLSL code | Reverse-engineers an existing animation from a site or video. That is the opposite of "no reference", and copying someone's designed motion is a design-rights risk. Useful only to rebuild our own earlier animations (for example the Control v4 pixel dissolve) from our own footage. Not the Haskell [reanimate/reanimate](https://github.com/reanimate/reanimate) (Unlicense, SVG, not React). | Playwright + Chrome | SKIP for generation; REFERENCE for rebuilding our own motion |
| 4 | [av/remotion-bits](https://github.com/av/remotion-bits) | **No LICENSE file in the repo**; package.json and npm say MIT; GitHub reports none | 2026-09-15, 527 | Yes (remotion >= 4) | Text reveals, particles, 3D scenes, MCP search. Stale for three months. | Yes | **HOLD**: blocked by our rule on unlicensed code until the author adds a LICENSE file or the owner accepts the npm field. |
| 5 | [remocn/remocn](https://github.com/remocn/remocn) | MIT | 2026-12-06, 2.2k | Yes, shadcn registry, copy source | Most active library; 256 MIT text effects. Of 63 text-named effects, 40 contain a per-glyph split pattern; our lint flags 10 unguarded splits, 12 non-Handjet fonts and 11 letter-spacing uses across the first 40 text effects. Need a per-word port for Arabic. | Yes | ADOPT-METHOD: port single effects per word after the lint, log each in the licence log. Nothing copied yet. |
| 6 | [Moh4696/cinematic-skill](https://github.com/Moh4696/cinematic-skill) | MIT | 2026-11-09, 1.8k | No: Python + Skia | See Source 1. About 6 minutes for a 92 s 1080p film on a 16 GB laptop (their README). | Yes (CPU) | ADOPT-METHOD (done) |
| 7 | [Raashot12/documentary-reel](https://github.com/Raashot12/documentary-reel) | MIT | 2026-11-29, 0 | Yes, 9:16 reels, Remotion "case file" template | Closest shape to ours (vertical documentary reels, QA), but brand new, 0 stars, unreviewed. | Yes | REFERENCE |
| 8 | [sexybells/video-studio-mcp](https://github.com/sexybells/video-studio-mcp) | MIT | 2026-07-28, 0 | Yes, 9:16 | Wikimedia Commons + paid ElevenLabs voice + Remotion; we clone our own voices. | Yes | REFERENCE |
| 9 | [heisssen/render-engine](https://github.com/heisssen/render-engine) | MIT | 2026-10-21, 0 | Yes | Config-driven long documentary engine (maps, dubs, whisper cuts); long-form idea source for Automatest. | Yes | REFERENCE |
| 10 | [kairo-labs-ai/vintage-documentary](https://github.com/kairo-labs-ai/vintage-documentary) | NOASSERTION | 2026-11-17, 0 | No (HyperFrames) | Licence not asserted. | n/a | **HOLD** |
| 11 | [artemnovitckii/claude-animation-skills](https://github.com/artemnovitckii/claude-animation-skills) | MIT | 2026-12-06, 2.5k | three.js based | Eleven no-footage styles (stick figure, route map, line graph, low-poly, voxel, 3D cartoon). Good Automatest B-roll ideas; WebGL/three.js renderer and Instagram safe area, not ours. Not reviewed in depth. | WebGL, untested | REFERENCE; candidate for a later A/B |
| 12 | [librosa/librosa](https://github.com/librosa/librosa) | ISC | 2026-12-12, 10.0k | n/a (Python audio) | Beat and tempo detection to cut on the music; optional for launch videos. | CPU | ADOPT as optional tool (no code written) |
| 13 | [m-bain/whisperX](https://github.com/m-bain/whisperX) | BSD-2-Clause | 2026-11-21, 26.7k | n/a | Word timings; we already have the transcription pipeline. | GPU | SKIP (already covered) |
| 14 | [remotion-dev/skills](https://github.com/remotion-dev/skills) | **No LICENSE file** | 2026-12-07, 9.2k | Official | Agent skills from the Remotion team. Reading is fine; do not copy. | n/a | REFERENCE |
| 15 | [heygen-com/hyperframes](https://github.com/heygen-com/hyperframes) | Apache-2.0 (docs: MIT or Apache-2.0) | 2026-12-12, 98.9k | No: HTML to video | Already assessed by Orchestrator for character explainers. | Chrome | REFERENCE |
| 16 | [Vincentwei1021/video-shotcraft](https://github.com/Vincentwei1021/video-shotcraft) | Apache-2.0 | 2026-12-09, 26.6k | Yes | 124 shot recipe cards for product promos (from the other creator's list). Worth a look for launch videos. | Yes | REFERENCE; candidate |
| 17 | [patch-gg/pixelfx](https://github.com/patch-gg/pixelfx) | MIT | 2026-11-13, 12.4k | Sprite sheets | 244 pixel-art effects in code; fits the retro 8-bit look (never text). | CPU | REFERENCE; candidate for retro |
| 18 | Other Remotion libraries: [lifeprompt-team/remotion-scenes](https://github.com/lifeprompt-team/remotion-scenes), [riaz37/remotion-ui](https://github.com/riaz37/remotion-ui), [degueba/onda](https://github.com/degueba/onda), [theexperiencecompany/keyloom](https://github.com/theexperiencecompany/keyloom), [GovinduSasanka/opus-motion-library](https://github.com/GovinduSasanka/opus-motion-library), [Curvable/motion](https://github.com/Curvable/motion), [diegolopezislas13-jpg/remotion-kinetic-kit](https://github.com/diegolopezislas13-jpg/remotion-kinetic-kit), [loerstudio/remotion-motion-graphics](https://github.com/loerstudio/remotion-motion-graphics) | MIT each | 2026-02 to 2026-12; 1 to 98 stars (opus-motion-library 69) | Yes | Latin motion components; none checked for RTL. | Yes | REFERENCE (same lint rule applies before any port) |
| 19 | [reactvideoeditor/remotion-templates](https://github.com/reactvideoeditor/remotion-templates), [andchir/remotion-animations](https://github.com/andchir/remotion-animations), [lemomo-ai/lemo-opuscar](https://github.com/lemomo-ai/lemo-opuscar) | none / none / NOASSERTION | n/a | Yes | No licence asserted. | n/a | **HOLD** (blocked by our rule) |
| 20 | [remotion-dev/remotion](https://github.com/remotion-dev/remotion) | Remotion License (GitHub: NOASSERTION): free for individuals and companies of up to three people | 2026-12-12, 79.1k | The engine | Already pinned (4.0.548); the repo's `remotion-vertical-short` skill keeps the licence-confirmation step. | Yes | In use |

Licence policy applied: MIT, Apache-2.0, BSD, ISC, CC0, OFL allowed for code and fonts; GPL and AGPL never in shipped code; no licence file (even if a package field says MIT) means HOLD. No GPL or AGPL candidate turned up.

## Measured finding that shapes the opener
- `opener_lint.py` on cinetic's `BlurSweep.tsx`: per-character split (line 37) and letter-spacing (line 36): both break cursive Arabic joins. 20 of cinetic's 43 type pieces contain a per-glyph split.
- remocn: 40 of 63 text-named effects contain one (pattern: `Array.from(text)`, `split("")`, spread).
- So: animate Arabic per word; allow per-letter only for Latin (`lang === "en"`); lint every borrowed effect.

## What was built (branch ChaosEngine/motion-gen)
| Path | What |
| --- | --- |
| `skills/motion-title-openers/` | SKILL.md, qa.yaml (six items, stages script, rights, compose, render), `HandjetTitleOpener.tsx` + `openerMath.ts` + `brandFont.ts`, example composition, `opener_lint.py`, `opener_frames_check.py`, `workstation_example_render.sh`, THIRD_PARTY.md |
| `skills/no-source-documentary-broll/` | SKILL.md, qa.yaml (eleven items, stages plan, script, voice, broll, compose, render, rights), `CameraBoard.tsx` + `cameraMath.ts` (C1 camera spline, log-space zoom, stamp and number roll in the safe box), example composition, `beat_table_lint.py`, `fetch_commons.py`, `licence_log_check.py`, `camera_move_check.py`, THIRD_PARTY.md |
| `tests/test_motion_gen_skills.py` | 18 tests on synthetic inputs: lint rules, frame checks (safe zone, entrance dip, dead hold, plate flash), beat table rules, licence classification, camera spline (node), camera checks |
| `references/house/router.md` | two rows in the Shorts Director block |

Shift-left design (cheapest first): beat table text lint, source lint, per-image licence check, one still, opener-only or 5-second probe render with a frame check, then the full Short. Each qa.yaml item names its stage; no qa.yaml contains a number (house keys only). The frame-check limits are provisional and printed with every report.

## Test render (workstation, through the watcher queue)
- Machine: the GPU workstation (RTX 3060 Laptop 6 GB). `gpuwatch.service` active (user unit), llama-coder inactive, one job at a time via `gpusched run` (jobs `motiongen-tsc` on the cpu lane; `motiongen-render` and `motiongen-still` on the gpu lane, 1024 and 512 MiB VRAM requests). Logs: `.chaos-engine-state/logs/workstation-render-*.log` in the GPU workstation checkout `~/retro-motiongen/video-producer`. Temperatures seen around the runs: GPU 40 C, CPU Tctl 67 to 69 C (other jobs were running).
- `HandjetTitleOpenerExample`: 1080x1920, 30 fps, 100 frames, H.264. workstation path `~/retro-motiongen/motion-title-openers/renders/HandjetTitleOpenerExample.mp4`. `opener_lint` PASS; `opener_frames_check` PASS (settle frame 22, exit from frame 94, 72 hold frames, median hold diff 0.18, longest identical run 0). Arabic words are joined, the inline Latin run "SHAFT Engine" keeps its reading order inside the RTL line (strip: [opener-strip.jpg](opener-strip.jpg)).
- `CameraBoardExample`: 1080x1920, 30 fps, 150 frames. workstation path `~/retro-motiongen/no-source-documentary-broll/renders/CameraBoardExample.mp4`. `camera_move_check` PASS (no dead hold, no jerk, no cut). Stamps (including the Arabic "عاجل") and the number roll sit inside the safe box (strip: [board-strip.jpg](board-strip.jpg)).
- Things the checks and the compiler caught on the way (this is the shift-left payoff): tsc caught a field mismatch with `bidiRuns` and a props typing issue before any render; the first opener render passed a naive check while its hold was frozen (the breathing moved 0.045 px a frame and 17 zero-difference frame pairs ran in a row), so the frame check was rebuilt around ink energy and phases, the idle was strengthened, and the second render passes with a live hold.
- Remotion's default image format makes the MP4 report `yuvj420p` (full range). The Short pipeline already fixes pixel format in `remotion-vertical-short`; these example files are proofs, not deliverables.

## Open questions for the owner
1. Automatest brand font: Automatest kits may name a different font. The opener and lint are Handjet-only. Should Automatest also use Handjet for titles, or should we parametrise the font per brand kit?
2. Images with CC BY-SA licences (share-alike): refuse by default (current), or allow with credit?
3. AI-generated stills for Automatest B-roll when no free photo exists: allowed as labelled illustration with provenance (current). Confirm, and say whether the YouTube AI-content checkbox stays your publish-time decision.
4. HOLD items (remotion-bits has no LICENSE file; vintage-documentary, remotion-templates, lemo-opuscar assert none): contact the authors, or just skip them?
5. Which extra candidates deserve an A/B next: Video ShotCraft (launch videos), pixelfx (retro 8-bit effects), claude-animation-skills (stick-figure and map B-roll)?
6. The fifth repo of Artem's list is unconfirmed; do you want me to ask him (a message from you or Shorts Director, only with your yes) or leave it?
7. The provisional check limits (entrance dip, hold spike, dead-hold frames, camera jerk and cut sizes) become house keys only after an A/B on real openers; OK to pin them after the first two real uses?


## Round 2 (2026-12-12 afternoon): owner decisions, A/B, SFX tools

### Decisions applied
- Title font is a brand-kit field (`fonts.title`): retro Handjet, Automatest IBM Plex Sans Arabic; `brandFont.ts` replaces `HandjetFont.ts`; `opener_lint.py --brand-kit` checks the brand's family. Arabic still animates per word.
- CC BY-SA images allowed with credit: `fetch_commons.py` writes the credit line on every row; NC, ND and unknown are still refused; `licence_log_check.py` requires the credit on BY and BY-SA rows.

### A/B (workstation, through gpusched, two options per strip: ours vs one candidate)
| Candidate | Licence | Strip (top: ours, bottom: candidate) | Verdict |
| --- | --- | --- | --- |
| pixelfx (patch-gg/pixelfx) vs our v4 cold open | MIT code; the Patch Pixel font is NOT MIT (kept out) | `ab-pixelfx.jpg` | ADOPT as an optional overlay library: deterministic, seek-safe effects rendered on black and screened over our footage. It does not replace pixel-transform-intro, which pixelates the presenter's own image. |
| Video ShotCraft MarkerUnderlineTitle vs our HandjetTitleOpener | Apache-2.0 | `ab-shotcraft.jpg` (wrapper: `ab-wrappers/shotcraft_Root.tsx`; its 1920x1080 composition shown full-width in a 1080x1920 frame, so it is letterboxed) | KEEP OURS. ShotCraft is a clean light-theme Latin title with a marker underline, but its text is hardcoded, it uses system sans, no Arabic, a landscape canvas, and it fails our opener lint on the font and letter-spacing rules. Take the marker-underline idea only (a possible emphasis effect for our opener); no code copied. |
| claude-animation-skills map-route vs our CameraBoard | MIT; its setup downloads GSAP (GreenSock licence, not open source) | `ab-maproute.jpg` (driver: `ab-wrappers/run_map_route_without_vendor_fetch.py.txt`, which skips the GSAP link and the setup check) | ADOPT map-route as an optional B-roll generator for place or route beats: a 4 s 3D city route with ETA card and pin in 1080x1920, 1 m 40 s on the GPU workstation with no Arabic and its own look (white city, Montserrat), so it needs a restyle to the brand. Rendered WITHOUT GSAP: the template never references it; no GSAP file exists in the render folder, kit or repo (the only filename match is our own driver script). It is not a replacement for CameraBoard, which animates our archive photos. stick-figure not tried (needs a Kokoro voice environment). |

### SFX tools (reel by Moatassem.ai)
| Name | URL | Licence | Verdict |
| --- | --- | --- | --- |
| Openverse API | https://api.openverse.org/v1/audio/ | code MIT; each sound its own licence | ADOPT (`openverse_fetch.py`): CC0, PDM, CC BY only, credit line automatic; NC, ND, SA, sampling+ refused |
| Real SFX (Clipwing) | https://clipwing.pro/skills/real-sfx , github.com/Clipwing/skills | README "Scripts: MIT", no LICENSE file | HOLD code (no-licence-file rule); method adopted (cue list, frame placement, scored sync, loudness, moments to hear) |
| earshot | https://github.com/Leonxlnx/earshot | MIT; outputs free to use | ADOPT LATER as an optional generator/listener (CPU, ~350 MB base, 2.2 GB listening extra); not installed |

### SFX demo (workstation)
`~/retro-motiongen/motion-sfx-transitions/renders/OpenerWithSfxExample_master.mp4`: title opener, CC0 whoosh "Deep Whoosh #1" by Kinoton (Freesound via Openverse), self-synthesised blip and chime on the emphasised words.
- What the checks caught: with one hit sample the second emphasis hit was too close to the first (house same-sample gap), so `opener_cues.py` takes variants; an empty sound path reached Remotion as a 404, so cues refuse it; the first alignment check (threshold onset) read slow-swell whooshes early and was replaced by envelope matching; a full-length whoosh on the exit ran past the end of the render (new TRUNCATED finding).
- Round 3 fix for the entrance whoosh that could not be confirmed: its slow swell had almost no level before the first hit. The demo now uses the same CC0 whoosh cut from 30 ms before its loudest point, 5 ms fade-in, 0.7 s long (derived file, same licence and credit). Result: alignment PASS on the raw render and on the master (all four cues within 0.03 frames, match 0.90 to 1.00).
- Loudness after master_linear: mix_loudness_check PASS: the master is on target and its true peak is under the ceiling.
