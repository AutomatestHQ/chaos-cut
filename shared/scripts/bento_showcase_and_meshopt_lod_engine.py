# SPDX-License-Identifier: Apache-2.0
"""Caliber v2.0 2x5 Bento-Window 9:16 Showcase Reel & Meshopt/Ozz LOD Auditor.

Clean-room contract validator (0 copied upstream lines, +0 third-party deps).
"""
from __future__ import annotations

import base64
import binascii
import colorsys
import hashlib
import html as html_mod
from html.parser import HTMLParser
import math
import re
import unicodedata
from typing import Any
from urllib.parse import unquote

LEGACY_FORBIDDEN_HEX = frozenset({"#005596", "#004478"})
_LEGACY_FORBIDDEN_RGB = frozenset({(0, 85, 150), (0, 68, 120)})
SAFE_CANVAS_W = 1080
SAFE_CANVAS_H = 1920
BENTO_ROWS = 2
BENTO_COLS = 5
BENTO_CARD_COUNT = BENTO_ROWS * BENTO_COLS
MAX_SIMPLIFY_ERROR = 0.001
MIN_FIFO_ACMR = 0.5
MAX_FIFO_ACMR = 1.25
MIN_FIFO_ATVR = 1.0
MAX_FIFO_ATVR = 2.0
MIN_IK_WEIGHT = 1e-6

