#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Cross-episode creative move & thumbnail legibility gate for ChaosCut ([AAL-CUT-E1]).

Pure-stdlib, CWE-798 clean (0 PII, 0 secrets, 0 LGPL dependencies).
Protects:
  - Locked Caliber v2.0 (`data-geometry="caliber-v1"`) marks
  - Symmetric (540, 960) vertical Short framing on 1080x1920 canvas
  - Locked `pixel-mohab-*` sprite pack identifiers
"""
from __future__ import annotations

import errno
import html
import importlib.util
import json
import math
import os
import re
import stat
import time
import unicodedata
import uuid
from pathlib import Path
from typing import Any

try:
    import fcntl
except ImportError:  # pragma: no cover - Windows fallback
    fcntl = None  # type: ignore[assignment]

try:
    import msvcrt
except ImportError:  # pragma: no cover - POSIX
    msvcrt = None  # type: ignore[assignment]

try:
    import xml_safe as _xml_safe
except ImportError:  # pragma: no cover - direct spec_from_file_location load
    _xml_spec = importlib.util.spec_from_file_location("xml_safe", Path(__file__).resolve().with_name("xml_safe.py"))
    assert _xml_spec is not None and _xml_spec.loader is not None
    _xml_safe = importlib.util.module_from_spec(_xml_spec)
    _xml_spec.loader.exec_module(_xml_safe)

EXIT_OK = 0
EXIT_FAIL = 1
EXIT_BRAND_PROTECTED = 2

SHORT_WIDTH = 1080
SHORT_HEIGHT = 1920
SHORT_CENTER = (540.0, 960.0)
THUMB_WIDTH = 168
THUMB_HEIGHT = 94
MAX_LEDGER_BYTES = 4 * 1024 * 1024
MAX_SVG_BYTES = 2 * 1024 * 1024
MAX_ID_CHARS = 128
MAX_HOOK_CHARS = 2048
MAX_TITLE_CHARS = 512

_AR_DIACRITICS_RE = re.compile(r"[\u064B-\u065F\u0670\u0640]")
_ZERO_WIDTH_RE = re.compile(r"[\u034f\u061c\u180e\u200b-\u200f\u202a-\u202e\u2060-\u2069\ufeff\u00ad\ufe00-\ufe0f]")
_AR_FOLD_TABLE = str.maketrans({
    "أ": "ا", "إ": "ا", "آ": "ا", "ٱ": "ا",
    "ة": "ه", "ى": "ي", "ؤ": "و", "ئ": "ي",
})
_TOKEN_RE = re.compile(r"[A-Za-z0-9\u0600-\u06FF]+")
_STRICT_NUM_RE = re.compile(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?")
_STYLE_FONT_SIZE_RE = re.compile(r"(?:^|;)\s*font-size\s*:\s*([^;]+)", re.IGNORECASE)
_TRANSLATE_RE = re.compile(r"translate\(\s*([^,\s)]+)(?:[\s,]+([^)\s]+))?\s*\)", re.IGNORECASE)

LOCKED_TOKENS = (
    'data-geometry="caliber-v1"',
    "data-geometry='caliber-v1'",
    "caliber-v1",
    "pixel-mohab-",
)


def _has_symlink_ancestor(path: Path) -> bool:
    """Check unresolved path and every parent directory for symlinks."""
    cur = path if path.is_absolute() else (Path.cwd() / path)
    if cur.is_symlink():
        return True
    return any(anc.is_symlink() for anc in cur.parents)


def _lock_fd(fd: int) -> None:
    if fcntl is not None:
        fcntl.flock(fd, fcntl.LOCK_EX)
    elif msvcrt is not None:
        last_exc: OSError | None = None
        for attempt in range(20):
            try:
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                return
            except OSError as exc:
                last_exc = exc
                time.sleep(min(0.05 * (attempt + 1), 0.25))
        if last_exc is not None:
            raise last_exc


def _unlock_fd(fd: int) -> None:
    if fcntl is not None:
        fcntl.flock(fd, fcntl.LOCK_UN)
    elif msvcrt is not None:
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)


def _fsync_dir(dir_path: Path) -> None:
    if os.name != "posix":
        return
    try:
        dfd = os.open(str(dir_path), os.O_RDONLY)
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)
    except OSError:
        pass


def _open_secure_file(path: Path, *, write: bool) -> int:
    if _has_symlink_ancestor(path.parent):
        raise PermissionError(f"Refusing symlink ledger directory: {path.parent}")
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink():
        raise PermissionError(f"Refusing symlink ledger path: {path}")
    flags = (os.O_RDWR | os.O_CREAT | getattr(os, "O_NONBLOCK", 0)) if write else (os.O_RDONLY | getattr(os, "O_NONBLOCK", 0))
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    try:
        fd = os.open(str(path), flags, 0o600)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise PermissionError(f"Refusing symlink ledger path: {path}") from exc
        raise
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise PermissionError(f"Refusing non-regular ledger path: {path}")
        if write and hasattr(os, "fchmod"):
            os.fchmod(fd, 0o600)
    except Exception:
        os.close(fd)
        raise
    return fd


def _read_bounded_fd(fd: int, max_bytes: int) -> bytes:
    os.lseek(fd, 0, os.SEEK_SET)
    chunks: list[bytes] = []
    total = 0
    while True:
        buf = os.read(fd, 65536)
        if not buf:
            break
        total += len(buf)
        if total > max_bytes:
            raise ValueError(f"Ledger exceeds max allowed size of {max_bytes} bytes")
        chunks.append(buf)
    return b"".join(chunks)


def _atomic_write_0600(path: Path, payload: bytes) -> None:
    if _has_symlink_ancestor(path):
        raise PermissionError(f"Refusing symlink ledger destination: {path}")
    tmp = path.parent / f".{path.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp"
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(str(tmp), flags, 0o600)
    try:
        if hasattr(os, "fchmod"):
            os.fchmod(fd, 0o600)
        view = memoryview(payload)
        written = 0
        while written < len(view):
            written += os.write(fd, view[written:])
        os.fsync(fd)
    except Exception:
        os.close(fd)
        try:
            tmp.unlink()
        except OSError:
            pass
        raise
    else:
        os.close(fd)
    try:
        os.replace(tmp, path)
    except Exception:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise
    _fsync_dir(path.parent)


def _bigrams(text: str) -> set[tuple[str, ...]]:
    base = unicodedata.normalize("NFKC", text or "")
    grams: set[tuple[str, ...]] = set()
    for variant in (_ZERO_WIDTH_RE.sub("", base), _ZERO_WIDTH_RE.sub(" ", base)):
        norm = _AR_DIACRITICS_RE.sub("", variant).translate(_AR_FOLD_TABLE).casefold()
        toks = _TOKEN_RE.findall(norm)
        for t in toks:
            grams.add((t,))
        for i in range(len(toks) - 1):
            grams.add((toks[i], toks[i + 1]))
    return grams


def jaccard_similarity(a: str, b: str) -> float:
    sa, sb = _bigrams(a), _bigrams(b)
    if not sa or not sb:
        return 0.0
    return len(sa & sb) / len(sa | sb)


def check_episode_move_novelty(
    state_dir: Path,
    episode_id: str,
    *,
    hook_text: str,
    cold_open_title: str,
    palette_id: str,
    layout_id: str,
    max_jaccard: float = 0.55,
    max_history: int = 128,
) -> dict[str, Any]:
    """Block cross-episode hook/cold-open/palette/layout self-cloning via locked JSONL ledger."""
    if (
        isinstance(max_jaccard, bool)
        or not isinstance(max_jaccard, (int, float))
        or not math.isfinite(float(max_jaccard))
        or not (0.0 < float(max_jaccard) <= 1.0)
    ):
        raise ValueError(f"max_jaccard must be in (0.0, 1.0], got {max_jaccard!r}")
    if isinstance(max_history, bool) or not isinstance(max_history, int) or max_history < 1:
        raise ValueError(f"max_history must be a positive integer, got {max_history!r}")

    ep_id = (episode_id or "").strip() if isinstance(episode_id, str) else ""
    hook_clean = (hook_text or "").strip() if isinstance(hook_text, str) else ""
    title_clean = (cold_open_title or "").strip() if isinstance(cold_open_title, str) else ""
    pal_clean = (palette_id or "").strip() if isinstance(palette_id, str) else ""
    lay_clean = (layout_id or "").strip() if isinstance(layout_id, str) else ""

    if not ep_id or not f"{hook_clean} {title_clean} {pal_clean} {lay_clean}".strip():
        return {"ok": False, "errors": ["missing_episode_or_signature"]}
    if any(ch in v for v in (ep_id, pal_clean, lay_clean) for ch in ("\n", "\r", "\x00")):
        return {"ok": False, "errors": ["control_char_in_identifier"]}
    if (
        len(ep_id) > MAX_ID_CHARS
        or len(pal_clean) > MAX_ID_CHARS
        or len(lay_clean) > MAX_ID_CHARS
        or len(hook_clean) > MAX_HOOK_CHARS
        or len(title_clean) > MAX_TITLE_CHARS
    ):
        return {"ok": False, "errors": ["field_length_exceeded"]}

    sig_text = f"{hook_clean} {title_clean} {pal_clean} {lay_clean}".strip()
    ledger = Path(state_dir) / "episode_moves.jsonl"
    lock_path = Path(state_dir) / "episode_moves.jsonl.lock"
    if _has_symlink_ancestor(ledger) or ledger.is_symlink():
        raise PermissionError(f"Refusing symlink ledger path: {ledger}")

    lock_fd = _open_secure_file(lock_path, write=True)
    locked = False
    try:
        _lock_fd(lock_fd)
        locked = True
        entries: list[dict[str, Any]] = []
        corrupt = 0
        if ledger.exists():
            rfd = _open_secure_file(ledger, write=False)
            try:
                raw_bytes = _read_bounded_fd(rfd, MAX_LEDGER_BYTES)
            finally:
                os.close(rfd)
            raw = raw_bytes.decode("utf-8", errors="strict")
            for line in raw.splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                    if isinstance(obj, dict):
                        entries.append(obj)
                    else:
                        corrupt += 1
                except json.JSONDecodeError:
                    corrupt += 1

        if any(prev.get("episode_id") == ep_id for prev in entries):
            return {
                "ok": False,
                "episode_id": ep_id,
                "errors": ["duplicate_episode_id"],
                "corrupt_lines_count": corrupt,
            }

        max_sim = 0.0
        clashing_ep: str | None = None
        for prev in entries[-max_history:]:
            sig_sim = jaccard_similarity(sig_text, str(prev.get("signature") or ""))
            prev_hook = str(prev.get("hook_text") or "")
            hook_sim = jaccard_similarity(hook_clean, prev_hook) if (hook_clean and prev_hook) else 0.0
            prev_title = str(prev.get("cold_open_title") or "")
            title_sim = jaccard_similarity(title_clean, prev_title) if (title_clean and prev_title) else 0.0
            sim = max(sig_sim, hook_sim, title_sim)
            if sim > max_sim:
                max_sim = sim
                clashing_ep = prev.get("episode_id")

        ok = max_sim < float(max_jaccard)
        if ok:
            entries.append({
                "episode_id": ep_id,
                "hook_text": hook_clean,
                "cold_open_title": title_clean,
                "palette_id": pal_clean,
                "layout_id": lay_clean,
                "signature": sig_text,
            })
            payload = (
                "\n".join(json.dumps(e, sort_keys=True, ensure_ascii=False) for e in entries) + "\n"
            ).encode("utf-8")
            if len(payload) > MAX_LEDGER_BYTES:
                raise ValueError(f"Updated ledger exceeds max allowed size of {MAX_LEDGER_BYTES} bytes")
            _atomic_write_0600(ledger, payload)

        return {
            "ok": ok,
            "episode_id": ep_id,
            "max_jaccard": round(max_sim, 4),
            "clashing_episode": clashing_ep if not ok else None,
            "corrupt_lines_count": corrupt,
        }
    finally:
        try:
            if locked:
                _unlock_fd(lock_fd)
        finally:
            os.close(lock_fd)


def _parse_strict_num(raw: str, *, allow_px: bool = False) -> float | None:
    s = raw.strip()
    if allow_px and s.lower().endswith("px"):
        s = s[:-2].strip()
    if not _STRICT_NUM_RE.fullmatch(s):
        return None
    val = float(s)
    return val if math.isfinite(val) else None


def _style_font_size(style_attr: str) -> str | None:
    matches = _STYLE_FONT_SIZE_RE.findall(style_attr)
    return matches[-1].strip() if matches else None


def _parse_translate(transform_attr: str) -> tuple[float, float]:
    tx_sum = 0.0
    ty_sum = 0.0
    for m in _TRANSLATE_RE.finditer(transform_attr):
        tx = _parse_strict_num(m.group(1))
        ty = _parse_strict_num(m.group(2)) if m.group(2) is not None else 0.0
        if tx is not None and ty is not None:
            tx_sum += tx
            ty_sum += ty
    return tx_sum, ty_sum


def check_short_overlay_and_thumb(
    svg_text: str,
    *,
    subject_center: tuple[float, float] = SHORT_CENTER,
    center_tolerance_px: float = 12.0,
    safe_margin_pct: float = 5.0,
    allow_mutate_locked: bool = False,
) -> dict[str, Any]:
    """Verify 1080x1920 symmetric framing, locked marks, and 168x94 thumbnail legibility."""
    if not isinstance(svg_text, str):
        return {"ok": False, "exit_code": EXIT_FAIL, "errors": ["invalid_svg_type"]}
    if len(svg_text.encode("utf-8")) > MAX_SVG_BYTES:
        return {"ok": False, "exit_code": EXIT_FAIL, "errors": ["svg_exceeds_max_bytes"]}

    errors: list[str] = []
    warnings: list[str] = []

    unescaped = svg_text
    for _ in range(5):
        nxt = html.unescape(unescaped)
        if nxt == unescaped:
            break
        unescaped = nxt
    low = unescaped.casefold()
    has_locked_mark = any(tok in low for tok in LOCKED_TOKENS)
    if has_locked_mark and allow_mutate_locked:
        return {
            "ok": False,
            "exit_code": EXIT_BRAND_PROTECTED,
            "errors": ["locked_brand_or_pixel_pack_immutable"],
        }

    if (
        not isinstance(subject_center, (tuple, list))
        or len(subject_center) != 2
        or not all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(float(v)) for v in subject_center)
    ):
        return {"ok": False, "exit_code": EXIT_FAIL, "errors": ["invalid_subject_center"]}
    if (
        isinstance(center_tolerance_px, bool)
        or not isinstance(center_tolerance_px, (int, float))
        or not math.isfinite(float(center_tolerance_px))
        or float(center_tolerance_px) < 0.0
    ):
        return {"ok": False, "exit_code": EXIT_FAIL, "errors": ["invalid_center_tolerance"]}
    if (
        isinstance(safe_margin_pct, bool)
        or not isinstance(safe_margin_pct, (int, float))
        or not math.isfinite(float(safe_margin_pct))
        or not (0.0 <= float(safe_margin_pct) < 50.0)
    ):
        return {"ok": False, "exit_code": EXIT_FAIL, "errors": ["invalid_safe_margin_pct"]}

    dx = abs(float(subject_center[0]) - SHORT_CENTER[0])
    dy = abs(float(subject_center[1]) - SHORT_CENTER[1])
    if dx > float(center_tolerance_px) or dy > float(center_tolerance_px):
        errors.append(f"off_center_framing:dx={dx:.1f},dy={dy:.1f}")

    try:
        root = _xml_safe.read_xml_no_entities(svg_text)
    except Exception as exc:
        return {"ok": False, "exit_code": EXIT_FAIL, "errors": [f"svg_parse_error:{exc}"]}

    if "viewBox" in root.attrib:
        vb_raw = [p for p in re.split(r"[\s,]+", root.attrib["viewBox"].strip()) if p]
        if len(vb_raw) != 4:
            return {"ok": False, "exit_code": EXIT_FAIL, "errors": ["invalid_viewbox"]}
        parsed_vb = [_parse_strict_num(p) for p in vb_raw]
        if any(v is None for v in parsed_vb) or parsed_vb[2] <= 0 or parsed_vb[3] <= 0:  # type: ignore[operator]
            return {"ok": False, "exit_code": EXIT_FAIL, "errors": ["invalid_viewbox"]}
        min_x, min_y, vw, vh = parsed_vb  # type: ignore[misc]
    else:
        min_x, min_y, vw, vh = 0.0, 0.0, float(SHORT_WIDTH), float(SHORT_HEIGHT)

    mx, my = vw * float(safe_margin_pct) / 100.0, vh * float(safe_margin_pct) / 100.0
    scale_168 = THUMB_WIDTH / max(vw, 1.0)
    thumb_illegible: list[str] = []

    stack: list[tuple[Any, str, float, float, tuple[float, float]]] = [
        (root, "48", 0.0, 0.0, (min_x + vw / 2.0, min_y + vh / 2.0))
    ]
    while stack:
        el, inherited_fs, acc_tx, acc_ty, parent_xy = stack.pop()
        tag = el.tag.rsplit("}", 1)[-1] if "}" in el.tag else el.tag
        style_fs = _style_font_size(el.attrib.get("style", ""))
        fs_raw = style_fs or el.attrib.get("font-size") or inherited_fs
        dtx, dty = _parse_translate(el.attrib.get("transform", ""))
        tx, ty = acc_tx + dtx, acc_ty + dty
        cur_xy = parent_xy

        if tag in ("text", "tspan"):
            txt = (el.text or "").strip()
            x_raw = el.attrib.get("x")
            y_raw = el.attrib.get("y")
            x = _parse_strict_num(x_raw, allow_px=True) if x_raw is not None else parent_xy[0]
            y = _parse_strict_num(y_raw, allow_px=True) if y_raw is not None else parent_xy[1]
            fs = _parse_strict_num(fs_raw, allow_px=True)
            if x is None or y is None or fs is None or fs <= 0:
                errors.append(f"invalid_text_metrics:{txt[:20] or tag}")
            else:
                cur_xy = (x, y)
                if txt:
                    gx, gy = x + tx, y + ty
                    if gx < (min_x + mx) or gx > (min_x + vw - mx) or gy < (min_y + my) or gy > (min_y + vh - my):
                        errors.append(f"safe_zone_clip:{txt[:20]}")
                    if fs * scale_168 < 6.0:
                        thumb_illegible.append(txt[:20])

        for child in reversed(list(el)):
            stack.append((child, fs_raw, tx, ty, cur_xy))

    if thumb_illegible:
        warnings.append(f"thumb_168x94_small_text:{len(thumb_illegible)}")

    return {
        "ok": len(errors) == 0,
        "exit_code": EXIT_OK if not errors else EXIT_FAIL,
        "has_locked_mark": has_locked_mark,
        "thumb_scale": round(scale_168, 4),
        "thumb_illegible": thumb_illegible,
        "errors": errors,
        "warnings": warnings,
    }
