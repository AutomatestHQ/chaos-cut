# SPDX-License-Identifier: Apache-2.0
"""Studio transcript span-to-frame grounder and Caliber v2.0 editable HITL HTML visualizer."""
from __future__ import annotations

import base64
import bisect
import hashlib
import html
import json
import math
import re
from typing import Any
import unicodedata as ud

_AR_MAP = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ى": "ي", "ة": "ه", "ـ": ""})
_PROCLITICS = ("وال", "فال", "بال", "كال", "لال", "لل", "ال", "و", "ف", "ب")
_SAFE_NAME_RE = re.compile(r"^[A-Za-z0-9._-]{1,128}$")
_WIN_RESERVED = frozenset(
    {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}
)
_FORBIDDEN_HEX = "#005596"
_MAX_LCS_OPS = 25_000_000


def sanitize_output_filename(output_name: str) -> str:
    if not isinstance(output_name, str):
        raise ValueError(f"Unsafe output_name rejected (CWE-023): {output_name!r}")
    if output_name != output_name.strip():
        raise ValueError(f"Unsafe whitespace in output_name (CWE-023): {output_name!r}")
    clean = output_name
    if (
        not clean
        or clean in (".", "..")
        or clean.startswith((".", "-"))
        or clean.endswith(".")
        or "/" in clean
        or "\\" in clean
        or ".." in clean
        or chr(0) in clean
    ):
        raise ValueError(f"Unsafe output_name rejected (CWE-023): {output_name!r}")
    if not _SAFE_NAME_RE.fullmatch(clean):
        raise ValueError(f"Invalid characters in output_name: {output_name!r}")
    if clean.split(".", 1)[0].upper() in _WIN_RESERVED:
        raise ValueError(f"Reserved filename rejected (CWE-023): {output_name!r}")
    return clean


def fold_studio_token(token: str, *, strip_proclitics: bool = True) -> str:
    norm = "".join(
        ch for ch in ud.normalize("NFKC", token).translate(_AR_MAP).lower() if ud.category(ch) != "Mn"
    )
    if not norm or all(not ch.isalnum() for ch in norm):
        return ""
    if strip_proclitics and any("\u0600" <= ch <= "\u06ff" for ch in norm):
        for pref in _PROCLITICS:
            if norm.startswith(pref) and len(norm) - len(pref) >= 3:
                norm = norm[len(pref) :]
                break
    return norm


def _is_word_char(ch: str) -> bool:
    return ch.isalnum() or ch == "_" or ch == "\u0640" or ud.category(ch) == "Mn"


def _tokenize_transcript(text: str, *, strip_proclitics: bool = True) -> list[tuple[str, int, int]]:
    tokens: list[tuple[str, int, int]] = []
    n = len(text)
    i = 0
    while i < n:
        ch = text[i]
        if ch.isspace():
            i += 1
            continue
        start = i
        i += 1
        if _is_word_char(ch):
            while i < n and _is_word_char(text[i]):
                i += 1
        key = fold_studio_token(text[start:i], strip_proclitics=strip_proclitics)
        if key:
            tokens.append((key, start, i))
    return tokens


