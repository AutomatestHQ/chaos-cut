#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Ambient background package: spec, schema, validator, looped motion, render QA, fframes codegen. CPU only, tiny synthetic fixtures, no Rust build."""
from __future__ import annotations

import copy
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image

sys.dont_write_bytecode = True  # never leave .pyc files inside skills/ (other tests scan those trees)
ROOT = Path(__file__).resolve().parents[1]
SK = ROOT / "skills/ambient-background-package"
sys.path.insert(0, str(SK / "scripts"))
sys.path.insert(0, str(ROOT / "shared/scripts"))
import ambient_motion as am  # noqa: E402
import ambient_qa as qa  # noqa: E402
import codegen_fframes_ambient as cg  # noqa: E402
import house_standards  # noqa: E402
import make_placeholder_ambient as mp  # noqa: E402
import preview_ambient_frames as pv  # noqa: E402
import validate_ambient_package as vp  # noqa: E402

def _read_skill_with_refs(p):
    txt = p.read_text(encoding='utf-8')
    ref = p.parent / 'references' / 'detailed-spec.md'
    if p.name == 'SKILL.md' and ref.is_file():
        txt = txt + '\n' + ref.read_text(encoding='utf-8')
    return txt


STATE = ROOT / ".chaos-engine-state"
STATE.mkdir(exist_ok=True)
FPS = 60
ENV = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")


def tmp() -> tempfile.TemporaryDirectory:
    return tempfile.TemporaryDirectory(dir=STATE, prefix="ambient-pkg-test-")


def load(p: Path) -> dict:
    return json.loads((p / "ambient.json").read_text(encoding="utf-8"))


def save(p: Path, m: dict) -> None:
    (p / "ambient.json").write_text(json.dumps(m), encoding="utf-8")


def make(base: Path, name="pkg", w=108, h=192, loop=8.0) -> Path:
    return mp.build(base / name, w, h, loop)


def grey(level: int, n: int, h=16, w=9) -> np.ndarray:
    return np.full((n, h, w, 3), level, dtype=np.uint8)


