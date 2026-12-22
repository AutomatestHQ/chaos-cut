// Loads the kit's font files before the first frame renders (delayRender), so Arabic shaping is final in every frame.
import { continueRender, delayRender, staticFile } from "remotion";
import { KIT } from "./theme";
let started = false;
export const ensureFonts = () => {
  if (started || typeof document === "undefined") return;
  started = true;
  const h = delayRender("fonts");
  Promise.all((KIT.fonts.files as [string, string, string][]).map(([family, file, weight]) =>
    new FontFace(family, `url(${staticFile(file)}) format('truetype')`, { weight }).load().then((ff) => { (document.fonts as any).add(ff); })))
    .then(() => document.fonts.ready).then(() => continueRender(h)).catch((e) => { console.error(e); continueRender(h); });
};
// The Arabic face MUST join glyphs; proof it with a CaptionTest still before building anything else.
// No generic fallback families: a missing brand font must show up (caption_typography_check.py detects fallback), never be hidden.
export const AR_FONT = `'${KIT.fonts.arabic}'`;
// The matched Latin partner of the pair (fonts.latin); older kits only had latinDisplay.
export const LATIN_FONT = `'${KIT.fonts.latin ?? KIT.fonts.latinDisplay}'`;
export const LATIN_DISPLAY = `'${KIT.fonts.latinDisplay}'`;
export const LATIN_UI = `'${KIT.fonts.latinUi}'`;
export const MONO_FONT = `'${KIT.fonts.mono ?? KIT.fonts.latin ?? KIT.fonts.latinDisplay}'`;
