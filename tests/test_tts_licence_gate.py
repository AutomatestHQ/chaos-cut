#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""TTS/ASR/diarization licence and dataset_provenance gate tests (#193)."""
from __future__ import annotations

import datetime as dt
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "scripts" / "setup"))
import _verify as V  # noqa: E402
import check_ab_policy as C  # noqa: E402

TODAY = dt.date(2026, 12, 20)
AUDIOSEAL_EVAL = REPO_ROOT / "docs" / "setup" / "AUDIOSEAL_EVAL.md"
EXPECTED_SPEECH_IDS = {
    "faster-whisper-large-v3",
    "faster-whisper-medium",
    "faster-whisper-small",
    "faster-whisper-large-v3-turbo",
    "wav2vec2-xlsr-53-arabic",
    "wav2vec2-base-960h",
    "chatterbox-nano",
    "ecapa-voxceleb",
}


def _model_entry(eid: str, **kw) -> dict:
    e = {
        "id": eid,
        "kind": "hf",
        "repo": f"org/{eid}",
        "revision": "a" * 40,
        "licence": "Apache-2.0",
        "weights_licence": "Apache-2.0",
        "dataset_provenance": "Common Voice 6.1 (CC0-1.0)",
        "profiles": ["extras"],
        "role": "TTS synthesis candidate",
        "files": [{"path": "model.bin", "url": "https://example.com/model.bin", "sha256": "11" * 32}],
        "verification": "unverified",
        "verified_at": "2026-12-20",
        "verified_by": "test",
        "verified_on": "box",
        "evidence": "pinned-from-test-2026-12-20",
    }
    e.update(kw)
    return e


def _run_cli_on_temp_lock(models: list[dict]) -> tuple[int, list[str]]:
    with tempfile.TemporaryDirectory(dir=REPO_ROOT) as td:
        root = Path(td)
        (root / "docs" / "setup").mkdir(parents=True)
        (root / "docs" / "setup" / "models.lock.json").write_text(
            json.dumps({"models": models, "binaries": [], "fonts": []}),
            encoding="utf-8",
        )
        (root / "docs" / "setup" / "dependencies.json").write_text(
            json.dumps({"items": []}),
            encoding="utf-8",
        )
        subprocess.run(["git", "init", "-q"], cwd=root, check=True)
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "add", "."], cwd=root, check=True)
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "base"], cwd=root, check=True)
        base = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=root, capture_output=True, text=True, check=True
        ).stdout.strip()
        logs: list[str] = []
        rc = C.run(base, TODAY, root, logs.append)
        return rc, logs


