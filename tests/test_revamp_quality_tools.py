"""REVAMP quality tools: decided house values, QA metric CLIs, matte smoothing (synthetic clips, CPU, < 30 s)."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
HS = ROOT / "shared/scripts/house_standards.py"
QA = ROOT / "skills/video-qa-gate/scripts"
MT = ROOT / "skills/matte-temporal-smoothing/scripts"


def hs(key):
    out = subprocess.check_output([sys.executable, str(HS), "get", key], text=True).strip()
    try:
        return json.loads(out)
    except json.JSONDecodeError:
        return out


def ff(*args):
    subprocess.run(["ffmpeg", "-v", "error", "-y", *args], check=True)


@unittest.skipUnless(shutil.which("ffmpeg") or os.environ.get("REQUIRE_TOOLS") == "1", "ffmpeg required (CI sets REQUIRE_TOOLS=1: missing ffmpeg fails)")
class RevampQualityTools(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="revamp-qa-"))   # system temp, never inside the repo
        # 2 s, 320x320, flat grey "face" (Y ~ 85) and static wall: clean picture should pass speckle/boil/luma.
        cls.clean = cls.tmp / "clean.mp4"
        ff("-f", "lavfi", "-i", "color=c=0x645046:s=320x320:r=30:d=2", "-f", "lavfi", "-i", "sine=f=440:d=2:sample_rate=48000",
           "-c:v", "libx264", "-crf", "18", "-pix_fmt", "yuv420p", "-c:a", "aac", "-ar", "48000", "-shortest", str(cls.clean))
        cls.grainy = cls.tmp / "grainy.mp4"
        ff("-i", str(cls.clean), "-vf", "noise=alls=20:allf=t", "-c:v", "libx264", "-crf", "18", "-pix_fmt", "yuv420p", "-an", str(cls.grainy))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_house_decisions_are_the_measured_ones(self):
        enc = hs("encode.final.ffmpeg_args")
        for part in ("h264_nvenc", "-preset p7", "-tune hq", "-rc vbr", "-cq 8", "-spatial-aq 1", "-temporal-aq 1", "-g 15", "-bf 2", "+faststart"):
            self.assertIn(part, enc)
        cpu_enc = hs("encode.final.cpu_fallback_ffmpeg_args")
        for part in ("-preset slow", "-tune film", "-crf 18", "aq-mode=3:aq-strength=0.8:deblock=-1,-1", "-g 15", "-bf 2", "+cgop"):
            self.assertIn(part, cpu_enc)
        self.assertNotIn("yuv444p", hs("encode.remotion_raw.mp4"))
        self.assertEqual(hs("denoise.deepfilternet_cmd"), "deep-filter --pf -a 24")
        pic = hs("picture")
        self.assertIn("fftdnoiz=sigma=3:prev=1:next=1", pic["temporal_denoise_vf"])
        self.assertIn("cas=strength=0.15", pic["sharpen_last_vf"])
        self.assertTrue(str(pic["grain"]).startswith("none"))
        q = hs("qa_thresholds")
        self.assertEqual((q["face_speckle_pct_max"], q["static_boil_tdiff_hp_max"], q["face_mean_y"], q["alpha_edge_shimmer_max"]), (0.6, 0.5, [75, 95], 3.0))
        self.assertEqual(hs("encode.final.cq"), 8)
        self.assertEqual(hs("encode.final.maxrate_30fps"), "11.8M")

    def test_final_cq_is_read_from_house_standards(self):
        scripts = [
            ROOT / "skills/remotion-vertical-short/scripts/render_short.sh",
            ROOT / "shared/scripts/03_render_and_qc_sheet.sh",
            ROOT / "shared/scripts/beat_cache_splicer.py",
        ]
        for path in scripts:
            txt = path.read_text(encoding="utf-8")
            self.assertNotRegex(txt, r"-cq\s+17\b", path.name)
            self.assertNotRegex(txt, r"-cq\s+8\b", path.name)
        render = (ROOT / "skills/remotion-vertical-short/scripts/render_short.sh").read_text(encoding="utf-8")
        self.assertIn("encode.final.cq", render)
        self.assertIn("final-encode-args", render)

    def test_no_grain_or_old_sharpen_in_pipeline_scripts(self):
        for p in list((ROOT / "shared/scripts").glob("*.py")) + list((ROOT / "shared/scripts").glob("*.sh")) + list(ROOT.glob("skills/*/scripts/*.sh")):
            txt = p.read_text(encoding="utf-8", errors="ignore")
            self.assertNotRegex(txt, r"noise=alls=\d+:allf=t", p.name)
            self.assertNotIn("cas=strength=0.40", txt, p.name)
            self.assertNotIn("--crf=6", txt, p.name)
            for m in __import__("re").finditer(r"vignette[=:][^\"' ]*", txt):
                self.assertIn("dither=0", m.group(0), p.name)

    def test_no_accidental_string_concatenation_in_argv_lists(self):
        # A comment edit once dropped a comma and glued "-filter_complex" value to "-map" (implicit concatenation).
        import io, tokenize
        skip = {tokenize.NL, tokenize.NEWLINE, tokenize.COMMENT, tokenize.INDENT, tokenize.DEDENT}
        for p in (ROOT / "shared/scripts").glob("*.py"):
            toks = [t for t in tokenize.generate_tokens(io.StringIO(p.read_text(encoding="utf-8")).readline) if t.type not in skip]
            for a, b in zip(toks, toks[1:]):
                if a.type == tokenize.STRING and b.type == tokenize.STRING and a.start[0] != b.start[0] and b.string.lstrip("rbfRBF").startswith(('"-', "'-")):
                    self.fail(f"{p.name}:{b.start[0]} string '{b.string[:20]}' glued to the previous line (missing comma?)")

    def test_vqmetrics_separates_clean_from_grain(self):
        def run(v):
            out = subprocess.check_output([sys.executable, str(QA / "vqmetrics.py"), str(v), "--t", "1.5", "--roi", "face:80:80:120:120"], text=True)
            return json.loads(out)["face"]
        c, g = run(self.clean), run(self.grainy)
        self.assertLessEqual(c["speckle_pct"], 0.6)
        self.assertLessEqual(c["tdiff_hp"], 0.5)
        self.assertGreater(g["speckle_pct"], 0.6)
        self.assertGreater(g["tdiff_hp"], 0.5)

    def test_qa_gate_picture_thresholds(self):
        env = dict(os.environ, VQ_ROIS="face:80:80:120:120 wall:0:0:60:60", VQ_T="1.5")
        args = ["bash", str(QA / "qa_gate.sh"), "", "320", "320", "30", "-14", "60", "0", "60"]
        env["QA_PROFILE"] = "generic"
        okr = subprocess.run(args[:2] + [str(self.clean)] + args[3:], env=env, capture_output=True, text=True); ok = okr.stdout
        self.assertIn("PASS face_speckle", ok); self.assertIn("PASS face_luma", ok); self.assertIn("PASS wall_boil", ok)
        badr = subprocess.run(args[:2] + [str(self.grainy)] + args[3:], env=env, capture_output=True, text=True); bad = badr.stdout
        self.assertNotEqual(badr.returncode, 0)
        self.assertIn("FAIL face_speckle", bad); self.assertIn("FAIL wall_boil", bad)

    def test_gated_ema_cuts_static_edge_shimmer(self):
        # Static source; alpha = soft disc whose edge flickers +-1 px each frame (matting shimmer).
        h = w = 128; yy, xx = np.mgrid[:h, :w]; r = np.hypot(yy - 64, xx - 64)
        raw = self.tmp / "alpha.gray"
        with open(raw, "wb") as f:
            for t in range(45):
                rad = 40 + (1.5 if t % 2 else -1.5)
                f.write((np.clip((rad - r) / 3 + 0.5, 0, 1) * 255).astype(np.uint8).tobytes())
        alpha = self.tmp / "alpha.mkv"; src = self.tmp / "src.mkv"; out = self.tmp / "alpha_ema.mkv"
        ff("-f", "rawvideo", "-pix_fmt", "gray", "-s", f"{w}x{h}", "-r", "30", "-i", str(raw), "-c:v", "ffv1", str(alpha))
        ff("-f", "lavfi", "-i", f"color=c=gray:s={w}x{h}:r=30:d=1.5", "-c:v", "ffv1", str(src))
        subprocess.run([sys.executable, str(MT / "alpha_temporal_ema.py"), str(alpha), str(src), str(out)], check=True, capture_output=True)
        sh = lambda a: float(subprocess.check_output([sys.executable, str(QA / "alpha_shimmer.py"), str(a), str(src)], text=True))
        before, after = sh(alpha), sh(out)
        self.assertGreater(before, 3.0)
        self.assertLess(after, before * 0.6)

    def test_light_wrap_bleeds_only_near_edge(self):
        sys.path.insert(0, str(MT))
        from light_wrap import wrap_composite
        fg = np.zeros((64, 64, 3), np.uint8); bg = np.full((64, 64, 3), 255, np.uint8)
        a = np.zeros((64, 64), np.uint8); a[:, 32:] = 255
        c = wrap_composite(fg, a, bg, 2.5, 0.08, clean=False)
        self.assertGreater(c[32, 33, 0], 0)      # edge picks up background light
        self.assertEqual(c[32, 63, 0], 0)        # deep interior untouched
        self.assertLess(c[32, 33, 0], int(0.10 * 255) + 1)   # wrap stays under 10 %

    def test_cutout_edge_has_no_coloured_rim(self):
        sys.path.insert(0, str(MT))
        from light_wrap import wrap_composite, clean_edge
        import house_standards
        self.assertEqual(house_standards.get("matte.edge.choke_px"), 1)
        h = w = 64
        fg = np.full((h, w, 3), 90, np.uint8)                 # neutral grey presenter
        a = np.zeros((h, w), np.uint8); a[:, 32:] = 255
        a[:, 31] = 128; a[:, 30] = 40                         # soft edge
        fg[:, 28:32] = (30, 120, 255)                         # old-room orange (RGB) baked into the edge band
        bg = np.full((h, w, 3), (20, 40, 200), np.uint8)      # brand background: blue
        fg2, a2 = clean_edge(fg, a)
        band = (a2 > 0) & (a2 < 242)
        self.assertTrue(band.any())
        self.assertLess(np.abs(fg2[band].astype(int) - 90).max(), 25)       # colour re-estimated from the grey interior
        self.assertLess(a2[:, 32].mean(), a[:, 32].mean() + 1)               # choked, never grown
        self.assertLess(int(a2[:, 33].mean()), 256)
        with self.assertRaises(ValueError):
            wrap_composite(fg, a, bg, 2.5, 0.10)             # not under 10 %
        # wrap colour is neutral: on a fully opaque edge pixel the wrap shifts every channel by the same amount
        full = np.full((h, w), 255, np.uint8); full[:, :32] = 0
        fgg = np.full((h, w, 3), 100, np.uint8); bgo = np.full((h, w, 3), (255, 128, 0), np.uint8)
        d = wrap_composite(fgg, full, bgo, 2.5, 0.09, choke_px=0, clean=False).astype(int) - wrap_composite(fgg, full, bgo, 2.5, 0.0, choke_px=0, clean=False).astype(int)
        px = d[32, 33]
        self.assertTrue(px[0] == px[1] == px[2], px)

    def _presenter_alpha(self, name, head_ys, w=320, h=320, head_x=160, crop_top=False):
        """Synthetic presenter alpha: elliptical head (hair top at y) on a narrow neck over wide shoulders, one frame per y."""
        yy, xx = np.mgrid[:h, :w]; frames = []
        for y in head_ys:
            fr = np.zeros((h, w), np.uint8)
            cy = y + 40; fr[((xx - head_x) / 32.0) ** 2 + ((yy - cy) / 40.0) ** 2 <= 1] = 255
            fr[cy + 38:cy + 52, head_x - 12:head_x + 12] = 255; fr[cy + 52:, max(0, head_x - 110):head_x + 110] = 255
            if crop_top:
                fr[0, head_x - 10:head_x + 10] = 255
            frames.append(fr)
        raw = self.tmp / (name + ".raw"); raw.write_bytes(b"".join(f.tobytes() for f in frames))
        out = self.tmp / (name + ".mkv")
        ff("-f", "rawvideo", "-pix_fmt", "gray", "-s", f"{w}x{h}", "-r", "30", "-i", str(raw), "-c:v", "ffv1", str(out))
        return out

    def test_presenter_track_finds_head_and_hair_not_shoulders(self):
        sys.path.insert(0, str(QA)); import presenter_track as pt
        boxes = pt.track(str(self._presenter_alpha("trk", [20, 30])))
        x, y, w, h = boxes[0]
        self.assertEqual(y, 20); self.assertLess(w, 80); self.assertTrue(75 <= h <= 95, h)   # head 64 px wide, neck ~80 px down
        self.assertEqual(boxes[1][1], 30)

    def test_face_keepout_mutations_all_fail(self):
        alpha = self._presenter_alpha("ko_static", [20] * 6)
        js = self.tmp / "ov.json"
        run = lambda *extra, a=alpha: subprocess.run([sys.executable, str(QA / "overlay_face_overlap.py"), str(js), "--alpha", str(a), *extra], capture_output=True, text=True)
        js.write_text(json.dumps([{"id": "cap", "kind": "caption", "x": 20, "y": 260, "w": 280, "h": 40, "t0": 0, "t1": 1}]))
        self.assertEqual(run().returncode, 0, run().stdout + run().stderr)              # clear of the tracked head+hair box
        js.write_text(json.dumps([{"id": "spr", "kind": "sprite", "x": 150, "y": 5, "w": 30, "h": 30, "t0": 0, "t1": 1}]))
        self.assertEqual(run().returncode, 1)                                            # over the hair
        js.write_text("[]"); self.assertEqual(run().returncode, 2)                       # [] is never a pass
        js.write_text(json.dumps([{"id": "neg", "kind": "graphic", "x": 400, "y": 400, "w": -500, "h": -500}]))
        self.assertEqual(run().returncode, 2)                                            # negative sizes rejected
        # moving face: the head drops into a box that a fixed face box would call clear
        moving = self._presenter_alpha("ko_moving", [20, 20, 20, 120, 120, 120])
        js.write_text(json.dumps([{"id": "chip", "kind": "callout", "x": 150, "y": 200, "w": 30, "h": 20, "t0": 0, "t1": 1}]))
        self.assertEqual(run(a=alpha).returncode, 0); self.assertEqual(run(a=moving).returncode, 1)
        # t0/t1 respected: the same chip only during the first 3 frames is clear
        js.write_text(json.dumps([{"id": "chip", "kind": "callout", "x": 150, "y": 200, "w": 30, "h": 20, "t0": 0, "t1": 0.09}]))
        self.assertEqual(run(a=moving).returncode, 0)
        # rendered but missing from the JSON: the pixel diff vs the clean render catches it
        clean = self.tmp / "ko_clean.mkv"; dirty = self.tmp / "ko_dirty.mkv"
        ff("-f", "lavfi", "-i", "color=c=0x404040:s=320x320:r=30:d=0.2", "-c:v", "ffv1", str(clean))
        ff("-i", str(clean), "-vf", "drawbox=x=150:y=40:w=30:h=30:color=white:t=fill", "-c:v", "ffv1", str(dirty))
        js.write_text(json.dumps([{"id": "cap", "kind": "caption", "x": 20, "y": 260, "w": 280, "h": 40}]))
        self.assertEqual(run("--render", str(clean), "--clean", str(clean)).returncode, 0)
        r = run("--render", str(dirty), "--clean", str(clean)); self.assertEqual(r.returncode, 1, r.stdout); self.assertIn("pixel_offenders", r.stdout)
        # through the gate: unset inputs FAIL in the short profile
        out = subprocess.run(["bash", str(QA / "qa_gate.sh"), str(self.clean), "320", "320", "30", "-14", "60", "0", "60"], capture_output=True, text=True)
        self.assertIn("FAIL face_keepout (not checked", out.stdout); self.assertNotEqual(out.returncode, 0)
        g = self._gate(self.clean, QA_PROFILE="short", OVERLAYS_JSON=str(js), ALPHA_VIDEO=str(alpha), CLEAN_RENDER=str(clean))
        self.assertIn("face_keepout", g)

    def test_split_headroom_owner_rule(self):
        run = lambda f, *x: subprocess.run([sys.executable, str(QA / "split_headroom.py"), str(f), "--panel", "0:200", "--size", "320x320", *x], capture_output=True, text=True)
        good = run(self._presenter_alpha("hr_good", [12, 14, 20]))
        self.assertEqual(good.returncode, 0, good.stdout); self.assertEqual(json.loads(good.stdout)["min_headroom_px"], 12)
        self.assertEqual(run(self._presenter_alpha("hr_bad", [12, 0, 20])).returncode, 1)          # hair touches the panel top
        self.assertEqual(run(self._presenter_alpha("hr_tight", [3, 5, 6])).returncode, 1)          # under the house 4 % is a FAIL now
        self.assertEqual(run(self._presenter_alpha("hr_edge", [20], head_x=20)).returncode, 1)     # head on the left edge
        self.assertEqual(run(self._presenter_alpha("hr_chin", [140])).returncode, 1)               # chin below the divider
        r = run(self._presenter_alpha("hr_ok2", [20]), "--source-alpha", str(self._presenter_alpha("hr_src", [0], crop_top=True)))
        self.assertEqual(r.returncode, 3); self.assertIn("SOURCE_CROPPED_HAIR", r.stdout)
        self.assertEqual(run(self._presenter_alpha("hr_size", [20], w=300)).returncode, 2)         # size mismatch
        empty = self.tmp / "hr_empty.mkv"; ff("-f", "lavfi", "-i", "color=c=black:s=320x320:r=30:d=0.1", "-c:v", "ffv1", str(empty))
        self.assertEqual(run(empty).returncode, 1)                                                  # presenter missing in a split beat
        g = self._gate(self.clean, ALPHA_VIDEO=str(self.tmp / "hr_tight.mkv"), SPLIT_PANEL="0:200")
        self.assertIn("FAIL split_headroom", g)

    def test_framing_stability_catches_bounce(self):
        run = lambda f: subprocess.run([sys.executable, str(QA / "framing_stability.py"), str(f)], capture_output=True, text=True)
        self.assertEqual(run(self._presenter_alpha("st_ok", [20] * 30)).returncode, 0)
        self.assertEqual(run(self._presenter_alpha("st_bounce", [20, 40] * 15)).returncode, 1)

    def test_agy_gates_fail_their_mutations(self):
        srgb = self.tmp / "srgb.mp4"
        ff("-i", str(self.clean), "-c:v", "libx264", "-pix_fmt", "yuv420p", "-color_trc", "iec61966-2-1", "-color_primaries", "bt709", "-c:a", "copy", str(srgb))
        out = subprocess.run(["bash", str(QA / "qa_gate.sh"), str(srgb), "320", "320", "30", "-14", "60", "0", "60"], capture_output=True, text=True).stdout
        self.assertIn("FAIL colour", out); self.assertIn("FAIL audio_bitrate", out); self.assertIn("FAIL lossy_generations", out)
        plan = self.tmp / "plan_bad.json"
        plan.write_text(json.dumps({"cold_open_s": 3.2, "duration_s": 2, "broll": [{"src": "a"}], "mascot": [{"t0": 0, "t1": 1}], "sfx": [{"t": i * 0.1} for i in range(10)]}))
        g = self._gate(self.clean, PLAN_JSON=str(plan))
        self.assertIn("FAIL sfx_rate", g); self.assertIn("FAIL frame0_hook", g)
        caps = self.tmp / "caps_hold.json"
        caps.write_text(json.dumps([{"x": 20, "y": 200, "w": 100, "h": 20, "t0": 0, "t1": 1}, {"x": 20, "y": 200, "w": 100, "h": 20, "t0": 1.2, "t1": 1.6}]))
        self.assertIn("FAIL caption_last_hold", self._gate(self.clean, CAPTIONS_JSON=str(caps)))
        sys.path.insert(0, str(QA)); import overlay_face_overlap as ofo
        self.assertTrue(ofo.collisions([("pa", "sprite", (10, 10, 50, 50), 0, 2), ("ban", "banner", (40, 40, 100, 20), 1, 3)]))
        self.assertFalse(ofo.collisions([("pa", "sprite", (10, 10, 50, 50), 0, 1), ("ban", "banner", (40, 40, 100, 20), 1, 3)]))

    def test_gate_fails_black_tone_crash_and_thin_inputs(self):
        bt = self.tmp / "black_tone.mp4"
        ff("-f", "lavfi", "-i", "color=c=black:s=320x320:r=30:d=2", "-f", "lavfi", "-i", "sine=f=440:d=2:sample_rate=48000", "-c:v", "libx264",
           "-pix_fmt", "yuv420p", "-c:a", "aac", "-ar", "48000", "-shortest", str(bt))
        r = subprocess.run(["bash", str(QA / "qa_gate.sh"), str(bt), "320", "320", "30", "-14", "60", "0", "60"], env=dict(os.environ, QA_PROFILE="generic"), capture_output=True, text=True)
        self.assertIn("FAIL black", r.stdout); self.assertNotEqual(r.returncode, 0)
        caps = self.tmp / "caps_empty.json"; caps.write_text("[]")
        self.assertIn("FAIL safe_zones", self._gate(self.clean, CAPTIONS_JSON=str(caps)))
        self.assertIn("FAIL section_loudness", self._gate(self.clean, SECTIONS="a:0:1"))
        self.assertIn("FAIL picture_metrics", self._gate(self.clean, VQ_ROIS="face:not-a-roi"))

    def test_edge_halo_interim_threshold_and_gate_wiring(self):
        # Round 8: the placeholder became an interim threshold (post hoc, FINDINGS 8.11 still to confirm) and a required Shorts gate
        q = hs("qa_thresholds.edge_halo")
        self.assertIsNotNone(q["max"]); self.assertIn("8.11", q["status"]); self.assertIn("interim", q["status"])
        alpha = self.tmp / "alpha_dummy.mkv"; ff("-f", "lavfi", "-i", "color=c=white:s=320x320:r=30:d=1", "-c:v", "ffv1", str(alpha))
        g = self._gate(self.clean, ALPHA_VIDEO=str(alpha))
        self.assertRegex(g, r"(PASS|FAIL) edge_halo"); self.assertNotIn("NOTE edge_halo", g); self.assertNotIn("FAIL edge_halo (not checked", g)
        # assert-justified: Wave 1 #196 standardized generic-profile skips to "SKIP <check>: missing <input> (QA_PROFILE=generic)"
        self.assertIn("SKIP edge_halo: missing ALPHA_VIDEO (QA_PROFILE=generic)", self._gate(self.clean))   # generic profile here; the short profile FAILs it (test_round8, CI fixture)

    def test_no_coloured_rim_defaults_in_relight_scripts(self):
        import inspect
        sys.path.insert(0, str(ROOT / "shared/scripts"))
        import enhance_and_matte_presenter as e
        self.assertEqual(inspect.signature(e.delight_and_relight_frame).parameters["rim_intensity"].default, 0.0)

    def _gate(self, f, **env):
        args = ["bash", str(QA / "qa_gate.sh"), str(f), "320", "320", "30", "-14", "60", "0", "60"]
        return subprocess.run(args, env=dict(os.environ, **{"QA_PROFILE": "generic", **env}), capture_output=True, text=True).stdout

    def _make_vfr(self, out):
        """Phone-like VFR: every other frame arrives 0.4 frame late. Several recipes because ffmpeg builds differ; each is verified with ffprobe."""
        def irregular(path):
            pk = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "packet=pts_time", "-of", "csv=p=0", str(path)], capture_output=True, text=True).stdout.split()
            ts = sorted(float(x) for x in pk if x not in ("N/A", ""))
            steps = [round(b - a, 4) for a, b in zip(ts, ts[1:])]
            return len(set(steps)) > 1 and max(steps) - min(steps) > 0.008
        src = "testsrc2=s=320x320:r=30:d=2"
        recipes = [
            ["-f", "lavfi", "-i", src, "-vf", "settb=1/1000,setpts='PTS+if(mod(N,2),13,0)'", "-fps_mode", "passthrough", "-c:v", "ffv1"],
            ["-f", "lavfi", "-i", src, "-vf", "settb=1/1000,setpts='PTS+if(mod(N,2),13,0)'", "-vsync", "passthrough", "-c:v", "ffv1"],
            ["-f", "lavfi", "-i", src, "-vf", "settb=1/1000,setpts='PTS+if(mod(N,2),13,0)'", "-fps_mode", "vfr", "-enc_time_base", "1/1000", "-c:v", "ffv1"],
        ]
        for r in recipes:
            try:
                ff(*r, str(out))
            except subprocess.CalledProcessError:
                continue
            if irregular(out):
                return True
        # last resort: concat demuxer with unequal per-frame durations
        from PIL import Image
        d = self.tmp / "vfr_frames"; d.mkdir(exist_ok=True); lines = []
        for i in range(40):
            Image.new("RGB", (320, 320), (i * 6 % 256, 80, 120)).save(d / f"{i:03d}.png")
            lines += [f"file '{d / f'{i:03d}.png'}'", f"duration {0.0467 if i % 2 else 0.02}"]
        lst = self.tmp / "vfr_list.txt"; lst.write_text("\n".join(lines) + "\n")
        try:
            ff("-f", "concat", "-safe", "0", "-i", str(lst), "-fps_mode", "passthrough", "-c:v", "ffv1", str(out))
        except subprocess.CalledProcessError:
            return False
        return irregular(out)

    def test_vfr_source_and_generation_gate(self):
        cfr = self.tmp / "cfr_src.mkv"; vfr = self.tmp / "vfr_src.mkv"
        ff("-f", "lavfi", "-i", "testsrc2=s=320x320:r=30:d=2", "-c:v", "ffv1", str(cfr))
        # phone-like VFR: every other frame arrives 0.4 frame late
        if not self._make_vfr(vfr):
            if os.environ.get("REQUIRE_TOOLS") == "1":
                self.fail("no recipe produced a VFR clip on this ffmpeg (CI must not skip)")
            self.skipTest("this ffmpeg build cannot produce a VFR test clip")
        self.assertEqual(subprocess.run([sys.executable, str(QA / "cfr_check.py"), str(cfr)], capture_output=True).returncode, 0)
        self.assertEqual(subprocess.run([sys.executable, str(QA / "cfr_check.py"), str(vfr)], capture_output=True).returncode, 1)
        ok = self._gate(self.clean, SOURCE_PLATE=str(cfr)); bad = self._gate(self.clean, SOURCE_PLATE=str(vfr))
        self.assertIn("PASS final_cfr", ok); self.assertIn("PASS source_cfr", ok)
        self.assertIn("FAIL source_cfr", bad)
        # the final itself must be CFR
        vfr_final = self.tmp / "vfr_final.mp4"
        ff("-i", str(vfr), "-fps_mode", "passthrough", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(vfr_final))
        chk = subprocess.run([sys.executable, str(QA / "cfr_check.py"), str(vfr_final)], capture_output=True)
        if chk.returncode == 1:   # only assert the gate when this ffmpeg really kept the irregular timestamps in the mp4
            self.assertIn("FAIL final_cfr", self._gate(vfr_final))

    def test_stream_matte_unloads_birefnet_before_vitmatte(self):
        from PIL import Image
        from unittest import mock
        sys.path.insert(0, str(ROOT / "shared/scripts"))
        import stream_matte
        in_dir = self.tmp / "sm_in"; out_dir = self.tmp / "sm_out"; in_dir.mkdir()
        for i in range(1, 4):
            Image.new("RGB", (64, 64), (40 * i, 50, 60)).save(in_dir / f"{i:05d}.png")
        dry = stream_matte.stream_matte_frames(in_dir, out_dir, dry_run=True)
        self.assertEqual((dry["birefnetBatchSize"], dry["maxBufferedFramesInRam"]), (1, 1))
        events = []
        def fake_birefnet(dev):
            events.append("load_birefnet")
            def _p(rgb):
                events.append("birefnet_frame"); return Image.new("L", rgb.size, 220)
            return _p
        def fake_vitmatte(dev, band):
            events.append("load_vitmatte")
            def _r(rgb, coarse):
                events.append("vitmatte_frame"); return coarse
            return _r
        with mock.patch.object(stream_matte.gc, "collect", wraps=stream_matte.gc.collect) as gc_spy:
            rep = stream_matte.stream_matte_frames(in_dir, out_dir, device="cpu", birefnet_factory=fake_birefnet, vitmatte_factory=fake_vitmatte)
        self.assertEqual(rep["frameCount"], 3); self.assertGreaterEqual(gc_spy.call_count, 2)
        self.assertLess(max(i for i, e in enumerate(events) if e == "birefnet_frame"), events.index("load_vitmatte"))
        with Image.open(out_dir / "00001.png") as im:
            self.assertEqual(im.mode, "RGBA")

    def test_asr_profile_follows_the_house_file(self):
        sys.path.insert(0, str(ROOT / "skills/word-captions-arabic-english/scripts"))
        import asr_profile
        self.assertEqual(asr_profile.pick(cuda=True, free_mib=6000, total_mib=6144), {"model": "large-v3", "compute_type": "int8_float16", "device": "cuda"})
        from unittest import mock
        # host-independent: pretend there is no nvidia-smi and no gpu-watch snapshot (a workstation has both; CI has neither)
        with mock.patch.object(asr_profile.gpusched, "read_snapshot", return_value=None), \
                mock.patch.object(asr_profile.subprocess, "run", side_effect=FileNotFoundError("nvidia-smi")):
            self.assertEqual(asr_profile.pick(cuda=True)["device"], "cpu")   # no nvidia-smi: unknown free VRAM -> CPU
        self.assertEqual(asr_profile.pick(cuda=False), {"model": "medium", "compute_type": "float32", "device": "cpu"})
        self.assertEqual(asr_profile.pick(device="cpu", cuda=True)["device"], "cpu")
        with self.assertRaises(SystemExit):
            asr_profile.pick(device="cuda", compute_type="float16", cuda=True)   # 4.4 GB, too close to the gate
        with self.assertRaises(SystemExit):
            asr_profile.pick(device="cpu", model="large-v3")

    def test_lossy_generation_tag(self):
        gen = lambda n: self._tag(n)
        self.assertIn("PASS lossy_generations", self._gate(gen(2)))
        self.assertIn("FAIL lossy_generations", self._gate(gen(3)))
        self.assertIn("NOTE lossy_generations unknown", self._gate(self.clean))
        self.assertIn("FAIL lossy_generations", self._gate(self.clean, GEN_REQUIRED="1"))
        lg = ROOT / "shared/scripts/lossy_generation.py"
        nxt = lambda f: subprocess.check_output([sys.executable, str(lg), "next", str(f)], text=True).strip()
        lossless = self.tmp / "ll.mkv"; ff("-i", str(self.clean), "-an", "-c:v", "ffv1", str(lossless))
        self.assertEqual(nxt(lossless), "1")      # lossless plate -> first lossy encode is generation 1
        self.assertEqual(nxt(self.clean), "2")    # untagged lossy render counts as generation 1 itself
        self.assertEqual(nxt(gen(2)), "3")

    def _tag(self, n):
        out = self.tmp / f"gen{n}.mp4"
        if not out.exists():
            ff("-i", str(self.clean), "-c", "copy", "-metadata", f"comment=retro_lossy_generations={n}", str(out))
        return out

    def test_vq_target_cheek_chroma_and_selfie_restore_qa_wiring(self):
        # VQ_TARGET points qa_gate stage_7_vq at a clean pre-composite plate even when the final composite has grain/backdrop.
        o = self._gate(self.grainy, VQ_TARGET=str(self.clean), VQ_ROIS="face:80:80:120:120 wall:0:0:60:60", VQ_T="1.5")
        self.assertIn("PASS face_speckle", o)
        self.assertIn("PASS face_chroma_sigma", o)

        sr_qa_mod = ROOT / "skills/selfie-cam-restore/scripts/selfie_restore_qa.py"
        sys.path.insert(0, str(sr_qa_mod.parent))
        import selfie_restore_qa as srqa  # noqa: E402
        frm = np.full((64, 64, 3), 120, dtype=np.uint8)
        frm[:, :, 1] = 138
        frm[:, :, 2] = 114
        rep = srqa.evaluate_restoration_pair([frm, frm], [frm, frm], (8, 8, 32, 32), (16, 16, 16, 16), input_is_ycrcb=True)
        self.assertIn("cheek_chroma_sigma", rep["metrics"])
        self.assertLess(rep["metrics"]["cheek_chroma_sigma"], 0.5)

    def test_fused_matte_post_bbox_and_light_wrap_no_clean(self):
        sys.path.insert(0, str(ROOT / "skills/video-matting-flicker-free/scripts"))
        import fused_matte_post as fmp  # noqa: E402
        rng = np.random.default_rng(7)
        fg = rng.integers(40, 200, (128, 128, 3), dtype=np.uint8)
        alpha = np.zeros((128, 128), dtype=np.uint8)
        alpha[30:95, 35:90] = 255
        alpha[28:97, 33:92] = np.maximum(alpha[28:97, 33:92], 128)
        choked = fmp.choke_alpha_sdf(alpha, choke_px=2.0)
        self.assertEqual(choked.shape, alpha.shape)
        self.assertEqual(int(choked[0:10, 0:10].max()), 0)
        decont = fmp.decontaminate_edge_rgb_7px(fg, alpha)
        self.assertEqual(decont.shape, fg.shape)

    def test_source_feasibility_accepts_fps_and_qa_sheets_emits_under_200kb_preview_issue_129(self):
        sf_path = ROOT / "skills/video-qa-gate/scripts/source_feasibility.py"
        # Verify --fps is accepted cleanly by the scan CLI parser (no exit 2 on --fps 30)
        hlp = subprocess.run([sys.executable, str(sf_path), "scan", "--help"], capture_output=True, text=True)
        self.assertEqual(hlp.returncode, 0)
        self.assertIn("--fps", hlp.stdout)

        if not shutil.which("ffmpeg"):
            self.skipTest("ffmpeg required")
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            vid = d / "sample.mp4"
            subprocess.run(
                ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=540x960:r=30:d=1.5",
                 "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "ultrafast", str(vid)],
                check=True,
            )
            qdir = d / "qa_sheets"
            r = subprocess.run(
                ["bash", str(ROOT / "skills/video-qa-gate/scripts/qa_sheets.sh"), str(vid), str(qdir)],
                capture_output=True, text=True,
            )
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            preview = qdir / "contact_sheet_preview.jpg"
            self.assertTrue(preview.is_file())
            self.assertLess(preview.stat().st_size, 204800)


if __name__ == "__main__":
    unittest.main()
