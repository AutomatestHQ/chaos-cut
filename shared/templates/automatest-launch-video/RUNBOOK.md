# Automatest launch video — runbook

Skill: `skills/brand-overlay-loader/SKILL.md`. Presenter: `<brand-overlay>/characters/<anime-presenter>`.

## One-time setup
1. `cp local.env.example local.env` and fill in the paths (git-ignored).
2. `cd mc-launch && npm ci` (lockfile `package-lock.json`; Motion Canvas 3.17.2, vite 5.4.21 and puppeteer-core 23.11.1 pinned exactly; package name `mc-launch-renderer`). Chrome or Chromium must be installed.
5. Provenance stamp tools (optional, never a gate): a Python env with `c2pa-python` and `invisible-watermark` (point `PROV_PYTHON` at it), the original Grok Imagine portrait JPEG with its C2PA manifest (`PROVENANCE_INGREDIENT`), and a signing key folder (`PROVENANCE_KEYS`: `leaf_chain.pem` + `leaf.pk8.key`, kept outside git, never committed). A local test CA chain is fine; validators then report `signingCredential.untrusted`.

**Where `words.json` comes from:** `WORDS_JSON` in `local.env` is the word-level timing of the FINAL voice WAV. Make it once per voice file with a local ASR that outputs word timestamps (for example faster-whisper with `word_timestamps=True`), in the shape `[{"words":[{"w":"...","s":<start s>,"e":<end s>}]}, ...]`. Check it by ear or against the script at every cut point, because director cues and hard cuts snap to these onsets. If the voice file changes, regenerate it.
3. Rhubarb Lip Sync 1.14.0 (mouth timing for the presenter): download the Linux release zip from the Rhubarb GitHub releases page (MIT licence), unzip it anywhere outside the repo, and point `RHUBARB` in `local.env` at the `rhubarb` binary.
4. Rebuild and verify the presenter package once: `bash <brand-overlay>/characters/<anime-presenter> <unzipped assets> <AVATAR_DIR>` → `REBUILD_VERIFIED`.

## Per shot
1. Write `shots/<shot>.json`:
   - the window and every state start and keyword start/end as word cues `{"word": ..., "occurrence": n, "offset": s}` (no hard-coded seconds);
   - beats with director states and keyword windows (5 words or fewer, on screen at least 1.0 s + 0.3 s per word);
   - optionally `shots/<shot>.sfx.json`.
2. `bash build_shot.sh <shot> <avatar_t0> <avatar_t1> <expr.json>`. It exits non-zero when any QA gate fails.
3. Open `shot-delivery/<shot>/qa/REPORT.md`. Every gate must PASS. Look at the contact sheet and the 2x crops.
4. Owner gate: send the animatic + style frames + QA pack, then wait for a yes before the full render.

## Director states
| state | layout | presenter |
|---|---|---|
| S0 | full motion graphics | hidden |
| S1 Host | presenter centre-left, about 70% height | visible |
| S2 Teach | presenter right third, about 60% height | visible |
| S3 Full-bleed | diagram or B-roll fills the frame | hidden |
| S4 Corner | small presenter, lower-right | visible |
| S5 Reveal | official lockup on the Quantum stage | hidden |

Moves between visible states use a 15-frame spring. Into or out of S3, S5 and S0 is a hard cut on a word onset.

## Presenter idle motion
`build_shot.sh` renders the presenter with template-owned `render_presenter.py`, which reads the locked `anime-presenter-v4` layers read-only and leaves mouth selection, mouth timing and mouth layers untouched. Idle motion is strictly rigid and no-warp (no scale or mesh warp): seeded blinks every 3.0–5.0 s (`eye_half`/`eye_closed`/`eye_closed`/`eye_half`), body+head vertical breathing (`--breath-amp 4.0` package px at `--breath-period 3.9` s), head tilt about the head pivot (`--tilt-deg 1.6` deg from two slow sines plus speech envelope), head nod (`--nod-px 3.5` package px), and sideways head drift (`--drift-px 4.0` package px at `--drift-period 7.0` s). `qa_g2.py` masks out the package mouth bounding box (dilated 12 px and mapped through `layout.json`, configurable via `--avatar-pkg`) before counting changed pixels, and fails `avatar_idle_motion_outside_mouth` if any visible presenter span has a 0.5 s or longer static non-mouth run while keeping `avatar_unique_frames`.

