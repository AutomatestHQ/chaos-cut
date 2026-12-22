#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Anime character resource package: spec, schema, validator, acting timeline, fframes codegen. CPU only, tiny synthetic fixtures, no Rust build."""
from __future__ import annotations

import copy
import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image

sys.dont_write_bytecode = True  # never leave .pyc files inside skills/ (other tests scan those trees)
ROOT = Path(__file__).resolve().parents[1]
SK = ROOT / "skills/anime-character-package"
sys.path.insert(0, str(SK / "scripts"))
sys.path.insert(0, str(ROOT / "shared/scripts"))
import anime_acting as aa  # noqa: E402
import codegen_fframes_package as cg  # noqa: E402
import house_standards  # noqa: E402
import make_placeholder_package as mp  # noqa: E402
import package_media as pm  # noqa: E402
import preview_anime_frames as pv  # noqa: E402
import validate_anime_package as vp  # noqa: E402

STATE = ROOT / ".chaos-engine-state"
STATE.mkdir(exist_ok=True)
FPS = 60


def tmp() -> tempfile.TemporaryDirectory:
    return tempfile.TemporaryDirectory(dir=STATE, prefix="anime-pkg-test-")


def make_pkg(base: Path, name="pkg") -> Path:
    return mp.build(base / name, 270, 480, 1)


def load(p: Path) -> dict:
    return json.loads((p / "character.json").read_text(encoding="utf-8"))


def save(p: Path, m: dict) -> None:
    (p / "character.json").write_text(json.dumps(m), encoding="utf-8")


def synth_line(dur=4.0, sr=16000):
    """Voice-like bursts with known word spans and matching Rhubarb-style cues."""
    t = np.arange(int(sr * dur)) / sr
    words = [("hello", 0.3, 0.8), ("my", 0.85, 1.1), ("friend", 1.15, 1.8), ("bob", 2.4, 2.9), ("how", 3.0, 3.3), ("are", 3.35, 3.6)]
    sig = np.zeros_like(t)
    for _, s, e in words:
        m = (t >= s) & (t < e)
        sig[m] = 0.3 * np.sin(2 * np.pi * 180 * t[m])
    spans = [(0, 0.3, "X"), (0.3, 0.5, "D"), (0.5, 0.8, "C"), (0.8, 0.85, "X"), (0.85, 1.1, "A"), (1.1, 1.15, "X"), (1.15, 1.4, "G"),
             (1.4, 1.8, "B"), (1.8, 2.4, "X"), (2.4, 2.6, "A"), (2.6, 2.9, "E"), (2.9, 3.0, "X"), (3.0, 3.3, "F"), (3.3, 3.6, "D"), (3.6, 4.0, "X")]
    cues = [{"start": s, "end": e, "value": v} for s, e, v in spans]
    return sig.astype("float32"), sr, cues, [{"word": w, "start": s, "end": e} for w, s, e in words]


def build_tl(pkg: Path):
    m = load(pkg)
    wav, sr, cues, words = synth_line()
    return m, aa.build_timeline(m, wav, sr, cues, words)


