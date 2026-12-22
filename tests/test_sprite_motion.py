"""Pixel presenter sprite rule (owner the owner 2026-12-12): pop or animated only, never a 2-frame alternation;
required in OMG (Pixel Companion), optional add-on for Automatest and other brands, decided by the brand kit. CPU only."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
import sys as _sys
if str(Path(__file__).resolve().parent) not in _sys.path:
    _sys.path.insert(0, str(Path(__file__).resolve().parent))
from overlay_support import overlay_path  # private brand overlay fallback

ROOT = Path(__file__).resolve().parents[1]
TPL = ROOT / "skills/remotion-vertical-short/templates"
QA = ROOT / "skills/video-qa-gate/scripts"
CHECK = QA / "sprite_motion_check.py"
HOUSE = json.loads((ROOT / "shared/house-standards.json").read_text(encoding="utf-8"))
SM = HOUSE["shorts_formula"]["sprite_motion"]
REQ = os.environ.get("REQUIRE_TOOLS") == "1"
WORDS = {"words": [{"word": "a", "start": 0.2, "end": 0.6, "lang": "ar"}, {"word": "b", "start": 0.7, "end": 1.0, "lang": "ar"},
                   {"word": "C", "start": 1.1, "end": 1.5, "lang": "en"}, {"word": "d", "start": 2.0, "end": 2.6, "lang": "ar"}]}


def need(tool):
    if shutil.which(tool):
        return
    if REQ:
        raise AssertionError(f"{tool} is required in CI (REQUIRE_TOOLS=1)")
    raise unittest.SkipTest(f"{tool} not installed")


def run(*args, **kw):
    return subprocess.run([str(a) for a in args], capture_output=True, text=True, **kw)


class Exports(unittest.TestCase):
    """Storyboard -> export_overlays.ts -> plan.sprite."""
    def setUp(self):
        need("node")
        self.d = Path(tempfile.mkdtemp(prefix="sprite-"))
        self.addCleanup(shutil.rmtree, self.d, ignore_errors=True)
        (self.d / "public/data").mkdir(parents=True); (self.d / "public/brand").mkdir(parents=True)
        shutil.copy(ROOT / "shared/house-standards.json", self.d / "public/brand/house-standards.json")
        (self.d / "public/data/words.json").write_text(json.dumps(WORDS))
        self.sb = json.loads((TPL / "storyboard.example.json").read_text(encoding="utf-8"))
        self.sb["groups"] = [[0, 2], [3, 3]]
        self.kit = json.loads((ROOT / "skills/brand-kit-manifest/templates/brand-kit.example.json").read_text(encoding="utf-8"))

    def export(self, kit_edit=None, shots=None):
        kit = json.loads(json.dumps(self.kit))
        if kit_edit:
            kit_edit(kit)
        (self.d / "public/brand/brand-kit.json").write_text(json.dumps(kit))
        sb = json.loads(json.dumps(self.sb))
        if shots is not None:
            for s in sb["shots"]:
                s.pop("pixel", None)
            for idx, extra in shots.items():
                sb["shots"][idx].update(extra)
        (self.d / "public/data/storyboard.json").write_text(json.dumps(sb))
        r = run("node", "--experimental-strip-types", TPL / "export_overlays.ts", self.d, self.d / "o")
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads((self.d / "o.plan.json").read_text()), json.loads((self.d / "o.overlays.json").read_text())

    def check(self, *extra):
        return run(sys.executable, CHECK, self.d / "o.plan.json", *extra)

    def gate(self, **env):
        vid = self.d / "v.mp4"
        if not vid.exists():
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=gray:s=1080x1920:r=30:d=4",
                            "-f", "lavfi", "-i", "sine=f=220:d=4", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "ultrafast",
                            "-c:a", "aac", "-shortest", str(vid)], check=True)
        e = {"PATH": os.environ["PATH"], "QA_PROFILE": "generic", "PLAN_JSON": str(self.d / "o.plan.json"), **env}
        return run("bash", QA / "qa_gate.sh", vid, env=e).stdout

    # --- modes
    def test_default_shot_is_pop_and_passes(self):
        plan, ov = self.export()
        sp = plan["sprite"]
        self.assertEqual(len(sp["appearances"]), 1)
        a = sp["appearances"][0]
        self.assertEqual(a["mode"], "pop"); self.assertEqual(set(a["sequence"]), {"curious"}); self.assertEqual(a["problems"], [])
        self.assertEqual([o["mode"] for o in ov if o["kind"] == "sprite"], ["pop"])
        r = self.check(); self.assertEqual(r.returncode, 0, r.stdout)

    def test_animated_four_frame_cycle_passes(self):
        plan, _ = self.export(shots={2: {"pixel": "walk", "pixelMotion": {"mode": "animated", "frames": ["w1", "w2", "w3", "w4"]}}})
        a = plan["sprite"]["appearances"][0]
        self.assertEqual(a["mode"], "animated"); self.assertEqual(len(set(a["sequence"])), 4); self.assertEqual(a["problems"], [])
        r = self.check(); self.assertEqual(r.returncode, 0, r.stdout)

    def test_animated_two_frame_cycle_fails(self):
        plan, _ = self.export(shots={2: {"pixel": "idle", "pixelMotion": {"mode": "animated", "frames": ["a", "b"]}}})
        r = self.check(); self.assertEqual(r.returncode, 1, r.stdout); self.assertIn("distinct frames", r.stdout)

    def test_pop_with_two_alternating_frames_fails(self):
        plan, _ = self.export(shots={2: {"pixel": "idle", "pixelMotion": {"mode": "pop", "frames": ["a", "b"]}}})
        r = self.check(); self.assertEqual(r.returncode, 1, r.stdout); self.assertIn("one still pose", r.stdout)

    def test_unknown_mode_fails(self):
        plan, _ = self.export(shots={2: {"pixel": "idle", "pixelMotion": {"mode": "loop2"}}})
        r = self.check(); self.assertEqual(r.returncode, 1, r.stdout); self.assertIn("pop|animated", r.stdout)

    def test_contiguous_pop_shots_swapping_two_states_back_and_forth_fail(self):
        # persistent track over 4 touching shots: A B A B = the banned alternation across shots
        sb = self.sb
        base = {"layout": "broll", "broll": "broll/clip02.mp4"}
        sb["shots"] = [sb["shots"][0],
                       {"from": 2.0, "to": 3.0, **base, "pixel": "a"}, {"from": 3.0, "to": 4.0, **base, "pixel": "b"},
                       {"from": 4.0, "to": 5.0, **base, "pixel": "a"}, {"from": 5.0, "to": 6.0, **base, "pixel": "b"},
                       sb["shots"][-1]]
        plan, _ = self.export()
        self.assertEqual(len(plan["sprite"]["appearances"]), 1)
        r = self.check(); self.assertEqual(r.returncode, 1, r.stdout); self.assertIn("2-frame alternation", r.stdout)

    def test_contiguous_shots_with_four_states_pass(self):
        sb = self.sb
        base = {"layout": "broll", "broll": "broll/clip02.mp4"}
        sb["shots"] = [sb["shots"][0],
                       {"from": 2.0, "to": 3.0, **base, "pixel": "a"}, {"from": 3.0, "to": 4.0, **base, "pixel": "b"},
                       {"from": 4.0, "to": 5.0, **base, "pixel": "c"}, {"from": 5.0, "to": 6.0, **base, "pixel": "a"},
                       sb["shots"][-1]]
        self.export()
        r = self.check(); self.assertEqual(r.returncode, 0, r.stdout)

    # --- required (OMG) vs optional (other brands)
    def test_omg_requires_pixel_companion(self):
        def omg(k):
            k["style_pack"] = "retro-8bit"; k["assets"]["character"].pop("required", None); k["assets"]["character"]["name"] = "Pixel Companion"
        plan, _ = self.export(omg, shots={})
        self.assertTrue(plan["sprite"]["required"]); self.assertEqual(plan["sprite"]["appearances"], [])
        r = self.check(); self.assertEqual(r.returncode, 1, r.stdout); self.assertIn("Pixel Companion", r.stdout)
        self.assertIn("FAIL mascot", self.gate())
        plan, _ = self.export(omg)
        self.assertEqual(self.check().returncode, 0)
        self.assertIn("PASS mascot", self.gate())

    def test_omg_kit_required_true_and_sprite_present_passes(self):
        def omg(k):
            k["style_pack"] = "retro-8bit"; k["assets"]["character"]["required"] = True
        plan, _ = self.export(omg)
        self.assertTrue(plan["sprite"]["required"]); self.assertEqual(self.check().returncode, 0)

    def test_automatest_and_other_brands_sprite_is_optional(self):
        for pack in ("automatest-tech", "neutral"):
            def other(k, pack=pack):
                k["style_pack"] = pack; k["assets"]["character"]["required"] = False
            plan, _ = self.export(other, shots={})
            self.assertFalse(plan["sprite"]["required"], pack)
            r = self.check(); self.assertEqual(r.returncode, 0, r.stdout)
            out = self.gate(); self.assertIn("PASS mascot", out, out); self.assertIn("PASS sprite_motion", out, out)
            # absent key on a non-OMG kit: optional too
            plan, _ = self.export(lambda k, pack=pack: (k.__setitem__("style_pack", pack), k["assets"]["character"].pop("required", None)), shots={})
            self.assertFalse(plan["sprite"]["required"], pack)

    def test_optional_brand_sprite_still_obeys_the_motion_rule(self):
        def other(k):
            k["style_pack"] = "automatest-tech"; k["assets"]["character"]["required"] = False
        self.export(other, shots={2: {"pixel": "idle", "pixelMotion": {"mode": "animated", "frames": ["a", "b"]}}})
        self.assertEqual(self.check().returncode, 1)

    def test_plan_without_sprite_block_is_bad_input(self):
        p = self.d / "old.json"; p.write_text(json.dumps({"mascot": [{"t0": 1, "t1": 2}]}))
        r = run(sys.executable, CHECK, p); self.assertEqual(r.returncode, 2, r.stdout)


@unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg not installed")
class RenderedPixels(unittest.TestCase):
    """Synthetic renders: a sprite box whose drawing changes over time."""
    FPS = 30
    BOX = {"x": 64, "y": 990, "w": 230, "h": 230}

    def setUp(self):
        self.d = Path(tempfile.mkdtemp(prefix="spritepx-"))
        self.addCleanup(shutil.rmtree, self.d, ignore_errors=True)

    def render(self, pattern, name="r.mp4", bob=False):
        """pattern: list of drawing ids, one per video frame, for frames 30..120 (before: nothing, after: nothing)."""
        import contextlib
        import numpy as np
        from PIL import Image, ImageDraw
        colours = [(220, 40, 40), (40, 220, 40), (40, 40, 220), (220, 220, 40), (220, 40, 220), (40, 220, 220)]
        tiles = {}
        for pid in set(pattern):
            tile = Image.new("RGB", (230, 230), (17, 17, 17))
            dr = ImageDraw.Draw(tile)
            dr.rectangle([0, 0, 229, 229], fill=(17, 17, 17), outline=(255, 255, 255), width=4)
            c = colours[pid]
            for j in range(pid + 1):
                dr.rectangle([30 + j * 25, 40, 50 + j * 25, 190], fill=c)
            dr.ellipse([80, 20 + pid * 12, 150, 90 + pid * 12], fill=c)
            tiles[pid] = np.asarray(tile, dtype=np.uint8)
        bg = (30, 30, 40)
        canvas = np.full((1920, 1080, 3), bg, dtype=np.uint8)
        out = self.d / name
        proc = subprocess.Popen(
            ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", "1080x1920", "-r", str(self.FPS),
             "-i", "-", "-c:v", "libx264", "-preset", "ultrafast", "-qp", "0", "-pix_fmt", "yuv444p", str(out)],
            stdin=subprocess.PIPE,
        )
        prev_rect = None
        failed = False
        try:
            assert proc.stdin is not None
            for f in range(150):
                if prev_rect is not None:
                    px, py = prev_rect
                    canvas[py:py + 230, px:px + 230] = bg
                    prev_rect = None
                k = f - 30
                if 0 <= k < len(pattern):
                    dy = int(round(4 * ((f % 8) / 4 - 1))) if bob else 0
                    x, y = self.BOX["x"], self.BOX["y"] + dy
                    canvas[y:y + 230, x:x + 230] = tiles[pattern[k]]
                    prev_rect = (x, y)
                proc.stdin.write(canvas.tobytes())
        except BaseException:
            failed = True
            raise
        finally:
            if failed and proc.poll() is None:
                with contextlib.suppress(ProcessLookupError):
                    proc.kill()
            close_err = None
            if proc.stdin:
                try:
                    proc.stdin.close()
                except OSError as exc:
                    close_err = exc
            rc = proc.wait()
            if not failed:
                if close_err is not None:
                    raise close_err
                if rc != 0:
                    raise RuntimeError(f"ffmpeg encode failed (rc={rc}) for {out}")
        return out

    def inputs(self, mode="pop"):
        ov = self.d / "ov.json"
        ov.write_text(json.dumps([{"id": "sprite_shot1", "kind": "sprite", "mode": mode, **self.BOX, "t0": 1.0, "t1": 4.0}]))
        plan = self.d / "plan.json"
        plan.write_text(json.dumps({"sprite": {"required": False, "appearances": [
            {"id": "sprite1", "mode": mode, "sequence": (["p", "q", "r", "s"] * 23)[:90] if mode == "animated" else ["x"] * 90, "t0": 1.0, "t1": 4.0, "problems": []}]}}))
        return plan, ov

    def check(self, video, mode="pop"):
        plan, ov = self.inputs(mode)
        return run(sys.executable, CHECK, plan, "--overlays", ov, "--render", video)

    def test_rendered_two_frame_alternation_fails(self):
        v = self.render([i % 2 for i in range(90)])          # A B A B ... every frame
        r = self.check(v); self.assertEqual(r.returncode, 1, r.stdout); self.assertIn("alternates between 2 frames", r.stdout)

    def test_rendered_two_frame_alternation_with_holds_fails(self):
        v = self.render([(i // 5) % 2 for i in range(90)])    # each drawing held 5 frames
        r = self.check(v); self.assertEqual(r.returncode, 1, r.stdout)

    def test_rendered_pop_still_pose_with_bob_passes(self):
        v = self.render([0] * 90, bob=True)
        r = self.check(v); self.assertEqual(r.returncode, 0, r.stdout)

    def test_rendered_single_blink_passes(self):
        pat = [0] * 90; pat[40:44] = [1] * 4                  # A ... B ... A once: not a loop
        v = self.render(pat)
        r = self.check(v); self.assertEqual(r.returncode, 0, r.stdout)

    def test_rendered_four_frame_cycle_passes(self):
        v = self.render([(i // 5) % 4 for i in range(90)])
        r = self.check(v, "animated"); self.assertEqual(r.returncode, 0, r.stdout)


class HouseAndDocs(unittest.TestCase):
    def test_house_numbers(self):
        self.assertEqual(SM["modes"], ["pop", "animated"])
        self.assertGreaterEqual(SM["animated"]["min_unique_frames"], 4)
        self.assertEqual(SM["banned_two_frame_alternation"]["unique_frames"], 2)
        self.assertIn("retro-8bit", SM["required_style_packs"])
        self.assertNotIn("automatest-tech", SM["required_style_packs"])

    def test_rule_is_documented(self):
        for p in ("skills/omg-shorts/SKILL.md", "skills/automatest-shorts/SKILL.md", "skills/brand-kit-manifest/SKILL.md",
                  "cards/aspects/shorts-formula.md"):
            src = overlay_path(p) if p.startswith(("skills/omg-shorts/", "skills/automatest-shorts/")) else ROOT / p
            self.assertIn("shorts_formula.sprite_motion", src.read_text(encoding="utf-8"), p)
        kit = json.loads((ROOT / "skills/brand-kit-manifest/templates/brand-kit.example.json").read_text(encoding="utf-8"))
        self.assertIn("required", kit["assets"]["character"])

    def test_component_limits_mode(self):
        t = (TPL / "spriteMotion.ts").read_text(encoding="utf-8")
        self.assertIn('["pop", "animated"]', t)
        self.assertIn("SpriteTrack", (TPL / "Short.tsx").read_text(encoding="utf-8"))

    def test_differs_early_exit_mask_and_negative_shift(self):
        import numpy as np
        from unittest import mock
        sys.path.insert(0, str(QA))
        import sprite_motion_check as smc
        a = np.zeros((16, 16, 3), dtype=np.int16)
        b = a.copy()
        b[2:6, 2:6] = 100
        with self.assertRaises(ValueError):
            smc.differs(a, b, 24, -1)
        self.assertEqual(smc.differs(a, b, 24, 2, stop_below=None), 16)
        orig_abs = np.abs
        with mock.patch.object(np, "abs", wraps=orig_abs) as m_abs:
            self.assertEqual(smc.differs(a, b, 24, 2, stop_below=20), 16)
            # Only the initial (0, 0) shift executes its 3 per-channel abs calls before early exit.
            self.assertEqual(m_abs.call_count, 3)
        mask_off = np.zeros((16, 16), dtype=bool)
        self.assertEqual(smc.differs(a, b, 24, 0, ma=mask_off, mb=mask_off), 0)

    def test_sprite_hygiene_and_pair_coherence_gate(self) -> None:
        import numpy as np
        from PIL import Image
        sys.path.insert(0, str(QA))
        import sprite_motion_check as smc
        with tempfile.TemporaryDirectory(prefix="sprhyg-") as td:
            d = Path(td)
            # Clean smooth pair: solid rounded-box silhouette with 2 colors, slight blink change (IoU ~ 0.99)
            a = np.zeros((120, 120, 4), dtype=np.uint8)
            a[20:100, 35:85] = (40, 120, 220, 255)
            b = a.copy()
            b[40:44, 48:72] = (20, 20, 30, 255)
            pa, pb = d / "01_idle.png", d / "02_blink.png"
            Image.fromarray(a).save(pa)
            Image.fromarray(b).save(pb)
            bad_ok, notes_ok = smc.check_sprite_assets([str(pa), str(pb)])
            self.assertEqual(bad_ok, [], bad_ok)
            self.assertTrue(any("iou=" in n for n in notes_ok))

            # Corrupted frame: hole + severed island + magenta fringe + baseline drift + low IoU/jump/bbox + >32 colors
            c = np.zeros((120, 120, 4), dtype=np.uint8)
            c[20:96, 10:110] = (200, 80, 50, 255)  # bot=96 vs 100 (4px drift), width 100 vs 50 (+50px)
            c[45:60, 45:60] = (0, 0, 0, 0)         # enclosed hole
            c[5:12, 5:12] = (255, 0, 255, 255)     # disconnected island + magenta fringe
            for k in range(40):
                c[25 + (k // 10), 15 + (k % 10)] = (k * 5, 100, 150, 255)
            pc = d / "03_bad.png"
            Image.fromarray(c).save(pc)
            bad_fail, _ = smc.check_sprite_assets([str(pa), str(pc)])
            joined = "\n".join(bad_fail)
            for needle in ("enclosed transparent hole", "disconnected opaque islands", "magenta chroma-fringe", "unique RGB colors", "baseline drift", "IoU", "RGB diff", "bbox delta"):
                self.assertIn(needle, joined, joined)

            # Missing --assets-dir or empty --assets-dir returns rc=2; missing animated PNG is reported instead of skipped
            p_plan = d / "plan.json"
            p_plan.write_text(json.dumps({"sprite": {"required": False, "appearances": [{"id": "s1", "mode": "animated", "drawings": ["f1"], "sequence": ["f1", "f2", "f3", "f4"], "t0": 0.0, "t1": 1.0, "problems": []}]}}))
            self.assertEqual(smc.main([str(p_plan), "--assets-dir", str(d / "no_such_dir")]), 2)
            empty_dir = d / "empty_sprites"
            empty_dir.mkdir()
            self.assertEqual(smc.main([str(p_plan), "--assets-dir", str(empty_dir)]), 2)
            # --public-dir without --brand-kit FAILS closed unless plan declares waivers.sprite_asset_check.reason
            import contextlib, io
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                self.assertEqual(smc.main([str(p_plan), "--public-dir", str(d)]), 1)
            self.assertIn("FAIL sprite_asset_check", buf.getvalue())
            waived_plan = dict(json.loads(p_plan.read_text()))
            waived_plan["waivers"] = {"sprite_asset_check": {"reason": "unit-test explicit waiver"}}
            p_waived = d / "plan_waived.json"
            p_waived.write_text(json.dumps(waived_plan))
            buf_w = io.StringIO()
            with contextlib.redirect_stdout(buf_w):
                self.assertEqual(smc.main([str(p_waived), "--public-dir", str(d)]), 0)
            self.assertIn("WAIVED sprite_asset_check:", buf_w.getvalue())
            kit_p = d / "kit.json"
            kit_p.write_text(json.dumps({"assets": {"character": {"dir": "sprites", "states": {"f1": "missing.png"}}}}))
            good_dir = d / "good_sprites"
            good_dir.mkdir()
            Image.fromarray(a).save(good_dir / "01.png")
            self.assertEqual(smc.main([str(p_plan), "--assets-dir", str(good_dir), "--public-dir", str(d), "--brand-kit", str(kit_p)]), 1)
            grps, missing = smc._resolve_plan_asset_groups(json.loads(p_plan.read_text()), {"assets": {"character": {"dir": "sprites", "states": {"f1": "missing.png"}}}}, str(d))
            self.assertEqual(grps, [])
            self.assertTrue(any("missing animated sprite frame" in m for m in missing), missing)

    def test_pixel_character_breathing_and_one_shot_default(self) -> None:
        pc = (TPL / "PixelCharacter.tsx").read_text(encoding="utf-8")
        sm_ts = (TPL / "spriteMotion.ts").read_text(encoding="utf-8")
        self.assertNotIn("Math.PI * 4", pc)
        self.assertIn("Math.min(2, s.bob)", pc)
        self.assertIn("spec.loop === true ?", sm_ts)


if __name__ == "__main__":
    unittest.main()
