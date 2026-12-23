#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Guards for the shared anime-avatar, voice-clone and dub skills (Course Producer sync 2026-12-11)."""
from __future__ import annotations

import json
import py_compile
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
import sys as _sys
if str(Path(__file__).resolve().parent) not in _sys.path:
    _sys.path.insert(0, str(Path(__file__).resolve().parent))
from overlay_support import overlay_path  # private brand overlay fallback

def _read_skill_with_refs(p):
    txt = p.read_text(encoding='utf-8')
    ref = p.parent / 'references' / 'detailed-spec.md'
    if p.name == 'SKILL.md' and ref.is_file():
        txt = txt + '\n' + ref.read_text(encoding='utf-8')
    return txt


REPO_ROOT = Path(__file__).resolve().parents[1]
SKILLS = (
    "anime-portrait-talking-rig",
    "tts-voice-clone-ab-tuning",
    "meaning-first-dub-localization",
    "expressive-voice-recording-script",
    "gpu-job-on-shared-workstation",
    "ai-generated-asset-provenance",
    "avatar-likeness-voice-acceptance",
    "avatar-realistic-digital-twin",
    "avatar-pixel-companion",
    "anime-art-upscale-x4",
    "anime-portrait-layer-split",
    "anime-viseme-timing",
    "anime-drawn-mouth-set",
    "anime-motion-expression-timeline",
    "voice-clone-lora-training",
    "tts-best-of-n-take-selection",
    "tts-blind-ab-test",
    "rog-gpu-session",
)
AVATAR_FAMILIES = ("avatar-realistic-digital-twin", "anime-portrait-talking-rig", "avatar-pixel-companion")