def _lcs_tight_span(
    src_keys: list[str],
    ext_keys: list[str],
    threshold: float = 0.75,
    min_density: float = 1 / 3,
    max_ops: int = _MAX_LCS_OPS,
) -> tuple[int, int] | None:
    n, m = len(src_keys), len(ext_keys)
    if (
        n == 0
        or m == 0
        or m > 256
        or max_ops <= 0
        or not (0.0 < threshold <= 1.0)
        or not (0.0 < min_density <= 1.0)
        or n * m * m > max_ops
    ):
        return None
    dp = [[0 if k == 0 else -1 for k in range(m + 1)] for _ in range(m + 1)]
    best: dict[int, tuple[int, int]] = {}
    for i, sk in enumerate(src_keys):
        nxt = [[i + 1 if k == 0 else -1 for k in range(m + 1)] for _ in range(m + 1)]
        for j in range(1, m + 1):
            ek = ext_keys[j - 1]
            for k in range(1, j + 1):
                cand = max(dp[j][k], nxt[j - 1][k])
                if sk == ek and dp[j - 1][k - 1] > cand:
                    cand = dp[j - 1][k - 1]
                nxt[j][k] = cand
        dp = nxt
        for k in range(1, m + 1):
            start_idx = dp[m][k]
            if start_idx >= 0:
                span_len = i + 1 - start_idx
                prev = best.get(k)
                if prev is None or span_len < prev[1] - prev[0]:
                    best[k] = (start_idx, i + 1)
    needed = math.ceil(m * threshold)
    for k in range(m, needed - 1, -1):
        span = best.get(k)
        if span is not None and (k / (span[1] - span[0])) >= min_density:
            return span
    return None


def _require_nonneg_ms(val: Any, field: str) -> int:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        raise ValueError(f"{field} must be a finite number, got {val!r}")
    try:
        fval = float(val)
    except OverflowError as exc:
        raise ValueError(f"{field} out of float range: {val!r}") from exc
    if not math.isfinite(fval) or fval < 0:
        raise ValueError(f"{field} must be finite and non-negative, got {val!r}")
    return int(fval)


def _to_frame(ms: int, fps: int | float) -> int:
    try:
        val = ms * fps / 1000.0
        if not math.isfinite(val):
            raise ValueError(f"frame conversion overflow for ms={ms}, fps={fps}")
        return round(val)
    except OverflowError as exc:
        raise ValueError(f"frame conversion overflow for ms={ms}, fps={fps}") from exc


def _unclaimed_ranges(claimed: list[bool]) -> list[tuple[int, int]]:
    ranges: list[tuple[int, int]] = []
    n = len(claimed)
    i = 0
    while i < n:
        while i < n and claimed[i]:
            i += 1
        start = i
        while i < n and not claimed[i]:
            i += 1
        if i > start:
            ranges.append((start, i))
    return ranges


