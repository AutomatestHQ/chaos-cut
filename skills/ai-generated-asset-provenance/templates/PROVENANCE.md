# Provenance and licence check: <asset file>

Checked <date> (<zone>). Research only unless stated.

## 1. What the file is (verified from the file)
- Path, size, format: <...>
- Embedded provenance (`c2pa_probe.py` or c2patool): <present / not found>; generator <softwareAgent>; digitalSourceType <...>; organisation <...>; manifest id <...>
- Visible watermark: <yes / no, checked by eye>
- Inputs given to the generator (reference photos, prompts): <whose likeness; consent>
- Account / contract the generator ran under (consumer, API, enterprise, third-party app): <known / NOT verified>

## 2. Terms (quote the exact clause and the page date)
| Document (URL, date) | Ownership | Commercial use | Attribution / permission | Provenance / watermark rule | Other restrictions |
|--|--|--|--|--|--|
| <consumer terms> | | | | | |
| <FAQ> | | | | | |
| <brand guidelines> | | | | | |
| <acceptable use policy> | | | | | |
| <API / enterprise terms> | | | | | |

Mismatches between documents: <quote both sides>

## 3. Derivatives in our pipeline
| Derivative | Made by | Provenance kept? | Note |
|--|--|--|--|
| <x4 upscale> | <tool, licence> | <no: re-encoded> | keep the original beside it |
| <video> | <tool> | <no> | optional head/tail hidden provenance stamp (C2PA manifest, container/XMP metadata, invisible watermark on first/last ~2 s via hidden_markers.py stamp; never a gate); no visible credit |

## 4. Options
- A. Keep the asset with optional hidden provenance markers (never a gate): <no visible credit; keep original file untouched with its C2PA manifest; optional hidden_markers.py stamp (C2PA manifest with digitalSourceType trainedAlgorithmicMedia and original as ingredient, container/XMP metadata, invisible watermark on first/last ~2 s); platform AI-disclosure checkbox decided separately by owner; optional written confirmation from the provider>
- B. Replace with a locally generated asset under a permissive licence: <model, licence of weights, text encoder, VAE, runtime; likeness trade-off; approval needed for GPU use>

## 5. Decision
- Owner's choice: <A / B> on <date>. Hidden provenance markers: <C2PA manifest, container/XMP metadata, invisible watermark payload; no visible credit>. Platform AI-disclosure checkbox: <separate owner decision at upload>.
- Original file kept at: <path>. Re-check the terms before each publish.
