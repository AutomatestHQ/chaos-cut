"""Unit tests for Wave TDV teaching video pipeline fixes (#179)."""
from __future__ import annotations

import hashlib
import json
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

REPO = Path(__file__).resolve().parents[1]
for _p in (
    REPO / "shared/scripts",
    REPO / "shared/scripts/narration_render",
    REPO / "skills/publish-gate/scripts",
    REPO / "skills/video-qa-gate/scripts",
    REPO / "skills/remotion-vertical-short/scripts",
):
    _s = str(_p)
    if _s not in sys.path:
        sys.path.insert(0, _s)

import asr_check  # noqa: E402
import final_asr  # noqa: E402
import gdrive_episode_lifecycle as gd  # noqa: E402
import lint_remotion_templates as lrt  # noqa: E402
import live_demo_hud_and_split_pane_safe_zone as ldh  # noqa: E402
import narr_common as nc  # noqa: E402
import srtlib  # noqa: E402
import stage0_preconform as s0  # noqa: E402
import studio_done_gate_and_qa_tamper_guard as sdg  # noqa: E402
import text_alignment as ta  # noqa: E402
import universal_safegrid_thumbnail_engine as ust  # noqa: E402


class TestTdvTeachingVideoPipelineFixes(unittest.TestCase):
    def test_align_asr_words_to_script_fixes_corruptions_and_zero_dur(self) -> None:
        asr_words = [
            {"word": "clogged", "start": 0.0, "end": 0.0},
            {"word": "and", "start": 0.1, "end": 0.2},
            {"word": "mempalus", "start": 0.2, "end": 0.2},
            {"word": "use", "start": 0.3, "end": 0.45},
            {"word": "non-c", "start": 0.45, "end": 0.6},
        ]
        out = srtlib.align_asr_words_to_script(
            asr_words,
            "Claude and MemPalace use nonce",
            min_word_dur_s=0.040,
            max_chunk_words=8,
        )
        self.assertEqual([w["word"] for w in out], ["Claude", "and", "MemPalace", "use", "nonce"])
        self.assertTrue(all(w["end"] - w["start"] >= 0.0399 for w in out))
        self.assertTrue(all(w["chunk"] == 0 for w in out))
        for prev, curr in zip(out, out[1:]):
            self.assertLessEqual(prev["end"], curr["start"])

    def test_align_asr_words_rejects_invalid_params(self) -> None:
        with self.assertRaises(ValueError):
            srtlib.align_asr_words_to_script([{"word": "hi", "start": 0.0, "end": 0.1}], "hi", min_word_dur_s=0.0)
        with self.assertRaises(ValueError):
            srtlib.align_asr_words_to_script([{"word": "hi", "start": float("nan"), "end": 0.1}], "hi")
        with self.assertRaises(ValueError):
            srtlib.align_asr_words_to_script([{"word": "hi", "start": 1e306, "end": 1e306}], "hi")
        with self.assertRaises(ValueError):
            srtlib.align_asr_words_to_script([{"word": "hi", "start": 1e305, "end": 1e305}], "hi")

    def test_align_asr_words_sentence_period_not_orphaned(self) -> None:
        words = [
            {"word": w, "start": i * 0.2, "end": (i + 1) * 0.2}
            for i, w in enumerate(["I", "built", "ChaosCut", "today.", "Now", "run", "it"])
        ]
        out = srtlib.align_asr_words_to_script(words, "I built ChaosCut today. Now run it", max_chunk_words=4)
        self.assertEqual([(w["word"], w["chunk"]) for w in out[:4]], [("I", 0), ("built", 0), ("ChaosCut", 0), ("today.", 0)])
        self.assertEqual([(w["word"], w["chunk"]) for w in out[4:]], [("Now", 1), ("run", 1), ("it", 1)])

    def test_lexicon_repair_and_aliases(self) -> None:
        rows = nc.load_lexicon()
        by_term = {r["term"]: r for r in rows}
        self.assertNotIn("the owner", by_term)
        self.assertIn("Mohab", by_term)
        self.assertEqual(by_term["Grok"]["apply"], "always")
        self.assertIn("clogged", by_term["Claude"]["asr_aliases"])
        self.assertIn("mempalus", by_term["MemPalace"]["asr_aliases"])
        self.assertIn("codecs", by_term["Codex"]["asr_aliases"])
        self.assertIn("non-c", by_term["nonce"]["asr_aliases"])
        self.assertIn("stailness", by_term["staleness"]["asr_aliases"])
        self.assertIn("agents.mmd", by_term["AGENTS.md"]["asr_aliases"])
        self.assertIn("cloud.md", by_term["CLAUDE.md"]["asr_aliases"])
        self.assertIn("grabs", by_term["greps"]["asr_aliases"])

    def test_asr_check_and_final_asr_fail_closed_gates(self) -> None:
        class _FakeSeg:
            def __init__(self, text: str) -> None:
                self.text = text

        class _FakeWhisper:
            def __init__(self, *args, **kwargs) -> None:
                pass

            def transcribe(self, pcm, **kwargs):
                return ([_FakeSeg("wrong transcript here")], None)

        fake_fw = types.ModuleType("faster_whisper")
        fake_fw.WhisperModel = _FakeWhisper

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            jobs_p = root / "jobs.json"
            jobs_p.write_text(json.dumps({"full": [{"id": "F00", "text": "hello world today"}]}), encoding="utf-8")
            takes_d = root / "takes"
            takes_d.mkdir()
            wav_p = takes_d / "F00_s1.wav"
            wav_p.write_bytes(b"RIFF")
            out_asr = root / "asr.json"
            out_final = root / "final.asr.json"

            with mock.patch.dict(sys.modules, {"faster_whisper": fake_fw}), mock.patch.object(
                nc, "load16", return_value=np.zeros(1600, dtype=np.float32)
            ):
                with mock.patch.object(
                    sys,
                    "argv",
                    [
                        "asr_check.py",
                        "--jobs",
                        str(jobs_p),
                        "--set",
                        "full",
                        "--takes",
                        str(takes_d),
                        "--out",
                        str(out_asr),
                        "--model",
                        "dummy",
                        "--fail-on-diff",
                    ],
                ):
                    self.assertEqual(asr_check.main(), 1)

                with mock.patch.object(
                    sys,
                    "argv",
                    [
                        "final_asr.py",
                        "--wav",
                        str(wav_p),
                        "--jobs",
                        str(jobs_p),
                        "--set",
                        "full",
                        "--model",
                        "dummy",
                        "--out",
                        str(out_final),
                        "--max-wer",
                        "0.1",
                    ],
                ):
                    self.assertEqual(final_asr.main(), 1)
                rep = json.loads(out_final.read_text(encoding="utf-8"))
                self.assertIn("wer", rep)
                self.assertGreater(rep["wer"], 0.1)

    def test_verify_runtime_qa_receipt_and_srt_drift(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            mp4 = root / "ep.mp4"
            mp4.write_bytes(b"video-bytes")
            sha = hashlib.sha256(b"video-bytes").hexdigest()
            srt = root / "ep.srt"
            srt.write_text("1\n00:07:13,130 --> 00:07:13,130\nend\n", encoding="utf-8")

            # Stale SRT (433.13 s vs 426.20 s) must fail
            res = sdg.verify_runtime_qa_receipt(
                mp4,
                {"media_sha256": sha, "media_duration_s": 426.20, "checks": [{"name": "c1", "status": "PASS"}]},
                sidecar_srt_path=srt,
            )
            self.assertFalse(res["ok"])
            self.assertTrue(any("sidecar_srt_duration_drift" in e for e in res["errors"]))

            # FAIL check without signed owner waiver must fail
            res2 = sdg.verify_runtime_qa_receipt(
                mp4,
                {"media_sha256": sha, "checks": [{"name": "lufs", "status": "FAIL"}]},
            )
            self.assertFalse(res2["ok"])
            self.assertIn("failed_check:lufs", res2["errors"])

            # Missing SHA-256 must fail closed
            res_no_sha = sdg.verify_runtime_qa_receipt(
                mp4,
                {"checks": [{"name": "c1", "status": "PASS"}]},
            )
            self.assertFalse(res_no_sha["ok"])
            self.assertIn("missing_media_sha256", res_no_sha["errors"])

            # Unverified waiver string must NOT bypass FAIL check
            res_unverified = sdg.verify_runtime_qa_receipt(
                mp4,
                {
                    "media_sha256": sha,
                    "checks": [{"name": "lufs", "status": "FAIL"}],
                    "owner_waiver": {"signature": "bypass"},
                },
            )
            self.assertFalse(res_unverified["ok"])
            self.assertIn("failed_check:lufs", res_unverified["errors"])

            # Non-PASS check statuses (ERROR, SKIP, empty) and empty checks list fail closed
            res_err = sdg.verify_runtime_qa_receipt(
                mp4,
                {"media_sha256": sha, "checks": [{"name": "audio", "status": "ERROR"}]},
            )
            self.assertFalse(res_err["ok"])
            self.assertIn("failed_check:audio", res_err["errors"])
            res_empty = sdg.verify_runtime_qa_receipt(mp4, {"media_sha256": sha, "checks": []})
            self.assertFalse(res_empty["ok"])
            self.assertIn("missing_or_empty_checks", res_empty["errors"])

            # Cryptographically verified, media-SHA-bound, check-scoped waiver permits ONLY the waived check
            res3 = sdg.verify_runtime_qa_receipt(
                mp4,
                {
                    "media_sha256": sha,
                    "checks": [{"name": "lufs", "status": "FAIL"}],
                    "owner_waiver": {
                        "signature": "sig-ok",
                        "media_sha256": sha,
                        "waived_checks": ["lufs"],
                    },
                },
                waiver_verifier=lambda w, digest: w.get("signature") == "sig-ok" and w.get("media_sha256") == digest,
            )
            self.assertTrue(res3["ok"])

            # Empty/malformed SRT fails closed even when media_duration_s is small
            empty_srt = root / "empty.srt"
            empty_srt.write_text("", encoding="utf-8")
            res_esrt = sdg.verify_runtime_qa_receipt(
                mp4,
                {"media_sha256": sha, "media_duration_s": 1.0, "checks": [{"name": "c1", "status": "PASS"}]},
                sidecar_srt_path=empty_srt,
            )
            self.assertFalse(res_esrt["ok"])
            self.assertTrue(any("sidecar_srt_invalid" in e for e in res_esrt["errors"]))

            # Symlink media fails closed
            sym_mp4 = root / "sym.mp4"
            sym_mp4.symlink_to(mp4)
            res_sym = sdg.verify_runtime_qa_receipt(
                sym_mp4,
                {"media_sha256": sha, "checks": [{"name": "c1", "status": "PASS"}]},
            )
            self.assertFalse(res_sym["ok"])
            self.assertTrue(any("symlink" in e for e in res_sym["errors"]))

    def test_gdrive_duplicate_name_guard(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            f = Path(td) / "master.mp4"
            f.write_bytes(b"abc")
            client = gd.DriveClient(access_token="tok")
            dups = [
                {"id": "1", "name": "master.mp4", "modifiedTime": "2027-01-01T01:00:00Z"},
                {"id": "2", "name": "master.mp4", "modifiedTime": "2027-01-01T02:00:00Z"},
                {"id": "folder9", "name": "master.mp4", "mimeType": "application/vnd.google-apps.folder"},
            ]
            with mock.patch.object(client, "list_children", return_value=dups):
                with self.assertRaisesRegex(ValueError, "Duplicate Drive entries"):
                    client.upload_resumable("folder123", f)

            # With dedupe_existing=True, newest file ("2") is patched FIRST, then older ("1") is trashed
            call_order: list[str] = []
            with mock.patch.object(client, "list_children", return_value=dups), mock.patch.object(
                client, "trash_file", side_effect=lambda fid: call_order.append(f"trash:{fid}")
            ) as mock_trash, mock.patch("urllib.request.urlopen") as mock_open:
                init_resp = mock.MagicMock()
                init_resp.__enter__.return_value.headers = {"Location": "https://upload.example/session"}
                put_resp = mock.MagicMock()
                put_resp.__enter__.return_value.read.return_value = b'{"id": "2", "name": "master.mp4"}'

                def _open_side_effect(req, timeout=60):
                    call_order.append(f"http:{req.get_method()}")
                    return init_resp if req.get_method() == "PATCH" else put_resp

                mock_open.side_effect = _open_side_effect
                out = client.upload_resumable("folder123", f, dedupe_existing=True)
                mock_trash.assert_called_once_with("1")
                self.assertEqual(call_order, ["http:PATCH", "http:PUT", "trash:1"])
                self.assertEqual(out["id"], "2")

            # RcloneDriveClient enforces duplicate guard & delegates dedupe_existing=True to ID-targeted REST PATCH
            rc = gd.RcloneDriveClient("gdrive:")
            with mock.patch.object(rc, "list_children", return_value=dups):
                with self.assertRaisesRegex(ValueError, "Duplicate Drive entries"):
                    rc.upload_resumable("1FakeFolderId0001", f)
            fake_rest = mock.MagicMock()
            fake_rest.upload_resumable.return_value = {"id": "2", "name": "master.mp4"}
            with mock.patch.object(rc, "list_children", return_value=dups), mock.patch.object(
                rc, "_rest_client", return_value=fake_rest
            ), mock.patch.object(rc, "_run_rclone") as mock_rc_run:
                rc_out = rc.upload_resumable("1FakeFolderId0001", f, dedupe_existing=True)
                self.assertEqual(rc_out["id"], "2")
                fake_rest.upload_resumable.assert_called_once_with("1FakeFolderId0001", f, dedupe_existing=True)
                mock_rc_run.assert_not_called()

    def test_training_comp_sapphire_purge_and_stage0_edge_audit(self) -> None:
        tsx = (REPO / "shared/remotion/AutomatestTrainingComposition.tsx").read_text(encoding="utf-8")
        self.assertNotIn("#005596", tsx)
        self.assertIn('seg?.state === "fullscreen_live_code_run"', tsx)
        self.assertIn("captionBottomPx", tsx)

        clean = np.zeros((100, 100, 3), dtype=np.uint8)
        self.assertTrue(s0.audit_terminal_capture_edges(clean)["ok"])
        clipped = clean.copy()
        clipped[:, -2:, :] = 255
        res = s0.audit_terminal_capture_edges(clipped)
        self.assertFalse(res["ok"])
        self.assertIn("right", res["clipped_edges"])
        with self.assertRaises(ValueError):
            s0.audit_terminal_capture_edges(clean, max_edge_bright_ratio=1.5)
        nan_img = np.full((10, 10, 3), float("nan"), dtype=np.float32)
        with self.assertRaises(ValueError):
            s0.audit_terminal_capture_edges(nan_img)

    def test_nested_pill_border_check(self) -> None:
        bad = '<div style={{ borderRadius: 999, border: "2px solid #fff" }}><span style={{ border: "1px solid #fff" }}/></div>'
        self.assertTrue(lrt.check_no_nested_pill_borders(bad, "x.tsx"))
        bad_reversed = '<div style={{ border: "2px solid #fff", borderRadius: "999px" }}><span style={{ border: "1px solid #fff" }}/></div>'
        self.assertTrue(lrt.check_no_nested_pill_borders(bad_reversed, "x.tsx"))
        # Sibling bordered elements and border: "none" must NOT false-positive
        sibling_ok = '<div style={{ borderRadius: 999, border: "2px solid #fff" }}><span>ok</span></div><div style={{ border: "1px solid #fff" }}/>'
        self.assertEqual(lrt.check_no_nested_pill_borders(sibling_ok, "x.tsx"), [])
        border_none_ok = '<div style={{ borderRadius: 999, border: "2px solid #fff" }}><span style={{ border: "none" }}/></div>'
        self.assertEqual(lrt.check_no_nested_pill_borders(border_none_ok, "x.tsx"), [])
        # JS '<' comparisons must NOT swallow subsequent JSX; commented pills must NOT false-positive
        js_lt_bad = (
            'if (frame < startFrame && arr[0]<limit) { return ('
            '<div style={{ borderRadius: 999, border: "2px solid #fff" }}>'
            '<span style={{ border: "1px solid #fff" }}/></div>); }'
        )
        self.assertTrue(lrt.check_no_nested_pill_borders(js_lt_bad, "x.tsx"))
        commented_ok = (
            "<div>It's fine</div>\n"
            '{/* <div style={{ borderRadius: 999, border: "2px solid #fff" }}> */}\n'
            '// <div style={{ borderRadius: 999, border: "2px solid #fff" }}>\n'
            '<span style={{ border: "1px solid #fff" }}/>'
        )
        self.assertEqual(lrt.check_no_nested_pill_borders(commented_ok, "x.tsx"), [])
        # JSX text preceding child tag must NOT be misclassified as binary '<'
        jsx_text_bad = (
            '<div style={{ borderRadius: 999, border: "2px solid #fff" }}>'
            'Label <span style={{ border: "1px solid #fff" }}>Badge</span></div>'
        )
        self.assertTrue(lrt.check_no_nested_pill_borders(jsx_text_bad, "x.tsx"))
        self.assertEqual(lrt.lint_templates(REPO), [])

    def test_text_alignment_optional_and_latin_descender(self) -> None:
        # Optional empty region passes only for boolean True (not truthy string "false")
        rep = ta.measure({"id": "badge", "box": {"x": 0, "y": 0, "w": 100, "h": 40}, "optional": True}, [], 1080, 1920, {}, [])
        self.assertTrue(rep[0]["ok"])
        rep_str = ta.measure({"id": "badge", "box": {"x": 0, "y": 0, "w": 100, "h": 40}, "optional": "false"}, [], 1080, 1920, {}, [])
        self.assertFalse(rep_str[0]["ok"])

        # Latin descender baseline: wide baseline at row 20, narrow descender tail down to row 27
        clean = np.zeros((32, 60), dtype=bool)
        clean[8:20, 4:56] = True
        pyggy = clean.copy()
        pyggy[20:27, 10:13] = True
        pyggy[20:27, 30:33] = True
        self.assertLessEqual(abs(ta.word_baseline(clean) - ta.word_baseline(pyggy)), 2)

        # Multi-component Latin word with descenders on all 4 letters (e.g. "pgyq")
        multi = np.zeros((32, 80), dtype=bool)
        for x0 in (4, 24, 44, 64):
            multi[8:20, x0 : x0 + 12] = True
            multi[20:27, x0 : x0 + 3] = True
        self.assertLessEqual(abs(ta.word_baseline(clean) - ta.word_baseline(multi)), 2)

    def test_rect_rejects_bool_non_finite_and_overflow(self) -> None:
        for bad in (True, False, float("nan"), float("inf"), float("-inf"), 10**400):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    ldh.Rect(bad, 0, 10, 10)
                with self.assertRaises(ValueError):
                    ust.Rect(0, bad, 10, 10)
        with self.assertRaises(ValueError):
            ust.Rect(-1e308, 0, 1e308, 1)
        with self.assertRaises(ValueError):
            ust.Rect(10**20 + 1, 0, 10**20, 10)


if __name__ == "__main__":
    unittest.main()
