# SPDX-License-Identifier: Apache-2.0
"""Entry point 'produce this Automatest video': input detection and the locked episode record."""
from __future__ import annotations

import atexit
import importlib.util
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from overlay_support import overlay_dir_or_repo, overlay_path  # noqa: E402  private brand overlay fallback

ROOT = Path(__file__).resolve().parents[1]
# The entry skill and the locked episode record moved to the private automatest-brain overlay.
# overlay_dir_or_repo never skips, so importing this module is safe without the overlay;
# each test that needs the moved content calls overlay_path(), which skips only when the
# private overlay is absent.
SK_REL = "skills/automatest-video-from-drive"
EP_REL = "episodes/chaosengine-launch-2026-12-15"
SK = overlay_dir_or_repo(SK_REL)
EP = overlay_dir_or_repo(EP_REL)


def _load_detect_inputs():
    src = SK / "scripts/detect_inputs.py"
    if not src.is_file():
        return None
    spec = importlib.util.spec_from_file_location("detect_inputs", src)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)  # type: ignore[union-attr]
    return mod


di = _load_detect_inputs()


def _skill_text(skill_dir: Path) -> str:
    """SKILL.md plus its detailed-spec reference (some rules moved there when the skill moved)."""
    parts = [(skill_dir / "SKILL.md").read_text(encoding="utf-8")]
    det = skill_dir / "references/detailed-spec.md"
    if det.is_file():
        parts.append(det.read_text(encoding="utf-8"))
    return "\n".join(parts)


_COMPAT_ROOT: Path | None = None


def _compat_build_metadata() -> Path:
    """build_metadata.py loads chaos-cut siblings by relative path (skills/publish-metadata-preflight
    and shared/). When the skill lives in the overlay those siblings are not beside it, so run it
    from a temporary tree that lays the overlay skill out next to this repository's siblings."""
    global _COMPAT_ROOT
    script = SK / "scripts/build_metadata.py"
    if SK.resolve() == (ROOT / SK_REL).resolve():
        return script
    if _COMPAT_ROOT is None:
        tmp = Path(tempfile.mkdtemp(prefix="chaoscut-overlay-compat-"))
        atexit.register(shutil.rmtree, tmp, True)
        (tmp / "skills").mkdir()
        shutil.copytree(SK, tmp / SK_REL, symlinks=True)
        for rel in ("skills/publish-metadata-preflight", "shared"):
            os.symlink(ROOT / rel, tmp / rel, target_is_directory=True)
        _COMPAT_ROOT = tmp
    return _COMPAT_ROOT / SK_REL / "scripts/build_metadata.py"


def f(name: str, size: int = 1) -> dict:
    return {"Path": name, "Name": name, "Size": size, "IsDir": False}


class TestDetect(unittest.TestCase):
    def setUp(self) -> None:
        overlay_path(SK_REL)  # skips only when the private overlay is absent
        self.assertIsNotNone(di, "detect_inputs.py missing from the overlay skill")

    def test_chaosengine_audio_folder_is_anime(self) -> None:
        listing = [f("ChaosEngine announcement script v1.docx", -1), f("chaosengine_announcement_cut.mp3", 918189),
                   f("chaosengine_announcement_cut.wav", 3666318), f("chaosengine_announcement_full.mp3", 4704237),
                   f("chaosengine_announcement_full.wav", 18810318), f("chaosengine_announcement_script_v1.md", 11739),
                   {"Path": "chaosengine_announcement_episode_pack", "Name": "chaosengine_announcement_episode_pack", "IsDir": True}]
        r = di.classify(listing)
        self.assertEqual(r["mode"], "anime")
        self.assertEqual(r["voice"], "chaosengine_announcement_full.wav")
        self.assertEqual(r["transcript"], "chaosengine_announcement_script_v1.md")

    def test_video_wins(self) -> None:
        r = di.classify([f("take1.mp4", 900), f("notes.txt"), f("b.mov", 10)])
        self.assertEqual((r["mode"], r["video"]), ("video", "take1.mp4"))

    def test_incomplete(self) -> None:
        r = di.classify([f("voice.wav")])
        self.assertEqual(r["mode"], "incomplete")
        self.assertTrue(r["missing"])

    def test_subfolder_files_ignored(self) -> None:
        r = di.classify([f("voice.wav"), f("script.md"), f("pack/master.mp4", 10**9)])
        self.assertEqual(r["mode"], "anime")


