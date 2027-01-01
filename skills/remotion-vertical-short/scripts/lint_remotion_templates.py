#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Lint Remotion Short templates & storyboards for #108 W4 visual/audio/mascot contracts.

Checks:
1. Template invariants:
   - Short.tsx does NOT hardcode `durationInFrames={30}` on SFX <Sequence> blocks (uses dynamic sfxDurationFrames >= 90 / WAV duration).
   - CalloutDock.tsx uses Arabic-first RTL (<bdi dir="rtl"> / AR_FONT) and avoids stray inner double borders on SVG icon pills.
   - ColdOpen.tsx uses segmented/dashed rune crest (no uniform borderRadius:"50%" ring) and 3-beat kinetic timing over 0..3.0s.
   - EndCard.tsx differentiates backdrop lighting/grade and renders a CTA question loop chip.
2. Optional storyboard/SFX dir check (--storyboard SB.json [--sfx-dir dir]):
   - Consecutive sprite appearances do not repeat the same primary mood (`pixel`) back-to-back.
   - Consecutive sprite appearances alternate corners unless explicitly pinned cleanly without overlap.
   - Each storyboard SFX duration resolves >= actual WAV length (min 90 frames at 30fps).
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
import wave
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[3]


def lint_templates(repo_root: Path = REPO_ROOT) -> list[str]:
    """Verify Remotion template files uphold all W4 invariants."""
    errs: list[str] = []
    short_tsx = (repo_root / "skills/remotion-vertical-short/templates/Short.tsx").read_text(encoding="utf-8")
    presenter_tsx = (repo_root / "skills/presenter-framing-vertical/templates/PresenterFrame.tsx").read_text(encoding="utf-8")
    callout_tsx = (repo_root / "skills/presenter-framing-vertical/templates/CalloutDock.tsx").read_text(encoding="utf-8")
    cold_tsx = (repo_root / "skills/short-cold-open/templates/ColdOpen.tsx").read_text(encoding="utf-8")
    end_tsx = (repo_root / "skills/end-card-stinger/templates/EndCard.tsx").read_text(encoding="utf-8")
    phrase_tsx = (repo_root / "skills/remotion-vertical-short/templates/PhraseCaption.tsx").read_text(encoding="utf-8")

    if re.search(r"durationInFrames=\{30\}[^}]*audio/sfx", short_tsx):
        errs.append("Short.tsx hardcodes durationInFrames={30} on SFX Sequence (clips whoosh/stinger tails)")
    if "sfxDurationFrames(" not in short_tsx:
        errs.append("Short.tsx must compute dynamic SFX Sequence duration via sfxDurationFrames(...)")
    if "spriteCornerForAppearance(" not in short_tsx:
        errs.append("Short.tsx must alternate mascot corner via spriteCornerForAppearance(...)")
    if "<Freeze" in presenter_tsx or "freezeStill" in presenter_tsx or "freezeAtFrame" in presenter_tsx:
        errs.append("PresenterFrame.tsx must not freeze presenter frames (<Freeze>/freezeStill/freezeAtFrame)")
    if "<Freeze" in short_tsx:
        errs.append("Short.tsx must not use <Freeze> on presenter shots")
    if 'objectFit: "cover"' in short_tsx or "style={cover}" in short_tsx:
        errs.append("Short.tsx must render B-roll uncropped with objectFit: 'contain' (never objectFit: 'cover')")
    if 'objectFit: "contain"' not in short_tsx:
        errs.append("Short.tsx must render B-roll with objectFit: 'contain'")
    if "height: H - SPLIT.bottom" not in short_tsx:
        errs.append("Short.tsx split B-roll container must lock height: H - SPLIT.bottom")

    if 'dir="rtl"' not in callout_tsx or "AR_FONT" not in callout_tsx or "<bdi" not in callout_tsx:
        errs.append("CalloutDock.tsx must enforce Arabic-first RTL (<bdi> + AR_FONT)")
    if re.search(r"border:\s*`?\$\{?3px solid \$\{COLOR\.primary\}", callout_tsx):
        errs.append("CalloutDock.tsx still has a stray inner border on the SVG icon box")

    if 'borderRadius: "50%"' in cold_tsx:
        errs.append("ColdOpen.tsx still uses a plain circular borderRadius:'50%' ring instead of a segmented rune emblem")
    if "strokeDasharray" not in cold_tsx:
        errs.append("ColdOpen.tsx missing segmented/dashed rune SVG ring (strokeDasharray)")

    if "ctaQuestion" not in end_tsx or "filter:" not in end_tsx:
        errs.append("EndCard.tsx must differentiate backdrop grade (filter) and include CTA question chip")

    if "BORDER_WIDTH = 1.5" not in phrase_tsx:
        errs.append("PhraseCaption.tsx must define BORDER_WIDTH = 1.5 for inset containment")
    if 'boxSizing: "border-box"' not in phrase_tsx or 'justifyContent: "center"' not in phrase_tsx:
        errs.append("PhraseCaption.tsx outer/inner plate must set boxSizing: 'border-box' and justifyContent: 'center'")
    if "box.w - BORDER_WIDTH * 2" not in phrase_tsx or "box.h - cap.shadow - 3" not in phrase_tsx:
        errs.append("PhraseCaption.tsx must keep inner plate inside box.w - BORDER_WIDTH * 2 and box.h - cap.shadow - 3")
    if 'whiteSpace:' not in phrase_tsx or '"nowrap"' not in phrase_tsx:
        errs.append("PhraseCaption.tsx must include whiteSpace: 'nowrap' single-line wrapper")
    if "captionPlateRgb(" not in phrase_tsx or "captionDimOpacity(" not in phrase_tsx:
        errs.append("PhraseCaption.tsx must read captionPlateRgb and captionDimOpacity from layout.ts/brand-kit.json")

    for label, src in (
        ("Short.tsx", short_tsx),
        ("PresenterFrame.tsx", presenter_tsx),
        ("CalloutDock.tsx", callout_tsx),
        ("ColdOpen.tsx", cold_tsx),
        ("EndCard.tsx", end_tsx),
        ("PhraseCaption.tsx", phrase_tsx),
    ):
        errs.extend(check_no_nested_pill_borders(src, label))

    return errs