class TestTtsLicenceGate(unittest.TestCase):
    def test_real_models_lock_passes_and_covers_all_speech_models(self) -> None:
        entries, _, errs = V.load_state(V.Source(None, REPO_ROOT))
        self.assertEqual(errs, [])
        self.assertEqual(C.check_speech_model_licences(entries), [])
        seen = {
            rec["id"]
            for rec in entries.values()
            if C.is_speech_model_entry(rec.get("file"), rec.get("entry"))
        }
        self.assertEqual(seen, EXPECTED_SPEECH_IDS)
        for eid in EXPECTED_SPEECH_IDS:
            entry = entries[f"docs/setup/models.lock.json::{eid}"]["entry"]
            self.assertTrue(entry.get("weights_licence"), msg=f"{eid} missing weights_licence")
            self.assertTrue(entry.get("dataset_provenance"), msg=f"{eid} missing dataset_provenance")

    def test_omnivoice_cc_by_nc_rejected_even_with_apache_code(self) -> None:
        omnivoice = _model_entry(
            "omnivoice",
            repo="k2-fsa/OmniVoice",
            licence="Apache-2.0",
            weights_licence="CC-BY-NC-4.0",
            dataset_provenance="Emilia (mixed YouTube speech)",
            role="zero-shot TTS voice clone",
            opt_in_flag="--experimental-ab",
        )
        errs = C.validate_speech_model_entry("docs/setup/models.lock.json::omnivoice", omnivoice)
        self.assertTrue(any("CC-BY-NC-4.0" in e and "weights_licence" in e for e in errs), errs)
        rc, logs = _run_cli_on_temp_lock([omnivoice])
        self.assertEqual(rc, 1, logs)
        self.assertTrue(any("omnivoice" in x and "CC-BY-NC-4.0" in x for x in logs), logs)

    def test_non_commercial_and_agpl_fail_closed(self) -> None:
        cases = [
            (
                "nc-bare",
                _model_entry("nc-bare", weights_licence="CC-BY-NC", role="ASR model"),
                "CC-BY-NC",
            ),
            (
                "nc-prose",
                _model_entry("nc-prose", weights_licence="MIT", dataset_provenance="non-commercial research corpus", role="TTS model"),
                "non-commercial",
            ),
            (
                "agpl-code",
                _model_entry("agpl-code", licence="AGPL-3.0-only", weights_licence="MIT", role="speaker diarization"),
                "AGPL-3.0-only",
            ),
            (
                "agpl-copied-field",
                _model_entry("agpl-copied-field", licence="MIT", code_licence="AGPL-3.0", weights_licence="MIT", role="TTS model"),
                "AGPL-3.0",
            ),
            (
                "gpl-weights",
                _model_entry("gpl-weights", licence="MIT", weights_licence="GPL-3.0", role="ASR model"),
                "GPL-3.0",
            ),
        ]
        for label, entry, expected in cases:
            with self.subTest(label=label):
                rc, logs = _run_cli_on_temp_lock([entry])
                self.assertEqual(rc, 1, logs)
                self.assertTrue(any(expected in line for line in logs), logs)

    def test_missing_or_placeholder_provenance_and_weights_licence_fail_closed(self) -> None:
        bad_values = [None, "", "   ", "TBD", "unknown", "unverified", "N/A", "NOASSERTION"]
        for bad in bad_values:
            with self.subTest(field="dataset_provenance", value=bad):
                e = _model_entry("tts-no-dp", dataset_provenance=bad)
                errs = C.validate_speech_model_entry("k", e)
                self.assertTrue(any("dataset_provenance" in x for x in errs), errs)
            with self.subTest(field="weights_licence", value=bad):
                e = _model_entry("tts-no-wl", weights_licence=bad)
                errs = C.validate_speech_model_entry("k", e)
                self.assertTrue(any("weights_licence" in x for x in errs), errs)

        missing_dp = _model_entry("diar-missing-dp", role="speaker diarization")
        missing_dp.pop("dataset_provenance")
        rc, logs = _run_cli_on_temp_lock([missing_dp])
        self.assertEqual(rc, 1, logs)
        self.assertTrue(any("missing or placeholder dataset_provenance" in x for x in logs), logs)

    def test_permissive_licences_with_documented_provenance_pass(self) -> None:
        models = [
            _model_entry("tts-apache", licence="Apache-2.0", weights_licence="Apache-2.0", dataset_provenance="Common Voice (CC0-1.0)"),
            _model_entry("asr-mit", licence="MIT", weights_licence="MIT", role="ASR model", dataset_provenance="LibriSpeech 960h (CC BY 4.0); no CC-BY-NC data"),
            _model_entry("diar-cc0", licence="CC0-1.0", weights_licence="CC0-1.0", role="speaker diarization", dataset_provenance="CC0-1.0 public domain speech"),
            _model_entry("tool-lgpl", licence="LGPL-2.1", weights_licence="Apache-2.0", role="ASR helper", dataset_provenance="LibriSpeech (CC BY 4.0)"),
        ]
        rc, logs = _run_cli_on_temp_lock(models)
        self.assertEqual(rc, 0, logs)

    def test_non_speech_model_not_gated_by_speech_check(self) -> None:
        upscaler = _model_entry("retro-upscaler", role="retro image upscaler", licence="CC0-1.0")
        upscaler.pop("weights_licence")
        upscaler.pop("dataset_provenance")
        rc, logs = _run_cli_on_temp_lock([upscaler])
        self.assertEqual(rc, 0, logs)

    def test_audioseal_eval_doc_hygiene(self) -> None:
        txt = AUDIOSEAL_EVAL.read_text(encoding="utf-8")
        self.assertNotIn("\u2014", txt)
        self.assertIn("MIT", txt)
        self.assertIn("opt-in", txt.lower())
        self.assertIn("2026-12-15", txt)
        self.assertIn("not installed", txt.lower())

    def test_wave3_r1_licence_bypass_regressions(self) -> None:
        # Underscore IDs/repos and silero-vad must be detected as speech entries.
        self.assertTrue(C.is_speech_model_entry("docs/setup/models.lock.json", {"id": "my_tts_model", "role": "model"}))
        self.assertTrue(C.is_speech_model_entry("docs/setup/models.lock.json", {"id": "faster_whisper_custom", "role": "model"}))
        self.assertTrue(C.is_speech_model_entry("docs/setup/models.lock.json", {"id": "silero-vad", "role": "voice activity"}))
        # CC-BY-4.0-NC, leading placeholders, and sole-value "zero AGPL" must fail closed.
        for bad_wl in ("CC-BY-4.0-NC", "zero AGPL", "no AGPL", "pending", "TBD - verify"):
            with self.subTest(weights_licence=bad_wl):
                e = _model_entry("my_tts_model", weights_licence=bad_wl)
                self.assertTrue(C.validate_speech_model_entry("k", e), f"should block {bad_wl!r}")
        for bad_dp in ("pending review", "TBD - verify", "CC-BY-4.0-NC"):
            with self.subTest(dataset_provenance=bad_dp):
                e = _model_entry("my_tts_model", dataset_provenance=bad_dp)
                self.assertTrue(C.validate_speech_model_entry("k", e), f"should block {bad_dp!r}")

    def test_speech_aliases_and_prose_licences_fail_closed(self) -> None:
        cases = [
            _model_entry("nano-voice", role="text-to-speech synthesis", weights_licence="CC-BY-NC-4.0"),
            _model_entry("omnivoice2", role="model", weights_licence="CC-BY-NC-4.0"),
            _model_entry("whisperx", role="model", weights_licence="CC-BY-NC-4.0"),
            _model_entry("prose-gpl", role="TTS model", weights_licence="GNU General Public License v3"),
            _model_entry("prose-agpl", role="ASR model", licence="Affero General Public License", weights_licence="MIT"),
            _model_entry("polyform", role="TTS model", weights_licence="PolyForm-NC-1.0.0"),
        ]
        for entry in cases:
            with self.subTest(eid=entry["id"]):
                self.assertTrue(C.is_speech_model_entry("docs/setup/models.lock.json", entry), entry["id"])
                rc, logs = _run_cli_on_temp_lock([entry])
                self.assertEqual(rc, 1, logs)
        skipped = _model_entry("whisperx-na", role="model", weights_licence="CC-BY-NC-4.0", verification="n/a")
        rc, logs = _run_cli_on_temp_lock([skipped])
        self.assertEqual(rc, 1, logs)
        self.assertTrue(any("CC-BY-NC-4.0" in line for line in logs), logs)


if __name__ == "__main__":
    unittest.main()
