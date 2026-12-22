#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Camera moves (skills/camera-moves) and the pixel transformation intro (skills/pixel-transform-intro): CPU only, synthetic fixtures.

Remotion maths is checked against values recorded from the REAL remotion@4.0.549 package (numbers identical to 4.0.548, A/B 2026-12-14) (tests/fixtures/camera_fx/remotion_goldens.json,
regenerate with skills/camera-moves/scripts/gen_remotion_goldens.mjs). The TypeScript twins run in plain Node (type stripping, Node 22.6+).
"""
from __future__ import annotations

import copy
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
CAM = ROOT / "skills/camera-moves"
PIX = ROOT / "skills/pixel-transform-intro"
for p in (ROOT / "shared/scripts", CAM / "scripts", PIX / "scripts"):
    sys.path.insert(0, str(p))
import camera_moves as cm  # noqa: E402
import camera_qa as cq  # noqa: E402
import house_standards as hs  # noqa: E402
import pixel_transform as pt  # noqa: E402
import remotion_math as rm  # noqa: E402
import sys as _sys
if str(Path(__file__).resolve().parent) not in _sys.path:
    _sys.path.insert(0, str(Path(__file__).resolve().parent))
from overlay_support import overlay_path  # private brand overlay fallback

GOLD = json.loads((ROOT / "tests/fixtures/camera_fx/remotion_goldens.json").read_text(encoding="utf-8"))
EXAMPLE = json.loads((CAM / "templates/camera-plan.example.json").read_text(encoding="utf-8"))
NODE = shutil.which("node")
REQUIRE = os.environ.get("REQUIRE_TOOLS") == "1"


def node(*args: str) -> str:
    if not NODE:
        if REQUIRE:
            raise AssertionError("node is required (REQUIRE_TOOLS=1)")
        raise unittest.SkipTest("node not installed")
    return subprocess.run([NODE, "--no-warnings", *args], capture_output=True, text=True, check=True).stdout


class TestRemotionMaths(unittest.TestCase):
    def test_random_matches_the_real_package(self) -> None:
        self.assertEqual(len(GOLD["random"]), 984)
        for seed, v in GOLD["random"].items():
            self.assertEqual(rm.random(seed), v, seed)
        for k, v in GOLD["random_numeric"].items():
            self.assertEqual(rm.random(float(k) if "." in k else int(k)), v)

    def test_spring_matches_the_real_package(self) -> None:
        self.assertEqual(GOLD["remotion_version"], "4.0.549")
        for s in GOLD["springs"]:
            for f, v in enumerate(s["values"]):
                self.assertAlmostEqual(rm.spring(f, s["fps"], s["damping"], s["stiffness"], s["mass"]), v, places=12)


class TestCameraPlan(unittest.TestCase):
    def fails(self, plan: dict) -> set[str]:
        return {r.cid for r in cm.check(plan) if r.status == "FAIL"}

    def test_example_plan_passes_every_rule(self) -> None:
        res = cm.check(EXAMPLE)
        self.assertEqual([r.line() for r in res if r.status != "PASS"], [])
        self.assertEqual(cm.main(["check", str(CAM / "templates/camera-plan.example.json")]), 0)

    def test_zoom_peak_includes_spring_overshoot_and_feeds_the_gate(self) -> None:
        plan = {"schema": cm.SCHEMA, "fps": 30, "duration_frames": 120, "frame": {"w": 1080, "h": 1920}, "start": {"scale": 1.0, "origin": {"x": 0.5, "y": 0.22}},
                "moves": [{"id": "p", "type": "punch_in", "t0": 5, "amount": 0.1, "hold_frames": 45}]}
        self.assertGreater(cm.zoom_max(plan), 1.1, "a spring punch-in overshoots its target; the gate must see the peak")
        self.assertLess(cm.zoom_max(plan), 1.12)
        self.assertEqual(cm.qa_plan_fragment(plan)["presenter"][0]["zoom_max"], round(cm.zoom_max(plan), 6))

    def test_zoom_over_the_house_cap_fails(self) -> None:
        cap = float(hs.get("qa_thresholds.presenter_zoom_max"))
        plan = copy.deepcopy(EXAMPLE)
        plan["moves"][1]["to"] = round(cap + 0.05, 3)
        self.assertIn("zoom_cap", self.fails(plan))

    def test_small_source_cannot_hide_behind_a_small_zoom(self) -> None:
        plan = copy.deepcopy(EXAMPLE)
        plan["plate"]["src"] = {"w": 720, "h": 1280}   # fit scale 1.5: even zoom 1.0 magnifies past the cap
        self.assertIn("effective_upscale", self.fails(plan))

    def test_warping_moves_and_keys_are_refused(self) -> None:
        for extra in ({"rotate": 3}, {"skewX": 4}, {"perspective": 800}, {"blur": 6}, {"warp": 1}, {"scaleX": 1.1}):
            plan = copy.deepcopy(EXAMPLE)
            plan["moves"][1].update(extra)
            self.assertIn("rigid_only", self.fails(plan), extra)
        plan = copy.deepcopy(EXAMPLE)
        plan["moves"].append({"id": "x", "type": "fisheye", "t0": 1, "t1": 2})
        self.assertIn("rigid_only", self.fails(plan))

    def test_ramp_rules(self) -> None:
        fast = copy.deepcopy(EXAMPLE); fast["moves"][1].update(t0=30, t1=36)
        self.assertIn("ramp_shape", self.fails(fast), "a 6 frame ramp is a punch_in, not a push_in")
        wrong = copy.deepcopy(EXAMPLE); wrong["moves"][1]["type"] = "pull_out"
        self.assertIn("ramp_shape", self.fails(wrong))
        jump = copy.deepcopy(EXAMPLE); jump["moves"][1]["from"] = 1.1
        self.assertIn("ramp_shape", self.fails(jump))
        both = copy.deepcopy(EXAMPLE); both["moves"][2]["t0"] = 100
        self.assertIn("scale_moves_do_not_overlap", self.fails(both))

    def test_punch_and_shake_limits(self) -> None:
        pi = hs.get("camera.punch_in"); sh = hs.get("camera.shake")
        plan = copy.deepcopy(EXAMPLE); plan["moves"][2]["amount"] = pi["amount_max"] + 0.05
        self.assertIn("punch_and_shake_limits", self.fails(plan))
        plan = copy.deepcopy(EXAMPLE); plan["moves"][3]["frames"] = sh["max_frames"] + 1
        self.assertIn("punch_and_shake_limits", self.fails(plan))

    def test_angle_cuts(self) -> None:
        tiny = copy.deepcopy(EXAMPLE); tiny["moves"][4]["scale"] = 1.07   # 1.06 -> 1.07: not a new angle
        self.assertIn("angle_cuts", self.fails(tiny))
        strobe = copy.deepcopy(EXAMPLE)
        strobe["moves"].append({"id": "c2", "type": "angle_cut", "t": 250, "scale": 1.0})
        self.assertIn("angle_cuts", self.fails(strobe))
        moved = copy.deepcopy(EXAMPLE); moved["moves"][4].update(scale=1.07, origin={"x": 0.3, "y": 0.22})
        self.assertNotIn("angle_cuts", self.fails(moved), "a moved origin is a visible reframe even at a similar scale")

    def test_eye_line_and_headroom_are_predicted(self) -> None:
        low = copy.deepcopy(EXAMPLE); low["plate"]["geometry"]["eye_y_frac"] = 0.50
        self.assertIn("eye_line_band", self.fails(low))
        cut_hair = copy.deepcopy(EXAMPLE); cut_hair["start"]["origin"] = {"x": 0.5, "y": 0.0}; cut_hair["plate"]["geometry"]["hair_top_y_frac"] = 0.06
        self.assertIn("headroom_band", self.fails(cut_hair))
        no_geo = copy.deepcopy(EXAMPLE); del no_geo["plate"]["geometry"]
        self.assertEqual([r.status for r in cm.check(no_geo) if r.cid == "eye_line_band"], ["WARN"], "never a silent pass")

    def test_camera_must_hold_through_the_ending_freeze(self) -> None:
        plan = copy.deepcopy(EXAMPLE); plan["static_from_frame"] = 300
        self.assertIn("static_ending", self.fails(plan))

    def test_ts_twin_equals_python_frame_by_frame(self) -> None:
        out = json.loads(node(str(CAM / "scripts/camera_math_eval.mjs"), str(CAM / "templates/camera-plan.example.json")))
        py = cm.sample(EXAMPLE)
        self.assertEqual(len(out), len(py))
        worst = max(abs(a[k] - b[k]) for a, b in zip(py, out) for k in ("scale", "ox", "oy", "dx", "dy"))
        self.assertLess(worst, 1e-9)

    def test_ts_defaults_equal_the_house_file(self) -> None:
        d = json.loads(node(str(CAM / "scripts/camera_math_eval.mjs"), "--defaults"))
        pi = hs.get("camera.punch_in")
        self.assertEqual(d["punch_in"]["amount"], pi["amount"])
        self.assertEqual(d["punch_in"]["hold_frames"], pi["hold_frames"])
        self.assertEqual(d["punch_in"]["release_frames"], pi["release_frames"])
        self.assertEqual(d["punch_in"]["spring"], pi["spring"])
        self.assertEqual(d["punch_in"]["release_damping"], pi["release_damping"])
        self.assertEqual(d["ramp_ease"], hs.get("camera.ramp.default_ease"))
        self.assertEqual(d["shake_tau_frames"], hs.get("camera.shake.tau_frames"))


# ------------------------------------------------------------------------------------------------ rendered camera QA
W, H = 360, 640


def texture() -> np.ndarray:
    import cv2
    rng = np.random.default_rng(7)
    img = np.full((H, W, 3), 90, np.uint8)
    for _ in range(400):
        c = tuple(int(x) for x in rng.integers(20, 235, 3)); p = (int(rng.integers(0, W)), int(rng.integers(0, H)))
        if rng.random() < 0.5:
            cv2.circle(img, p, int(rng.integers(3, 14)), c, -1)
        else:
            cv2.rectangle(img, p, (p[0] + int(rng.integers(4, 22)), p[1] + int(rng.integers(4, 22))), c, -1)
    return cv2.GaussianBlur(img, (0, 0), 0.8)


PLAN = {"schema": cm.SCHEMA, "fps": 30, "duration_frames": 72, "frame": {"w": 1080, "h": 1920}, "start": {"scale": 1.0, "origin": {"x": 0.5, "y": 0.22}},
        "moves": [{"id": "push", "type": "push_in", "t0": 0, "t1": 66, "to": 1.12}]}


def render(kind: str = "rigid") -> list[np.ndarray]:
    import cv2
    img = texture(); out = []
    for f in range(PLAN["duration_frames"]):
        s = cm.evaluate(PLAN, f); sc, ox, oy = s["scale"], s["ox"] * W, s["oy"] * H
        if kind == "dup":
            s = cm.evaluate(PLAN, (f // 3) * 3); sc = s["scale"]
        M = np.float32([[sc, 0, ox - sc * ox], [0, sc, oy - sc * oy]])
        if kind == "perspective":
            k = f / 66 * 0.05 * W
            P = cv2.getPerspectiveTransform(np.float32([[0, 0], [W, 0], [W, H], [0, H]]), np.float32([[k, k], [W - k, 0], [W, H], [0, H]]))
            fr = cv2.warpPerspective(img, P @ np.vstack([M, [0, 0, 1]]), (W, H), borderMode=cv2.BORDER_REPLICATE)
        elif kind == "rotate":
            fr = cv2.warpAffine(img, cv2.getRotationMatrix2D((ox, oy), f / 66 * 2.0, sc), (W, H), borderMode=cv2.BORDER_REPLICATE)
        elif kind == "nonuniform":
            sx = sc * (1 + 0.05 * f / 66)
            fr = cv2.warpAffine(img, np.float32([[sx, 0, ox - sx * ox], [0, sc, oy - sc * oy]]), (W, H), borderMode=cv2.BORDER_REPLICATE)
        else:
            fr = cv2.warpAffine(img, M, (W, H), borderMode=cv2.BORDER_REPLICATE)
            if kind == "smear" and f >= 20:
                fr = cv2.GaussianBlur(fr, (0, 0), 1.2)
        out.append(cv2.cvtColor(fr, cv2.COLOR_BGR2GRAY))
    return out


class TestCameraRenderQa(unittest.TestCase):
    def statuses(self, kind: str, plan=PLAN) -> dict[str, str]:
        return {r.cid: r.status for r in cq.check(render(kind), plan)}

    def test_a_real_rigid_zoom_passes(self) -> None:
        st = self.statuses("rigid")
        self.assertEqual({k: v for k, v in st.items() if v != "PASS"}, {})

    def test_warped_rotated_stretched_smeared_and_held_frames_fail(self) -> None:
        for kind, cid in (("perspective", "rigid_motion"), ("rotate", "rigid_motion"), ("nonuniform", "rigid_motion"), ("smear", "no_smear"), ("dup", "no_duplicate_frames")):
            self.assertEqual(self.statuses(kind)[cid], "FAIL", kind)

    def test_rendered_zoom_that_ignores_the_plan_fails(self) -> None:
        other = copy.deepcopy(PLAN); other["moves"][0]["to"] = 1.05
        self.assertEqual(self.statuses("rigid", other)["zoom_trace"], "FAIL")

    def test_cli_on_a_video_file(self) -> None:
        if not shutil.which("ffmpeg"):
            if REQUIRE:
                self.fail("ffmpeg is required")
            self.skipTest("ffmpeg not installed")
        with tempfile.TemporaryDirectory(dir=ROOT / "tests/fixtures/camera_fx") as d:
            raw = Path(d) / "plate.gray"; raw.write_bytes(b"".join(f.tobytes() for f in render("rigid")))
            vid = Path(d) / "plate.mkv"; plan = Path(d) / "plan.json"; plan.write_text(json.dumps(PLAN), encoding="utf-8")
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "gray", "-s", f"{W}x{H}", "-r", "30", "-i", str(raw), "-c:v", "ffv1", str(vid)], check=True)
            self.assertEqual(cq.main([str(vid), "--plan", str(plan), "--width", str(W)]), 0)


# ------------------------------------------------------------------------------------------------ pixel transformation intro
PARAMS = pt.load_params()
BOX = [300.0, 150.0, 780.0, 790.0]


def synthetic_frames(reverse: bool = False, n: int = 12, seed_swap: bool = False, cover_face: bool = False, soft: bool = False) -> tuple[list[np.ndarray], list]:
    params = copy.deepcopy(PARAMS)
    if seed_swap:
        params["dissolve"]["seed"] = "q{r}-{c}"
    plate = np.zeros((1920, 1080, 3), np.uint8)
    yy, xx = np.mgrid[0:1920, 0:1080]
    plate[..., 0] = (xx * 255 // 1080); plate[..., 1] = (yy * 255 // 1920); plate[..., 2] = 160
    frames, boxes = [], []
    for i in range(n):
        box = None if cover_face else pt.keepout_box(PARAMS, BOX, 1.0)
        m = pt.mask(params, i, reverse, box)
        a = (m[..., 3:4] > 0)
        fr = np.where(a, m[..., :3], plate)
        if soft:   # a crossfade instead of hard blocks
            fr = (0.5 * m[..., :3] * a + (1 - 0.5 * a) * plate).astype(np.uint8)
        frames.append(fr.astype(np.uint8)); boxes.append(pt.keepout_box(PARAMS, BOX, 1.0))
    return frames, boxes


class TestPixelTransformIntro(unittest.TestCase):
    def failing(self, frames, boxes, reverse=False) -> set[str]:
        return {r.cid for r in pt.check_frames(PARAMS, frames, reverse, boxes) if r.status == "FAIL"}

    def test_model_matches_the_real_render_numbers(self) -> None:
        g = PARAMS["grid"]
        self.assertEqual((g["cols"], g["rows"], g["pitch_y"], g["cell_h"]), (12, 22, 87.3, 88.3))
        self.assertEqual(PARAMS["dissolve"]["len_frames"], 12)
        self.assertEqual(hs.get("pixel_transform.grid"), {"cols": 12, "rows": 22})
        lo, hi = hs.get("pixel_transform.dissolve_len_frames")
        self.assertTrue(lo <= PARAMS["dissolve"]["len_frames"] <= hi)
        c0 = pt.cells(PARAMS, 0)
        self.assertEqual(c0, [], "frame 0 of a forward dissolve draws nothing")
        self.assertEqual(len(pt.cells(PARAMS, 12)), 22 * 12, "the last step covers every cell")
        self.assertEqual(len(pt.cells(PARAMS, 12, reverse=True)), 0)
        self.assertTrue(all(k == ("accent" if (r + c) % 7 == 0 else "ink") for r, c, k in pt.cells(PARAMS, 8)))

    def test_order_is_remotion_random(self) -> None:
        for r in range(22):
            for c in range(12):
                self.assertEqual(pt.threshold(PARAMS, r, c), GOLD["random"][f"w{r}-{c}"])

    def test_face_box_cells_are_never_drawn(self) -> None:
        box = pt.keepout_box(PARAMS, BOX, 1.06)
        for i in range(13):
            for r, c, _ in pt.cells(PARAMS, i, False, box):
                self.assertFalse(pt.hits_keepout(PARAMS, r, c, box))
        self.assertEqual(pt.keepout_box(PARAMS, None, 1.0), PARAMS["dissolve"]["keepout"]["fallback_box"])

    def test_cold_open_timeline(self) -> None:
        t = lambda f: pt.timeline(PARAMS, f)
        self.assertEqual(t(0)["plate_scale"], 1.0)
        self.assertGreater(t(40)["plate_scale"], 1.05)
        self.assertEqual(t(21)["shake_dx"], 0.0)
        self.assertNotEqual(t(23)["shake_dx"], 0.0)
        self.assertEqual(t(40)["dissolve_frame"], 0); self.assertEqual(t(51)["dissolve_frame"], 11); self.assertIsNone(t(52)["dissolve_frame"])
        self.assertEqual((t(51)["layer"], t(52)["layer"]), ("plate", "title_card"))
        self.assertEqual((t(52)["typed_chars"], t(62)["typed_chars"]), (0, 11))

    def test_a_faithful_render_passes(self) -> None:
        for reverse in (False, True):
            frames, boxes = synthetic_frames(reverse)
            res = pt.check_frames(PARAMS, frames, reverse, boxes)
            self.assertEqual([r.line() for r in res if r.status != "PASS"], [], reverse)

    def test_infidelity_fails(self) -> None:
        frames, boxes = synthetic_frames(seed_swap=True)
        self.assertIn("cells_match_model", self.failing(frames, boxes), "a different cell order is a different effect")
        frames, boxes = synthetic_frames(soft=True)
        self.assertIn("cells_match_model", self.failing(frames, boxes), "a crossfade is not hard-edged blocks")
        frames, boxes = synthetic_frames(cover_face=True)
        self.assertIn("face_clear", self.failing(frames, boxes), "cells over the face must fail")
        frames, boxes = synthetic_frames(n=20)
        self.assertIn("dissolve_length", self.failing(frames, boxes))
        frames, boxes = synthetic_frames(reverse=True)
        self.assertIn("coverage_monotone", self.failing(frames, boxes, reverse=False), "a reverse dissolve judged as forward grows the wrong way")

    def test_ts_twin_draws_the_same_cells(self) -> None:
        const = json.loads(node(str(PIX / "scripts/pixel_math_eval.mjs"), "--constants"))
        g, d = PARAMS["grid"], PARAMS["dissolve"]
        self.assertEqual((const["cols"], const["rows"], const["pitch_x"], const["pitch_y"], const["cell_w"], const["cell_h"]),
                         (g["cols"], g["rows"], g["pitch_x"], g["pitch_y"], g["cell_w"], g["cell_h"]))
        self.assertEqual((const["accent_every"], const["len"], const["ink"], const["accent"]), (d["accent_every"], d["len_frames"], d["ink"], d["accent"]))
        for frame, rev, box in ((0, False, None), (5, False, None), (9, False, [300, 0, 800, 900]), (4, True, [10, 10, 500, 700]), (11, True, None)):
            args = [str(PIX / "scripts/pixel_math_eval.mjs"), str(frame), "12"] + (["--reverse"] if rev else []) + (["--box", ",".join(map(str, box))] if box else [])
            ts = [tuple(x) for x in json.loads(node(*args))]
            self.assertEqual(ts, [tuple(x) for x in pt.cells(PARAMS, frame, rev, box)], (frame, rev, box))


class TestQaDeclarations(unittest.TestCase):
    """Each new skill declares its QA items (docs/skill-map/QA_SCHEMA.md on ChaosEngine/skill-tree): schema string, house-key thresholds only, scripts exist."""

    def load(self, skill: str) -> dict:
        try:
            import yaml
        except ImportError:
            raise unittest.SkipTest("PyYAML not installed")
        return yaml.safe_load((ROOT / "skills" / skill / "qa.yaml").read_text(encoding="utf-8"))

    def test_declarations(self) -> None:
        house = json.loads((ROOT / "shared/house-standards.json").read_text(encoding="utf-8"))
        ids = set()
        for skill in ("camera-moves", "pixel-transform-intro"):
            d = self.load(skill)
            self.assertEqual((d["schema"], d["skill"]), ("video-producer/skill-qa/v1", skill))
            self.assertTrue(d["items"])
            for it in d["items"]:
                self.assertTrue(it["id"].startswith(skill + "."), it["id"]); self.assertNotIn(it["id"], ids); ids.add(it["id"])
                self.assertIn(it["kind"], ("mechanical", "manual")); self.assertIn(it["severity"], ("blocker", "major", "minor"))
                if it["kind"] == "mechanical":
                    s = it["check"]["script"]; self.assertTrue(s.startswith("skill:"))
                    name, rel = s[len("skill:"):].split("/", 1)
                    self.assertTrue((ROOT / "skills" / name / rel).is_file(), s)
                else:
                    self.assertTrue(it["manual"]["how"] and it["manual"]["evidence"], it["id"])
                for t in it.get("thresholds", []):
                    node_ = house
                    for part in t["key"].split("."):
                        self.assertIn(part, node_, f"{it['id']}: unknown house key {t['key']}"); node_ = node_[part]
                self.assertNotRegex(json.dumps(it.get("description", "")) + json.dumps(it.get("thresholds", [])), r"\b\d+\.\d+\b|=\s*\d", "a qa.yaml never writes a number")
        wanted = {"camera-moves.zoom_limits", "camera-moves.headroom_eye_line_predicted", "camera-moves.overlays_stay_outside_the_rig", "pixel-transform-intro.fidelity_to_v4", "pixel-transform-intro.face_clear"}
        self.assertTrue(wanted <= ids)


class TestRegistration(unittest.TestCase):
    def test_house_keys_are_owned_by_the_new_cards(self) -> None:
        for card, key in (("camera-moves", "camera"), ("pixel-transform-intro", "pixel_transform")):
            text = (ROOT / "cards/aspects" / f"{card}.md").read_text(encoding="utf-8")
            self.assertIn(f"owns: [{key}]", text)
            self.assertIn(f"skills/{card}", text)

    def test_skills_are_in_router_agents_readme(self) -> None:
        for name in ("camera-moves", "pixel-transform-intro"):
            self.assertIn(f"`skills/{name}`", (ROOT / "references/house/router.md").read_text(encoding="utf-8"))
            self.assertIn(name, (ROOT / "AGENTS.md").read_text(encoding="utf-8"))
            self.assertIn(name, (ROOT / "README.md").read_text(encoding="utf-8"))
            self.assertIn(name, (overlay_path("cards/media-types/omg-short.md")).read_text(encoding="utf-8"))

    def test_templates_are_neutral_and_never_warp(self) -> None:
        import re
        for p in (CAM / "templates").glob("*.ts*"):
            code = re.sub(r"/\*.*?\*/", "", p.read_text(encoding="utf-8"), flags=re.S)
            code = "\n".join(l for l in code.splitlines() if not l.strip().startswith("//"))
            for bad in (r"rotate\(", r"skew", r"perspective", r"filter:\s*[\"'`]blur", r"rotateX", r"rotateY"):
                self.assertIsNone(re.search(bad, code), f"{p.name}: {bad} would bend or smear the plate")


if __name__ == "__main__":
    unittest.main()