_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_HEX_RE = re.compile(r"^#(?:[0-9a-f]{3}|[0-9a-f]{4}|[0-9a-f]{6}|[0-9a-f]{8})$")
_HEX_TOKEN_RE = re.compile(r"#[0-9a-f]{3,8}(?![0-9a-f])", re.IGNORECASE)
_CSS_HEX_ESC_RE = re.compile(r"\\([0-9a-fA-F]{1,6})(?:\r\n|[ \t\r\n\f])?")
_CSS_CHAR_ESC_RE = re.compile(r"\\(.)", re.DOTALL)
_CHAN = r"\d+(?:\.\d+)?%?"
_ALPHA = r"(?:0|1|0?\.\d+|1\.0+|\d+(?:\.\d+)?%)"
_RGB_RE = re.compile(
    rf"rgba?\(\s*({_CHAN})(?:\s*,\s*({_CHAN})\s*,\s*({_CHAN})(?:\s*,\s*({_ALPHA}))?"
    rf"|\s+({_CHAN})\s+({_CHAN})(?:\s*/\s*({_ALPHA}))?)\s*\)",
    re.IGNORECASE,
)
_HSL_RE = re.compile(
    rf"hsla?\(\s*(-?\d+(?:\.\d+)?)(?:deg)?(?:\s*,\s*(\d+(?:\.\d+)?)%\s*,\s*(\d+(?:\.\d+)?)%(?:\s*,\s*({_ALPHA}))?"
    rf"|\s+(\d+(?:\.\d+)?)%\s+(\d+(?:\.\d+)?)%(?:\s*/\s*({_ALPHA}))?)\s*\)",
    re.IGNORECASE,
)
_NUM = r"[+-]?(?:\d+(?:\.\d+)?|\.\d+)(?:e[+-]?\d+)?"
_SN = rf"{_NUM}%?"
_ANG = rf"({_NUM})(deg|grad|rad|turn)?"
_SCAN_RGB_RE = re.compile(
    rf"rgba?\(\s*({_SN})(?:\s*,\s*({_SN})\s*,\s*({_SN})(?:\s*,\s*({_SN}))?"
    rf"|\s+({_SN})\s+({_SN})(?:\s*/\s*({_SN}))?)\s*\)",
    re.IGNORECASE,
)
_SCAN_HSL_RE = re.compile(
    rf"hsla?\(\s*{_ANG}(?:\s*,\s*({_SN})\s*,\s*({_SN})(?:\s*,\s*({_SN}))?"
    rf"|\s+({_SN})\s+({_SN})(?:\s*/\s*({_SN}))?)\s*\)",
    re.IGNORECASE,
)
_SCAN_HWB_RE = re.compile(rf"hwb\(\s*{_ANG}\s+({_SN})\s+({_SN})(?:\s*/\s*({_SN}))?\s*\)", re.IGNORECASE)
_SCAN_SRGB_RE = re.compile(rf"color\(\s*srgb\s+({_SN})\s+({_SN})\s+({_SN})(?:\s*/\s*({_SN}))?\s*\)", re.IGNORECASE)
_UNSUPPORTED_COLOR_FN_RE = re.compile(r"\b(?:oklch|oklab|lab|lch)\(|color\(\s*(?!srgb\b)", re.IGNORECASE)
_DATA_SVG_RE = re.compile(r"data:image/svg\+xml([^,]*),(.*)", re.IGNORECASE | re.DOTALL)
_URL_FUNC_RE = re.compile(r"url\(\s*(?:'([^']*)'|\"([^\"]*)\"|([^)]*))\s*\)", re.IGNORECASE | re.DOTALL)
_ARABIC_RE = re.compile(r"[\u0600-\u06FF\u0750-\u077F\u0870-\u089F\u08A0-\u08FF\uFB50-\uFDFF\uFE70-\uFEFF]")
_LATIN_RE = re.compile(r"[A-Za-z]")
_COLOR_ATTRS = frozenset({
    "style", "color", "bgcolor", "fill", "stroke", "stop-color",
    "flood-color", "lighting-color", "bordercolor", "solid-color",
    "to", "from", "by", "values", "text", "link", "vlink", "alink",
})
_URL_ATTRS = frozenset({"src", "href", "xlink:href"})
_CARD_HEX_FIELDS = ("accent_hex", "bg_hex", "fg_hex", "color_hex")
_VALID_BDI_DIR_RE = re.compile(r"[ ]*(?:ltr|rtl|auto)[ ]*")
_RAW_OR_INERT_TAGS = frozenset({
    "script", "style", "noscript", "textarea", "title", "xmp",
    "iframe", "noembed", "noframes", "template", "plaintext",
})
_INVIS_FILLERS = frozenset({"\u034f", "\u115f", "\u1160", "\u17b4", "\u17b5", "\u2800", "\u3164", "\uffa0"})
_HYPHENS = str.maketrans({"\u2010": "-", "\u2011": "-", "\u2012": "-", "\u2013": "-", "\u2014": "-", "\u2015": "-", "\u2212": "-"})
_HOMOGLYPHS = str.maketrans({"\u0432": "b", "\u043e": "o", "\u0445": "x", "\u0430": "a", "\u0441": "c", "\u2171": "2", "\u2161": "2"})
_MAX_EMBED_DEPTH = 4
_MAX_DECODE_LEN = 65536


def _has_ctrl(s: str, allow_ws_ctrl: bool = False) -> bool:
    ws = "\t\n\r\f" if allow_ws_ctrl else ""
    return any(ch not in ws and unicodedata.category(ch) in ("Cc", "Cf", "Zl", "Zp") for ch in s)


def _strip_ctrl(s: str) -> str:
    return "".join(ch for ch in s if unicodedata.category(ch) not in ("Cc", "Cf", "Zl", "Zp"))


def _is_strict_int(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool)


def _real_float(val: Any) -> float | None:
    if not isinstance(val, (int, float)) or isinstance(val, bool):
        return None
    try:
        num = float(val)
    except OverflowError:
        return None
    return num if math.isfinite(num) else None


def _safe_float(tok: str) -> float | None:
    try:
        val = float(tok)
    except (ValueError, OverflowError):
        return None
    return val if math.isfinite(val) else None


def _safe_err_val(val: Any) -> str:
    if isinstance(val, bool):
        return "True" if val else "False"
    if isinstance(val, int):
        return "overflow" if val.bit_length() > 1000 else str(val)
    if isinstance(val, float):
        return repr(val)
    text = repr(val)
    return text if len(text) <= 32 else text[:32] + "..."


