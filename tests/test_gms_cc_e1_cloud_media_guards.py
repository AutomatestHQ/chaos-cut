"""Issue 257: cloud-media preflight, UTF-8 word offsets, lyria-4 metadata, C2PA provenance."""
from __future__ import annotations

import datetime as dt
import importlib.util
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "shared/scripts"))
sys.path.insert(0, str(ROOT / "skills/publish-gate/scripts"))

import cloud_media_preflight as pre  # noqa: E402
import generate_cybernetic_zen_bgm as bgm  # noqa: E402
import house_standards  # noqa: E402
import utf8_word_offsets as offsets  # noqa: E402
import validate_licences as licences  # noqa: E402


def _ffmpeg_clip(path: Path, *, seconds: float = 12.0, audio: bool = True, color: str = "blue") -> None:
    cmd = [
        "ffmpeg", "-nostdin", "-y", "-f", "lavfi",
        "-i", f"color=c={color}:s=64x64:d={seconds}:r=10",
    ]
    if audio:
        cmd += ["-f", "lavfi", "-i", f"sine=f=440:d={seconds}", "-shortest"]
    cmd += ["-pix_fmt", "yuv420p", str(path)]
    subprocess.run(cmd, check=True, capture_output=True)


def _html_error_page() -> str:
    lt, gt = chr(60), chr(62)
    return (
        f"{lt}!DOCTYPE html{gt}{lt}html{gt}{lt}title{gt}Bad Gateway{lt}/title{gt}"
        f"{lt}body{gt}trace{lt}/body{gt}{lt}/html{gt}"
    )


