#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Unit tests for mobile_continuity_av_ingest_gate.py (NKL-CUT-E1)."""
from __future__ import annotations

import array
import hashlib
import importlib.util
import math
from pathlib import Path
import sys
import unittest

MODULE_PATH = (
    Path(__file__).resolve().parent.parent
    / "shared"
    / "scripts"
    / "mobile_continuity_av_ingest_gate.py"
)
SPEC = importlib.util.spec_from_file_location("mobile_continuity_av_ingest_gate", MODULE_PATH)
assert SPEC and SPEC.loader
MOD = importlib.util.module_from_spec(SPEC)
sys.modules["mobile_continuity_av_ingest_gate"] = MOD
SPEC.loader.exec_module(MOD)


class TestMobileContinuityAvIngestGate(unittest.TestCase):
    def test_camera_source_usb_and_loudness_pass(self) -> None:
        res = MOD.audit_mobile_studio_source(
            source_kind="continuity_camera",
            connection_path="usb",
            origin_app="direct_camera",
            resolution="4k",
            fps=60,
            video_codec="hevc",
            virtual_cam_backend="v4l2loopback",
            measured_lufs=-14.0,
            measured_true_peak_dbtp=-1.5,
            alimiter_level_disabled=True,
            runtime_profile="workstation_gpu",
        )
        self.assertTrue(res.ok)
        self.assertTrue(res.loudness_ready)

    def test_cloud_recompressed_aroll_and_invalid_inputs_rejected(self) -> None:
        for app in ("whatsapp", "telegram"):
            res = MOD.audit_mobile_studio_source(
                source_kind="camera",
                connection_path="lan",
                origin_app=app,
                resolution="1080p",
                fps=30,
                video_codec="h264",
                virtual_cam_backend="frameserver",
            )
            self.assertFalse(res.ok)
            self.assertIn("CLOUD_RECOMPRESSED_AROLL_REJECTED", res.violations)

        bad = MOD.audit_mobile_studio_source(
            source_kind="camera",
            connection_path=123,  # type: ignore[arg-type]
            measured_lufs=10**400,
            measured_true_peak_dbtp=math.inf,
            alimiter_level_disabled="true",  # type: ignore[arg-type]
            runtime_profile="unknown_host",
        )
        self.assertFalse(bad.ok)
        self.assertIn("UNKNOWN_RUNTIME_PROFILE", bad.violations)
        self.assertIn("DIRECT_LAN_OR_USB_REQUIRED", bad.violations)
        self.assertIn("LOUDNESS_OUT_OF_TARGET_LUFS", bad.violations)
        self.assertIn("TRUE_PEAK_EXCEEDS_MINUS_1_5_DBTP", bad.violations)
        self.assertIn("ALIMITER_LEVEL_ZERO_REQUIRED", bad.violations)

    def test_lossless_voice_recorder_and_loudness_guard(self) -> None:
        ok_res = MOD.audit_mobile_studio_source(
            source_kind="voice_recorder",
            connection_path="lan",
            audio_codec="libopus_1.6.1",
            sample_rate_hz=48_000,
            measured_lufs=-14.2,
            measured_true_peak_dbtp=-1.8,
            alimiter_level_disabled=True,
            runtime_profile="cloud_vm_cpu",
        )
        self.assertTrue(ok_res.ok)

        bad_res = MOD.audit_mobile_studio_source(
            source_kind="mirrorless_internal_audio",
            connection_path="usb",
            audio_codec="aac",
            sample_rate_hz=44_100,
            measured_lufs=-10.0,
            measured_true_peak_dbtp=-0.2,
            alimiter_level_disabled=False,
        )
        self.assertFalse(bad_res.ok)
        self.assertIn("LOSSLESS_AUDIO_CODEC_REQUIRED", bad_res.violations)
        self.assertIn("AUDIO_SAMPLE_RATE_MUST_BE_48KHZ", bad_res.violations)
        self.assertIn("LOUDNESS_OUT_OF_TARGET_LUFS", bad_res.violations)
        self.assertIn("TRUE_PEAK_EXCEEDS_MINUS_1_5_DBTP", bad_res.violations)
        self.assertIn("ALIMITER_LEVEL_ZERO_REQUIRED", bad_res.violations)

    def test_resumable_take_queue_window_and_handoff_resume(self) -> None:
        with self.assertRaises(ValueError):
            MOD.ResumableTakeQueue("take-bad", total_chunks=10, max_buffered_chunks=1024)
        with self.assertRaises(ValueError):
            MOD.ResumableTakeQueue("../escape", total_chunks=2, max_buffered_chunks=2)
        with self.assertRaises(ValueError):
            MOD.ResumableTakeQueue("take-bool", total_chunks=True, max_buffered_chunks=2)  # type: ignore[arg-type]
        for bad_id in (".", "take\n1", "CON"):
            with self.assertRaises(ValueError):
                MOD.ResumableTakeQueue(bad_id, total_chunks=2, max_buffered_chunks=2)

        q = MOD.ResumableTakeQueue("take-01", total_chunks=3, max_buffered_chunks=2)
        c0 = b"chunk-zero"
        c1 = b"chunk-one"
        c2 = b"chunk-two"
        self.assertEqual(q.enqueue_chunk(0, c0, hashlib.sha256(c0).hexdigest(), "lan"), (True, "BUFFERED"))
        self.assertEqual(q.enqueue_chunk(1, c1, hashlib.sha256(c1).hexdigest(), "lan"), (True, "BUFFERED"))
        self.assertEqual(q.enqueue_chunk(2, c2, hashlib.sha256(c2).hexdigest(), "lan"), (False, "CHUNK_WINDOW_FULL"))
        self.assertEqual(q.enqueue_chunk(2, c2, hashlib.sha256(c2).hexdigest(), "whatsapp"), (False, "DIRECT_LAN_OR_USB_REQUIRED"))
        self.assertEqual(q.enqueue_chunk(2, c2, hashlib.sha256(c2).hexdigest(), 99), (False, "DIRECT_LAN_OR_USB_REQUIRED"))  # type: ignore[arg-type]
        self.assertEqual(q.enqueue_chunk(2, c2, hashlib.sha256(c2).hexdigest() + "\n", "usb"), (False, "INVALID_SHA256"))
        self.assertEqual(q.flush_committed(), 2)
        self.assertEqual(q.enqueue_chunk(0, b"corrupt", hashlib.sha256(c0).hexdigest(), "usb"), (False, "CHUNK_SHA256_MISMATCH"))
        self.assertEqual(q.enqueue_chunk(0, c0, hashlib.sha256(c0).hexdigest(), "usb"), (True, "ALREADY_COMMITTED"))
        self.assertEqual(q.missing_chunk_indices(resume_path="usb"), [2])
        with self.assertRaises(ValueError):
            q.missing_chunk_indices(resume_path="cloud")
        with self.assertRaises(ValueError):
            q.missing_chunk_indices(resume_path=42)  # type: ignore[arg-type]
        mv = memoryview(array.array("i", [1, 2, 3]))
        q_mv = MOD.ResumableTakeQueue("take-mv", total_chunks=2, max_buffered_chunks=2)
        self.assertEqual(q_mv.enqueue_chunk(0, mv, hashlib.sha256(mv).hexdigest(), "usb"), (True, "BUFFERED"))
        self.assertEqual(q_mv._in_flight[0].size_bytes, mv.nbytes)
        strided = memoryview(b"abcdef")[::2]
        self.assertEqual(
            q_mv.enqueue_chunk(1, strided, hashlib.sha256(strided.tobytes()).hexdigest(), "usb"),
            (True, "BUFFERED"),
        )
        self.assertEqual(q.enqueue_chunk(2, c2, hashlib.sha256(c2).hexdigest(), "usb"), (True, "BUFFERED"))
        self.assertEqual(q.flush_committed(), 1)
        self.assertTrue(q.summary()["complete"])

    def test_conflict_copy_name_never_overwrites_committed_or_inflight(self) -> None:
        q = MOD.ResumableTakeQueue("take-conflict", total_chunks=2, max_buffered_chunks=2)
        c0 = b"original-take"
        c0_alt1 = b"modified-take-1"
        c0_alt2 = b"modified-take-2"
        q.enqueue_chunk(0, c0, hashlib.sha256(c0).hexdigest(), "usb")
        self.assertEqual(
            q.enqueue_chunk(0, c0_alt1, hashlib.sha256(c0_alt1).hexdigest(), "lan"),
            (False, "CHUNK_DIGEST_CONFLICT_PRESERVED"),
        )
        q.flush_committed()
        self.assertEqual(
            q.enqueue_chunk(0, c0_alt2, hashlib.sha256(c0_alt2).hexdigest(), "lan"),
            (False, "CHUNK_DIGEST_CONFLICT_PRESERVED"),
        )
        # Verify hex letters a-f survive in conflict copy naming (no entropy collapse).
        q._record_conflict(0, "lan", "abcdef012345" + "0" * 52)
        q._record_conflict(0, "lan", "fedcba012345" + "0" * 52)
        copies = q.summary()["conflict_copies"]
        self.assertEqual(len(copies), 4)
        self.assertEqual(len(set(copies)), 4)
        self.assertTrue(any("abcdef012345" in c for c in copies))
        self.assertTrue(any("fedcba012345" in c for c in copies))

        name = MOD.format_conflict_copy_name("raw_aroll.mov", "Pixel 9", "20261226T1940Z")
        self.assertEqual(name, "raw_aroll.conflict-Pixel-9-20261226T1940Z.mov")
        safe = MOD.format_conflict_copy_name("../../dir/raw_aroll.mov", "Pixel 9", "20261226T1940Z")
        self.assertEqual(safe, "raw_aroll.conflict-Pixel-9-20261226T1940Z.mov")
        self.assertTrue(MOD.format_conflict_copy_name("CON.mov", "dev", "2026T").startswith("take-CON.conflict-"))
        self.assertTrue(MOD.format_conflict_copy_name("CON.tar.gz", "dev", "2026T").startswith("take-CON.tar.conflict-"))
        self.assertFalse(MOD.format_conflict_copy_name("raw.mov. ", "dev", "2026T").endswith("."))
        self.assertNotIn(":", MOD.format_conflict_copy_name("C:raw.mov", "dev", "2026T"))
        self.assertNotIn("\n", MOD.format_conflict_copy_name("take\nEVIL.mov", "dev", "2026T"))
        with self.assertRaises(ValueError):
            MOD.format_conflict_copy_name("bad\x00.mov", "Pixel 9", "20261226T1940Z")
        with self.assertRaises(ValueError):
            MOD.format_conflict_copy_name("ok.mov", 123, "2026T")  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            MOD.format_conflict_copy_name("ok.mov", "dev", 123)  # type: ignore[arg-type]


if __name__ == "__main__":
    unittest.main()