def _unquote_fixed(raw: str, max_steps: int = 16) -> str | None:
    cur = raw
    for _ in range(max_steps):
        nxt = unquote(cur)
        if nxt == cur:
            return cur
        cur = nxt
    return cur if unquote(cur) == cur else None


def _strip_css_comments(raw: str) -> str:
    out: list[str] = []
    i, n = 0, len(raw)
    quote: str | None = None
    in_url = False
    while i < n:
        ch = raw[i]
        if quote is not None:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(raw[i + 1])
                i += 2
                continue
            if ch == quote:
                quote = None
            i += 1
            continue
        if in_url:
            out.append(ch)
            if ch == ")":
                in_url = False
            i += 1
            continue
        if ch in ("'", '"'):
            quote = ch
            out.append(ch)
            i += 1
            continue
        if ch == "/" and i + 1 < n and raw[i + 1] == "*":
            end = raw.find("*/", i + 2)
            i = n if end == -1 else end + 2
            continue
        if raw[i:i + 4].lower() == "url(" and (i == 0 or not (raw[i - 1].isalnum() or raw[i - 1] in "-_")):
            out.append(raw[i:i + 4])
            i += 4
            while i < n and raw[i] in " \t\r\n\f":
                out.append(raw[i])
                i += 1
            if i < n and raw[i] in ("'", '"'):
                quote = raw[i]
                out.append(quote)
                i += 1
            else:
                in_url = True
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _decode_css(raw: str) -> str:
    text = _strip_css_comments(unicodedata.normalize("NFKC", raw))

    def _hex_sub(m: re.Match[str]) -> str:
        cp = int(m.group(1), 16)
        return chr(cp) if 0 < cp <= 0x10FFFF else ""

    text = _CSS_HEX_ESC_RE.sub(_hex_sub, text)
    text = _CSS_CHAR_ESC_RE.sub(lambda m: m.group(1), text)
    return text.lower()


def _angle_deg(num_tok: str, unit: str | None) -> float | None:
    raw = _safe_float(num_tok)
    if raw is None:
        return None
    u = (unit or "deg").lower()
    if u == "turn":
        raw *= 360.0
    elif u == "rad":
        raw *= 180.0 / math.pi
    elif u == "grad":
        raw *= 0.9
    return (raw % 360.0) if math.isfinite(raw) else None


def _parse_rgb_chan(tok: str, clamp: bool = False) -> int | None:
    is_pct = tok.endswith("%")
    val = _safe_float(tok[:-1] if is_pct else tok)
    if val is None:
        return None
    if is_pct:
        if not clamp and not (0.0 <= val <= 100.0):
            return None
        return round(min(100.0, max(0.0, val)) * 2.55)
    if not clamp and (not val.is_integer() or not (0.0 <= val <= 255.0)):
        return None
    return round(min(255.0, max(0.0, val)))


def _valid_alpha(tok: str | None, clamp: bool = False) -> bool:
    if tok is None:
        return True
    is_pct = tok.endswith("%")
    val = _safe_float(tok[:-1] if is_pct else tok)
    if val is None:
        return False
    return True if clamp else (0.0 <= val <= (100.0 if is_pct else 1.0))


def _match_forbidden_rgb(rgb: tuple[int, int, int], tol: int = 0) -> str | None:
    for frgb in _LEGACY_FORBIDDEN_RGB:
        if max(abs(rgb[i] - frgb[i]) for i in range(3)) <= tol:
            return f"#{frgb[0]:02x}{frgb[1]:02x}{frgb[2]:02x}"
    return None


def _canon_hex(raw: str) -> str | None:
    norm = unicodedata.normalize("NFKC", raw).strip().lower()
    if not _HEX_RE.fullmatch(norm):
        return None
    body = norm[1:]
    if len(body) in (3, 4):
        return "#" + "".join(ch * 2 for ch in body[:3])
    return "#" + body[:6]