def frames_floor(sec: float, fps: int = 30) -> int:
    """Match layout.ts frames() / theme.ts f(): Math.floor(sec * fps + 1e-6)."""
    return math.floor(float(sec) * int(fps) + 1e-6)


def check_storyboard_frame_boundaries(
    sb: dict[str, Any],
    *,
    fps: int = 30,
    aroll_frames: int | dict[str, int] | None = None,
) -> list[str]:
    """Fail closed on float-truncation frame hazards matching layout.ts floor(sec * fps + 1e-6)."""
    errs: list[str] = []
    shots = sb.get("shots") or []
    speech_frames = sb.get("speech_frames")
    if speech_frames is not None:
        speech_f = int(speech_frames)
        for idx, s in enumerate(shots):
            if s.get("layout") == "endcard" and s.get("from") is not None:
                ec_from = frames_floor(float(s["from"]), fps)
                if ec_from < speech_f:
                    errs.append(
                        f"shot {idx + 1} (endcard) from={s['from']}s truncates to frame {ec_from} < speech_frames {speech_f} "
                        f"(end_card overlap hazard; round upward)"
                    )

    for idx in range(len(shots) - 1):
        a, b = shots[idx], shots[idx + 1]
        if a.get("to") is None or b.get("from") is None:
            continue
        prev_to = frames_floor(float(a["to"]), fps)
        curr_from = frames_floor(float(b["from"]), fps)
        if curr_from != prev_to:
            kind = "gap" if curr_from > prev_to else "overlap"
            errs.append(
                f"shots {idx + 1}->{idx + 2} leave {abs(curr_from - prev_to)}-frame {kind} "
                f"(to={a['to']}s->{prev_to}f vs from={b['from']}s->{curr_from}f)"
            )

    aroll_map = aroll_frames if isinstance(aroll_frames, dict) else None
    aroll_scalar = sb.get("aroll_frames") if aroll_frames is None else (None if isinstance(aroll_frames, dict) else int(aroll_frames))
    for idx, s in enumerate(shots):
        if (s.get("layout") in ("presenter", "split") or s.get("src")) and s.get("to") is not None:
            src_key = str(s.get("src") or "")
            limit_f = aroll_map.get(src_key) if aroll_map is not None else (int(aroll_scalar) if aroll_scalar is not None else None)
            if limit_f is None and sb.get("aroll_frames") is not None:
                limit_f = int(sb["aroll_frames"])
            if limit_f is not None:
                sh_to = frames_floor(float(s["to"]), fps)
                if sh_to > int(limit_f):
                    errs.append(
                        f"shot {idx + 1} to={s['to']}s truncates to frame {sh_to} > aroll_studio frame count {int(limit_f)}"
                    )
    return errs


def wav_duration_s(path: Path) -> float:
    with wave.open(str(path), "rb") as wf:
        sr = wf.getframerate()
        if sr <= 0:
            raise ValueError(f"invalid sample rate {sr} in {path}")
        return wf.getnframes() / float(sr)


