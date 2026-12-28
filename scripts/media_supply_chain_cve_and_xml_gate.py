#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Media & Remotion toolchain supply-chain CVE/KEV gate + XML/SVG/XMP firewall.

Pure Python stdlib (+0 B L1 budget). Reuses shared/scripts/xml_safe.py.
Supports workstation native-gpu and Cloud-VM CPU failover parity.
"""

from __future__ import annotations

import json
import re
import sys
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Iterable

try:
    import tomllib  # type: ignore[import-not-found]
except ModuleNotFoundError:  # pragma: no cover - Python 3.10 fallback
    tomllib = None  # type: ignore[assignment]

_SHARED_SCRIPTS = str(Path(__file__).resolve().parents[1] / "shared" / "scripts")
if _SHARED_SCRIPTS not in sys.path:
    sys.path.insert(0, _SHARED_SCRIPTS)
import xml_safe  # noqa: E402

MAX_XML_BYTES = 2 * 1024 * 1024  # 2 MiB hard cap

_FORBIDDEN_DECL_EXT_RE = re.compile(r"(?is)<\?\s*xml-(?:stylesheet|model)\b")
_XML_ENCODING_RE = re.compile(r'(?is)^\ufeff?<\?xml\b[^?]*encoding\s*=\s*["\']([^"\']+)["\']')
_FORBIDDEN_TAGS = frozenset(
    {
        "script",
        "foreignobject",
        "animate",
        "animatetransform",
        "animatemotion",
        "set",
        "mpath",
        "use",
        "image",
        "img",
        "source",
        "feimage",
        "include",
        "handler",
        "link",
        "meta",
        "applet",
        "frame",
        "frameset",
        "iframe",
        "object",
        "embed",
    }
)
_URI_ATTRS = frozenset(
    {
        "href",
        "src",
        "srcset",
        "imagesrcset",
        "ping",
        "base",
        "action",
        "formaction",
        "poster",
        "cite",
        "data",
        "codebase",
        "background",
        "longdesc",
    }
)
_EVENT_ATTR_RE = re.compile(r"^on[a-z]+$")
_STRIP_INVIS_RE = re.compile(r"[\x00-\x1f\x7f-\x9f\u00ad\u061c\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff]+")
_CSS_COMMENT_RE = re.compile(r"/\*.*?\*/", re.DOTALL)
_CSS_HEX_ESC_RE = re.compile(r"\\([0-9a-fA-F]{1,6})\s?")
_CSS_HEX2_ESC_RE = re.compile(r"\\([0-9a-fA-F]{2})")
_CSS_CHAR_ESC_RE = re.compile(r"\\(.)")
_WS_RE = re.compile(r"\s+")
_DANGEROUS_SCHEMES = ("javascript:", "vbscript:", "data:", "file:", "ftp://", "smb://", "blob:")
_DANGEROUS_TEXT_SCHEMES = (
    "javascript:",
    "vbscript:",
    "data:text/html",
    "data:image/svg+xml",
    "data:text/xml",
    "data:application/xhtml+xml",
    "data:text/javascript",
)
_CSS_RESOURCE_FUNC_RE = re.compile(r"(?:url|image-set|src)\(['\"]?(?:[a-z][a-z0-9+.-]*:|//|\\\\)")
_ANY_SCHEME_RE = re.compile(r"^[a-z][a-z0-9+.-]*:")

_UV_PKG_RE = re.compile(r"^\[\[package\]\]$")
_TOML_KV_RE = re.compile(r"""^(name|version)\s*=\s*(?:"([^"]+)"|'([^']+)')$""")
_REQ_PIN_RE = re.compile(
    r"^([A-Za-z0-9][A-Za-z0-9_.\-]*)(?:\[[^\]]*\])?\s*==\s*([A-Za-z0-9_.!+\-]+)(?:\s+--hash=\S+)*\s*(?:;|#|$)"
)
_FFMPEG_VER_RE = re.compile(r"ffmpeg\s+version\s+((?=[A-Za-z0-9_.\-+~:]*\d)[A-Za-z0-9_.\-+~:]+)", re.IGNORECASE)


@dataclass(frozen=True)
class WatchtowerFinding:
    purl: str
    cve_id: str
    event: str  # e.g. NEW_KEV, EPSS_SPIKE, RESOLVED
    ssvc_decision: str  # Act, Attend, Track*, Track
    waiver_expires_on: date | None = None


