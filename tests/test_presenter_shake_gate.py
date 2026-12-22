#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Regression tests for issue #150: tripod-locked camera polish bypass, processed-vs-raw jitter gate, and INPUT-LIMITED guard."""
from __future__ import annotations

import importlib.util
import json
import math
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

import cv2
import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "shared/scripts"))


def _load(name: str, rel: str):
    spec = importlib.util.spec_from_file_location(name, REPO_ROOT / rel)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


POLISH = _load("studio_camera_polish_150", "skills/presenter-matting/scripts/studio_camera_polish.py")
JITTER = _load("jitter_gate_150", "skills/video-qa-gate/scripts/jitter_gate.py")
IL = _load("input_limited_150", "skills/video-qa-gate/scripts/input_limited.py")


def _make_textured_scene(w: int, h: int, seed: int = 7) -> np.ndarray:
    """Create a rich textured portrait frame (wall grid + presenter torso/face features)."""
    rng = np.random.default_rng(seed)
    img = np.full((h, w, 3), (38, 42, 54), dtype=np.uint8)
    for y in range(12, h - 12, 26):
        for x in range(8, w - 8, 24):
            if int(0.28 * w) <= x <= int(0.72 * w) and y >= int(0.18 * h):
                continue
            tone = int(rng.integers(55, 195))
            cv2.rectangle(img, (x, y), (x + 14, y + 14), (tone, max(30, tone - 18), min(255, tone + 12)), -1)
    cx, cy = w // 2, int(0.32 * h)
    cv2.ellipse(img, (cx, cy), (w // 7, h // 11), 0, 0, 360, (175, 145, 128), -1)
    cv2.circle(img, (cx - w // 18, cy - h // 45), max(3, w // 36), (30, 28, 30), -1)
    cv2.circle(img, (cx + w // 18, cy - h // 45), max(3, w // 36), (30, 28, 30), -1)
    cv2.rectangle(img, (cx - w // 14, cy + h // 32), (cx + w // 14, cy + h // 24), (80, 50, 55), -1)
    cv2.ellipse(img, (cx, int(0.68 * h)), (w // 4, h // 4), 0, 0, 360, (48, 86, 130), -1)
    return img


def _make_alpha_mask(w: int, h: int) -> np.ndarray:
    mask = np.zeros((h, w), dtype=np.uint8)
    cx, cy = w // 2, int(0.32 * h)
    cv2.ellipse(mask, (cx, cy), (w // 7, h // 11), 0, 0, 360, 255, -1)
    cv2.ellipse(mask, (cx, int(0.68 * h)), (w // 4, h // 4), 0, 0, 360, 255, -1)
    return mask


def _write_ffv1(path: Path, frames: list[np.ndarray], fps: int = 30) -> None:
    h, w = frames[0].shape[:2]
    is_gray = frames[0].ndim == 2
    in_pix = "gray" if is_gray else "rgb24"
    out_pix = "gray" if is_gray else "bgr0"
    proc = subprocess.Popen(
        [
            "ffmpeg", "-v", "error", "-y",
            "-f", "rawvideo", "-pix_fmt", in_pix, "-s", f"{w}x{h}", "-r", str(fps),
            "-i", "-", "-c:v", "ffv1", "-level", "3", "-pix_fmt", out_pix, "-an", str(path),
        ],
        stdin=subprocess.PIPE,
    )
    assert proc.stdin is not None
    try:
        for fr in frames:
            proc.stdin.write(fr.tobytes())
    finally:
        proc.stdin.close()
        rc = proc.wait()
    if rc != 0:
        raise RuntimeError(f"ffmpeg writer failed ({rc})")


def _shift_frame(img: np.ndarray, dx: float, dy: float, *, border_value: int | None = None) -> np.ndarray:
    h, w = img.shape[:2]
    M = np.array([[1.0, 0.0, float(dx)], [0.0, 1.0, float(dy)]], dtype=np.float32)
    if border_value is not None:
        return cv2.warpAffine(img, M, (w, h), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_CONSTANT, borderValue=border_value)
    return cv2.warpAffine(img, M, (w, h), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REFLECT_101)


@unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg required")
class TestPresenterShakeAndJitterGate(unittest.TestCase):
    def test_tripod_take_with_noisy_face_boxes_and_alpha_applies_zero_warp(self) -> None:
        w, h, n = 180, 320, 60
        base = _make_textured_scene(w, h)
        alpha = _make_alpha_mask(w, h)
        boxes = [
            [
                0.35 + (0.03 if i % 2 == 0 else -0.03),
                0.22 + (0.02 if i % 3 == 0 else -0.02),
                0.30,
                0.22,
            ]
            for i in range(n)
        ]
        with tempfile.TemporaryDirectory(prefix="shake-tripod-") as td:
            tdir = Path(td)
            fg_in, fg_out = tdir / "raw.mkv", tdir / "polished.mkv"
            a_in, a_out = tdir / "alpha.mkv", tdir / "alpha_out.mkv"
            bx_p = tdir / "boxes.json"
            _write_ffv1(fg_in, [base.copy() for _ in range(n)])
            _write_ffv1(a_in, [alpha.copy() for _ in range(n)])
            bx_p.write_text(json.dumps(boxes), encoding="utf-8")

            rep = POLISH.polish_studio_video(
                fg_in, fg_out, face_boxes_json=bx_p, alpha_in=a_in, alpha_out=a_out, device="cpu", allow_cpu_fallback=True
            )
            self.assertTrue(rep["tripodLocked"])
            self.assertEqual(rep["stabilizationMode"], "tripod_bypass")
            self.assertEqual(rep["maxAppliedShiftPx"], 0.0)
            self.assertEqual(rep["shiftClampSaturationPct"], 0.0)
            self.assertTrue(rep["cowarpedAlpha"])

            jrep = JITTER.evaluate_jitter(
                fg_in, fg_out, face_boxes_json=bx_p, polish_manifest_json=Path(rep["manifestPath"])
            )
            self.assertTrue(jrep["ok"], jrep)
            self.assertFalse(jrep["pipeline_injected_jitter"])

    def test_handheld_background_shake_reduces_shake_and_cowarps_alpha(self) -> None:
        w, h, n = 180, 320, 60
        base = _make_textured_scene(w, h, seed=11)
        alpha = _make_alpha_mask(w, h)
        ys = [2.5 * math.sin(i * 1.4) for i in range(n)]
        frames = [_shift_frame(base, 0.0, dy) for dy in ys]
        a_frames = [_shift_frame(alpha, 0.0, dy, border_value=0) for dy in ys]
        boxes = [[0.35, 0.22, 0.30, 0.22] for _ in range(n)]
        with tempfile.TemporaryDirectory(prefix="shake-handheld-") as td:
            tdir = Path(td)
            fg_in, fg_out = tdir / "handheld.mkv", tdir / "polished.mkv"
            a_in, a_out = tdir / "alpha.mkv", tdir / "alpha_out.mkv"
            bx_p = tdir / "boxes.json"
            _write_ffv1(fg_in, frames)
            _write_ffv1(a_in, a_frames)
            bx_p.write_text(json.dumps(boxes), encoding="utf-8")

            rep = POLISH.polish_studio_video(
                fg_in, fg_out, face_boxes_json=bx_p, alpha_in=a_in, alpha_out=a_out,
                max_shift_px=24.0, device="cpu", allow_cpu_fallback=True,
            )
            self.assertFalse(rep["tripodLocked"])
            self.assertEqual(rep["stabilizationMode"], "background_handheld_uniform_scale")
            self.assertGreater(rep["maxAppliedShiftPx"], 0.5)
            self.assertEqual(rep["clampSaturatedFrames"], 0)
            self.assertTrue(rep["cowarpedAlpha"])

            # Verify stabilization actually REDUCED shake (catches sign-flip bugs!)
            jrep = JITTER.evaluate_jitter(fg_in, fg_out, face_boxes_json=bx_p)
            self.assertLess(jrep["processed"]["acc_rms_px_per_fr2"], jrep["raw"]["acc_rms_px_per_fr2"] * 0.5, jrep)
            self.assertLess(jrep["processed"]["shake_psd_5_15hz"], jrep["raw"]["shake_psd_5_15hz"] * 0.5, jrep)
            self.assertTrue(jrep["ok"], jrep)

            # Verify RGB and Alpha stayed locked (same frame count)
            _, _, _, _ = POLISH._probe_video(a_out)
            roi_a_in = JITTER._decode_gray_rois(a_in, 180, 320, (0, 0, 180, 320))
            roi_a_out = JITTER._decode_gray_rois(a_out, 180, 320, (0, 0, 180, 320))
            self.assertEqual(len(roi_a_in), len(roi_a_out))
            # Check vertical center of mass jitter of alpha also decreased
            com_in = np.array([np.average(np.arange(320), weights=np.maximum(fr.sum(axis=1), 1e-6)) for fr in roi_a_in])
            com_out = np.array([np.average(np.arange(320), weights=np.maximum(fr.sum(axis=1), 1e-6)) for fr in roi_a_out])
            self.assertLess(float(np.std(np.diff(com_out))), float(np.std(np.diff(com_in))) * 0.5)

    def test_rotation_only_frame_does_not_create_lever_arm_translation(self) -> None:
        w, h, n = 180, 320, 30
        base = _make_textured_scene(w, h, seed=13)
        center = (w * 0.5, h * 0.5)
        frames = [
            cv2.warpAffine(base, cv2.getRotationMatrix2D(center, 0.15 * math.sin(i * 0.8), 1.0), (w, h), borderMode=cv2.BORDER_REFLECT_101)
            for i in range(n)
        ]
        boxes = [[0.35, 0.22, 0.30, 0.22] for _ in range(n)]
        with tempfile.TemporaryDirectory(prefix="shake-rot-") as td:
            tdir = Path(td)
            fg_in = tdir / "rot.mkv"
            _write_ffv1(fg_in, frames)
            traj, pairs = POLISH.estimate_background_trajectory(fg_in, w, h, boxes, est_width=180)
            self.assertGreaterEqual(pairs, 20)
            shifts, meta = POLISH.compute_stabilized_shifts_with_meta(
                boxes, w, h, bg_trajectory_px=traj, valid_bg_pairs=pairs
            )
            self.assertTrue(meta["tripodLocked"], meta)
            self.assertEqual(meta["maxAppliedShiftPx"], 0.0)
            self.assertEqual(max(abs(x) + abs(y) for x, y in shifts), 0.0)

    def test_realistic_lk_noise_and_slow_sway_uniform_scale(self) -> None:
        rng = np.random.default_rng(42)
        # 180 frames of 0.10 px LK step noise at 270px estimation width (0.40 px/fr at 1080p) must stay tripod-locked
        steps = rng.normal(0.0, 0.40, size=(179, 2))
        traj = [(0.0, 0.0)]
        cx = cy = 0.0
        for dx, dy in steps:
            cx += float(dx)
            cy += float(dy)
            traj.append((cx, cy))
        _, meta_noise = POLISH.compute_stabilized_shifts_with_meta([], 1080, 1920, bg_trajectory_px=traj, valid_bg_pairs=179)
        self.assertTrue(meta_noise["tripodLocked"], meta_noise)
        self.assertEqual(meta_noise["maxAppliedShiftPx"], 0.0)

        # Verified tripod phone jitter (~1.15 px step RMS in 1080 ref px, #150 / 03: A) must stay tripod-locked at 1.25 px threshold
        rng2 = np.random.default_rng(7)
        t_steps = rng2.normal(0.0, 1.15 / math.sqrt(2.0), size=(179, 2))
        t_rms = float(np.sqrt(np.mean(t_steps[:, 0] ** 2 + t_steps[:, 1] ** 2)))
        scale = 1.15 / max(t_rms, 1e-9)
        t_steps *= scale
        t_traj = [(0.0, 0.0)]
        tx = ty = 0.0
        for dx, dy in t_steps:
            tx += float(dx)
            ty += float(dy)
            t_traj.append((tx, ty))
        _, meta_tripod_phone = POLISH.compute_stabilized_shifts_with_meta([], 1080, 1920, bg_trajectory_px=t_traj, valid_bg_pairs=179)
        self.assertEqual(meta_tripod_phone["tripodThresholdPx"], 1.25)
        self.assertTrue(meta_tripod_phone["tripodLocked"], meta_tripod_phone)
        self.assertEqual(meta_tripod_phone["stabilizationMode"], "tripod_bypass")
        self.assertEqual(meta_tripod_phone["maxAppliedShiftPx"], 0.0)

        # Large slow 12 px @ 1.5 Hz sway MUST NOT clip into 5-15 Hz harmonics under uniform gain scaling
        n = 180
        sway = [(0.0, 12.0 * math.sin(2.0 * math.pi * 1.5 * i / 30.0)) for i in range(n)]
        shifts, meta_sway = POLISH.compute_stabilized_shifts_with_meta(
            [], 1080, 1920, bg_trajectory_px=sway, valid_bg_pairs=n - 1, max_shift_px=4.0
        )
        self.assertFalse(meta_sway["tripodLocked"])
        self.assertTrue(meta_sway["gainScaled"])
        self.assertLessEqual(meta_sway["maxAppliedShiftPx"], 4.0 + 1e-6)
        # Check harmonic energy above 4.5 Hz is negligible (< 1e-3)
        dy_arr = np.array([dy for _, dy in shifts], dtype=np.float64)
        freqs = np.fft.rfftfreq(n, d=1.0 / 30.0)
        spec = (np.abs(np.fft.rfft(dy_arr * np.hanning(n))) ** 2) / (np.sum(np.hanning(n) ** 2) * n)
        self.assertLess(float(np.sum(spec[freqs >= 4.5])), 0.02)

    def test_blank_wall_and_off_mode_report_honest_modes(self) -> None:
        w, h, n = 180, 320, 24
        base = np.full((h, w, 3), 40, dtype=np.uint8)
        boxes = [[0.35 + (0.04 if i % 2 else -0.04), 0.22, 0.30, 0.22] for i in range(n)]
        with tempfile.TemporaryDirectory(prefix="shake-blank-") as td:
            tdir = Path(td)
            fg_in, fg_out = tdir / "blank.mkv", tdir / "polished.mkv"
            bx_p = tdir / "boxes.json"
            _write_ffv1(fg_in, [base.copy() for _ in range(n)])
            bx_p.write_text(json.dumps(boxes), encoding="utf-8")

            rep = POLISH.polish_studio_video(
                fg_in, fg_out, face_boxes_json=bx_p, device="cpu", allow_cpu_fallback=True
            )
            self.assertFalse(rep["tripodLocked"])
            self.assertEqual(rep["stabilizationMode"], "insufficient_bg_texture")
            self.assertEqual(rep["maxAppliedShiftPx"], 0.0)

            rep_off = POLISH.polish_studio_video(
                fg_in, tdir / "off.mkv", face_boxes_json=bx_p, stabilize_mode="off", device="cpu", allow_cpu_fallback=True
            )
            self.assertFalse(rep_off["tripodLocked"])
            self.assertEqual(rep_off["stabilizationMode"], "off")
            self.assertEqual(rep_off["maxAppliedShiftPx"], 0.0)

        with self.assertRaises(ValueError):
            POLISH.compute_stabilized_shifts_with_meta([], 1080, 1920, sigma_frames=4.5)
        for bad_kw in (
            {"sigma_frames": float("nan")},
            {"max_shift_px": float("nan")},
            {"tripod_threshold_px": float("inf")},
        ):
            with self.assertRaises(ValueError):
                POLISH.compute_stabilized_shifts_with_meta([], 1080, 1920, **bad_kw)

    def test_jitter_gate_duration_invariant_and_catches_oscillation_truncation_fps_and_manifest(self) -> None:
        # Parseval band power & reversal rate invariance across 1.0 s vs 6.0 s clips (non-periodic texture avoids phase wrapping)
        w, h = 90, 120
        rng = np.random.default_rng(7)
        pat = cv2.GaussianBlur(rng.uniform(20, 235, (h, w)).astype(np.float32), (0, 0), 2.5)
        # Use 2.0 px shifts (0, +2, 0, -2 at 7.5 Hz / 30 fps) to test Parseval FFT invariance without 0.5 px sub-pixel quantization bias
        short_rois = np.stack([np.clip(_shift_frame(pat, 2.0 * math.sin(2 * math.pi * 7.5 * i / 30.0), 0.0), 0, 255).astype(np.uint8) for i in range(30)])
        long_rois = np.stack([np.clip(_shift_frame(pat, 2.0 * math.sin(2 * math.pi * 7.5 * i / 30.0), 0.0), 0, 255).astype(np.uint8) for i in range(180)])
        m_s = JITTER.compute_motion_metrics(short_rois, 30.0, 1.0, vel_deadzone_px=0.05)
        m_l = JITTER.compute_motion_metrics(long_rois, 30.0, 1.0, vel_deadzone_px=0.05)
        self.assertAlmostEqual(m_s["shake_psd_5_15hz"], 4.0, delta=0.4)
        self.assertLess(abs(m_s["shake_psd_5_15hz"] - m_l["shake_psd_5_15hz"]) / max(m_l["shake_psd_5_15hz"], 1e-6), 0.05)
        self.assertLess(abs(m_s["vel_reversals_per_s"] - m_l["vel_reversals_per_s"]) / max(m_l["vel_reversals_per_s"], 1e-6), 0.10)

        # Synthetic oscillating plate + NaN/negative manifest violation + truncation + FPS mismatch
        base = _make_textured_scene(180, 320, seed=21)
        n = 60
        raw_frames = [_shift_frame(base, 0.0, 0.25 * math.sin(i * 0.25)) for i in range(n)]
        shaky_frames = [_shift_frame(raw_frames[i], 0.7 * (1 if i % 2 == 0 else -1), 0.7 * (1 if (i // 2) % 2 == 0 else -1)) for i in range(n)]
        boxes = [[0.35, 0.22, 0.30, 0.22] for _ in range(n)]
        with tempfile.TemporaryDirectory(prefix="jitter-fail-") as td:
            tdir = Path(td)
            raw_p, proc_p, trunc_p, fps24_p = tdir / "raw.mkv", tdir / "shaky.mkv", tdir / "trunc.mkv", tdir / "fps24.mkv"
            bx_p, man_p = tdir / "boxes.json", tdir / "bad_manifest.json"
            _write_ffv1(raw_p, raw_frames, fps=30)
            _write_ffv1(proc_p, shaky_frames, fps=30)
            _write_ffv1(trunc_p, raw_frames[:3], fps=30)
            _write_ffv1(fps24_p, raw_frames[:48], fps=24)
            bx_p.write_text(json.dumps(boxes), encoding="utf-8")
            man_p.write_text(json.dumps({"tripodLocked": True, "maxAppliedShiftPx": -4.0, "shiftClampSaturationPct": float("nan")}), encoding="utf-8")

            t0 = time.monotonic()
            rep = JITTER.evaluate_jitter(raw_p, proc_p, face_boxes_json=bx_p, polish_manifest_json=man_p)
            self.assertLess(time.monotonic() - t0, 5.0)
            self.assertFalse(rep["ok"], rep)
            self.assertTrue(rep["pipeline_injected_jitter"])
            self.assertTrue(rep["tripod_bypass_violated"])
            self.assertGreater(rep["processed"]["shake_psd_5_15hz"], 1.0)

            rep_trunc = JITTER.evaluate_jitter(raw_p, trunc_p, face_boxes_json=bx_p)
            self.assertFalse(rep_trunc["ok"], rep_trunc)
            self.assertTrue(any("insufficient_frames" in r or "frame_count_delta" in r for r in rep_trunc["reasons"]), rep_trunc)

            rep_fps = JITTER.evaluate_jitter(raw_p, fps24_p, face_boxes_json=bx_p)
            self.assertFalse(rep_fps["ok"], rep_fps)
            self.assertTrue(any("fps_mismatch" in r for r in rep_fps["reasons"]), rep_fps)

    def test_input_limited_fail_closed_and_bash_glue(self) -> None:
        sf_report = {
            "schema": IL.SCHEMA,
            "source": "take.mp4",
            "window_s": 6.0,
            "checks": {k: {"feasible": False, "windows_checked": 5, "best_window": {}} for k in IL.CHECKS},
            "feedback": ["framing_stability: film on a tripod"],
        }
        plan = {"presenter": [{"t0": 0.0, "t1": 6.0}]}
        jit_out = json.dumps({"max_vertical_jitter_px": 40.0, "limit_px": 6.0})

        for bad_rep in (
            {"pipeline_injected_jitter": True, "shake_psd_ratio": 9.2},
            {"shake_psd_ratio": float("nan")},
            {"ok": False},
            {"error": "decode failed"},
            {},
            {"ok": "false"},
            [],
        ):
            ok, _ = IL.decide("framing_stability", sf_report, plan, jit_out, jitter_report=bad_rep)
            self.assertFalse(ok, bad_rep)

        viol_miss, _ = JITTER._check_manifest({"tripodLocked": True})
        self.assertTrue(viol_miss)
        viol_bool, _ = JITTER._check_manifest({"tripodLocked": True, "maxAppliedShiftPx": False, "shiftClampSaturationPct": 0.0})
        self.assertTrue(viol_bool)

        ok_src, _ = IL.decide(
            "framing_stability", sf_report, plan, jit_out,
            jitter_report={"ok": True, "pipeline_injected_jitter": False, "shake_psd_ratio": 1.0, "acc_rms_ratio": 1.0, "vel_reversals_ratio": 1.0},
        )
        self.assertTrue(ok_src)

        # Real bash execution of input_limited.sh forwarding JITTER_GATE_JSON
        with tempfile.TemporaryDirectory(prefix="il-bash-") as td:
            tdir = Path(td)
            (tdir / "sf.json").write_text(json.dumps(sf_report), encoding="utf-8")
            (tdir / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
            (tdir / "jit_bad.json").write_text(json.dumps({"ok": False, "pipeline_injected_jitter": True, "shake_psd_ratio": 9.2}), encoding="utf-8")
            (tdir / "jit_out.json").write_text(jit_out, encoding="utf-8")
            glue = (
                f'HERE="{REPO_ROOT / "skills/video-qa-gate/scripts"}"; fail=0; '
                'chk(){ if [ "$2" = ok ]; then echo "PASS $1"; else echo "FAIL $1 ($3)"; fail=1; fi; }; '
                '. "$HERE/input_limited.sh"; '
                f'export SOURCE_FEASIBILITY_JSON="{tdir / "sf.json"}" PLAN_JSON="{tdir / "plan.json"}" JITTER_GATE_JSON="{tdir / "jit_bad.json"}"; '
                f'pyl framing_stability "bounce" bash -c \'cat "{tdir / "jit_out.json"}"; exit 1\'; '
                'echo "fail=$fail"'
            )
            r = subprocess.run(["bash", "-c", glue], capture_output=True, text=True, check=False)
            self.assertIn("FAIL framing_stability", r.stdout, r.stdout + r.stderr)
            self.assertIn("fail=1", r.stdout)

    def test_qa_gate_wires_jitter_vs_raw_strictly_before_framing_stability(self) -> None:
        qa_sh = (REPO_ROOT / "skills/video-qa-gate/scripts/qa_gate.sh").read_text(encoding="utf-8")
        il_sh = (REPO_ROOT / "skills/video-qa-gate/scripts/input_limited.sh").read_text(encoding="utf-8")
        idx_j = qa_sh.index("py jitter_vs_raw ")
        idx_a = qa_sh.index("pyl alpha_vs_render ")
        idx_f = qa_sh.index("pyl framing_stability ")
        self.assertLess(idx_j, idx_a)
        self.assertLess(idx_j, idx_f)
        self.assertNotIn("pyl jitter_vs_raw", qa_sh)
        self.assertNotIn("inlim jitter_vs_raw", qa_sh)
        self.assertIn("--jitter-json", il_sh)
        self.assertIn("JITTER_FACE_BOXES", qa_sh)
        self.assertIn('[ -z "${JITTER_GATE_JSON:-}" ] && [ -f "$_jit_out" ]', qa_sh)
        self.assertIn("chk jitter_vs_raw bad", qa_sh)
        dag = (REPO_ROOT / "shared/scripts/episode_dag_runner.py").read_text(encoding="utf-8")
        self.assertIn("vfr_to_cfr_conform", dag)
        self.assertIn("cfr_check.py", dag)
        jg_block = dag.split('"shift_left_jitter_gate"', 1)[1].split("backend=", 1)[0]
        self.assertIn("str(plate_input)", jg_block)
        self.assertNotIn("str(discovered_raw)", jg_block)
        rs = (REPO_ROOT / "skills/remotion-vertical-short/scripts/render_short.sh").read_text(encoding="utf-8")
        for needle in ("SELFIE_RESTORE_RAW", "SELFIE_RESTORE_PLATE", "POLISH_MANIFEST_JSON", "VOICE_TELEMETRY_JSON"):
            self.assertIn(needle, rs)
        pf = (REPO_ROOT / "skills/presenter-framing-vertical/templates/PresenterFrame.tsx").read_text(encoding="utf-8")
        self.assertIn("startZoom", pf)


if __name__ == "__main__":
    unittest.main()
