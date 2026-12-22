#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Unit and FFmpeg integration tests for spectral LUT/.cube/HaldCLUT baking,
Reinhard/sqrt shadow floor, opt-in NPS dye grain, and BT.709 123 deg I-line skinhue gate.
"""
from __future__ import annotations

import contextlib
import io
import json
import math
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

import numpy as np
from PIL import Image

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "shared" / "scripts"))
sys.path.insert(0, str(REPO_ROOT / "skills" / "video-qa-gate" / "scripts"))

import restore_and_relight_presenter as relight  # noqa: E402
import skinhue  # noqa: E402

HAVE_FF = bool(shutil.which("ffmpeg"))
BANNED_TRADEMARKS = (
    "kodak",
    "fujifilm",
    "fuji",
    "ektar",
    "portra",
    "velvia",
    "provia",
    "cinestill",
    "vision3",
    "agfa",
    "ilford",
    "tri-x",
)


def _parse_cube(text: str) -> tuple[dict[str, str], np.ndarray]:
    header: dict[str, str] = {}
    rows: list[list[float]] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line[0].isalpha():
            parts = line.split(None, 1)
            header[parts[0]] = parts[1] if len(parts) > 1 else ""
        else:
            vals = [float(v) for v in line.split()]
            if len(vals) != 3:
                raise AssertionError(f"Bad .cube data line: {line!r}")
            rows.append(vals)
    return header, np.asarray(rows, dtype=np.float64)


def _hald_lookup_rgb_u8(hald_rgb: np.ndarray, rgb_u8: np.ndarray, level: int = 8) -> np.ndarray:
    cube = level * level
    dim = level * cube
    flat = hald_rgb.reshape(dim * dim, 3)
    scaled = np.rint(rgb_u8.astype(np.float64) * (cube - 1) / 255.0).astype(np.int64)
    idx = scaled[..., 0] + scaled[..., 1] * cube + scaled[..., 2] * cube * cube
    return flat[idx]


class TestSpectralLutAndHelpers(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="cc-spectral-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_cube_header_size_monotonicity_determinism_and_no_trademarks(self) -> None:
        self.assertEqual(
            sorted(relight.SPECTRAL_STOCK_PRESETS),
            ["cool_daylight_v1", "neutral_print_v1", "warm_tungsten_v1"],
        )
        size = 17
        for preset in relight.SPECTRAL_STOCK_PRESETS:
            out_a = self.tmp / f"{preset}_a.cube"
            out_b = self.tmp / f"{preset}_b.cube"
            meta = relight.bake_spectral_cube(out_a, preset_name=preset, size=size)
            relight.bake_spectral_cube(out_b, preset_name=preset, size=size)
            txt_a = out_a.read_text(encoding="utf-8")
            self.assertEqual(txt_a, out_b.read_text(encoding="utf-8"))
            self.assertEqual(meta["size"], size)
            self.assertEqual(meta["entries"], size**3)
            self.assertEqual(meta["vram_mib"], 0)

            low = txt_a.lower()
            for tm in BANNED_TRADEMARKS:
                self.assertNotIn(tm, low, f"Found trademark {tm!r} in {preset} .cube")

            header, data = _parse_cube(txt_a)
            self.assertEqual(header.get("LUT_3D_SIZE"), str(size))
            self.assertEqual(header.get("DOMAIN_MIN"), "0.0 0.0 0.0")
            self.assertEqual(header.get("DOMAIN_MAX"), "1.0 1.0 1.0")
            self.assertIn(preset, header.get("TITLE", ""))
            self.assertEqual(data.shape, (size**3, 3))
            self.assertTrue(np.all(np.isfinite(data)))
            self.assertTrue(np.all((data >= 0.0) & (data <= 1.0)))

            # .cube ordering: R varies fastest, then G, then B -> reshape (B, G, R, 3)
            vol = data.reshape(size, size, size, 3)
            diag = np.asarray([vol[i, i, i] for i in range(size)])
            self.assertTrue(np.all(np.diff(diag, axis=0) > 0.0), f"Non-monotonic gray ramp for {preset}")
            self.assertTrue(np.all(np.diff(vol[:, 0, 0, 2]) > 0.0), f"Non-monotonic B axis for {preset}")
            self.assertTrue(np.all(np.diff(vol[0, :, 0, 1]) > 0.0), f"Non-monotonic G axis for {preset}")
            self.assertTrue(np.all(np.diff(vol[0, 0, :, 0]) > 0.0), f"Non-monotonic R axis for {preset}")

            if preset == "neutral_print_v1":
                axis = np.linspace(0.0, 1.0, size)
                bb, gg, rr = np.meshgrid(axis, axis, axis, indexing="ij")
                expected = np.stack((rr.ravel(), gg.ravel(), bb.ravel()), axis=-1)
                self.assertTrue(np.allclose(data, expected, atol=1e-6))
            else:
                self.assertTrue(np.all(vol[0, 0, 0] > 0.0), f"Shadow crushed to #000000 for {preset}")

        warm_data = _parse_cube((self.tmp / "warm_tungsten_v1_a.cube").read_text(encoding="utf-8"))[1].reshape(size, size, size, 3)
        cool_data = _parse_cube((self.tmp / "cool_daylight_v1_a.cube").read_text(encoding="utf-8"))[1].reshape(size, size, size, 3)
        mid = size // 2
        self.assertGreater(warm_data[mid, mid, mid, 0] - warm_data[mid, mid, mid, 2], cool_data[mid, mid, mid, 0] - cool_data[mid, mid, mid, 2])

        with self.assertRaises(ValueError):
            relight.bake_spectral_cube(self.tmp / "bad.cube", preset_name="unknown_stock")
        with self.assertRaises(ValueError):
            relight.bake_spectral_cube(self.tmp / "bad_size.cube", preset_name="neutral_print_v1", size=1)

    def test_haldclut_level8_identity_round_trip_and_cli(self) -> None:
        ref_path = self.tmp / "ref_hald8.png"
        spec_path = self.tmp / "neutral_hald8.png"
        warm_path = self.tmp / "warm_hald8.png"
        relight.write_identity_hald_png(ref_path, level=8)
        meta = relight.bake_spectral_hald_png(spec_path, preset_name="neutral_print_v1", level=8)
        relight.bake_spectral_hald_png(warm_path, preset_name="warm_tungsten_v1", level=8)

        self.assertEqual((meta["width"], meta["height"], meta["colors"], meta["vram_mib"]), (512, 512, 262144, 0))
        ref_arr = np.asarray(Image.open(ref_path).convert("RGB"))
        spec_arr = np.asarray(Image.open(spec_path).convert("RGB"))
        warm_arr = np.asarray(Image.open(warm_path).convert("RGB"))
        self.assertEqual(ref_arr.shape, (512, 512, 3))
        self.assertTrue(np.array_equal(ref_arr, spec_arr))
        self.assertTrue(np.all(warm_arr[0, 0] > 0))

        # Exact round-trip on Hald lattice nodes and <=2 LSB on arbitrary 8-bit RGB
        lattice_1d = np.rint(np.arange(64) * 255.0 / 63.0).astype(np.uint8)
        nodes = np.array([[r, g, b] for r in lattice_1d[::9] for g in lattice_1d[::9] for b in lattice_1d[::9]], dtype=np.uint8)
        self.assertTrue(np.array_equal(_hald_lookup_rgb_u8(spec_arr, nodes, level=8), nodes))
        rng = np.random.default_rng(123)
        samples = rng.integers(0, 256, size=(256, 3), dtype=np.uint8)
        out = _hald_lookup_rgb_u8(spec_arr, samples, level=8)
        self.assertLessEqual(int(np.max(np.abs(out.astype(np.int16) - samples.astype(np.int16)))), 2)

        buf = io.StringIO()
        cli_cube = self.tmp / "cli.cube"
        with contextlib.redirect_stdout(buf):
            rc = relight.main(["bake-cube", "--preset", "cool_daylight_v1", "--size", "9", "-o", str(cli_cube)])
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(buf.getvalue())["entries"], 729)
        self.assertTrue(cli_cube.is_file())

    @unittest.skipUnless(HAVE_FF, "ffmpeg required")
    def test_haldclut_ffmpeg_identity_round_trip(self) -> None:
        hald = self.tmp / "neutral_hald8.png"
        src = self.tmp / "src.png"
        dst = self.tmp / "dst.png"
        relight.bake_spectral_hald_png(hald, preset_name="neutral_print_v1", level=8)
        yy, xx = np.mgrid[0:32, 0:32]
        img = np.stack((xx * 8, yy * 8, ((xx + yy) * 4) % 256), axis=-1).astype(np.uint8)
        Image.fromarray(img, mode="RGB").save(src)
        cmd = [
            "ffmpeg", "-nostdin", "-v", "error", "-y",
            "-filter_complex_threads", "2", "-threads", "2",
            "-i", str(src), "-i", str(hald),
            "-filter_complex", "[0:v][1:v]haldclut",
            "-frames:v", "1", str(dst),
        ]
        subprocess.run(cmd, check=True, timeout=60)
        out = np.asarray(Image.open(dst).convert("RGB"))
        self.assertLessEqual(int(np.max(np.abs(out.astype(np.int16) - img.astype(np.int16)))), 2)

    def test_reinhard_sqrt_shadow_floor_monotonic_finite_and_bounds(self) -> None:
        ramp = np.linspace(0.0, 1.0, 1025)
        ident = relight.apply_reinhard_sqrt_shadow_floor(ramp, floor=0.0, reinhard_strength=0.0)
        self.assertTrue(np.array_equal(ident, ramp))

        lifted = relight.apply_reinhard_sqrt_shadow_floor(ramp, floor=0.02, reinhard_strength=0.15)
        self.assertTrue(np.all(np.isfinite(lifted)))
        self.assertTrue(np.all((lifted >= 0.0) & (lifted <= 1.0)))
        self.assertGreaterEqual(float(lifted[0]), 0.02)
        self.assertAlmostEqual(float(lifted[-1]), 1.0, places=12)
        self.assertTrue(np.all(np.diff(lifted) > 0.0))

        with self.assertRaises(ValueError):
            relight.apply_reinhard_sqrt_shadow_floor(ramp, floor=-0.01)
        with self.assertRaises(ValueError):
            relight.apply_reinhard_sqrt_shadow_floor(ramp, floor=0.3)
        with self.assertRaises(ValueError):
            relight.apply_reinhard_sqrt_shadow_floor(np.array([0.1, float("nan")]))

    def test_nps_dye_grain_deterministic_zero_mean_midtone_and_components(self) -> None:
        g1 = relight.generate_nps_dye_grain(64, 64, seed=42, amount=0.02)
        g2 = relight.generate_nps_dye_grain(64, 64, seed=42, amount=0.02)
        g3 = relight.generate_nps_dye_grain(64, 64, seed=99, amount=0.02)
        self.assertEqual(g1.shape, (64, 64, 3))
        self.assertTrue(np.array_equal(g1, g2))
        self.assertFalse(np.array_equal(g1, g3))
        self.assertTrue(np.allclose(g1.mean(axis=(0, 1)), 0.0, atol=1e-12))
        self.assertAlmostEqual(float(g1.mean()), 0.0, places=12)
        self.assertGreater(float(g1.std()), 0.005)
        self.assertTrue(np.array_equal(relight.generate_nps_dye_grain(16, 16, amount=0.0), np.zeros((16, 16, 3))))

        # Midtone mask peaks around y=0.5 and suppresses dark shadows / bright highlights
        luma = np.zeros((64, 96), dtype=np.float64)
        luma[:, :32] = 0.05
        luma[:, 32:64] = 0.50
        luma[:, 64:] = 0.95
        gm = relight.generate_nps_dye_grain(64, 96, seed=7, amount=0.02, luma=luma)
        self.assertTrue(np.allclose(gm.mean(axis=(0, 1)), 0.0, atol=1e-12))
        std_shadow = float(gm[:, :32].std())
        std_mid = float(gm[:, 32:64].std())
        std_hi = float(gm[:, 64:].std())
        self.assertGreater(std_mid, std_shadow * 3.0)
        self.assertGreater(std_mid, std_hi * 3.0)

        # Coarse component has higher horizontal lag-1 autocorrelation than fine component
        coarse = relight.generate_nps_dye_grain(64, 64, seed=11, amount=0.02, coarse_weight=1.0, fine_weight=0.0)
        fine = relight.generate_nps_dye_grain(64, 64, seed=11, amount=0.02, coarse_weight=0.0, fine_weight=1.0)
        corr_c = float(np.corrcoef(coarse[:, :-1, 0].ravel(), coarse[:, 1:, 0].ravel())[0, 1])
        corr_f = float(np.corrcoef(fine[:, :-1, 0].ravel(), fine[:, 1:, 0].ravel())[0, 1])
        self.assertGreater(corr_c, corr_f + 0.3)

        # Presenter 12-stage plan keeps picture.grain = none by default
        plan = relight.build_12stage_restoration_plan(Path("in.mp4"), Path("out.mp4"))
        self.assertIn("no added grain", plan["stages"][11]["detail"])

    def test_owned_files_have_no_em_dash_or_gpl_eq_or_trademarks(self) -> None:
        relight_txt = (REPO_ROOT / "shared/scripts/restore_and_relight_presenter.py").read_text(encoding="utf-8")
        skinhue_txt = (REPO_ROOT / "skills/video-qa-gate/scripts/skinhue.py").read_text(encoding="utf-8")
        self.assertNotIn("\u2014", relight_txt)
        self.assertNotIn("\u2014", skinhue_txt)
        self.assertIsNone(re.search(r"(?<![A-Za-z_])eq=", relight_txt))
        self.assertIsNone(re.search(r"(?<![A-Za-z_])eq=", skinhue_txt))
        low = relight_txt.lower()
        for tm in BANNED_TRADEMARKS:
            self.assertNotIn(tm, low, f"Found trademark {tm!r} in restore_and_relight_presenter.py")


class TestSkinhueVectorscopeIline(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="cc-skinhue-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def _write_bt709_patch_mkv(self, path: Path, y_val: int, cb_val: int, cr_val: int, w: int = 32, h: int = 32) -> None:
        y = np.full((h, w), y_val, dtype=np.uint8)
        cb = np.full((h, w), cb_val, dtype=np.uint8)
        cr = np.full((h, w), cr_val, dtype=np.uint8)
        raw = np.stack((y, cb, cr), axis=0).tobytes()
        cmd = [
            "ffmpeg", "-nostdin", "-v", "error", "-y",
            "-threads", "2",
            "-f", "rawvideo", "-pix_fmt", "yuv444p", "-s", f"{w}x{h}", "-r", "30",
            "-color_range", "tv", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
            "-i", "-",
            "-frames:v", "1",
            "-c:v", "ffv1",
            str(path),
        ]
        subprocess.run(cmd, input=raw, check=True, timeout=60)

    def test_circular_delta_and_evaluator(self) -> None:
        self.assertAlmostEqual(skinhue.circular_hue_delta_deg(123.0, 123.0), 0.0)
        self.assertAlmostEqual(skinhue.circular_hue_delta_deg(130.0, 123.0), 7.0)
        self.assertAlmostEqual(skinhue.circular_hue_delta_deg(115.0, 123.0), -8.0)
        self.assertAlmostEqual(skinhue.circular_hue_delta_deg(350.0, 123.0), -133.0)
        self.assertAlmostEqual(skinhue.circular_hue_delta_deg(10.0, 350.0), 20.0)

        cb_exact = 25.0 * math.cos(math.radians(123.0))
        cr_exact = 25.0 * math.sin(math.radians(123.0))
        ok = skinhue.evaluate_vectorscope_iline(cb_exact, cr_exact)
        self.assertTrue(ok["ok"])
        self.assertEqual(ok["status"], "PASS")
        self.assertAlmostEqual(ok["delta_deg"], 0.0, places=2)

        low_sat = skinhue.evaluate_vectorscope_iline(0.1, 0.1)
        self.assertFalse(low_sat["ok"])
        self.assertEqual(low_sat["reason"], "low_saturation")

        green = skinhue.evaluate_vectorscope_iline(25.0 * math.cos(math.radians(215.0)), 25.0 * math.sin(math.radians(215.0)))
        self.assertFalse(green["ok"])
        self.assertEqual(green["status"], "FAIL")

    @unittest.skipUnless(HAVE_FF, "ffmpeg required")
    def test_skinhue_cli_passes_123deg_and_fails_green_and_purple(self) -> None:
        script = str(REPO_ROOT / "skills" / "video-qa-gate" / "scripts" / "skinhue.py")
        skin_cb = round(128 + 25.0 * math.cos(math.radians(123.0)))
        skin_cr = round(128 + 25.0 * math.sin(math.radians(123.0)))
        green_cb = round(128 + 28.0 * math.cos(math.radians(215.0)))
        green_cr = round(128 + 28.0 * math.sin(math.radians(215.0)))
        purple_cb = round(128 + 28.0 * math.cos(math.radians(35.0)))
        purple_cr = round(128 + 28.0 * math.sin(math.radians(35.0)))

        p_skin = self.tmp / "skin_123.mkv"
        p_green = self.tmp / "green.mkv"
        p_purple = self.tmp / "purple.mkv"
        self._write_bt709_patch_mkv(p_skin, 140, skin_cb, skin_cr)
        self._write_bt709_patch_mkv(p_green, 140, green_cb, green_cr)
        self._write_bt709_patch_mkv(p_purple, 140, purple_cb, purple_cr)

        r_ok = subprocess.run(
            [sys.executable, script, str(p_skin), "--ss", "0", "--crop", "32:32:0:0", "--vectorscope-iline"],
            capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(r_ok.returncode, 0, r_ok.stdout + r_ok.stderr)
        self.assertIn("iline=PASS", r_ok.stdout)
        self.assertIn("target_deg=123.0", r_ok.stdout)

        for label, bad_path in (("green", p_green), ("purple", p_purple)):
            r_bad = subprocess.run(
                [sys.executable, script, str(bad_path), "--ss", "0", "--crop", "32:32:0:0", "--vectorscope-iline"],
                capture_output=True, text=True, timeout=60,
            )
            self.assertEqual(r_bad.returncode, 1, f"{label}: {r_bad.stdout + r_bad.stderr}")
            self.assertIn("iline=FAIL", r_bad.stdout)
            self.assertIn("delta_deg=", r_bad.stdout)

        # Legacy mode without --vectorscope-iline preserves exit 0 and omits iline=
        r_leg = subprocess.run(
            [sys.executable, script, str(p_green), "--ss", "0", "--crop", "32:32:0:0"],
            capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(r_leg.returncode, 0, r_leg.stdout + r_leg.stderr)
        self.assertNotIn("iline=", r_leg.stdout)
        self.assertIn("hue_deg", r_leg.stdout)

    def test_skinhue_rejects_filter_injection_and_zero_crop(self) -> None:
        script = str(REPO_ROOT / "skills" / "video-qa-gate" / "scripts" / "skinhue.py")
        dummy = self.tmp / "unused.mkv"
        dummy.write_bytes(b"")
        for bad_crop in ("10:10:0:0,hue=s=0", "0:0:0:0", "10:0:0:0", "10:10:0"):
            r = subprocess.run(
                [sys.executable, script, str(dummy), "--crop", bad_crop],
                capture_output=True, text=True, timeout=30,
            )
            self.assertEqual(r.returncode, 2, f"{bad_crop}: rc={r.returncode} stderr={r.stderr}")
        qa_gate_txt = (REPO_ROOT / "skills" / "video-qa-gate" / "scripts" / "qa_gate.sh").read_text(encoding="utf-8")
        self.assertIn('"$HERE/hsv_compare.py" "${_hsv_args[@]}" -- "$HSV_REF" "$F"', qa_gate_txt)


if __name__ == "__main__":
    unittest.main()
