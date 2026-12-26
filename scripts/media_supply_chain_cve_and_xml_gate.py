#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Media & Remotion toolchain supply-chain CVE/KEV gate + XML/SVG/XMP firewall.

Pure Python stdlib (+0 B L1 budget). Reuses shared/scripts/xml_safe.py.
Supports ROG native-gpu and Cloud-VM CPU failover parity.
"""

from __future__ import annotations

import json
import re
import sys
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Iterable

_SHARED_SCRIPTS = str(Path(__file__).resolve().parents[1] / "shared" / "scripts")
if _SHARED_SCRIPTS not in sys.path:
    sys.path.insert(0, _SHARED_SCRIPTS)
import xml_safe  # noqa: E402

MAX_XML_BYTES = 2 * 1024 * 1024  # 2 MiB hard cap

_FORBIDDEN_DECL_EXT_RE = re.compile(
    r"(?is)<\?\s*xml-stylesheet\b|\b(SYSTEM|PUBLIC)\s+[\"']"
)
_FORBIDDEN_TAGS = frozenset({"script", "foreignobject", "iframe", "object", "embed"})
_EVENT_ATTR_RE = re.compile(r"^on[a-z]+$")
_DANGEROUS_URI_PREFIXES = ("javascript:", "vbscript:", "data:text/html", "data:image/svg+xml")
_DANGEROUS_URL_FUNC_RE = re.compile(r"url\((?:javascript|vbscript):")
_CONTROL_WS_RE = re.compile(r"[\s\x00-\x1f]+")

_UV_PKG_RE = re.compile(r"^\[\[package\]\]\s*$")
_TOML_KV_RE = re.compile(r'^(name|version)\s*=\s*"([^"]+)"\s*$')
_REQ_PIN_RE = re.compile(r"^([A-Za-z0-9_.\-]+)==([A-Za-z0-9_.\-+]+)")
_FFMPEG_VER_RE = re.compile(r"ffmpeg\s+version\s+([A-Za-z0-9_.\-]+)", re.IGNORECASE)


@dataclass(frozen=True)
class WatchtowerFinding:
    purl: str
    cve_id: str
    event: str  # e.g. NEW_KEV, EPSS_SPIKE, RESOLVED
    ssvc_decision: str  # Act, Attend, Track*, Track
    waiver_expires_on: date | None = None


def _collect_v1_deps(deps: dict[str, object], purls: set[str]) -> None:
    for name, meta in deps.items():
        if not isinstance(meta, dict):
            continue
        version = meta.get("version")
        if version:
            purls.add(f"pkg:npm/{name}@{version}")
        nested = meta.get("dependencies")
        if isinstance(nested, dict):
            _collect_v1_deps(nested, purls)


def extract_npm_purls_from_package_lock(lock_json_text: str) -> list[str]:
    """Extracts sorted pkg:npm/... PURLs from package-lock.json v2/v3 or v1."""
    data = json.loads(lock_json_text)
    purls: set[str] = set()
    packages = data.get("packages")
    if isinstance(packages, dict):
        for pkg_path, meta in packages.items():
            if not pkg_path or not isinstance(meta, dict):
                continue
            version = str(meta.get("version", "")).strip()
            if not version:
                continue
            name = str(meta.get("name", "")).strip()
            if not name and "node_modules/" in pkg_path:
                name = pkg_path.rsplit("node_modules/", 1)[1]
            if name:
                purls.add(f"pkg:npm/{name}@{version}")
    elif isinstance(data.get("dependencies"), dict):
        _collect_v1_deps(data["dependencies"], purls)
    return sorted(purls)


def extract_pypi_purls_from_uv_lock(uv_lock_text: str) -> list[str]:
    """Extracts sorted pkg:pypi/... PURLs from uv.lock."""
    purls: set[str] = set()
    in_pkg = False
    name = ""
    version = ""
    for line in uv_lock_text.splitlines():
        stripped = line.strip()
        if _UV_PKG_RE.match(stripped):
            if in_pkg and name and version:
                purls.add(f"pkg:pypi/{name.lower()}@{version}")
            in_pkg = True
            name = ""
            version = ""
            continue
        if stripped.startswith("["):
            if in_pkg and name and version:
                purls.add(f"pkg:pypi/{name.lower()}@{version}")
            in_pkg = False
            continue
        if in_pkg:
            m = _TOML_KV_RE.match(stripped)
            if m:
                if m.group(1) == "name":
                    name = m.group(2)
                elif m.group(1) == "version":
                    version = m.group(2)
    if in_pkg and name and version:
        purls.add(f"pkg:pypi/{name.lower()}@{version}")
    return sorted(purls)


def extract_pypi_purls_from_requirements(req_text: str) -> list[str]:
    """Extracts sorted pinned pkg:pypi/... PURLs from requirements.txt."""
    purls: set[str] = set()
    for line in req_text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith(("#", "-")):
            continue
        m = _REQ_PIN_RE.match(stripped)
        if m:
            purls.add(f"pkg:pypi/{m.group(1).lower()}@{m.group(2)}")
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
    as_of: date,
) -> dict[str, object]:
    """Blocks studio render on active-toolchain NEW_KEV or SSVC Act without valid waiver."""
    purl_set = set(active_purls)
    blockers: list[str] = []
    waived: list[str] = []
    for f in findings:
        if f.purl not in purl_set:
            continue
        event_norm = f.event.strip().upper()
        if event_norm == "RESOLVED":
            continue
        triggered = event_norm == "NEW_KEV" or f.ssvc_decision.strip().lower() == "act"
        if not triggered:
            continue
        if f.waiver_expires_on is not None and f.waiver_expires_on >= as_of:
            waived.append(f"{f.cve_id}:{f.purl}")
        else:
            blockers.append(f"{f.cve_id}:{f.purl}:{f.event}/{f.ssvc_decision}")
    return {
        "allowed": len(blockers) == 0,
        "blockers": sorted(blockers),
        "waived": sorted(waived),
    }


def _local_name(tag_or_attr: str) -> str:
    return tag_or_attr.rsplit("}", 1)[-1].lower()


def audit_xml_sidecar(xml_text: str) -> dict[str, object]:
    """Clean-room defusedxml-equivalent firewall for SVG/TTML/XML/XMP assets."""
    raw_bytes = xml_text.encode("utf-8")
    if len(raw_bytes) > MAX_XML_BYTES:
        raise ValueError("XML_SIZE_LIMIT_EXCEEDED")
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

    for elem in root.iter():
        if _local_name(elem.tag) in _FORBIDDEN_TAGS:
            raise ValueError(f"XML_ACTIVE_CONTENT_FORBIDDEN: tag={elem.tag}")
        for attr_name, attr_val in elem.attrib.items():
            local_attr = _local_name(attr_name)
            if _EVENT_ATTR_RE.match(local_attr):
                raise ValueError(f"XML_ACTIVE_CONTENT_FORBIDDEN: attr={attr_name}")
            compact = _CONTROL_WS_RE.sub("", attr_val).lower()
            if compact.startswith(_DANGEROUS_URI_PREFIXES) or _DANGEROUS_URL_FUNC_RE.search(compact):
                raise ValueError(f"XML_ACTIVE_CONTENT_FORBIDDEN: uri={attr_name}")

    return {"safe": True, "root_tag": root.tag, "byte_length": len(raw_bytes)}