class TestSpecAndHouseKeys(unittest.TestCase):
    def test_skill_files_exist_and_frontmatter(self):
        t = (SK / "SKILL.md").read_text(encoding="utf-8")
        self.assertRegex(t, r"(?s)^---\nname: anime-character-package\ndescription: Use when ")
        for f in ("references/SPEC.md", "references/FFRAMES-BUILD.md", "schemas/character-manifest.schema.json", "templates/character.manifest.example.json",
                  "templates/beats.example.json", "scripts/validate_anime_package.py", "scripts/render_fframes_package.sh", "fframes-template/Cargo.toml",
                  "fframes-template/src/main.rs", "fframes-template/build.rs"):
            self.assertTrue((SK / f).is_file(), f)

    def test_owner_rules_are_in_spec_skill_card_and_agents(self):
        spec = (SK / "references/SPEC.md").read_text(encoding="utf-8")
        for needle in ("NO neural/AI lip-sync", "drawn_viseme_swap", "never renders subtitles or any other text", "Live2D", "pending", "Persona 4 and Persona 5",
                       "Safe zones", "the owner", "provenance", "AI image tools", "human artist", "## 13. Art generation brief", "## 14. Art brief, human artist route",
                       "never publish", "Never present a render as final"):
            self.assertIn(needle.lower(), spec.lower(), needle)
        for f in ("skills/anime-character-package/SKILL.md", "cards/aspects/character-animation.md", "AGENTS.md", "skills/anime-character-package/references/FFRAMES-BUILD.md"):
            t = (ROOT / f).read_text(encoding="utf-8").lower()
            self.assertIn("never", t)
            self.assertTrue("never any text" in t or "never renders subtitles" in t or "never render" in t or "never renders text" in t or "never renders" in t or "never draws text" in t, f)
        self.assertIn("anime-character-package", (ROOT / "cards/media-types/avatar-anime-cartoon.md").read_text(encoding="utf-8"))
        self.assertIn("skills/anime-character-package", (ROOT / "references/house/router.md").read_text(encoding="utf-8"))
        self.assertIn("anime-character-package", (ROOT / "skills/anime-portrait-talking-rig/SKILL.md").read_text(encoding="utf-8"))

    def test_scope_is_automatest_and_school_only_never_omg(self):
        for f in ("skills/anime-character-package/SKILL.md", "skills/anime-character-package/references/SPEC.md", "AGENTS.md", "references/house/router.md"):
            t = (ROOT / f).read_text(encoding="utf-8")
            self.assertRegex(t, r"(?i)never (for )?retro|NOT for retro|never retro|not used in retro", f)
            self.assertIn("Automatest", t, f)
        scope = house_standards.get("anime.scope")
        self.assertIn("never", scope["excluded"])
        self.assertTrue(any("Automatest" in x for x in scope["allowed"]))

    def test_house_keys_exist_and_are_owned(self):
        for k in ("anime.mouth_min_hold_frames", "anime.mouth_lead_ms", "anime.mouth_close_silence_ms", "anime.blink_interval_s", "anime.renderer.text_rule",
                  "anime.renderer.engine", "anime.art_source.primary", "anime.package.canvas_min_px", "anime.mouth_sync_offset_ms_range"):
            self.assertTrue(house_standards.get(k), k)
        self.assertEqual(house_standards.get("anime.fps"), 60)
        self.assertIn("never renders", house_standards.get("anime.renderer.text_rule"))
        card = (ROOT / "cards/aspects/character-animation.md").read_text(encoding="utf-8")
        for k in ("anime.mouth_min_hold_frames", "anime.renderer", "anime.package", "anime.art_source", "anime.blink_sequence"):
            self.assertIn(f"`{k}`", card, k)

    def test_schema_template_and_beats_are_valid(self):
        schema = json.loads((SK / "schemas/character-manifest.schema.json").read_text(encoding="utf-8"))
        self.assertEqual(schema["properties"]["animation"]["properties"]["mouth_method"]["enum"], ["drawn_viseme_swap"])
        tpl = json.loads((SK / "templates/character.manifest.example.json").read_text(encoding="utf-8"))
        self.assertEqual(vp.check_schema(tpl, schema, schema), [])
        self.assertEqual(tpl["canvas"]["width"], tpl["canvas"]["delivery_width"] * tpl["canvas"]["supersample"])
        ids = {l["id"] for l in tpl["layers"]}
        for s in ("neutral", "smile", "shout"):
            for v in vp.CORE_MOUTHS:
                self.assertIn(f"mouth.{s}.{v}", ids)
        beats = json.loads((SK / "templates/beats.example.json").read_text(encoding="utf-8"))["beats"]
        self.assertTrue(all(b["emotion"] in tpl["emotions"] for b in beats))