class TestSpecAndHouseKeys(unittest.TestCase):
    def test_skill_files_exist_and_frontmatter(self):
        t = (SK / "SKILL.md").read_text(encoding="utf-8")
        self.assertRegex(t, r"(?s)^---\nname: ambient-background-package\ndescription: Use when ")
        for f in ("references/SPEC.md", "schemas/ambient-manifest.schema.json", "templates/ambient.manifest.example.json", "scripts/validate_ambient_package.py",
                  "scripts/render_fframes_ambient.sh", "scripts/codegen_fframes_ambient.py", "scripts/check_ambient_render.py", "fframes-template/Cargo.toml",
                  "fframes-template/src/main.rs", "fframes-template/build.rs"):
            self.assertTrue((SK / f).is_file(), f)

    def test_scope_and_text_rule_are_everywhere(self):
        for f in ("skills/ambient-background-package/SKILL.md", "skills/ambient-background-package/references/SPEC.md", "AGENTS.md", "references/house/router.md"):
            t = (ROOT / f).read_text(encoding="utf-8")
            self.assertRegex(t, r"(?i)retro", f)  # ambient backgrounds are allowed for OMG since the owner request pt87u
            self.assertNotRegex(t, r"(?i)ambient[^\n]{0,80}(never (for )?retro|not for retro)", f)
            self.assertIn("Automatest", t, f)
            self.assertIn("mbient", t, f)
        for f in ("skills/ambient-background-package/SKILL.md", "skills/ambient-background-package/references/SPEC.md", "AGENTS.md", "cards/aspects/character-animation.md"):
            t = (ROOT / f).read_text(encoding="utf-8").lower()
            self.assertTrue("never renders text" in t or "never render text" in t or "never draws text" in t or "never any text" in t, f)
        scope = house_standards.get("ambient.scope")
        self.assertTrue(any("retro" in x.lower() for x in scope["allowed"]), scope)
        self.assertIn("never renders", house_standards.get("ambient.renderer.text_rule"))
        spec = (SK / "references/SPEC.md").read_text(encoding="utf-8")
        for needle in ("sky, far, mid, near", "loop", "provenance", "no static", "WCAG 2.3.1", "Harding", "reserved_zones", "AI generation brief", "Human artist brief",
                       "never renders text", "metronomic", "safe", "photosensitivity"):
            self.assertIn(needle.lower(), spec.lower(), needle)

    def test_house_keys_exist(self):
        for k in ("ambient.fps", "ambient.loop_length_s_range", "ambient.parallax_depth", "ambient.camera_drift_pct_of_width_max", "ambient.bird_count_max", "ambient.flicker_depth_max",
                  "ambient.motion_energy_min_per_s", "ambient.zone_energy_ratio_max", "ambient.loop_seam_ratio_max", "ambient.flash_max_per_second", "ambient.flash_house_max_per_second",
                  "ambient.renderer.engine", "ambient.art_source.primary", "ambient.sway_angle_deg_max", "ambient.metronome_lag_window_s"):
            self.assertIsNotNone(house_standards.get(k), k)
        self.assertEqual(house_standards.get("ambient.fps"), 60)
        self.assertLess(house_standards.get("ambient.flash_house_max_per_second"), house_standards.get("ambient.flash_max_per_second") + 1)
        d = house_standards.get("ambient.parallax_depth")
        self.assertTrue(d["sky"] < d["far"] < d["mid"] < d["near"])

    def test_schema_and_template(self):
        schema = json.loads((SK / "schemas/ambient-manifest.schema.json").read_text(encoding="utf-8"))
        self.assertEqual(schema["properties"]["scope"]["properties"]["brand"]["enum"], ["retro", "automatest", "school"])
        self.assertEqual(schema["properties"]["canvas"]["properties"]["fps"]["enum"], [60])
        tpl = json.loads((SK / "templates/ambient.manifest.example.json").read_text(encoding="utf-8"))
        self.assertEqual(vp.check_schema(tpl, schema, schema), [])
        self.assertEqual(vp.schema_errors(tpl), [])
        self.assertEqual(sorted({e["kind"] for e in tpl["elements"]}), sorted(am.KINDS))
        self.assertEqual({z["name"] for z in tpl["reserved_zones"]}, {"character", "captions"})


