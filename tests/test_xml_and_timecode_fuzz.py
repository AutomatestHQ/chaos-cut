#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""XXE XML fuzzing, output_is_input/protocol_whitelist/timeout guards, stage_contract identity & timecode tests (#FFM-CUT-E1)."""
from __future__ import annotations

import os
import shutil
import signal
import subprocess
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

        # Inline bare <!DOCTYPE fcpxml> before root is accepted
        inline_root = export_fcpxml.parse_fcpxml_safe('<?xml version="1.0"?><!DOCTYPE fcpxml><fcpxml version="1.11"/>')
        self.assertEqual(inline_root.tag, "fcpxml")

    def test_fcpxml_roundtrip_safe_reader_and_timecode_fuzz(self) -> None:
        media = self.tmp / "clip.mp4"
        media.write_bytes(b"00")
        edl = {"fps": "30000/1001", "segments": [{"id": "S0\x07", "srcStartFrame": 0, "srcEndFrame": 30}]}
        xml_str = export_fcpxml.build_fcpxml(
            edl,
            media,
            media_info={"has_video": True, "has_audio": False, "width": 1080, "height": 1920, "duration_s": 2.0},
        )
        self.assertNotIn("\x07", xml_str)
        root = export_fcpxml.parse_fcpxml_safe(xml_str)
        self.assertEqual(root.tag, "fcpxml")

        # Rational timecode & parse_fps edge cases
        self.assertEqual(export_fcpxml.format_rational_time(0, 30, 1), "0s")
        self.assertEqual(export_fcpxml.format_rational_time(1, 30000, 1001), "1001/30000s")
        for bad_frames in (-1, True):
            with self.assertRaises((ValueError, TypeError)):
                export_fcpxml.format_rational_time(bad_frames, 30, 1)  # type: ignore[arg-type]
        for bad_fps in (float("nan"), float("inf"), -30.0):
            with self.assertRaises(ValueError):
                export_fcpxml.parse_fps(bad_fps)

    def test_ffmpeg_output_is_input_symlink_hardlink_and_multi_input_whitelist(self) -> None:
        src = self.tmp / "in.mp4"
        src2 = self.tmp / "in2.mp4"
        src.write_bytes(b"video-data")
        src2.write_bytes(b"video-data-2")
        sym = self.tmp / "in_sym.mp4"
        sym.symlink_to(src)
        hard = self.tmp / "in_hard.mp4"
        os.link(src, hard)

        for target in (src, sym, hard):
            with self.assertRaises(ffmpeg_safe.FFmpegGuardError):
                ffmpeg_safe.check_output_is_input([src], target)

        for bad_in in (
            "http://example.com/a.mp4",
            "https://example.com/a.mp4",
            "gopher://127.0.0.1/x",
            "file:///etc/passwd",
            "concat:a|b",
            "list.m3u8?token=1",
            "stream.mpd#frag",
            "clip.xspf",
            "feed.sdp",
        ):
            with self.assertRaises(ffmpeg_safe.FFmpegGuardError):
                ffmpeg_safe.check_input_safety([bad_in])

        # Windows drive letters must NOT be rejected as protocol schemes
        ffmpeg_safe.check_input_safety(["C:\\videos\\clip.mp4"])

        # Multi-input: -protocol_whitelist file inserted before EVERY local-file -i (including -f rawvideo local files)
        wl_cmd = ffmpeg_safe.ensure_protocol_whitelist(
            ["ffmpeg", "-i", str(src), "-f", "rawvideo", "-i", str(src2), str(self.tmp / "out.mp4")]
        )
        wl_positions = [i for i, t in enumerate(wl_cmd) if t == "-protocol_whitelist"]
        self.assertEqual(len(wl_positions), 2)
        for pos in wl_positions:
            self.assertEqual(wl_cmd[pos + 1], "file")
            self.assertEqual(wl_cmd[pos + 2], "-i")

        # -f rawvideo URL input must be caught by _extract_cli_inputs + check_input_safety
        raw_inputs, _ = ffmpeg_safe._extract_cli_inputs(["ffmpeg", "-f", "rawvideo", "-i", "http://evil.example/x.raw", "out.mp4"])
        self.assertEqual(raw_inputs, ["http://evil.example/x.raw"])
        with self.assertRaises(ffmpeg_safe.FFmpegGuardError):
            ffmpeg_safe.check_input_safety(raw_inputs)

        # ffmpeg.exe must NOT bypass loop-safety guard
        err = ffmpeg_safe.check_command_loop_safety(
            ["C:\\tools\\ffmpeg.exe", "-loop", "1", "-i", "mask.png", "-i", "vid.mp4", "-filter_complex", "[0:v][1:v]overlay", "out.mp4"]
        )
        self.assertIsNotNone(err)

        if shutil.which("ffmpeg"):
            a_mkv = self.tmp / "a.mkv"
            b_mkv = self.tmp / "b.mkv"
            out_mkv = self.tmp / "merged.mkv"
            for p in (a_mkv, b_mkv):
                subprocess.run(
                    ["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=black:s=32x32:r=10:d=0.2", "-c:v", "ffv1", str(p)],
                    stdin=subprocess.DEVNULL, capture_output=True, timeout=15, check=True,
                )
            ffmpeg_safe.run_ffmpeg_safe(
                ["ffmpeg", "-v", "error", "-y", "-i", str(a_mkv), "-i", str(b_mkv), "-filter_complex", "[0:v][1:v]overlay=0:0:shortest=1[o]", "-map", "[o]", "-c:v", "ffv1", str(out_mkv)],
                output_path=out_mkv,
                timeout=30.0,
            )
            self.assertTrue(out_mkv.is_file())

    @unittest.skipUnless(hasattr(os, "mkfifo"), "os.mkfifo unavailable on platform")
    def test_ffmpeg_fifo_input_and_output_nonblocking_refusal(self) -> None:
        fifo = self.tmp / "pipe.fifo"
        os.mkfifo(fifo)
        with self.assertRaises(ffmpeg_safe.FFmpegGuardError):
            ffmpeg_safe.check_input_safety([fifo])
        src = self.tmp / "in.mp4"
        src.write_bytes(b"ok")
        with self.assertRaises(ffmpeg_safe.FFmpegGuardError):
            ffmpeg_safe.check_output_is_input([src], fifo)
        # FIFO output_path must be refused even when inputs are synthetic (-f lavfi)
        with self.assertRaises(ffmpeg_safe.FFmpegGuardError):
            ffmpeg_safe.run_ffmpeg_safe(
                ["ffmpeg", "-f", "lavfi", "-i", "color=c=black:s=32x32:d=0.1", str(fifo)],
                output_path=fifo,
                timeout=5.0,
            )

    @unittest.skipUnless(hasattr(signal, "pause"), "signal.pause unavailable on platform")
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

    def test_stage_contract_output_identity_plan_inputs_traversal_and_vdc(self) -> None:
        ep = self.tmp / "ep"
        ep.mkdir()
        inp = ep / "in.bin"
        out = ep / "out.bin"
        inp.write_bytes(b"hello-world")

        with self.assertRaises(ValueError):
            stage_contract.sha256_head_tail(inp, chunk_bytes=0)
        with self.assertRaises(ValueError):
            stage_contract.sha256_head_tail(inp, chunk_bytes=True)  # type: ignore[arg-type]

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

        # Path traversal and absolute keys fail closed with plan_inputs_invalid_path
        for bad_key in ("../escape.bin", "/etc/passwd"):
            with self.assertRaises(stage_contract.StageContractError) as tctx:
                stage_contract.check_plan_inputs(ep, {bad_key: {"size": 1, "sha256_head_tail": "abc"}})
            self.assertEqual(tctx.exception.reason, "plan_inputs_invalid_path")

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
