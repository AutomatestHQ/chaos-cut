#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Media & Remotion toolchain supply-chain CVE/KEV gate + XML/SVG/XMP firewall.

Pure Python stdlib (+0 B L1 budget). Reuses shared/scripts/xml_safe.py.
Supports workstation native-gpu and Cloud-VM CPU failover parity.
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import re
import stat
import sys
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Iterable, Mapping
from urllib.parse import unquote

try:
    import tomllib  # type: ignore[import-not-found]
except ModuleNotFoundError:  # pragma: no cover - Python 3.10 fallback
    tomllib = None  # type: ignore[assignment]

_SHARED_SCRIPTS = str(Path(__file__).resolve().parents[1] / "shared" / "scripts")
if _SHARED_SCRIPTS not in sys.path:
    sys.path.insert(0, _SHARED_SCRIPTS)
import verify_models  # noqa: E402
import xml_safe  # noqa: E402

validate_safe_remote_url = verify_models.validate_safe_remote_url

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


_XML_EXTS = (".svg", ".ttml", ".xml", ".xmp")
_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
_LICENCE_CANDS = (
    "licences.md",
    "plan/licences.md",
    "docs/licences.md",
    "notes/licences.md",
    "pack/notes/licences.md",
    "output/licences.md",
    "output/delivery_staging/licences.md",
)


def audit_xml_file(path: Path) -> dict[str, object]:
    """Read and validate a regular non-symlink UTF-8 XML/SVG/TTML/XMP file with TOCTOU-safe open and pre-read size cap."""
    p = Path(path)
    try:
        fh, st = verify_models.open_regular_nofollow(p)
    except OSError as exc:
        if p.is_symlink():
            raise ValueError(f"XML_SYMLINK_FORBIDDEN: {p}") from exc
        raise ValueError(f"XML_FILE_UNAVAILABLE: {p}: {exc}") from exc
    with fh:
        if st.st_size > MAX_XML_BYTES:
            raise ValueError(f"XML_SIZE_LIMIT_EXCEEDED: {p} ({st.st_size} > {MAX_XML_BYTES})")
        raw = fh.read(MAX_XML_BYTES + 1)
    if len(raw) > MAX_XML_BYTES:
        raise ValueError(f"XML_SIZE_LIMIT_EXCEEDED: {p}")
    try:
        text = raw.decode("utf-8", errors="strict")
    except UnicodeDecodeError as exc:
        raise ValueError(f"XML_ENCODING_INVALID: {p}: {exc}") from exc
    res = audit_xml_sidecar(text)
    res["path"] = str(p)
    return res


def audit_xml_directory(root: Path, *, extensions: tuple[str, ...] = _XML_EXTS) -> dict[str, object]:
    """Audit all XML/SVG/TTML/XMP sidecars under `root` without following symlinks."""
    r = Path(root)
    if r.is_symlink() or not r.is_dir():
        return {"safe": False, "checked": [], "errors": [f"XML_DIR_INVALID: {r}"]}
    exts = tuple(e.lower() for e in extensions)
    checked: list[str] = []
    errors: list[str] = []
    for dirpath, dirnames, filenames in os.walk(r, followlinks=False):
        dp = Path(dirpath)
        for dname in list(dirnames):
            cand_d = dp / dname
            if cand_d.is_symlink():
                dirnames.remove(dname)
        for fname in sorted(filenames):
            if not fname.lower().endswith(exts):
                continue
            fp = dp / fname
            try:
                audit_xml_file(fp)
                checked.append(str(fp))
            except ValueError as exc:
                errors.append(f"{fp}: {exc}")
    return {"safe": len(errors) == 0, "checked": checked, "errors": errors}


_FORBIDDEN_NON_COMMERCIAL_WEIGHT_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("CodeFormer", re.compile(r"(?i)(?:^|[^a-z0-9])code[._ -]?former(?:v?\d|[^a-z0-9]|$)")),
    ("GFPGAN", re.compile(r"(?i)(?:^|[^a-z0-9])gfp[._ -]?gan(?:v?\d|[^a-z0-9]|$)")),
    ("BRIA RMBG", re.compile(r"(?i)(?:^|[^a-z0-9])(?:bria(?:ai)?[/_ .-]*rmbg|rmbg[._ -]?v?\d+(?:[._ -]?\d+)?)(?:v?\d|[^a-z0-9]|$)")),
    ("RVM", re.compile(r"(?i)(?:^|[^a-z0-9])(?:rvm|robust[._ -]?video[._ -]?matting)(?:v?\d|[^a-z0-9]|$)")),
    ("LBM", re.compile(r"(?i)(?:^|[^a-z0-9])lbm(?:v?\d|[^a-z0-9]|$)")),
    ("RelightVid", re.compile(r"(?i)(?:^|[^a-z0-9])relight[._ -]?vid(?:v?\d|[^a-z0-9]|$)")),
    ("UniRelight", re.compile(r"(?i)(?:^|[^a-z0-9])uni[._ -]?relight(?:v?\d|[^a-z0-9]|$)")),
    ("V-Express", re.compile(r"(?i)(?:^|[^a-z0-9])v[._ -]?express(?:v?\d|[^a-z0-9]|$)")),
)
_MAX_MANIFEST_JSON_BYTES = 8 * 1024 * 1024


