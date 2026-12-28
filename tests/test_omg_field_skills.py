#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Structure and hygiene checks for the OMG field-tested stage skills (single-purpose, granular)."""
from __future__ import annotations

import importlib.util
import json
import os
import py_compile
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from overlay_support import overlay_path  # noqa: E402  private brand overlay fallback

REPO_ROOT = Path(__file__).resolve().parents[1]


def _skill_text(slug: str) -> str:
    """SKILL.md plus references/detailed-spec.md (progressive disclosure moved sections there)."""
    d = REPO_ROOT / "skills" / slug
    parts = [(d / "SKILL.md").read_text(encoding="utf-8")]
    det = d / "references/detailed-spec.md"
    if det.is_file():
        parts.append(det.read_text(encoding="utf-8"))
    return "\n".join(parts)
SKILLS = [
    "brand-video-pipeline", "brand-kit-manifest", "voice-cleanup-loudness", "loudness-mastering",
    "aroll-edit-conform", "presenter-matting", "presenter-framing-vertical",
    "word-captions-arabic-english", "broll-fair-use-sourcing", "asset-licences-log",
    "retro-bgm-sfx", "retro-sfx-synth", "bgm-vocal-pocket-mix", "remotion-vertical-short",
    "short-cold-open", "short-ending-freeze", "end-card-stinger", "video-qa-gate",
    "external-review-triage", "video-delivery-drive-and-publish", "publish-metadata-preflight",
]
OMG_REFS = [
    "field-tested-stage-skills.md", "field-tested-overrides.md",
    "field-lessons-ep01-ep02.md", "owner-preferences-and-gates.md",
]
_PREFIXES = ["gh" + "p_", "github" + "_pat_", "AI" + "za", "x" + "ox"]
SECRET_RE = re.compile("(" + "|".join(re.escape(x) + "[0-9A-Za-z_-]{20,}" for x in _PREFIXES) + "|" + "-----BEGIN " + "[A-Z ]*PRIVATE KEY-----)")


def files(slug: str):
    return [p for p in (REPO_ROOT / "skills" / slug).rglob("*") if p.is_file() and "__pycache__" not in p.parts]