class TestAvatarVoiceDubSkills(unittest.TestCase):
    def test_skills_have_matching_frontmatter_and_no_em_dashes(self) -> None:
        for sk in SKILLS:
            text = (REPO_ROOT / "skills" / sk / "SKILL.md").read_text(encoding="utf-8")
            self.assertTrue(text.startswith("---\n"), sk)
            self.assertRegex(text, rf"(?m)^name: {re.escape(sk)}$")
            self.assertIn("description:", text.split("---")[1])
            self.assertNotIn("\u2014", text, f"{sk}/SKILL.md must contain zero em-dashes")
            desc = re.search(r"(?m)^description: (.+)$", text.split("---")[1])
            self.assertIsNotNone(desc, f"{sk}: description must be one line")
            self.assertTrue(desc.group(1).startswith("Use when"), f"{sk}: description must start with 'Use when'")
            for section in ("## Inputs", "## Outputs", "## Steps"):
                self.assertIn(section, text, f"{sk}: missing {section}")

    def test_avatar_families_have_use_and_dont_use_and_point_to_each_other(self) -> None:
        for fam in AVATAR_FAMILIES:
            text = (REPO_ROOT / "skills" / fam / "SKILL.md").read_text(encoding="utf-8")
            self.assertIn("## Use when", text, fam)
            self.assertIn("## Don't use when", text, fam)
            for other in AVATAR_FAMILIES:
                if other != fam:
                    self.assertIn(f"skills/{other}", text, f"{fam} must point to {other}")

    def test_helper_scripts_compile_and_shell_scripts_parse(self) -> None:
        for sk in SKILLS:
            for py in (REPO_ROOT / "skills" / sk).rglob("*.py"):
                with tempfile.TemporaryDirectory() as td:
                    py_compile.compile(str(py), cfile=str(Path(td) / "x.pyc"), doraise=True)
            for sh in (REPO_ROOT / "skills" / sk).rglob("*.sh"):
                subprocess.run(["bash", "-n", str(sh)], check=True)

    def test_json_templates_parse(self) -> None:
        for sk in SKILLS:
            for js in (REPO_ROOT / "skills" / sk).rglob("*.json"):
                json.loads(_read_skill_with_refs(js))

    def test_anime_rig_defaults_to_tilt_not_yaw(self) -> None:
        render = (REPO_ROOT / "skills/anime-portrait-talking-rig/scripts/render.py").read_text(encoding="utf-8")
        self.assertIn("choices=('tilt', 'yaw'), default='tilt'", render)
        make = (REPO_ROOT / "skills/anime-portrait-talking-rig/scripts/make_clip.sh").read_text(encoding="utf-8")
        self.assertIn("--motion tilt", make)

    def test_best_of_n_pick_applies_hard_filters_then_wer_then_ecapa(self) -> None:
        takes = {"takes": [
            {"id": 1, "seed": 1, "wav": "a", "dur_s": 2.0, "max_dur_s": 2.2, "wer": 0.0, "ecapa": 0.90, "clipped": True},
            {"id": 1, "seed": 2, "wav": "b", "dur_s": 2.0, "max_dur_s": 2.2, "wer": 0.1, "ecapa": 0.95},
            {"id": 1, "seed": 3, "wav": "c", "dur_s": 2.0, "max_dur_s": 2.2, "wer": 0.0, "ecapa": 0.70},
            {"id": 1, "seed": 4, "wav": "d", "dur_s": 2.0, "max_dur_s": 2.2, "wer": 0.0, "ecapa": 0.75},
            {"id": 1, "seed": 5, "wav": "e", "dur_s": 2.5, "max_dur_s": 2.2, "wer": 0.0, "ecapa": 0.99},
            {"id": 1, "seed": 6, "wav": "f", "dur_s": 2.0, "max_dur_s": 2.2, "wer": 0.0, "ecapa": 0.99, "max_internal_silence_s": 1.0},
        ]}
        with tempfile.TemporaryDirectory() as td:
            src, dst = Path(td) / "takes.json", Path(td) / "picks.json"
            src.write_text(json.dumps(takes), encoding="utf-8")
            subprocess.run([sys.executable, str(REPO_ROOT / "skills/tts-voice-clone-ab-tuning/scripts/pick_best_take.py"), str(src), str(dst)],
                           check=True, capture_output=True)
            pick = json.loads(_read_skill_with_refs(dst))["picks"][0]
        self.assertEqual(pick["seed"], 4)
        self.assertTrue(pick["eligible"])

    def test_recorded_owner_decisions_present(self) -> None:
        v4 = (REPO_ROOT / "skills/anime-portrait-talking-rig/references/approved-v4-recipe.md").read_text(encoding="utf-8")
        self.assertIn("yaw = 0 on every frame", v4)
        self.assertIn("no visible", v4.lower())
        self.assertIn("C2PA", v4)
        self.assertIn("invisible watermark", v4.lower())
        self.assertIn("embed_provenance.py", v4)
        voice = (REPO_ROOT / "skills/tts-voice-clone-ab-tuning/references/approved-voice-baseline-v.md").read_text(encoding="utf-8")
        for needle in ("Qwen3-TTS 1.7B", "rank 16", "lr 3e-5", "epoch 7", "baseline-wd2", "1234, 2024, 3141, 4096, 7777, 9999"):
            self.assertIn(needle, voice)
        dub = (overlay_path("skills/automatest-training/references/english-ai-dub-edition.md")).read_text(encoding="utf-8")
        self.assertIn("atempo 1.0", dub)
        self.assertIn("Open decisions for the owner", dub)

    def test_no_private_identifiers_in_synced_files(self) -> None:
        paths = [REPO_ROOT / "skills" / sk for sk in SKILLS] + [
            REPO_ROOT / "references/avatar-voice-dub-license-addendum.md",
            overlay_path("skills/automatest-training/references"),
        ]
        email = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
        for base in paths:
            files = [base] if base.is_file() else [p for p in base.rglob("*") if p.is_file()]
            for f in files:
                txt = f.read_text(encoding="utf-8", errors="ignore")
                self.assertIsNone(email.search(txt), f"email-like string in {f}")
                self.assertNotIn("/workspace/", txt, f"box path in {f}")
                self.assertIsNone(re.search(r"urn:c2pa:[0-9a-f]{8}-", txt), f"manifest id in {f}")


if __name__ == "__main__":
    unittest.main()
