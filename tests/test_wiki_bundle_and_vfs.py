#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Unit tests for scripts.wiki_bundle_and_vfs."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.wiki_bundle_and_vfs import (  # noqa: E402
    ClaimRecord,
    McpAssetSpec,
    WikiBundleError,
    compile_wiki_bundle,
    ensure_bundle_layout,
    load_keep_out_terms,
    main,
    project_mcp_assets_fuse_free,
    sha256_hex,
    verify_claim_against_source,
    write_if_bytes_changed,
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
            statement="Uses for\u200bbidden_term in output.",
        )
        self.assertTrue(
            any(e.startswith("KEEP_OUT_TERM_HIT:") for e in verify_claim_against_source(blocked, src, ["Forbidden_Term"]))
        )
        zw_split = ClaimRecord(
            claim_id="C5",
            source_name="notes.md",
            quote="unchanged SFX assets",
            statement="Contains secret\u200bembargo leak.",
        )
        self.assertTrue(
            any(e.startswith("KEEP_OUT_TERM_HIT:") for e in verify_claim_against_source(zw_split, src, ["secret embargo"]))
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

            # Duplicate paths, prefix collisions, traversal, symlink components, and ENOTDIR fail closed.
            with self.assertRaisesRegex(WikiBundleError, "ASSET_PATH_DUPLICATE"):
                project_mcp_assets_fuse_free(shelf, [asset, asset])
            with self.assertRaisesRegex(WikiBundleError, "ASSET_PATH_COLLISION"):
                project_mcp_assets_fuse_free(
                    shelf,
                    [McpAssetSpec("a", "col", digest, payload), McpAssetSpec("b", "col/sub.wav", digest, payload)],
                )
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

            file_blocker = shelf / "file_not_dir"
            file_blocker.write_bytes(b"x")
            with self.assertRaisesRegex(WikiBundleError, "NON_DIRECTORY_COMPONENT"):
                project_mcp_assets_fuse_free(shelf, [McpAssetSpec("nd", "file_not_dir/a.wav", digest, payload)])

            # Symlink shelf root and standalone write_if_bytes_changed symlink target rejected.
            sym_root = Path(tmp) / "sym_shelf"
            os.symlink(outside, sym_root)
            with self.assertRaisesRegex(WikiBundleError, "SYMLINK_TARGET_FORBIDDEN"):
                project_mcp_assets_fuse_free(sym_root, [asset])
            sym_file = shelf / "sym.wav"
            os.symlink(outside / "target", sym_file)
            with self.assertRaisesRegex(WikiBundleError, "SYMLINK_TARGET_FORBIDDEN"):
                write_if_bytes_changed(sym_file, b"data")
            # Trailing newline paths/digests and standalone trusted_root traversal must fail closed.
            with self.assertRaisesRegex(WikiBundleError, "ASSET_PATH_UNSAFE"):
                project_mcp_assets_fuse_free(shelf, [McpAssetSpec("nl", "sfx/a.wav\n", digest, payload)])
            with self.assertRaisesRegex(WikiBundleError, "ASSET_DIGEST_INVALID"):
                project_mcp_assets_fuse_free(shelf, [McpAssetSpec("nlh", "sfx/a.wav", digest + "\n", payload)])
            with self.assertRaisesRegex(WikiBundleError, "ASSET_PATH_UNSAFE"):
                write_if_bytes_changed(shelf / "a" / ".." / ".." / "esc.wav", b"x", trusted_root=shelf)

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

            # Invalid claim, duplicate claim_id, keep-out in raw/pillar, and symlink root fail closed.
            bad_root = Path(tmp) / "bad-bundle"
            bad_claims = [ClaimRecord("C2", "brief.md", "missing quote", "bad")]
            with self.assertRaisesRegex(WikiBundleError, "CLAIM_VERIFICATION_FAILED"):
                compile_wiki_bundle(bad_root, raw, bad_claims, notes)
            self.assertFalse(bad_root.exists())

            with self.assertRaisesRegex(WikiBundleError, "DUPLICATE_CLAIM_ID"):
                compile_wiki_bundle(bad_root, raw, [claims[0], claims[0]], notes)
            with self.assertRaisesRegex(WikiBundleError, "KEEP_OUT_TERM_HIT"):
                compile_wiki_bundle(bad_root, {"a.md": "secret embargo phrase"}, [], {}, keep_out_terms=["embargo"])
            with self.assertRaisesRegex(WikiBundleError, "KEEP_OUT_TERM_HIT"):
                compile_wiki_bundle(
                    bad_root, raw, claims, {"04_decisions": {"x.md": "leaks embargo"}}, keep_out_terms=["embargo"]
                )
            with self.assertRaisesRegex(WikiBundleError, "WIKI_PILLAR_INVALID"):
                compile_wiki_bundle(bad_root, raw, claims, {"99_bad": {"x.md": "no"}})
            with self.assertRaisesRegex(WikiBundleError, "INVALID_CLAIM_ID"):
                compile_wiki_bundle(bad_root, raw, [ClaimRecord("C1\ninjected", "brief.md", "zero FUSE dependency", "no")], notes)
            with self.assertRaisesRegex(WikiBundleError, "KEEP_OUT_TERM_HIT"):
                compile_wiki_bundle(bad_root, raw, claims, notes, keep_out_terms=["brief"])
            # Pre-existing symlink at claims/claims.md must fail closed before writing raw sources.
            sym_bundle_claims = Path(tmp) / "sym_claims_bundle"
            (sym_bundle_claims / "claims").mkdir(parents=True)
            os.symlink(root / "04_decisions" / "failover.md", sym_bundle_claims / "claims" / "claims.md")
            with self.assertRaisesRegex(WikiBundleError, "SYMLINK_TARGET_FORBIDDEN"):
                compile_wiki_bundle(sym_bundle_claims, raw, claims, notes)
            self.assertFalse((sym_bundle_claims / "sources" / "raw" / "brief.md").exists())

            ko_file = Path(tmp) / "keep-out.txt"
            ko_file.write_text("# comment\n  Embargoed \n", encoding="utf-8")
            self.assertEqual(load_keep_out_terms(ko_file), ["embargoed"])
            sym_bundle = Path(tmp) / "sym_bundle"
            os.symlink(root, sym_bundle)
            with self.assertRaisesRegex(WikiBundleError, "SYMLINK_TARGET_FORBIDDEN"):
                ensure_bundle_layout(sym_bundle)

    def test_cli_entrypoints(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "cli-bundle"
            out = io.StringIO()
            with redirect_stdout(out):
                rc = main(["ensure-layout", "--bundle-root", str(root)])
            self.assertEqual(rc, 0)
            payload = json.loads(out.getvalue())
            self.assertTrue(payload["ok"])
            self.assertFalse(payload["fuse_required"])
            self.assertTrue((root / "04_decisions").is_dir())

            src = Path(tmp) / "source.md"
            src.write_text("Zero FUSE dependency keeps CPU failover deterministic.", encoding="utf-8")
            out = io.StringIO()
            with redirect_stdout(out):
                rc = main([
                    "verify-claim",
                    "--source", str(src),
                    "--claim-id", "C1",
                    "--quote", "Zero FUSE dependency",
                    "--statement", "Zero FUSE dependency is preserved.",
                ])
            self.assertEqual(rc, 0)
            self.assertTrue(json.loads(out.getvalue())["ok"])

            out = io.StringIO()
            with redirect_stdout(out):
                rc = main([
                    "verify-claim",
                    "--source", str(src),
                    "--claim-id", "C2",
                    "--quote", "missing quote",
                    "--statement", "Unsupported claim.",
                ])
            self.assertEqual(rc, 1)
            self.assertIn("CLAIM_QUOTE_NOT_VERBATIM", json.loads(out.getvalue())["failures"])

            manifest = Path(tmp) / "manifest.json"
            manifest.write_text(json.dumps({
                "raw_sources": {"brief.md": "CPU failover works with zero FUSE dependency."},
                "claims": [{
                    "claim_id": "C1",
                    "source_name": "brief.md",
                    "quote": "zero FUSE dependency",
                    "statement": "CPU failover runs with zero FUSE dependency.",
                }],
                "pillar_notes": {"04_decisions": {"failover.md": "# Failover\n"}},
                "keep_out_terms": ["embargoed"],
            }), encoding="utf-8")
            out = io.StringIO()
            with redirect_stdout(out):
                rc = main(["compile", "--bundle-root", str(Path(tmp) / "compiled"), "--manifest", str(manifest)])
            self.assertEqual(rc, 0)
            self.assertEqual(json.loads(out.getvalue())["written"], 3)

            bad_manifest = Path(tmp) / "bad.json"
            bad_manifest.write_text('{"raw_sources": "not-a-dict"}', encoding="utf-8")
            err = io.StringIO()
            with redirect_stderr(err):
                rc = main(["compile", "--bundle-root", str(Path(tmp) / "bad-out"), "--manifest", str(bad_manifest)])
            self.assertEqual(rc, 2)

            sym_manifest = Path(tmp) / "sym.json"
            os.symlink(manifest, sym_manifest)
            out = io.StringIO()
            with redirect_stdout(out):
                rc = main(["compile", "--bundle-root", str(Path(tmp) / "sym-out"), "--manifest", str(sym_manifest)])
            self.assertEqual(rc, 1)
            self.assertEqual(json.loads(out.getvalue())["code"], "SYMLINK_PATH_FORBIDDEN")

            # Empty --bundle-root must fail closed instead of writing into CWD.
            err = io.StringIO()
            with redirect_stderr(err):
                rc = main(["ensure-layout", "--bundle-root", ""])
            self.assertEqual(rc, 2)
            err = io.StringIO()
            with redirect_stderr(err):
                rc = main(["compile", "--bundle-root", "   ", "--manifest", str(manifest)])
            self.assertEqual(rc, 2)

            # verify-claim --keep-out must fail closed on missing, empty, symlink, hit, and bad claim_id.
            ko = Path(tmp) / "keep-out.txt"
            ko.write_text("embargoed\n", encoding="utf-8")
            out = io.StringIO()
            with redirect_stdout(out):
                rc = main([
                    "verify-claim", "--source", str(src), "--claim-id", "C3",
                    "--quote", "Zero FUSE dependency", "--statement", "Contains embargoed term.",
                    "--keep-out", str(ko),
                ])
            self.assertEqual(rc, 1)
            self.assertTrue(any(f.startswith("KEEP_OUT_TERM_HIT:") for f in json.loads(out.getvalue())["failures"]))

            out = io.StringIO()
            with redirect_stdout(out):
                rc = main([
                    "verify-claim", "--source", str(src), "--claim-id", "C4",
                    "--quote", "Zero FUSE dependency", "--statement", "ok",
                    "--keep-out", str(Path(tmp) / "missing-ko.txt"),
                ])
            self.assertEqual(rc, 1)
            self.assertEqual(json.loads(out.getvalue())["code"], "KEEP_OUT_FILE_MISSING")

            err = io.StringIO()
            with redirect_stderr(err):
                rc = main([
                    "verify-claim", "--source", str(src), "--claim-id", "C5",
                    "--quote", "Zero FUSE dependency", "--statement", "ok",
                    "--keep-out", "",
                ])
            self.assertEqual(rc, 2)

            sym_ko = Path(tmp) / "sym-ko.txt"
            os.symlink(ko, sym_ko)
            out = io.StringIO()
            with redirect_stdout(out):
                rc = main([
                    "verify-claim", "--source", str(src), "--claim-id", "C6",
                    "--quote", "Zero FUSE dependency", "--statement", "ok",
                    "--keep-out", str(sym_ko),
                ])
            self.assertEqual(rc, 1)
            self.assertEqual(json.loads(out.getvalue())["code"], "SYMLINK_TARGET_FORBIDDEN")

            sym_src = Path(tmp) / "sym-src.md"
            os.symlink(src, sym_src)
            out = io.StringIO()
            with redirect_stdout(out):
                rc = main([
                    "verify-claim", "--source", str(sym_src), "--claim-id", "C7",
                    "--quote", "Zero FUSE dependency", "--statement", "ok",
                ])
            self.assertEqual(rc, 1)
            self.assertEqual(json.loads(out.getvalue())["code"], "SYMLINK_PATH_FORBIDDEN")

            out = io.StringIO()
            with redirect_stdout(out):
                rc = main([
                    "verify-claim", "--source", str(src), "--claim-id", "bad\nid",
                    "--quote", "Zero FUSE dependency", "--statement", "ok",
                ])
            self.assertEqual(rc, 1)
            self.assertEqual(json.loads(out.getvalue())["code"], "INVALID_CLAIM_ID")

            # Duplicate keys, unknown manifest/claim keys, NaN constants, and claim verification failures fail closed.
            for raw_bad in (
                '{"raw_sources": {"a.md": "embargoed", "a.md": "clean"}}',
                '{"raw_sources": {"a.md": "ok"}, "keep_out": ["embargoed"]}',
                '{"raw_sources": {"a.md": "ok"}, "claims": [{"claim_id": "C1", "source_name": "a.md", "quote": "ok", "statement": "ok", "extra": "x"}]}',
                '{"raw_sources": {"a.md": "ok"}, "x": NaN}',
            ):
                m_bad = Path(tmp) / "m_bad.json"
                m_bad.write_text(raw_bad, encoding="utf-8")
                err = io.StringIO()
                with redirect_stderr(err):
                    rc = main(["compile", "--bundle-root", str(Path(tmp) / "m-bad-out"), "--manifest", str(m_bad)])
                self.assertEqual(rc, 2, raw_bad)

            m_fail = Path(tmp) / "m_fail.json"
            m_fail.write_text(json.dumps({
                "raw_sources": {"a.md": "clean text"},
                "claims": [{"claim_id": "C1", "source_name": "a.md", "quote": "absent quote", "statement": "bad"}],
            }), encoding="utf-8")
            out = io.StringIO()
            with redirect_stdout(out):
                rc = main(["compile", "--bundle-root", str(Path(tmp) / "m-fail-out"), "--manifest", str(m_fail)])
            self.assertEqual(rc, 1)
            self.assertEqual(json.loads(out.getvalue())["code"], "CLAIM_VERIFICATION_FAILED")

            # Subprocess smoke verifies __main__ guard under package invocation.
            sub_root = Path(tmp) / "sub-bundle"
            proc = subprocess.run(
                [sys.executable, "-m", "scripts.wiki_bundle_and_vfs", "ensure-layout", "--bundle-root", str(sub_root)],
                cwd=str(Path(__file__).resolve().parents[1]),
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertTrue(json.loads(proc.stdout)["ok"])


if __name__ == "__main__":
    unittest.main()
