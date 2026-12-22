---
name: earshot-sfx
description: >-
  Use when a video needs realistic foley, UI, whoosh, impact or notification sounds that the 8-bit synth kit cannot make (Udemy course and Automatest videos, ChaosEngine and SHAFT tutorials, or an accent in an retro Short): list, search and render sounds from the pinned earshot install (MIT, CPU, rendered by code), check each WAV, log it in the licence manifest sfx.json, then place and mix it under the voice at the house role offsets.
---

# earshot-sfx: realistic foley and UI sounds, rendered by code

Owner approval pt175u (2026-12-13): set up earshot as a skill. Research and verdict: [`research/motion-gen-2026-12-12/RESEARCH.md`](../../research/motion-gen-2026-12-12/RESEARCH.md) ("ADOPT LATER as an optional generator"). Tool: https://github.com/Leonxlnx/earshot (MIT; a catalogue of 922 sound designs, most learned from public-domain recordings and rebuilt in code; every render is ours, no credit line). The PyPI name `earshot` belongs to another project: never `pip install earshot`.

## Use when
- Course, Automatest, ChaosEngine or SHAFT videos need real-sounding UI clicks, key taps, notifications, success and error tones, whooshes, impacts, footsteps or room ambience.
- An retro Short wants one realistic accent (a thud under a reveal, a notification on a chat card) on top of the 8-bit kit.
- You need a sound that is licence-clean without an Openverse search: it is rendered on the machine, so there is no download and no credit.

## Do not use when
- **retro default sounds stay 8-bit**: `retro-sfx-synth` (blips, whooshes, chimes, stingers) and `retro-bgm-sfx` (the loop and the mix). Reach for earshot in an retro Short only for an accent, with a one-line reason in the plan.
- Music beds and the voice mix: `retro-bgm-sfx`, `bgm-vocal-pocket-mix`. earshot's three short music loops are not a brand bed.
- Exact frame placement and cue lists: that is `motion-sfx-transitions` (this skill produces the files it places).
- Final loudness: `loudness-mastering` (this skill never masters).
- Never rip a sound from a game, an OS or a brand, and never describe a brand's sound in --want ("the Windows startup sound").

| Need | Use |
| --- | --- |
| 8-bit blip, chime, stinger for retro | `retro-sfx-synth` |
| Realistic click, key, notification, whoosh, thud, ambience | **earshot-sfx** |
| A specific recorded sound the catalogue lacks | Openverse via `motion-sfx-transitions/scripts/openverse_fetch.py` (CC0, PDM, CC BY only) |
| Put any of them on the exact frame | `motion-sfx-transitions` |

## Install (once per machine, pinned)
Base install only: no listening add-on, no torch, no model download (about 400 MB in its own uv venv). Pin: tag `v1.0.0`, commit `7a7f7c5c70d4a763a1eca4b3666af7c77e313f97` (also in `docs/setup/dependencies.json`, id `earshot`).

```bash
# ROG: always through the queue (cpu lane), never directly
gpusched submit --name earshot-install --device cpu --mem 1500 --threads 1 -- bash skills/earshot-sfx/scripts/install_earshot.sh
# any other machine
bash skills/earshot-sfx/scripts/install_earshot.sh          # ~/ai/tools/earshot/venv ; EARSHOT_HOME overrides the folder
# what the script runs, for the record
uv venv --python 3.12 ~/ai/tools/earshot/venv
uv pip install --no-cache --python ~/ai/tools/earshot/venv/bin/python "earshot @ git+https://github.com/Leonxlnx/earshot@7a7f7c5c70d4a763a1eca4b3666af7c77e313f97"
```
Smoke test (renders a whoosh, a click, an impact and a notification, then checks every WAV with the house checks and ffmpeg astats): `gpusched submit --name earshot-smoke --device cpu --mem 1500 --threads 2 -- bash skills/earshot-sfx/scripts/smoke_test.sh`. Remove it: [`ROLLBACK.md`](ROLLBACK.md). Upgrading the pin needs a passing A/B record first (repo hard rule on verified pins).

## List, search, render
All through `scripts/earshot_sfx.py` (run it with the earshot venv python, or any python with numpy and soundfile; it finds the binary through `EARSHOT_BIN`, `EARSHOT_HOME` or `~/ai/tools/earshot`). On the ROG every render is a short cpu job: `gpusched submit --name sfx-<id> --device cpu --mem 1500 --threads 2 -- <command>`.

