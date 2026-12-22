// Loads the brand's TITLE font before the first frame (delayRender), so Arabic shaping is final in every frame.
// The font is a brand-kit field: fonts.title = { family, file } (retro: Handjet; Automatest: IBM Plex Sans Arabic). Older kits without
// fonts.title fall back to fonts.arabic and its entry in fonts.files. No generic fallback family on purpose: a missing font must show
// up in the render, never be hidden.
import { continueRender, delayRender, staticFile } from "remotion";
import kit from "../public/brand/brand-kit.json";

type Kit = { fonts: { title?: { family: string; file: string; weight?: string }; arabic?: string; files?: [string, string, string][] } };
export const titleFontSpec = (k: Kit): { family: string; file: string; weight: string } => {
  const t = k.fonts.title;
  if (t) return { family: t.family, file: t.file, weight: t.weight ?? "100 900" };
  const fam = k.fonts.arabic ?? "";
  const row = (k.fonts.files ?? []).find((f) => f[0] === fam);
  if (!row) throw new Error("brand kit has no fonts.title and no fonts.files row for fonts.arabic");
  return { family: fam, file: row[1], weight: row[2] };
};
const SPEC = titleFontSpec(kit as unknown as Kit);
export const TITLE_FONT = `'${SPEC.family}'`;
let started = false;
export const ensureTitleFont = (): void => {
  if (started || typeof document === "undefined") return;
  started = true;
  const h = delayRender("title-font");
  new FontFace(SPEC.family, `url(${staticFile(SPEC.file)}) format('truetype')`, { weight: SPEC.weight })
    .load()
    .then((ff) => { (document.fonts as FontFaceSet).add(ff); return document.fonts.ready; })
    .then(() => continueRender(h))
    .catch((e) => { console.error(e); continueRender(h); });
};
