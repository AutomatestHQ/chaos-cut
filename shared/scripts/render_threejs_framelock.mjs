#!/usr/bin/env node
// SPDX-License-Identifier: Apache-2.0
// Frame-locked headless Three.js capture with closed-GOP BT.709 encode, bounded image2pipe drain,
// -pgid worker reaper (SIGTERM->SIGKILL), --single-process ban, and ChaosCurveTrack/v1 evaluation.

import { execFileSync, spawn } from "node:child_process";
import { once } from "node:events";
import { readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { evaluateTrackSet } from "./keyframe_evaluator.mjs";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const HS_SCRIPT = path.join(HERE, "house_standards.py");

export function readHouseRemotionCrf() {
  const raw = execFileSync("python3", [HS_SCRIPT, "get", "encode.remotion_raw.mp4"], {
    encoding: "utf-8",
    timeout: 10_000,
  }).trim();
  const match = raw.match(/--?crf[= ](\d+)/);
  if (!match) throw new Error(`Could not derive crf from house encode.remotion_raw.mp4: ${raw}`);
  return Number(match[1]);
}

export function assertNoSingleProcess(args) {
  for (const flag of args) {
    if (flag === "--single-process" || flag.startsWith("--single-process=")) {
      throw new Error("Banned Chromium flag --single-process is forbidden (causes crashes)");
    }
  }
}

export function buildChromiumArgs(extraArgs = []) {
  const base = ["--no-sandbox", "--disable-dev-shm-usage", "--disable-gpu-sandbox", "--ignore-gpu-blocklist", ...extraArgs];
  assertNoSingleProcess(base);
  return base;
}

export function buildFfmpegArgs({ fps, crf, outputPath, width, height, inputFormat = "image2pipe" }) {
  if (!Number.isFinite(fps) || fps <= 0) throw new Error(`Invalid fps: ${fps}`);
  const resolvedCrf = crf ?? readHouseRemotionCrf();
  const args = ["-nostdin", "-y", "-f", inputFormat];
  if (inputFormat === "rawvideo") {
    if (!width || !height) throw new Error("rawvideo requires width and height");
    args.push("-pix_fmt", "rgba", "-s", `${width}x${height}`);
  } else if (inputFormat === "image2pipe") {
    args.push("-vcodec", "png");
  }
  args.push(
    "-r", String(fps),
    "-i", "pipe:0",
    "-c:v", "libx264",
    "-crf", String(resolvedCrf),
    "-flags", "+cgop",
    "-g", String(fps),
    "-keyint_min", String(fps),
    "-sc_threshold", "0",
    "-bf", "2",
    "-pix_fmt", "yuv420p",
    "-color_range", "tv",
    "-colorspace", "bt709",
    "-color_primaries", "bt709",
    "-color_trc", "bt709",
    "-x264-params", "colorprim=bt709:transfer=bt709:colormatrix=bt709",
    outputPath,
  );
  return args;
}

export async function writeFrameWithBackpressure(writable, chunk, signal) {
  if (signal?.aborted) throw signal.reason ?? new Error("Frame write aborted");
  const ok = writable.write(chunk);
  if (!ok) await once(writable, "drain", signal ? { signal } : undefined);
}

export function createProcessGroupReaper(proc, killFn = process.kill.bind(process), { escalateMs = 0 } = {}) {
  let reaped = false;
  let timer = null;
  const send = (sig) => {
    try {
      killFn(-proc.pid, sig);
      return true;
    } catch (err) {
      if (err && err.code === "ESRCH") return false;
      throw err;
    }
  };
  const reap = (signal = "SIGTERM") => {
    if (reaped || !proc || typeof proc.pid !== "number" || proc.pid <= 0) return false;
    reaped = true;
    const sent = send(signal);
    if (sent && signal === "SIGTERM" && escalateMs > 0) {
      timer = setTimeout(() => send("SIGKILL"), escalateMs);
      if (typeof timer.unref === "function") timer.unref();
    }
    return sent;
  };
  reap.disarm = () => { if (timer) { clearTimeout(timer); timer = null; } };
  return reap;
}

export function buildFrameClockInitScript() {
  return `(() => {
    let __chaosNowMs = 0;
    const __origPerfNow = performance.now.bind(performance);
    const __origDateNow = Date.now.bind(Date);
    performance.now = () => __chaosNowMs;
    Date.now = () => Math.floor(__chaosNowMs);
    const __rafQueue = [];
    window.requestAnimationFrame = (cb) => { __rafQueue.push(cb); return __rafQueue.length; };
    window.__setChaosFrameTime = (frame, fps) => {
      __chaosNowMs = (frame / fps) * 1000.0;
      const pending = __rafQueue.splice(0, __rafQueue.length);
      for (const cb of pending) cb(__chaosNowMs);
    };
    window.__restoreChaosClock = () => { performance.now = __origPerfNow; Date.now = __origDateNow; };
    const __patchThreeClock = (threeObj) => {
      if (threeObj && threeObj.Clock && !threeObj.Clock.prototype.__chaosPatched) {
        let __lastClockMs = 0;
        threeObj.Clock.prototype.getDelta = function () {
          const dt = Math.max(0, (__chaosNowMs - __lastClockMs) / 1000.0);
          __lastClockMs = __chaosNowMs;
          return dt;
        };
        threeObj.Clock.prototype.__chaosPatched = true;
      }
    };
    let __threeRef = window.THREE;
    __patchThreeClock(__threeRef);
    Object.defineProperty(window, "THREE", {
      configurable: true,
      get() { return __threeRef; },
      set(v) { __threeRef = v; __patchThreeClock(v); },
    });
  })();`;
}

export function parseCliArgs(argv) {
  const opts = { fps: 30, startFrame: 0, endFrame: null, crf: null, width: 1080, height: 1920, sceneUrl: null, output: null, curvesJson: null };
  const needVal = (flag, i) => {
    if (i + 1 >= argv.length) throw new Error(`Missing value for ${flag}`);
    return argv[i + 1];
  };
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    if (a === "--single-process" || a.startsWith("--single-process=")) assertNoSingleProcess([a]);
    else if (a === "--scene-url") opts.sceneUrl = needVal(a, i++);
    else if (a === "--output") opts.output = needVal(a, i++);
    else if (a === "--fps") opts.fps = Number(needVal(a, i++));
    else if (a === "--start-frame") opts.startFrame = Number(needVal(a, i++));
    else if (a === "--end-frame") opts.endFrame = Number(needVal(a, i++));
    else if (a === "--crf") opts.crf = Number(needVal(a, i++));
    else if (a === "--width") opts.width = Number(needVal(a, i++));
    else if (a === "--height") opts.height = Number(needVal(a, i++));
    else if (a === "--curves-json") opts.curvesJson = needVal(a, i++);
    else throw new Error(`Unknown option: ${a}`);
  }
  if (!Number.isFinite(opts.fps) || opts.fps <= 0) throw new Error(`Invalid --fps: ${opts.fps}`);
  if (!Number.isFinite(opts.startFrame) || opts.startFrame < 0) throw new Error(`Invalid --start-frame: ${opts.startFrame}`);
  if (opts.endFrame !== null && (!Number.isFinite(opts.endFrame) || opts.endFrame <= opts.startFrame)) {
    throw new Error(`Invalid --end-frame: ${opts.endFrame}`);
  }
  return opts;
}

