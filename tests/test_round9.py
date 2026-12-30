"""Round 9: house literals leave the scripts (item 4), the drift scan covers scripts (item 2), VRAM units (O13), deps/README (O14)."""
from __future__ import annotations

import json
import re
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "shared/scripts"))
import house_standards  # noqa: E402
import test_cards as tc  # noqa: E402
from overlay_support import overlay_path  # private brand overlay fallback

SCRIPT_EXT = (".py", ".sh", ".ts", ".tsx", ".mjs", ".js")
# Extra spellings of house numbers that the doc patterns miss in code (defaults, loudnorm args, bare -14).
SCRIPT_EXTRA_PATTERNS = {
    "loudness.integrated_lufs": r"(?<![\w.])-14(\.0)?(?![\d.])",
    "loudness.true_peak_max_dbtp": r"(?<![\w.])-1\.5(?![\d])",
    "encode.final": r"crf[\"'\s]*[:=]?[\s\"']*18\b",
    "denoise.deepfilternet_atten_lim_db": r"atten\w*[\"'\s,:=]+24(\.0)?\b|\b24(\.0)?\b.{0,20}atten",
    "bgm.under_voice_lufs": r"(?<![\w.])-25(\.0)?(?![\d])(?=.*LUFS)|(?:LUFS|TARGET_LUFS).*(?<![\w.])-25(\.0)?(?![\d])",
    # Orchestrator round 9 P2: sample rate, AAC bitrate and the Remotion intermediate CRF were still literal in scripts
    "qa_thresholds.audio_sample_rate_hz": r"(?<![\d\w.])48000(?![\d])",
    "encode.final.audio": r"(?<![\w.])192k\b",
    "encode.remotion_raw.mp4": r"crf[= ]16\b",
    "cold_open.min_s": r"\b(?:(?:MAX|MIN)_)?COLD_OPEN(?:_HOOK|_MIN)*(?:_SECONDS|_SEC|_S)\s*(?::\s*(?:int|float|number|Final\[(?:int|float)\])\s*)?=\s*(?:float\(\s*3(?:\.0*)?\s*\)|3(?:\.0*)?(?![\d._eE]))",
}
# (path, key): legitimate literal, with the reason. Keep this list short and explained.
SCRIPT_ALLOWLIST: dict[tuple[str, str], str] = {}


def tracked_scripts() -> list[str]:
    out = subprocess.check_output(["git", "ls-files"], cwd=ROOT, text=True).split()
    return [f for f in out if f.endswith(SCRIPT_EXT) and not f.startswith("tests/") and (ROOT / f).is_file()]


def script_hits() -> list[tuple[str, str, int, str]]:
    pats = dict(tc.NUMBER_PATTERNS)
    for k, p in SCRIPT_EXTRA_PATTERNS.items():
        pats[k] = (pats[k] + "|" + p) if k in pats else p
    hits = []
    for f in tracked_scripts():
        lines = (ROOT / f).read_text(encoding="utf-8", errors="ignore").replace("\u2212", "-").splitlines()
        for key, pat in pats.items():
            if (f, key) in SCRIPT_ALLOWLIST:
                continue
            kept = tc.strip_keyed("\n".join(lines), key).splitlines()
            for l in kept:
                if re.search(pat, l, re.I):
                    hits.append((f, key, 0, l.strip()[:160]))
    return hits