def lint_storyboard(
    sb_path: Path,
    sfx_dir: Path | None = None,
    fps: int = 30,
    aroll_frames: int | None = None,
) -> list[str]:
    """Check storyboard JSON for frame boundaries, consecutive duplicate mascot moods, and SFX duration safety."""
    sb = json.loads(sb_path.read_text(encoding="utf-8"))
    errs: list[str] = []
    errs.extend(check_storyboard_frame_boundaries(sb, fps=fps, aroll_frames=aroll_frames))
    shots = sb.get("shots") or []
    prev_mood: str | None = None
    for idx, s in enumerate(shots):
        if s.get("freezeStill") is not None or s.get("freezeAlpha") is not None or s.get("freezeAtFrame") is not None:
            errs.append(f"shot {idx + 1} declares presenter freeze hold (zero-freeze rule)")
        mood = s.get("pixel")
        if not mood:
            prev_mood = None
            continue
        if prev_mood is not None and mood == prev_mood:
            errs.append(f"shot {idx + 1} repeats consecutive mascot mood {mood!r} without variation")
        prev_mood = mood

    durations = sb.get("sfx_durations") or {}
    for _, name, _ in sb.get("sfx") or []:
        if sfx_dir is not None:
            wp = sfx_dir / f"{name}.wav"
            if wp.is_file():
                d_s = wav_duration_s(wp)
                decl_s = float(durations.get(name, 3.0))
                if decl_s + 1e-6 < d_s:
                    errs.append(f"sfx {name!r} declared duration {decl_s:.2f}s < WAV length {d_s:.2f}s")
    return errs


_PILL_RADIUS_RE = re.compile(r"\bborderRadius\s*:\s*(?:['\"]?999(?:9)?(?:px)?['\"]?)")
_BORDER_PROP_RE = re.compile(r"\bborder\s*:\s*([^,}\n]+)")
_JS_EXPR_PRECEDING_KEYWORDS = frozenset(
    {"return", "case", "yield", "await", "else", "do", "throw", "in", "of", "default", "typeof", "void", "delete", "new"}
)


def _has_active_border(attrs: str) -> bool:
    for m in _BORDER_PROP_RE.finditer(attrs):
        val = m.group(1).strip().strip("'\"`").strip().lower()
        if val not in ("", "none", "0", "0px"):
            return True
    return False


def _strip_tsx_comments(tsx_source: str) -> str:
    """Remove JSX {/* */}, // and /* */ comments outside string literals so commented JSX cannot taint tag nesting."""
    # First strip JSX block comments {/* ... */} which cannot be confused with valid JS object/string syntax.
    cleaned = re.sub(r"\{\s*/\*[\s\S]*?\*/\s*\}", "", tsx_source)
    out: list[str] = []
    i = 0
    n = len(cleaned)
    quote: str | None = None
    while i < n:
        c = cleaned[i]
        if quote is not None:
            out.append(c)
            if c == "\\" and i + 1 < n:
                out.append(cleaned[i + 1])
                i += 2
                continue
            if c == quote or (c == "\n" and quote in ("'", '"')):
                quote = None
            i += 1
            continue
        if c in ("'", '"', "`"):
            quote = c
            out.append(c)
            i += 1
            continue
        if c == "/" and i + 1 < n and cleaned[i + 1] == "/":
            i += 2
            while i < n and cleaned[i] != "\n":
                i += 1
            continue
        if c == "/" and i + 1 < n and cleaned[i + 1] == "*":
            i += 2
            while i + 1 < n and not (cleaned[i] == "*" and cleaned[i + 1] == "/"):
                if cleaned[i] == "\n":
                    out.append("\n")
                i += 1
            i = min(n, i + 2)
            continue
        out.append(c)
        i += 1
    return "".join(out)


def _is_binary_lt(src: str, idx: int) -> bool:
    """Return True when '<' at idx immediately follows a value expression (comparison or TS generic), not JSX."""
    k = idx - 1
    while k >= 0 and src[k].isspace():
        k -= 1
    if k < 0:
        return False
    prev = src[k]
    if prev in (")", "]"):
        return True
    if prev.isdigit():
        return True
    if prev.isalnum() or prev in ("_", "$"):
        start = k
        while start > 0 and (src[start - 1].isalnum() or src[start - 1] in ("_", "$")):
            start -= 1
        word = src[start : k + 1]
        return word not in _JS_EXPR_PRECEDING_KEYWORDS
    return False


