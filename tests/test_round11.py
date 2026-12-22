"""Round 11 (Orchestrator round 10 + Course Producer re-review of PR 20 at 80318c5): matte flicker wired into the final gate, RVM blocked in the lock, stream_matte device and
revision rules, CI timeouts, float64 box blur, face-box validation, alpha_cleanup exit codes, BGM from frame 0, text-region export.
numpy + ffmpeg + node (optional), CPU, a few seconds each. Runs under unittest (CI) and pytest."""
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
SK = ROOT / "skills/video-matting-flicker-free"
QA = ROOT / "skills/video-qa-gate/scripts/qa_gate.sh"
TOOLS = shutil.which("ffmpeg") and shutil.which("ffprobe")
needs_tools = unittest.skipUnless(TOOLS or os.environ.get("REQUIRE_TOOLS") == "1", "ffmpeg required")


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod); return mod


def ff(*args):
    subprocess.run(["ffmpeg", "-v", "error", "-y", *args], check=True)


LOCK = json.loads((ROOT / "docs/setup/models.lock.json").read_text(encoding="utf-8"))


class RvmBlocked(unittest.TestCase):
    """Orchestrator P1-2 / Course Producer P1-1: the GPL-3.0 RobustVideoMatting weights are not installable; setup docs agree with AGENTS.md."""

    def test_no_gpl_model_in_the_lock(self):
        for m in LOCK["models"]:
            lic = m["licence"]
            self.assertIsNone(re.search(r"(?<![A-Za-z])A?GPL", lic), f"{m['id']}: {lic}")   # GPL and AGPL; LGPL is a different (linkable) licence
            self.assertNotIn("rvm", m["id"].lower())
            self.assertNotIn("RobustVideoMatting", json.dumps(m))

    def test_blocked_matting_models_are_never_installable(self):
        ids = {m["id"] for m in LOCK["models"]}
        for blocked in ("rvm-mobilenetv3", "matanyone", "sam2matting", "maggie", "deva", "rmbg-1.4", "rmbg-2.0", "gvm", "insightface-buffalo_l"):
            self.assertNotIn(blocked, ids, blocked)
        nd = {e["id"]: e["reason"] for e in LOCK["not_downloadable"]}
        self.assertIn("rvm-mobilenetv3", nd)
        self.assertIn("GPL-3.0", nd["rvm-mobilenetv3"]); self.assertIn("BLOCKED", nd["rvm-mobilenetv3"])

    def test_extras_text_and_setup_docs_do_not_offer_rvm(self):
        self.assertNotIn("RVM", LOCK["profiles"]["extras"])
        self.assertNotIn("RVM", (ROOT / "docs/setup/INSTALL.md").read_text(encoding="utf-8"))
        pre = (ROOT / "docs/setup/PREREQUISITES.md").read_text(encoding="utf-8")
        head, _, blocked = pre.partition("## Not downloadable")
        self.assertNotIn("rvm", head.lower())
        self.assertIn("rvm-mobilenetv3", blocked)
        self.assertIn("RVM", (ROOT / "AGENTS.md").read_text(encoding="utf-8"))   # the rule the setup docs now agree with

    def test_no_download_profile_touches_rvm(self):
        fm = (ROOT / "scripts/setup/fetch_models.py").read_text(encoding="utf-8") + (ROOT / "scripts/setup/_lock.py").read_text(encoding="utf-8")
        self.assertNotIn("rvm", fm.lower())


