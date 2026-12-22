---
name: ai-generated-asset-provenance
description: Use when using an AI-generated image, video, voice or other asset commercially (course, product, ad, client work) or before turning one into derivatives; read its embedded provenance, quote the generator's terms, record ownership, attribution and provenance duties in a PROVENANCE.md, and give the owner keep-with-hidden-provenance or local-permissive options.
---
# AI-generated asset provenance

## Inputs
The ORIGINAL AI-generated file and the provider's current terms.

## Outputs
A PROVENANCE.md, the provenance-marker plan and the owner's recorded decision.

Related: `avatar-likeness-voice-acceptance` (free-tier and likeness rules), `broll-fair-use-sourcing` (third-party clips), `video-delivery-drive-and-publish` (credits in metadata).

## Steps
1. **Find out what the file is.** Run `scripts/c2pa_probe.py <file>` (or c2patool when installed) on the original. Record the generator, `digitalSourceType`, organisation and manifest id. Check by eye for a visible watermark. Note whose likeness went in, and whether you know which account or contract (consumer, API, enterprise, third-party app) produced it; if not, say "not verified".
2. **Quote the terms, with dates.** Read the provider's consumer terms, FAQ, brand or attribution guidelines, acceptable-use policy, and API/enterprise terms. Quote the exact clauses for ownership, commercial use, attribution or permission, and provenance or watermark removal. Note the page's "last updated" date. Where documents disagree, quote both sides.
3. **Trace derivatives.** Upscales, crops, animation and video encodes re-write pixels and usually DROP the embedded manifest (verify with the probe). If the terms forbid stripping provenance, keep the original file untouched next to every derivative; any hidden provenance stamp on delivered renders is optional and never a gate (`skills/publish-gate/scripts/hidden_markers.py stamp` on head/tail only, plus `embed_provenance.py` XMP/container tags).
4. **Write `PROVENANCE.md`** from `templates/PROVENANCE.md` next to the asset, and log it in the project's licence table.
5. **Give the owner the options, cheapest first.** (A) Keep the asset with optional hidden provenance markers (never a gate, owner decision 2026-12-15 09:52): no visible credit on shots, end cards, or burned-in text; original file kept untouched with its C2PA manifest; optional delivery stamp via `skills/publish-gate/scripts/hidden_markers.py stamp` (C2PA manifest with `digitalSourceType` `trainedAlgorithmicMedia` and the original generator image as an ingredient, container/XMP metadata tags, and an invisible watermark on the first and last ~2 s only with no full-video re-encode and no thresholds); optionally a written confirmation from the provider (drafted for the owner, never sent without their yes). The platform AI-disclosure checkbox at upload is a separate publish-time step and stays the owner's decision. (B) Replace it with a locally generated asset under a permissive weights licence: check the licence of every component (weights, text encoder, VAE, runtime) and state the likeness trade-off and any GPU approval needed.
6. **Record the decision** and the provenance-marker details in `PROVENANCE.md` and in the project lessons. Re-check the terms before each publish.

## Lessons
- **A permissive FAQ is not the whole contract.** In the worked case below the FAQ said "free to use, including commercial use", while the consumer terms asked for "permission" plus attribution and the acceptable-use policy banned stripping provenance. Read every document.
- **An unrecorded generator is a blocker for commercial use.** The portrait in the worked case arrived with no record of its source; the embedded manifest answered it in one command.
- **Local "clean" alternatives have limits.** A text-to-image model without an edit or face-reference path can only redraw from a prompt (weaker likeness). Image-to-image from the original keeps the original's provenance chain, which defeats the purpose.
- **Your own likeness avoids third-party likeness issues,** but you still grant the provider rights over the input under consumer terms. Note it.

- **Grayscale SSIM misses chroma-channel watermark distortion:** when an invisible watermark is embedded in a chroma plane (such as `U`), grayscale luma SSIM can stay green while visible colour artifacts appear. Measure `U`/`V`-plane SSIM and worst-tile SSIM alongside luma, and prove the check fails on a flat dark grid negative fixture before accepting a watermark recipe.