class TestValidator(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._t = tmp()
        cls.base = Path(cls._t.name)
        cls.good = make(cls.base, "good")

    @classmethod
    def tearDownClass(cls):
        cls._t.cleanup()

    def fresh(self, name):
        d = self.base / name
        mp.build(d, 108, 192, 8.0)
        return d

    def errs(self, pkg, **kw):
        return vp.validate(pkg, allow_small=True, **kw)["errors"]

    def test_placeholder_passes_strict_with_render_qa(self):
        r = vp.validate(self.good, strict=True, allow_small=True, render_qa=True)
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["info"]["frames_per_loop"], 480)
        self.assertEqual(r["info"]["qa"]["flash"]["worst_flashes_per_s"] <= 1.5, True)

    def test_cli_exit_codes(self):
        run = lambda *a: subprocess.run([sys.executable, str(SK / "scripts/validate_ambient_package.py"), *a], capture_output=True, text=True, env=ENV)
        ok = run(str(self.good), "--allow-small", "--json")
        self.assertEqual(ok.returncode, 0, ok.stdout)
        self.assertTrue(json.loads(ok.stdout)["ok"])
        bad = run(str(self.good))
        self.assertEqual(bad.returncode, 1)
        self.assertIn("below the 1080", bad.stdout)
        self.assertEqual(run(str(self.base / "nope")).returncode, 2)

    def test_scope_omg_is_allowed_for_ambient(self):
        p = self.fresh("scope-omg")
        m = load(p)
        m["scope"]["brand"] = "retro"
        save(p, m)
        self.assertFalse(any("scope" in e for e in self.errs(p)), self.errs(p))
        self.assertEqual(self.errs(p, for_brand="retro"), [])
        self.assertTrue(any("--for-brand" in e for e in self.errs(p, for_brand="school")))
        m["scope"]["brand"] = "other"
        save(p, m)
        self.assertTrue(self.errs(p))

    def test_files_and_images(self):
        p = self.fresh("files")
        (p / "plates/mid.png").unlink()
        self.assertTrue(any("mid" in e and "not found" in e for e in self.errs(p)))
        p = self.fresh("sheet")
        Image.new("RGBA", (10, 10), (1, 2, 3, 255)).save(p / "sprites/bird.png")
        self.assertTrue(any("sheet is" in e for e in self.errs(p)))
        p = self.fresh("blank")
        m = load(p)
        sp = next(s for s in m["sprites"] if s["id"] == "bird")
        Image.new("RGBA", (sp["cell_size"][0] * 4, sp["cell_size"][1]), (0, 0, 0, 0)).save(p / "sprites/bird.png")
        self.assertTrue(any("fully transparent" in e for e in self.errs(p)))
        p = self.fresh("rgb")
        Image.open(p / "sprites/puff.png").convert("RGB").save(p / "sprites/puff.png")
        self.assertTrue(any("need RGBA" in e for e in self.errs(p)))

    def test_plate_bleed_and_sky(self):
        p = self.fresh("bleed")
        m = load(p)
        next(x for x in m["plates"] if x["id"] == "sky")["offset"] = [0, 0]
        save(p, m)
        self.assertTrue(any("bleed" in e for e in self.errs(p)))
        p = self.fresh("skyflag")
        m = load(p)
        next(x for x in m["plates"] if x["id"] == "sky")["full_bleed"] = False
        save(p, m)
        e = self.errs(p)
        self.assertTrue(any("sky plate must be full_bleed" in x for x in e))

    def test_camera_rules(self):
        p = self.fresh("cam0")
        m = load(p)
        m["camera"]["amplitude_px"] = [0, 0]
        save(p, m)
        self.assertTrue(any("zero" in e for e in self.errs(p)))
        p = self.fresh("camhi")
        m = load(p)
        m["camera"]["amplitude_px"] = [30, 30]
        save(p, m)
        self.assertTrue(any("camera amplitude" in e for e in self.errs(p)))

    def test_loop_and_canvas_rules(self):
        p = self.fresh("loop")
        m = load(p)
        m["loop"]["length_s"] = 2.0
        save(p, m)
        self.assertTrue(any("loop length" in e for e in self.errs(p)))
        p = self.fresh("ratio")
        m = load(p)
        m["canvas"]["delivery_height"] = 150
        save(p, m)
        self.assertTrue(any("neither 9:16 nor 16:9" in e for e in self.errs(p)))
        p = self.fresh("fps")
        m = load(p)
        m["canvas"]["fps"] = 30
        save(p, m)
        self.assertTrue(any("fps" in e for e in self.errs(p)))

    def test_element_rules(self):
        def with_el(name, eid, fn):
            p = self.fresh(name)
            m = load(p)
            fn(next(e for e in m["elements"] if e["id"] == eid), m)
            save(p, m)
            return self.errs(p)
        self.assertTrue(any("birds above" in e for e in with_el("b1", "birds1", lambda e, m: e["params"].update(count=20))))
        self.assertTrue(any("bird speed" in e for e in with_el("b2", "birds1", lambda e, m: e["params"].update(speed_px_s=[1, 2]))))
        self.assertTrue(any("wingbeat" in e for e in with_el("b3", "birds1", lambda e, m: e["params"].update(wingbeat_hz=[30, 40]))))
        self.assertTrue(any("flicker depth" in e for e in with_el("f1", "fire1", lambda e, m: e["params"].update(depth=0.9))))
        self.assertTrue(any("random components" in e for e in with_el("f2", "fire1", lambda e, m: e["params"].update(components=1))))
        self.assertTrue(any("flicker band" in e for e in with_el("f3", "fire1", lambda e, m: e["params"].update(band_hz=[0.1, 30]))))
        self.assertTrue(any("sway angle" in e for e in with_el("s1", "tuft1", lambda e, m: e["params"].update(angle_deg_max=40))))
        self.assertTrue(any("span the full width" in e for e in with_el("w1", "water1", lambda e, m: e.update(region=[20, e["region"][1], 40, e["region"][3]]))))
        self.assertTrue(any("missing params" in e for e in with_el("m1", "smoke1", lambda e, m: e["params"].pop("count"))))
        self.assertTrue(any("wing cycle" in e for e in with_el("c1", "birds1", lambda e, m: e.update(sprite="glow"))))
        self.assertTrue(any("not in sprites" in e for e in with_el("c2", "birds1", lambda e, m: e.update(sprite="ghost"))))

    def test_safe_zones_and_reserved_zones(self):
        def moved(name, region):
            p = self.fresh(name)
            m = load(p)
            next(e for e in m["elements"] if e["id"] == "fire1")["region"] = region
            save(p, m)
            return self.errs(p)
        self.assertTrue(any("outside the safe area" in e for e in moved("sz1", [90, 180, 14, 14])))   # right strip
        self.assertTrue(any("outside the safe area" in e for e in moved("sz2", [10, 2, 14, 14])))     # top strip
        self.assertTrue(any("reserved zone" in e for e in moved("sz3", [40, 80, 14, 14])))            # inside the character zone
        p = self.fresh("sz4")
        m = load(p)
        m["reserved_zones"] = [z for z in m["reserved_zones"] if z["name"] != "captions"]
        save(p, m)
        self.assertTrue(any("'captions' zone" in e for e in self.errs(p)))
        p = self.fresh("sz5")
        m = load(p)
        m["reserved_zones"][0]["max_energy_ratio"] = 9
        save(p, m)
        self.assertTrue(any("max_energy_ratio" in e for e in self.errs(p)))

    def test_provenance_rules(self):
        p = self.fresh("pv1")
        m = load(p)
        m["plates"][0]["provenance"] = "ghost"
        save(p, m)
        self.assertTrue(any("does not exist" in e for e in self.errs(p)))
        p = self.fresh("pv2")
        m = load(p)
        m["provenance"]["records"][0]["source"] = "ai_generated"
        save(p, m)
        e = self.errs(p)
        for k in ("tool", "terms_url", "terms_checked", "prompt_file"):
            self.assertTrue(any(f"needs '{k}'" in x for x in e), k)
        p = self.fresh("pv3")
        m = load(p)
        m["provenance"]["records"][0]["source"] = "derived_from_still"
        save(p, m)
        self.assertTrue(any("derived_from" in x for x in self.errs(p)))
        p = self.fresh("pv4")
        m = load(p)
        m["status"] = "approved"
        save(p, m)
        self.assertTrue(any("approved_by_owner false" in x for x in self.errs(p)))
        p = self.fresh("pv5")
        m = load(p)
        m["provenance"]["records"][0]["applies_to"] = ["sky"]
        save(p, m)
        self.assertTrue(any("does not list this asset" in x for x in self.errs(p)))

    def test_stray_files_warn_and_fail_strict(self):
        p = self.fresh("stray")
        Image.new("RGBA", (4, 4), (1, 2, 3, 255)).save(p / "sprites/stray.png")
        r = vp.validate(p, allow_small=True)
        self.assertTrue(r["ok"] and any("stray file" in w for w in r["warnings"]))
        self.assertFalse(vp.validate(p, strict=True, allow_small=True)["ok"])