def ground_transcript_beats_to_frames(
    whisper_words: list[dict[str, Any]],
    extractions: list[dict[str, Any]],
    *,
    fps: int = 30,
    fetch_urls: bool = False,
) -> dict[str, Any]:
    if fetch_urls:
        raise ValueError("fetch_urls=True is disabled fail-closed in ChaosCut offline pipelines")
    if isinstance(fps, bool) or not isinstance(fps, (int, float)):
        raise ValueError("fps must be finite and positive")
    try:
        fps_f = float(fps)
    except OverflowError as exc:
        raise ValueError("fps out of float range") from exc
    if not math.isfinite(fps_f) or fps_f <= 0:
        raise ValueError("fps must be finite and positive")

    parts: list[str] = []
    word_spans: list[tuple[int, int, int, int]] = []
    cursor = 0
    for w in whisper_words:
        start_ms = _require_nonneg_ms(w["start_ms"], "start_ms")
        end_ms = _require_nonneg_ms(w["end_ms"], "end_ms")
        if end_ms < start_ms:
            raise ValueError(f"end_ms ({end_ms}) < start_ms ({start_ms})")
        raw_w = str(w.get("word") or "").strip()
        if not raw_w:
            continue
        if parts:
            parts.append(" ")
            cursor += 1
        start_c = cursor
        parts.append(raw_w)
        cursor += len(raw_w)
        word_spans.append((start_c, cursor, start_ms, end_ms))
    transcript = "".join(parts)
    src_toks = _tokenize_transcript(transcript)
    src_keys = [t[0] for t in src_toks]

    valid_exts: list[tuple[dict[str, Any], list[str]]] = []
    for item in extractions:
        txt = str(item.get("text") or "")
        if not txt.strip():
            continue
        ek = [t[0] for t in _tokenize_transcript(txt)]
        if ek:
            valid_exts.append((item, ek))

    ends, weights, nodes = [0], [0], [None]
    for idx, (_item, ek) in enumerate(valid_exts):
        m = len(ek)
        cands = []
        for i in range(len(src_keys) - m + 1):
            if src_keys[i : i + m] == ek:
                pos = bisect.bisect_right(ends, i) - 1
                cands.append((i + m, weights[pos] + m, (idx, i, i + m, nodes[pos])))
        for end_i, weight, node in cands:
            pos = bisect.bisect_right(ends, end_i) - 1
            if weight > weights[pos]:
                ins = bisect.bisect_left(ends, end_i)
                if ins < len(ends) and ends[ins] == end_i:
                    ends[ins], weights[ins], nodes[ins] = end_i, weight, node
                else:
                    ends.insert(ins, end_i)
                    weights.insert(ins, weight)
                    nodes.insert(ins, node)
                while ins + 1 < len(ends) and weights[ins + 1] <= weight:
                    del ends[ins + 1]
                    del weights[ins + 1]
                    del nodes[ins + 1]

    exact_map: dict[int, tuple[int, int]] = {}
    cur = nodes[-1]
    while cur is not None:
        exact_map[cur[0]] = (cur[1], cur[2])
        cur = cur[3]

    claimed = [False] * len(src_keys)
    for s0, e0 in exact_map.values():
        for pos_i in range(s0, e0):
            claimed[pos_i] = True

    remaining_lcs_ops = _MAX_LCS_OPS
    grounded: list[dict[str, Any]] = []
    quarantined: list[dict[str, Any]] = []
    seen_q: set[tuple[str, str]] = set()

    for idx, (item, ek) in enumerate(valid_exts):
        cls = str(item.get("class") or "broll_beat")
        attrs = dict(item.get("attributes") or {})
        status: str | None = None
        tok_span = exact_map.get(idx)
        if tok_span is not None:
            status = "match_exact"
        else:
            m = len(ek)
            # Check unclaimed exact substrings first so out-of-order hits are not mislabeled match_fuzzy.
            for seg_s, seg_e in _unclaimed_ranges(claimed):
                if seg_e - seg_s >= m:
                    hit = next(
                        (i for i in range(seg_s, seg_e - m + 1) if src_keys[i : i + m] == ek),
                        -1,
                    )
                    if hit >= 0:
                        tok_span = (hit, hit + m)
                        status = "match_exact"
                        break
            if tok_span is None:
                for seg_s, seg_e in _unclaimed_ranges(claimed):
                    est = (seg_e - seg_s) * m * m
                    if remaining_lcs_ops <= 0 or est > remaining_lcs_ops:
                        continue
                    remaining_lcs_ops -= est
                    sub_hit = _lcs_tight_span(src_keys[seg_s:seg_e], ek, max_ops=est)
                    if sub_hit is not None:
                        tok_span = (seg_s + sub_hit[0], seg_s + sub_hit[1])
                        status = "match_fuzzy"
                        break
            if tok_span is not None:
                for pos_i in range(tok_span[0], tok_span[1]):
                    claimed[pos_i] = True
        if tok_span is None or status is None:
            q_key = (cls, " ".join(ek))
            if q_key not in seen_q:
                seen_q.add(q_key)
                quarantined.append({"class": cls, "text": item["text"], "char_interval": None, "status": None})
            continue
        c_start = src_toks[tok_span[0]][1]
        c_end = src_toks[tok_span[1] - 1][2]
        overlapping = [ws for ws in word_spans if ws[1] > c_start and ws[0] < c_end]
        start_ms = min(ws[2] for ws in overlapping) if overlapping else 0
        end_ms = max(ws[3] for ws in overlapping) if overlapping else start_ms
        grounded.append(
            {
                "id": f"span-{len(grounded) + 1}",
                "class": cls,
                "text": transcript[c_start:c_end],
                "char_interval": [c_start, c_end],
                "start_ms": start_ms,
                "end_ms": end_ms,
                "start_frame": _to_frame(start_ms, fps_f),
                "end_frame": _to_frame(end_ms, fps_f),
                "status": status,
                "attributes": attrs,
            }
        )
    return {"transcript": transcript, "grounded": grounded, "quarantined": quarantined}


