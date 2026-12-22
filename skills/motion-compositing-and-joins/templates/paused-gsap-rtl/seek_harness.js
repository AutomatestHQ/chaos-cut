// SPDX-License-Identifier: Apache-2.0
// Clean-room deterministic paused-timeline seek harness for local HTML/Chromium capture.
// Zero external dependencies or CDN URLs. Works via classic <script>, CommonJS require(), or ESM interop.
(function (root, factory) {
  const api = factory(root);
  if (typeof module === "object" && module && module.exports) {
    module.exports = api;
  }
  if (root && typeof root === "object") {
    root.ChaosCutSeek = api;
    if (!Array.isArray(root.__timelines)) {
      root.__timelines = [];
    }
  }
})(typeof globalThis !== "undefined" ? globalThis : this, function (root) {
  "use strict";

  const EASINGS = Object.freeze({
    linear: function (p) { return p; },
    easeOutCubic: function (p) {
      const q = 1 - p;
      return 1 - q * q * q;
    },
    easeInOutCubic: function (p) {
      return p < 0.5 ? 4 * p * p * p : 1 - Math.pow(-2 * p + 2, 3) / 2;
    },
  });

  const WALL_CLOCK_RE = /\b(?:requestAnimationFrame|setInterval|setTimeout|Date\.now|performance\.now)\b/;
  const CDN_URL_RE = /(?:https?:)?\/\/(?:ajax\.googleapis\.com|esm\.sh|skypack\.dev|ga\.jspm\.io|cdn\.|cdnjs\.|unpkg\.com|fonts\.googleapis\.com|fonts\.gstatic\.com)/i;
  const GSAP_CALL_RE = /\.(fromTo|from|to)\s*\(/g;

  function clamp(v, lo, hi) {
    return Math.min(hi, Math.max(lo, v));
  }

  function assertPlainNumericMap(obj, label) {
    if (!obj || typeof obj !== "object" || Array.isArray(obj)) {
      throw new TypeError(label + " must be a plain object");
    }
    const keys = Object.keys(obj).sort();
    if (keys.length === 0) {
      throw new RangeError(label + " must contain at least one numeric property");
    }
    for (const k of keys) {
      const val = obj[k];
      if (typeof val !== "number" || !Number.isFinite(val)) {
        throw new TypeError(label + "." + k + " must be a finite number");
      }
    }
    return keys;
  }

  function validateFromToSpec(spec) {
    if (!spec || typeof spec !== "object" || Array.isArray(spec)) {
      throw new TypeError("track spec must be an object");
    }
    if (typeof spec.target !== "string" || spec.target.trim().length === 0) {
      throw new TypeError("track.target must be a non-empty string");
    }
    if (spec.immediateRender !== false) {
      throw new Error(
        "track '" + spec.target + "' must explicitly set immediateRender: false for seek determinism"
      );
    }
    if (typeof spec.startS !== "number" || !Number.isFinite(spec.startS) || spec.startS < 0) {
      throw new RangeError("track.startS must be finite and >= 0");
    }
    if (typeof spec.durationS !== "number" || !Number.isFinite(spec.durationS) || spec.durationS <= 0) {
      throw new RangeError("track.durationS must be finite and > 0");
    }
    const fromKeys = assertPlainNumericMap(spec.from, "track.from");
    const toKeys = assertPlainNumericMap(spec.to, "track.to");
    if (fromKeys.length !== toKeys.length || fromKeys.some(function (k, i) { return k !== toKeys[i]; })) {
      throw new Error("track.from and track.to must declare identical property keys");
    }
    const easeName = spec.ease === undefined ? "linear" : spec.ease;
    if (!Object.prototype.hasOwnProperty.call(EASINGS, easeName)) {
      throw new RangeError("unsupported ease '" + easeName + "'");
    }
    return {
      target: spec.target,
      startS: spec.startS,
      durationS: spec.durationS,
      from: Object.assign({}, spec.from),
      to: Object.assign({}, spec.to),
      keys: fromKeys,
      ease: easeName,
      immediateRender: false,
    };
  }

  function cloneCanonical(state) {
    const out = {};
    for (const target of Object.keys(state).sort()) {
      const props = state[target];
      const copied = {};
      for (const key of Object.keys(props).sort()) {
        copied[key] = props[key];
      }
      out[target] = copied;
    }
    return out;
  }

  function createPureTimeline(config) {
    if (!config || typeof config !== "object") {
      throw new TypeError("timeline config must be an object");
    }
    const id = typeof config.id === "string" && config.id.trim() ? config.id.trim() : "timeline";
    if (typeof config.durationS !== "number" || !Number.isFinite(config.durationS) || config.durationS <= 0) {
      throw new RangeError("timeline.durationS must be finite and > 0");
    }
    if (!Array.isArray(config.tracks) || config.tracks.length === 0) {
      throw new RangeError("timeline.tracks must be a non-empty array");
    }
    const validated = config.tracks.map(function (spec, index) {
      return { spec: validateFromToSpec(spec), index: index };
    });
    validated.sort(function (a, b) {
      return a.spec.startS - b.spec.startS || a.index - b.index;
    });
    const baseState = {};
    if (config.initialState && typeof config.initialState === "object") {
      for (const target of Object.keys(config.initialState)) {
        const props = config.initialState[target];
        assertPlainNumericMap(props, "timeline.initialState." + target);
        baseState[target] = Object.assign({}, props);
      }
    }
    for (const item of validated) {
      const tr = item.spec;
      if (!baseState[tr.target]) {
        baseState[tr.target] = {};
      }
      for (const key of tr.keys) {
        if (!Object.prototype.hasOwnProperty.call(baseState[tr.target], key)) {
          baseState[tr.target][key] = tr.from[key];
        }
      }
    }

    const onUpdate = typeof config.onUpdate === "function" ? config.onUpdate : null;
    let paused = true;
    let currentTime = 0;
    let currentState = cloneCanonical(baseState);

    function evaluateAt(timeS) {
      const clamped = clamp(timeS, 0, config.durationS);
      const next = cloneCanonical(baseState);
      for (const item of validated) {
        const tr = item.spec;
        if (clamped < tr.startS) {
          continue;
        }
        const rawP = clamp((clamped - tr.startS) / tr.durationS, 0, 1);
        const eased = EASINGS[tr.ease](rawP);
        for (const key of tr.keys) {
          const val = tr.from[key] + (tr.to[key] - tr.from[key]) * eased;
          next[tr.target][key] = Object.is(val, -0) ? 0 : val;
        }
      }
      return { timeS: clamped, state: next };
    }

    return {
      id: id,
      isPaused: function () { return paused; },
      getTime: function () { return currentTime; },
      getDuration: function () { return config.durationS; },
      getState: function () { return cloneCanonical(currentState); },
      pause: function (timeS) {
        paused = true;
        if (timeS !== undefined) {
          return this.seek(timeS);
        }
        return this;
      },
      seek: function (timeS) {
        if (typeof timeS !== "number" || !Number.isFinite(timeS)) {
          throw new RangeError("seek time must be a finite number");
        }
        paused = true;
        const result = evaluateAt(timeS);
        currentTime = result.timeS;
        currentState = result.state;
        if (onUpdate) {
          onUpdate(cloneCanonical(currentState), currentTime);
        }
        return cloneCanonical(currentState);
      },
    };
  }

  function ensureRegistry(target) {
    const host = target !== undefined ? target : root;
    if (!host || typeof host !== "object") {
      throw new TypeError("registry host object is required");
    }
    if (!Array.isArray(host.__timelines)) {
      host.__timelines = [];
    }
    return host.__timelines;
  }

  function registerTimeline(timeline, target) {
    if (!timeline || typeof timeline.seek !== "function") {
      throw new TypeError("timeline must expose a seek(timeS) function");
    }
    if (typeof timeline.pause === "function") {
      timeline.pause();
    }
    const registry = ensureRegistry(target);
    registry.push(timeline);
    return timeline;
  }

  function seekAll(frame, fps, target) {
    if (typeof frame !== "number" || !Number.isFinite(frame) || frame < 0) {
      throw new RangeError("frame must be finite and >= 0");
    }
    if (typeof fps !== "number" || !Number.isFinite(fps) || fps <= 0) {
      throw new RangeError("fps must be finite and > 0");
    }
    const host = target !== undefined ? target : root;
    const registry = ensureRegistry(host);
    const timeS = frame / fps;
    const snapshots = {};
    for (let i = 0; i < registry.length; i += 1) {
      const tl = registry[i];
      if (typeof tl.pause === "function" && (typeof tl.isPaused !== "function" || !tl.isPaused())) {
        tl.pause();
      }
      const res = tl.seek(timeS);
      const baseKey = tl.id || String(i);
      let key = baseKey;
      let suffix = i;
      while (Object.prototype.hasOwnProperty.call(snapshots, key)) {
        key = baseKey + "#" + String(suffix);
        suffix += 1;
      }
      snapshots[key] = res !== undefined ? res : (typeof tl.getState === "function" ? tl.getState() : null);
    }
    if (host.document && typeof host.document.getAnimations === "function") {
      const anims = host.document.getAnimations();
      for (let j = 0; j < anims.length; j += 1) {
        const anim = anims[j];
        if (typeof anim.pause === "function") {
          anim.pause();
        }
        anim.currentTime = timeS * 1000;
      }
    }
    return { frame: frame, fps: fps, timeS: timeS, timelines: snapshots };
  }

  async function waitForFonts(doc, fontSpecs) {
    if (!doc || !doc.fonts || typeof doc.fonts.load !== "function" || !doc.fonts.ready) {
      throw new Error("document.fonts API unavailable; cannot verify font readiness");
    }
    const specs = Array.isArray(fontSpecs) ? fontSpecs : [];
    let loadedCount = 0;
    for (const spec of specs) {
      const faces = await doc.fonts.load(spec);
      if (!Array.isArray(faces) || faces.length === 0) {
        throw new Error("font failed to load: " + spec);
      }
      loadedCount += faces.length;
    }
    await doc.fonts.ready;
    return { ready: true, loadedCount: loadedCount };
  }

  function buildRtlBidiRuns(words) {
    if (!Array.isArray(words)) {
      throw new TypeError("words must be an array");
    }
    const runs = [];
    for (let i = 0; i < words.length; i += 1) {
      const w = words[i];
      const dir = w && w.lang === "en" ? "ltr" : "rtl";
      const last = runs[runs.length - 1];
      if (last && last.dir === "ltr" && dir === "ltr") {
        last.words.push(w);
      } else {
        runs.push({ dir: dir, words: [w], first: i });
      }
    }
    return runs;
  }

  function isRegexStart(prevToken) {
    if (!prevToken) {
      return true;
    }
    if ("([{:;,=!?&|+-*%^~<>".indexOf(prevToken) !== -1) {
      return true;
    }
    return /^(?:return|throw|case|in|of|typeof|void|delete|new|else|do)$/.test(prevToken);
  }

  function lexStripComments(source, blankStrings) {
    const text = String(source);
    let out = "";
    let i = 0;
    let quote = null;
    let inRegex = false;
    let inRegexClass = false;
    let prevToken = "";
    let ident = "";
    while (i < text.length) {
      const ch = text[i];
      const next = text[i + 1];
      if (quote) {
        if (ch === "\\" && i + 1 < text.length) {
          out += blankStrings ? (next === "\n" ? "\n" : "  ") : ch + next;
          i += 2;
          continue;
        }
        if (ch === quote) {
          out += ch;
          quote = null;
          prevToken = "str";
        } else {
          out += blankStrings ? (ch === "\n" ? "\n" : " ") : ch;
        }
        i += 1;
        continue;
      }
      if (inRegex) {
        if (ch === "\n") {
          // Regex literals cannot span unescaped newlines; abort false-positive regex state.
          inRegex = false;
          inRegexClass = false;
          out += ch;
          prevToken = "";
          i += 1;
          continue;
        }
        out += blankStrings ? " " : ch;
        if (ch === "\\" && i + 1 < text.length) {
          out += blankStrings ? " " : next;
          i += 2;
          continue;
        }
        if (ch === "[") inRegexClass = true;
        else if (ch === "]") inRegexClass = false;
        else if (ch === "/" && !inRegexClass) {
          inRegex = false;
          prevToken = "regex";
        }
        i += 1;
        continue;
      }
      if (ch === '"' || ch === "'" || ch === "`") {
        quote = ch;
        out += ch;
        ident = "";
        i += 1;
        continue;
      }
      if (ch === "/" && next === "/") {
        while (i < text.length && text[i] !== "\n") {
          i += 1;
        }
        continue;
      }
      if (ch === "/" && next === "*") {
        i += 2;
        while (i < text.length) {
          if (text[i] === "*" && text[i + 1] === "/") {
            i += 2;
            break;
          }
          if (text[i] === "\n") {
            out += "\n";
          }
          i += 1;
        }
        continue;
      }
      if ((ch === "+" || ch === "-") && next === ch) {
        out += ch + next;
        ident = "";
        prevToken = ch + next;
        i += 2;
        continue;
      }
      if (ch === "/" && isRegexStart(prevToken)) {
        inRegex = true;
        inRegexClass = false;
        out += blankStrings ? " " : ch;
        ident = "";
        i += 1;
        continue;
      }
      out += ch;
      if (/[A-Za-z0-9_$]/.test(ch)) {
        ident += ch;
        prevToken = ident;
      } else {
        ident = "";
        if (!/\s/.test(ch)) {
          prevToken = ch;
        }
      }
      i += 1;
    }
    return out;
  }

  function findCallWindow(text, openParenIndex) {
    let depth = 0;
    let quote = null;
    for (let i = openParenIndex; i < text.length; i += 1) {
      const ch = text[i];
      if (quote) {
        if (ch === "\\" && i + 1 < text.length) {
          i += 1;
          continue;
        }
        if (ch === quote) {
          quote = null;
        }
        continue;
      }
      if (ch === '"' || ch === "'" || ch === "`") {
        quote = ch;
        continue;
      }
      if (ch === "(") depth += 1;
      else if (ch === ")") {
        depth -= 1;
        if (depth === 0) {
          return text.slice(openParenIndex, i + 1);
        }
      }
    }
    return text.slice(openParenIndex);
  }

  function lintTimelineSource(source) {
    const fullNoComments = lexStripComments(source, false);
    const codeOnly = lexStripComments(source, true);
    const findings = [];
    if (WALL_CLOCK_RE.test(codeOnly)) {
      findings.push({ rule: "WALL_CLOCK_API", message: "avoid wall-clock or RAF APIs inside seekable timelines" });
    }
    if (CDN_URL_RE.test(fullNoComments)) {
      findings.push({ rule: "EXTERNAL_CDN", message: "external CDN URLs are disallowed; bundle assets locally" });
    }
    GSAP_CALL_RE.lastIndex = 0;
    let match;
    while ((match = GSAP_CALL_RE.exec(codeOnly)) !== null) {
      const method = match[1];
      const openIdx = codeOnly.indexOf("(", match.index);
      const argsText = findCallWindow(codeOnly, openIdx);
      if (method === "to") {
        findings.push({
          rule: "RELATIVE_TO_TWEEN",
          message: "use explicit fromTo(..., { immediateRender: false }) instead of relative .to()",
        });
      } else if (!/immediateRender\s*:\s*false\b/.test(argsText)) {
        findings.push({
          rule: "MISSING_IMMEDIATE_RENDER_FALSE",
          message: "." + method + "() must explicitly set immediateRender: false",
        });
      }
    }
    return findings;
  }

  return Object.freeze({
    validateFromToSpec: validateFromToSpec,
    createPureTimeline: createPureTimeline,
    ensureRegistry: ensureRegistry,
    registerTimeline: registerTimeline,
    seekAll: seekAll,
    waitForFonts: waitForFonts,
    buildRtlBidiRuns: buildRtlBidiRuns,
    lintTimelineSource: lintTimelineSource,
  });
});