def _rgb_from_match(m: re.Match[str], clamp: bool = False) -> tuple[int, int, int] | None:
    if m.group(2) is not None:
        chans, alpha = (m.group(1), m.group(2), m.group(3)), m.group(4)
    else:
        chans, alpha = (m.group(1), m.group(5), m.group(6)), m.group(7)
    if not _valid_alpha(alpha, clamp=clamp):
        return None
    parsed = tuple(_parse_rgb_chan(c, clamp=clamp) for c in chans)
    if any(p is None for p in parsed):
        return None
    return parsed  # type: ignore[return-value]


def _pct_or_num(tok: str, clamp: bool) -> float | None:
    val = _safe_float(tok[:-1] if tok.endswith("%") else tok)
    if val is None:
        return None
    if not clamp and not (0.0 <= val <= 100.0):
        return None
    return min(100.0, max(0.0, val))


def _hsl_from_match(m: re.Match[str], scan: bool = False) -> tuple[int, int, int] | None:
    if scan:
        hue = _angle_deg(m.group(1), m.group(2))
        if m.group(3) is not None:
            sat_t, light_t, alpha = m.group(3), m.group(4), m.group(5)
        else:
            sat_t, light_t, alpha = m.group(6), m.group(7), m.group(8)
        sat, light = _pct_or_num(sat_t, clamp=True), _pct_or_num(light_t, clamp=True)
    else:
        hue = _angle_deg(m.group(1), None)
        if m.group(2) is not None:
            sat_t, light_t, alpha = m.group(2), m.group(3), m.group(4)
        else:
            sat_t, light_t, alpha = m.group(5), m.group(6), m.group(7)
        sat, light = _pct_or_num(sat_t, clamp=False), _pct_or_num(light_t, clamp=False)
    if hue is None or sat is None or light is None or not _valid_alpha(alpha, clamp=scan):
        return None
    r, g, b = colorsys.hls_to_rgb(hue / 360.0, light / 100.0, sat / 100.0)
    return (round(r * 255), round(g * 255), round(b * 255))


def _hwb_from_match(m: re.Match[str]) -> tuple[int, int, int] | None:
    hue = _angle_deg(m.group(1), m.group(2))
    w_p, b_p = _pct_or_num(m.group(3), clamp=True), _pct_or_num(m.group(4), clamp=True)
    if hue is None or w_p is None or b_p is None or not _valid_alpha(m.group(5), clamp=True):
        return None
    w, b = w_p / 100.0, b_p / 100.0
    if w + b >= 1.0:
        g = round((w / (w + b)) * 255)
        return (g, g, g)
    r, g, bl = colorsys.hls_to_rgb(hue / 360.0, 0.5, 1.0)
    scale = 1.0 - w - b
    return (round((r * scale + w) * 255), round((g * scale + w) * 255), round((bl * scale + w) * 255))


def _srgb_from_match(m: re.Match[str]) -> tuple[int, int, int] | None:
    if not _valid_alpha(m.group(4), clamp=True):
        return None
    out: list[int] = []
    for tok in (m.group(1), m.group(2), m.group(3)):
        is_pct = tok.endswith("%")
        val = _safe_float(tok[:-1] if is_pct else tok)
        if val is None:
            return None
        frac = min(1.0, max(0.0, val / 100.0 if is_pct else val))
        out.append(round(frac * 255))
    return (out[0], out[1], out[2])


