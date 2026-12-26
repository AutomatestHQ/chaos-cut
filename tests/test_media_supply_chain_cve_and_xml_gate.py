#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Unit tests for scripts.media_supply_chain_cve_and_xml_gate (stdlib unittest)."""

from __future__ import annotations

import json
import sys
import unittest
from datetime import date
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
                },
            }
        )
        self.assertEqual(
            extract_npm_purls_from_package_lock(lock),
            ["pkg:npm/@remotion/cli@4.0.210", "pkg:npm/remotion@4.0.210"],
        )

        lock_v1 = json.dumps(
            {
                "lockfileVersion": 1,
                "dependencies": {
                    "remotion": {
                        "version": "4.0.200",
                        "dependencies": {"subpkg": {"version": "1.2.3"}},
                    }
                },
            }
        )
        self.assertEqual(
            extract_npm_purls_from_package_lock(lock_v1),
            ["pkg:npm/remotion@4.0.200", "pkg:npm/subpkg@1.2.3"],
        )

        uv = """
[[package]]
name = "Pillow"
version = "11.0.0"

[[package]]
name = "numpy"
version = "2.1.3"
"""
        self.assertEqual(
            extract_pypi_purls_from_uv_lock(uv),
            ["pkg:pypi/numpy@2.1.3", "pkg:pypi/pillow@11.0.0"],
        )

        reqs = "# comment\nscipy==1.14.1\n--index-url https://pypi.org/simple\n"
        self.assertEqual(extract_pypi_purls_from_requirements(reqs), ["pkg:pypi/scipy@1.14.1"])
        self.assertEqual(
            extract_ffmpeg_purl("ffmpeg version 7.1-full_build Copyright (c) 2000-2024"),
            "pkg:generic/ffmpeg@7.1-full_build",
        )
        with self.assertRaises(ValueError):
            extract_ffmpeg_purl("no banner here")

    def test_render_gate_blocking_and_waiver(self) -> None:
        purls = ["pkg:npm/remotion@4.0.210", "pkg:generic/ffmpeg@7.1-full_build"]
        as_of = date(2026, 12, 26)
        findings = [
            WatchtowerFinding("pkg:npm/remotion@4.0.210", "CVE-2026-1001", "NEW_KEV", "Act", None),
            WatchtowerFinding(
                "pkg:generic/ffmpeg@7.1-full_build",
                "CVE-2026-1002",
                "NEW_KEV",
                "Attend",
                date(2027, 1, 10),
            ),
            WatchtowerFinding(
                "pkg:generic/ffmpeg@7.1-full_build",
                "CVE-2026-1003",
                "RESOLVED",
                "Act",
                None,
            ),
            WatchtowerFinding(
                "pkg:npm/unused@1.0.0",
                "CVE-2026-1004",
                "NEW_KEV",
                "Act",
                None,
            ),
        ]
        result = evaluate_render_gate(purls, findings, as_of)
        self.assertFalse(result["allowed"])
        self.assertEqual(result["blockers"], ["CVE-2026-1001:pkg:npm/remotion@4.0.210:NEW_KEV/Act"])
        self.assertEqual(result["waived"], ["CVE-2026-1002:pkg:generic/ffmpeg@7.1-full_build"])

        expired = [WatchtowerFinding("pkg:npm/remotion@4.0.210", "CVE-2026-1005", "EPSS_SPIKE", "Act", date(2026, 12, 25))]
        self.assertFalse(evaluate_render_gate(purls, expired, as_of)["allowed"])

    def test_xml_sidecar_firewall(self) -> None:
        good_svg = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><rect width="10" height="10"/></svg>'
        self.assertTrue(audit_xml_sidecar(good_svg)["safe"])

        for bad in (
            '<!DOCTYPE svg [<!ENTITY x SYSTEM "file:///etc/passwd">]><svg/>',
            '<?xml-stylesheet type="text/xsl" href="evil.xsl"?><svg/>',
            "<svg><script>alert(1)</script></svg>",
            '<svg xmlns:s="http://www.w3.org/2000/svg"><s:script>alert(1)</s:script></svg>',
            "<svg><foreignObject><div/></foreignObject></svg>",
            '<svg onload="alert(1)"/>',
            '<svg><a href="javascript:alert(1)">x</a></svg>',
            '<svg><a href="&#106;avascript:alert(1)">x</a></svg>',
            '<svg><image href="data:text/html,<script/>"/></svg>',
            '<svg><image href="data:image/svg+xml,<svg/>"/></svg>',
            '<svg><rect style="fill:url(javascript:alert(1))"/></svg>',
            "<svg>\x00</svg>",
            "<svg>" + ("a" * MAX_XML_BYTES),
        ):
            with self.assertRaises(ValueError, msg=bad[:80]):
                audit_xml_sidecar(bad)


if __name__ == "__main__":
    unittest.main()