## Palettes
- Source of truth: `brand-kit.json` (scenes and QA contrast pairs read it; no colour literals in scene code).
- **Automatest:** #0F172A, #0B1120, #162033, #00335C, #FFFFFF, accent #CBD5E1, danger #C4162A.
- **Quantum:** #0F172A, #162033, #1E293B, #FFFFFF, titanium #526378, accent #CBD5E1, danger #C4162A.
- **Font:** IBM Plex Sans.

## Backgrounds and inserts
- `mc-launch/src/scenes/stage.tsx` exports `AnimatedStage({world, drift})` for both worlds (brand gradient from `THEME`, 3 blurred Lissajous light fields on 8-14 s periods, two-depth parallax grid with the 160 px far grid at 40% opacity and half speed, and 56 seeded upward particles). Every motion term reads the root scene clock via `useTime()`/`useSceneTime()` and multiplies by `driftScale`, so chunk renders stay deterministic and `drift=0` or the `gfx` QA pass (`isGfx()`) freezes all background motion; `Stage` in `kit.tsx` stays intact for `reveal.tsx` and `host.tsx`.
- **Inserts:** Motion Canvas `Video` nodes are not used for delivery (Chrome caps `playbackRate` at 16x, async media readiness flakes, and chunk renders diverge from full renders). Instead, shot JSON declares an optional `"inserts"` list (`id`, `kind`: `"footage"` | `"capture"`, `src` relative to `INSERTS_DIR` / `--inserts-dir`, word cues `start_cue`/`end_cue`, `src_in`, `rect` `[x, y, w, h]` in 1920x1080 top-left pixels, `radius`, capture `rate`, `push`). `director.py` resolves cues to exact `start_frame`/`end_frame` indices in `layout.json` and gates every insert (`footage <= 3.0 s`, `rect` inside `1920x1080`, non-overlapping windows). `conform_insert.py` builds a deterministic 60p clip in the shot work dir (never `/tmp`): cover-crop from `src_in` for footage, and `setpts` + `fps=60` frame-exact time-lapse for capture at any rate `R`. `composite.py` decodes each conformed insert sequentially once, applies optional 1.00->1.04 centre push and rounded-corner alpha masking, and pastes it between the back pass and the presenter/front pass (including `--graphics-only`, where insert motion stays live while stage drift stays frozen). `mc-launch/src/scenes/inserts.tsx` exports panel-only `FootageInsert` (keeps `clipTime()` and its 3.0 s throw) and `CaptureInsert` chrome (frame stroke, radius, shadow, disclosure tag — no `Video` node) rendered in the front pass on top of the pasted pixels, plus `computeCropLayout` / `CroppedStill` for still crops.

## Known pitfalls
- Read the render pass lazily in the scene (`getPass()`). Reading it at import made the front pass opaque.
- Reveal the lockup with a mask draw-on: a cover rect anchored at its right edge sits over the lockup and shrinks to 0, drawing it on from left to right. Do not use a growing clip rect (its children move with its centre) and do not animate a `destination-out` cover from width 0 (it erases the logo). Do not put a long tween inside a `chain` before later steps: the chain waits for it (this hid the S2 words once).
- Holds over 0.5 s need motion: use `kit.tsx` helpers (`springIn`, `springOut`, `MaskClip` + `maskWipeIn`/`maskWipeOut`, `staggerIn`/`staggerOut`, `idle`, `keywordPillLifecycle`) so every held element has subtle drift (6-12 px), scale breathing (1.00-1.02), or a moving `THEME` gradient shimmer sweep. The near-static gate runs `freezedetect` (`n=0.001`) on a graphics-only pass (presenter hidden, stage grid drift frozen) and fails any frozen span over 1.5 s or a frozen total over 3%.
- Use changed-pixel metrics in QA, not mean differences.

