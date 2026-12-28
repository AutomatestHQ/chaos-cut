# Meta AudioSeal Optional Watermark Evaluation (#193)

Status: **Evaluation only. Not installed, not pinned in `docs/setup/models.lock.json`, not enabled by default.**

## 1. Purpose and Scope

Evaluate `facebookresearch/audioseal` (Meta AI) as an optional, owner-opt-in invisible audio watermark flag for AI-derived speech tracks (voice clones and AI dubs), complementing the existing hidden provenance policy.

- Zero change to default TTS, dubbing, loudness, or DSP pipelines (locked `#144 v1_locked_nowpe` unchanged).
- Zero change to Resemble AI's built-in Perth watermark on `chatterbox-nano` (`resemble-perth @ ff1c8ac55a976971245cdd53c18d6131ca00d993`), which remains ON for every Nano output.
- Zero change to `skills/publish-gate/scripts/publish_gate.py` or `skills/publish-gate/scripts/hidden_markers.py`.

## 2. Licence Separation Check (Code vs Weights)

Checked against upstream `facebookresearch/audioseal` and `facebook/audioseal` on Hugging Face (already noted in `skills/publish-gate/references/audio-watermark-audioseal.md`):

| Component | Upstream Source | Licence | Commercial Deliverables |
| :--- | :--- | :--- | :--- |
| Source code (`audioseal` package) | `facebookresearch/audioseal` | MIT (since 2024-04-02) | Allowed with notice |
| Pre-trained weights (Generator + Detector) | `facebook/audioseal` on HF | MIT (since 2024-04-02) | Allowed with notice (re-read upstream LICENSE + dataset card before pinning) |

Before adding any lock entry to `docs/setup/models.lock.json`, record exact commit/revision SHA-256 pins, explicit `weights_licence`, and verified `dataset_provenance` so `scripts/setup/check_ab_policy.py` passes closed.

## 3. Alignment with Owner Provenance Decisions

- **2026-12-14 18:40 (`references/avatar-voice-dub-license-addendum.md`):** No visible AI-generator credit on shots, end cards, or burned-in text; keep original asset manifests untouched and use hidden provenance markers instead.
- **2026-12-15 09:52 (`pt167u`, `skills/publish-gate/scripts/hidden_markers.py`, `skills/ai-generated-asset-provenance/SKILL.md`):** Hidden provenance stamping is strictly **optional and non-gating**, with zero full-file re-encode and zero CI/QA/delivery thresholds.

AudioSeal fits cleanly under that rule only as an explicit **owner-opt-in flag** (for example, a future `--audioseal-watermark` flag defaulting to `false`), applied only to AI-derived audio before final mux, with optional post-master detection recorded under `ai.audio_watermark` (`method`, `licence`, `detected_in_final`).

## 4. Technical Trade-Offs and Risks

- **Sample rate:** Natively trained and optimized at 16 kHz mono; upstream documentation notes compatibility with 24 kHz, 44.1 kHz, and 48 kHz. ChaosCut deliverables run at 48 kHz after music bed mixing and -14 LUFS (house key loudness.integrated_lufs) loudness mastering, so detectability must be measured after full mastering and AAC encoding.
- **Hardware/runtime cost:** Adds an extra inference step (GPU or CPU on the GPU workstation workstation) plus PyTorch checkpoint download. Must respect `gpu-watch` leases and never fall back silently to CPU in production GPU paths.
- **Perceptual parity:** Requires a blind owner ear A/B test (`blind_perceptual`, `approver.role = owner`) against un-watermarked Nano+DFN3+Perth output before any adoption.
- **Existing coverage:** `chatterbox-nano` already embeds Perth on every generated clip, surviving gentle DFN3 denoising (`attenuation_lim_db = 24`). AudioSeal would only add value for non-Nano AI-derived audio tracks or 16-bit localized payload tracing.

## 5. Recommendation

Keep AudioSeal **uninstalled and opt-in only** (`default: off`). Do not add it to `minimal`, `gpu`, or `publish-gate` required checks until the owner requests an opt-in pilot and approves:

1. Exact pinned weights/code revisions with SHA-256 and fresh MIT + `dataset_provenance` review.
2. Blind perceptual A/B pass confirming zero audible degradation after -14 LUFS (house key loudness.integrated_lufs) mastering.
3. Post-master AAC survival measurement at 48 kHz (keeping `wm_detect` strictly advisory unless owner promotes it).