class HouseLiteralsLeaveScripts(unittest.TestCase):
    def test_no_house_literals_in_scripts(self) -> None:
        hits = script_hits()
        self.assertEqual(hits, [], "house values written literally in scripts; read them from shared/house-standards.json:\n" + "\n".join(map(str, hits)))

    def test_scripts_read_the_house_keys(self) -> None:
        rd = lambda f: (ROOT / f).read_text(encoding="utf-8")
        for f in ("shared/scripts/build_continuous_audio_bus.py", "shared/scripts/podcast_voice_isolator.py", "shared/scripts/video_producer_ctl.py",
                  "skills/anime-portrait-talking-rig/scripts/master_audio.sh", "skills/loudness-mastering/scripts/loudnorm_master.sh",
                  "skills/voice-cleanup-loudness/scripts/voice_chain.sh"):
            self.assertIn("loudness.integrated_lufs", rd(f), f)
        for f in ("skills/bgm-vocal-pocket-mix/scripts/bgm_vocal_pocket.sh", "shared/scripts/video_producer_ctl.py"):
            self.assertIn("bgm.under_voice_lufs", rd(f), f)
        for f in ("shared/scripts/03_render_and_qc_sheet.sh", "skills/broll-fair-use-sourcing/scripts/cut_broll.sh", "shared/scripts/trim_clean_broll_no_logos.py",
                  "skills/video-qa-gate/scripts/enc_test.sh"):
            self.assertIn("encode.final", rd(f), f)
        for f in ("shared/scripts/digital_twin_runner.py", "skills/voice-cleanup-loudness/scripts/dfn_denoise.py"):
            self.assertIn("denoise.deepfilternet_atten_lim_db", rd(f), f)
        self.assertIn("picture.sharpen_last_vf", rd("shared/scripts/enhance_and_matte_presenter.py"))
        self.assertIn("cold_open.house_s", rd("skills/short-cold-open/templates/ColdOpen.tsx"))
        self.assertIn("cold_open.min_s", rd("shared/scripts/seg_studio_comprehension_and_reach_gate.py"))

    def test_cold_open_min_s_pattern_catches_constant_assignment(self) -> None:
        rx = re.compile(SCRIPT_EXTRA_PATTERNS["cold_open.min_s"], re.I)
        for bad in (
            "MAX_COLD_OPEN_HOOK_SECONDS = 3.0",
            "COLD_OPEN_MIN_S: int = 3",
            "COLD_OPEN_MIN_S: Final[float] = 3.0",
            "const COLD_OPEN_MIN_S: number = 3;",
            "MIN_COLD_OPEN_SECONDS = 3.0",
            "COLD_OPEN_HOOK_MIN_S = 3.0",
            "COLD_OPEN_MIN_S = 3.",
            "COLD_OPEN_MIN_S = float(3)",
        ):
            self.assertRegex(bad, rx, bad)
        for ok in (
            'MAX_COLD_OPEN_HOOK_SECONDS = float(house_standards.get("cold_open.min_s"))',
            "cold_open_end_s: float = 3.2",
            "cold_open_sec: float = 3.10",
            "MAX_COLD_OPEN_HOOK_SECONDS = 3e2",
            "COLD_OPEN_MIN_S = 3.0e1",
            "COLD_OPEN_MIN_S = 3_000",
            "COLD_OPEN_MIN_S = 3.0_5",
        ):
            self.assertNotRegex(ok, rx, ok)

    def test_podcast_chain_keeps_its_own_dfn_limit(self) -> None:
        src = (ROOT / "shared/scripts/podcast_voice_isolator.py").read_text(encoding="utf-8")
        self.assertIn("podcast_atten_lim_db", src)
        self.assertNotIn('get("denoise.deepfilternet_atten_lim_db")', src)
        self.assertEqual((house_standards.get("denoise.podcast_atten_lim_db"), house_standards.get("denoise.deepfilternet_atten_lim_db")), (42, 24))

    def test_presenter_plate_chain_is_unchanged(self) -> None:
        import enhance_and_matte_presenter as e
        self.assertEqual(e.PRESENTER_PLATE_VF, ",".join(house_standards.get(k) for k in (
            "picture.conform_vf", "picture.temporal_denoise_vf", "picture.grade_balance_vf", "picture.sharpen_last_vf")))

    def test_shell_defaults_come_from_house(self) -> None:
        hs = ROOT / "shared/scripts/house_standards.py"
        for f, key in (("skills/bgm-vocal-pocket-mix/scripts/bgm_vocal_pocket.sh", "bgm.under_voice_lufs"),
                       ("skills/anime-portrait-talking-rig/scripts/master_audio.sh", "loudness.integrated_lufs")):
            t = (ROOT / f).read_text(encoding="utf-8")
            self.assertIn(f"hs {key}", t, f)
        self.assertTrue(hs.is_file())