def _check_color_str(raw: Any, errors: list[str], invalid_err: str) -> None:
    if not isinstance(raw, str) or _has_ctrl(raw):
        errors.append(invalid_err)
        return
    norm = unicodedata.normalize("NFKC", raw).strip().lower()
    rgb_m = _RGB_RE.fullmatch(norm)
    if rgb_m:
        rgb = _rgb_from_match(rgb_m)
        if rgb is None:
            errors.append(invalid_err)
        else:
            hit = _match_forbidden_rgb(rgb, tol=0)
            if hit:
                errors.append(f"legacy_forbidden_hex:{hit}")
        return
    hsl_m = _HSL_RE.fullmatch(norm)
    if hsl_m:
        rgb = _hsl_from_match(hsl_m)
        if rgb is None:
            errors.append(invalid_err)
        else:
            hit = _match_forbidden_rgb(rgb, tol=2)
            if hit:
                errors.append(f"legacy_forbidden_hex:{hit}")
        return
    canon = _canon_hex(norm)
    if canon is None:
        errors.append(invalid_err)
    elif canon in LEGACY_FORBIDDEN_HEX:
        errors.append(f"legacy_forbidden_hex:{canon}")


def _decode_data_svg(uri: str) -> str | None:
    m = _DATA_SVG_RE.search(uri)
    if not m:
        return None
    meta, payload = m.group(1).lower(), m.group(2)
    if len(payload) > _MAX_DECODE_LEN:
        return ""
    if ";base64" in meta:
        try:
            raw = base64.b64decode(payload, validate=False)
        except (ValueError, binascii.Error):
            return ""
        return raw.decode("utf-8", errors="ignore")
    unq = _unquote_fixed(payload)
    return "" if unq is None else unq


def _scan_style_forbidden(value: str, errors: list[str], invalid_err: str, depth: int = 0) -> None:
    if depth > _MAX_EMBED_DEPTH:
        errors.append(invalid_err)
        return
    decoded = _decode_css(value)
    if _has_ctrl(decoded, allow_ws_ctrl=True):
        errors.append(invalid_err)
    scan = _strip_ctrl(decoded)
    if _UNSUPPORTED_COLOR_FN_RE.search(scan):
        errors.append(invalid_err)
    for tok in _HEX_TOKEN_RE.findall(scan):
        canon = _canon_hex(tok)
        if canon in LEGACY_FORBIDDEN_HEX:
            errors.append(f"legacy_forbidden_hex:{canon}")
    for m in _SCAN_RGB_RE.finditer(scan):
        rgb = _rgb_from_match(m, clamp=True)
        if rgb is None:
            errors.append(invalid_err)
        elif (hit := _match_forbidden_rgb(rgb, tol=1)):
            errors.append(f"legacy_forbidden_hex:{hit}")
    for m in _SCAN_HSL_RE.finditer(scan):
        rgb = _hsl_from_match(m, scan=True)
        if rgb is None:
            errors.append(invalid_err)
        elif (hit := _match_forbidden_rgb(rgb, tol=2)):
            errors.append(f"legacy_forbidden_hex:{hit}")
    for m in _SCAN_HWB_RE.finditer(scan):
        rgb = _hwb_from_match(m)
        if rgb is None:
            errors.append(invalid_err)
        elif (hit := _match_forbidden_rgb(rgb, tol=2)):
            errors.append(f"legacy_forbidden_hex:{hit}")
    for m in _SCAN_SRGB_RE.finditer(scan):
        rgb = _srgb_from_match(m)
        if rgb is None:
            errors.append(invalid_err)
        elif (hit := _match_forbidden_rgb(rgb, tol=1)):
            errors.append(f"legacy_forbidden_hex:{hit}")
    for m in _URL_FUNC_RE.finditer(value):
        target = next((g for g in m.groups() if g is not None), "")
        svg_body = _decode_data_svg(target)
        if svg_body is not None:
            if not svg_body:
                errors.append(invalid_err)
            else:
                _scan_embedded_markup(svg_body, errors, invalid_err, depth + 1)


def _scan_embedded_markup(markup: str, errors: list[str], invalid_err: str, depth: int) -> None:
    if depth > _MAX_EMBED_DEPTH:
        errors.append(invalid_err)
        return
    sub = _BentoCaptionParser()
    sub.feed(markup)
    sub.close()
    for val in sub.style_values:
        _scan_style_forbidden(val, errors, invalid_err, depth + 1)
    for emb in sub.embedded_markups:
        _scan_embedded_markup(emb, errors, invalid_err, depth + 1)


