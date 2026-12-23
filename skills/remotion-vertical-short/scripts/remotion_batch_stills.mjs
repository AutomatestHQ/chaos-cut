#!/usr/bin/env node
// Single-bundle, single-browser Remotion batch runner for shift-left preflight stills, micro-clips, and overlay layers.
// Supports hardware --gl=angle-egl on Linux NVIDIA with automatic one-shot retry fallback to --gl=swangle.
// Usage: node remotion_batch_stills.mjs SPEC.json
import { createRequire } from "node:module";
import { readFileSync, rmSync } from "node:fs";
import { join, resolve } from "node:path";

const specPath = process.argv[2];
if (!specPath) {
  console.error("usage: remotion_batch_stills.mjs SPEC.json");
  process.exit(2);
}
const spec = JSON.parse(readFileSync(specPath, "utf-8"));
const remotionDir = resolve(spec.remotionDir);
const require = createRequire(join(remotionDir, "package.json"));
const { bundle } = require("@remotion/bundler");
const { openBrowser, selectComposition, renderStill, renderMedia } = require("@remotion/renderer");

const compId = spec.compId;
const entryPoint = resolve(remotionDir, spec.entryPoint || "src/index.ts");
const publicDir = resolve(remotionDir, "public");
const chrome = spec.browserExecutable || undefined;
const requestedGl = spec.gl || undefined;
const strictRaw = String(process.env.CHAOSCUT_STRICT_GPU || "").trim().toLowerCase();
const strictGpuOverrides = ["1", "true", "yes"].includes(strictRaw);
const strictGpuDisabled = ["0", "false", "no"].includes(strictRaw);
const cpuTestEnv = strictGpuDisabled || (!strictGpuOverrides && ["1", "true", "yes"].includes(String(process.env.CHAOSCUT_ALLOW_CPU_TESTS || "").trim().toLowerCase()));
const allowSwangle = Boolean(spec.allowSwangle) || cpuTestEnv;
const concurrency = Number(spec.concurrency || 2);

async function runBatchWithGl(serveUrl, activeGl) {
  let browser = null;
  try {
    browser = await openBrowser("chrome", {
      browserExecutable: chrome,
      chromiumOptions: activeGl ? { gl: activeGl } : undefined,
    });

    const compCache = new Map();
    const getComp = async (propsObj) => {
      const key = JSON.stringify(propsObj || {});
      if (compCache.has(key)) return compCache.get(key);
      const c = await selectComposition({
        serveUrl,
        id: compId,
        inputProps: propsObj || {},
        puppeteerInstance: browser,
      });
      compCache.set(key, c);
      return c;
    };

    for (const task of spec.tasks || []) {
      const props = task.props || {};
      const composition = await getComp(props);
      if (task.kind === "still") {
        await renderStill({
          composition,
          serveUrl,
          output: task.out,
          frame: Number(task.frame),
          inputProps: props,
          puppeteerInstance: browser,
          imageFormat: task.imageFormat || "png",
          transparent: Boolean(task.transparent),
        });
      } else if (task.kind === "media") {
        await renderMedia({
          composition,
          serveUrl,
          codec: task.codec || "h264",
          crf: task.crf !== undefined ? Number(task.crf) : 16,
          pixelFormat: task.pixelFormat || "yuv420p",
          proresProfile: task.proresProfile || undefined,
          imageFormat: task.imageFormat || undefined,
          outputLocation: task.out,
          frameRange: task.frameRange,
          inputProps: props,
          puppeteerInstance: browser,
          concurrency,
          muted: Boolean(task.muted),
        });
      } else {
        throw new Error(`unknown task kind: ${task.kind}`);
      }
    }
  } finally {
    if (browser) {
      try { await browser.close({ silent: false }); } catch {}
    }
  }
}

let serveUrl = null;
try {
  serveUrl = await bundle({
    entryPoint,
    publicDir,
    onProgress: () => {},
  });
  try {
    await runBatchWithGl(serveUrl, requestedGl);
  } catch (err) {
    if (requestedGl === "angle-egl" && allowSwangle) {
      console.warn(`remotion_batch_stills: gl=angle-egl failed (${err?.message || err}); explicit allowSwangle enabled, retrying gl=swangle`);
      await runBatchWithGl(serveUrl, "swangle");
    } else if (requestedGl === "angle-egl") {
      throw new Error(`remotion_batch_stills (${err?.message || err}): gl=angle-egl failed and silent CPU --gl=swangle fallback is refused in production. Pass --allow-swangle or CHAOSCUT_ALLOW_CPU_TESTS=1 for CPU-only tests.`);
    } else {
      throw err;
    }
  }
} finally {
  if (serveUrl && serveUrl.startsWith("/tmp")) {
    try { rmSync(serveUrl, { recursive: true, force: true }); } catch {}
  }
}
