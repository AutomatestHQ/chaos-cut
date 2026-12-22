#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Regression & unit tests for Backlog Mega PR (Issues #44, #48, #50, #51, #52, #53, #54)."""
from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import math
import sys
import tempfile
import unittest
import wave
import zipfile
from pathlib import Path
from unittest import mock

import numpy as np
from PIL import Image, ImageFont

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "shared/scripts"))
sys.path.insert(0, str(REPO_ROOT / "skills/brand-kit-manifest/scripts"))
sys.path.insert(0, str(REPO_ROOT / "skills/transcription/scripts"))
sys.path.insert(0, str(REPO_ROOT / "scripts/setup"))

import brand_isolation_check as bic  # noqa: E402
import generate_cybernetic_zen_bgm as bgm  # noqa: E402
import normalize_words as nw  # noqa: E402
import sync_official_logos as sync_logos  # noqa: E402
import text_layout as tl  # noqa: E402
import validate_episode_pack_completeness as pack_val  # noqa: E402


def _write_pcm_wav(path: Path, channels: int, duration_s: float = 0.05, sr: int = 16000) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    n = int(sr * duration_s)
    samples = np.zeros((n, channels), dtype=np.int16)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(samples.tobytes())


def _write_rgba_png(path: Path, size: tuple[int, int]) -> bytes:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGBA", size, (7, 22, 44, 255)).save(path)
    return path.read_bytes()


class TestHyphenMergeAndAsrReconciliationIssue51(unittest.TestCase):
    def test_merge_hyphenated_tokens_leading_trailing_and_boundary(self) -> None:
        words = [
            {"word": "-", "start": 0.0, "end": 0.1, "prob": 0.5},
            {"word": "one", "start": 0.2, "end": 0.4, "prob": 0.9},
            {"word": "-time", "start": 0.4, "end": 0.7, "prob": 0.8},
            {"word": "zero-", "start": 0.8, "end": 1.0, "prob": 0.95},
            {"word": "flake", "start": 1.0, "end": 1.3, "prob": 0.7},
            {"word": "re", "start": 1.4, "end": 1.5, "prob": 0.9},
            {"word": "-", "start": 1.5, "end": 1.55, "prob": 0.6},
            {"word": "run", "start": 1.55, "end": 1.8, "prob": 0.85},
        ]
        merged = nw.merge_hyphenated_tokens(words)
        self.assertEqual([w["word"] for w in merged], ["-", "one-time", "zero-flake", "re-run"])
        self.assertEqual(merged[1]["start"], 0.2)
        self.assertEqual(merged[1]["end"], 0.7)
        self.assertAlmostEqual(merged[1]["prob"], 0.8)
        self.assertEqual(merged[1]["src"], "hyphen_merge")
        self.assertEqual(nw.merge_hyphenated_tokens([]), [])

    def test_reconcile_asr_verbatim_keeps_spoken_and_emits_display_overrides(self) -> None:
        raw = [
            {"word": "Never", "start": 0.0, "end": 0.3, "prob": 0.9},
            {"word": "run", "start": 0.3, "end": 0.5, "prob": 0.9},
            {"word": "R", "start": 0.5, "end": 0.65, "prob": 0.8},
            {"word": "M", "start": 0.65, "end": 0.8, "prob": 0.8},
            {"word": "R", "start": 0.8, "end": 0.95, "prob": 0.8},
            {"word": "F", "start": 0.95, "end": 1.1, "prob": 0.8},
        ]
        reconciliations = [{"spoken": "R M R F", "display": "rm -rf", "kind": "cli"}]
        out_words, _ = nw.normalise(raw, reconciliations=reconciliations)
        self.assertEqual([w["word"] for w in out_words], ["Never", "run", "R", "M", "R", "F"])
        _, overrides = nw.reconcile_asr_verbatim_vs_display(out_words, reconciliations)
        self.assertEqual(len(overrides), 1)
        self.assertEqual(overrides[0]["display"], "rm -rf")
        self.assertEqual(overrides[0]["word_indices"], [2, 3, 4, 5])
        self.assertEqual(overrides[0]["t0"], 0.5)
        self.assertEqual(overrides[0]["t1"], 1.1)


