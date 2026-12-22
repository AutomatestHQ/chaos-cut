# SPDX-License-Identifier: Apache-2.0
"""Unit tests for skills/voice-clone-lora-training/scripts/curate_bilingual_corpus.py."""
from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
import wave
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / "skills/voice-clone-lora-training/scripts/curate_bilingual_corpus.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("curate_bilingual_corpus", SCRIPT)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def _write_wav(path: Path, seconds: float, rate: int = 16000) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(b"\x00\x00" * int(seconds * rate))


class TestCurateBilingualCorpus(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.mod = _load_module()

    def test_duration_na_raises_value_error(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            m = Path(td) / "bad.jsonl"
            m.write_text(json.dumps({"id": "u1", "audio": "a.wav", "text": "تجربة", "dur_s": "N/A"}) + "\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                self.mod.load_input_rows(m)

            fake_mp3 = Path(td) / "bad.mp3"
            fake_mp3.write_bytes(b"not-audio")
            proc = subprocess.CompletedProcess(["ffprobe"], 0, stdout="N/A\n", stderr="")
            with mock.patch.object(self.mod.subprocess, "run", return_value=proc):
                with self.assertRaises(ValueError):
                    self.mod.probe_duration_s(fake_mp3)

    def test_ar_eg_and_english_only_and_adverb_tanween(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            for name in ("c1.wav", "c2.wav", "c3.wav", "c4.wav"):
                _write_wav(root / name, 5.0)
            rows = [
                {"id": "eg1", "audio": "c1.wav", "text": "إحنا بنجرب API جديدة", "lang": "ar_EG", "dur_s": 5.0, "source": "mic"},
                {"id": "eg2", "audio": "c2.wav", "text": "طبعًا ده مهم جدًا في الشغل", "lang": "ar-eg", "dur_s": 5.0, "source": "mic"},
                {"id": "msa", "audio": "c3.wav", "text": "هذا كتابٌ جديد", "lang": "ar", "dur_s": 5.0, "source": "mic"},
                {"id": "en", "audio": "c4.wav", "text": "Continuous integration saves hours", "lang": "ar", "dur_s": 5.0, "source": "mic"},
            ]
            acc_strict, rep_strict = self.mod.curate_rows(rows, audio_root=root, check_files=True)
            self.assertEqual([r["id"] for r in acc_strict], ["eg1"])
            self.assertEqual(rep_strict["rejected_reasons"]["fusha_tanween_diacritic"], 2)
            self.assertEqual(rep_strict["rejected_reasons"]["missing_arabic_script"], 1)

            acc_relaxed, rep_relaxed = self.mod.curate_rows(
                rows,
                audio_root=root,
                allow_common_adverb_tanween=True,
                allow_english_only=True,
                check_files=True,
            )
            self.assertEqual([r["id"] for r in acc_relaxed], ["eg1", "eg2", "en"])
            self.assertEqual(rep_relaxed["rejected_reasons"], {"fusha_tanween_diacritic": 1})

    def test_traversal_and_is_file_guards(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "clips"
            root.mkdir()
            outside = Path(td) / "outside.wav"
            _write_wav(outside, 5.0)
            link = root / "escape.wav"
            link.symlink_to(outside)
            rows = [
                {"id": "trav", "audio": "../outside.wav", "text": "اختبار", "lang": "ar", "dur_s": 5.0, "source": "mic"},
                {"id": "sym", "audio": "escape.wav", "text": "اختبار", "lang": "ar", "dur_s": 5.0, "source": "mic"},
                {"id": "miss", "audio": "missing.wav", "text": "اختبار", "lang": "ar", "dur_s": 5.0, "source": "mic"},
            ]
            _, rep = self.mod.curate_rows(rows, audio_root=root, check_files=True)
            self.assertEqual(rep["accepted_rows"], 0)
            self.assertEqual(rep["rejected_reasons"]["audio_path_traversal_rejected"], 2)
            self.assertEqual(rep["rejected_reasons"]["missing_or_unreadable_audio"], 1)

    def test_second_asr_agreement_and_stratified_holdout_cli(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            manifest = root / "in.jsonl"
            second = root / "asr2.jsonl"
            out = root / "out"
            in_lines = []
            asr_lines = []
            for i in range(12):
                wav = root / f"u{i:02d}.wav"
                _write_wav(wav, 6.0)
                txt = f"إحنا بنشرح pytest رقم {i}" if i % 2 == 0 else f"الكلام ده سهل ومفيد رقم {i}"
                in_lines.append(json.dumps({"id": f"u{i:02d}", "audio": wav.name, "text": txt, "lang": "ar_eg"}, ensure_ascii=False))
                asr_lines.append(json.dumps({"id": f"u{i:02d}", "text": txt}, ensure_ascii=False))
            _write_wav(root / "bad1.wav", 6.0)
            _write_wav(root / "bad2.wav", 6.0)
            in_lines.append(json.dumps({"id": "bad1", "audio": "bad1.wav", "text": "ده مثال واضح جدا", "lang": "ar"}, ensure_ascii=False))
            asr_lines.append(json.dumps({"id": "bad1", "text": "كلمات مختلفة تماما خالص"}, ensure_ascii=False))
            in_lines.append(json.dumps({"id": "bad2", "audio": "bad2.wav", "text": "مفيش مطابقة", "lang": "ar"}, ensure_ascii=False))
            manifest.write_text("\n".join(in_lines) + "\n", encoding="utf-8")
            second.write_text("\n".join(asr_lines) + "\n", encoding="utf-8")

            rc = self.mod.main([
                "--input", str(manifest),
                "--out-dir", str(out),
                "--audio-root", str(root),
                "--check-files",
                "--second-asr-jsonl", str(second),
                "--holdout-count", "4",
                "--require-holdout",
            ])
            self.assertEqual(rc, 0)
            rep = json.loads((out / "curation_report.json").read_text(encoding="utf-8"))
            self.assertEqual(rep["accepted_rows"], 12)
            self.assertEqual(rep["rejected_reasons"]["second_asr_mismatch"], 1)
            self.assertEqual(rep["rejected_reasons"]["second_asr_missing"], 1)
            self.assertEqual(rep["splits"]["holdout_n"], 4)
            self.assertGreaterEqual(rep["splits"]["holdout_code_switched_n"], 1)

            rc_fail = self.mod.main([
                "--input", str(manifest),
                "--out-dir", str(out / "empty_h"),
                "--audio-root", str(root),
                "--holdout-count", "0",
                "--require-holdout",
            ])
            self.assertEqual(rc_fail, 2)
            self.assertFalse((out / "empty_h" / "train.jsonl").exists())
            self.assertTrue((out / "empty_h" / "curation_report.json").exists())

    def test_hardening_edge_cases(self) -> None:
        # Uniform holdout cap preserves train/val on small corpus (n=9, holdout_count=8)
        rows9 = [{"id": f"r{i}", "audio": f"r{i}.wav", "text": "تجربة pytest" if i % 2 == 0 else "تجربة عربية", "lang": "ar", "dur_s": 5.0, "source": "mic"} for i in range(9)]
        acc9, _ = self.mod.curate_rows(rows9)
        tr9, va9, ho9 = self.mod.split_deterministic(acc9, holdout_count=8)
        self.assertEqual(len(ho9), 3)
        self.assertEqual(len(tr9) + len(va9), 6)

        # second_asr id collision blocked when audio differs; pipe delimiter rejected
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            m = root / "m.jsonl"
            m.write_text(
                json.dumps({"id": "utt_0001", "audio": "a.wav", "text": "مرحبا", "dur_s": None, "duration": 5.0}) + "\n"
                + json.dumps({"id": "badpipe", "audio": "b.wav", "text": "كلام|خطير", "dur_s": 5.0}) + "\n",
                encoding="utf-8",
            )
            loaded = self.mod.load_input_rows(m)
            self.assertEqual(loaded[0]["dur_s"], 5.0)
            second = {"id:utt_0001": {"text": "مرحبا", "audio": "other.wav"}}
            _, rep = self.mod.curate_rows(loaded, second_asr=second)
            self.assertEqual(rep["rejected_reasons"]["second_asr_missing"], 1)
            self.assertEqual(rep["rejected_reasons"]["unsafe_meta_delimiter"], 1)

            # Corrupt ffprobe output rejected in curate_rows without aborting batch
            bad = root / "corrupt.mp3"
            bad.write_bytes(b"bad")
            _write_wav(root / "good.wav", 5.0)
            proc = subprocess.CompletedProcess(["ffprobe"], 0, stdout="N/A\n", stderr="")
            with mock.patch.object(self.mod.subprocess, "run", return_value=proc):
                acc_b, rep_b = self.mod.curate_rows([
                    {"id": "c1", "audio": "corrupt.mp3", "text": "ملف تالف", "lang": "ar", "dur_s": 0.0, "source": "mic"},
                    {"id": "g1", "audio": "good.wav", "text": "ملف سليم", "lang": "ar", "dur_s": 0.0, "source": "mic"},
                ], audio_root=root, check_files=True)
            self.assertEqual([r["id"] for r in acc_b], ["g1"])
            self.assertEqual(rep_b["rejected_reasons"]["missing_or_unreadable_audio"], 1)

            # Invalid CLI bounds exit 2
            self.assertEqual(self.mod.main(["--input", str(m), "--out-dir", str(root / "o"), "--min-s", "8", "--max-s", "4"]), 2)

            # Whitespace audio and root "." rejected
            _, rep_ws = self.mod.curate_rows([
                {"id": "ws", "audio": "   ", "text": "نص", "dur_s": 5.0, "source": "mic"},
                {"id": "dot", "audio": ".", "text": "نص", "dur_s": 5.0, "source": "mic"},
            ], audio_root=root)
            self.assertEqual(rep_ws["rejected_reasons"]["missing_or_unreadable_audio"], 2)


if __name__ == "__main__":
    unittest.main()