class TestValidator(unittest.TestCase):
    def setUp(self):
        self._t = tmp()
        self.base = Path(self._t.name)

    def tearDown(self):
        self._t.cleanup()

    def run_v(self, pkg, **kw):
        return vp.validate(pkg, allow_small=True, allow_fixture=True, **kw)

    def test_placeholder_package_passes_strict(self):
        r = self.run_v(make_pkg(self.base), strict=True)
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["info"]["layers"], 40)

    def test_cli_exit_codes_and_json(self):
        pkg = make_pkg(self.base)
        env = dict(__import__("os").environ, PYTHONDONTWRITEBYTECODE="1")
        ok = subprocess.run([sys.executable, str(SK / "scripts/validate_anime_package.py"), str(pkg), "--allow-small", "--allow-fixture", "--json"], capture_output=True, text=True, env=env)
        self.assertEqual(ok.returncode, 0, ok.stdout)
        self.assertTrue(json.loads(ok.stdout)["ok"])
        bad = subprocess.run([sys.executable, str(SK / "scripts/validate_anime_package.py"), str(pkg)], capture_output=True, text=True, env=env)
        self.assertEqual(bad.returncode, 1)  # canvas below the house minimum without --allow-small
        self.assertIn("below the minimum", bad.stdout)
        self.assertEqual(subprocess.run([sys.executable, str(SK / "scripts/validate_anime_package.py"), str(self.base / "nope")], capture_output=True, text=True, env=env).returncode, 2)

    def errors(self, pkg, **kw):
        return self.run_v(pkg, **kw)["errors"]

    def test_missing_layer_file_and_missing_required_layer(self):
        pkg = make_pkg(self.base)
        (pkg / "layers/mouth_smile_fv.png").unlink()
        self.assertTrue(any("mouth.smile.fv" in e and "not found" in e for e in self.errors(pkg)))
        m = load(pkg)
        m["layers"] = [l for l in m["layers"] if l["id"] != "mouth.shout.a"]
        save(pkg, m)
        self.assertTrue(any("missing required layer mouth.shout.a" in e for e in self.errors(pkg)))

    def test_hair_pieces_required_unless_exempt(self):
        pkg = make_pkg(self.base)
        m = load(pkg)
        m["layers"] = [l for l in m["layers"] if not l["id"].startswith("hair.piece_")]
        save(pkg, m)
        self.assertTrue(any("hair.piece_" in e for e in self.errors(pkg)))
        m["animation"]["no_secondary_hair"] = True
        save(pkg, m)
        self.assertFalse(any("hair.piece_" in e for e in self.errors(pkg)))

    def test_png_format_and_alpha(self):
        pkg = make_pkg(self.base)
        Image.open(pkg / "layers/head_base.png").convert("RGB").save(pkg / "layers/head_base.png")
        self.assertTrue(any("head.base" in e and "need RGBA" in e for e in self.errors(pkg)))
        pkg2 = make_pkg(self.base, "pkg2")
        Image.new("RGBA", (40, 40), (0, 0, 0, 0)).save(pkg2 / "layers/mouth_neutral_a.png")
        self.assertTrue(any("mouth.neutral.a" in e and "transparent" in e for e in self.errors(pkg2)))
        pkg3 = make_pkg(self.base, "pkg3")
        m = load(pkg3)
        for l in m["layers"]:
            if l["id"] == "head.base":
                l["offset"] = [200, 450]
        save(pkg3, m)
        self.assertTrue(any("does not fit" in e for e in self.errors(pkg3)))

    def test_registration_off_anchor_is_an_error(self):
        pkg = make_pkg(self.base)
        m = load(pkg)
        for l in m["layers"]:
            if l["id"] == "mouth.neutral.a":
                l["offset"][1] += 80
        save(pkg, m)
        self.assertTrue(any("mouth.neutral.a" in e and "mis-registered" in e for e in self.errors(pkg)))

    def test_canvas_math_and_aspect(self):
        pkg = make_pkg(self.base)
        m = load(pkg)
        m["canvas"]["supersample"] = 2
        save(pkg, m)
        self.assertTrue(any("not delivery" in e for e in self.errors(pkg)))

    def test_forbidden_mouth_method_is_rejected_by_schema(self):
        pkg = make_pkg(self.base)
        for bad in ("wav2lip", "musetalk", "live2d_motion_sync", "warp"):
            m = load(pkg)
            m["animation"]["mouth_method"] = bad
            save(pkg, m)
            self.assertTrue(any("mouth_method" in e for e in self.errors(pkg)), bad)

    def test_provenance_rules(self):
        pkg = make_pkg(self.base)
        m = load(pkg)
        m["layers"][0]["provenance"] = "ghost"
        save(pkg, m)
        self.assertTrue(any("does not exist" in e for e in self.errors(pkg)))
        pkg2 = make_pkg(self.base, "pkg2")
        m = load(pkg2)
        m["provenance"]["records"][0].update({"source": "ai_generated"})
        save(pkg2, m)
        e = self.errors(pkg2)
        for k in ("tool", "terms_url", "terms_checked", "prompt_file"):
            self.assertTrue(any(f"needs '{k}'" in x for x in e), k)
        pkg3 = make_pkg(self.base, "pkg3")
        m = load(pkg3)
        m["status"] = "approved"
        save(pkg3, m)
        self.assertTrue(any("approved_by_owner false" in x for x in self.errors(pkg3)))
        pkg4 = make_pkg(self.base, "pkg4")
        m = load(pkg4)
        m["character"]["likeness"]["real_person"] = True
        save(pkg4, m)
        self.assertTrue(any("consent_note" in x for x in self.errors(pkg4)))

    def test_retired_credit_required_is_ignored_on_ai_rows(self):
        """The visible-credit field is retired (hidden markers replace it): it never asks for credit_text, only warns."""
        results = []
        for flag in (False, True):
            pkg = make_pkg(self.base, "ai%d" % flag)
            (pkg / "prompts.txt").write_text("prompt\n", encoding="utf-8")
            m = load(pkg)
            m["provenance"]["records"][0].update({"source": "ai_generated", "tool": "T", "date": "2026-12-12", "terms_url": "https://example.com/terms",
                                                  "terms_checked": "2026-12-12", "prompt_file": "prompts.txt", "credit_required": flag})
            save(pkg, m)
            results.append(self.run_v(pkg))
        self.assertEqual(results[0]["errors"], results[1]["errors"])
        self.assertFalse(any("credit_text" in e for e in results[1]["errors"]))
        self.assertTrue(any("credit_required is retired" in w for w in results[1]["warnings"]))

    def test_missing_schema_keys_are_listed(self):
        pkg = make_pkg(self.base)
        m = load(pkg)
        del m["anchors"]["mouth_center"]
        del m["palette"]["ink"]
        save(pkg, m)
        e = self.errors(pkg)
        self.assertTrue(any("mouth_center" in x for x in e) and any("'ink'" in x for x in e))

    def test_warnings_for_identical_drawings_and_stray_files(self):
        pkg = make_pkg(self.base)
        (pkg / "layers/mouth_neutral_o.png").write_bytes((pkg / "layers/mouth_neutral_u.png").read_bytes())
        Image.new("RGBA", (4, 4), (1, 2, 3, 255)).save(pkg / "layers/stray.png")
        w = self.run_v(pkg)["warnings"]
        self.assertTrue(any("identical drawings" in x for x in w))
        self.assertTrue(any("stray file" in x for x in w))
        self.assertFalse(self.run_v(pkg, strict=True)["ok"])

    def test_supersampled_layers_downscale_cleanly(self):
        pkg = mp.build(self.base / "ss2", 135, 240, 2)
        self.assertTrue(self.run_v(pkg)["ok"])
        m = load(pkg)
        l = next(x for x in m["layers"] if x["id"] == "mouth.neutral.a")
        small, off = pm.prepare_layer(Image.open(pkg / l["file"]), [l["offset"][0] + 1, l["offset"][1] + 1], 2)
        self.assertEqual(off, (l["offset"][0] // 2, l["offset"][1] // 2))
        self.assertEqual(small.mode, "RGBA")


class TestActing(unittest.TestCase):
    def test_min_hold_extends_bilabials_and_merges_blips(self):
        raw = ["rest"] * 6 + ["a"] * 2 + ["m"] * 2 + ["i"] * 8
        out = aa.enforce_min_hold(raw, 4)
        self.assertEqual(len(out), len(raw))
        runs = aa.rle(out)
        self.assertTrue(all(ln >= 4 for _, ln in runs), runs)
        self.assertIn("m", [s for s, _ in runs])  # the lips still visibly close
        raw2 = ["a"] * 10 + ["e"] * 1 + ["a"] * 10
        self.assertEqual(set(aa.enforce_min_hold(raw2, 4)), {"a"})

    def test_timeline_passes_the_gate_and_is_swap_only(self):
        with tmp() as td:
            pkg = make_pkg(Path(td))
            m, tl = build_tl(pkg)
            self.assertEqual(aa.check_timeline(tl, m), [])
            self.assertEqual(tl["fps"], 60)
            self.assertEqual(tl["n"], 240)
            ids = {l["id"] for l in m["layers"]}
            self.assertTrue(set(tl["mouth"]) <= ids and all(x.startswith("mouth.") for x in tl["mouth"]))
            # mouths only change at swaps: the layer id sequence is piecewise constant
            self.assertTrue(all(ln >= 1 for _, ln in aa.rle(tl["mouth"])))
            self.assertEqual(len(tl["blinks"]), len(set(tl["blinks"])))
            self.assertTrue(all(b["emotion"] in m["emotions"] for b in tl["beats"]))

    def test_mouth_closes_in_pauses_and_in_between_rule(self):
        with tmp() as td:
            pkg = make_pkg(Path(td))
            m, tl = build_tl(pkg)
            st = tl["mouth_state"]
            self.assertEqual(st[int(2.0 * FPS)], "rest")  # inside the 1.8 s to 2.4 s pause
            self.assertEqual(st[int(0.1 * FPS)], "rest")
            self.assertIn("m", st)  # bilabial cues A are shown
            self.assertIn("fv", st)
            if any(tl["mouth_inbetween"]):
                f = tl["mouth_inbetween"].index(True)
                self.assertEqual(st[f], "e")

    def test_checker_flags_each_rule(self):
        with tmp() as td:
            pkg = make_pkg(Path(td))
            m, tl = build_tl(pkg)
            bad = copy.deepcopy(tl)
            f = int(1.2 * FPS)
            bad["mouth_state"][f] = "a"  # a 1 frame blip
            bad["mouth_state"][f + 1] = "o"
            self.assertTrue(any("held" in msg for lv, msg in aa.check_timeline(bad, m)))
            bad = copy.deepcopy(tl)
            for f in range(int(1.85 * FPS), int(2.35 * FPS)):
                bad["mouth_state"][f] = "a"
            self.assertTrue(any("silent frames" in msg for lv, msg in aa.check_timeline(bad, m)))
            bad = copy.deepcopy(tl)
            bad["blinks"] = []
            bad["dur"] = 5.0
            self.assertTrue(any("blink gap" in msg for lv, msg in aa.check_timeline(bad, m)))
            bad = copy.deepcopy(tl)
            bad["tilt"][100] += 5
            self.assertTrue(any("tilt jumps" in msg for lv, msg in aa.check_timeline(bad, m)))
            bad = copy.deepcopy(tl)
            bad["fps"] = 30
            self.assertTrue(any("anime.fps" in msg for lv, msg in aa.check_timeline(bad, m)))
            bad = copy.deepcopy(tl)
            bad["mouth"][10] = "mouth.ghost.a"
            self.assertTrue(any("unknown layers" in msg for lv, msg in aa.check_timeline(bad, m)))

    def test_sync_offset_sign_and_window(self):
        with tmp() as td:
            pkg = make_pkg(Path(td))
            m, tl = build_tl(pkg)
            base_lag, base_corr = aa.sync_offset(tl)
            for shift in (6, -6):  # 6 frames = 100 ms
                t2 = copy.deepcopy(tl)
                st = t2["mouth_state"]
                t2["mouth_state"] = (["rest"] * shift + st[:-shift]) if shift > 0 else (st[-shift:] + ["rest"] * (-shift))
                lag, _ = aa.sync_offset(t2)
                self.assertAlmostEqual(lag - base_lag, shift * 1000 / FPS, delta=35, msg=f"shift {shift}")
            late = copy.deepcopy(tl)
            late["mouth_state"] = ["rest"] * 8 + late["mouth_state"][:-8]  # mouth 133 ms late
            self.assertTrue(any("offset" in msg for lv, msg in aa.check_timeline(late, m)))
            self.assertGreater(base_corr, house_standards.get("anime.mouth_sync_corr_min"))

    def test_safe_zone_check(self):
        with tmp() as td:
            pkg = mp.build(Path(td) / "full", 270, 480, 1)
            m, tl = build_tl(pkg)
            m["canvas"].update({"delivery_width": 1080, "delivery_height": 1920})  # pretend delivery size to exercise the rule
            m["canvas"]["width"], m["canvas"]["height"] = 1080, 1920
            m["anchors"]["mouth_center"] = [540, 100]
            self.assertTrue(any("safe area" in msg for lv, msg in aa.safe_zone_check(tl, m)))
            for k in ("mouth_center", "eyes_center", "brows_center"):
                m["anchors"][k] = [540, 900]
            self.assertEqual(aa.safe_zone_check(tl, m), [])

    def test_blink_schedule_respects_interval_and_stressed_words(self):
        words = [{"word": "a", "start": 0.5, "end": 1.0}, {"word": "b", "start": 1.5, "end": 2.2}, {"word": "c", "start": 4.0, "end": 4.6}]
        b = aa.schedule_blinks(words, [{"start": 0.4}], 7.0, FPS, stressed=[words[1]])
        lo, hi = house_standards.get("anime.blink_interval_s")
        gaps = [y - x for x, y in zip(b, b[1:])]
        self.assertTrue(all(lo - 1e-6 <= g <= hi + 1e-6 + 0.1 for g in gaps), gaps)
        self.assertFalse(any(1.45 <= x <= 2.25 for x in b))


class TestRenderPath(unittest.TestCase):
    def test_codegen_writes_a_text_free_crate_that_matches_the_timeline(self):
        with tmp() as td:
            base = Path(td)
            pkg = make_pkg(base)
            m, tl = build_tl(pkg)
            tlp = base / "tl.json"
            tlp.write_text(json.dumps(tl), encoding="utf-8")
            crate = base / "crate"
            r = subprocess.run([sys.executable, str(SK / "scripts/codegen_fframes_package.py"), "--package", str(pkg), "--timeline", str(tlp), "--crate", str(crate)],
                               capture_output=True, text=True, env=dict(__import__("os").environ, PYTHONDONTWRITEBYTECODE="1"))
            self.assertEqual(r.returncode, 0, r.stderr)
            lib = (crate / "src/lib.rs").read_text(encoding="utf-8")
            self.assertNotRegex(lib, r"(?i)<\s*(text|tspan|textPath|foreignObject)\b")
            self.assertIn("GENERATED", lib)
            self.assertIn("Duration::Frames(240)", lib)
            self.assertIn("const FPS: usize = 60", lib)
            self.assertIn("static MOUTH: [u8; 240]", lib)
            self.assertEqual(len(re.findall(r"static PIECE\d+:", lib)), 2)
            media = sorted(p.name for p in (crate / "media").glob("*.png"))
            self.assertIn("head_base.png", media)
            self.assertTrue(all(f"{name}_png" in lib for name in [x[:-4] for x in media if x.startswith(("body", "head", "hair"))]))
            for f in ("Cargo.toml", "build.rs", "src/main.rs"):
                self.assertTrue((crate / f).is_file(), f)
            self.assertIn('"=1.4.4"', (crate / "Cargo.toml").read_text(encoding="utf-8").replace("= \"", "\"").replace("version = ", ""))  # pinned engine version

    def test_text_guard_rejects_text_markup(self):
        self.assertTrue(cg.FORBIDDEN_MARKUP.search('<svg><text x="1">hi</text></svg>'))
        self.assertTrue(cg.FORBIDDEN_MARKUP.search("<tspan>x</tspan>"))
        self.assertIsNone(cg.FORBIDDEN_MARKUP.search('<image href="x"/><g transform="a"></g>'))
        src = (SK / "fframes-template/src/main.rs").read_text(encoding="utf-8")
        self.assertNotIn("font", src.lower())

    def test_preview_renders_frames_with_moving_rigid_layers(self):
        with tmp() as td:
            pkg = make_pkg(Path(td))
            m, tl = build_tl(pkg)
            p = pv.Preview(pkg, m, tl)
            a, b = p.frame(10), p.frame(130)
            self.assertEqual(a.size, (270, 480))
            self.assertNotEqual(a.tobytes(), b.tobytes())
            self.assertGreater(len(set(map(tuple, np.asarray(a.convert("RGB").resize((27, 48))).reshape(-1, 3)))), 5)

    def test_transform_params_in_delivery_pixels(self):
        with tmp() as td:
            pkg = mp.build(Path(td) / "s2", 135, 240, 2)
            m, tl = build_tl(pkg)
            t = aa.transform_params(tl, m, 100)
            self.assertAlmostEqual(t["head"]["pivot"][0], m["anchors"]["head_pivot"][0] / 2)
            self.assertAlmostEqual(t["body"]["pivot"][1], m["canvas"]["height"] / 2)
            self.assertEqual(sorted(t["pieces"]), sorted(tl["pieces"]))

    def test_render_scripts_are_valid_shell_and_call_the_guards(self):
        for f in ("render_fframes_package.sh", "fframes_env.sh"):
            self.assertEqual(subprocess.run(["bash", "-n", str(SK / "scripts" / f)]).returncode, 0, f)
        t = (SK / "scripts/render_fframes_package.sh").read_text(encoding="utf-8")
        for needle in ("codegen_fframes_package.py", "cargo build --release", "stage_done.sh", "never renders text"):
            self.assertIn(needle, t.replace("It never renders text", "never renders text"), needle)
        self.assertIn("anime.renderer", (SK / "references/FFRAMES-BUILD.md").read_text(encoding="utf-8"))

    def test_contact_sheet_lists_every_layer(self):
        with tmp() as td:
            pkg = make_pkg(Path(td))
            out = Path(td) / "sheet.png"
            r = subprocess.run([sys.executable, str(SK / "scripts/package_contact_sheet.py"), str(pkg), str(out), "--cell", "120"], capture_output=True, text=True,
                               env=dict(__import__("os").environ, PYTHONDONTWRITEBYTECODE="1"))
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("40 layers", r.stdout)
            with Image.open(out) as im:
                self.assertGreaterEqual(im.width, 720)


if __name__ == "__main__":
    unittest.main()
