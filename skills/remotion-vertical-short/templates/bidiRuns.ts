// Group caption words into bidi runs: consecutive Latin (LTR) words become ONE ltr run so a multi-word term keeps its reading
// order inside an RTL line. Rendering each Latin word as its own isolated span lets the RTL paragraph order them right-to-left
// ("Oldest House" shows as "House Oldest" - the Control v4 bug, 2026-12-11). Pure module: no imports, tested with node.
export interface RunWord { word: string; lang: "ar" | "en" }
export interface Run<T extends RunWord> { dir: "rtl" | "ltr"; words: T[]; first: number }
export function bidiRuns<T extends RunWord>(words: T[]): Run<T>[] {
  const runs: Run<T>[] = [];
  words.forEach((w, i) => {
    const dir = w.lang === "en" ? "ltr" : "rtl";
    const last = runs[runs.length - 1];
    if (last && last.dir === "ltr" && dir === "ltr") last.words.push(w);
    else runs.push({ dir, words: [w], first: i });
  });
  return runs;
}
// Visual left-to-right order of the words on screen for an RTL line (what a viewer reads from the left edge).
export function visualOrderLtr<T extends RunWord>(words: T[]): string[] {
  return bidiRuns(words).reverse().flatMap((r) => r.dir === "ltr" ? r.words.map((w) => w.word) : r.words.map((w) => w.word));
}