class _BentoCaptionParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.bdi_stack: list[bool] = []
        self.bdi_has_text: list[bool] = []
        self.has_valid_bdi = False
        self.malformed = False
        self.outside_parts: list[str] = []
        self.style_values: list[str] = []
        self.embedded_markups: list[str] = []
        self._raw_stack: list[str] = []
        self._svg_depth = 0

    def _collect_color_attrs(self, attrs: list[tuple[str, str | None]]) -> None:
        for k, v in attrs:
            if not v:
                continue
            kl = k.lower()
            if kl in _COLOR_ATTRS:
                self.style_values.append(v)
            elif kl == "srcdoc":
                self.embedded_markups.append(v)
            elif kl in _URL_ATTRS and "data:image/svg+xml" in v.lower():
                svg_body = _decode_data_svg(v)
                self.embedded_markups.append(svg_body if svg_body else "")

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        self._collect_color_attrs(attrs)
        if t == "svg":
            self._svg_depth += 1
        if t in _RAW_OR_INERT_TAGS:
            self._raw_stack.append(t)
            return
        if not self._raw_stack and t == "bdi":
            dir_attrs = [v for k, v in attrs if k.lower() == "dir"]
            if len(dir_attrs) > 1 or any(
                v is None or _has_ctrl(v) or not _VALID_BDI_DIR_RE.fullmatch(v.lower())
                for v in dir_attrs
            ):
                self.malformed = True
            self.bdi_stack.append(True)
            self.bdi_has_text.append(False)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        self._collect_color_attrs(attrs)
        if t in _RAW_OR_INERT_TAGS or (not self._raw_stack and t == "bdi"):
            self.malformed = True

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t == "svg" and self._svg_depth > 0:
            self._svg_depth -= 1
        if t in _RAW_OR_INERT_TAGS:
            if t in self._raw_stack:
                while self._raw_stack:
                    if self._raw_stack.pop() == t:
                        break
            else:
                self.malformed = True
            return
        if not self._raw_stack and t == "bdi":
            if not self.bdi_stack:
                self.malformed = True
                return
            self.bdi_stack.pop()
            if self.bdi_has_text.pop():
                self.has_valid_bdi = True
                if self.bdi_has_text:
                    self.bdi_has_text[-1] = True
            else:
                self.malformed = True

    def handle_data(self, data: str) -> None:
        if _has_ctrl(data, allow_ws_ctrl=True):
            self.malformed = True
        if self._raw_stack:
            if self._raw_stack[-1] == "style":
                self.style_values.append(html_mod.unescape(data) if self._svg_depth > 0 else data)
            return
        clean = _strip_ctrl(data)
        if self.bdi_stack:
            if any(not ch.isspace() and ch not in _INVIS_FILLERS for ch in clean):
                self.bdi_has_text[-1] = True
        else:
            self.outside_parts.append(clean)


def _audit_caption_html(raw_html: Any, is_bidi_mixed: bool, idx: int, errors: list[str], already_flagged: bool = False) -> None:
    if raw_html is None:
        if is_bidi_mixed and not already_flagged:
            errors.append(f"card_{idx}_missing_bdi_isolation")
        return
    if not isinstance(raw_html, str):
        if not already_flagged:
            errors.append(f"card_{idx}_missing_bdi_isolation")
        return
    parser = _BentoCaptionParser()
    parser.feed(raw_html)
    parser.close()
    style_err = f"card_{idx}_invalid_style_color"
    for val in parser.style_values:
        _scan_style_forbidden(val, errors, style_err)
    for emb in parser.embedded_markups:
        if not emb:
            errors.append(style_err)
        else:
            _scan_embedded_markup(emb, errors, style_err, 1)
    outside = unicodedata.normalize("NFKC", "".join(parser.outside_parts).replace("\u2122", ""))
    mixed_outside = bool(_ARABIC_RE.search(outside) and _LATIN_RE.search(outside))
    bad_ctrl = _has_ctrl(raw_html, allow_ws_ctrl=True)
    if (
        not already_flagged
        and (bad_ctrl or parser._raw_stack or parser.bdi_stack or parser.malformed or mixed_outside or (is_bidi_mixed and not parser.has_valid_bdi))
    ):
        errors.append(f"card_{idx}_missing_bdi_isolation")


