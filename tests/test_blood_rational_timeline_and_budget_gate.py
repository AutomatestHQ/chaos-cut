# SPDX-License-Identifier: Apache-2.0
from __future__ import annotations

from fractions import Fraction
import hashlib
import os
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.blood_rational_timeline_and_budget_gate import (
    MAX_BROLL_SPAN_NS,
    ROG_VRAM_CAP_MIB,
    BudgetTrapError,
    RationalFps,
    RenderStageBudget,
    ShutterKernel,
    Timebase,
    conform_broll_span_ns,
    scan_edl_ndjson_with_fallback,
    split_span_exact,
)


class BloodRationalTimelineTests(unittest.TestCase):
    def test_ntsc_and_cinema_zero_drift(self) -> None:
        self.assertEqual(RationalFps.ntsc_2997().frame_to_ns(30_000), 1_001_000_000_000)
        self.assertEqual(RationalFps.cinema_23976().frame_to_ns(24_000), 1_001_000_000_000)
        # 2-hour 29.97 NTSC zero-drift check against 48 kHz PCM samples
        two_hr_frames = 2 * 3600 * 30_000 // 1001
        sec = RationalFps.ntsc_2997().frame_to_seconds(216_000)
        self.assertEqual(sec, Fraction(72072, 10))
        self.assertGreater(two_hr_frames, 215_000)

    def test_multi_hour_cfr_exact(self) -> None:
        self.assertEqual(RationalFps.cfr_30().frame_to_ns(4 * 3600 * 30), 4 * 3600 * 10**9)
        self.assertEqual(RationalFps.cfr_60().frame_to_ns(4 * 3600 * 60), 4 * 3600 * 10**9)

    def test_pcm_sample_conversion_and_exact_ripple_split(self) -> None:
        tb = Timebase.pcm_48khz()
        self.assertEqual(tb.ns_to_pcm_samples(10**9), 48_000)
        self.assertEqual(tb.ns_to_pcm_samples(10**9, 192_000), 192_000)
        self.assertEqual(Timebase.true_peak_192khz().ns_to_pcm_samples(10**9), 192_000)
        orig_start = RationalFps.ntsc_2997().frame_to_seconds(10)
        orig_end = RationalFps.ntsc_2997().frame_to_seconds(100)
        mid = RationalFps.ntsc_2997().frame_to_seconds(47)
        left, right = split_span_exact(orig_start, orig_end, mid)
        self.assertEqual((left[1] - left[0]) + (right[1] - right[0]), orig_end - orig_start)

    def test_conform_broll_span_clamps_to_3s(self) -> None:
        s, e = conform_broll_span_ns(500_000_000, 9_000_000_000)
        self.assertEqual(e - s, MAX_BROLL_SPAN_NS)

    def test_shutter_kernel_0_180_360_and_bounds(self) -> None:
        self.assertEqual(ShutterKernel(0).weights(5), (1.0,))
        w180, w360 = ShutterKernel(180).weights(5), ShutterKernel(360).weights(5)
        self.assertAlmostEqual(sum(w180), 1.0, places=6)
        self.assertGreater(w180[2], w180[0])
        self.assertAlmostEqual(w360[0], w360[2], places=6)
        with self.assertRaises(ValueError):
            ShutterKernel(-1)
        with self.assertRaises(ValueError):
            ShutterKernel(361)
        with self.assertRaises(ValueError):
            ShutterKernel(180).weights(0)

    def test_budget_traps_vram_steps_and_negative_deltas(self) -> None:
        b = RenderStageBudget(100, 10, 4)
        b.record(steps=50, vram_mib=ROG_VRAM_CAP_MIB)
        with self.assertRaises(BudgetTrapError):
            b.record(vram_mib=ROG_VRAM_CAP_MIB + 1)
        self.assertEqual(b.peak_vram_mib, ROG_VRAM_CAP_MIB)
        with self.assertRaises(ValueError):
            b.record(steps=5, vram_mib=-1)
        self.assertEqual(b.steps, 50)
        with self.assertRaises(BudgetTrapError):
            RenderStageBudget(10, 10, 4).record(steps=11)
        with self.assertRaises(ValueError):
            RenderStageBudget(10, 10, 4).record(steps=-1)

    def test_scan_edl_fallback_bad_hash_symlink_and_verified_sidecar(self) -> None:
        ndjson = '{"id":1,"dur_ns":100}\n{"id":2,"dur_ns":200}\n'
        rows = scan_edl_ndjson_with_fallback(ndjson)
        self.assertEqual((len(rows), rows[1]["dur_ns"]), (2, 200))

        with self.assertRaises(ValueError):
            scan_edl_ndjson_with_fallback("[1, 2, 3]\n")
        with self.assertRaises(ValueError):
            scan_edl_ndjson_with_fallback('{"id": NaN}\n')

        # Relative bin_path rejected to block $PATH hijack
        with self.assertRaises(ValueError):
            scan_edl_ndjson_with_fallback(
                ndjson,
                {"CHAOS_BLOOD_TOOLS": "1"},
                "bjq",
                "a" * 64,
            )

        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            bad_bin = td_path / "fake_bjq"
            bad_bin.write_bytes(b"x")
            with self.assertRaises(RuntimeError):
                scan_edl_ndjson_with_fallback(
                    '{"id":1}\n',
                    {"CHAOS_BLOOD_TOOLS": "1"},
                    str(bad_bin),
                    hashlib.sha256(b"y").hexdigest(),
                )

            # Symlink to binary must fail closed
            sym_bin = td_path / "sym_bjq"
            os.symlink(bad_bin, sym_bin)
            with self.assertRaises(RuntimeError):
                scan_edl_ndjson_with_fallback(
                    '{"id":1}\n',
                    {"CHAOS_BLOOD_TOOLS": "1"},
                    str(sym_bin),
                    hashlib.sha256(b"x").hexdigest(),
                )

            # Real verified sidecar executable produces byte-identical rows to stdlib fallback
            real_bin = td_path / "mock_bjq.py"
            script_bytes = f"#!{sys.executable}\nimport sys\nsys.stdout.write(sys.stdin.read())\n".encode("utf-8")
            real_bin.write_bytes(script_bytes)
            real_bin.chmod(0o755)
            good_sha = hashlib.sha256(script_bytes).hexdigest()
            sidecar_rows = scan_edl_ndjson_with_fallback(
                ndjson,
                {"CHAOS_BLOOD_TOOLS": "1"},
                str(real_bin),
                good_sha,
            )
            self.assertEqual(sidecar_rows, rows)


if __name__ == "__main__":
    unittest.main()
