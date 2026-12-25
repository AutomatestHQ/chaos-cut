#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""XXE XML fuzzing, output_is_input/protocol_whitelist/timeout guards, stage_contract identity & timecode tests (#FFM-CUT-E1)."""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "shared" / "scripts"))
sys.path.insert(0, str(REPO_ROOT / "skills" / "aroll-edit-conform" / "scripts"))
import export_fcpxml  # noqa: E402
import ffmpeg_safe  # noqa: E402
import stage_contract  # noqa: E402
import xml_safe  # noqa: E402


class TestXmlAndGuardsFuzz(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="xml-guards-test-"))

    def tearDown(self) -> None:
        if self.tmp.exists():
            shutil.rmtree(self.tmp)

    def test_xml_xxe_seed_corpus_refused(self) -> None:
        malicious_corpus = [
            '<?xml version="1.0"?><!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]><r>&xxe;</r>',
            '<!doctype lol [<!entity a "lol"><!entity b "&a;&a;">]><x>&b;</x>',
            '<!  DOCTYPE fcpxml SYSTEM "http://127.0.0.1/evil.dtd"><fcpxml/>',
            '<!ENTITY ext SYSTEM "file:///etc/hosts"><root/>',
            "<root>bad\x00nul</root>",
        ]
        for payload in malicious_corpus:
            with self.assertRaises(xml_safe.XmlSecurityError) as ctx:
                xml_safe.read_xml_no_entities(payload)
            self.assertEqual(ctx.exception.code, xml_safe.XXE_ENTITY_DECLARATION_REFUSED)
            with self.assertRaises(xml_safe.XmlSecurityError):
                export_fcpxml.parse_fcpxml_safe(payload)

    def test_fcpxml_roundtrip_safe_reader_and_timecode_fuzz(self) -> None:
        media = self.tmp / "clip.mp4"
        media.write_bytes(b"00")
        edl = {"fps": "30000/1001", "segments": [{"id": "S0", "srcStartFrame": 0, "srcEndFrame": 30}]}
        xml_str = export_fcpxml.build_fcpxml(
            edl,
            media,
            media_info={"has_video": True, "has_audio": False, "width": 1080, "height": 1920, "duration_s": 2.0},
        )
        root = export_fcpxml.parse_fcpxml_safe(xml_str)
        self.assertEqual(root.tag, "fcpxml")

        # Rational timecode edge cases
        self.assertEqual(export_fcpxml.format_rational_time(0, 30, 1), "0s")
        self.assertEqual(export_fcpxml.format_rational_time(1, 30000, 1001), "1001/30000s")
        for bad_frames in (-1, True):
            with self.assertRaises((ValueError, TypeError)):
                export_fcpxml.format_rational_time(bad_frames, 30, 1)  # type: ignore[arg-type]

    def test_ffmpeg_output_is_input_symlink_hardlink_and_whitelist(self) -> None:
        src = self.tmp / "in.mp4"
        src.write_bytes(b"video-data")
        sym = self.tmp / "in_sym.mp4"
        sym.symlink_to(src)
        hard = self.tmp / "in_hard.mp4"
        os.link(src, hard)

        for target in (src, sym, hard):
            with self.assertRaises(ffmpeg_safe.FFmpegGuardError):
                ffmpeg_safe.check_output_is_input([src], target)

        for bad_in in ("http://example.com/a.mp4", "https://example.com/a.mp4", "concat:a|b", "list.m3u8"):
            with self.assertRaises(ffmpeg_safe.FFmpegGuardError):
                ffmpeg_safe.check_input_safety([bad_in])

        fifo = self.tmp / "pipe.fifo"
        os.mkfifo(fifo)
        with self.assertRaises(ffmpeg_safe.FFmpegGuardError):
            ffmpeg_safe.check_input_safety([fifo])

        wl_cmd = ffmpeg_safe.ensure_protocol_whitelist(["ffmpeg", "-i", str(src), str(self.tmp / "out.mp4")])
        self.assertIn("-protocol_whitelist", wl_cmd)
        idx = wl_cmd.index("-protocol_whitelist")
        self.assertEqual(wl_cmd[idx + 1], "file")

    def test_ffmpeg_timeout_kills_tree_and_unlinks_partial(self) -> None:
        partial = self.tmp / "partial.out"
        with self.assertRaises(ffmpeg_safe.FFmpegTimeoutError) as ctx:
            # allow-sleep: child process intentionally blocks until run_ffmpeg_safe enforces timeout cleanup
            child_code = f"import pathlib, signal; pathlib.Path({str(partial)!r}).write_bytes(b'x'); signal.pause()"
            ffmpeg_safe.run_ffmpeg_safe(
                [sys.executable, "-c", child_code],
                output_path=partial,
                timeout=0.3,
                check_loop_guard=False,
                check_protocol_whitelist=False,
            )
        self.assertEqual(ctx.exception.exit_code, 124)
        self.assertEqual(ctx.exception.kind, "timeout")
        self.assertFalse(partial.exists())

    def test_stage_contract_output_identity_plan_inputs_and_vdc(self) -> None:
        ep = self.tmp / "ep"
        ep.mkdir()
        inp = ep / "in.bin"
        out = ep / "out.bin"
        inp.write_bytes(b"hello-world")

        r1 = stage_contract.run_stage(
            episode_dir=ep,
            stage="S1",
            capability="cpu",
            inputs=[inp],
            outputs=[out],
            action=lambda: out.write_bytes(b"result-v1"),
            vdc_checks=[{"name": "loudness", "state": "measured", "value": -14.0}],
        )
        self.assertIn("output_identity", r1["stamp"])
        self.assertIn("input_fingerprints", r1["stamp"])

        # Modifying output mtime invalidates output_identity (stale fails closed)
        st = out.stat()
        os.utime(out, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000))
        fresh, _ = stage_contract.stage_is_fresh(ep, "S1", [inp], [out])
        self.assertFalse(fresh)

        # Upstream input change fails closed with plan_inputs_changed
        saved_fps = r1["stamp"]["input_fingerprints"]
        inp.write_bytes(b"hello-world-mutated")
        with self.assertRaises(stage_contract.StageContractError) as ctx:
            stage_contract.check_plan_inputs(ep, saved_fps)
        self.assertEqual(ctx.exception.reason, "plan_inputs_changed")

        # VDC not_measured fails closed
        with self.assertRaises(stage_contract.StageContractError) as vctx:
            stage_contract.validate_vdc_checks([{"name": "ebu_r128", "state": "not_measured", "reason": "clip < 400 ms"}])
        self.assertEqual(vctx.exception.reason, "vdc_not_measured")


if __name__ == "__main__":
    unittest.main()
