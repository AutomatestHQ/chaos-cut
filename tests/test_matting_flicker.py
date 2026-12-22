"""video-matting-flicker-free: flicker metrics on synthetic clips (numpy only, CPU, < 10 s).
Stable clip passes every gate; clips with edge flicker, a flash, a transient hole, a face dip or background fog fail the matching gate; the fog clean-up removes the fog.
Runs under unittest (CI) and pytest."""
import importlib.util
import json
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "skills/video-matting-flicker-free/scripts/matte_flicker.py"
AC = ROOT / "skills/video-matting-flicker-free/scripts/alpha_cleanup.py"
spec = importlib.util.spec_from_file_location("matte_flicker", SCRIPT)
mf = importlib.util.module_from_spec(spec); spec.loader.exec_module(mf)
T = json.loads((ROOT / "shared/house-standards.json").read_text(encoding="utf-8"))["qa_thresholds"]["matte_flicker"]
W, H, N = 120, 200, 40
PRM = {"motion_thr": T["motion_thr"], "motion_box": T["motion_box"], "flash_area_pct": T["flash_area_pct"]}


def _blur3(x):
    p = np.pad(x, 1, mode="edge")
    return sum(p[i:i + x.shape[0], j:j + x.shape[1]] for i in range(3) for j in range(3)) / 9.0


def synth(kind="stable", seed=0):
    """Presenter = head ellipse + body block, drifting 0.25 px/frame; static textured room behind.
    Person and room differ in luma (as in a lit take); a zero-contrast moving edge is the static test's known blind spot (SKILL.md)."""
    rng = np.random.default_rng(seed)
    yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
    room = rng.uniform(30, 120, (H, W)).astype(np.float32); room = _blur3(_blur3(room))
    skin = rng.uniform(170, 230, (H, W)).astype(np.float32); skin = _blur3(skin)
    alphas, lumas = [], []
    for t in range(N):
        cx = 60 + 0.25 * t
        head = ((xx - cx) / 18) ** 2 + ((yy - 55) / 24) ** 2 <= 1
        body = (np.abs(xx - cx) <= 34) & (yy >= 85)
        a = _blur3((head | body).astype(np.float32))
        a = np.clip(a, 0, 1)
        y = a * np.roll(skin, int(round(0.25 * t)), axis=1) + (1 - a) * room
        a = a.copy()
        if kind == "edge_flicker":
            band = (a > 0.02) & (a < 0.98)
            a[band] = np.clip(a[band] + rng.normal(0, 0.12, band.sum()), 0, 1)
        if kind == "flash" and t == 20:
            a[150:200, :] = 0.0    # a lower-body chunk drops out for one frame
        if kind == "hole" and t == 20:
            a[120:126, cx_i - 3 if (cx_i := int(cx)) else 0:cx_i + 3] = 0.0   # small transient hole inside the torso
        if kind == "fog":   # terraced semi-transparent room blobs away from the person, new shape every frame
            a[100:160, 0:15] = rng.uniform(0.1, 0.5, (60, 15)).astype(np.float32)
        if kind == "face_dip" and t in (15, 16):
            a[50:70, int(cx) - 8:int(cx) + 8] *= 0.85    # the face goes semi-transparent
        alphas.append(a); lumas.append(y)
    return alphas, lumas


def run(kind):
    a, y = synth(kind)
    m = mf.measure(iter(a), y, None, PRM)
    return m, mf.verdict(m, T)


# The exact set of gates each synthetic defect trips. Anything else firing means a gate that fires on everything; anything missing means a dead gate.
# A flash is also a hole (the chunk that drops out is inside the solid core) and fog is also edge noise: one physical event, two honest readings.
EXPECTED = {
    "stable": set(),
    "edge_flicker": {"edge_flicker_mean", "edge_flicker_p95"},
    "flash": {"flash_frames", "interior_hole_pct_max"},
    "hole": {"interior_hole_pct_max"},
    "face_dip": {"face_alpha_min", "face_dalpha_p95"},
    "fog": {"edge_flicker_mean", "edge_flicker_p95", "fog_pct_max", "fog_dalpha_mean"},
}


class Gates(unittest.TestCase):
    def test_every_defect_trips_exactly_its_own_gates_and_the_rest_stay_quiet(self):
        for kind, want in EXPECTED.items():
            m, fails = run(kind)
            self.assertEqual(set(fails), want, (kind, fails, m))

    def test_stable_clip_passes(self):
        m, fails = run("stable")
        self.assertEqual(fails, [], m)

    def test_edge_flicker_fails_the_edge_gate(self):
        m, fails = run("edge_flicker")
        self.assertIn("edge_flicker_mean", fails, m)

    def test_flash_frame_fails_the_flash_gate(self):
        m, fails = run("flash")
        self.assertIn("flash_frames", fails, m)

    def test_transient_hole_fails_the_hole_gate(self):
        m, fails = run("hole")
        self.assertIn("interior_hole_pct_max", fails, m)

    def test_face_dip_fails_the_face_gate(self):
        m, fails = run("face_dip")
        self.assertTrue({"face_alpha_min", "face_dalpha_p95"} & set(fails), (m, fails))


