---
name: publish-gate
description: >-
  Use when a final render must pass rights, declaration, invisible AI disclosure, dubbing, flash and SRT-sidecar checks before Drive delivery, the "(Done) " folder rename, a Private upload or publishing, and when you need the numbers those checks use.
owns: [publish_gate.claim_block_over_s, publish_gate.shorts_platform_max_s, publish_gate.brand_formats, publish_gate.policy_max_age_days, publish_gate.ad_check_window_s, publish_gate.ai_disclosure, publish_gate.auto_dub_policy, publish_gate.auto_dub_states_allowed, publish_gate.dub_duration_tolerance_s, publish_gate.originality_note_min_chars, publish_gate.third_party_picture_share_warn, publish_gate.flash_decode_fps, publish_gate.audio_provenance_allowed, publish_gate.asset_provenance_decided, publish_gate.provisional, publish_gate.evidence, publish_gate.brand_formats_decided, publish_gate.hidden_markers]
owner: Shorts Director
---
# Aspect card: publish-gate

The ONLY place this aspect's rules and numbers live. Numbers are read from `shared/house-standards.json` (`python3 shared/scripts/house_standards.py get <key>`); cite the key, do not copy the value. The skill with the scripts, schema and tests is `skills/publish-gate`. The sidecar cue numbers (`publish_gate.sidecar`) belong to the subtitles card.

## Inputs
- `data/publish_manifest.json` (schema `skills/publish-gate/schemas/publish_manifest.schema.json`)
- The final render, the plan, and the per-game publisher table `skills/publish-gate/references/publisher-policies.json`

## Params (house keys)
| Key | What |
| --- | --- |
| `publish_gate.claim_block_over_s` | Short length above which an active copyright claim blocks the video, seconds |
| `publish_gate.shorts_platform_max_s` | longest vertical video YouTube treats as a Short, seconds |
| `publish_gate.brand_formats` | formats each brand may publish (retro Shorts only; Automatest Shorts and long-form) |
| `publish_gate.brand_formats_decided` | owner decision text for the brand formats |
| `publish_gate.policy_max_age_days` | publisher policy row maximum age, days |
| `publish_gate.ad_check_window_s` | first seconds of the video reviewed for ad suitability |
| `publish_gate.ai_disclosure` | invisible machine-readable AI disclosure: mode, allowed digitalSourceType values, embed keys, forbidden phrases |
| `publish_gate.hidden_markers` | optional provenance stamp of an AI-presenter render (never a gate): frame watermark payload, method, channel, scale; head/tail seconds and encoder settings of the keyframe-cut stamp; container tag wording; C2PA ingredient wording |
| `publish_gate.auto_dub_policy` | auto-dub policy name |
| `publish_gate.auto_dub_states_allowed` | auto-dub channel states the gate accepts |
| `publish_gate.dub_duration_tolerance_s` | own dub length versus final length, seconds |
| `publish_gate.originality_note_min_chars` | shortest originality note, characters |
| `publish_gate.third_party_picture_share_warn` | share of third-party picture that raises a warning |
| `publish_gate.flash_decode_fps` | frame rate the flash screen decodes at |
| `publish_gate.audio_provenance_allowed` | allowed provenance kinds for music, SFX and voice |
| `publish_gate.asset_provenance_decided` | owner decision text for music and SFX sources |
| `publish_gate.provisional` | keys not yet confirmed by the owner or a source |
| `publish_gate.evidence` | where each rule comes from, with read dates |

## Rules
- The gate never uploads, renames or publishes. `publish` stays false until the owner says yes in words naming the channel and the final text.
- Made-for-kids is the owner's field on every video; unset fails. There is no default.
- AI disclosure is embedded metadata only. Nothing on screen, spoken, or in the title or description. The YouTube altered-or-synthetic box is off by default; the gate prints a one-line risk reminder at publish time and records the owner's choice. Survival of the mark through YouTube's re-encode is unknown.
- Dubbing is review-first with our own reviewed dub track as an extra audio track plus translated title and description.
- A rights problem found in YouTube's Checks is decided by the owner, never by the gate.

## Commands
```bash
python3 skills/publish-gate/scripts/publish_gate.py data/publish_manifest.json --phase pre-delivery --final renders/x_final.mp4
python3 skills/publish-gate/scripts/embed_provenance.py verify renders/x_final.mp4
```

## Do not use when
- You only lint titles and descriptions: `skills/publish-metadata-preflight`.
- You check loudness, safe zones or captions on screen: the qa-gate card.

## QA checks
- [ ] publish gate exits 0 for pre-delivery before the Drive upload and the "(Done) " rename
- [ ] made-for-kids set by the owner, dated
- [ ] embedded AI mark read back from the delivered file; nothing visible or spoken
- [ ] nothing uploaded, renamed or published without the owner's yes