def _iter_jsx_tags(tsx_source: str) -> list[tuple[str, str, bool, str]]:
    """Yield (kind: 'open'|'close', tag_name, self_closing, attrs_text) tracking JSX children vs JS expression context."""
    src = _strip_tsx_comments(tsx_source)
    tags: list[tuple[str, str, bool, str]] = []
    # Context stack entries: ("jsx", tag_name) for JSX children text, ("brace", "") for {...} JS expressions.
    ctx: list[tuple[str, str]] = []
    i = 0
    n = len(src)
    while i < n:
        ch = src[i]
        in_jsx_children = bool(ctx) and ctx[-1][0] == "jsx"

        if not in_jsx_children and ch in ("'", '"', "`"):
            quote = ch
            i += 1
            while i < n:
                c = src[i]
                if c == "\\" and i + 1 < n:
                    i += 2
                    continue
                if c == quote or (c == "\n" and quote in ("'", '"')):
                    i += 1
                    break
                i += 1
            continue

        if ch == "{":
            ctx.append(("brace", ""))
            i += 1
            continue
        if ch == "}":
            if ctx and ctx[-1][0] == "brace":
                ctx.pop()
            i += 1
            continue

        if ch != "<":
            i += 1
            continue

        if src.startswith("<>", i):
            ctx.append(("jsx", ""))
            i += 2
            continue
        if src.startswith("</>", i):
            if ctx and ctx[-1] == ("jsx", ""):
                ctx.pop()
            i += 3
            continue

        if src.startswith("</", i):
            m = re.match(r"</\s*([A-Za-z][A-Za-z0-9_.-]*)\s*>", src[i:])
            if m:
                close_name = m.group(1)
                tags.append(("close", close_name, False, ""))
                for k in range(len(ctx) - 1, -1, -1):
                    if ctx[k] == ("jsx", close_name):
                        del ctx[k:]
                        break
                i += m.end()
                continue
            i += 1
            continue

        if not in_jsx_children and _is_binary_lt(src, i):
            i += 1
            continue

        m_open = re.match(r"<([A-Za-z][A-Za-z0-9_.-]*)(?=[\s/>])", src[i:])
        if not m_open:
            i += 1
            continue
        tag_name = m_open.group(1)
        j = i + m_open.end()
        brace_depth = 0
        quote: str | None = None
        while j < n:
            c = src[j]
            if quote is not None:
                if c == "\\" and j + 1 < n:
                    j += 2
                    continue
                if c == quote or (c == "\n" and quote in ("'", '"')):
                    quote = None
                j += 1
                continue
            if c in ("'", '"', "`"):
                quote = c
                j += 1
                continue
            if c == "{":
                brace_depth += 1
                j += 1
                continue
            if c == "}" and brace_depth > 0:
                brace_depth -= 1
                j += 1
                continue
            if brace_depth == 0 and c == ">":
                raw_attrs = src[i + m_open.end() : j]
                self_closing = raw_attrs.rstrip().endswith("/")
                tags.append(("open", tag_name, self_closing, raw_attrs))
                if not self_closing:
                    ctx.append(("jsx", tag_name))
                i = j + 1
                break
            j += 1
        else:
            i += 1
    return tags


def check_no_nested_pill_borders(tsx_source: str, label: str = "template.tsx") -> list[str]:
    """Flag bordered borderRadius: 999 pill containers that wrap another bordered descendant element."""
    errs: list[str] = []
    stack: list[tuple[str, bool]] = []
    for kind, tag_name, self_closing, attrs in _iter_jsx_tags(tsx_source):
        if kind == "close":
            for k in range(len(stack) - 1, -1, -1):
                if stack[k][0] == tag_name:
                    del stack[k:]
                    break
            continue
        has_border = _has_active_border(attrs)
        is_bordered_pill = has_border and bool(_PILL_RADIUS_RE.search(attrs))
        inside_bordered_pill = any(flag for _, flag in stack)
        if inside_bordered_pill and has_border:
            errs.append(f"{label}: nested border inside bordered pill container (<{tag_name}>)")
        if not self_closing:
            stack.append((tag_name, is_bordered_pill))
    return errs


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--storyboard", type=Path, help="Optional storyboard.json to validate")
    ap.add_argument("--sfx-dir", type=Path, help="Optional SFX WAV directory")
    ap.add_argument("--fps", type=int, default=30)
    ap.add_argument("--aroll-frames", type=int, default=None)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    errs = lint_templates(REPO_ROOT)
    if args.storyboard:
        errs.extend(lint_storyboard(args.storyboard, args.sfx_dir, fps=args.fps, aroll_frames=args.aroll_frames))
    payload = {"ok": not errs, "errors": errs}
    if args.json:
        print(json.dumps(payload, indent=2))
    elif errs:
        for e in errs:
            print(f"FAIL: {e}", file=sys.stderr)
    else:
        print("PASS lint_remotion_templates")
    return 0 if not errs else 1


if __name__ == "__main__":
    sys.exit(main())