class FogGate(unittest.TestCase):
    def test_stable_clip_has_no_fog(self):
        m, _ = run("stable")
        self.assertEqual(m["fog_pct_max"], 0.0, m)

    def test_fog_clip_fails_the_fog_gate(self):
        m, fails = run("fog")
        self.assertTrue({"fog_pct_max", "fog_dalpha_mean"} & set(fails), (m, fails))
        self.assertGreater(m["fog_pct_max"], T["fog_pct_max_max"])

    def test_fog_gate_is_declared_in_qa_yaml(self):
        text = (ROOT / "skills/video-matting-flicker-free/qa.yaml").read_text(encoding="utf-8")
        self.assertIn("fog_pct_max_max", text); self.assertIn("fog_dalpha_mean_max", text)


class AlphaCleanup(unittest.TestCase):
    def _load(self):
        sp = importlib.util.spec_from_file_location("alpha_cleanup", AC)
        mod = importlib.util.module_from_spec(sp); sp.loader.exec_module(mod); return mod

    def _u8(self, frames):
        return [np.clip(f * 255 + 0.5, 0, 255).astype(np.uint8) for f in frames]

    def test_cleanup_removes_fog_and_keeps_the_person(self):
        ac = self._load(); a, y = synth("fog")
        out = [o.astype(np.float32) / 255 for o in ac.cleanup_stream(iter(self._u8(a)), None, "fog")]
        self.assertEqual(len(out), N)
        m = mf.measure(out, y, None, PRM)
        self.assertEqual(m["fog_pct_max"], 0.0, m)
        keep = [float(np.abs(o - r)[40:200, 30:90].mean()) for o, r in zip(out, a)]
        self.assertLess(max(keep), 0.02, max(keep))   # body area untouched

    def test_hair_prior_fills_a_notch_next_to_the_head(self):
        ac = self._load(); a, _ = synth("stable")
        notched = []
        for t, f in enumerate(a):
            g = f.copy(); cx = int(60 + 0.25 * t); g[40:75, cx - 18:cx - 6] = 0.0   # dark hair next to the head classed as background
            notched.append(g)
        box = lambda t: ((60 + 0.25 * t - 9) / W, 45 / H, 18 / W, 24 / H)
        boxes = [box(t) for t in range(N)]
        plain = [o.astype(np.float32) / 255 for o in ac.cleanup_stream(iter(self._u8(notched)), boxes, "fog", r0=14.0, r1=36.0, hair_r=63.0)]
        hair = [o.astype(np.float32) / 255 for o in ac.cleanup_stream(iter(self._u8(notched)), boxes, "fog_hair", r0=14.0, r1=36.0, hair_r=63.0)]   # px values are for a 540 px frame; this test frame is 120 px wide
        sl = (slice(45, 70), slice(int(60 + 0.25 * 20) - 17, int(60 + 0.25 * 20) - 8))
        self.assertGreater(hair[20][sl].mean(), plain[20][sl].mean() + 0.2)

    def test_fill_enclosed_holes_numpy_fallback_without_scipy(self):
        import builtins
        mask = np.zeros((9, 9), dtype=bool)
        mask[0, :] = True
        mask[8, :] = True
        mask[1:8, 1:8] = True
        mask[3:6, 3:6] = False
        mask[4, 0] = False  # Border-touching notch on col 0 exercises side-edge seed loop.
        mask[4, 1] = False
        real_import = builtins.__import__

        def _no_scipy(name, *args, **kwargs):
            if name == "scipy" or name.startswith("scipy."):
                raise ImportError("scipy disabled for fallback test")
            return real_import(name, *args, **kwargs)

        import unittest.mock as mock
        with mock.patch.object(builtins, "__import__", side_effect=_no_scipy):
            filled = mf._fill_enclosed_holes(mask)
        self.assertIsNotNone(filled)
        self.assertTrue(bool(filled[3:6, 3:6].all()))
        self.assertFalse(bool(filled[4, 0]))
        self.assertFalse(bool(filled[4, 1]))
        ghost = np.zeros((10, 10), dtype=np.float32)
        ghost[1:4, 1:4] = 0.3
        with mock.patch.object(builtins, "__import__", side_effect=_no_scipy):
            n_isl, px = mf._trailing_ghost_islands(ghost, 1.0, 4)
        self.assertEqual((n_isl, px), (1, 9))


if __name__ == "__main__":
    unittest.main()