class CloudMediaPreflightTests(unittest.TestCase):
    def test_extend_over_10s_is_rejected(self) -> None:
        with self.assertRaises(pre.PreflightError) as ctx:
            pre.check_duration("extend", 10.1)
        self.assertIn("outside 3-10s", str(ctx.exception))

    def test_transition_under_3s_is_rejected(self) -> None:
        with self.assertRaises(pre.PreflightError):
            pre.check_duration("transition", 2.9)

    def test_last_trim_uses_caller_duration(self) -> None:
        self.assertEqual(pre.last_trim_start(18.0, 6.0), 12.0)
        self.assertEqual(pre.last_trim_start(4.0, 6.0), 0.0)

    def test_strip_audio_removes_stream(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "in.mp4"
            dst = Path(td) / "out.mp4"
            _ffmpeg_clip(src, seconds=3.0, audio=True)
            self.assertTrue(pre.probe_media(src)["has_audio"])
            pre.strip_audio(src, dst)
            self.assertFalse(pre.probe_media(dst)["has_audio"])

    def test_dynamic_last_trim_duration(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "in.mp4"
            dst = Path(td) / "tail.mp4"
            _ffmpeg_clip(src, seconds=12.0, audio=False)
            pre.trim_last(src, dst, 6.0)
            info = pre.probe_media(dst)
            self.assertAlmostEqual(info["duration_s"], 6.0, delta=0.35)

    def test_image_refs_omit_task_on_extend(self) -> None:
        payload = pre.extension_request(duration_s=6.0, image_refs=["style.png"], task="extend")
        self.assertNotIn("task", payload)
        self.assertEqual(payload["image_refs"], ["style.png"])

    def test_restricted_region_blocks_upload(self) -> None:
        with self.assertRaises(pre.PreflightError):
            pre.check_region("DE", upload=True)
        pre.check_region("EG", upload=True)

    def test_seven_class_secret_redaction(self) -> None:
        fake_key = "AI" + "za" + ("A" * 35)
        raw = (
            "key " + fake_key + " "
            "sess AQ.abcDEF_123 "
            "oauth ya29.a0AfB_byC "
            "Authorization: Bearer abc.def.ghi "
            "https://example.test/v1?api_key=supersecret&x=1 "
            "upstream 10.0.0.8 and svc.internal"
        )
        scrubbed = pre.scrub_sensitive_error(raw)
        self.assertNotIn("AIza", scrubbed)
        self.assertNotIn("AQ.abc", scrubbed)
        self.assertNotIn("ya29.", scrubbed)
        self.assertNotIn("abc.def.ghi", scrubbed)
        self.assertNotIn("supersecret", scrubbed)
        self.assertNotIn("10.0.0.8", scrubbed)
        self.assertNotIn("svc.internal", scrubbed)
        html = pre.scrub_sensitive_error(_html_error_page())
        self.assertNotIn(chr(60) + "html", html.lower())
        self.assertIn("Bad Gateway", html)

    def test_loop_plate_first_and_last_frames_match(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "loop.mp4"
            _ffmpeg_clip(src, seconds=3.0, audio=False, color="blue")
            self.assertTrue(pre.frames_match(src))

    def test_cli_rejects_extend_over_10s(self) -> None:
        rc = pre.main(["--mode", "extend", "--duration", "12", "--json"])
        self.assertEqual(rc, 1)


class Utf8OffsetTests(unittest.TestCase):
    def test_mixed_arabic_english_byte_span(self) -> None:
        text = "اختبار Selenium جاهز"
        arabic = "اختبار"
        start = 0
        end = len(arabic.encode("utf-8"))
        self.assertEqual(offsets.slice_by_utf8_bytes(text, start, end), arabic)
        self.assertNotEqual(text[start:end], arabic)
        latin_start = len((arabic + " ").encode("utf-8"))
        latin_end = latin_start + len("Selenium".encode("utf-8"))
        self.assertEqual(offsets.slice_by_utf8_bytes(text, latin_start, latin_end), "Selenium")

    def test_split_utf8_sequence_fails(self) -> None:
        text = "مة"
        with self.assertRaises(offsets.OffsetError):
            offsets.utf8_byte_span_to_char_span(text, 1, 2)

    def test_caption_ingest_maps_byte_offsets(self) -> None:
        text = "اختبار Selenium جاهز"
        arabic = "اختبار"
        payload = {
            "text": text,
            "word_info": [
                {"start_byte": 0, "end_byte": len(arabic.encode("utf-8"))},
                {
                    "start_byte": len((arabic + " ").encode("utf-8")),
                    "end_byte": len((arabic + " Selenium").encode("utf-8")),
                },
            ],
        }
        mapped = offsets.ingest_caption_words(payload)
        self.assertEqual(mapped["word_info"][0]["word"], arabic)
        self.assertEqual(mapped["word_info"][1]["word"], "Selenium")

    def test_strict_gpu_refusal_runs_before_faster_whisper_import(self) -> None:
        path = ROOT / "skills/word-captions-arabic-english/scripts/transcribe_words.py"
        spec = importlib.util.spec_from_file_location("transcribe_words_issue_257", path)
        self.assertIsNotNone(spec)
        self.assertIsNotNone(spec.loader)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        env = {k: v for k, v in os.environ.items() if k not in ("CHAOSCUT_ALLOW_CPU_TESTS", "CHAOSCUT_STRICT_GPU")}
        env["CHAOSCUT_STRICT_GPU"] = "1"
        with mock.patch.dict(os.environ, env, clear=True), \
             mock.patch.object(mod, "pick", return_value={"model": "medium", "compute_type": "float32", "device": "cpu", "reason": "no CUDA"}), \
             mock.patch.object(sys, "argv", ["transcribe_words.py", "a.wav", "o.json"]):
            with self.assertRaises(SystemExit) as ctx:
                mod.main()
        self.assertIn("silent CPU fallback", str(ctx.exception))

    def test_explicit_cpu_decodes_before_faster_whisper_import(self) -> None:
        path = ROOT / "skills/word-captions-arabic-english/scripts/transcribe_words.py"
        spec = importlib.util.spec_from_file_location("transcribe_words_issue_257_cpu", path)
        self.assertIsNotNone(spec)
        self.assertIsNotNone(spec.loader)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        with mock.patch.object(mod, "pick", return_value={"model": "medium", "compute_type": "float32", "device": "cpu", "reason": "explicit cpu"}), \
             mock.patch.object(mod, "decode_audio_16k_mono_f32", side_effect=RuntimeError("reached decode")), \
             mock.patch.object(sys, "argv", ["transcribe_words.py", "a.wav", "o.json", "--device=cpu"]):
            with self.assertRaises(RuntimeError) as ctx:
                mod.main()
        self.assertEqual(str(ctx.exception), "reached decode")

    def test_custom_vocabulary_cap(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "vocab.txt"
            path.write_text("\n".join(f"term{i}" for i in range(1001)), encoding="utf-8")
            with self.assertRaises(offsets.OffsetError):
                offsets.load_custom_vocabulary(path)
            path.write_text("Selenium\nWebDriver\nSelenium\n", encoding="utf-8")
            self.assertEqual(offsets.load_custom_vocabulary(path), ["Selenium", "WebDriver"])


class LyriaAndProvenanceTests(unittest.TestCase):
    def test_lyria_prompt_is_lyria_4_instrumental(self) -> None:
        prompt = bgm.compile_lyria_prompt("crystalline-pipeline", duration_s=12.0)
        self.assertEqual(prompt["model"], "lyria-4")
        self.assertTrue(prompt["instrumental_only"])
        self.assertEqual(prompt["channels"], 2)
        self.assertEqual(prompt["sample_rate_hz"], int(house_standards.get("qa_thresholds.audio_sample_rate_hz")))
        self.assertIn("lyria-realtime-exp", prompt["retired_models"])
        self.assertNotIn("lyria-realtime-exp", prompt["prompt"])

    def test_validate_licences_requires_provenance_and_c2pa_original(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            asset = {
                "cloud_generated": True,
                "file": "plate.mp4",
                "source": "lyria-4",
                "provenance_md": "PROVENANCE.md",
                "original_file": "original.bin",
            }
            problems = licences.check_asset(root, asset)
            self.assertTrue(any("PROVENANCE.md" in p for p in problems))
            (root / "PROVENANCE.md").write_text("generator: lyria-4\n", encoding="utf-8")
            (root / "original.bin").write_bytes(b"no credentials here")
            problems = licences.check_asset(root, asset)
            self.assertTrue(any("C2PA" in p for p in problems))
            (root / "original.bin").write_bytes(b"....c2pa-manifest....")
            self.assertEqual(licences.check_asset(root, asset), [])

    def test_publish_gate_fails_cloud_asset_without_provenance(self) -> None:
        import publish_gate  # noqa: E402

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            manifest = {
                "schema": publish_gate.SCHEMA,
                "ai": {
                    "voice_clone": False,
                    "ai_dub": False,
                    "realistic_ai_media": False,
                    "ai_music_main_focus": False,
                    "cloud_media_assets": [{
                        "cloud_generated": True,
                        "file": "plate.mp4",
                        "source": "gemini",
                        "provenance_md": "PROVENANCE.md",
                        "original_file": "original.bin",
                    }],
                },
            }
            gate = publish_gate.Gate(manifest, root, None, "ingest", dt.date.today(), root, None)
            gate.ai_provenance()
            fails = [r for r in gate.results if r["status"] == "FAIL"]
            self.assertTrue(any(r["id"].endswith("cloud_c2pa") for r in fails), gate.results)


class RepoGuardTests(unittest.TestCase):
    def test_remotion_pin_and_no_omg_studio_paths(self) -> None:
        blob = ""
        for path in ROOT.glob("**/package.json"):
            if "node_modules" in path.parts:
                continue
            blob += path.read_text(encoding="utf-8")
        self.assertIn("4.0.550", blob)
        hits = []
        for path in (ROOT / "shared/scripts").glob("*.py"):
            text = path.read_text(encoding="utf-8")
            if "/workspace/omg-studio" in text:
                hits.append(path.name)
        self.assertEqual(hits, [])


if __name__ == "__main__":
    unittest.main()