class TestTextWrappingAndOverflowIssue52(unittest.TestCase):
    def setUp(self) -> None:
        self.font = ImageFont.load_default()

    def test_wrap_text_and_overflow_guard(self) -> None:
        long_text = "ChaosEngine enforces deterministic zero-flake verification across every coding agent harness"
        wrapped = tl.wrap_text_to_width(long_text, self.font, max_w=160)
        self.assertGreater(len(wrapped), 2)
        ok_rep = tl.check_text_container_overflow(wrapped, self.font, container_w=180, pad_x=10)
        self.assertTrue(ok_rep["ok"], ok_rep)
        self.assertLessEqual(ok_rep["max_line_w"], 160)

        bad_rep = tl.check_text_container_overflow([long_text], self.font, container_w=180, pad_x=10)
        self.assertFalse(bad_rep["ok"])
        self.assertGreater(bad_rep["overflows"][0]["overflow_px"], 0)

    def test_wrap_splits_single_oversized_token_and_validates_bounds(self) -> None:
        tok = "SuperLongContinuousIdentifierWithoutSpaces123456"
        wrapped = tl.wrap_text_to_width(tok, self.font, max_w=70)
        self.assertGreater(len(wrapped), 1)
        self.assertEqual("".join(wrapped), tok)
        with self.assertRaises(ValueError):
            tl.wrap_text_to_width(tok, self.font, max_w=0)
        with self.assertRaises(ValueError):
            tl.wrap_text_to_width("one two three four", self.font, max_w=40, max_lines=1)
        with self.assertRaises(ValueError):
            tl.check_text_container_overflow(["hi"], self.font, container_w=20, pad_x=10)

    def test_wrap_text_and_overflow_rtl_arabic_with_inline_ltr(self) -> None:
        try:
            tl.require_raqm()
        except Exception:
            self.skipTest("Pillow without libraqm")
        ar_font_path = REPO_ROOT / "shared/fonts/IBMPlexSansArabic-Regular.ttf"
        if not ar_font_path.is_file():
            self.skipTest("Arabic font not available")
        ar_font = ImageFont.truetype(str(ar_font_path), 36)
        rtl_text = "ازاي تمنع flaky tests في CI/CD pipeline مع ChaosEngine من غير صداع"
        wrapped = tl.wrap_text_to_width(rtl_text, ar_font, max_w=320, direction="rtl")
        self.assertGreater(len(wrapped), 1)
        self.assertEqual(" ".join(wrapped), rtl_text)
        self.assertTrue(any("flaky" in ln or "CI/CD" in ln for ln in wrapped))
        ok_rep = tl.check_text_container_overflow(wrapped, ar_font, container_w=340, pad_x=10, direction="rtl")
        self.assertTrue(ok_rep["ok"], ok_rep)
        self.assertLessEqual(ok_rep["max_line_w"], 320)
        bad_rep = tl.check_text_container_overflow([rtl_text], ar_font, container_w=340, pad_x=10, direction="rtl")
        self.assertFalse(bad_rep["ok"])
        self.assertGreater(bad_rep["overflows"][0]["overflow_px"], 0)


class TestRepoHygieneIssue53(unittest.TestCase):
    def test_private_media_regex_ignores_ooxml_but_flags_os_mounts(self) -> None:
        spec = importlib.util.spec_from_file_location("test_repo_hygiene_mod", REPO_ROOT / "tests/test_repo_hygiene.py")
        assert spec and spec.loader
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)

        ooxml_path = "ppt" + "/" + "media/image3.png"
        os_mount = "/" + "media/alice/data/file.mp4"
        self.assertIsNone(mod.PRIVATE_MEDIA_RE.search(ooxml_path))
        self.assertIsNotNone(mod.PRIVATE_MEDIA_RE.search(os_mount))


