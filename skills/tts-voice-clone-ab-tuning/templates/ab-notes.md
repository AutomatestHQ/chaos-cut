# <Test name> A/B (<date>, <machine>, times <zone>)

Blind files: `<L1>.mp4`, `<L2>.mp4` (key in `.key-do-not-share.txt`).

## The one variable
- A (current favourite): <exact recipe / preset>
- B: the SAME everything except: <the single change>
- Identical: seed set, texts, trim, placement rules, mix, loudness, duration.
- Proof the variable really changed the output: <e.g. same line with 4 refs gives 4 different durations>

## Metrics (screening only; ears decide)
| metric | A | B | real speaker reference |
|--|--|--|--|
| ASR errors per line / whole mix | | | |
| ECAPA vs held-out real clips (ceiling = real-to-real) | | | |
| F0 std / p5-p95 range (st) | | | |
| energy variance | | | |
| peak / clipped / duration | | | |

## Checks
- Peak VRAM <MiB> (gate <MiB>); resident service downtime <s>, health OK after.
- Renders logged in <renders.jsonl>.

## Owner verdict
- Picked: <letter> = <A|B> on <date>. Quote: "<owner's words>". New baseline: <A|B>.
