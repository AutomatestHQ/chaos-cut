#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Unit tests for scripts.wiki_bundle_and_vfs."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from wiki_bundle_and_vfs import (  # noqa: E402
    ClaimRecord,
    McpAssetSpec,
    WikiBundleError,
    compile_wiki_bundle,
    project_mcp_assets_fuse_free,
    sha256_hex,
    verify_claim_against_source,
)


class TestWikiBundleAndVfs(unittest.TestCase):
    def test_claim_quote_negation_and_keep_out(self) -> None:
        src = "Remotion builds never re-render unchanged SFX assets when mtime is preserved."
        ok_claim = ClaimRecord(
            claim_id="C1",
            source_name="notes.md",
            quote="never re-render unchanged SFX assets",
            statement="Cached assets never re-render when bytes match.",
        )
        self.assertEqual(verify_claim_against_source(ok_claim, src, keep_out_terms=["forbidden_term"]), [])

        flipped = ClaimRecord(
            claim_id="C2",
            source_name="notes.md",
            quote="never re-render unchanged SFX assets",
            statement="Assets always re-render on every build.",
        )
        self.assertIn("CLAIM_NEGATION_FLIP", verify_claim_against_source(flipped, src))

        bad_quote = ClaimRecord(
            claim_id="C3",
            source_name="notes.md",
            quote="this quote does not exist",
            statement="Made up claim.",
        )
        self.assertIn("CLAIM_QUOTE_NOT_VERBATIM", verify_claim_against_source(bad_quote, src))

        blocked = ClaimRecord(
            claim_id="C4",
            source_name="notes.md",
            quote="unchanged SFX assets",
            statement="Uses forbidden_term in output.",
        )
        self.assertTrue(
            any(e.startswith("KEEP_OUT_TERM_HIT:") for e in verify_claim_against_source(blocked, src, ["Forbidden_Term"]))
        )

    def test_fuse_free_asset_projection_and_mtime_cache(self) -> None:
        payload = b"RIFF....WAVE"
        digest = "sha256:" + sha256_hex(payload)
        asset = McpAssetSpec("sfx-whoosh", "sfx/whoosh.wav", digest, payload)

        with tempfile.TemporaryDirectory() as tmp:
            shelf = Path(tmp) / "shelf"
            written, cached = project_mcp_assets_fuse_free(shelf, [asset])
            self.assertEqual(len(written), 1)
            self.assertEqual(len(cached), 0)
            os.utime(written[0], (1700000000, 1700000000))

            written2, cached2 = project_mcp_assets_fuse_free(shelf, [asset])
            self.assertEqual(written2, [])
            self.assertEqual(len(cached2), 1)
            self.assertEqual(int(cached2[0].stat().st_mtime), 1700000000)

            bad = McpAssetSpec("sfx-bad", "sfx/bad.wav", "sha256:" + "0" * 64, payload)
            with self.assertRaises(WikiBundleError):
                project_mcp_assets_fuse_free(shelf, [bad])

            # Traversal and interior symlink components must fail closed.
            traversal = McpAssetSpec("sfx-esc", "../escape.wav", digest, payload)
            with self.assertRaisesRegex(WikiBundleError, "ASSET_PATH_UNSAFE"):
                project_mcp_assets_fuse_free(shelf, [traversal])

            outside = Path(tmp) / "outside"
            outside.mkdir()
            link_dir = shelf / "linked"
            os.symlink(outside, link_dir)
            via_link = McpAssetSpec("sfx-link", "linked/out.wav", digest, payload)
            with self.assertRaisesRegex(WikiBundleError, "SYMLINK_TARGET_FORBIDDEN"):
                project_mcp_assets_fuse_free(shelf, [via_link])

    def test_compile_wiki_bundle_creates_all_pillars_and_caches(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "bundle"
            raw = {"brief.md": "CPU failover works with zero FUSE dependency."}
            claims = [
                ClaimRecord(
                    claim_id="C1",
                    source_name="brief.md",
                    quote="zero FUSE dependency",
                    statement="Cloud-VM failover runs with zero FUSE dependency.",
                )
            ]
            notes = {"04_decisions": {"failover.md": "# CPU Failover\n"}}
            res1 = compile_wiki_bundle(root, raw, claims, notes)
            self.assertEqual(res1["fuse_required"], False)
            self.assertEqual(res1["written"], 3)
            self.assertEqual(res1["cached"], 0)
            self.assertTrue((root / "01_business-domain").is_dir())
            self.assertTrue((root / "02_product").is_dir())
            self.assertTrue((root / "03_technical").is_dir())
            self.assertTrue((root / "04_decisions" / "failover.md").is_file())

            res2 = compile_wiki_bundle(root, raw, claims, notes)
            self.assertEqual(res2["written"], 0)
            self.assertEqual(res2["cached"], 3)

            # Invalid claim fails closed without creating a partial bundle.
            bad_root = Path(tmp) / "bad-bundle"
            bad_claims = [ClaimRecord("C2", "brief.md", "missing quote", "bad")]
            with self.assertRaisesRegex(WikiBundleError, "CLAIM_VERIFICATION_FAILED"):
                compile_wiki_bundle(bad_root, raw, bad_claims, notes)
            self.assertFalse(bad_root.exists())


if __name__ == "__main__":
    unittest.main()
