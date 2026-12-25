#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Generate a single-file offline HTML episode review page with safe-zone overlay & multi-mark prompt builder (#FFM-CUT-E1).

Reads safe_zones_1080x1920 / safe_zones_1920x1080 directly from shared/house-standards.json,
emits zero external network requests, enforces a strict offline CSP, supports mixed
Arabic/English RTL/LTR cues (dir="auto"), and requires --overwrite to replace an existing
review/index.html snapshot.
"""
from __future__ import annotations

import argparse
import html
import json
import math
import os
import posixpath
import re
import sys
import tempfile
import urllib.parse
from pathlib import Path
from typing import Any, Sequence

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))
import house_standards  # noqa: E402

MAX_JSON_BYTES = 16 * 1024 * 1024
_URI_SCHEME_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*:")
_CTRL_CHAR_RE = re.compile(r"[\x00-\x1f\x7f]")
_CSP_POLICY = (
    "default-src 'none'; img-src 'self'; media-src 'self'; "
    "style-src 'unsafe-inline'; script-src 'unsafe-inline'; "
    "base-uri 'none'; form-action 'none'"
)


def _fmt_ts(sec: float) -> str:
    val = float(sec)
    if not math.isfinite(val):
        raise ValueError(f"Timestamp must be finite, got {sec!r}")
    val = max(0.0, val)
    mins = int(val // 60)
    rem = val - mins * 60
    return f"{mins:02d}:{rem:05.2f}"


def _finite_float_or_default(raw: Any, default: float) -> float:
    if raw is None or isinstance(raw, bool):
        return float(default)
    try:
        val = float(raw)
    except (TypeError, ValueError):
        return float(default)
    return val if math.isfinite(val) else float(default)


def _sanitize_local_rel_url(raw: str | None, *, max_up_levels: int = 1) -> str | None:
    """Validate that a media/image src is a safe local relative path across raw, decoded, and normalized forms."""
    if raw is None:
        return None
    raw_str = str(raw)
    if _CTRL_CHAR_RE.search(raw_str):
        raise ValueError(f"Unsafe control character in local URL: {raw!r}")
    s = raw_str.strip()
    if not s:
        return None

    decoded = s
    for _ in range(2):
        nxt = urllib.parse.unquote(decoded)
        if nxt == decoded:
            break
        decoded = nxt

    forms = (s, decoded, posixpath.normpath(s), posixpath.normpath(decoded))
    for form in forms:
        if not form or form in (".", ".."):
            raise ValueError(f"Unsafe bare relative path rejected: {raw!r}")
        if _CTRL_CHAR_RE.search(form):
            raise ValueError(f"Unsafe control character in local URL: {raw!r}")
        if "\\" in form or form.startswith("/") or form.startswith("//") or _URI_SCHEME_RE.match(form):
            raise ValueError(f"Unsafe non-local URL rejected: {raw!r}")
        parts = [p for p in form.split("/") if p and p != "."]
        if not parts:
            raise ValueError(f"Unsafe empty relative path rejected: {raw!r}")
        if ":" in parts[0]:
            raise ValueError(f"Unsafe scheme/colon in first path segment rejected: {raw!r}")
        up = 0
        for p in parts:
            if p == "..":
                up += 1
            else:
                break
        if up > max_up_levels or ".." in parts[up:] or up == len(parts):
            raise ValueError(f"Path traversal rejected in local URL: {raw!r}")
    return posixpath.normpath(s)


def _read_json_optional(path: Path | None) -> dict[str, Any]:
    if path is None or not path.is_file():
        return {}
    size = path.stat().st_size
    if size > MAX_JSON_BYTES:
        raise ValueError(f"JSON file exceeds {MAX_JSON_BYTES} byte cap: {path} ({size} bytes)")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"Expected JSON object in {path}")
    return data


def load_safe_zones(orientation: str = "9:16") -> dict[str, int]:
    """Load safe-zone margins directly from shared/house-standards.json."""
    if orientation == "16:9":
        z = house_standards.get("safe_zones_1920x1080")
        return {
            "width": 1920,
            "height": 1080,
            "top": int(z["top"]),
            "bottom": int(z["bottom"]),
            "left": int(z["left"]),
            "right": int(z["right"]),
        }
    z = house_standards.get("safe_zones_1080x1920")
    return {
        "width": 1080,
        "height": 1920,
        "top": int(z["top"]),
        "bottom": int(z["bottom"]),
        "left": int(z["left"]),
        "right": int(z["right"]),
    }


def build_review_html(
    *,
    episode_slug: str,
    video_rel: str,
    plan: dict[str, Any],
    master_stamp: dict[str, Any] | None = None,
    waveform_rel: str | None = None,
    orientation: str = "9:16",
) -> str:
    """Build a self-contained offline HTML review page with zero external URLs and strict CSP."""
    safe_video = _sanitize_local_rel_url(video_rel)
    if not safe_video:
        raise ValueError(f"Invalid video_rel: {video_rel!r}")
    safe_wave = _sanitize_local_rel_url(waveform_rel) if waveform_rel is not None else None

    zones = load_safe_zones(orientation)
    w, h = zones["width"], zones["height"]
    top_pct = round(zones["top"] / h * 100.0, 3)
    bottom_pct = round(zones["bottom"] / h * 100.0, 3)
    left_pct = round(zones["left"] / w * 100.0, 3)
    right_pct = round(zones["right"] / w * 100.0, 3)

    master = master_stamp or {}
    measured = master.get("measured") or master.get("loudness") or {}
    if not isinstance(measured, dict):
        measured = {}
    lufs_num = _finite_float_or_default(
        measured.get("integrated_lufs"), float(house_standards.get("loudness.integrated_lufs"))
    )
    tp_num = _finite_float_or_default(
        measured.get("true_peak_dbtp"), float(house_standards.get("loudness.true_peak_max_dbtp"))
    )
    lufs_esc = html.escape(f"{lufs_num:g}", quote=True)
    tp_esc = html.escape(f"{tp_num:g}", quote=True)

    clips = list(plan.get("clips") or plan.get("beats") or [])
    captions = list(plan.get("captions") or plan.get("cues") or [])

    clip_rows: list[str] = []
    for idx, c in enumerate(clips, start=1):
        cid = str(c.get("id") or f"C{idx}")
        start_s = _finite_float_or_default(c.get("start_s", c.get("start", 0.0)), 0.0)
        end_s = _finite_float_or_default(c.get("end_s", c.get("end", start_s)), start_s)
        label = html.escape(str(c.get("label") or c.get("title") or cid), quote=True)
        raw_thumb = c.get("thumb") or c.get("still")
        safe_thumb: str | None = None
        if raw_thumb:
            try:
                safe_thumb = _sanitize_local_rel_url(str(raw_thumb))
            except ValueError:
                safe_thumb = None
        thumb_html = (
            f'<img class="thumb" src="{html.escape(safe_thumb, quote=True)}" alt="{html.escape(cid, quote=True)}">'
            if safe_thumb
            else '<div class="thumb placeholder">STILL</div>'
        )
        ts_range = f"{_fmt_ts(start_s)}–{_fmt_ts(end_s)}"
        clip_rows.append(
            f'<button class="mark-btn clip-card" type="button" '
            f'data-mark="{html.escape(cid, quote=True)}" data-range="{ts_range}" data-lang="CLIP" '
            f'data-seek="{start_s:.3f}">'
            f"{thumb_html}"
            f'<span class="tag">{html.escape(cid, quote=True)}</span>'
            f'<span class="ts">{ts_range}</span>'
            f'<span class="lbl" dir="auto">{label}</span>'
            f"</button>"
        )

    cap_rows: list[str] = []
    for idx, t in enumerate(captions, start=1):
        tid = str(t.get("id") or f"T{idx}")
        start_s = _finite_float_or_default(t.get("start_s", t.get("start", 0.0)), 0.0)
        end_s = _finite_float_or_default(t.get("end_s", t.get("end", start_s)), start_s)
        lang = html.escape(str(t.get("lang") or "AR/EN"), quote=True)
        text = html.escape(str(t.get("text") or ""), quote=True)
        ts_range = f"{_fmt_ts(start_s)}–{_fmt_ts(end_s)}"
        cap_rows.append(
            f'<button class="mark-btn cap-row" type="button" '
            f'data-mark="{html.escape(tid, quote=True)}" data-range="{ts_range}" data-lang="{lang}" '
            f'data-seek="{start_s:.3f}">'
            f'<span class="tag">{html.escape(tid, quote=True)}</span>'
            f'<span class="ts">{ts_range}</span>'
            f'<span class="cap-text" dir="auto">{text}</span>'
            f"</button>"
        )

    wave_html = (
        f'<div class="wave-wrap"><img class="wave" src="{html.escape(safe_wave, quote=True)}" alt="waveform"></div>'
        if safe_wave
        else ""
    )

    safe_meta = html.escape(
        f"safe_zones({w}x{h}): top={zones['top']}px bottom={zones['bottom']}px "
        f"left={zones['left']}px right={zones['right']}px",
        quote=True,
    )
    aspect_css = "9 / 16" if orientation != "16:9" else "16 / 9"
    slug_esc = html.escape(episode_slug, quote=True)
    video_esc = html.escape(safe_video, quote=True)

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="{_CSP_POLICY}">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>ChaosCut Review — {slug_esc}</title>
<style>
  :root {{ --bg: #0f1115; --panel: #171a21; --fg: #e6e9ef; --muted: #9aa3b2; --accent: #f59e0b; }}
  * {{ box-sizing: border-box; }}
  body {{ margin: 0; font-family: system-ui, -apple-system, sans-serif; background: var(--bg); color: var(--fg); }}
  header {{ display: flex; flex-wrap: wrap; gap: 12px; align-items: center; padding: 12px 16px; background: var(--panel); border-bottom: 1px solid #262b36; }}
  .pill {{ font-size: 12px; padding: 4px 8px; border-radius: 6px; background: #222733; color: var(--fg); }}
  main {{ display: grid; grid-template-columns: minmax(280px, 380px) 1fr; gap: 16px; padding: 16px; }}
  .viewport {{ position: relative; width: 100%; aspect-ratio: {aspect_css}; background: #000; border-radius: 10px; overflow: hidden; }}
  video {{ width: 100%; height: 100%; display: block; object-fit: contain; }}
  .safe-mask {{ position: absolute; inset: 0; pointer-events: none; }}
  .safe-mask.hidden {{ display: none; }}
  .sz {{ position: absolute; background: rgba(239, 68, 68, 0.28); border: 1px dashed rgba(248, 113, 113, 0.8); }}
  .sz-top {{ top: 0; left: 0; right: 0; height: {top_pct}%; }}
  .sz-bottom {{ bottom: 0; left: 0; right: 0; height: {bottom_pct}%; }}
  .sz-left {{ top: {top_pct}%; bottom: {bottom_pct}%; left: 0; width: {left_pct}%; }}
  .sz-right {{ top: {top_pct}%; bottom: {bottom_pct}%; right: 0; width: {right_pct}%; }}
  .wave-wrap {{ margin-top: 10px; background: var(--panel); padding: 8px; border-radius: 8px; }}
  .wave {{ width: 100%; height: 64px; object-fit: fill; display: block; }}
  .strip {{ display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 12px; }}
  .mark-btn {{ background: var(--panel); color: var(--fg); border: 1px solid #2c3342; border-radius: 8px; padding: 8px; cursor: pointer; text-align: start; }}
  .mark-btn:hover {{ border-color: var(--accent); }}
  .clip-card {{ width: 140px; display: flex; flex-direction: column; gap: 4px; }}
  .thumb {{ width: 100%; height: 72px; object-fit: cover; border-radius: 4px; background: #222733; }}
  .placeholder {{ display: grid; place-items: center; font-size: 11px; color: var(--muted); }}
  .cap-list {{ display: flex; flex-direction: column; gap: 6px; max-height: 280px; overflow-y: auto; }}
  .cap-row {{ display: flex; gap: 10px; align-items: baseline; width: 100%; }}
  .tag {{ font-weight: 700; color: var(--accent); min-width: 34px; }}
  .ts {{ font-family: ui-monospace, monospace; font-size: 12px; color: var(--muted); }}
  .cap-text {{ flex: 1; font-size: 14px; }}
  .composer {{ margin-top: 14px; background: var(--panel); padding: 12px; border-radius: 8px; }}
  textarea {{ width: 100%; min-height: 110px; background: #0d1016; color: var(--fg); border: 1px solid #2c3342; border-radius: 6px; padding: 8px; font-family: ui-monospace, monospace; }}
</style>
</head>
<body>
<header>
  <strong>{slug_esc}</strong>
  <span class="pill" data-loudness-lufs="{lufs_esc}">Loudness: {lufs_esc} LUFS</span>
  <span class="pill" data-loudness-tp="{tp_esc}">True Peak: {tp_esc} dBTP</span>
  <span class="pill" data-safe-zones="{safe_meta}">{safe_meta}</span>
  <label class="pill"><input id="toggle-safe" type="checkbox" checked> Safe-zone overlay</label>
</header>
<main>
  <section>
    <div class="viewport" data-orientation="{html.escape(orientation, quote=True)}">
      <video id="player" controls preload="metadata" src="{video_esc}"></video>
      <div id="safe-mask" class="safe-mask"
           data-top="{zones['top']}" data-bottom="{zones['bottom']}"
           data-left="{zones['left']}" data-right="{zones['right']}">
        <div class="sz sz-top"></div>
        <div class="sz sz-bottom"></div>
        <div class="sz sz-left"></div>
        <div class="sz sz-right"></div>
      </div>
    </div>
    {wave_html}
  </section>
  <section>
    <h3>Beats (C1..Cn)</h3>
    <div class="strip">{''.join(clip_rows)}</div>
    <h3>Captions (T1..Tn)</h3>
    <div class="cap-list">{''.join(cap_rows)}</div>
    <div class="composer">
      <h3>Multi-Mark Agent Prompt</h3>
      <textarea id="prompt-box" dir="auto" placeholder="Click any C# or T# row to append a mark..."></textarea>
      <div style="margin-top:8px;display:flex;gap:8px;">
        <button id="copy-btn" class="mark-btn" type="button">Copy Prompt</button>
        <button id="clear-btn" class="mark-btn" type="button">Clear</button>
      </div>
    </div>
  </section>
</main>
<script>
(function() {{
  const player = document.getElementById("player");
  const mask = document.getElementById("safe-mask");
  const toggle = document.getElementById("toggle-safe");
  const box = document.getElementById("prompt-box");
  toggle.addEventListener("change", () => mask.classList.toggle("hidden", !toggle.checked));
  document.querySelectorAll(".mark-btn[data-mark]").forEach((btn) => {{
    btn.addEventListener("click", () => {{
      const t = parseFloat(btn.dataset.seek || "0");
      if (!Number.isNaN(t)) player.currentTime = t;
      const line = `[${{btn.dataset.mark}} ${{btn.dataset.range}} ${{btn.dataset.lang}}] `;
      box.value = box.value ? `${{box.value}}\\n${{line}}` : line;
      box.focus();
    }});
  }});
  document.getElementById("copy-btn").addEventListener("click", () => {{
    if (navigator.clipboard) navigator.clipboard.writeText(box.value);
  }});
  document.getElementById("clear-btn").addEventListener("click", () => {{ box.value = ""; }});
}})();
</script>
</body>
</html>
"""