## Worked example (one portrait, checked late 2026)
- File: an anime-style portrait with a C2PA manifest naming the generator "Grok Imagine", `digitalSourceType` trainedAlgorithmicMedia, organisation SpaceXAI. No visible watermark.
- Terms found (checked 2026-12-07): the owner owns the output and commercial use is allowed (FAQ). The brand guidelines ask for a legible "Created with Grok" (or "Written with Grok") attribution where published. The consumer terms' wording "obtain our permission and attribute" is stricter and ambiguous. The acceptable-use policy bans stripping provenance metadata or watermarks, and bans using output to build competing models.
- Pipeline effect: the x4 upscale and the animated video carry no manifest.
- Owner's decision (2026-12-14 18:40): keep the portrait and original JPEG with its C2PA manifest untouched, with NO visible "Created with Grok" credit anywhere (not on avatar shots, not on the end card, not as burned-in text), replacing the earlier 2026-12-07 on-screen credit decision. Every delivered render carries hidden provenance markers detectable by AI and provenance tools: (a) a C2PA manifest (`compositeWithTrainedAlgorithmicMedia`, presenter `digitalSourceType` `trainedAlgorithmicMedia`, with the original Grok Imagine JPEG as an ingredient), (b) container/XMP metadata tags (`skills/publish-gate/scripts/hidden_markers.py`, `embed_provenance.py`), and (c) an invisible frame watermark on the first and last ~2 s only (`invisible-watermark` `dwtDctSvd` U-channel, applied once by `hidden_markers.py stamp`). Owner decision 2026-12-15 09:52: the stamp is kept but is not a gate, with no thresholds. The platform AI-disclosure checkbox at upload is a separate publish-time step and stays the owner's decision. The local Apache-2.0 redraw route (Z-Image-Turbo and Apache-2.0 components) was offered and not chosen: prompt-only likeness and GPU use.

## Helper files
- `scripts/c2pa_probe.py`: dependency-free manifest probe (not a signature validator).
- `templates/PROVENANCE.md`: the record to fill in.

## In video-producer (sync 2026-12-11)
- Single source of truth: `the upstream repository` `skills/ai-generated-asset-provenance/SKILL.md` (consolidated prior `bots-brain` provenance rules on 2026-12-21).
- Names in backticks such as `video-qa-gate`, `voice-cleanup-loudness`, `word-captions-arabic-english` and `presenter-matting` refer to the general QA, loudness, caption and matting references maintained in this repo by Shorts Director. Loudness target everywhere: -14 LUFS (house key loudness.integrated_lufs) (see the loudness reference).
- Licences: check every new tool against `references/commercial-license-matrix.md` and `references/avatar-voice-dub-license-addendum.md`.
- Applies to the owner's anime avatar portrait (Grok Imagine): keep the original JPEG with its C2PA manifest untouched, and place no visible "Created with Grok" credit anywhere (not on avatar shots, not on the end card, not as burned-in text; replaces the 2026-12-07 on-screen rule). Instead, apply the optional provenance stamp once at delivery (`skills/publish-gate/scripts/hidden_markers.py stamp`: C2PA manifest with `digitalSourceType` `trainedAlgorithmicMedia` and the original JPEG as an ingredient, container/XMP metadata tags via `hidden_markers.py` / `embed_provenance.py`, and an invisible frame watermark on the first and last ~2 s only); per owner decision 2026-12-15 09:52, the stamp is not a gate and has no thresholds. The platform AI-disclosure checkbox at upload (and Udemy AI disclosure text where its policy asks for it, never an external link outside the Bonus Lecture) stays a separate owner decision.

## Standard way of working

Shared invariants for every mode: [references/house/standard-way-of-working.md](../../references/house/standard-way-of-working.md). House numbers: [shared/house-standards.json](../../shared/house-standards.json).