class TestOmgFieldSkills(unittest.TestCase):
    def test_frontmatter_and_use_cases(self) -> None:
        for slug in SKILLS:
            text = (REPO_ROOT / "skills" / slug / "SKILL.md").read_text(encoding="utf-8")
            full = _skill_text(slug)
            m = re.match(r"---\nname: (.+)\ndescription: >?-?\n?(.*?)\n---\n", text, re.S)
            self.assertIsNotNone(m, slug)
            self.assertEqual(m.group(1).strip(), slug)
            self.assertTrue(" ".join(m.group(2).split()).startswith("Use when"), slug)
            self.assertIn("\n## Use when\n", full, slug)
            self.assertIn("\n## Do not use when\n", full, slug)

    def test_scripts_compile(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            for slug in SKILLS:
                for p in files(slug):
                    if p.suffix == ".py":
                        py_compile.compile(str(p), cfile=str(Path(td) / (slug + p.name + "c")), doraise=True)
                    elif p.suffix == ".sh":
                        r = subprocess.run(["bash", "-n", str(p)], capture_output=True, text=True)
                        self.assertEqual(r.returncode, 0, f"{p}: {r.stderr}")

    def test_no_secrets_or_private_paths(self) -> None:
        for slug in SKILLS:
            for p in files(slug):
                if p.suffix in {".png", ".jpg", ".ttf"}:
                    continue
                text = p.read_text(encoding="utf-8", errors="ignore")
                self.assertIsNone(SECRET_RE.search(text), p)
                self.assertNotIn("/workspace/omg-studio", text, p)
                self.assertNotIn("/home/", text, p)

    def test_script_paths_named_in_skills_exist(self) -> None:
        pat = re.compile(r"skills/([a-z0-9-]+)/((?:scripts|templates)/[A-Za-z0-9_.-]+)")
        for slug in SKILLS:
            text = _skill_text(slug)
            for owner, rel in pat.findall(text):
                target = REPO_ROOT / "skills" / owner / rel
                if not target.is_file():
                    # The named script may have moved to a private brand overlay; skips only when absent there too.
                    target = overlay_path(f"skills/{owner}/{rel}")
                self.assertTrue(target.is_file(), f"{slug}: skills/{owner}/{rel}")

    def test_omg_reference_cards_linked(self) -> None:
        refs = overlay_path("skills/omg-shorts/references")  # moved to the private overlay; skips only when absent
        for name in OMG_REFS:
            self.assertTrue((refs / name).is_file(), name)
        skill_dir = overlay_path("skills/omg-shorts")
        skill = (skill_dir / "SKILL.md").read_text(encoding="utf-8")
        det = skill_dir / "references/detailed-spec.md"
        if det.is_file():
            skill += "\n" + det.read_text(encoding="utf-8")
        for name in OMG_REFS:
            self.assertIn(name, skill)

    def test_broll_fetchers_prefer_uv_env_ytdlp(self) -> None:
        for rel in (
            "episodes/control-oldest-house/scripts/fetch_real_control_broll.sh",
            "shared/scripts/01_fetch_omg_intro_stinger.sh",
        ):
            script = REPO_ROOT / rel
            if not script.is_file():
                script = overlay_path(rel)  # moved to the private overlay; skips only when absent
            with tempfile.TemporaryDirectory() as td:
                root = Path(td)
                fake_home = root / "home"
                uv_bin = fake_home / ".local/share/uv-envs/video-ai/bin"
                sys_bin = root / "sys_bin"
                uv_bin.mkdir(parents=True)
                sys_bin.mkdir(parents=True)
                uv_yt = uv_bin / "yt-dlp"
                sys_yt = sys_bin / "yt-dlp"
                for p in (uv_yt, sys_yt):
                    p.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
                    p.chmod(0o755)
                env = os.environ.copy()
                env["HOME"] = str(fake_home)
                env["PATH"] = f"{sys_bin}:/usr/bin:/bin"
                env.pop("YTDLP_BIN", None)
                res = subprocess.run(["bash", str(script), "--print-ytdlp"], env=env, capture_output=True, text=True, check=True)
                self.assertEqual(res.stdout.strip(), str(uv_yt), msg=rel)

    def test_segment_loudness_validates_bounds_and_avoids_blank_summary(self) -> None:
        seg_sh = REPO_ROOT / "skills/loudness-mastering/scripts/segment_loudness.sh"
        seg_sync = REPO_ROOT / "skills/loudness-mastering/scripts/segment_loudness.sh"
        self.assertEqual(seg_sh.read_text(encoding="utf-8"), seg_sync.read_text(encoding="utf-8"))
        if not shutil.which("ffmpeg"):
            self.skipTest("ffmpeg not available")
        with tempfile.TemporaryDirectory() as td:
            wav = Path(td) / "tone.wav"
            subprocess.run(
                ["ffmpeg", "-y", "-f", "lavfi", "-i", "sine=f=440:d=3.5", "-ar", "48000", str(wav)],
                check=True,
                capture_output=True,
            )
            ok = subprocess.run(["bash", str(seg_sh), str(wav), "mid:0.2:3.4"], capture_output=True, text=True)
            self.assertEqual(ok.returncode, 0, msg=ok.stderr)
            self.assertIn("overall  I=", ok.stdout)
            self.assertNotIn("I= TP=", ok.stdout)

            for bad_spec in ("bad", "cold::1", "cold:2.0:1.0", "cold:abc:1.0"):
                bad = subprocess.run(["bash", str(seg_sh), str(wav), bad_spec], capture_output=True, text=True)
                self.assertNotEqual(bad.returncode, 0, msg=bad_spec)

            # Video-only / missing-audio input where ffmpeg ebur128 emits no Summary must output N/A and non-zero
            silent_mp4 = Path(td) / "no_audio.mp4"
            subprocess.run(
                ["ffmpeg", "-y", "-f", "lavfi", "-i", "color=c=black:s=64x64:d=0.5", "-c:v", "libx264", str(silent_mp4)],
                check=True,
                capture_output=True,
            )
            missing_res = subprocess.run(["bash", str(seg_sh), str(silent_mp4), "seg:0:0.4"], capture_output=True, text=True)
            self.assertNotEqual(missing_res.returncode, 0)
            self.assertIn("I=N/A TP=N/A", missing_res.stdout)

    def test_remap_words_transcribe_null_words_qa_scripts_and_publish_metadata_cli(self) -> None:
        remap_path = REPO_ROOT / "skills/word-captions-arabic-english/scripts/remap_timeline.py"
        spec = importlib.util.spec_from_file_location("remap_timeline", remap_path)
        assert spec and spec.loader
        remap_mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(remap_mod)

        edl = {"fps": 30, "segments": [{"id": "A", "srcStart": 1.0, "srcEnd": 3.0, "speed": 2.0, "outDur": 1.0}]}
        remapped = remap_mod.remap_words_to_edl(
            edl,
            [
                {"word": "cut", "start": 0.1, "end": 0.5},
                {"word": "kept", "start": 1.2, "end": 2.0},
            ],
        )
        self.assertEqual(len(remapped), 1)
        self.assertEqual(remapped[0]["word"], "kept")
        self.assertGreater(remapped[0]["end"], remapped[0]["start"])
        self.assertEqual(remap_mod.remap_words_to_edl(edl, []), [])

        tw_txt = (REPO_ROOT / "skills/word-captions-arabic-english/scripts/transcribe_words.py").read_text(encoding="utf-8")
        self.assertIn("(s.words or [])", tw_txt)
        self.assertIn("if not token:", tw_txt)

        pub_py = REPO_ROOT / "skills/publish-metadata-preflight/scripts/publish_metadata_check.py"
        with tempfile.TemporaryDirectory() as td:
            troot = Path(td)
            good_meta = troot / "good.json"
            good_meta.write_text(
                json.dumps({
                    "youtubeShorts": {
                        "title": "حكاية لعبة Control",
                        "description": "قصة تصميم اللعبة #Control #Gaming",
                        "pinnedComment": "اكتب رأيك",
                    },
                    "tiktok": {"caption": "كواليس لعبة Control"},
                }, ensure_ascii=False),
                encoding="utf-8",
            )
            r_ok = subprocess.run([sys.executable, str(pub_py), str(good_meta), "--rtl", "--json"], capture_output=True, text=True, check=False)
            self.assertEqual(r_ok.returncode, 0, msg=r_ok.stdout)
            self.assertTrue(json.loads(r_ok.stdout)["ok"])

            num_meta = troot / "num.json"
            num_meta.write_text(
                json.dumps({"youtubeShorts": {"title": "حكاية ماريو #04", "description": "وصف اللعبة"}}, ensure_ascii=False),
                encoding="utf-8",
            )
            r_num = subprocess.run([sys.executable, str(pub_py), str(num_meta), "--rtl", "--json"], capture_output=True, text=True, check=False)
            self.assertEqual(r_num.returncode, 1)
            self.assertFalse(json.loads(r_num.stdout)["ok"])

            bad_json = troot / "bad.json"
            bad_json.write_text("{broken", encoding="utf-8")
            r_bad = subprocess.run([sys.executable, str(pub_py), str(bad_json), "--json"], capture_output=True, text=True, check=False)
            self.assertEqual(r_bad.returncode, 2)

            if shutil.which("ffmpeg"):
                colon_mp4 = troot / "clip 12:00.mp4"
                subprocess.run(
                    ["ffmpeg", "-y", "-f", "lavfi", "-i", "color=c=gray:s=64x64:d=0.4", "-c:v", "libx264", str(colon_mp4)],
                    check=True,
                    capture_output=True,
                )
                luma_sh = REPO_ROOT / "skills/video-qa-gate/scripts/luma_scan.sh"
                rl_ok = subprocess.run(["bash", str(luma_sh), str(colon_mp4)], capture_output=True, text=True, check=False)
                self.assertEqual(rl_ok.returncode, 0, msg=rl_ok.stderr)
                self.assertRegex(rl_ok.stdout, r"frames [1-9]\d*")

                rl_miss = subprocess.run(["bash", str(luma_sh), str(troot / "missing.mp4")], capture_output=True, text=True, check=False)
                self.assertEqual(rl_miss.returncode, 2)

                qa_sh = REPO_ROOT / "skills/video-qa-gate/scripts/qa_gate.sh"
                r_qa = subprocess.run(["bash", str(qa_sh), str(colon_mp4)], capture_output=True, text=True, check=False)
                self.assertEqual(r_qa.returncode, 1, msg=r_qa.stdout + r_qa.stderr)
                self.assertIn("FAIL audio", r_qa.stdout)
                self.assertNotIn("SyntaxError", r_qa.stderr)

                ln_sh = REPO_ROOT / "skills/loudness-mastering/scripts/loudnorm_master.sh"
                r_ln = subprocess.run(["bash", str(ln_sh), str(colon_mp4), str(troot / "out.mp4"), str(troot / "rep.txt")], capture_output=True, text=True, check=False)
                self.assertEqual(r_ln.returncode, 2)
                self.assertIn("no audio stream", r_ln.stderr)


if __name__ == "__main__":
    unittest.main()