def write_review_page(
    episode_dir: str | Path,
    *,
    video_path: str | Path,
    plan_path: str | Path | None = None,
    master_stamp_path: str | Path | None = None,
    waveform_path: str | Path | None = None,
    out_path: str | Path | None = None,
    orientation: str = "9:16",
    overwrite: bool = False,
) -> Path:
    """Atomically write episodes/<slug>/review/index.html, refusing symlinks/escapes and clobbering without overwrite=True."""
    ep = Path(episode_dir).resolve()
    raw_dest = Path(out_path) if out_path else (ep / "review" / "index.html")
    if raw_dest.is_symlink():
        raise ValueError(f"Refused symlink output destination: {raw_dest}")
    if (raw_dest.exists() or raw_dest.is_symlink()) and not overwrite:
        raise FileExistsError(f"Review snapshot already exists (pass --overwrite to replace): {raw_dest}")
    raw_parent_abs = Path(os.path.abspath(raw_dest.parent))
    dest_parent = raw_dest.parent.resolve()
    if (out_path is None or raw_parent_abs.is_relative_to(ep) or raw_dest.parent.is_symlink()) and not dest_parent.is_relative_to(ep):
        raise ValueError(f"Review directory escapes episode root: {raw_dest.parent} -> {dest_parent}")
    dest = dest_parent / raw_dest.name

    plan = _read_json_optional(Path(plan_path) if plan_path else ep / "plan.json")
    master = _read_json_optional(Path(master_stamp_path) if master_stamp_path else ep / "stages" / "master.done.json")

    def _rel_to_dest(p: str | Path | None) -> str | None:
        if p is None:
            return None
        pp = Path(p).resolve()
        try:
            return pp.relative_to(dest.parent).as_posix()
        except ValueError:
            if dest.parent.is_relative_to(ep) and pp.is_relative_to(ep):
                depth = len(dest.parent.relative_to(ep).parts)
                return Path(*([".."] * depth), pp.relative_to(ep).as_posix()).as_posix()
            return pp.name

    video_rel = _rel_to_dest(video_path) or Path(video_path).name
    wave_rel = _rel_to_dest(waveform_path) if waveform_path else None

    doc = build_review_html(
        episode_slug=ep.name,
        video_rel=video_rel,
        plan=plan,
        master_stamp=master,
        waveform_rel=wave_rel,
        orientation=orientation,
    )
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{dest.name}.", suffix=".tmp", dir=str(dest.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(doc)
        os.replace(tmp_name, dest)
    except BaseException:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise
    return dest