class VramUnitsDefinedOnce(unittest.TestCase):
    """Course Producer O13: 4.8 GB, the 4768 MiB gate and the 4740 MiB guard come from one house key."""

    def test_mib_values_are_derived_from_the_single_gb_key(self) -> None:
        v = house_standards.vram_limits()
        self.assertEqual(v["peak_ceiling_gb"], house_standards.get("workstation.vram.peak_ceiling_gb"))
        self.assertEqual((v["peak_ceiling_gb"], v["gate_mib"], v["guard_mib"]), (4.8, 4768, 4740))
        hs = ROOT / "shared/scripts/house_standards.py"
        for name, want in (("peak_ceiling_gb", "4.8"), ("gate_mib", "4768"), ("guard_mib", "4740")):
            self.assertEqual(subprocess.check_output([sys.executable, str(hs), "vram", name], text=True).strip(), want)
        stored = json.loads((ROOT / "shared/house-standards.json").read_text(encoding="utf-8"))["workstation"]["vram"]
        self.assertNotIn("gate_mib", stored); self.assertNotIn("guard_mib", stored)   # derived, never stored

    def test_scripts_read_the_vram_limit_from_house(self) -> None:
        import digital_twin_runner as tw
        self.assertEqual(tw.HARD_PEAK_VRAM_CEILING_GB, house_standards.vram_limits()["peak_ceiling_gb"])
        files = subprocess.check_output(["git", "ls-files", "*.py", "*.sh"], cwd=ROOT, text=True).split()
        for f in files:
            if f.startswith("tests/"):
                continue
            txt = (ROOT / f).read_text(encoding="utf-8", errors="ignore")
            self.assertNotRegex(txt, r"(?<![\d.])4\.85(?![\d]|\.\d)", f"{f} hard-codes the VRAM ceiling")
        schema = json.loads((ROOT / "shared/templates/production_config.schema.json").read_text(encoding="utf-8"))
        self.assertEqual(schema["properties"]["peakVramCeilingGb"]["maximum"], house_standards.vram_limits()["peak_ceiling_gb"])

class DepsAndReadmeLayout(unittest.TestCase):
    """Course Producer O14: ctranslate2 declared and pinned to the lock; docs/ARCHITECTURE.md layout lists cards/ and every test file."""

    def test_ctranslate2_is_declared_and_matches_the_lock(self) -> None:
        py = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
        lock = (ROOT / "requirements-lock.txt").read_text(encoding="utf-8")
        for pkg in ("faster-whisper", "ctranslate2"):
            m = re.search(rf'"{pkg}==([0-9.]+)"', py)
            self.assertIsNotNone(m, f"{pkg} not pinned in pyproject media extra")
            self.assertIn(f"{pkg}=={m.group(1)}", lock, pkg)

    def test_readme_layout_lists_cards_and_every_test(self) -> None:
        arch = (ROOT / "docs/ARCHITECTURE.md").read_text(encoding="utf-8")
        layout = arch.split("## Repository Layout", 1)[1].split("```", 2)[1]
        self.assertIn("cards/", layout)
        self.assertIn("aspects/", layout); self.assertIn("media-types/", layout)
        listed = set(re.findall(r"(test_[A-Za-z0-9_]+[.]py)", layout))
        actual = {p.name for p in (ROOT / "tests").glob("test_*.py")}
        self.assertEqual(listed, actual)

class AnimeNoNeuralLipSyncO12(unittest.TestCase):
    """O12 (owner 2026-12-12): anime characters get NO neural/AI lip-sync; they get full 60fps frame animation whose mouth shapes match the words."""

    RULE = "NO neural/AI lip-sync. Instead they get full 60fps high-quality frame animation whose mouth shapes match the words."

    def test_rule_recorded_in_the_anime_docs(self) -> None:
        for f in ("AGENTS.md", "cards/aspects/character-animation.md", "references/avatar-voice-dub-license-addendum.md",
                  "references/digital-twin-cinema-and-presets.md", "references/house/engine-overview.md", "skills/anime-portrait-talking-rig/SKILL.md"):
            self.assertIn(self.RULE, (ROOT / f).read_text(encoding="utf-8"), f)

    def test_pass2_ditto_liveportrait_marked_not_for_anime(self) -> None:
        import digital_twin_runner as tw
        for mid in ("ditto-talkinghead-mediapipe", "liveportrait-mediapipe"):
            self.assertIn("Not for anime characters (owner 2026-12-12)", tw.APPROVED_MODELS[mid].notes, mid)
        for f in ("references/digital-twin-cinema-and-presets.md", "skills/omg-shorts/references/digital-twin-cinema-and-active-pill.md",
                  "skills/presenter-plate-cleanup/references/digital-twin-lipsync-and-cinema-optics.md",
                  "references/engine/digital-twin-cinema-and-presets.md"):
            lines = [l for l in (overlay_path(f) if f.startswith("skills/omg-shorts/") else ROOT / f).read_text(encoding="utf-8").splitlines() if "Pass 2" in l or l.startswith("   - **Photo-to-Video")]
            self.assertTrue(any("not for anime characters (owner 2026-12-12)" in l for l in lines), f)

if __name__ == "__main__":
    unittest.main()