class TestEpisodeRecord(unittest.TestCase):
    def test_record_complete(self) -> None:
        overlay_path(EP_REL)  # skips only when the private overlay is absent
        for p in ["README.md", "DRIVE-ASSETS.md", "records/checksums.sha256", "records/media.md5", "inputs/words_small.json.txt",
                  "production/gen_specs.py", "production/render_all.py", "production/assemble_all.py", "scripts/make_workdir.sh",
                  "prompts/README.md", "voiceover/announce-render/jobs.json", "voiceover/dub-chain/install_envs.sh", "prompts/01-video-brief-as-given-0318.md", "prompts/03-resume-video-prompt-0854.md"]:
            self.assertTrue((EP / p).is_file(), p)
        for i in range(1, 16):
            self.assertTrue((EP / f"template-overlay/mc-launch/src/scenes/s{i:02d}.tsx").is_file())

    def test_reference_is_the_approved_file(self) -> None:
        overlay_path(SK_REL)  # skips only when the private overlay is absent
        t = _skill_text(SK)
        self.assertIn("chaosengine-launch-205s-unmarked.mp4", t)
        self.assertIn("horizontal", t)
        self.assertIn("rejected", t)

    def test_pr83_main_rules_preserved_across_entrypoints_and_overrides(self) -> None:
        overlay_path(SK_REL)  # skips only when the private overlay is absent
        drive_skill = _skill_text(SK)
        for req in (
            "produce that voiceover into an Automatest video",
            "produce this Automatest video",
            "chaosengine-launch-205s-unmarked.mp4",
            "ChaosEngine-Launch-Video-Final-1080p60.mp4",
            "1920x1080, 60 fps",
            "horizontal form",
        ):
            self.assertIn(req, drive_skill, msg=f"Missing PR #83 rule in automatest-video-from-drive: {req}")
        # The locked anime package moved with the brand: accept its old in-repo path or its overlay path.
        self.assertTrue(
            any(ref in drive_skill for ref in (
                "shared/characters/anime-mohab-v4final2",
                "brand/automatest/characters/anime-mohab-v4final2",
            )),
            msg="Missing PR #83 rule in automatest-video-from-drive: locked anime package reference",
        )
        for req in (
            "no neural lip-sync",
            "voice audio is final",
            "never a gate",
            "same Drive folder",
            "Never publish anywhere",
            "headed",
        ):
            self.assertIn(req, drive_skill, msg=f"Missing PR #83 rule in automatest-video-from-drive: {req}")

        vo_skill = _skill_text(overlay_path("skills/mohab-voiceover-from-script"))
        for req in (
            "generate a voiceover using my voice to this script",
            "English only",
            "Chatterbox Nano",
            "c09.wav",
            "gpusched",
            "new private",
        ):
            self.assertIn(req, vo_skill, msg=f"Missing PR #83 voiceover rule: {req}")

        shorts_skill = _skill_text(overlay_path("skills/automatest-shorts"))
        self.assertIn("automatest-video-from-drive", shorts_skill)
        self.assertIn("16:9", shorts_skill)
        shorts_card = overlay_path("cards/media-types/automatest-short.md").read_text(encoding="utf-8")
        self.assertIn("automatest-video-from-drive", shorts_card)
        self.assertIn("16:9", shorts_card)