def _build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="Generate single-file offline HTML episode review page.")
    ap.add_argument("--episode", type=Path, required=True, help="Episode directory")
    ap.add_argument("--video", type=Path, required=True, help="Rendered local .mp4 path")
    ap.add_argument("--plan", type=Path, default=None, help="Episode plan.json path")
    ap.add_argument("--master-stamp", type=Path, default=None, help="stages/master.done.json path")
    ap.add_argument("--waveform", type=Path, default=None, help="Optional static waveform PNG path")
    ap.add_argument("--out", type=Path, default=None, help="Output HTML path (default: <episode>/review/index.html)")
    ap.add_argument("--orientation", choices=("9:16", "16:9"), default="9:16")
    ap.add_argument("--overwrite", action="store_true", help="Required to replace an existing review snapshot")
    return ap


def main(argv: Sequence[str] | None = None) -> int:
    ap = _build_parser()
    ns = ap.parse_args(list(argv) if argv is not None else None)
    dest = write_review_page(
        ns.episode,
        video_path=ns.video,
        plan_path=ns.plan,
        master_stamp_path=ns.master_stamp,
        waveform_path=ns.waveform,
        out_path=ns.out,
        orientation=ns.orientation,
        overwrite=ns.overwrite,
    )
    print(str(dest))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