class StreamMatte(unittest.TestCase):
    """Course Producer P1-2: no silent CPU fallback; BiRefNet and ViTMatte load at the revisions pinned in the lock."""
    sm = _load("stream_matte", ROOT / "shared/scripts/stream_matte.py")

    def test_auto_refuses_the_cpu(self):
        with self.assertRaises(RuntimeError) as c:
            self.sm.resolve_device("auto", cuda_available=False)
        self.assertIn("--device cpu", str(c.exception))
        self.assertEqual(self.sm.resolve_device("auto", cuda_available=True), "cuda:0")
        self.assertEqual(self.sm.resolve_device("cpu"), "cpu")            # explicit CPU is the owner's call
        self.assertEqual(self.sm.resolve_device("cuda:1"), "cuda:1")

    def _frames(self, d):
        from PIL import Image
        Image.new("RGB", (16, 16), (10, 20, 30)).save(d / "f0001.png")

    def test_stream_refuses_auto_without_cuda_and_never_loads_a_model(self):
        called = []
        with tempfile.TemporaryDirectory() as t, mock.patch.dict(sys.modules, {"torch": None}):   # None = ImportError: no torch, no CUDA
            d = Path(t); self._frames(d)
            with self.assertRaises(RuntimeError):
                self.sm.stream_matte_frames(d, d / "out", device="auto", birefnet_factory=lambda dev: called.append(dev), vitmatte_factory=lambda dev, b: called.append(dev))
            self.assertEqual(called, [])
            self.assertEqual(self.sm.main(["--in", str(d), "--out", str(d / "o2"), "--device", "auto"]), 2)   # the CLI exits 2, not a CPU run

    def test_explicit_cpu_is_accepted(self):
        seen = []
        def bf(dev):
            seen.append(dev); return lambda img: img.convert("L")
        def vm(dev, band):
            seen.append(dev); return lambda rgb, coarse: coarse
        with tempfile.TemporaryDirectory() as t:
            d = Path(t); self._frames(d)
            rep = self.sm.stream_matte_frames(d, d / "out", device="cpu", birefnet_factory=bf, vitmatte_factory=vm)
            self.assertEqual(seen, ["cpu", "cpu"]); self.assertEqual(rep["device"], "cpu")

    def test_revisions_come_from_the_lock_and_match_the_manifest(self):
        man = json.loads((ROOT / "shared/models-manifest.json").read_text(encoding="utf-8"))
        models = man.get("models", man)
        rb = self.sm.pinned_revision("birefnet", "ZhengPeng7/BiRefNet"); rv = self.sm.pinned_revision("vitmatte-small", "hustvl/vitmatte-small-composition-1k")
        self.assertRegex(rb, r"^[0-9a-f]{40}$"); self.assertRegex(rv, r"^[0-9a-f]{40}$")
        self.assertEqual(rb, models["birefnet"]["revision"]); self.assertEqual(rv, models["vitmatte_small_safetensors"]["revision"])
        with self.assertRaises(ValueError):
            self.sm.pinned_revision("birefnet", "someone/else")
        with self.assertRaises(ValueError):
            self.sm.pinned_revision("not-in-lock", "x/y")

    def test_unpinned_lock_entry_is_an_error(self):
        with tempfile.TemporaryDirectory() as t:
            p = Path(t) / "lock.json"; p.write_text(json.dumps({"models": [{"id": "birefnet", "repo": "ZhengPeng7/BiRefNet", "revision": "main"}]}))
            with self.assertRaises(ValueError):
                self.sm.pinned_revision("birefnet", "ZhengPeng7/BiRefNet", p)

    def test_loaders_pass_the_pinned_revision_to_from_pretrained(self):
        calls = []
        class Fake:
            def __init__(self, *a, **k): pass
            def to(self, *a): return self
            def eval(self): return self
            def half(self): return self
        def fp(*a, **k):
            calls.append((a, k)); return Fake()
        tf = mock.MagicMock(); tv = mock.MagicMock(); tv.transforms = tf
        trf = mock.MagicMock()
        trf.AutoModelForImageSegmentation.from_pretrained = fp
        trf.VitMatteForImageMatting.from_pretrained = fp
        trf.VitMatteImageProcessor.from_pretrained = fp
        with mock.patch.dict(sys.modules, {"torch": mock.MagicMock(), "torchvision": tv, "torchvision.transforms": tf, "transformers": trf}):
            self.sm._load_birefnet_predictor("cpu"); self.sm._load_vitmatte_refiner("cpu", 10)
        self.assertEqual(len(calls), 3, calls)
        for a, k in calls:
            self.assertIn(a[0], ("ZhengPeng7/BiRefNet", "hustvl/vitmatte-small-composition-1k"))
            want = self.sm.pinned_revision("birefnet", a[0]) if a[0].startswith("Zheng") else self.sm.pinned_revision("vitmatte-small", a[0])
            self.assertEqual(k.get("revision"), want, (a, k))
        self.assertTrue(any(k.get("trust_remote_code") for _, k in calls))   # the remote code is what the revision pins

    def test_no_from_pretrained_without_a_revision(self):
        src = (ROOT / "shared/scripts/stream_matte.py").read_text(encoding="utf-8")
        for m in re.finditer(r"from_pretrained\(([^\n]*)\)", src):
            self.assertIn("revision=", m.group(1), m.group(0))


