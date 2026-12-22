# Engine overview (Level 3 reference)

Moved verbatim from the old root `SKILL.md` in the REVAMP EPIC. Owners' rules are unchanged; the version line is removed (one version lives in `pyproject.toml`).

## ChaosCut - by Automatest (3-Mode Modular Router and 6 GB VRAM Studio Engine)

Top-level **ChaosCut** (by **[Automatest](https://www.automatest.org/)**) entry router and shared hardware and SPDX engine, dispatching across three modular production modes on an `<= 4.8 GB` peak-VRAM ceiling (RTX 3060 6 GB + ffmpeg and Remotion + 100% commercial-free open-source AI).

## Modular 3-Mode Routing Matrix

| Mode ID | Aspect and Format | Modular Skills Loaded | Core Signature |
| :--- | :--- | :--- | :--- |
| **1. `retro-shorts`** | `9:16` (`1080x1920`, `30 fps`) | `skills/shorts-producer` + `skills/brand-overlay-loader/SKILL.md` | Egyptian Arabic 8-bit gaming Shorts (`@example-channel`), OST-adaptive game scores, 4-mode CRT/split/era-montage framing, human `pixel companion` 16-bit sprite, `Handjet` + `Press Start 2P`, `retro // GAME STORY` (zero `#NN`), `- the presenter -` teal pixel-ring outro. |
| **2. `automatest-shorts`** | `9:16` (`1080x1920`, `30 fps`) | `skills/shorts-producer` + `skills/brand-overlay-loader/SKILL.md` | Automatest Brand v1.1 Zen-Automation Shorts, script-synced Futuristic Zen-Automation meditation music (`crystalline-pipeline`, `neural-breath`, `zero-flake-sanctuary`, `architects-horizon`), dynamic `100%` Full-Speaker on stress/hook/myth beats vs. `50/50` `y=960` split on technical keywords, `pixel companion` 16-bit robotic pixel twin, mentioned-only tool logo firewall, single-`<span>` `<bdi>` Night Navy `#00263F` captions. |
| **3. `automatest-training`** | `16:9` (`1920x1080`, `30 fps`) | `skills/brand-overlay-loader/SKILL.md` | Executive broadcast studio courses and Udemy lectures (zero pixel sprites), Light Wash `#E6F0F8->#FFFFFF` and Deep Blue `#00335C` stages, persistent Top Live Topic and 5-Step Scope HUD (`#00335C` + `#FFB547`), bottom-right `396x248px` real studio Mini-Presenter PiP dock, 4-state dynamic switching including `fullscreen_live_code_run`, and left-center Night Navy `#00263F` technical subtitles (`x: 64..1432`, `0%` PiP overlap) separating `#FFD08A` concepts from `#8CC8FF` `JetBrains Mono` code identifiers. |

## Shared Engine Scripts and Templates

- Unified 3-Mode Controller: `shared/scripts/video_producer_ctl.py` (`list-modes`, `compose-music-prompt`, `plan-beats`, `plan-training`, `audit-logos`, `validate-bidi`, `compile-sprite-spec`)
- 12-Stage Linear Restoration planner (legacy name kept; no relight stage, no coloured rim): `shared/scripts/restore_and_relight_presenter.py` + `shared/luts/identity_hald_8.png`
- 6 GB VRAM Digital Twin, SPDX Firewall and Cinema Studio Compiler: `shared/scripts/rog_digital_twin_runner.py`
- Apache-2.0 CPU MediaPipe Drop-In Swap for InsightFace: `shared/scripts/mediapipe_insightface_swap.py` + `shared/scripts/patch_ditto_liveportrait_mediapipe.sh`
- Remotion Compositions: `shared/remotion/ActivePillCaption.tsx`, `shared/remotion/AutomatestShortComposition.tsx`, `shared/remotion/AutomatestTrainingComposition.tsx`
- Production config schema: `shared/templates/production_config.schema.json`

## Dispatch Workflow

1. **Select Mode and Enforce SPDX Commercial Firewall:**
   - Run `python3 shared/scripts/rog_digital_twin_runner.py audit-licenses` before model execution. All 25 approved models carry permissive `MIT`, `Apache-2.0`, `BSD-3-Clause`, or `LGPL-2.1+` licenses; all 23 non-commercial, viral copyleft, or academic-dataset-tainted traps (`wav2lip`, `v-express`, `insightface-buffalo_l`, `codeformer`, `gfpgan`, `rmbg-1.4`, `rmbg-2.0`, `rvm`, `ultralytics-yolo`, `realesrgan-x4v3`, `realesrgan-x4plus-anime-6b`, etc.) are hard-blocked.
2. **Master Presenter Video and Studio Voice Once:**
   - Process presenter A-roll, `50/50` top splits, `16:9` keynote plates and the PiP presenter feed through the presenter chain in the aspect cards (no relight rig, no coloured rim), with DeepFilterNet3 `deep-filter --pf -a 24` (house key denoise.deepfilternet_cmd) on the presenter voice, mastered to -14 LUFS (house key loudness.integrated_lufs) and true peak at or below -1.5 dBTP (house key loudness.true_peak_max_dbtp).
3. **Execute Mode-Specific Storyboard, Framing, Captions and 17-Point QC:**
   - Load the target modular skill(s) under `skills/` and validate beats, logos, bidi captions, and schemas via `video_producer_ctl.py` prior to final `house key encode.final` (`cards/aspects/encoding-delivery.md`) H.264 `yuv420p` render.
4. **Standing Rule for Animated, Anime & Cartoon Characters + Verbatim Subtitles (Owner Decision 2026-12-11):**
   - For ALL animated videos and anime or cartoon characters, neural/generative lip-sync (`Ditto`, `LivePortrait`, `MuseTalk`, `Wav2Lip`, `SadTalker`) is strictly banned. Use `skills/anime-portrait-talking-rig` (`60 fps` real synthesized anime frames via dataset-clean `libplacebo` Vulkan `ewa_lanczos4sharpest` x4 supersample, layer split, parametric drawn mouth shapes A-H/X, critically damped `60 fps` tilt/nod/hair springs with `yaw = 0`, blinks/glances/glints) synchronized frame-by-frame with Rhubarb + `float32` actual spoken word timings + `qa.py` sync plots and 2x mouth crops. O12 resolved (owner 2026-12-12): for anime characters the rule is NO neural/AI lip-sync. Instead they get full 60fps high-quality frame animation whose mouth shapes match the words.
   - Subtitles and lip-sync scripts must match what the characters **actually speak in the audio** (including ad-libs and phrasing changes vs written drafts), with word timings checked against real speech energy.


