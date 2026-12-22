#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Ambient backgrounds for OMG, Automatest and school: scope split (anime characters never OMG), real motion only, OMG pixel profile,
presenter-composite zones, subtle motion, declared depth-of-field blur, and the render motion gate (60 fps real frames, warp detector,
edge smear). CPU only, tiny synthetic fixtures."""
from __future__ import annotations

import contextlib
import copy
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
SK = ROOT / "skills/ambient-background-package"
ASK = ROOT / "skills/anime-character-package"
sys.path.insert(0, str(SK / "scripts"))
sys.path.insert(0, str(ASK / "scripts"))
sys.path.insert(0, str(ROOT / "shared/scripts"))
import ambient_motion as am  # noqa: E402
import ambient_motion_qa as mq  # noqa: E402
import check_ambient_render as cr  # noqa: E402
import house_standards  # noqa: E402
import make_placeholder_ambient as mp  # noqa: E402
import make_placeholder_package as anime_mp  # noqa: E402
import preview_ambient_frames as pv  # noqa: E402
import validate_ambient_package as vp  # noqa: E402
import validate_anime_package as avp  # noqa: E402

W, H = 270, 480
PAL = ["#1E2022", "#2B2F30", "#3A3F40", "#1E4D5C", "#2D7B8E", "#FFFFFF", "#111111", "#FFD54F", "#FF6B00", "#E05252", "#26C6DA", "#65C438", "#EC407A", "#0B0E17", "#151B2B"]


def tmp():
    return tempfile.TemporaryDirectory(prefix="ambient-motion-test-")


def load(p):
    return json.loads((Path(p) / "ambient.json").read_text(encoding="utf-8"))


def save(p, m):
    (Path(p) / "ambient.json").write_text(json.dumps(m), encoding="utf-8")


def errs(p, **kw):
    return vp.validate(Path(p), allow_small=True, **kw)["errors"]


def _hex(h):
    h = h.lstrip("#")
    return [int(h[i:i + 2], 16) for i in (0, 2, 4)]


def _pixelize_png(path: Path, P: int, pal: np.ndarray):
    im = Image.open(path).convert("RGBA")
    w, h = im.size
    small = im.resize((max(1, round(w / P)), max(1, round(h / P))), Image.NEAREST if min(w, h) <= 2 * P else Image.BOX)
    a = np.asarray(small).astype(int)
    d = np.abs(a[..., :3][:, :, None, :] - pal[None, None, :, :]).sum(axis=3)
    out = np.dstack([pal[d.argmin(axis=2)], np.where(a[..., 3] >= 128, 255, 0)]).astype("uint8")
    Image.fromarray(out, "RGBA").resize((small.width * P, small.height * P), Image.NEAREST).save(path)
    return small.width * P, small.height * P


def make_pixel(dst: Path, P: int = 3) -> Path:
    """OMG pixel-profile fixture: placeholder art quantised to the OMG palette, hard alpha, aligned to the pixel grid."""
    mp.build(dst, W, H, 8.0, "retro")
    ms = 2 * P
    Image.new("RGBA", (ms, ms), (240, 230, 200, 255)).save(dst / "sprites/mote.png")
    m = load(dst)
    for e in m["elements"]:  # keep bottom motion out of the caption band
        if e["kind"] in ("sway", "water"):
            e["region"][1] = int(e["region"][1] - H * 0.07)
        if e["kind"] == "dust":
            e["region"][3] = int(e["region"][3] - H * 0.08)
        if e["kind"] == "birds":  # below the headroom band and the presenter's head
            e["region"][1] = int(H * 0.25)
            e["salience"] = "low"  # birds cross the whole width, so they are kept small and faint near a presenter
    pal = np.array([_hex(c) for c in PAL])
    for f in (dst / "plates").glob("*.png"):
        _pixelize_png(f, P, pal)
    for sp in m["sprites"]:
        w2, h2 = _pixelize_png(dst / sp["file"], P, pal)
        sp["cell_size"] = [w2 // int(sp.get("cells", 1)), h2]
    for sp in m["sprites"]:
        if sp["id"] == "mote":
            sp["cell_size"] = list(Image.open(dst / "sprites/mote.png").size)
    m["style_profile"] = "retro-pixel"
    m["pixel"] = {"pixel_size": P, "palette_source": "retro-brand", "palette": PAL, "stepped_fps": 12}
    (dst / "masks").mkdir(exist_ok=True)
    a = np.zeros((H, W), dtype=np.uint8)
    a[int(H * 0.62):, int(W * 0.30):int(W * 0.70)] = 255
    a[int(H * 0.50):int(H * 0.66), int(W * 0.40):int(W * 0.60)] = 255
    Image.fromarray(a, "L").save(dst / "masks/presenter.png")
    m["presenter_composite"] = {"silhouette_mask": "masks/presenter.png", "face_zone": [int(W * 0.40), int(H * 0.51), int(W * 0.20), int(H * 0.13)]}
    save(dst, m)
    return dst


def render(pkg: Path, n: int = 240) -> np.ndarray:
    m = am.load_manifest(pkg)
    tl = am.build_timeline(m)
    return pv.frames_array(pv.Preview(Path(pkg), m, tl), n)


def encode(frames: np.ndarray, out: Path, fps: int = 60) -> Path:
    n, h, w, _ = frames.shape
    p = subprocess.Popen(["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{w}x{h}", "-r", str(fps), "-i", "-",
                          "-c:v", "libx264", "-preset", "ultrafast", "-qp", "0", "-pix_fmt", "yuv444p", str(out)], stdin=subprocess.PIPE)
    failed = False
    try:
        assert p.stdin is not None
        p.stdin.write(np.ascontiguousarray(frames).tobytes())
    except BaseException:
        failed = True
        raise
    finally:
        if failed and p.poll() is None:
            with contextlib.suppress(ProcessLookupError):
                p.kill()
        close_err = None
        if p.stdin:
            try:
                p.stdin.close()
            except OSError as exc:
                close_err = exc
        rc = p.wait()
        if not failed:
            if close_err is not None:
                raise close_err
            if rc != 0:
                raise RuntimeError(f"ffmpeg encode failed (rc={rc}) for {out}")
    return out


def warp(frames: np.ndarray, amp: float) -> np.ndarray:
    import cv2
    n, h, w, _ = frames.shape
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    out = []
    for i, f in enumerate(frames):
        ph = 2 * np.pi * i / 120.0
        mx = xx + amp * np.sin(2 * np.pi * 3.0 * yy / h + ph)
        my = yy + amp * np.sin(2 * np.pi * 3.0 * xx / w + ph * 0.7)
        out.append(cv2.remap(f, mx, my, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT))
    return np.stack(out)


def kenburns(still: np.ndarray, n: int, zoom_total: float) -> np.ndarray:
    import cv2
    h, w = still.shape[:2]
    out = []
    for i in range(n):
        M = cv2.getRotationMatrix2D((w / 2, h / 2), 0, 1 + zoom_total * i / max(1, n - 1))
        out.append(cv2.warpAffine(still, M, (w, h), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT))
    return np.stack(out)


def gate(video: Path, pkg: Path):
    m = am.load_manifest(pkg)
    return cr.motion_gate(str(video), Path(pkg), m)


def errors_of(res):
    return [msg for lv, msg in res if lv == "error"]


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._t = tmp()
        cls.base = Path(cls._t.name)
        cls.painted = mp.build(cls.base / "painted", W, H, 8.0, "school")
        cls.pixel = make_pixel(cls.base / "pixel")

    @classmethod
    def tearDownClass(cls):
        cls._t.cleanup()

    def fresh(self, src, name):
        d = self.base / name
        shutil.copytree(src, d)
        return d


class TestScope(Base):
    def test_omg_ambient_package_is_accepted(self):
        r = vp.validate(self.pixel, allow_small=True, render_qa=True, strict=True)
        self.assertTrue(r["ok"], r["errors"])
        self.assertEqual(r["info"]["brand"], "retro")

    def test_omg_anime_character_package_is_rejected(self):
        d = anime_mp.build(self.base / "anime")
        self.assertTrue(avp.validate(d, allow_small=True, allow_fixture=True)["ok"])
        r = avp.validate(d, allow_small=True, allow_fixture=True, for_brand="retro")
        self.assertFalse(r["ok"])
        self.assertTrue(any("never used in retro" in e for e in r["errors"]), r["errors"])
        m = json.loads((d / "character.json").read_text(encoding="utf-8")) if (d / "character.json").is_file() else None
        if m is not None:
            m["scope"] = {"brand": "retro"}
            (d / "character.json").write_text(json.dumps(m), encoding="utf-8")
            r = avp.validate(d, allow_small=True, allow_fixture=True)
            self.assertTrue(any("never used in retro" in e for e in r["errors"]), r["errors"])
            m["scope"] = {"brand": "automatest"}
            (d / "character.json").write_text(json.dumps(m), encoding="utf-8")
            self.assertTrue(avp.validate(d, allow_small=True, allow_fixture=True, for_brand="automatest")["ok"])

    def test_house_scope_split(self):
        self.assertTrue(any("retro" in x for x in house_standards.get("ambient.scope.allowed")))
        self.assertIn("retro", house_standards.get("anime.scope.excluded"))


class TestRealMotionDeclarations(Base):
    def test_warp_or_distortion_declarations_are_rejected(self):
        for key, val in (("transform", "mesh_warp"), ("motion", {"source": "warp"}), ("effect", "liquify")):
            p = self.fresh(self.painted, "decl-" + key)
            m = load(p)
            m["elements"][0][key] = val
            save(p, m)
            self.assertTrue(errs(p), key)
        p = self.fresh(self.painted, "decl-plate")
        m = load(p)
        m["plates"][1]["motion"] = "warp"
        save(p, m)
        self.assertTrue(errs(p))

    def test_every_moving_element_declares_its_motion_source(self):
        p = self.fresh(self.painted, "decl-missing")
        m = load(p)
        del m["elements"][0]["motion"]
        save(p, m)
        self.assertTrue(errs(p))
        p = self.fresh(self.painted, "decl-bad-source")
        m = load(p)
        m["elements"][0]["motion"] = {"source": "interpolation"}
        save(p, m)
        self.assertTrue(errs(p))


class TestPixelProfile(Base):
    def test_pixel_timeline_moves_on_the_grid_without_rotation_or_fades(self):
        m = am.load_manifest(self.pixel)
        tl = am.build_timeline(m)
        P = m["pixel"]["pixel_size"]
        self.assertEqual(tl["style_profile"], "retro-pixel")
        for s in tl["sprites"]:
            self.assertTrue(all(abs(v / P - round(v / P)) < 1e-6 for v in s["x"]), s["id"])
            self.assertTrue(all(abs(v / P - round(v / P)) < 1e-6 for v in s["y"]), s["id"])
            self.assertEqual(set(s["rot"]), {0.0})
            self.assertTrue(set(s["op"]) <= {0.0, 1.0}, (s["id"], set(s["op"])))

    def test_pixel_profile_rejects_smooth_art_and_bad_pixel_size(self):
        p = self.fresh(self.painted, "pix-smooth")
        m = load(p)
        m["scope"]["brand"] = "retro"
        m["style_profile"] = "retro-pixel"
        m["pixel"] = {"pixel_size": 3, "palette_source": "retro-brand", "palette": PAL}
        save(p, m)
        self.assertTrue(errs(p), "smooth painted art must fail the pixel profile")
        p = self.fresh(self.pixel, "pix-size")
        m = load(p)
        m["pixel"]["pixel_size"] = 5
        save(p, m)
        self.assertTrue(any("pixel_size" in e for e in errs(p)))
        p = self.fresh(self.pixel, "pix-nopixel")
        m = load(p)
        del m["pixel"]
        save(p, m)
        self.assertTrue(errs(p))

    def test_pixel_profile_rejects_colours_outside_the_palette(self):
        p = self.fresh(self.pixel, "pix-colour")
        m = load(p)
        m["pixel"]["palette"] = PAL[:3]
        save(p, m)
        self.assertTrue(any("palette" in e for e in errs(p)))


class TestPresenterZones(Base):
    def add_presenter(self, p: Path):
        (p / "masks").mkdir(exist_ok=True)
        sil = Image.new("L", (W, H), 0)
        a = np.zeros((H, W), dtype=np.uint8)
        a[int(H * 0.62):, int(W * 0.30):int(W * 0.70)] = 255  # a centred presenter from the shoulders up
        a[int(H * 0.50):int(H * 0.66), int(W * 0.40):int(W * 0.60)] = 255  # head
        Image.fromarray(a, "L").save(p / "masks/presenter.png")
        m = load(p)
        m["presenter_composite"] = {"silhouette_mask": "masks/presenter.png", "face_zone": [int(W * 0.40), int(H * 0.51), int(W * 0.20), int(H * 0.13)]}
        save(p, m)
        return m

    def test_salient_motion_inside_the_presenter_zone_is_rejected(self):
        p = self.fresh(self.pixel, "pres-bad")
        m = self.add_presenter(p)
        fire = next(e for e in m["elements"] if e["kind"] == "flicker")
        fire["salience"] = "high"
        fire["region"] = [int(W * 0.42), int(H * 0.5), 30, 30]
        save(p, m)
        self.assertTrue(any("presenter" in e for e in errs(p)), errs(p))

    def test_salient_motion_outside_the_presenter_zone_passes(self):
        p = self.fresh(self.pixel, "pres-ok")
        m = self.add_presenter(p)
        save(p, m)
        self.assertFalse(any("presenter" in e for e in errs(p)), errs(p))

    def test_headroom_zone_comes_from_the_eye_line(self):
        sys.path.insert(0, str(SK / "scripts"))
        import ambient_rules as ar
        m = load(self.pixel)
        hz = ar.headroom_zone(m)
        eye = house_standards.get("framing.eye_line.target_frac")
        hair = house_standards.get("framing.headroom.hair_to_eye_frac_of_panel.value")
        self.assertAlmostEqual(hz[3], (eye - hair) * H, places=3)


class TestBlurAndSubtle(Base):
    def test_declared_blur_passes_and_over_cap_fails(self):
        cap = house_standards.get("ambient.dof_blur.radius_px_max_at_1080w") * W / 1080
        p = self.fresh(self.painted, "blur-ok")
        m = load(p)
        m["dof_blur"] = [{"id": "b1", "foreground": "presenter", "start_s": 1.0, "end_s": 3.0, "radius_px": cap * 0.9, "ramp_s": 0.5}]
        save(p, m)
        self.assertFalse(any("dof_blur" in e for e in errs(p)), errs(p))
        p = self.fresh(self.painted, "blur-cap")
        m["dof_blur"][0]["radius_px"] = cap * 1.5
        save(p, m)
        self.assertTrue(any("cap" in e for e in errs(p)), errs(p))
        p = self.fresh(self.painted, "blur-ramp")
        m["dof_blur"][0]["radius_px"] = cap * 0.5
        m["dof_blur"][0]["ramp_s"] = 0.0
        save(p, m)
        self.assertTrue(any("ramp" in e for e in errs(p)), errs(p))

    def test_blur_curve_is_eased_and_bounded(self):
        m = load(self.painted)
        m = copy.deepcopy(m)
        m["dof_blur"] = [{"id": "b1", "foreground": "text_card", "start_s": 2.0, "end_s": 4.0, "radius_px": 1.5, "ramp_s": 0.5}]
        c = np.asarray(am.blur_curve(m, am.loop_frames(m)))
        self.assertEqual(c[0], 0.0)
        self.assertAlmostEqual(c.max(), 1.5, places=2)
        self.assertLess(np.abs(np.diff(c)).max(), 0.2)

    def test_subtle_caps_reject_oversized_elements(self):
        p = self.fresh(self.painted, "subtle")
        m = load(p)
        big = house_standards.get("ambient.subtle.element_size_pct_of_width_max") / 100 * W * 1.5
        birds = next(e for e in m["elements"] if e["kind"] == "birds")
        birds["params"]["size_px"] = [big, big * 1.1]
        save(p, m)
        self.assertTrue(any("subtle" in e or "size" in e for e in errs(p)), errs(p))


@unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg needed")
class TestRenderMotionGate(Base):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.fr = render(cls.painted)
        cls.sprite = encode(cls.fr, cls.base / "sprite.mp4")
        cls.warped = encode(warp(cls.fr, 6.0), cls.base / "warp.mp4")
        cls.warp_small = encode(warp(cls.fr, 2.0), cls.base / "warp_small.mp4")
        cls.kb = encode(kenburns(cls.fr[0], len(cls.fr), 0.08), cls.base / "kb.mp4")
        cls.held = encode(cls.fr[(np.arange(len(cls.fr)) // 3) * 3], cls.base / "held.mp4")
        import cv2
        cls.blurred = encode(np.stack([cv2.GaussianBlur(f, (0, 0), 1.5) for f in cls.fr]), cls.base / "blur.mp4")
        cls.pfr = render(cls.pixel)
        cls.psprite = encode(cls.pfr, cls.base / "psprite.mp4")
        cls.pwarp = encode(warp(cls.pfr, 6.0), cls.base / "pwarp.mp4")

    def test_sprite_animation_passes_the_motion_gate(self):
        rep, res = gate(self.sprite, self.painted)
        self.assertEqual(errors_of(res), [])

    def test_warped_still_fails(self):
        for v in (self.warped, self.warp_small):
            rep, res = gate(v, self.painted)
            self.assertTrue(any("warp detector" in e for e in errors_of(res)), (v, res))

    def test_ken_burns_fails(self):
        rep, res = gate(self.kb, self.painted)
        self.assertTrue(any("warp detector" in e or "edge smear" in e for e in errors_of(res)), res)

    def test_held_frames_fail_the_real_60fps_check(self):
        rep, res = gate(self.held, self.painted)
        self.assertTrue(any("duplicated or held" in e for e in errors_of(res)), res)

    def test_undeclared_blur_fails_and_declared_blur_passes(self):
        rep, res = gate(self.blurred, self.painted)
        self.assertTrue(any("edge smear" in e for e in errors_of(res)), res)
        p = self.fresh(self.painted, "decl-blur")
        m = load(p)
        m["dof_blur"] = [{"id": "b1", "foreground": "presenter", "start_s": 0.0, "end_s": 8.0, "radius_px": 1.5, "ramp_s": 0.3}]
        save(p, m)
        rep, res = gate(self.blurred, p)
        self.assertFalse(any("edge smear" in e for e in errors_of(res)), res)

    def test_pixel_sprite_animation_passes_and_pixel_warp_fails(self):
        rep, res = gate(self.psprite, self.pixel)
        self.assertEqual(errors_of(res), [])
        rep, res = gate(self.pwarp, self.pixel)
        self.assertTrue(any("warp detector" in e for e in errors_of(res)), res)

    def test_cli_exit_codes(self):
        run = lambda v, p: subprocess.run([sys.executable, str(SK / "scripts/check_ambient_render.py"), str(v), "--package", str(p)], capture_output=True, text=True)
        self.assertEqual(run(self.warped, self.painted).returncode, 1)
        self.assertEqual(run(self.psprite, self.pixel).returncode, 0, run(self.psprite, self.pixel).stdout)


if __name__ == "__main__":
    unittest.main()