async function runCli() {
  const opts = parseCliArgs(process.argv.slice(2));
  if (!opts.sceneUrl || !opts.output || opts.endFrame === null) {
    throw new Error("Usage: render_threejs_framelock.mjs --scene-url URL --output MP4 --start-frame N --end-frame M [--fps 30] [--crf N] [--curves-json PATH]");
  }
  const curves = opts.curvesJson ? JSON.parse(readFileSync(opts.curvesJson, "utf-8")) : null;
  const crf = opts.crf ?? readHouseRemotionCrf();
  const { chromium } = await import("playwright");
  const controller = new AbortController();
  const ffArgs = buildFfmpegArgs({ fps: opts.fps, crf, outputPath: opts.output, width: opts.width, height: opts.height });
  const ff = spawn("ffmpeg", ffArgs, { stdio: ["pipe", "inherit", "inherit"], detached: true });
  const reap = createProcessGroupReaper(ff, process.kill.bind(process), { escalateMs: 3000 });
  const onAbort = () => reap("SIGTERM");
  const onSig = (sig) => controller.abort(new Error(`Received ${sig}`));
  controller.signal.addEventListener("abort", onAbort, { once: true });
  process.once("SIGINT", onSig);
  process.once("SIGTERM", onSig);
  ff.on("error", (err) => controller.abort(err));
  ff.stdin.on("error", (err) => controller.abort(err));
  let finished = false;
  ff.once("exit", (code) => {
    reap.disarm();
    if (!finished && code !== 0) controller.abort(new Error(`ffmpeg exited early with code ${code}`));
  });
  let browser;
  try {
    browser = await chromium.launch({ headless: true, args: buildChromiumArgs() });
    const page = await browser.newPage({ viewport: { width: opts.width, height: opts.height } });
    await page.addInitScript(buildFrameClockInitScript());
    await page.goto(opts.sceneUrl, { waitUntil: "networkidle" });
    for (let frame = opts.startFrame; frame < opts.endFrame; frame++) {
      const curveValues = curves ? evaluateTrackSet(curves, frame / opts.fps) : null;
      await page.evaluate(({ f, fps, cv }) => {
        window.__setChaosFrameTime(f, fps);
        if (typeof window.__renderAtFrame !== "function") {
          throw new Error("Scene must expose window.__renderAtFrame(frame, fps, curveValues)");
        }
        window.__renderAtFrame(f, fps, cv);
      }, { f: frame, fps: opts.fps, cv: curveValues });
      const png = await page.screenshot({ type: "png" });
      await writeFrameWithBackpressure(ff.stdin, png, controller.signal);
    }
    finished = true;
    ff.stdin.end();
    const [code] = await once(ff, "close");
    if (code !== 0) throw new Error(`ffmpeg exited with code ${code}`);
  } catch (err) {
    controller.abort(err);
    throw err;
  } finally {
    reap.disarm();
    controller.signal.removeEventListener("abort", onAbort);
    process.removeListener("SIGINT", onSig);
    process.removeListener("SIGTERM", onSig);
    if (browser) {
      try { await browser.close(); } catch { /* preserve primary error */ }
    }
  }
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  runCli().catch((err) => {
    console.error(err.message || err);
    process.exit(1);
  });
}