def audit_bento_showcase_reel(spec: dict[str, Any]) -> dict[str, Any]:
    """Validate a 2x5 Bento-Window live-preview 9:16 Showcase Reel under Caliber v2.0."""
    if not isinstance(spec, dict):
        return {
            "ok": False,
            "cards": 0,
            "reel_digest": hashlib.sha256(b"").hexdigest(),
            "errors": ["invalid_spec"],
        }

    errors: list[str] = []
    width = spec.get("width", 0)
    height = spec.get("height", 0)
    if not (_is_strict_int(width) and _is_strict_int(height) and (width, height) == (SAFE_CANVAS_W, SAFE_CANVAS_H)):
        errors.append(f"invalid_canvas:{_safe_err_val(width)}x{_safe_err_val(height)}")

    palette = spec.get("palette_hex", [])
    if not isinstance(palette, (list, tuple)):
        errors.append("invalid_palette_hex")
    else:
        for hx in palette:
            _check_color_str(hx, errors, "invalid_palette_hex_entry")

    cards = spec.get("cards", [])
    if not isinstance(cards, (list, tuple)):
        errors.append("invalid_cards")
        cards = []
    elif len(cards) != BENTO_CARD_COUNT:
        errors.append(f"expected_10_bento_cards_got:{len(cards)}")

    seen_sha: set[str] = set()
    for idx, card in enumerate(cards):
        if not isinstance(card, dict):
            errors.append(f"card_{idx}_invalid")
            continue
        if "palette_hex" in card:
            card_palette = card["palette_hex"]
            if not isinstance(card_palette, (list, tuple)):
                errors.append(f"card_{idx}_invalid_palette_hex")
            else:
                for hx in card_palette:
                    _check_color_str(hx, errors, f"card_{idx}_invalid_palette_hex_entry")
        for field in _CARD_HEX_FIELDS:
            if field in card and card[field] is not None:
                _check_color_str(card[field], errors, f"card_{idx}_invalid_{field}")

        raw_sha = card.get("clip_sha256", "")
        if not isinstance(raw_sha, str) or not _SHA256_RE.fullmatch(raw_sha):
            errors.append(f"card_{idx}_invalid_sha256")
        else:
            clip_sha = raw_sha.lower()
            if clip_sha in seen_sha:
                errors.append(f"card_{idx}_duplicate_clip_sha256")
            else:
                seen_sha.add(clip_sha)

        delta = _real_float(card.get("perceptual_frame_delta", 0.0))
        if delta is None or delta <= 0.0:
            errors.append(f"card_{idx}_static_or_frozen_clip")

        raw_bidi = card.get("is_bidi_mixed", False)
        bidi_bad_type = not isinstance(raw_bidi, bool)
        if bidi_bad_type:
            errors.append(f"card_{idx}_missing_bdi_isolation")
        _audit_caption_html(card.get("caption_html"), True if bidi_bad_type else raw_bidi, idx, errors, already_flagged=bidi_bad_type)

        box = card.get("bounds")
        if not isinstance(box, dict):
            errors.append(f"card_{idx}_out_of_safe_bounds")
        else:
            x, y, w, h = box.get("x", -1), box.get("y", -1), box.get("w", 0), box.get("h", 0)
            if (
                not all(_is_strict_int(v) for v in (x, y, w, h))
                or x < 0
                or y < 0
                or w <= 0
                or h <= 0
                or (x + w) > SAFE_CANVAS_W
                or (y + h) > SAFE_CANVAS_H
            ):
                errors.append(f"card_{idx}_out_of_safe_bounds")

    digest = hashlib.sha256("|".join(sorted(seen_sha)).encode("utf-8")).hexdigest()
    return {"ok": not errors, "cards": len(cards), "reel_digest": digest, "errors": errors}