def match_forbidden_non_commercial_weight(value: object) -> str | None:
    """Return canonical forbidden model family if `value` references a banned non-commercial weight."""
    if not isinstance(value, str) or not value.strip():
        return None
    decoded = value
    for _ in range(8):
        nxt = unquote(decoded)
        if nxt == decoded:
            break
        decoded = nxt
    norm = verify_models.normalize_spdx(decoded)
    for label, pat in _FORBIDDEN_NON_COMMERCIAL_WEIGHT_PATTERNS:
        if pat.search(norm):
            return label
    return None


def _read_json_nofollow(path: Path) -> object:
    fh, st = verify_models.open_regular_nofollow(path)
    with fh:
        if st.st_size > _MAX_MANIFEST_JSON_BYTES:
            raise ValueError(f"JSON file exceeds {_MAX_MANIFEST_JSON_BYTES} B cap: {path}")
        raw = fh.read(_MAX_MANIFEST_JSON_BYTES + 1)
    if len(raw) > _MAX_MANIFEST_JSON_BYTES:
        raise ValueError(f"JSON file exceeds {_MAX_MANIFEST_JSON_BYTES} B cap: {path}")
    return json.loads(raw.decode("utf-8"))


def _scan_strings_for_forbidden(obj: object, prefix: str, errors: list[str]) -> None:
    if isinstance(obj, str):
        hit = match_forbidden_non_commercial_weight(obj)
        if hit is not None:
            errors.append(f"{prefix}: forbidden non-commercial weight {hit!r} detected in {obj!r}")
    elif isinstance(obj, Mapping):
        for k, v in obj.items():
            ks = str(k)
            khit = match_forbidden_non_commercial_weight(ks)
            if khit is not None:
                errors.append(f"{prefix}.{ks}: forbidden non-commercial weight {khit!r}")
            _scan_strings_for_forbidden(v, f"{prefix}.{ks}", errors)
    elif isinstance(obj, list):
        for idx, item in enumerate(obj):
            _scan_strings_for_forbidden(item, f"{prefix}[{idx}]", errors)


def audit_manifest_completeness(manifest_path: Path, *, _parsed: object | None = None) -> list[str]:
    """Enforce SHA-256 completeness, positive byte size, source provenance, and zero non-commercial weights."""
    if _parsed is None:
        try:
            mdata = _read_json_nofollow(manifest_path)
        except (OSError, ValueError) as exc:
            return [f"manifest unreadable ({manifest_path}): {exc}"]
    else:
        mdata = _parsed
    if not isinstance(mdata, dict) or not isinstance(mdata.get("models"), dict) or not mdata["models"]:
        return [f"manifest malformed or empty ({manifest_path}): 'models' must be a non-empty object"]

    errors: list[str] = []
    for name, entry in mdata["models"].items():
        if not isinstance(entry, dict):
            errors.append(f"{name}: manifest entry must be an object")
            continue
        if not verify_models.is_valid_sha256(entry.get("sha256")):
            errors.append(f"{name}: incomplete manifest entry missing valid 64-hex sha256")
        raw_bytes = entry.get("bytes")
        if isinstance(raw_bytes, bool) or not isinstance(raw_bytes, int) or raw_bytes <= 0:
            errors.append(f"{name}: incomplete manifest entry missing positive integer bytes ({raw_bytes!r})")
        has_repo = isinstance(entry.get("repo"), str) and bool(entry["repo"].strip())
        has_file = isinstance(entry.get("file"), str) and bool(entry["file"].strip())
        has_url = isinstance(entry.get("url"), str) and bool(entry["url"].strip())
        if not ((has_repo and has_file) or has_url):
            errors.append(f"{name}: incomplete manifest entry requires either (repo + file) or url")
        hit_name = match_forbidden_non_commercial_weight(name)
        if hit_name is not None:
            errors.append(f"{name}: forbidden non-commercial weight {hit_name!r} detected in name={name!r}")
        _scan_strings_for_forbidden(entry, f"{name}", errors)
    return errors