## QA gates (qa_g2.py, exit 1 on any FAIL)
- Stream: 1920x1080, 60 fps CFR, frame count equals the layout, `duration_matches_plan_le_1_frame` (delivered video duration within 1 frame at 60 fps of the director window `t1 - t0`), A/V drift <= 40 ms, audio not trimmed by the mux (build_shot.sh also refuses to mux with `-shortest` when the video is shorter than the mix).
- Audio: house loudness and true peak, music bed sits 16-20 LU under the voice (qa gate >= 15 LU under voice), <= 3 SFX per 5 s (a list gets one rising arpeggio, not one hit per item).
- Text: keywords <= 5 words and long enough, measured keyword glyph height (`kit.tsx` `keywordPill` `fontSize >= 40 px` and rendered front-pass mid-frame glyph >= `0.68 * 40 px`), contrast >= 4.5:1 from brand-kit pairs, keyword facts (every keyword content word is spoken in the shot), front-pass bottom margin >= 96 px, `keyword_pill_margins_measured` (per keyword window alpha bounding box left >= 48 px and bottom >= 96 px reported per pill).
- Motion: unique avatar frames, near-static gate on the graphics-only pass (`freezedetect n=0.001`, longest frozen span <= 1.5 s, frozen total <= 3 %). Check the gate itself with `qa/freeze_negative_fixture.sh`.
- Plan (layout.json + cues.json): states tile the shot with no gaps or overlaps, hard cuts within 1 frame of a word onset, `shot_starts_on_word_boundary` and `shot_ends_on_word_boundary` (no word cut at `t0` or `t1`), layout-only event gap <= 10 s (state changes, keyword in/out, inserts in/out — not spoken words), a state change at least every 8 s, presenter on screen >= 55 %, hosting (S1+S2) >= 40 %, S1 <= 35 %, full-bleed >= 25 %. Style-frame excerpts must set both `"pacing_gates": false` and `"excerpt": true`; `--full-render` on `director.py` and `qa_g2.py` refuses both outright. `REPORT.md` titles name the shot (e.g. `# QA report: reveal shot`).
- Determinism & assets: back and front passes, a second full render, and chunk renders (`CHUNK_SPLIT`) must be byte-identical; official logo hash, real flat logo check (no filter/shadow/glow props on reveal lockup nodes and no `filter`/`feGaussianBlur` in the lockup SVG), and licence log.
- Provenance: not a gate (see "Provenance stamp" below).

## Self-tests
Run the CPU-only gate self-tests from the repo root (no Motion Canvas renders or GPU jobs; scratch stays under `shot-work/`):
`python3 -m unittest discover -s shared/templates/automatest-launch-video/tests -v` and `bash -n shared/templates/automatest-launch-video/build_shot.sh`.
Each gate in `director.py` and `qa_g2.py` has both a PASS and a FAIL case (exit codes, near-static freezedetect on the graphics-only pass, director plan thresholds, word-onset snapping and state tiling, front-pass margins, keyword facts against spoken/context words, and chunk determinism).

## Provenance stamp (owner decisions 2026-12-14 18:40 and 2026-12-15 09:52)
No visible "Created with Grok" credit anywhere: not on avatar shots, not on the end card. The hidden mark is applied once, to the assembled final video only, as the last step before delivery (never per shot, never a full re-encode):

`$PROV_PYTHON skills/publish-gate/scripts/hidden_markers.py stamp --in final-unmarked.mp4 --out final.mp4 --ingredient "$PROVENANCE_INGREDIENT" --keys "$PROVENANCE_KEYS"`

1. invisible frame watermark (`dwtDctSvd` on the U channel, payload and scale in house key `publish_gate.hidden_markers`) on the first and last ~2 s only. The cuts snap to keyframes, only those GOPs are re-encoded with the master's own x264 settings, the middle is stream-copied bit for bit and the audio is copied;
2. container comment and description tags;
3. a C2PA manifest (composite `compositeWithTrainedAlgorithmicMedia`, presenter `trainedAlgorithmicMedia`, original Grok Imagine JPEG as a `componentOf` ingredient). Signing rewrites the container only.

There is no rule, gate, threshold or CI step for the stamp. `hidden_markers.py report --video final.mp4` is an informational read-back that exits 0 unless `--require-trusted-c2pa` (or `CHAOSCUT_REQUIRE_TRUSTED_C2PA=1`) is set.

## Owner-gate procedures (#5)
- **Offline C2PA CA enrollment:** Default stays `publish_gate.hidden_markers.c2pa.signing_mode: "local_dev_ca"` until a real publicly trusted CA certificate is procured offline. Never fabricate certificates, never self-sign as trusted, and never commit keys or certs. Keep `PROVENANCE_KEYS` (`leaf_chain.pem` + `leaf.pk8.key` directory) outside git by policy; `CHAOSCUT_C2PA_CERT_CHAIN` (PEM cert/chain file, no private key) is enforced fail-closed to be an external, non-symlink file outside git with mode `0o600` or `0o400`. Only after real enrollment, set `signing_mode` to `"public_trust_cert"` and replace `accepted_validation_failure` with a non-empty non-waiver string (for example `"none (public CA enrolled)"`; leaving it empty, `null`, or deleted fails schema validation), then verify fail-closed with:
  - `python3 shared/scripts/owner_gate_harness.py c2pa-check --cert-chain <pem>` (or set `CHAOSCUT_C2PA_CERT_CHAIN`)
  - `python3 skills/publish-gate/scripts/publish_gate.py <manifest.json> --final final.mp4 --require-trusted-c2pa` (or `CHAOSCUT_REQUIRE_TRUSTED_C2PA=1`)
  - `$PROV_PYTHON skills/publish-gate/scripts/hidden_markers.py report --video final.mp4 --json --require-trusted-c2pa` (or `CHAOSCUT_REQUIRE_TRUSTED_C2PA=1`)
  - `python3 scripts/setup/check_owner_gates.py --strict-production-ready`