def _norm_pypi(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _norm_purl(purl: str) -> str:
    if purl.startswith("pkg:pypi/") and "@" in purl:
        prefix, version = purl[len("pkg:pypi/") :].rsplit("@", 1)
        return f"pkg:pypi/{_norm_pypi(prefix)}@{version}"
    if purl.startswith("pkg:npm/"):
        return re.sub(r"%40", "@", purl, count=1, flags=re.IGNORECASE)
    return purl


def _to_date(val: date | datetime) -> date:
    return val.date() if isinstance(val, datetime) else val


def _collect_v1_deps(deps: dict[str, object], purls: set[str]) -> None:
    for name, meta in deps.items():
        if not isinstance(meta, dict):
            continue
        version = meta.get("version")
        if isinstance(version, str) and version.strip():
            purls.add(f"pkg:npm/{name}@{version.strip()}")
        nested = meta.get("dependencies")
        if isinstance(nested, dict):
            _collect_v1_deps(nested, purls)


def extract_npm_purls_from_package_lock(lock_json_text: str) -> list[str]:
    """Extracts sorted pkg:npm/... PURLs from package-lock.json v2/v3 or v1.

    Scoped package names preserve literal `@scope/name` for repository contract parity;
    `evaluate_render_gate` normalizes `%40scope/name` and `@scope/name` identically.
    """
    data = json.loads(lock_json_text)
    if not isinstance(data, dict):
        raise ValueError("PACKAGE_LOCK_NOT_OBJECT")
    purls: set[str] = set()
    packages = data.get("packages")
    if isinstance(packages, dict):
        for pkg_path, meta in packages.items():
            if not pkg_path or not isinstance(meta, dict):
                continue
            raw_ver = meta.get("version")
            if not isinstance(raw_ver, str) or not raw_ver.strip():
                continue
            version = raw_ver.strip()
            raw_name = meta.get("name")
            name = raw_name.strip() if isinstance(raw_name, str) else ""
            if not name and "node_modules/" in pkg_path:
                name = pkg_path.rsplit("node_modules/", 1)[1].strip()
            if name:
                purls.add(f"pkg:npm/{name}@{version}")
    if not purls and isinstance(data.get("dependencies"), dict):
        _collect_v1_deps(data["dependencies"], purls)
    return sorted(purls)


def _strip_toml_code_line(line: str, quote_state: str | None) -> tuple[str, str | None]:
    """Strip TOML strings (single/double/triple-quoted) and comments; return structural tokens."""
    out: list[str] = []
    i = 0
    n = len(line)
    while i < n:
        if quote_state is not None:
            if quote_state in ('"""', "'''"):
                if line.startswith(quote_state, i):
                    out.append(quote_state)
                    i += 3
                    quote_state = None
                    continue
                i += 1
                continue
            ch = line[i]
            if quote_state == '"' and ch == "\\" and i + 1 < n:
                i += 2
                continue
            if ch == quote_state:
                out.append(ch)
                quote_state = None
            i += 1
            continue
        if line.startswith('"""', i) or line.startswith("'''", i):
            quote_state = line[i : i + 3]
            out.append(quote_state)
            i += 3
            continue
        ch = line[i]
        if ch == "#":
            break
        if ch in ('"', "'"):
            quote_state = ch
            out.append(ch)
            i += 1
            continue
        out.append(ch)
        i += 1
    return "".join(out), quote_state


def _extract_uv_lock_fallback(uv_lock_text: str) -> list[str]:
    """Quote- and multiline-aware TOML fallback scanner for Python 3.10."""
    purls: set[str] = set()
    in_pkg = False
    bracket_depth = 0
    quote_state: str | None = None
    name = ""
    version = ""
    for raw_line in uv_lock_text.splitlines():
        was_multiline = quote_state in ('"""', "'''")
        struct_line, quote_state = _strip_toml_code_line(raw_line, quote_state)
        if was_multiline:
            continue
        stripped_struct = struct_line.strip()
        if bracket_depth == 0 and _UV_PKG_RE.match(stripped_struct):
            if in_pkg and name and version:
                purls.add(f"pkg:pypi/{_norm_pypi(name)}@{version}")
            in_pkg = True
            name = ""
            version = ""
            continue
        if bracket_depth == 0 and stripped_struct.startswith("["):
            if in_pkg and name and version:
                purls.add(f"pkg:pypi/{_norm_pypi(name)}@{version}")
            in_pkg = False
            continue
        if in_pkg:
            if bracket_depth == 0 and quote_state is None:
                raw_uncommented = _uncomment_outside_quotes(raw_line).strip()
                m = _TOML_KV_RE.match(raw_uncommented)
                if m:
                    val = m.group(2) if m.group(2) is not None else m.group(3)
                    if m.group(1) == "name":
                        name = val
                    elif m.group(1) == "version":
                        version = val
                    continue
            bracket_depth = max(0, bracket_depth + stripped_struct.count("[") - stripped_struct.count("]"))
    if in_pkg and name and version:
        purls.add(f"pkg:pypi/{_norm_pypi(name)}@{version}")
    return sorted(purls)


def _uncomment_outside_quotes(line: str) -> str:
    in_q: str | None = None
    esc = False
    for i, ch in enumerate(line):
        if esc:
            esc = False
            continue
        if in_q == '"' and ch == "\\":
            esc = True
            continue
        if ch in ('"', "'"):
            if in_q == ch:
                in_q = None
            elif in_q is None:
                in_q = ch
        elif ch == "#" and in_q is None:
            return line[:i]
    return line


def extract_pypi_purls_from_uv_lock(uv_lock_text: str) -> list[str]:
    """Extracts sorted PEP-503-normalized pkg:pypi/... PURLs from uv.lock."""
    if tomllib is None:
        return _extract_uv_lock_fallback(uv_lock_text)
    purls: set[str] = set()
    parsed = tomllib.loads(uv_lock_text)
    pkgs = parsed.get("package", [])
    if isinstance(pkgs, list):
        for pkg in pkgs:
            if not isinstance(pkg, dict):
                continue
            name = pkg.get("name")
            version = pkg.get("version")
            if isinstance(name, str) and name.strip() and isinstance(version, str) and version.strip():
                purls.add(f"pkg:pypi/{_norm_pypi(name.strip())}@{version.strip()}")
    return sorted(purls)


def extract_pypi_purls_from_requirements(req_text: str) -> list[str]:
    """Extracts sorted pinned PEP-503-normalized pkg:pypi/... PURLs from requirements.txt."""
    logical_lines: list[str] = []
    buf = ""
    for raw in req_text.splitlines():
        s = raw.strip()
        if s.endswith("\\"):
            buf += s[:-1].rstrip() + " "
            continue
        logical_lines.append((buf + s).strip())
        buf = ""
    if buf.strip():
        logical_lines.append(buf.strip())

    purls: set[str] = set()
    for line in logical_lines:
        if not line or line.startswith(("#", "-")):
            continue
        m = _REQ_PIN_RE.match(line)
        if m:
            purls.add(f"pkg:pypi/{_norm_pypi(m.group(1))}@{m.group(2)}")
    return sorted(purls)


def extract_ffmpeg_purl(version_banner: str) -> str:
    """Extracts pkg:generic/ffmpeg@<version> from `ffmpeg -version` output."""
    m = _FFMPEG_VER_RE.search(version_banner)
    if not m:
        raise ValueError("FFMPEG_VERSION_NOT_FOUND")
    return f"pkg:generic/ffmpeg@{m.group(1)}"


def evaluate_render_gate(
    active_purls: Iterable[str],
    findings: Iterable[WatchtowerFinding],
    as_of: date | datetime,
) -> dict[str, object]:
    """Blocks studio render on active-toolchain NEW_KEV or SSVC Act without valid waiver.

    Date-granular contract: `datetime` inputs (including timezone-aware values) are compared
    via their calendar `.date()`. Findings marked RESOLVED are ignored individually; if another
    active NEW_KEV/Act finding exists for the same package, the gate fails closed.
    """
    as_of_date = _to_date(as_of)
    purl_set = {_norm_purl(p) for p in active_purls}
    blockers: list[str] = []
    waived: list[str] = []
    for f in findings:
        norm_purl = _norm_purl(f.purl)
        if norm_purl not in purl_set:
            continue
        event_norm = f.event.strip().upper()
        if event_norm == "RESOLVED":
            continue
        triggered = event_norm == "NEW_KEV" or f.ssvc_decision.strip().lower() == "act"
        if not triggered:
            continue
        if f.waiver_expires_on is not None and _to_date(f.waiver_expires_on) >= as_of_date:
            waived.append(f"{f.cve_id}:{norm_purl}")
        else:
            blockers.append(f"{f.cve_id}:{norm_purl}:{f.event}/{f.ssvc_decision}")
    return {
        "allowed": len(blockers) == 0,
        "blockers": sorted(blockers),
        "waived": sorted(waived),
    }


def _local_name(tag_or_attr: str) -> str:
    return tag_or_attr.rsplit("}", 1)[-1].lower()


def _decode_css_hex(match: re.Match[str]) -> str:
    code = int(match.group(1), 16)
    return chr(code) if 0 < code <= 0x10FFFF else ""


def _normalize_variants(text: str) -> tuple[str, ...]:
    base = _CSS_COMMENT_RE.sub("", _STRIP_INVIS_RE.sub("", text))
    full = _WS_RE.sub("", _CSS_CHAR_ESC_RE.sub(r"\1", _CSS_HEX_ESC_RE.sub(_decode_css_hex, base))).lower()
    hex2 = _WS_RE.sub("", _CSS_CHAR_ESC_RE.sub(r"\1", _CSS_HEX2_ESC_RE.sub(_decode_css_hex, base))).lower()
    return (full,) if hex2 == full else (full, hex2)


def _is_unsafe_uri_value(compact: str) -> bool:
    """Allowlist URI attrs: empty, #fragment, or relative path without scheme, '//', or '\\\\'."""
    if not compact:
        return False
    for token in compact.split(","):
        if not token or token.startswith("#"):
            continue
        if token.startswith(("//", "\\")):
            return True
        head = token.split("/", 1)[0].split("?", 1)[0].split("#", 1)[0]
        if ":" in head or _ANY_SCHEME_RE.match(token) or "://" in token:
            return True
    return False


def audit_xml_sidecar(xml_text: str) -> dict[str, object]:
    """Clean-room defusedxml-equivalent firewall for UTF-8 SVG/TTML/XML/XMP `str` assets."""
    if not isinstance(xml_text, str):
        raise TypeError("XML_INPUT_MUST_BE_STR")
    if len(xml_text) > MAX_XML_BYTES:
        raise ValueError("XML_SIZE_LIMIT_EXCEEDED")
    raw_bytes = xml_text.encode("utf-8")
    if len(raw_bytes) > MAX_XML_BYTES:
        raise ValueError("XML_SIZE_LIMIT_EXCEEDED")
    enc_m = _XML_ENCODING_RE.match(xml_text)
    if enc_m and enc_m.group(1).strip().lower() not in {"utf-8", "utf8", "us-ascii", "ascii"}:
        raise ValueError(f"XML_ENCODING_FORBIDDEN: {enc_m.group(1)}")
    try:
        xml_safe.check_xml_no_entities(xml_text)
    except xml_safe.XmlSecurityError as exc:
        raise ValueError(f"XML_DTD_OR_ENTITY_FORBIDDEN: {exc}") from exc
    if _FORBIDDEN_DECL_EXT_RE.search(xml_text):
        raise ValueError("XML_DTD_OR_ENTITY_FORBIDDEN")
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        raise ValueError(f"XML_MALFORMED: {exc}") from exc

    def _scan_elem(elem: ET.Element, in_style: bool) -> None:
        tag_local = _local_name(elem.tag)
        if tag_local in _FORBIDDEN_TAGS:
            raise ValueError(f"XML_ACTIVE_CONTENT_FORBIDDEN: tag={elem.tag}")
        style_here = in_style or tag_local == "style"
        for attr_name, attr_val in elem.attrib.items():
            local_attr = _local_name(attr_name)
            if _EVENT_ATTR_RE.match(local_attr) or local_attr == "srcdoc":
                raise ValueError(f"XML_ACTIVE_CONTENT_FORBIDDEN: attr={attr_name}")
            for compact in _normalize_variants(attr_val):
                if (
                    any(s in compact for s in _DANGEROUS_SCHEMES)
                    or _CSS_RESOURCE_FUNC_RE.search(compact)
                    or (local_attr in _URI_ATTRS and _is_unsafe_uri_value(compact))
                ):
                    raise ValueError(f"XML_ACTIVE_CONTENT_FORBIDDEN: uri={attr_name}")
        if elem.text:
            for compact_txt in _normalize_variants(elem.text):
                if style_here and ("@import" in compact_txt or _CSS_RESOURCE_FUNC_RE.search(compact_txt)):
                    raise ValueError("XML_ACTIVE_CONTENT_FORBIDDEN: style")
                if any(s in compact_txt for s in _DANGEROUS_TEXT_SCHEMES) or _CSS_RESOURCE_FUNC_RE.search(compact_txt):
                    raise ValueError("XML_ACTIVE_CONTENT_FORBIDDEN: text")
        for child in elem:
            _scan_elem(child, style_here)
            if child.tail:
                for compact_tail in _normalize_variants(child.tail):
                    if style_here and ("@import" in compact_tail or _CSS_RESOURCE_FUNC_RE.search(compact_tail)):
                        raise ValueError("XML_ACTIVE_CONTENT_FORBIDDEN: style")
                    if any(s in compact_tail for s in _DANGEROUS_TEXT_SCHEMES) or _CSS_RESOURCE_FUNC_RE.search(
                        compact_tail
                    ):
                        raise ValueError("XML_ACTIVE_CONTENT_FORBIDDEN: text")

    _scan_elem(root, False)
    return {"safe": True, "root_tag": root.tag, "byte_length": len(raw_bytes)}