class CiTimeouts(unittest.TestCase):
    def test_every_job_has_a_timeout_and_the_test_job_is_bounded(self):
        text = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
        parts = re.split(r"^  ([a-z][a-z-]*):[ \t]*$", text.split("\njobs:\n", 1)[1], flags=re.M)
        jobs = list(zip(parts[1::2], parts[2::2]))
        self.assertGreaterEqual(len(jobs), 4)
        for name, body in jobs:
            m = re.search(r"^    timeout-minutes: (\d+)$", body, re.M)
            self.assertIsNotNone(m, name + " has no timeout-minutes (a hung run burned a 54 minute job)")
            self.assertLessEqual(int(m.group(1)), 60, name)
        self.assertLessEqual(int(re.search(r"timeout-minutes: (\d+)", dict(jobs)["cpu-tests"]).group(1)), 45)


class BoxBlurPrecision(unittest.TestCase):
    mf = _load("matte_flicker", SK / "scripts/matte_flicker.py")

    def test_box_blur_is_float64_exact_on_a_large_frame(self):
        x = np.full((1920, 1080), 0.37, np.float32)
        out = self.mf._box_blur(x, 9)
        self.assertEqual(out.dtype, np.float64)
        self.assertLess(float(np.abs(out - 0.37).max()), 1e-6)   # a float32 cumsum over 2 M pixels is off by whole percent here

    def test_face_box_validation(self):
        v = self.mf.validate_face_boxes
        self.assertIsNone(v([[0.3, 0.2, 0.2, 0.2]] * 10, 10))
        self.assertIn("empty", v([], 10))
        self.assertIn("5 frames", v([[0.3, 0.2, 0.2, 0.2]] * 5, 10))
        self.assertIn("four fractions", v([[0.3, 0.2, 0.2]] * 10, 10))
        self.assertIn("four fractions", v([[0.3, 0.2, 1.4, 0.2]] * 10, 10))
        self.assertIn("no area", v([[0.3, 0.2, 0.0, 0.2]] * 10, 10))