- **Flash-screen calibration:** Thresholds in `shared/house-standards.json` stay locked until the next real rendered episode is reviewed by the owner. Inspect flagged windows with `python3 skills/publish-gate/scripts/flash_screen.py <final.mp4>`, and evaluate a prepared luminance-delta JSON fixture into a read-only proposal via `python3 shared/scripts/owner_gate_harness.py flash-calibrate --input <fixture.json> --out <proposal.json>` (never mutates `shared/house-standards.json`).
- **Provisional threshold promotion (`retro.promote_after_real_uses=2`):** Run `python3 shared/scripts/owner_gate_harness.py provisional-inventory` (or `--strict-zero`) to list `status: "interim"` and provisional keys read-only. Promote or retune a limit only after two real production episode retrospectives with owner confirmation; never promote silently.
- **Episode v2 hold:** Per `#5` owner decision (2026-12-20), `omg-final-fantasy-saved-square` v2 re-render remains parked (`v1` already delivered); apply calibrated audio (`v1_locked_nowpe`) to future episodes.

## Compute policy
- Rendering is CPU/Chrome work; the avatar track is the heavy step. On a shared workstation run heavy steps through the GPU/CPU job scheduler (for example `gpusched`) by setting `RUN_WRAPPER` (for example `RUN_WRAPPER=<scheduler command>`); build_shot.sh and render_passes.sh prefix the heavy commands with it.
- Keep the local coding-model service (`llama-coder`) stopped while rendering, so it does not compete for RAM/VRAM.
- Thermals: emergency-abort only (CPU > 90 C or GPU > 85 C sustained for 30 s); there is no cooling-pause gate; do not add extra thermal throttling or change fan, driver or power settings.
- One heavy model or renderer at a time. Work only in the user's home or the project folder; no sudo.

Working folders: `WORK_DIR` (default `shot-work`) and `DELIVER_DIR` (default `shot-delivery`), both git-ignored and configurable in `local.env` / `profile.local.yaml`.

## Provider-neutral stages, B-roll fetch, render contract & capture notes (#56, #57, #58, #64, #79)
- **Stage contract (`run_stage.sh` / `shared/scripts/stage_contract.py`):** copy `profile.local.example.yaml` to untracked `profile.local.yaml` (never commit Drive IDs, secrets or private home paths). Wrap stages with `run_stage.sh --episode <dir> --stage <S#> --capability cpu|gpu-optional|network --input ... --output ... --cmd '...'` to write `stages/<stage>.done.json` hash stamps and skip unchanged reruns across hosts.
- **Storyboard & QA (`storyboard.example.yaml` / `skills/video-qa-gate/scripts/launch_video_qa.py`):** validate beat pacing, state shares, graphics-only `freezedetect` (`-v info`), 60/1 CFR, A/V drift, chunk seams, text contrast/glyphs, WAV+MP4 loudness, end-screen keep-out and brand CIEDE2000 against `launch_video.*` house keys.
- **B-roll fetch (`shared/scripts/broll_fetch/`):** keyless default chain (own motion cards -> Wikimedia Commons -> NASA; optional Pexels/Pixabay via env keys only), 1920x1080 60 fps CFR frame duplication (never `minterpolate`), <= 3.0 s, muted, watermark/logo frame-checked, generating `photos.json`, `licences.csv` and `credits.md`.
- **Render contract (`render_mg.py`, `mc-launch/src/scenes/contract.tsx`, `lint_render_contract.py`):** lints enforce zero hex literals, zero literal frame numbers and zero `minterpolate`.
- **Shell & capture hygiene (#79):** always pass `ffmpeg -nostdin` and `ffprobe </dev/null` inside `while read` loops; run no-sudo installer sandboxes via `unshare -rmu` followed by nested `unshare --user --map-user=<uid> --map-group=<gid>`; capture headless terminals with `Xvfb`, `dbus-run-session`, isolated `XDG_CONFIG_HOME`/`XDG_RUNTIME_DIR`, `gnome-terminal --wait` and `ffmpeg x11grab -draw_mouse 0 -framerate 60`.