def audit_model_supply_chain(
    manifest_path: Path | None,
    allowlist_path: Path | None,
    weight_files: Mapping[str, Path] | None = None,
    strict_pins: bool = False,
) -> dict[str, object]:
    """Delegate manifest, allowlist, URL, completeness, and optional local weight checks to verify_models + voice_weights_firewall."""
    import verify_models  # noqa: E402
    import voice_weights_firewall  # noqa: E402

    errors: list[str] = []
    checked: list[str] = []

    if manifest_path is not None:
        errors.extend(verify_models.audit_manifest(manifest_path, allowlist_path, strict_pins=strict_pins))
        try:
            mdata = _read_json_nofollow(manifest_path)
        except (OSError, ValueError) as exc:
            errors.append(f"manifest unreadable ({manifest_path}): {exc}")
            mdata = None
        if mdata is not None:
            errors.extend(audit_manifest_completeness(manifest_path, _parsed=mdata))
        if isinstance(mdata, dict) and isinstance(mdata.get("models"), dict):
            for name, entry in mdata["models"].items():
                if isinstance(entry, dict) and entry.get("url") is not None:
                    try:
                        validate_safe_remote_url(str(entry["url"]))
                    except ValueError as exc:
                        errors.append(f"{name}: unsafe manifest url {entry.get('url')!r}: {exc}")

    if allowlist_path is not None:
        errors.extend(voice_weights_firewall.audit_allowlist(allowlist_path, strict_pins=strict_pins))
        try:
            adata = _read_json_nofollow(allowlist_path)
        except (OSError, ValueError):
            adata = None
        if isinstance(adata, dict) and isinstance(adata.get("allowed"), dict):
            _scan_strings_for_forbidden(adata["allowed"], "allowlist.allowed", errors)

    if weight_files:
        if manifest_path is None:
            errors.append("--verify-weight requires --manifest")
        else:
            for name, fpath in weight_files.items():
                ok, msg = verify_models.verify_file(name, fpath, manifest_path=manifest_path)
                if ok:
                    checked.append(f"{name}={fpath}")
                else:
                    errors.append(msg)

    return {"ok": len(errors) == 0, "errors": errors, "checked_weights": checked}


def _sha256_file(path: Path) -> str:
    digest, _ = verify_models.sha256_regular_nofollow(path)
    return digest


def _safe_pack_path(root: Path, rel: str) -> tuple[Path | None, str | None]:
    raw = str(rel or "").strip()
    if not raw:
        return None, "empty path"
    rp = Path(raw)
    if rp.is_absolute() or ".." in rp.parts:
        return None, f"path traversal or absolute path refused: {raw!r}"
    cand = root / rp
    cur = root
    for part in rp.parts:
        cur = cur / part
        if cur.is_symlink():
            return None, f"refusing symlink path component: {raw!r}"
    try:
        if not cand.resolve(strict=False).is_relative_to(root.resolve(strict=False)):
            return None, f"path escapes pack root: {raw!r}"
    except (OSError, ValueError):
        return None, f"invalid path: {raw!r}"
    return cand, None


def _find_licences_md(pack_dir: Path) -> Path | None:
    roots = [pack_dir]
    if (pack_dir / "pack").is_dir():
        roots.append(pack_dir / "pack")
    for root in roots:
        for rel in _LICENCE_CANDS:
            cand, err = _safe_pack_path(root, rel)
            if err or cand is None:
                continue
            if cand.is_file() and not cand.is_symlink():
                return cand
    return None


def _strip_licences_md(text: str) -> str:
    """Remove HTML comments, markdown headings, and blank lines before provenance token matching."""
    no_comments = re.sub(r"<!--.*?-->", "", text, flags=re.DOTALL)
    lines = []
    for ln in no_comments.splitlines():
        s = ln.strip()
        if not s or s.startswith("#"):
            continue
        lines.append(s.lower())
    return "\n".join(lines)


def _asset_logged_in_licences(item: Mapping[str, object], lic_lc: str) -> bool:
    tokens: list[str] = []
    for k in ("id", "file", "path", "source_url"):
        val = item.get(k)
        if isinstance(val, str) and val.strip():
            vs = val.strip()
            tokens.append(vs)
            if "/" in vs:
                tokens.append(vs.rstrip("/").rsplit("/", 1)[-1])
    for tok in tokens:
        tl = tok.lower()
        if len(tl) < 3:
            continue
        if re.search(r"(?<![a-z0-9_./-])" + re.escape(tl) + r"(?![a-z0-9_./-])", lic_lc):
            return True
    return False