def _safe_json_for_script(obj: Any) -> str:
    raw = json.dumps(obj, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    bs = chr(92)
    return (
        raw.replace("<", bs + "u003c")
        .replace(">", bs + "u003e")
        .replace("&", bs + "u0026")
        .replace("\u2028", bs + "u2028")
        .replace("\u2029", bs + "u2029")
    )


def _valid_char_interval(sp: dict[str, Any]) -> tuple[int, int] | None:
    iv = sp.get("char_interval")
    if not isinstance(iv, (list, tuple)) or len(iv) != 2:
        return None
    s0, e0 = iv
    if not (isinstance(s0, int) and not isinstance(s0, bool) and isinstance(e0, int) and not isinstance(e0, bool)):
        return None
    return (s0, e0)


def render_caliber_hitl_visualizer(
    transcript: str,
    grounded_spans: list[dict[str, Any]],
    *,
    output_name: str = "grounded_review.html",
    editable: bool = True,
) -> dict[str, Any]:
    safe_file = sanitize_output_filename(output_name)
    valid_spans: list[tuple[int, int, dict[str, Any]]] = []
    for sp in grounded_spans:
        iv = _valid_char_interval(sp)
        if iv is not None:
            valid_spans.append((iv[0], iv[1], sp))
    valid_spans.sort(key=lambda item: (item[0], item[1]))

    fragments: list[str] = []
    rendered_spans: list[dict[str, Any]] = []
    cursor = 0
    for s0, e0, sp in valid_spans:
        if s0 < cursor or e0 <= s0 or e0 > len(transcript):
            continue
        if s0 > cursor:
            fragments.append(html.escape(transcript[cursor:s0]))
        esc_txt = html.escape(transcript[s0:e0])
        esc_cls = html.escape(str(sp["class"]))
        esc_id = html.escape(str(sp.get("id") or f"s-{s0}-{e0}"))
        fragments.append(
            f'<mark class="cal-span" data-span-id="{esc_id}" data-class="{esc_cls}">'
            f'<bdi dir="auto">{esc_txt}</bdi><sup class="cal-pill"><bdi dir="auto">{esc_cls}</bdi></sup></mark>'
        )
        rendered_spans.append(sp)
        cursor = e0
    if cursor < len(transcript):
        fragments.append(html.escape(transcript[cursor:]))

    # Serialize only rendered spans so DOM and exportCorrectedJsonl() never diverge.
    payload_js = _safe_json_for_script({"transcript": transcript, "spans": rendered_spans, "editable": bool(editable)})
    controls_html = (
        '<div id="hitl-toolbar"><button type="button" id="btn-export-jsonl">Export Corrected JSONL</button></div>'
        if editable
        else ""
    )
    inline_js = """
const STATE = JSON.parse(document.getElementById("lgx-state").textContent);
const BLOCKED_KEYS = new Set(["__proto__", "constructor", "prototype"]);
function isPlainObject(v) {
  return Boolean(v) && typeof v === "object" && !Array.isArray(v) && Object.getPrototypeOf(v) === Object.prototype;
}
function syncMarkDom(spanId, spanObj) {
  if (typeof document === "undefined" || !document.querySelectorAll) return;
  const marks = document.querySelectorAll("mark.cal-span");
  for (const el of marks) {
    if (el.getAttribute && el.getAttribute("data-span-id") === spanId) {
      if (spanObj.deleted) {
        el.hidden = true;
      } else {
        el.setAttribute("data-class", spanObj.class);
        const pill = el.querySelector && el.querySelector(".cal-pill bdi");
        if (pill) pill.textContent = spanObj.class;
      }
      break;
    }
  }
}
window.applyHitlPatch = function(spanId, action, patch) {
  if (!STATE.editable) return false;
  const idx = STATE.spans.findIndex(s => s.id === spanId);
  if (idx < 0) return false;
  if (action === "delete") {
    STATE.spans[idx].deleted = true;
    syncMarkDom(spanId, STATE.spans[idx]);
    return true;
  }
  if (action === "reclassify" && patch && typeof patch.className === "string" && patch.className.length > 0) {
    STATE.spans[idx].class = patch.className;
    syncMarkDom(spanId, STATE.spans[idx]);
    return true;
  }
  if (action === "attributes" && patch && isPlainObject(patch.attributes)) {
    const clean = Object.create(null);
    const prev = isPlainObject(STATE.spans[idx].attributes) ? STATE.spans[idx].attributes : {};
    for (const [k, v] of Object.entries(prev)) {
      if (!BLOCKED_KEYS.has(k)) clean[k] = v;
    }
    for (const [k, v] of Object.entries(patch.attributes)) {
      if (!BLOCKED_KEYS.has(k)) clean[k] = v;
    }
    STATE.spans[idx].attributes = Object.assign({}, clean);
    return true;
  }
  return false;
};
window.exportCorrectedJsonl = function() {
  const lines = STATE.spans.filter(s => !s.deleted).map(s => JSON.stringify(s));
  return lines.length ? lines.join("\\n") + "\\n" : "";
};
if (typeof document !== "undefined" && document.getElementById) {
  const exportBtn = document.getElementById("btn-export-jsonl");
  if (exportBtn && exportBtn.addEventListener) {
    exportBtn.addEventListener("click", function() {
      const blob = new Blob([window.exportCorrectedJsonl()], {type: "application/x-ndjson"});
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = "corrected_spans.jsonl";
      a.click();
      URL.revokeObjectURL(url);
    });
  }
}
"""
    js_sha256 = base64.b64encode(hashlib.sha256(inline_js.encode("utf-8")).digest()).decode("ascii")
    html_doc = (
        "<!doctype html>\n"
        '<html lang="en">\n'
        "<head>\n"
        '<meta charset="utf-8">\n'
        f'<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; base-uri \'none\'; form-action \'none\'; style-src \'unsafe-inline\'; script-src \'sha256-{js_sha256}\'">\n'
        "<title>ChaosCut Caliber v2.0 Grounded Span HITL Audit</title>\n"
        "<style>\n"
        ":root { --bg:#0F172A; --panel:#162033; --deep:#00335C; --garnet:#C4162A; --ink:#F8FAFC; }\n"
        "body { background:var(--bg); color:var(--ink); font-family:system-ui,sans-serif; margin:24px; line-height:1.75; }\n"
        ".viewer { background:var(--panel); border:1px solid #526378; border-radius:10px; padding:20px; }\n"
        ".cal-span { background:var(--deep); color:var(--ink); padding:2px 6px; border-radius:4px; border-bottom:2px solid var(--garnet); }\n"
        ".cal-pill { font-size:11px; margin-inline-start:4px; color:#E2E8F0; }\n"
        "button { background:var(--garnet); color:#FFFFFF; border:0; border-radius:6px; padding:8px 14px; cursor:pointer; }\n"
        "</style>\n"
        "</head>\n"
        "<body>\n"
        f"{controls_html}\n"
        f'<div class="viewer" dir="auto">{"".join(fragments)}</div>\n'
        f'<script id="lgx-state" type="application/json">{payload_js}</script>\n'
        f"<script>{inline_js}</script>\n"
        "</body>\n"
        "</html>\n"
    )
    if _FORBIDDEN_HEX.lower() in html_doc.lower():
        raise ValueError(f"Forbidden hex {_FORBIDDEN_HEX} detected in rendered HITL HTML")
    return {"file_name": safe_file, "html": html_doc}
