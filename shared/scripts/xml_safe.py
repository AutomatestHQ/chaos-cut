#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""XXE-hardened XML reader refusing DOCTYPE and ENTITY declarations (#FFM-CUT-E1)."""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from pathlib import Path

XXE_ENTITY_DECLARATION_REFUSED = "XXE_ENTITY_DECLARATION_REFUSED"
MAX_XML_BYTES = 32 * 1024 * 1024

# Match <!DOCTYPE or <!ENTITY case-insensitively with optional internal whitespace.
_FORBIDDEN_DECL_RE = re.compile(r"<!\s*(?:DOCTYPE|ENTITY)\b", re.IGNORECASE)
_BARE_FCPXML_DOCTYPE_RE = re.compile(
    r"^\s*(?:<\?xml[^?]*\?>\s*)?<!DOCTYPE\s+fcpxml\s*>",
    re.IGNORECASE,
)


class XmlSecurityError(ValueError):
    """Raised when XML input contains forbidden DOCTYPE or ENTITY declarations."""

    def __init__(self, message: str, *, code: str = XXE_ENTITY_DECLARATION_REFUSED) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code


def _coerce_xml_text(xml_input: str | bytes | Path) -> str:
    if isinstance(xml_input, Path):
        size = xml_input.stat().st_size
        if size > MAX_XML_BYTES:
            raise XmlSecurityError(f"XML file exceeds {MAX_XML_BYTES} byte cap ({size} bytes)")
        raw = xml_input.read_bytes()
        return raw.decode("utf-8")
    if isinstance(xml_input, bytes):
        if len(xml_input) > MAX_XML_BYTES:
            raise XmlSecurityError(f"XML payload exceeds {MAX_XML_BYTES} byte cap ({len(xml_input)} bytes)")
        return xml_input.decode("utf-8")
    if isinstance(xml_input, str):
        if len(xml_input.encode("utf-8")) > MAX_XML_BYTES:
            raise XmlSecurityError(f"XML payload exceeds {MAX_XML_BYTES} byte cap")
        return xml_input
    raise TypeError(f"Expected str, bytes, or Path, got {type(xml_input).__name__}")


def check_xml_no_entities(xml_text: str) -> None:
    """Fail closed if XML contains any DOCTYPE or ENTITY declaration."""
    if "\x00" in xml_text:
        raise XmlSecurityError("NUL byte forbidden in XML payload")
    m = _FORBIDDEN_DECL_RE.search(xml_text)
    if m:
        raise XmlSecurityError(f"Refused forbidden XML declaration {m.group(0)!r}")


def read_xml_no_entities(xml_input: str | bytes | Path) -> ET.Element:
    """Parse XML strictly after refusing any DOCTYPE or ENTITY declarations."""
    text = _coerce_xml_text(xml_input)
    check_xml_no_entities(text)
    return ET.fromstring(text)


def read_fcpxml_no_entities(xml_input: str | bytes | Path) -> ET.Element:
    """Parse FCPXML safely: allows only a bare parameterless `<!DOCTYPE fcpxml>` before root, refusing all other DOCTYPE/ENTITY."""
    text = _coerce_xml_text(xml_input)
    m = _BARE_FCPXML_DOCTYPE_RE.match(text)
    if m:
        prefix = re.sub(r"<!DOCTYPE\s+fcpxml\s*>", "", m.group(0), count=1, flags=re.IGNORECASE)
        stripped = prefix + text[m.end() :]
    else:
        stripped = text
    check_xml_no_entities(stripped)
    return ET.fromstring(stripped)