def _audit_pack_dir(pack_dir: Path) -> list[str]:
    repo_root = Path(__file__).resolve().parents[1]
    for sub in (
        "shared/scripts",
        "skills/episode-pack-contract/scripts",
        "skills/asset-licences-log/scripts",
    ):
        p = str(repo_root / sub)
        if p not in sys.path:
            sys.path.insert(0, p)
    import pack_check  # noqa: E402
    import pack_spdx_firewall  # noqa: E402
    import validate_licences  # noqa: E402

    errors: list[str] = []
    if not pack_dir.is_dir():
        return [f"pack_dir does not exist: {pack_dir}"]
    lic_path = _find_licences_md(pack_dir)
    if lic_path is None:
        return [f"missing required licences.md in {pack_dir}"]
    prob = pack_check._content_problem("bgm_and_licences", lic_path)
    if prob:
        errors.append(f"licences.md invalid: {prob}")
    try:
        fh_lic, _ = verify_models.open_regular_nofollow(lic_path)
        with fh_lic:
            lic_lc = _strip_licences_md(fh_lic.read().decode("utf-8", errors="ignore"))
    except OSError as exc:
        return errors + [f"licences.md unreadable ({lic_path}): {exc}"]

    mp = next(
        (
            cand
            for rel in ("data/publish_manifest.json", "publish_manifest.json")
            for cand, perr in [_safe_pack_path(pack_dir, rel)]
            if not perr and cand is not None and cand.is_file()
        ),
        None,
    )
    if mp is None:
        return errors + [f"missing required publish_manifest.json in {pack_dir}"]
    try:
        fh_mp, _ = verify_models.open_regular_nofollow(mp)
        with fh_mp:
            manifest = json.loads(fh_mp.read().decode("utf-8"))
    except (OSError, ValueError) as exc:
        return errors + [f"publish_manifest unreadable ({mp}): {exc}"]
    if not isinstance(manifest, dict):
        return errors + [f"publish_manifest root must be an object ({mp})"]
    rights = manifest.get("rights") if isinstance(manifest.get("rights"), dict) else {}

    def _check_item_list(items_raw: object, section: str, *, default_fair_use: bool) -> None:
        items = items_raw if isinstance(items_raw, list) else []
        fw_rows: list[dict[str, object]] = []
        for i, item in enumerate(items, 1):
            if not isinstance(item, dict):
                errors.append(f"rights.{section}[{i}] must be an object")
                continue
            label = str(item.get("file") or item.get("id") or i)
            if not _asset_logged_in_licences(item, lic_lc):
                errors.append(f"rights.{section}[{i}] ({label}) missing provenance entry in licences.md")
            errors.extend(validate_licences.check_asset(pack_dir, item))
            row = dict(item)
            if not (row.get("licence") or row.get("license")):
                prov = row.get("provenance")
                if isinstance(prov, str) and prov.strip():
                    row["licence"] = prov.strip()
                elif default_fair_use:
                    row["licence"] = "fair-use"
            fw_rows.append(row)

            safe_fp: Path | None = None
            raw_file = item.get("file")
            if isinstance(raw_file, str) and raw_file.strip():
                safe_fp, fp_err = _safe_pack_path(pack_dir, raw_file)
                if fp_err:
                    errors.append(f"rights.{section}[{i}] unsafe file path: {fp_err}")
                    safe_fp = None
                elif not safe_fp.is_file():
                    errors.append(f"rights.{section}[{i}] missing or non-regular file: {raw_file!r}")
                    safe_fp = None
            sha_val = item.get("sha256")
            if sha_val is not None:
                if not isinstance(sha_val, str) or not _HEX64_RE.match(sha_val.strip().lower()):
                    errors.append(f"rights.{section}[{i}] invalid sha256 format: {sha_val!r}")
                elif safe_fp is None:
                    errors.append(f"rights.{section}[{i}] cannot verify sha256: file missing or unsafe ({raw_file!r})")
                else:
                    try:
                        got = _sha256_file(safe_fp)
                    except OSError as exc:
                        errors.append(f"rights.{section}[{i}] unreadable file {raw_file!r}: {exc}")
                    else:
                        if not hmac.compare_digest(got.lower(), sha_val.strip().lower()):
                            errors.append(f"rights.{section}[{i}] sha256 mismatch for {raw_file}")
        if fw_rows:
            errors.extend(pack_spdx_firewall.audit(fw_rows))

    _check_item_list(rights.get("audio_assets"), "audio_assets", default_fair_use=False)
    _check_item_list(rights.get("broll_clips"), "broll_clips", default_fair_use=True)
    return errors


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--manifest", type=Path, default=None, help="Path to models-manifest.json")
    ap.add_argument("--allowlist", type=Path, default=None, help="Path to model-weights-allowlist.json")
    ap.add_argument("--strict-pins", action="store_true", help="Require 40-hex commit pins for repos/allowlist entries")
    ap.add_argument("--verify-weight", action="append", default=[], metavar="NAME=PATH", help="Verify local weight file against manifest")
    ap.add_argument("--xml", action="append", default=[], type=Path, metavar="PATH", help="XML/SVG/TTML/XMP file or directory to audit")
    ap.add_argument("--pack-dir", type=Path, default=None, help="Episode pack directory to audit licences.md + publish_manifest provenance")
    ap.add_argument("--findings", type=Path, default=None, help="JSON list of WatchtowerFinding objects")
    ap.add_argument("--purls", type=Path, default=None, help="JSON list of active PURL strings")
    ap.add_argument("--as-of", default=None, help="ISO date (YYYY-MM-DD) for waiver expiry evaluation")
    ap.add_argument("--json", action="store_true", help="Emit JSON summary")
    args = ap.parse_args(argv)

    if not any((args.manifest, args.allowlist, args.verify_weight, args.xml, args.pack_dir, args.findings, args.purls)):
        ap.print_help(sys.stderr)
        return 2

    weight_files: dict[str, Path] = {}
    for spec in args.verify_weight:
        if "=" not in spec:
            print(f"ERROR: --verify-weight expects NAME=PATH, got {spec!r}", file=sys.stderr)
            return 2
        name, raw_path = spec.split("=", 1)
        if not name.strip() or not raw_path.strip():
            print(f"ERROR: invalid --verify-weight spec {spec!r}", file=sys.stderr)
            return 2
        weight_files[name.strip()] = Path(raw_path.strip())

    errors: list[str] = []
    report: dict[str, object] = {"ok": True, "errors": errors}

    if args.manifest is not None or args.allowlist is not None or weight_files:
        sc = audit_model_supply_chain(args.manifest, args.allowlist, weight_files=weight_files, strict_pins=args.strict_pins)
        report["supply_chain"] = sc
        errors.extend(sc["errors"])  # type: ignore[arg-type]

    xml_checked: list[str] = []
    for xp in args.xml:
        if xp.is_dir():
            res = audit_xml_directory(xp)
            xml_checked.extend(res["checked"])  # type: ignore[arg-type]
            errors.extend(res["errors"])  # type: ignore[arg-type]
        else:
            try:
                audit_xml_file(xp)
                xml_checked.append(str(xp))
            except ValueError as exc:
                errors.append(f"{xp}: {exc}")
    if args.xml:
        report["xml_checked"] = xml_checked

    if args.pack_dir is not None:
        pack_errs = _audit_pack_dir(args.pack_dir)
        report["pack_errors"] = pack_errs
        errors.extend(pack_errs)

    if args.findings is not None or args.purls is not None:
        if args.findings is None or args.purls is None:
            print("ERROR: --findings and --purls must be provided together", file=sys.stderr)
            return 2
        try:
            as_of_d = date.fromisoformat(args.as_of) if args.as_of else date.today()
            purls_raw = json.loads(args.purls.read_text(encoding="utf-8"))
            findings_raw = json.loads(args.findings.read_text(encoding="utf-8"))
            if not isinstance(purls_raw, list) or not isinstance(findings_raw, list):
                raise ValueError("purls and findings JSON roots must be lists")
            findings_objs = [
                WatchtowerFinding(
                    purl=str(item["purl"]),
                    cve_id=str(item["cve_id"]),
                    event=str(item["event"]),
                    ssvc_decision=str(item["ssvc_decision"]),
                    waiver_expires_on=date.fromisoformat(item["waiver_expires_on"]) if item.get("waiver_expires_on") else None,
                )
                for item in findings_raw
            ]
        except (OSError, ValueError, KeyError, TypeError) as exc:
            print(f"ERROR: invalid --findings/--purls input: {exc}", file=sys.stderr)
            return 2
        gate_res = evaluate_render_gate([str(p) for p in purls_raw], findings_objs, as_of_d)
        report["cve_gate"] = gate_res
        if not gate_res["allowed"]:
            errors.extend(f"CVE_BLOCKER: {b}" for b in gate_res["blockers"])  # type: ignore[union-attr]

    report["ok"] = len(errors) == 0
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        for e in errors:
            print(f"FAIL {e}", file=sys.stderr)
        print("PASS supply-chain gate" if report["ok"] else f"FAIL supply-chain gate ({len(errors)} error(s))")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
