# Text alignment and symmetry: why the rule exists, and what broke

Owner rule, 2026-12-12 (the owner, on the WW2 horizontal render): subtitle words were misaligned; "alignment is important and so is symmetry", for captions and for every card with text (character names, chapter information). Rules and numbers: aspect card `cards/aspects/captions-ar-en.md` and the house keys `text_alignment.*`, `safe_zones_1920x1080`. This file is the evidence the rule is grounded in. It is a learning note: the WW2 render itself was NOT changed or re-rendered.

## What was measured (read-only, on frames of the delivered 1920x1080 60 fps render)
Tool: `skills/video-qa-gate/scripts/text_alignment.py`, run on frames pulled with ffmpeg at nine times between 1.5 s and 286.5 s. Crops with ink boxes, baselines and the centre axis are kept outside the repo, in the studio research folder for 2026-12-12 (they show a minor's name, so they are not committed).

| Element | Finding | Measured |
| --- | --- | --- |
| Caption words (7 of 7 sampled frames) | words do not share a baseline | highest-to-lowest word baseline 3, 3, 3, 7, 5, 4, 3 px |
| Caption block | not centred in its plate | left padding minus right padding up to 4 px |
| Highlight pill | text off-centre inside the pill | 3 px left/right difference (2 of 7 frames) |
| HUD strip | asymmetric margins | 32 px left, 89 px right |
| Name plate ("active speaker") | uneven top/bottom padding | 18 px top, 27 px bottom |
| Title and end cards | text block not vertically centred; centre drifts by a few px | top/bottom padding difference 31-57 px (text only; the animated bars are not counted), left/right 3-6 px |

Word spacing (ink gap) was close to even (about 33-35 px), so the gap check passes on this render; what the viewer saw was the vertical wobble and the off-centre text.

## Root cause (in the renderer that drew them)
1. Each word was placed by its OWN ink box: `y = centre - word_ink_height/2 - word_ink_top`. A word without ascenders or descenders ("us", "to") has a different ink box than "coupons," or "Britain", so each word sat on a different baseline. The cure is one baseline per line, drawn with a baseline anchor.
2. Horizontal placement ignored the glyph's left bearing (`textbbox` width used as if it were ink width, drawn at the origin), so the text was 1-3 px off-centre in its pill and its card.
3. The highlight pill was sized as ink width + padding but the text was drawn at a fixed offset, so padding left and right differed.
4. Edge items were positioned with hand-typed pixel offsets (a HUD clock at x=1660, a name plate at y=16 and y=42), so margins were never symmetric.
5. Cards stacked lines at fixed offsets from the top, so the block was not centred by its ink.
The Remotion templates had the same class of problem: the active word got different padding and a scale (so the line re-flowed as the highlight moved), and Arabic and Latin words had different margins (13 and 18 px).

## The fix in the repo
- `shared/scripts/text_layout.py`: ink-box layout. One baseline per line, constant word slots (the highlight pill is drawn over the slot, it never changes layout), ink-centred blocks, balanced multi-line wrapping, visual order of RTL and LTR runs, vertical stacks centred by ink, pills centred on the cap band.
- `shared/scripts/broadcast_text.py`: caption plate, name plate, label tags, text cards, HUD row built on it.
- Remotion caption templates: `alignItems: baseline`, the same padding on every word, no per-word scale, equal margins.
- Gate: `text_alignment.py` (pixels first, renderer layout export as a cross-check), wired into `qa_gate.sh`.

## Limits to know
- Gate numbers were calibrated on this one render and on synthetic frames; they are not yet calibrated on other productions.
- The baseline of a single word made only of descender letters cannot be read from pixels; such a word is judged by its neighbours. Narrow marks ("/", "I") are ignored for the baseline.
- Vertical padding of a caption inside its plate is not judged on ink (descenders would bias it); the layout centres the cap band, and the pill check covers left/right padding.
- Arabic shaping with Pillow needs libraqm; the module refuses to guess without it (`require_raqm`). Remotion and libass remain the preferred route for Arabic captions.
