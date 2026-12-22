# Shared 9:16 Studio Master Short-Form Engineering Laws

1. **Safe Coordinate Contract (`1080x1920`):**
   - `y: 0-180px`: Top platform UI clearance (only approved brand bug/header at `y >= 44-182px` per flavor).
   - `y: 210-860px`: Hard face-exclusion zone on full-frame A-roll (adjusted to `y: 110-760px` on `50/50` top-half splits).
   - `y: 1210-1460px` (`x <= 918px`): Primary caption zone clear of right-rail engagement icons and `y >= 1520px` bottom UI.
2. **Closed-Hole + Glow-Unmixing Violet-Safe `#FF00FF` Chroma Keying:**
   - Key pure `#FF00FF` globally (`R > 196, B > 196, G < 82, |R - B| < 48, min(R,B) - G > 125`) rather than border-only flood fill so enclosed cutouts (cords, cages, reels, arm gaps) clear completely; unmix warm-crimson and cyan outer light halos proportionally (`unmix_glow`) so glowing props never retain hot-pink/lavender rings; and apply `3px` boundary AA despill around all transparent contours.
3. **17-Point Studio Master QC Gate:**
   - Zero `#NN` episode numbers; `3.1s` cold open + `0.35s` dissolve; 100% matted presenter (`<= 0.78` glasses knee, zero hair halo); `>= 90px` top headroom; zero face-zone collisions; `>= 2.5s` callout dwell; zero raw OS emojis; mentioned-only third-party tool/platform logos; one-shot `6 fps` -> `0.5 Hz` breathing pixel companion; eye-contact trim + `0.45s` mosaic outro; -14 LUFS (house key loudness.integrated_lufs) / -1.5 dBTP (house key loudness.true_peak_max_dbtp) zero-click single audio bus (`-4.5 dB @ 2.4 kHz` BGM pocket); `house key encode.final` H.264 `yuv420p` (`cards/aspects/encoding-delivery.md`); 100% commercial-free SPDX provenance.