```bash
S="$HOME/ai/tools/earshot/venv/bin/python skills/earshot-sfx/scripts/earshot_sfx.py"
$S where                                              # binary, version, pin
$S search "whoosh"                                    # ranked catalogue designs, e.g. whoosh/fast 0.35 s "a fast crisp whoosh"
$S search "notification" --domain ui                  # domains: ui, game, motion, ambience, music
$S render --id whoosh1 --sound whoosh/fast --role whoosh --project <project dir>
$S render --id click1  --sound click/thock --role ui     --project <project dir>
$S render --id hit1    --sound boom/short  --role impact --project <project dir>
$S render --id ding1   --want "a soft success sound for a course app" --role ui --project <project dir> --seed 3
```
- `render` writes `<project>/public/sfx/<id>.wav` (48 kHz stereo 24-bit PCM, the house sample rate), runs the checks below, and appends one row to `<project>/sfx.json`, the same manifest the Openverse fetcher writes. `--sound <design id>` is exact and repeatable; `--want "words"` lets earshot pick (read the printed `design` afterwards); `--seed N` gives another take of the same design; `--dur S` stretches a figure or whoosh.
- Roles are the house roles: `ui`, `whoosh`, `impact` (`sfx_mix.role_offset_db_vs_voice_p95`).
- Direct CLI for anything else: `earshot make --help`, `earshot sounds --family footstep`, `earshot make --set ui` (a whole ready-made set), `earshot recipe` / `earshot build` (compose a sound the catalogue lacks from recorded parts; the listening part of `build` needs the add-on, which is NOT installed).
- Every sound that goes in a video is rendered through `render` (not hand-run `earshot make`) so it has a manifest row.

## Checks on every render (`earshot_sfx.py check FILE.wav [--astats]`)
Fails on: unreadable or empty file, NaN or inf samples, silence (peak below -50 dBFS), peak above -0.1 dBFS, sample rate other than the house rate, longer than 6 s (pass `--max-dur` for an ambience), under 30 ms, flat signal. `--astats` adds the ffmpeg astats peak, RMS and NaN count as a cross-check. The numbers are provisional until an A/B pins them. Exit 0 and last line `PASS`.

## Loudness (the final rules still apply)
- earshot renders each sound to a peak of about -1 dBFS (softer designs sit lower, e.g. a notification at -4.8). That is a **stem level, not a mix level**: do not normalise single sounds to the master target.
- Mix order: voice first, then SFX under it at the house role offsets (`ui` -14 dB, `whoosh` -12 dB, `impact` -8 dB against the voice p95), duck the bed, then master the whole file with `skills/loudness-mastering/scripts/master_linear.sh` to the house loudness target and true-peak ceiling (`loudness.integrated_lufs`, `loudness.true_peak_max_dbtp`; card `cards/aspects/loudness-mastering.md`), and prove it with `skills/motion-sfx-transitions/scripts/mix_loudness_check.py FINAL.mp4 --voice V.wav --sfx S.wav --role whoosh`.
- Respect the density caps in `sfx_mix` (hits per 10 s, same-sample gap) and keep the first transient one frame after its picture event: the manifest row stores `onset_s` and `peak_s` so a cue is placed at (event time - `onset_s` + the house first-transient delay). `motion-sfx-transitions/scripts/opener_cues.py` and `SfxTrack.tsx` do the placing.

## Licence manifest (`sfx.json` row, written by render)
`id`, `file`, `sha256`, `source: "earshot"`, `source_url`, `tool_version`, `tool_tag`, `tool_commit`, `licence` ("MIT tool; rendered by code on this machine, own work"), `credit: ""` and `credit_required: false`, `design`, `want`, `seed`, `role`, `onset_s`, `peak_s`, `dur_s`, `peak_dbfs`, `retrieved`. Copy the rows into the episode licence log (`asset-licences-log`). No credit line goes in the description. earshot learned some designs from public-domain and CC0 recordings (it states this in its README); its own MIT licence covers the code and the renders. Re-check the licence at the pinned commit when the pin changes.

## Files
| File | Purpose |
| --- | --- |
| `scripts/install_earshot.sh` | pinned base install into its own uv venv, idempotent |
| `scripts/earshot_sfx.py` | where, search, render (check + manifest row), check |
| `scripts/smoke_test.sh` | four-sound smoke test with astats |
| `ROLLBACK.md` | how to remove it |
| `THIRD_PARTY.md` | licence record |
| `qa.yaml` | checklist items |

## Known limits
- CPU only, base install: the `--listen`, `describe`, `match`, `critique`, `timeline` and `build`-ear features need the listening add-on (torch, about 2.2 GB on disk) and are not installed; add them only with a free-disk check and the owner's yes.
- The first render after an install JIT-compiles with numba (this takes longer once); later renders start at once.
- Realism is not measured here: the checks catch broken files, not taste. Listen to the sounds in the mix (`earshot-sfx.listen` in `qa.yaml`).
- Check thresholds (silence, clip, length) are provisional; they become house keys after two real uses.
