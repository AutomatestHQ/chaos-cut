"""video-matting-flicker-free: end-to-end test on a real 2 s clip of a Drive ORIGINAL (HollowKnig_024008_1.mp4, 12-13.99 s: 1080x1920 H.264, ~17 Mbps).
Fixtures (tests/fixtures/matting_dk): the 540x960 alpha of the production route (BiRefNet + ViTMatte-small + house EMA k=0.75, FFV1 gray), the 540x960 gray source (x264 crf 14) and the per-frame YuNet face boxes.
The test runs the gate CLI, the optional fog clean-up CLI and the rejected hair prior on that real data, and checks the house keys and the step-0 wording. numpy + ffmpeg, CPU, a few seconds.
Runs under unittest (CI) and pytest."""
import copy
import importlib.util
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SK = ROOT / "skills/video-matting-flicker-free"
FX = ROOT / "tests/fixtures/matting_dk"
HS = json.loads((ROOT / "shared/house-standards.json").read_text(encoding="utf-8"))


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod); return mod


TOOLS = shutil.which("ffmpeg") and shutil.which("ffprobe")
needs_tools = unittest.skipUnless(TOOLS or os.environ.get("REQUIRE_TOOLS") == "1", "ffmpeg required")   # the repo pattern: REQUIRE_TOOLS=1 (CI) fails instead of skipping


@needs_tools
class DriveClipEndToEnd(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mf = _load("matte_flicker", SK / "scripts/matte_flicker.py")
        cls.tmp = tempfile.TemporaryDirectory()   # not inside tests/fixtures: a killed run must not leave litter in the repo
        cls.out = Path(cls.tmp.name)
        cls.alpha, cls.src, cls.boxes = str(FX / "dkO_alpha_A0.mkv"), str(FX / "dkO_src540.mkv"), str(FX / "dkO_faceboxes.json")
        cls._base_result = None

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def _gate(self, alpha, name):
        js = self.out / f"{name}.json"
        rc = self.mf.main([alpha, self.src, "--face-boxes", self.boxes, "--json", str(js)])
        return rc, json.loads(js.read_text(encoding="utf-8"))

    def _base_gate(self):
        if type(self)._base_result is None:
            type(self)._base_result = self._gate(self.alpha, "base")
        rc, m = type(self)._base_result
        return rc, copy.deepcopy(m)

    def test_drive_original_route_passes_every_gate(self):
        rc, m = self._base_gate()
        self.assertEqual((rc, m["fails"]), (0, []), m)
        self.assertEqual(m["frames"], 60)
        self.assertLess(m["edge_flicker_mean"], 3.0); self.assertLess(m["edge_flicker_p95"], 6.0)
        self.assertEqual(m["fog_pct_max"], 0.0)
        self.assertGreater(m["face_alpha_min"], 0.98)

    def test_fog_cleanup_is_a_no_op_on_a_clean_original(self):
        out = self.out / "fog.mkv"
        ac = _load("alpha_cleanup", SK / "scripts/alpha_cleanup.py")
        self.assertEqual(ac.main([self.alpha, str(out), "--mode", "fog"]), 0)
        rc, m = self._gate(str(out), "fog")
        _, base = self._base_gate()
        self.assertEqual((rc, m["fails"]), (0, []), m)
        self.assertLess(abs(m["edge_flicker_mean"] - base["edge_flicker_mean"]), 0.5)

    def test_hair_prior_stays_rejected(self):
        out = self.out / "hair.mkv"
        ac = _load("alpha_cleanup", SK / "scripts/alpha_cleanup.py")
        self.assertEqual(ac.main([self.alpha, str(out), "--mode", "fog_hair", "--face-boxes", self.boxes]), 0)
        rc, m = self._gate(str(out), "hair")
        _, base = self._base_gate()
        self.assertEqual(rc, 1, m)
        self.assertIn("edge_flicker_mean", m["fails"])
        self.assertGreater(m["edge_flicker_mean"], 2.0 * base["edge_flicker_mean"])

    def test_mismatched_alpha_and_source_is_refused(self):
        short = self.out / "short.mkv"
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", self.alpha, "-frames:v", "30", "-c:v", "ffv1", "-pix_fmt", "gray", str(short)], check=True)
        self.assertEqual(self.mf.main([str(short), self.src]), 2)


class HouseKeysAndWording(unittest.TestCase):
    def test_matte_house_keys_exist_and_are_owned_by_the_matting_card(self):
        card = (ROOT / "cards/aspects/matting-cutout.md").read_text(encoding="utf-8")
        for k in ("source", "flicker", "fog_cleanup", "hair_prior"):
            self.assertIn(k, HS["matte"], k)
            self.assertIn("matte." + k, card.split("---")[1], k)
        self.assertEqual(HS["matte"]["hair_prior"]["status"], "rejected")
        self.assertEqual(HS["matte"]["source"]["min_px"], [1080, 1920])
        self.assertTrue((ROOT / HS["matte"]["flicker"]["gate_script"]).is_file())
        self.assertTrue((ROOT / HS["matte"]["fog_cleanup"]["script"]).is_file())

    def test_skill_and_card_say_originals_only_with_the_ingest_gate_as_step_zero(self):
        text = (SK / "SKILL.md").read_text(encoding="utf-8") + (ROOT / "cards/aspects/matting-cutout.md").read_text(encoding="utf-8")
        for needle in ("only on originals", "ChaosEngine/ingest-gate", "source-ingest", "Step 0", "hair prior", "optional"):
            self.assertIn(needle, text, needle)
        self.assertTrue((ROOT / "skills/source-ingest/SKILL.md").is_file())

    def test_licence_log_covers_every_model_the_skill_ran(self):
        log = (SK / "references/licence-log.md").read_text(encoding="utf-8")
        for m in ("BiRefNet", "ViTMatte", "BEN2", "SAM 2.1", "YuNet"):
            self.assertIn(m, log, m)
        used = "\n".join(l for l in log.split("Not used")[0].splitlines() if l.startswith("| ") and not l.startswith("| ffmpeg"))   # table rows only; ffmpeg is an external process (LGPL/GPL builds), not a model
        self.assertIsNone(re.search(r"(?<![A-Za-z])A?GPL", used), "a GPL or AGPL licence in the used table")   # any spelling, not one string


if __name__ == "__main__":
    unittest.main()