@needs_tools
class CliAndGate(unittest.TestCase):
    mf = _load("matte_flicker", SK / "scripts/matte_flicker.py")
    ac = _load("alpha_cleanup", SK / "scripts/alpha_cleanup.py")

    @classmethod
    def setUpClass(cls):
        cls.tmpd = tempfile.TemporaryDirectory(); cls.d = Path(cls.tmpd.name)
        person = "drawbox=x=120:y=150:w=300:h=760:color=white:t=fill,gblur=sigma=3"
        cls.stable = cls.d / "stable.mkv"; cls.flick = cls.d / "flick.mkv"; cls.src = cls.d / "src.mkv"; cls.final = cls.d / "final.mp4"
        ff("-f", "lavfi", "-i", f"color=c=black:s=540x960:r=30:d=0.4,{person},format=gray", "-c:v", "ffv1", str(cls.stable))
        ff("-f", "lavfi", "-i", f"color=c=black:s=540x960:r=30:d=0.4,{person},geq=lum='if(between(lum(X,Y),6,249),clip(lum(X,Y)+(random(1)-0.5)*220,0,255),lum(X,Y))',format=gray", "-c:v", "ffv1", str(cls.flick))
        ff("-f", "lavfi", "-i", "color=c=gray:s=540x960:r=30:d=0.4,format=gray", "-c:v", "ffv1", str(cls.src))
        ff("-f", "lavfi", "-i", "color=c=gray:s=320x320:r=30:d=1", "-f", "lavfi", "-i", "sine=f=440:d=1:sample_rate=48000", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-ar", "48000", "-shortest", str(cls.final))

    @classmethod
    def tearDownClass(cls):
        cls.tmpd.cleanup()

    def gate(self, **env):
        e = dict(os.environ, QA_PROFILE="short"); [e.pop(k, None) for k in ("MATTE_ALPHA", "MATTE_SOURCE", "MATTE_FACE_BOXES", "ALPHA_VIDEO")]
        e.update({k: str(v) for k, v in env.items()})
        r = subprocess.run(["bash", str(QA), str(self.final), "320", "320", "30", "-14", "60", "0", "60"], capture_output=True, text=True, env=e, timeout=600)
        return r.stdout

    def test_gate_fails_a_matte_render_without_matte_inputs(self):
        out = self.gate(ALPHA_VIDEO=self.stable)
        self.assertIn("FAIL matte_flicker (not checked: MATTE_ALPHA is required for QA_PROFILE=short)", out)

    def test_gate_does_not_ask_for_a_matte_when_the_render_has_none(self):
        out = self.gate()
        self.assertNotIn("matte_flicker", out)

    def test_gate_passes_a_stable_matte_and_fails_a_flickering_one(self):
        self.assertIn("PASS matte_flicker", self.gate(ALPHA_VIDEO=self.stable, MATTE_ALPHA=self.stable, MATTE_SOURCE=self.src))
        out = self.gate(ALPHA_VIDEO=self.flick, MATTE_ALPHA=self.flick, MATTE_SOURCE=self.src)
        self.assertIn("FAIL matte_flicker", out); self.assertNotIn("PASS matte_flicker", out)

    def test_gate_rejects_bad_face_boxes_as_a_crash_not_a_pass(self):
        bad = self.d / "boxes_empty.json"; bad.write_text("[]")
        out = self.gate(ALPHA_VIDEO=self.stable, MATTE_ALPHA=self.stable, MATTE_SOURCE=self.src, MATTE_FACE_BOXES=bad)
        self.assertIn("FAIL matte_flicker (check crashed or bad input (exit 2))", out)

    def test_cli_exits_2_on_empty_or_short_face_boxes(self):
        for name, content in (("empty", "[]"), ("short", json.dumps([[0.3, 0.2, 0.2, 0.2]] * 3))):
            p = self.d / f"fb_{name}.json"; p.write_text(content)
            self.assertEqual(self.mf.main([str(self.stable), str(self.src), "--face-boxes", str(p)]), 2, name)
        ok = self.d / "fb_ok.json"; ok.write_text(json.dumps([[0.3, 0.2, 0.2, 0.2]] * 12))
        self.assertEqual(self.mf.main([str(self.stable), str(self.src), "--face-boxes", str(ok), "--size", "270x480"]), 0)

    def test_alpha_cleanup_reports_an_ffmpeg_failure_and_a_short_write(self):
        good = self.d / "clean_ok.mkv"
        self.assertEqual(self.ac.main([str(self.stable), str(good)]), 0)
        self.assertEqual(self.mf.count_frames(str(good)), self.mf.count_frames(str(self.stable)))
        self.assertEqual(self.ac.main([str(self.stable), str(self.d / "no_such_dir" / "out.mkv")]), 2)    # ffmpeg cannot open the output: exit 2, not "0 frames" success


class RenderPathWiring(unittest.TestCase):
    def test_render_short_exports_the_matte_and_text_region_inputs(self):
        rs = (ROOT / "skills/remotion-vertical-short/scripts/render_short.sh").read_text(encoding="utf-8")
        for needle in ("export MATTE_ALPHA", "MATTE_SOURCE", "TEXT_REGIONS_JSON", ".text_regions.json", "storyboard.json"):
            self.assertIn(needle, rs, needle)
        gate = QA.read_text(encoding="utf-8")
        self.assertIn("video-matting-flicker-free/scripts/matte_flicker.py", gate)
        self.assertIn("need matte_flicker MATTE_ALPHA MATTE_SOURCE", gate)

    def test_bgm_plays_from_frame_zero_not_only_inside_the_presenter_sequence(self):
        t = (ROOT / "skills/remotion-vertical-short/templates/Short.tsx").read_text(encoding="utf-8")
        self.assertEqual(t.count("audio/bgm.wav"), 1)
        self.assertLess(t.index("audio/bgm.wav"), t.index('<Sequence from={presenterStartFrame(SB)} name="presenter">'))

    @unittest.skipUnless(shutil.which("node"), "node required")
    def test_export_overlays_writes_text_regions_for_the_caption_plates(self):
        T = ROOT / "skills/remotion-vertical-short/templates"
        with tempfile.TemporaryDirectory() as t:
            rd = Path(t) / "remotion"; (rd / "public/data").mkdir(parents=True); (rd / "public/brand").mkdir(parents=True)
            sb = json.loads((T / "storyboard.example.json").read_text(encoding="utf-8"))
            (rd / "public/data/storyboard.json").write_text(json.dumps(sb))
            words = [{"word": w, "start": 0.2 * i, "end": 0.2 * i + 0.18, "lang": "ar"} for i, w in enumerate(["من", "فريق", "صغير"])]
            (rd / "public/data/words.json").write_text(json.dumps({"words": words}, ensure_ascii=False))
            shutil.copy(ROOT / "skills/brand-kit-manifest/templates/brand-kit.retro.example.json", rd / "public/brand/brand-kit.json")
            shutil.copy(ROOT / "shared/house-standards.json", rd / "public/brand/house-standards.json")
            r = subprocess.run(["node", "--experimental-strip-types", str(T / "export_overlays.ts"), str(rd), str(Path(t) / "out")], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            regions = json.loads((Path(t) / "out.text_regions.json").read_text(encoding="utf-8"))["regions"]
            caps = json.loads((Path(t) / "out.captions.json").read_text(encoding="utf-8"))
            self.assertEqual(len(regions), len(caps)); self.assertGreaterEqual(len(regions), 1)
            for g, c in zip(regions, caps):
                self.assertEqual(g["kind"], "caption"); self.assertEqual(g["box"], {"x": c["x"], "y": c["y"], "w": c["w"], "h": c["h"]})
                self.assertEqual((g["t0"], g["t1"]), (c["t0"], c["t1"])); self.assertEqual(g["axis_x"], round(c["x"] + c["w"] / 2))
                self.assertEqual(g["color_tol"], 40)
                ink = [tuple(v) for v in g["text_colors"]]
                self.assertIn((255, 255, 255), ink)                                   # the kit's text colour
                self.assertIn((250, 204, 21), ink)                                     # gold, the active word
                self.assertIn((249, 115, 22), ink)                                     # the hot emphasis colour
                self.assertIn((165, 165, 165), ink)                                   # white dimmed to 0.62 over the plate: the words not yet spoken
                self.assertEqual(len(ink), len(set(ink)))




# ------------------------------------------------------------------ round 12: caption contrast, caption alignment, face boxes
cc = _load("caption_contrast", ROOT / "skills/video-qa-gate/scripts/caption_contrast.py")
ta = _load("text_alignment", ROOT / "skills/video-qa-gate/scripts/text_alignment.py")


def _video(path, frame, n=30):
    from PIL import Image
    h, w, _ = frame.shape
    p = subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{w}x{h}", "-r", "30", "-i", "-", "-c:v", "ffv1", "-pix_fmt", "gbrp", str(path)],
                       input=frame.astype(np.uint8).tobytes() * n, capture_output=True)
    assert p.returncode == 0, p.stderr.decode()


@needs_tools
class CaptionContrastPlate(unittest.TestCase):
    """Orchestrator round 11: a dark opaque plate over a mid-tone B-roll shot measured 1.3 because the old measure took the plate for the text and the B-roll behind it for the plate."""
    BOX = {"id": "c1", "x": 20, "y": 120, "w": 360, "h": 70, "t0": 0.0, "t1": 1.0}

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(); cls.d = Path(cls.tmp.name)
        (cls.d / "caps.json").write_text(json.dumps([cls.BOX]))

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def measure(self, bg, plate, text, name):
        clean = np.zeros((200, 400, 3), np.uint8); clean[:] = bg
        final = clean.copy()
        if plate is not None:
            final[120:190, 20:380] = plate
        for x in (60, 170, 280):
            final[140:170, x:x + 80] = text          # three word blocks
        _video(self.d / (name + "_final.mkv"), final); _video(self.d / (name + "_clean.mkv"), clean)
        import contextlib, io
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = cc.main([str(self.d / (name + "_final.mkv")), str(self.d / "caps.json"), "--clean", str(self.d / (name + "_clean.mkv"))])
        return rc, json.loads(buf.getvalue())

    def test_white_on_near_black_plate_over_a_midtone_shot_passes_with_its_real_ratio(self):
        rc, out = self.measure((100, 110, 120), (17, 17, 17), (255, 255, 255), "a")
        self.assertEqual(rc, 0, out); self.assertGreater(out["min_ratio"], 12.0, out)     # about 18:1 in truth, not 1.3

    def test_grey_on_dark_plate_still_fails(self):
        rc, out = self.measure((100, 110, 120), (17, 17, 17), (70, 70, 70), "b")           # a real low-contrast caption is not rescued by its plate
        self.assertEqual(rc, 1, out); self.assertLess(out["min_ratio"], 3.0, out)

    def test_plate_less_captions_keep_the_old_measure(self):
        rc, out = self.measure((30, 30, 30), None, (255, 255, 255), "c")
        self.assertEqual(rc, 0, out)
        rc, out = self.measure((100, 110, 120), None, (112, 122, 132), "d")                 # text almost the colour of the shot: no plate to save it
        self.assertEqual(rc, 1, out)

    def test_plate_that_shrinks_to_its_text_is_still_a_plate(self):
        # the real caption plate hugs its words (about a quarter of the box), so the box-area share cannot be the test
        clean = np.zeros((200, 400, 3), np.uint8); clean[:] = (100, 110, 120); final = clean.copy()
        final[130:180, 150:250] = (17, 17, 17)
        for x in (160, 200):
            final[142:168, x:x + 30] = (255, 255, 255)
        _video(self.d / "s_final.mkv", final); _video(self.d / "s_clean.mkv", clean)
        import contextlib, io
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = cc.main([str(self.d / "s_final.mkv"), str(self.d / "caps.json"), "--clean", str(self.d / "s_clean.mkv")])
        self.assertEqual(rc, 0, buf.getvalue()); self.assertGreater(json.loads(buf.getvalue())["min_ratio"], 12.0)

    def test_two_colour_text_without_a_plate_is_not_mistaken_for_one(self):
        fin = np.zeros((200, 400, 3), np.uint8); fin[:] = (30, 30, 30); ref = fin.copy()
        for x in range(60, 300, 10):
            fin[140:170, x:x + 3] = (255, 255, 255)           # stroke-like text: thin stripes, about 30 % fill
        for x in range(310, 370, 10):
            fin[140:170, x:x + 3] = (250, 204, 21)            # a second colour (the active word)
        self.assertIsNone(cc.opaque_plate(fin.astype(np.float64), np.abs(fin.astype(int) - ref.astype(int)).max(axis=2) > 24))

    def test_plate_without_text_is_missing_not_a_pass(self):
        rc, out = self.measure((100, 110, 120), (17, 17, 17), (17, 17, 17), "e")
        self.assertEqual(rc, 1, out); self.assertTrue(out["missing_captions"], out)

    def test_thresholds_are_untouched(self):
        self.assertEqual(float(cc.house_standards.get("captions.min_contrast_ratio")), 3.0)


class CaptionInkAndWrap(unittest.TestCase):
    BOX = {"x": 0, "y": 1261, "w": 936, "h": 229}

    def _frame(self, line_words):
        """A 1080x1920 frame: dark plate with a lighter 4 px border, two or more lines of equal word blocks centred on x=468 (white, dimmed, gold)."""
        from PIL import Image
        im = np.zeros((1920, 1080, 3), np.uint8); im[:] = (40, 60, 70)
        b = self.BOX; im[b["y"]:b["y"] + b["h"], b["x"]:b["x"] + b["w"]] = (17, 17, 17)
        for sl in (np.s_[b["y"]:b["y"] + 4, :], np.s_[b["y"] + b["h"] - 4:b["y"] + b["h"], :]):
            im[sl][:, b["x"]:b["x"] + b["w"]] = (85, 90, 90)
        cols = [(255, 255, 255), (166, 166, 166), (255, 213, 79)]
        for li, n in enumerate(line_words):
            total = n * 120 + (n - 1) * 30; x0 = 468 - total // 2; y0 = 1290 + li * 90
            for k in range(n):
                im[y0:y0 + 40, x0 + k * 150:x0 + k * 150 + 120] = cols[k % 3]
        return im

    def _check(self, line_words, with_colors):
        from PIL import Image
        with tempfile.TemporaryDirectory() as t:
            p = Path(t) / "f.png"; Image.fromarray(self._frame(line_words)).save(p)
            reg = {"id": "cap", "kind": "caption", "box": dict(self.BOX), "align": "center", "axis_x": 468, "t0": 0, "t1": 1}
            if with_colors:
                reg.update({"text_colors": [[255, 255, 255], [166, 166, 166], [255, 213, 79]], "color_tol": 40})
            rep = ta.run({"regions": [reg]}, None, str(p), None, None)
        return {x["check"] for x in rep["results"] if not x["ok"]}

    def test_declared_ink_ignores_the_plate_border(self):
        self.assertEqual(self._check([3, 3], True), set())

    def test_without_declared_ink_the_border_is_read_as_text(self):
        self.assertTrue(self._check([3, 3], False), "the plate border must be read as ink when no text colours are declared (the old export)")

    def test_unbalanced_wrap_fails_and_balanced_wrap_passes(self):
        self.assertIn("line_balance", self._check([4, 2], True))
        self.assertEqual(self._check([3, 3], True), set())

    def test_caption_component_balances_lines_and_shares_the_dim_constant(self):
        src = (ROOT / "skills/remotion-vertical-short/templates/PhraseCaption.tsx").read_text(encoding="utf-8")
        self.assertIn('textWrap: "balance"', src)
        self.assertIn("CAPTION_DIM_OPACITY", src); self.assertNotIn("0.62", src)
        lay = (ROOT / "skills/remotion-vertical-short/templates/layout.ts").read_text(encoding="utf-8")
        self.assertIn("export const CAPTION_DIM_OPACITY = 0.62", lay)


class FaceBoxes(unittest.TestCase):
    """The silhouette-heuristic face box counts the background corner of a tilted head as a face dip; the tracked box does not."""
    fbx = _load("face_boxes", SK / "scripts/face_boxes.py")

    def test_inner_boxes_interpolate_smooth_and_scale(self):
        raw = [None, [100, 50, 80, 100], [102, 52, 80, 100], None, [104, 54, 80, 100]]
        b = self.fbx.inner_boxes(raw, 540, 960)
        self.assertEqual(len(b), 5)
        for fx, fy, fw, fh in b:
            self.assertTrue(0 <= fx <= 1 and 0 <= fy <= 1 and 0 < fw <= 1 and 0 < fh <= 1)
        self.assertAlmostEqual(b[1][2], 0.6 * 80 / 540, 3); self.assertAlmostEqual(b[1][3], 0.6 * 100 / 960, 3)
        self.assertIsNone(self.fbx.inner_boxes([None, None], 540, 960))

    def test_tilted_head_corner_reads_a_dip_with_the_heuristic_but_not_with_tracked_boxes(self):
        mf = _load("matte_flicker", SK / "scripts/matte_flicker.py")
        frames, lum = [], []
        for _ in range(8):
            a = np.zeros((960, 540), np.float32)
            a[150:960, 150:430] = 1.0                           # the person
            a[150:260, 330:430] = 0.0                           # background corner top right of a tilted head, inside the heuristic box
            frames.append(a); lum.append(np.full((960, 540), 90, np.float32))
        heur = mf.measure(iter(frames), iter(lum), None, {})
        face = [[0.35, 0.22, 0.2, 0.15]] * 8                    # tracked interior of the face: solid
        trk = mf.measure(iter(frames), iter(lum), face, {})
        self.assertLess(heur["face_alpha_min"], 0.98)
        self.assertGreaterEqual(trk["face_alpha_min"], 0.98)

    def test_cli_exits_2_when_no_face_is_found(self):
        if not TOOLS:
            self.skipTest("ffmpeg required")
        with tempfile.TemporaryDirectory() as t:
            v = Path(t) / "blank.mkv"; ff("-f", "lavfi", "-i", "color=c=gray:s=270x480:r=30:d=0.4", "-c:v", "ffv1", str(v))
            self.assertEqual(self.fbx.main([str(v), str(Path(t) / "o.json"), "--size", "270x480"]), 2)

    def test_render_short_derives_tracked_boxes(self):
        rs = (ROOT / "skills/remotion-vertical-short/scripts/render_short.sh").read_text(encoding="utf-8")
        self.assertIn("face_boxes.py", rs); self.assertIn("matte_face_boxes.json", rs); self.assertIn("MATTE_FACE_BOXES", rs)


if __name__ == "__main__":
    unittest.main()