class TestMotion(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._t = tmp()
        cls.pkg = make(Path(cls._t.name))
        cls.m = load(cls.pkg)
        cls.tl = am.build_timeline(cls.m)

    @classmethod
    def tearDownClass(cls):
        cls._t.cleanup()

    def test_timeline_is_one_loop_and_gate_passes(self):
        self.assertEqual(self.tl["n"], 480)
        self.assertEqual(am.check_timeline(self.tl, self.m), [])
        self.assertEqual(set(self.tl["slot_offset"]), set(am.SLOTS))
        self.assertTrue(all(len(s["x"]) == 480 for s in self.tl["sprites"]))

    def test_seeded_and_reproducible_and_different_seeds_differ(self):
        again = am.build_timeline(self.m)
        self.assertEqual(json.dumps(again), json.dumps(self.tl))
        m2 = copy.deepcopy(self.m)
        next(e for e in m2["elements"] if e["id"] == "fire1")["seed"] = 99
        t2 = am.build_timeline(m2)
        f1 = next(s for s in self.tl["sprites"] if s["id"] == "fire1.glow")["op"]
        f2 = next(s for s in t2["sprites"] if s["id"] == "fire1.glow")["op"]
        self.assertNotEqual(f1, f2)

    def test_parallax_depth_orders_the_slots(self):
        peak = {s: float(np.abs(np.array(v)).max()) for s, v in self.tl["slot_offset"].items()}
        self.assertTrue(peak["sky"] < peak["far"] < peak["mid"] < peak["near"], peak)
        self.assertAlmostEqual(peak["near"] / peak["sky"], house_standards.get("ambient.parallax_depth")["near"] / house_standards.get("ambient.parallax_depth")["sky"], places=3)

    def test_periodic_noise_closes_the_loop_and_is_not_a_sine(self):
        rng = np.random.default_rng(1)
        x, f = am.periodic_noise(rng, 480, FPS, 8.0, [1.5, 9.0], 4)
        self.assertLessEqual(abs(x[0] - x[-1]), np.abs(np.diff(x)).max() * 1.01)
        self.assertEqual(len(f), 4)
        self.assertAlmostEqual(float(np.abs(x).max()), 1.0, places=6)
        self.assertTrue(all(abs(v * 8.0 - round(v * 8.0)) < 1e-9 for v in f))  # integer harmonics

    def test_loop_closure_for_every_sprite(self):
        for s in self.tl["sprites"]:
            el = next(e for e in self.m["elements"] if e["id"] == s["element"])
            if el["kind"] == "water":
                continue
            seam = np.hypot(s["x"][0] - s["x"][-1], s["y"][0] - s["y"][-1]) if (s["op"][0] > 0.01 or s["op"][-1] > 0.01) else 0
            steps = np.hypot(np.diff(s["x"]), np.diff(s["y"]))
            self.assertLessEqual(seam, max(3 * float(np.median(steps)), 1.0), s["id"])

    def test_birds_cross_once_visibly_with_varied_paths(self):
        birds = [s for s in self.tl["sprites"] if s["element"] == "birds1"]
        self.assertEqual(len(birds), 3)
        for b in birds:
            op = np.array(b["op"])
            self.assertTrue((op > 0.5).any())
            self.assertLess(np.abs(np.diff(op)).max(), 0.2)
        ys = [np.ptp(np.array(b["y"])) for b in birds]
        self.assertTrue(all(v > 1.0 for v in ys))
        self.assertEqual(len({round(b["y"][100], 2) for b in birds}), 3)

    def test_flicker_is_random_and_bounded(self):
        s = next(s for s in self.tl["sprites"] if s["id"] == "fire1.glow")
        op = np.array(s["op"])
        el = next(e for e in self.m["elements"] if e["id"] == "fire1")
        self.assertLessEqual(float(np.ptp(op)) / (2 * el["params"]["base_opacity"]), house_standards.get("ambient.flicker_depth_max") + 1e-6)
        self.assertLessEqual(am.autocorr_peak(op, FPS, *house_standards.get("ambient.metronome_lag_window_s")), house_standards.get("ambient.metronome_autocorr_max"))
        self.assertGreaterEqual(len(s["flicker_hz"]), house_standards.get("ambient.flicker_components_min"))

    def test_gate_catches_injected_failures(self):
        def broken(fn):
            tl = copy.deepcopy(self.tl)
            fn(tl)
            return [msg for lv, msg in am.check_timeline(tl, self.m) if lv == "error"]
        t = np.arange(480) / FPS
        sine = (0.55 * (1 + 0.25 * np.sin(2 * np.pi * 4 * t))).round(3).tolist()
        e = broken(lambda tl: next(s for s in tl["sprites"] if s["id"] == "fire1.glow").update(op=sine, flicker_hz=[4.0, 4.0, 4.0]))
        self.assertTrue(any("metronomic" in x for x in e), e)
        e = broken(lambda tl: next(s for s in tl["sprites"] if s["id"] == "fire1.glow").update(op=[0.1, 0.9] * 240))
        self.assertTrue(any("flicker depth" in x for x in e), e)
        e = broken(lambda tl: next(s for s in tl["sprites"] if s["id"] == "birds1.b0")["x"].__setitem__(200, 9999.0))
        self.assertTrue(any("jump" in x for x in e), e)
        e = broken(lambda tl: tl["camera"].update(dx=[0.0] * 480, dy=[0.0] * 480))
        self.assertTrue(any("camera drift is zero" in x for x in e), e)
        e = broken(lambda tl: tl["camera"].update(dx=[50.0 * np.sin(2 * np.pi * i / 480) for i in range(480)]))
        self.assertTrue(any("camera" in x for x in e), e)
        e = broken(lambda tl: tl.update(fps=30))
        self.assertTrue(any("fps" in x for x in e), e)
        e = broken(lambda tl: next(s for s in tl["sprites"] if s["id"] == "smoke1.p0")["op"].__setitem__(100, 1.0))
        self.assertTrue(any("opacity pops" in x for x in e), e)



class TestRenderQA(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._t = tmp()
        cls.pkg = make(Path(cls._t.name))
        cls.m = load(cls.pkg)
        cls.tl = am.build_timeline(cls.m)
        cls.pv = pv.Preview(cls.pkg, cls.m, cls.tl)
        cls.frames = pv.frames_array(cls.pv, cls.tl["n"] + FPS, (90, 160))

    @classmethod
    def tearDownClass(cls):
        cls._t.cleanup()

    def msgs(self, frames):
        return [msg for lv, msg in qa.analyze(frames, self.m, FPS)["results"] if lv == "error"]

    def test_real_preview_passes_and_has_energy_every_second(self):
        rep = qa.analyze(self.frames, self.m, FPS)
        self.assertTrue(rep["ok"], rep["results"])
        self.assertGreaterEqual(min(rep["energy_per_second"]), house_standards.get("ambient.motion_energy_min_per_s"))
        self.assertEqual(len(rep["energy_per_second"]), 9)
        self.assertLessEqual(rep["seam_ratio"], house_standards.get("ambient.loop_seam_ratio_max"))

    def test_loop_is_exactly_periodic_in_the_preview(self):
        L = self.tl["n"]
        self.assertTrue(np.array_equal(self.frames[0], self.frames[L]))
        self.assertTrue(np.array_equal(self.frames[30], self.frames[L + 30]))

    def test_static_frames_are_rejected_per_second(self):
        frames = self.frames.copy()
        frames[120:300] = frames[120]  # three frozen seconds
        e = self.msgs(frames)
        self.assertTrue(any("second 2" in x and "static" in x for x in e), e)
        self.assertTrue(any("second 3" in x for x in e))
        self.assertFalse(any("second 0:" in x for x in e))

    def test_too_busy_is_rejected(self):
        rng = np.random.default_rng(0)
        frames = rng.integers(0, 255, self.frames.shape, dtype=np.uint8)
        self.assertTrue(any("competes" in x for x in self.msgs(frames)))

    def test_motion_in_reserved_zone_is_rejected(self):
        frames = self.frames.copy()
        h = frames.shape[1]
        for i in range(len(frames)):  # strong motion only in the caption band (bottom 22 percent)
            frames[i, int(h * 0.8):] = (i % 2) * 40 + 100
        e = self.msgs(frames)
        self.assertTrue(any("zone captions" in x for x in e), e)

    def test_loop_seam_jump_is_rejected(self):
        frames = self.frames.copy()
        L = self.tl["n"]
        frames[L:] = np.clip(frames[L:].astype(int) + 60, 0, 255).astype(np.uint8)  # everything after the seam jumps
        e = self.msgs(frames)
        self.assertTrue(any("loop seam" in x for x in e), e)
        short = qa.analyze(self.frames[:L - 10], self.m, FPS)
        self.assertTrue(any(lv == "warning" and "seam" in msg for lv, msg in short["results"]))

    def test_strobing_is_rejected_and_three_per_second_trips_only_the_house_limit(self):
        def strobe(period):
            f = np.zeros((300, 16, 9, 3), dtype=np.uint8)
            for i in range(300):
                f[i] = 160 if (i % period) < period // 2 else 40  # relative luminance about 0.35 and 0.02
            return f
        four = qa.flash_stats(strobe(15), FPS)  # 4 flashes per second
        self.assertGreater(four["worst_flashes_per_s"], house_standards.get("ambient.flash_max_per_second"))
        self.assertGreaterEqual(four["area_pct_over_wcag"], house_standards.get("ambient.flash_area_pct_max"))
        self.assertTrue(any("WCAG 2.3.1" in x for x in self.msgs(strobe(15))))
        three = qa.flash_stats(strobe(20), FPS)  # 3 flashes per second
        self.assertLessEqual(three["worst_flashes_per_s"], house_standards.get("ambient.flash_max_per_second"))
        self.assertGreater(three["worst_flashes_per_s"], house_standards.get("ambient.flash_house_max_per_second"))
        e = self.msgs(strobe(20))
        self.assertTrue(any("house limit" in x for x in e) and not any("WCAG 2.3.1" in x for x in e), e)

    def test_small_or_bright_changes_do_not_count_as_flashes(self):
        f = np.zeros((300, 16, 9, 3), dtype=np.uint8)
        for i in range(300):
            f[i] = 100 + (i % 6 < 3) * 8  # tiny luminance steps
        self.assertEqual(qa.flash_stats(f, FPS)["worst_flashes_per_s"], 0.0)
        g = np.zeros((300, 16, 9, 3), dtype=np.uint8)
        for i in range(300):
            g[i] = 250 if (i % 10) < 5 else 240  # both frames above 0.8 relative luminance, small delta
        self.assertEqual(qa.flash_stats(g, FPS)["worst_flashes_per_s"], 0.0)

    def test_slow_fade_is_not_a_flash(self):
        t = np.arange(600) / FPS
        lum = (128 + 100 * np.sin(2 * np.pi * 0.5 * t)).astype(np.uint8)  # half a hertz
        f = np.broadcast_to(lum[:, None, None, None], (600, 16, 9, 3)).copy()
        self.assertLessEqual(qa.flash_stats(f, FPS)["worst_flashes_per_s"], 1.0)

    def test_ffmpeg_decode_roundtrip_and_cli(self):
        with tmp() as td:
            out = Path(td) / "clip.mp4"
            frames = self.frames[:120]
            raw = frames.tobytes()
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", "90x160", "-r", "60", "-i", "-", "-pix_fmt", "yuv420p", "-c:v", "libx264", "-crf", "12", str(out)],
                           input=raw, check=True)
            dec = qa.decode_video(str(out), (90, 160), 60)
            self.assertEqual(dec.shape[0], 120)
            self.assertLess(np.abs(dec.astype(int) - frames.astype(int)).mean(), 6)
            r = subprocess.run([sys.executable, str(SK / "scripts/check_ambient_render.py"), str(out), "--package", str(self.pkg), "--json"], capture_output=True, text=True, env=ENV)
            self.assertIn(r.returncode, (0, 1), r.stderr)
            self.assertIn("energy_per_second", json.loads(r.stdout))


class TestRenderPath(unittest.TestCase):
    def test_codegen_writes_a_text_free_looping_crate(self):
        with tmp() as td:
            base = Path(td)
            pkg = make(base)
            m = load(pkg)
            tl = am.build_timeline(m)
            tlp = base / "tl.json"
            tlp.write_text(json.dumps(tl), encoding="utf-8")
            crate = base / "crate"
            r = subprocess.run([sys.executable, str(SK / "scripts/codegen_fframes_ambient.py"), "--package", str(pkg), "--timeline", str(tlp), "--crate", str(crate), "--seconds", "9"],
                               capture_output=True, text=True, env=ENV)
            self.assertEqual(r.returncode, 0, r.stderr)
            lib = (crate / "src/lib.rs").read_text(encoding="utf-8")
            self.assertNotRegex(lib, r"(?i)<\s*(text|tspan|textPath|foreignObject)\b")
            self.assertIn("GENERATED", lib)
            self.assertIn("Duration::Frames(540)", lib)
            self.assertIn("const LOOP_FRAMES: usize = 480", lib)
            self.assertIn("frame.index % LOOP_FRAMES", lib)
            self.assertIn("static SLOT_SKY: [&str; 480]", lib)
            media = sorted(p.name for p in (crate / "media").glob("*.png"))
            for need in ("plate_sky.png", "plate_near.png", "spr_bird_0.png", "spr_bird_3.png", "spr_puff_0.png", "spr_water_0.png"):
                self.assertIn(need, media)
            self.assertTrue(all(f"{n[:-4]}_png" in lib for n in media))
            cargo = (crate / "Cargo.toml").read_text(encoding="utf-8")
            self.assertIn('name = "ambient_pkg"', cargo)
            self.assertIn("=1.4.4", cargo)
            for f in ("build.rs", "src/main.rs"):
                self.assertTrue((crate / f).is_file(), f)

    def test_text_guard_and_template(self):
        self.assertTrue(cg.FORBIDDEN_MARKUP.search('<svg><text x="1">hi</text></svg>'))
        self.assertTrue(cg.FORBIDDEN_MARKUP.search("<tspan>x</tspan>"))
        self.assertIsNone(cg.FORBIDDEN_MARKUP.search('<image href="x"/><g transform="a"></g>'))
        src = (SK / "fframes-template/src/main.rs").read_text(encoding="utf-8")
        self.assertNotIn("font", src.lower())
        self.assertIn("AmbientMedia", src)

    def test_preview_frames_move_and_have_delivery_size(self):
        with tmp() as td:
            pkg = make(Path(td))
            m = load(pkg)
            p = pv.Preview(pkg, m, am.build_timeline(m))
            a, b = p.frame(10), p.frame(250)
            self.assertEqual(a.size, (108, 192))
            self.assertNotEqual(a.tobytes(), b.tobytes())
            self.assertEqual(p.frame(5).tobytes(), p.frame(5 + 480).tobytes())

    def test_scripts_are_valid_shell_and_text_free(self):
        self.assertEqual(subprocess.run(["bash", "-n", str(SK / "scripts/render_fframes_ambient.sh")]).returncode, 0)
        t = (SK / "scripts/render_fframes_ambient.sh").read_text(encoding="utf-8")
        for needle in ("codegen_fframes_ambient.py", "cargo build --release", "stage_done.sh", "never renders text", "--no-audio"):
            self.assertIn(needle, t.replace("It never renders text", "never renders text"), needle)

    def test_cli_builds_timeline_and_exits_zero(self):
        with tmp() as td:
            pkg = make(Path(td))
            out = Path(td) / "tl.json"
            r = subprocess.run([sys.executable, str(SK / "scripts/build_ambient_timeline.py"), str(pkg), str(out)], capture_output=True, text=True, env=ENV)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertEqual(json.loads(_read_skill_with_refs(out))["n"], 480)


if __name__ == "__main__":
    unittest.main()