def audit_meshopt_and_ozz_lod(asset: dict[str, Any]) -> dict[str, Any]:
    """Validate meshopt v1.3 quadric LOD, FIFO ACMR/ATVR, EXT_meshopt_compression v0, and ozz IK."""
    if not isinstance(asset, dict):
        return {"ok": False, "errors": ["invalid_asset"]}

    errors: list[str] = []
    raw_tool = asset.get("source_tool", "")
    if not isinstance(raw_tool, str) or _has_ctrl(raw_tool):
        errors.append("invalid_source_tool")
    else:
        unq = _unquote_fixed(raw_tool)
        if unq is None:
            errors.append("invalid_source_tool")
        else:
            deny_norm = unicodedata.normalize("NFKC", unq.lower().translate(_HOMOGLYPHS)).translate(_HYPHENS).lower().translate(_HOMOGLYPHS)
            deny_collapsed = re.sub(r"[^a-z0-9]+", "", deny_norm)
            stripped = raw_tool.strip()
            parts = [p for p in re.split(r"[/\\]", stripped) if p]
            unq_parts = [p for p in re.split(r"[/\\]", unq.strip()) if p]
            base_raw = parts[-1] if parts else ""
            base_no_exe = re.sub(r"\.exe$", "", base_raw, flags=re.IGNORECASE)
            if "fbx2ozz" in deny_collapsed or "fbxtoozz" in deny_collapsed:
                errors.append("firewalled_proprietary_fbx2ozz")
            elif (
                not raw_tool.isascii()
                or "%" in raw_tool
                or "://" in unq
                or stripped.endswith(("/", "\\"))
                or ".." in parts
                or ".." in unq_parts
                or base_no_exe.lower() != "gltf2ozz"
            ):
                errors.append("source_tool_must_be_gltf2ozz")

    raw_err = asset.get("simplify_result_error")
    err = _real_float(raw_err)
    if err is None or err < 0.0 or err > MAX_SIMPLIFY_ERROR:
        errors.append(f"simplify_error_exceeds_budget:{_safe_err_val(raw_err if err is None else err)}")

    raw_acmr = asset.get("fifo_acmr")
    acmr = _real_float(raw_acmr)
    if acmr is None or acmr < MIN_FIFO_ACMR or acmr > MAX_FIFO_ACMR:
        errors.append(f"fifo_acmr_exceeds_1_25:{_safe_err_val(raw_acmr if acmr is None else acmr)}")

    raw_atvr = asset.get("fifo_atvr")
    atvr = _real_float(raw_atvr)
    if atvr is None or atvr < MIN_FIFO_ATVR or atvr > MAX_FIFO_ATVR:
        errors.append(f"fifo_atvr_exceeds_2_0:{_safe_err_val(raw_atvr if atvr is None else atvr)}")

    ver = asset.get("meshopt_compression_version", -1)
    if not _is_strict_int(ver) or ver != 0:
        errors.append("ext_meshopt_compression_must_be_v0")

    ik_w = _real_float(asset.get("two_bone_ik_weight"))
    if ik_w is None or ik_w <= MIN_IK_WEIGHT or ik_w > 1.0:
        errors.append("ozz_two_bone_ik_weight_unsafe")

    lanes = asset.get("soa_lane_width", 0)
    if not _is_strict_int(lanes) or lanes != 4:
        errors.append("ozz_soa_lane_width_must_be_4")

    return {"ok": not errors, "errors": errors}
