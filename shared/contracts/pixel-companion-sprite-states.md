# Pixel Companion RGBA Sprite-State Contract (`ADR-SKE-003`)

Single-source sprite-state contract shared by `skills/avatar-pixel-companion` and `skills/brand-kit-manifest` (eliminating duplicated 4-gram tables across studio skills):

| State Index | Canonical State ID | Frames | Loop / Hold Rule | Canvas & Alpha Invariant |
| :--- | :--- | :---: | :--- | :--- |
| `0` | `idle_blink` | `8` | Beat-matched hold + 3-step eyelid blink | `640x640` straight-alpha RGBA, `5 px` RGB bleed under `alpha == 0` |
| `1` | `explain_point` | `8` | Integer upper-body breath, `NEAREST` scale | `0.00000%` 5-background halo, `0 px` baseline jump |
| `2` | `warn_shield` | `8` | Security / CI gate alert beat | Lower-row stage cards clamped to `x <= 772` (`0 px` overlap) |
| `3` | `celebrate_ship` | `8` | Payoff / green-check beat | Verified by `skills/video-qa-gate/scripts/sprite_motion_check.py` |
| `4` | `think_inspect` | `8` | Root-cause / audit beat | Diagonal eyeglass lens glint without 2-frame ping-pong |
| `5` | `outro_wave` | `8` | Spoken outro `[430..1491]` | Symmetric `(540.0, 960.0)` `[72..1008]` stage lock |
