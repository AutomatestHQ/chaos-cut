import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "shared" / "scripts"))
import brand_overlay  # noqa: E402


SPLIT_13 = (
    "word-captions-arabic-english",
    "anime-portrait-talking-rig",
    "video-qa-gate",
    "remotion-vertical-short",
    "tts-voice-clone-ab-tuning",
    "voice-cleanup-loudness",
    "gpu-job-on-shared-workstation",
    "speech-trim",
    "brand-video-pipeline",
    "video-matting-flicker-free",
    "publish-gate",
    "transcription",
    "rog-fan-control",
)


def _extract_description(md_path: Path) -> str:
    text = md_path.read_text(encoding="utf-8")
    assert text.startswith("---\n"), f"Missing frontmatter in {md_path}"
    end = text.index("\n---\n", 4)
    for line in text[4:end].splitlines():
        if line.startswith("description:"):
            val = line.split(":", 1)[1].strip()
            assert val and val not in ("|", ">", "|-", ">-"), f"Multi-line description forbidden in {md_path}"
            if (val.startswith('"') and val.endswith('"')) or (val.startswith("'") and val.endswith("'")):
                return val[1:-1]
            assert ": " not in val, f"Unquoted description cannot contain ': ' mapping separator in {md_path}: {val}"
            return val
    raise AssertionError(f"Missing description in {md_path}")


class TestSkillRouter(unittest.TestCase):
    def test_l1_description_budget_and_single_line_yaml(self):
        skill_files = [REPO_ROOT / "SKILL.md"] + sorted((REPO_ROOT / "skills").glob("*/SKILL.md"))
        self.assertGreaterEqual(len(skill_files), 74)
        total_bytes = 0
        for sf in skill_files:
            desc = _extract_description(sf)
            self.assertLessEqual(len(desc), 160, f"{sf} description > 160 chars ({len(desc)})")
            total_bytes += len(desc.encode("utf-8"))
        self.assertLessEqual(total_bytes, 9000, f"Total L1 description bytes {total_bytes} > 9000")

    def test_zero_an_retro_typos(self):
        skill_files = [REPO_ROOT / "SKILL.md"] + sorted((REPO_ROOT / "skills").glob("*/SKILL.md"))
        for sf in skill_files:
            low = sf.read_text(encoding="utf-8").lower()
            self.assertNotIn("an retro", low, f"Found 'an retro' typo in {sf}")

    def test_thirteen_split_skills_within_l2_ceiling(self):
        for slug in SPLIT_13:
            sf = REPO_ROOT / "skills" / slug / "SKILL.md"
            ref = REPO_ROOT / "skills" / slug / "references" / "detailed-spec.md"
            self.assertTrue(sf.is_file(), f"Missing {sf}")
            self.assertTrue(ref.is_file(), f"Missing {ref}")
            self.assertLessEqual(sf.stat().st_size, 3584, f"{sf} exceeds 3584 B ({sf.stat().st_size})")
            self.assertGreater(ref.stat().st_size, 4000, f"{ref} unexpectedly small")

    def test_zero_broken_links_and_valid_chaos_uris(self):
        report = brand_overlay.verify_skill_links(REPO_ROOT)
        self.assertEqual(report["counts"]["BROKEN"], 0, f"Broken links: {report['broken']}")
        res_ok = brand_overlay.resolve_chaos_uri("chaos://chaos-cut/SKILL.md", REPO_ROOT)
        self.assertEqual(res_ok["status"], "RESOLVED")
        res_opt = brand_overlay.resolve_chaos_uri(
            "chaos://brand-overlay/characters/<anime-presenter>", REPO_ROOT
        )
        self.assertIn(res_opt["status"], ("OPTIONAL_ABSENT", "RESOLVED"))
        res_bad = brand_overlay.resolve_chaos_uri("chaos://chaos-cut/../../etc/passwd", REPO_ROOT)
        self.assertEqual(res_bad["status"], "BROKEN")

    def test_portable_gemini_exporter_15_bundles_under_88_entries(self):
        exporter = REPO_ROOT / "scripts" / "setup" / "export_gemini_skills.py"
        if not exporter.exists():
            exporter = REPO_ROOT / "scripts" / "export_gemini_skills.py"
        with tempfile.TemporaryDirectory() as td:
            out_dir = Path(td) / "bundles"
            for flag in ("--out", "--output-dir", "--dest"):
                cp = subprocess.run(
                    [sys.executable, str(exporter), flag, str(out_dir)],
                    cwd=REPO_ROOT,
                    capture_output=True,
                    text=True,
                )
                if cp.returncode == 0 and out_dir.exists():
                    break
            else:
                cp = subprocess.run(
                    [sys.executable, str(exporter), str(out_dir)],
                    cwd=REPO_ROOT,
                    capture_output=True,
                    text=True,
                )
            self.assertEqual(cp.returncode, 0, f"Exporter failed: {cp.stderr}\n{cp.stdout}")
            bundles = [d for d in sorted(out_dir.iterdir()) if d.is_dir()]
            self.assertEqual(len(bundles), 15, f"Expected 15 bundles, got {len(bundles)}: {[b.name for b in bundles]}")
            for b in bundles:
                file_entries = [p for p in b.rglob("*") if p.is_file()]
                self.assertLessEqual(
                    len(file_entries), 88, f"Bundle {b.name} has {len(file_entries)} ZIP file entries (> 88)"
                )
                desc = _extract_description(b / "SKILL.md")
                self.assertGreater(len(desc), 10)


if __name__ == "__main__":
    unittest.main()
