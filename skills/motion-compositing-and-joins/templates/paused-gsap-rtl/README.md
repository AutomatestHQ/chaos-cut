<!-- SPDX-License-Identifier: Apache-2.0 -->
# Paused Timeline Seek & Arabic RTL Pattern (Clean-Room)

Frame-deterministic HTML/Chromium motion capture pattern informed by the
Apache-2.0 `heygen-com/hyperframes` architecture (clean-room, zero copied lines).

## Core Invariants

1. **Paused timeline registry (`window.__timelines`)**: Every timeline starts
   paused and exposes `seek(timeSeconds)`. Frame capture advances solely via
   `ChaosCutSeek.seekAll(frame, fps)`. Never drive capture with
   `requestAnimationFrame`, `Date.now()`, `performance.now()`, or timers.
2. **Explicit `fromTo()` + `immediateRender: false`**: Every animated property
   declares explicit `from` and `to` values plus `immediateRender: false`. This
   prevents creation-time mutation and relative-start drift during backward or
   random-order seeks.
3. **Font-ready barrier before frame 0**: Await `ChaosCutSeek.waitForFonts(document, fontSpecs)`
   so local `@font-face` files finish loading before the first frame capture.
   Fail closed if a required font returns an empty load list or `document.fonts`
   is unavailable.
4. **Native Chromium HarfBuzz RTL + grouped LTR runs**: Render Arabic lines
   inside a `dir="rtl"` container using native browser shaping (no per-glyph
   splitting, zero `letter-spacing` on Arabic). Group consecutive Latin words
   into a single `<span dir="ltr">...</span>` run using
   `ChaosCutSeek.buildRtlBidiRuns(words)` (mirroring
   `skills/remotion-vertical-short/templates/bidiRuns.ts`). Validate TSX/JS
   sources with `skills/motion-compositing-and-joins/scripts/bidi_anchor_lint.py`.
5. **Zero external CDN links**: Bundle all scripts and fonts locally so
   captures run offline and reproducibly.

## Pure CSS WAAPI / Vanilla JS vs. GSAP Licensing

- **Default (zero license friction)**: Use `ChaosCutSeek.createPureTimeline(...)`
  in `seek_harness.js` (vanilla JS deterministic interpolation) or native CSS
  Web Animations API (`anim.pause(); anim.currentTime = (frame / fps) * 1000;`).
- **GSAP note**: GSAP's standard no-charge license includes a SaaS / business
  clause restricting use in competing visual-animation builders or SaaS tools
  without a commercial license. Verify current GSAP license terms before
  bundling GSAP in any product; prefer the pure vanilla JS or WAAPI route when
  a zero-restriction Apache-2.0 / MIT stack is required.

## Minimal Usage

```html
<!doctype html>
<html lang="ar" dir="rtl">
  <head>
    <meta charset="utf-8" />
    <style>
      @font-face { font-family: "CairoLocal"; src: url("./fonts/Cairo-Bold.ttf") format("truetype"); font-weight: 700; }
      .line { direction: rtl; font-family: "CairoLocal", sans-serif; letter-spacing: 0; }
    </style>
  </head>
  <body>
    <h1 id="headline" class="line"></h1>
    <script src="./seek_harness.js"></script>
    <script>
      const line = document.getElementById("headline");
      for (const run of ChaosCutSeek.buildRtlBidiRuns([
        { word: "اختبار", lang: "ar" },
        { word: "ChaosCut", lang: "en" },
        { word: "RTL", lang: "en" },
      ])) {
        const span = document.createElement("span");
        span.dir = run.dir;
        span.textContent = run.words.map((w) => w.word).join(" ") + " ";
        line.appendChild(span);
      }

      const tl = ChaosCutSeek.createPureTimeline({
        id: "headline-in",
        durationS: 3.0,
        tracks: [
          {
            target: "headline",
            startS: 0.0,
            durationS: 1.0,
            from: { opacity: 0, translateY: 24 },
            to: { opacity: 1, translateY: 0 },
            ease: "easeOutCubic",
            immediateRender: false,
          },
        ],
        onUpdate: (state) => {
          const s = state.headline;
          if (!s) return;
          line.style.opacity = String(s.opacity);
          line.style.transform = `translateY(${s.translateY}px)`;
        },
      });
      ChaosCutSeek.registerTimeline(tl);
    </script>
  </body>
</html>
```

In your capture driver:

```js
await ChaosCutSeek.waitForFonts(document, ["700 48px 'CairoLocal'"]);
ChaosCutSeek.seekAll(frame, fps);
```