class TestBuildMetadata(unittest.TestCase):
    def setUp(self) -> None:
        overlay_path(SK_REL)  # skips only when the private overlay is absent

    def _write_spec_and_run(self, mutate=None):
        import json
        import subprocess
        import sys
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "video.mp4").write_bytes(b"ok")
            spec = {
                "languages": {
                    "en": {"title": "ChaosEngine Demo", "description": "Short English description."},
                    "ar-EG": {"title": "تجربة ChaosEngine", "description": "#تست وصف بالمصري عن ChaosEngine\nسطر ثاني بالعربي"},
                },
                "tags": ["Automatest", "ChaosEngine"],
                "chapters": [["0:00", "Intro"], ["0:20", "Demo"], ["0:45", "Wrap"]],
                "files": {"video": "video.mp4"},
            }
            if mutate:
                mutate(spec)
            spec_p = root / "spec.json"
            out_p = root / "out.json"
            spec_p.write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
            proc = subprocess.run(
                [sys.executable, str(_compat_build_metadata()), "--spec", str(spec_p), "--out", str(out_p)],
                capture_output=True, text=True, timeout=30,
            )
            data = json.loads(out_p.read_text(encoding="utf-8")) if out_p.is_file() else None
            return proc, data

    def test_valid_spec_defaults_and_sidecar_mapping_note(self) -> None:
        proc, data = self._write_spec_and_run()
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        assert data is not None
        self.assertIs(data["made_for_kids"], False)
        # Owner Decision I1 (#164 / #167): matches house-standards publish_gate.ai_disclosure.studio_checkbox_default == "off".
        import json
        hs = json.loads((ROOT / "shared/house-standards.json").read_text(encoding="utf-8"))
        expected_ai = hs["publish_gate"]["ai_disclosure"]["studio_checkbox_default"] == "on"
        self.assertIs(expected_ai, False)
        self.assertIs(data["altered_or_synthetic_content"], expected_ai)
        self.assertEqual(data["visibility"], "private")
        self.assertEqual(data["default_language"], "en")
        self.assertIn("not publish_manifest.json", data["note"])
        self.assertIn("declarations.made_for_kids.value='no'", data["note"])
        self.assertIn("altered_or_synthetic_content=false", data["note"])
        self.assertIn("ai.studio_checkbox.value='off'", data["note"])
        self.assertIn("decided_by='owner'", data["note"])
        self.assertIn("decided_on", data["note"])
        self.assertIn("reminder_shown=true for ai.studio_checkbox", data["note"])
        self.assertIn("studio_checkbox_default", data["note"])

    def test_altered_or_synthetic_explicit_overrides_and_mapping_note(self) -> None:
        proc_t, data_t = self._write_spec_and_run(lambda s: s.__setitem__("altered_or_synthetic_content", True))
        self.assertEqual(proc_t.returncode, 0, proc_t.stdout + proc_t.stderr)
        assert data_t is not None
        self.assertIs(data_t["altered_or_synthetic_content"], True)
        self.assertIn("altered_or_synthetic_content=true", data_t["note"])
        self.assertIn("ai.studio_checkbox.value='on'", data_t["note"])

        proc_f, data_f = self._write_spec_and_run(lambda s: s.__setitem__("altered_or_synthetic_content", False))
        self.assertEqual(proc_f.returncode, 0, proc_f.stdout + proc_f.stderr)
        assert data_f is not None
        self.assertIs(data_f["altered_or_synthetic_content"], False)
        self.assertIn("altered_or_synthetic_content=false", data_f["note"])
        self.assertIn("ai.studio_checkbox.value='off'", data_f["note"])

    def test_ai_disclosure_default_parser_strict_and_fail_closed(self) -> None:
        import contextlib
        import io
        import json
        import tempfile
        from unittest import mock
        bm_spec = importlib.util.spec_from_file_location("build_metadata_test", _compat_build_metadata())
        bm = importlib.util.module_from_spec(bm_spec)
        bm_spec.loader.exec_module(bm)  # type: ignore[union-attr]
        self.assertIs(bm._parse_ai_disclosure_default("off"), False)
        self.assertIs(bm._parse_ai_disclosure_default("on"), True)
        for bad in ("maybe", "", "   ", " ON ", "off\n", "OFF", True, False, 0, None):
            with self.assertRaises(ValueError, msg=repr(bad)):
                bm._parse_ai_disclosure_default(bad)

        # Exercise real _load_ai_disclosure_default() path with corrupt/missing house-standards nodes
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "video.mp4").write_bytes(b"ok")
            spec_p = root / "spec.json"
            out_p = root / "out.json"
            spec_p.write_text(json.dumps({
                "languages": {
                    "en": {"title": "T", "description": "D"},
                    "ar-EG": {"title": "عنوان", "description": "وصف بالعربي"},
                },
                "tags": ["Automatest"],
                "chapters": [["0:00", "A"], ["0:20", "B"], ["0:40", "C"]],
                "files": {"video": "video.mp4"},
            }, ensure_ascii=False), encoding="utf-8")
            real_spec_fn = bm.importlib.util.spec_from_file_location
            for fake_hs in (
                {"publish_gate": {"ai_disclosure": None}},
                {"publish_gate": {"ai_disclosure": {}}},
            ):
                def _fake_load(name, path, _data=fake_hs):
                    sp = real_spec_fn(name, path)
                    if name == "house_standards_meta" and sp is not None and sp.loader is not None:
                        orig_exec = sp.loader.exec_module
                        def _wrapped_exec(mod):
                            orig_exec(mod)
                            mod.load = lambda _d=_data: _d
                        sp.loader.exec_module = _wrapped_exec
                    return sp
                out_buf, err_buf = io.StringIO(), io.StringIO()
                with mock.patch.object(bm.importlib.util, "spec_from_file_location", side_effect=_fake_load), \
                     mock.patch("sys.argv", ["build_metadata.py", "--spec", str(spec_p), "--out", str(out_p)]), \
                     contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
                    rc = bm.main()
                self.assertEqual(rc, 1)
                self.assertIn("FAIL house default load error", out_buf.getvalue())
                self.assertNotIn("Traceback", err_buf.getvalue())
                self.assertFalse(out_p.exists())

    def test_non_boolean_made_for_kids_rejected(self) -> None:
        for bad_val in ("no", "false", 0, 1, None):
            proc, _ = self._write_spec_and_run(lambda s, v=bad_val: s.__setitem__("made_for_kids", v))
            self.assertEqual(proc.returncode, 1, bad_val)
            self.assertIn("made_for_kids must be a boolean", proc.stdout)
            self.assertNotIn("Traceback", proc.stderr)

    def test_malformed_chapters_fail_cleanly_without_traceback(self) -> None:
        for bad_ch in (
            [],
            [["0:00", "Only one"]],
            [["0:05", "Start"], ["0:20", "Mid"], ["0:40", "End"]],
            [["0:00", "Start"], ["0:05", "Too close"], ["0:30", "End"]],
            [["bad", "Intro"], ["0:20", "Mid"], ["0:40", "End"]],
            [["0:00", "Intro"], ["0:99", "Bad sec"], ["1:30", "End"]],
            [["0:00", "Intro"], ["1:60:00", "Bad min"], ["2:00:00", "End"]],
            [["0:00", ""], ["0:20", "Mid"], ["0:40", "End"]],
        ):
            proc, _ = self._write_spec_and_run(lambda s, c=bad_ch: s.__setitem__("chapters", c))
            self.assertEqual(proc.returncode, 1, bad_ch)
            self.assertIn("FAIL chapters", proc.stdout)
            self.assertNotIn("Traceback", proc.stderr)

    def test_ar_eg_rtl_matches_publish_metadata_check(self) -> None:
        for bad_desc in ("Hello مرحبا", "- Hello مرحبا", "#tag Hello مرحبا"):
            proc, _ = self._write_spec_and_run(lambda s, d=bad_desc: s["languages"]["ar-EG"].__setitem__("description", d))
            self.assertEqual(proc.returncode, 1, bad_desc)
            self.assertIn("not Arabic-first", proc.stdout)
        proc_t, _ = self._write_spec_and_run(lambda s: s["languages"]["ar-EG"].__setitem__("title", "Latin عنوان"))
        self.assertEqual(proc_t.returncode, 1)
        self.assertIn("title line is not Arabic-first", proc_t.stdout)
        proc_ok, _ = self._write_spec_and_run(lambda s: s["languages"]["ar-EG"].__setitem__("description", "مرحبا ChaosEngine"))
        self.assertEqual(proc_ok.returncode, 0, proc_ok.stdout + proc_ok.stderr)

    def test_spec_read_parse_and_root_errors_fail_cleanly(self) -> None:
        import subprocess
        import sys
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            out_p = root / "out.json"
            missing = subprocess.run([sys.executable, str(_compat_build_metadata()), "--spec", str(root / "nope.json"), "--out", str(out_p)], capture_output=True, text=True, timeout=30)
            self.assertEqual(missing.returncode, 1)
            self.assertIn("FAIL spec read/parse error", missing.stdout)
            self.assertNotIn("Traceback", missing.stderr)
            for name, raw in (("bad_utf8.json", b"\xff\xfe{"), ("bad.json", b"{"), ("list.json", b"[]"), ("str.json", b'"hi"')):
                sp = root / name
                sp.write_bytes(raw)
                p = subprocess.run([sys.executable, str(_compat_build_metadata()), "--spec", str(sp), "--out", str(out_p)], capture_output=True, text=True, timeout=30)
                self.assertEqual(p.returncode, 1, name)
                self.assertIn("FAIL spec ", p.stdout, name)
                self.assertNotIn("Traceback", p.stderr, name)

    def test_trailing_newline_chapter_and_non_list_chapters_and_extra_element(self) -> None:
        for bad_ch in (
            [["0:00\n", "Intro"], ["0:20", "Mid"], ["0:40", "End"]],
            [[0, "Intro"], ["0:20", "Mid"], ["0:40", "End"]],
            [[True, "Intro"], ["0:20", "Mid"], ["0:40", "End"]],
            [["0:00", "Intro", "extra"], ["0:20", "Mid"], ["0:40", "End"]],
            "0:00 Intro",
        ):
            proc, _ = self._write_spec_and_run(lambda s, c=bad_ch: s.__setitem__("chapters", c))
            self.assertEqual(proc.returncode, 1, bad_ch)
            self.assertIn("FAIL chapters", proc.stdout)
            self.assertNotIn("Traceback", proc.stderr)

    def test_made_for_kids_true_note_matches_value_and_invalid_optional_fields(self) -> None:
        proc_t, data_t = self._write_spec_and_run(lambda s: s.__setitem__("made_for_kids", True))
        self.assertEqual(proc_t.returncode, 0, proc_t.stdout + proc_t.stderr)
        assert data_t is not None
        self.assertIn("made_for_kids=true", data_t["note"])
        self.assertIn("declarations.made_for_kids.value='yes'", data_t["note"])
        for field, val in (("altered_or_synthetic_content", "false"), ("visibility", "bogus"), ("default_language", "")):
            proc_b, _ = self._write_spec_and_run(lambda s, k=field, v=val: s.__setitem__(k, v))
            self.assertEqual(proc_b.returncode, 1, (field, val))
            self.assertIn(f"FAIL {field}", proc_b.stdout)
            self.assertNotIn("Traceback", proc_b.stderr)

    def test_files_reject_abs_traversal_and_nul(self) -> None:
        for bad_rel in ("/etc/passwd", "../outside.mp4", "bad\x00.mp4"):
            proc, _ = self._write_spec_and_run(lambda s, r=bad_rel: s["files"].__setitem__("extra", r))
            self.assertEqual(proc.returncode, 1, bad_rel)
            self.assertIn("FAIL files.extra", proc.stdout)
            self.assertNotIn("Traceback", proc.stderr)

    def test_unicode_digits_chapter_rejected(self) -> None:
        bad_ch = [["٠:٠٠", "Intro"], ["٠:٢٠", "Mid"], ["٠:٤٠", "End"]]
        proc, _ = self._write_spec_and_run(lambda s: s.__setitem__("chapters", bad_ch))
        self.assertEqual(proc.returncode, 1)
        self.assertIn("FAIL chapters", proc.stdout)
        self.assertNotIn("Traceback", proc.stderr)

    def test_lone_surrogate_does_not_truncate_existing_output(self) -> None:
        import json
        import subprocess
        import sys
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "video.mp4").write_bytes(b"ok")
            spec_p = root / "spec.json"
            out_p = root / "out.json"
            out_p.write_text('{"keep": true}\n', encoding="utf-8")
            spec = {
                "languages": {
                    "en": {"title": "OK \ud800", "description": "Valid desc"},
                    "ar-EG": {"title": "تجربة", "description": "وصف بالعربي"},
                },
                "tags": ["Automatest"],
                "chapters": [["0:00", "Intro"], ["0:20", "Mid"], ["0:40", "End"]],
                "files": {"video": "video.mp4"},
            }
            spec_p.write_text(json.dumps(spec), encoding="utf-8")
            proc = subprocess.run(
                [sys.executable, str(_compat_build_metadata()), "--spec", str(spec_p), "--out", str(out_p)],
                capture_output=True, text=True, timeout=30,
            )
            self.assertEqual(proc.returncode, 1)
            self.assertIn("FAIL output write error", proc.stdout)
            self.assertEqual(out_p.read_text(encoding="utf-8"), '{"keep": true}\n')


if __name__ == "__main__":
    unittest.main()
