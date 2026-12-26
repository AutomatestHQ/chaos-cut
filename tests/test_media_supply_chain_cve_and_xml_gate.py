#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Unit tests for scripts.media_supply_chain_cve_and_xml_gate (stdlib unittest)."""

from __future__ import annotations

import json
import sys
import unittest
from datetime import date, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.media_supply_chain_cve_and_xml_gate import (  # noqa: E402
    MAX_XML_BYTES,
    WatchtowerFinding,
    audit_xml_sidecar,
    evaluate_render_gate,
    extract_ffmpeg_purl,
    extract_npm_purls_from_package_lock,
    extract_pypi_purls_from_requirements,
    extract_pypi_purls_from_uv_lock,
)


class TestMediaSupplyChainCveAndXmlGate(unittest.TestCase):
    def test_extract_lockfiles_and_ffmpeg(self) -> None:
        lock = json.dumps(
            {
                "lockfileVersion": 3,
                "packages": {
                    "": {"name": "chaos-cut", "version": "1.0.0"},
                    "node_modules/remotion": {"version": "4.0.210"},
                    "node_modules/@remotion/cli": {"version": "4.0.210"},
                    "node_modules/nullver": {"version": None},
                },
            }
        )
        self.assertEqual(
            extract_npm_purls_from_package_lock(lock),
            ["pkg:npm/@remotion/cli@4.0.210", "pkg:npm/remotion@4.0.210"],
        )

        lock_v2_fallback = json.dumps(
            {
                "lockfileVersion": 2,
                "packages": {},
                "dependencies": {
                    "remotion": {
                        "version": "4.0.200",
                        "dependencies": {"subpkg": {"version": "1.2.3"}, "bad": {"version": ""}},
                    }
                },
            }
        )
        self.assertEqual(
            extract_npm_purls_from_package_lock(lock_v2_fallback),
            ["pkg:npm/remotion@4.0.200", "pkg:npm/subpkg@1.2.3"],
        )
        with self.assertRaises(ValueError):
            extract_npm_purls_from_package_lock("[]")

        uv = """
[[package]] # inline comment
name = 'typing_extensions'
version = "4.12.2" # trailing comment
classifiers = [
  "a [nested]",
]

[[package]]
name = "Pillow"
version = "11.0.0"

[[package]]
name = "numpy"
version = "2.1.3"
"""
        self.assertEqual(
            extract_pypi_purls_from_uv_lock(uv),
            [
                "pkg:pypi/numpy@2.1.3",
                "pkg:pypi/pillow@11.0.0",
                "pkg:pypi/typing-extensions@4.12.2",
            ],
        )

        reqs = (
            "# comment\n"
            "pillow[webp] == 11.0.0 ; python_version >= '3.10'\n"
            "torch==1!2.0.0\n"
            "typing_extensions==4.12.2\n"
            "--index-url https://pypi.org/simple\n"
        )
        self.assertEqual(
            extract_pypi_purls_from_requirements(reqs),
            [
                "pkg:pypi/pillow@11.0.0",
                "pkg:pypi/torch@1!2.0.0",
                "pkg:pypi/typing-extensions@4.12.2",
            ],
        )
        self.assertEqual(
            extract_ffmpeg_purl("ffmpeg version 7.1-full_build Copyright (c) 2000-2024"),
            "pkg:generic/ffmpeg@7.1-full_build",
        )
        self.assertEqual(
            extract_ffmpeg_purl("ffmpeg version 7:6.1.1-3ubuntu5+esm1 Copyright (c) 2000-2024"),
            "pkg:generic/ffmpeg@7:6.1.1-3ubuntu5+esm1",
        )
        for bad_banner in ("no banner here", "ffmpeg version is not installed"):
            with self.assertRaises(ValueError):
                extract_ffmpeg_purl(bad_banner)

    def test_render_gate_blocking_pep503_and_waiver(self) -> None:
        purls = ["pkg:npm/remotion@4.0.210", "pkg:generic/ffmpeg@7.1-full_build", "pkg:pypi/typing_extensions@4.12.2"]
        as_of = date(2026, 12, 26)
        findings = [
            WatchtowerFinding("pkg:npm/remotion@4.0.210", "CVE-2026-1001", "NEW_KEV", "Act", None),
            WatchtowerFinding(
                "pkg:generic/ffmpeg@7.1-full_build",
                "CVE-2026-1002",
                "NEW_KEV",
                "Attend",
                datetime(2027, 1, 10, 12, 0),  # type: ignore[arg-type]
            ),
            WatchtowerFinding(
                "pkg:generic/ffmpeg@7.1-full_build",
                "CVE-2026-1003",
                "RESOLVED",
                "Act",
                None,
            ),
            WatchtowerFinding(
                "pkg:pypi/typing-extensions@4.12.2",
                "CVE-2026-1006",
                "NEW_KEV",
                "Act",
                None,
            ),
            WatchtowerFinding("pkg:npm/unused@1.0.0", "CVE-2026-1004", "NEW_KEV", "Act", None),
        ]
        result = evaluate_render_gate(purls, findings, as_of)
        self.assertFalse(result["allowed"])
        self.assertEqual(
            result["blockers"],
            [
                "CVE-2026-1001:pkg:npm/remotion@4.0.210:NEW_KEV/Act",
                "CVE-2026-1006:pkg:pypi/typing-extensions@4.12.2:NEW_KEV/Act",
            ],
        )
        self.assertEqual(result["waived"], ["CVE-2026-1002:pkg:generic/ffmpeg@7.1-full_build"])

        expired = [WatchtowerFinding("pkg:npm/remotion@4.0.210", "CVE-2026-1005", "EPSS_SPIKE", "Act", date(2026, 12, 25))]
        self.assertFalse(evaluate_render_gate(purls, expired, as_of)["allowed"])

    def test_xml_sidecar_firewall(self) -> None:
        good_svg = (
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10">'
            '<rect width="10" height="10" fill="url(#grad)"/></svg>'
        )
        self.assertTrue(audit_xml_sidecar(good_svg)["safe"])
        prose_ttml = '<tt><p>The SYSTEM "default" mode</p></tt>'
        self.assertTrue(audit_xml_sidecar(prose_ttml)["safe"])

        for bad in (
            '<!DOCTYPE svg [<!ENTITY x SYSTEM "file:///etc/passwd">]><svg/>',
            '<?xml version="1.0" encoding="UTF-16"?><svg/>',
            '<?xml-stylesheet type="text/xsl" href="evil.xsl"?><svg/>',
            "<svg><script>alert(1)</script></svg>",
            '<svg xmlns:s="http://www.w3.org/2000/svg"><s:script>alert(1)</s:script></svg>',
            "<svg><foreignObject><div/></foreignObject></svg>",
            '<svg><set attributeName="onload" to="alert(1)"/></svg>',
            '<svg><animate attributeName="href" values="ok;javascript:alert(1)"/></svg>',
            '<svg><use href="http://evil.example/x.svg#a"/></svg>',
            '<svg><filter><feImage href="https://evil.example/x.png"/></filter></svg>',
            '<root xmlns:xi="http://www.w3.org/2001/XInclude"><xi:include href="file:///etc/passwd"/></root>',
            '<svg><g srcdoc="&lt;script&gt;alert(1)&lt;/script&gt;"/></svg>',
            '<svg onload="alert(1)"/>',
            '<svg><a href="javascript:alert(1)">x</a></svg>',
            '<svg><a href="&#106;avascript:alert(1)">x</a></svg>',
            '<svg><a href="\ufeffjavascript:alert(1)">x</a></svg>',
            '<svg><a href="\u200bjavascript:alert(1)">x</a></svg>',
            '<svg><a href="\\6aavascript:alert(1)">x</a></svg>',
            '<svg><a href="data:text/html,<script/>">x</a></svg>',
            '<svg><a href="data:application/xhtml+xml,<html/>">x</a></svg>',
            '<svg><a href="https://evil.example/x">x</a></svg>',
            '<svg><rect style="fill:url(\'javascript:alert(1)\')"/></svg>',
            '<svg><rect style="fill:url(java/*x*/script:alert(1))"/></svg>',
            '<svg><rect style="fill:url(data:image/svg+xml,&lt;svg/&gt;)"/></svg>',
            '<svg><style>@import url("https://evil.example/x.css");</style></svg>',
            "<svg>\x00</svg>",
            "<svg>" + ("a" * MAX_XML_BYTES),
        ):
            with self.assertRaises(ValueError, msg=bad[:80]):
                audit_xml_sidecar(bad)


if __name__ == "__main__":
    unittest.main()
