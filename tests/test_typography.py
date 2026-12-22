"""Typography per brand kit (owner the owner 2026-12-12): matched Arabic+Latin font pair, licences, palette contrast,
rendered font pairing, script mixing, tofu, fallback, direction and mixed-line alignment. CPU only."""
import copy
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
KITDIR = ROOT / "skills/brand-kit-manifest"
VALID = KITDIR / "scripts/brand_typography_check.py"
CTC = ROOT / "skills/video-qa-gate/scripts/caption_typography_check.py"
TA = ROOT / "skills/video-qa-gate/scripts/text_alignment.py"
FX = ROOT / "tests/fixtures/typography"
OMG = KITDIR / "templates/brand-kit.retro.example.json"
AUTO = KITDIR / "templates/brand-kit.automatest.example.json"


def run(*a):
    return subprocess.run([sys.executable, *map(str, a)], capture_output=True, text=True)


class KitValidator(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp(prefix="typo-"))
        self.addCleanup(shutil.rmtree, self.d, ignore_errors=True)

    def kit(self, src, edit):
        k = json.loads(src.read_text(encoding="utf-8"))
        edit(k)
        p = self.d / "kit.json"
        p.write_text(json.dumps(k, ensure_ascii=False), encoding="utf-8")
        return run(VALID, p)

    def test_omg_and_automatest_kits_pass(self):
        for k in (OMG, AUTO):
            r = run(VALID, k)
            self.assertEqual(r.returncode, 0, r.stdout)

    def test_border_emphasis_info_collision_case_insensitive(self):
        def collide(k):
            k["colors"]["line"] = "#0d9488"
            k["colors"]["emphasis"]["info"] = "#0D9488"
        r = self.kit(OMG, collide)
        self.assertEqual(r.returncode, 1, r.stdout)
        fail_lines = [ln for ln in r.stdout.splitlines() if ln.startswith("FAIL")]
        self.assertTrue(fail_lines, r.stdout)
        for ln in fail_lines:
            body = ln[len("FAIL"):].strip()
            self.assertTrue(body and not body.endswith(":"), f"empty FAIL line: {ln!r}")
        joined = "\n".join(fail_lines)
        self.assertIn("caption_border_collision", joined)
        self.assertIn("colors.line (#0D9488)", joined)
        self.assertIn("colors.emphasis.info (#0D9488)", joined)

    def test_missing_fields_fail(self):
        for key in ("arabic", "latin", "mono"):
            r = self.kit(OMG, lambda k, key=key: k["fonts"].pop(key))
            self.assertEqual(r.returncode, 1, key + r.stdout)
            self.assertIn(f"fonts.{key} missing", r.stdout)
        r = self.kit(OMG, lambda k: k.pop("palette"))
        self.assertEqual(r.returncode, 1); self.assertIn("palette missing", r.stdout)

    def test_placeholder_template_fails(self):
        r = run(VALID, KITDIR / "templates/brand-kit.example.json")
        self.assertEqual(r.returncode, 1)

    def test_unlicensed_font_fails(self):
        def edit(k):
            k["fonts"]["licences"][0]["licence"] = "proprietary-desktop"
        r = self.kit(OMG, edit)
        self.assertEqual(r.returncode, 1); self.assertIn("not a free-commercial licence", r.stdout)

    def test_unrecorded_licence_fails(self):
        r = self.kit(AUTO, lambda k: k["fonts"].__setitem__("licences", []))
        self.assertEqual(r.returncode, 1); self.assertIn("no fonts.licences entry", r.stdout)

    def test_latin_font_as_arabic_fails(self):
        def edit(k):
            k["fonts"]["arabic"] = "Pixelify Sans"
            k["fonts"]["override_note"] = "test"
        r = self.kit(OMG, edit)
        self.assertEqual(r.returncode, 1); self.assertIn("does not shape joined Arabic", r.stdout)

    def test_low_contrast_palette_fails_unless_outlined(self):
        r = self.kit(OMG, lambda k: k["palette"].__setitem__("highlight", "#2A2A2A"))
        self.assertEqual(r.returncode, 1); self.assertIn("contrast", r.stdout)
        def outlined(k):
            k["palette"]["highlight"] = "#2A2A2A"; k["palette"]["plate"] = "#FFFFFF"; k["palette"]["outline"] = "#FFFFFF"
            k["palette"]["text"] = "#111111"; k["palette"]["card"] = "#111111"
        r = self.kit(OMG, outlined)
        self.assertEqual(r.returncode, 0, r.stdout)

    def test_omg_per_video_game_palette_needs_game_and_fallback(self):
        def ok(k):
            k["palette"].update(source="per-video-game", game="Half-Life", fallback="brand", highlight="#FF9F1C")
        self.assertEqual(self.kit(OMG, ok).returncode, 0)
        def nogame(k):
            k["palette"].update(source="per-video-game", game=None)
        r = self.kit(OMG, nogame); self.assertEqual(r.returncode, 1); self.assertIn("name the featured game", r.stdout)

    def test_wrong_brand_pair_fails(self):
        def edit(k):
            k["fonts"]["latin"] = "Pixelify Sans"
        r = self.kit(AUTO, edit)
        self.assertEqual(r.returncode, 1); self.assertIn("brand default", r.stdout)

    def test_bundled_fonts_verify(self):
        r = subprocess.run(["bash", str(KITDIR / "scripts/fetch_fonts.sh")], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


class RenderedCaptions(unittest.TestCase):
    def ctc(self, name):
        return run(CTC, FX / f"{name}.spec.json")

    def test_good_mixed_line_passes(self):
        r = self.ctc("good_mixed"); self.assertEqual(r.returncode, 0, r.stdout)

    def test_latin_run_in_arabic_font_fails_pairing_and_mixing(self):
        r = self.ctc("bad_latin_in_arabic_font"); self.assertEqual(r.returncode, 1)
        self.assertIn("FAIL bad_latin_in_arabic_font font_pairing [Half-Life 2]", r.stdout)
        self.assertIn("looks like the other script's font", r.stdout)

    def test_system_fallback_fails(self):
        r = self.ctc("bad_arabic_fallback"); self.assertEqual(r.returncode, 1)
        self.assertIn("system fallback", r.stdout)

    def test_tofu_fails(self):
        r = self.ctc("bad_tofu"); self.assertEqual(r.returncode, 1)
        self.assertIn("tofu", r.stdout)

    def test_reversed_rtl_order_fails_direction(self):
        r = self.ctc("bad_direction"); self.assertEqual(r.returncode, 1)
        self.assertIn("RTL order broken", r.stdout)

    def test_broken_arabic_joins_fail(self):
        r = self.ctc("bad_joins"); self.assertEqual(r.returncode, 1)
        self.assertIn("broken joins", r.stdout)


class MixedAlignment(unittest.TestCase):
    def ta(self, name):
        return run(TA, "check", FX / f"{name}.regions.json")

    def test_good_mixed_line_alignment_passes(self):
        r = self.ta("good_mixed"); self.assertEqual(r.returncode, 0, r.stdout)

    def test_latin_baseline_shift_fails(self):
        r = self.ta("bad_baseline"); self.assertEqual(r.returncode, 1); self.assertIn("mixed_baseline", r.stdout)

    def test_latin_too_small_fails_size_match(self):
        r = self.ta("bad_size"); self.assertEqual(r.returncode, 1); self.assertIn("mixed_size", r.stdout)


class RendererAndRegistry(unittest.TestCase):
    def test_caption_renderer_uses_pair(self):
        t = (ROOT / "skills/remotion-vertical-short/templates/PhraseCaption.tsx").read_text(encoding="utf-8")
        self.assertIn("LATIN_FONT", t); self.assertIn("latinSizeRatio", t); self.assertIn("isLatinWord", t)
        f = (ROOT / "skills/remotion-vertical-short/templates/fonts.ts").read_text(encoding="utf-8")
        self.assertNotIn("Noto Sans Arabic", f)

    def test_qa_items_are_discrete_and_registered(self):
        items = json.loads((ROOT / "skills/video-qa-gate/references/qa-items.sprite-typography.json").read_text(encoding="utf-8"))["items"]
        ids = [i["id"] for i in items]
        self.assertEqual(len(ids), len(set(ids)))
        for want in ("sprite.present_when_required", "sprite.motion_mode", "sprite.no_two_frame_alternation", "typography.kit_fonts_and_licences",
                     "typography.palette_contrast", "typography.font_pairing", "typography.mixed_line_alignment", "typography.no_script_mixing",
                     "typography.direction"):
            self.assertIn(want, ids)
        house = json.loads((ROOT / "shared/house-standards.json").read_text(encoding="utf-8"))
        for i in items:
            for k in ("id", "description", "severity", "house_keys", "manual"):
                self.assertIn(k, i, i["id"])
            self.assertTrue(i.get("command") or i["manual"], i["id"])
            for key in i["house_keys"]:
                node = house
                for part in key.split("."):
                    self.assertIn(part, node, f"{i['id']}: unknown house key {key}"); node = node[part]


if __name__ == "__main__":
    unittest.main()