class TestBrandIsolationAndBgmAndPackIssue48(unittest.TestCase):
    def test_brand_isolation_strips_negative_keys_and_catches_real_leaks(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            kit = Path(td) / "brand-kit.json"
            kit.write_text(
                json.dumps(
                    {
                        "brand": {"name": "Automatest", "shortName": "Automatest"},
                        "forbidden_cross_brand": ["pixel_companion", "omg"],
                        "colors": {"primary": "#0060A8"},
                    }
                ),
                encoding="utf-8",
            )
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc_warn = bic.main(["--allow", "automatest", str(kit)])
            self.assertEqual(rc_warn, 0, buf.getvalue())
            self.assertIn("WARN", buf.getvalue())

            buf_strict = io.StringIO()
            with contextlib.redirect_stdout(buf_strict):
                rc_strict = bic.main(["--allow", "automatest", "--strict-positive-manifests", str(kit)])
            self.assertEqual(rc_strict, 1)

            bad_kit = Path(td) / "bad-kit.json"
            bad_kit.write_text(json.dumps({"brand": {"name": "Automatest"}, "mascot": "pixel_companion"}), encoding="utf-8")
            with contextlib.redirect_stdout(io.StringIO()):
                rc_bad = bic.main(["--allow", "automatest", str(bad_kit)])
            self.assertEqual(rc_bad, 1)

    def test_cybernetic_zen_bgm_all_archetypes_lyria_and_dry_run(self) -> None:
        for arch in bgm.ARCHETYPE_META:
            prompt_obj = bgm.compile_lyria_prompt(arch, duration_s=43.5, pivot_s=18.0, topic="ChaosEngine")
            self.assertEqual(prompt_obj["archetype"], arch)
            self.assertIn("1.2-3.8", prompt_obj["prompt"])
        stereo = bgm.synthesize_cybernetic_zen(duration_s=0.4, archetype="crystalline-pipeline", sr=16000)
        self.assertEqual(stereo.shape, (6400, 2))
        self.assertGreater(float(np.max(np.abs(stereo))), 0.05)

        with tempfile.TemporaryDirectory() as td, contextlib.redirect_stdout(io.StringIO()) as out:
            rc = bgm.main(["--out-dir", td, "--dry-run", "--short-duration-s", "43.5", "--full-duration-s", "90.0"])
        self.assertEqual(rc, 0)
        rep = json.loads(out.getvalue())
        self.assertTrue(rep["dry_run"])
        self.assertEqual(rep["short_master"]["target_lufs"], bgm.house_standards.get("bgm.under_voice_lufs"))

    def test_episode_pack_completeness_validator(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            pack = Path(td) / "ep"
            (pack / "audio").mkdir(parents=True)
            _write_pcm_wav(pack / "audio/glass_and_gravity.wav", 2, sr=48000)
            _write_rgba_png(pack / "characters/anime-presenter/layers/base.png", (2160, 3840))
            (pack / "characters/anime-presenter/manifest.json").write_text(json.dumps({"supersample": 2}), encoding="utf-8")
            (pack / "characters/pixel-owner").mkdir(parents=True)
            (pack / "characters/pixel-owner/manifest.json").write_text(json.dumps({"strip_frames": 6}), encoding="utf-8")

            ok = pack_val.validate_pack(pack)
            self.assertTrue(ok["ok"], ok["errors"])

            (pack / "notes.md").write_text("bad ref: watermarked_img_1234.jpg", encoding="utf-8")
            (pack / "characters/pixel-owner/manifest.json").write_text(json.dumps({"strip_frames": 2}), encoding="utf-8")
            (pack / "avatar_prompt.json").write_text(json.dumps({"prompt": "an android mascot"}), encoding="utf-8")
            (pack / "legacy_all_in_one_v1.zip").write_bytes(b"zip")
            bad = pack_val.validate_pack(pack)
            self.assertFalse(bad["ok"])
            joined = "\n".join(bad["errors"])
            self.assertIn("orphan_token", joined)
            self.assertIn("pixel_sprite", joined)
            self.assertIn("prompt_lint", joined)
            self.assertIn("archive_name", joined)


class TestPptxExtractionIssue44(unittest.TestCase):
    def test_extract_pptx_media_by_spec_ignores_image_index(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            pptx = Path(td) / "brand.pptx"
            other_png = Path(td) / "other.png"
            target_png = Path(td) / "target.png"
            _write_rgba_png(other_png, (100, 100))
            raw = _write_rgba_png(target_png, (320, 44))
            want_sha = sync_logos.sha256_bytes(raw)
            member = "ppt/" + "media/image3.png"
            with zipfile.ZipFile(pptx, "w") as zf:
                zf.write(other_png, "ppt/" + "media/image1.png")
                zf.write(target_png, member)
            out = Path(td) / "wordmark-clean.png"
            res = sync_logos.extract_pptx_media_by_spec(pptx, out, expected_size=(320, 44), expected_sha256=want_sha)
            self.assertEqual(res["member"], member)
            self.assertEqual(out.read_bytes(), raw)

    def test_extract_pptx_media_by_spec_errors_on_ambiguous_size_without_sha256(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            pptx = Path(td) / "brand_dup_size.pptx"
            png_a = Path(td) / "a.png"
            png_b = Path(td) / "b.png"
            Image.new("RGBA", (320, 44), (1, 2, 3, 255)).save(png_a)
            Image.new("RGBA", (320, 44), (4, 5, 6, 255)).save(png_b)
            raw_b = png_b.read_bytes()
            sha_b = sync_logos.sha256_bytes(raw_b)
            with zipfile.ZipFile(pptx, "w") as zf:
                zf.write(png_a, "ppt/" + "media/image1.png")
                zf.write(png_b, "ppt/" + "media/image2.png")
            out = Path(td) / "wordmark-clean.png"
            with self.assertRaises(ValueError):
                sync_logos.extract_pptx_media_by_spec(pptx, out, expected_size=(320, 44))
            res = sync_logos.extract_pptx_media_by_spec(pptx, out, expected_size=(320, 44), expected_sha256=sha_b)
            self.assertEqual(res["member"], "ppt/" + "media/image2.png")
            self.assertEqual(out.read_bytes(), raw_b)


if __name__ == "__main__":
    unittest.main()
