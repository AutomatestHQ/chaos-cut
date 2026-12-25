# SPDX-License-Identifier: Apache-2.0
"""Unit tests for chaos_cut.audio.sfx_sync_engine (synthetic WAVs, pure stdlib)."""
from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path
import struct
import sys
import tempfile
import unittest
import wave

_SRC = Path(__file__).resolve().parents[1] / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from chaos_cut.audio import (  # noqa: E402
    WYZOWL_SFX_KIT_COMMIT,
    WYZOWL_SFX_KIT_SPDX,
    WYZOWL_SFX_KIT_TAG,
    SfxCatalogIndex,
    analyze_wav_envelope_and_sync,
    build_sfx_adapt_filter_args,
    plan_sfx_cue,
    verify_pack_manifest_sha256,
    verify_rendered_cue_sync,
)


def _write_wav(
    path: Path,
    samples: list[float] | list[tuple[float, float]],
    sr: int = 48000,
    sw: int = 2,
) -> str:
    stereo = isinstance(samples[0], tuple)
    buf = bytearray()
    for s in samples:
        for v in (s if stereo else (s,)):
            clamped = max(-1.0, min(0.9999, v))
            if sw == 2:
                buf.extend(struct.pack("<h", int(round(clamped * 32767))))
            elif sw == 3:
                iv = int(round(clamped * 8388607))
                if iv < 0:
                    iv += 0x1000000
                buf.extend(bytes((iv & 0xFF, (iv >> 8) & 0xFF, (iv >> 16) & 0xFF)))
            else:
                raise ValueError(sw)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(2 if stereo else 1)
        wf.setsampwidth(sw)
        wf.setframerate(sr)
        wf.writeframes(bytes(buf))
    return hashlib.sha256(path.read_bytes()).hexdigest()


class TestSfxSyncEngine(unittest.TestCase):
    def test_long_swell_whoosh_sync_differs_from_onset_and_xcorr_aligns(self) -> None:
        sr = 48000
        dur_n = int(sr * 0.6)
        whoosh = [
            0.6 * math.exp(-((i / sr - 0.38) ** 2) / (2 * 0.08 ** 2)) * math.sin(2 * math.pi * 600 * i / sr)
            for i in range(dur_n)
        ]
        with tempfile.TemporaryDirectory() as td:
            ref = Path(td) / "whoosh.wav"
            _write_wav(ref, whoosh, sr=sr)
            meta = analyze_wav_envelope_and_sync(ref)
            self.assertGreater(meta["sync"]["at"] - meta["timing"]["onset"], 0.05)
            self.assertEqual(meta["sync"]["meets"], "move-peak")

            # Place whoosh at t=0.25s inside a 1.2s rendered bed
            bed = [0.0] * int(sr * 1.2)
            off = int(sr * 0.25)
            for i, v in enumerate(whoosh):
                bed[off + i] = v
            ren = Path(td) / "rendered.wav"
            _write_wav(ren, bed, sr=sr)
            chk = verify_rendered_cue_sync(ren, ref, expected_start_s=0.25)
            self.assertTrue(chk["ok"], chk)
            self.assertLessEqual(abs(chk["error_ms"]), 10.0)

            # P1-5: hop_ms < 0.5 rejected
            with self.assertRaises(ValueError):
                analyze_wav_envelope_and_sync(ref, hop_ms=0.1)
            with self.assertRaises(ValueError):
                verify_rendered_cue_sync(ren, ref, expected_start_s=0.25, hop_ms=0.1)

    def test_24bit_pcm_stereo_correlation_edge_cases_and_malformed_wav(self) -> None:
        sr = 48000
        samples = [
            (0.5 * math.sin(2 * math.pi * 440 * i / sr), -0.5 * math.sin(2 * math.pi * 440 * i / sr))
            for i in range(4800)
        ]
        with tempfile.TemporaryDirectory() as td:
            wp = Path(td) / "anti.wav"
            _write_wav(wp, samples, sr=sr, sw=2)
            meta = analyze_wav_envelope_and_sync(wp)
            self.assertLess(meta["stereo_correlation"], -0.95)

            wp24 = Path(td) / "anti24.wav"
            _write_wav(wp24, samples, sr=sr, sw=3)
            meta24 = analyze_wav_envelope_and_sync(wp24)
            self.assertLess(meta24["stereo_correlation"], -0.95)

            # P2-3: both silent -> 1.0, one channel silent -> 0.0
            silent = Path(td) / "silent.wav"
            _write_wav(silent, [(0.0, 0.0)] * 480, sr=sr)
            self.assertEqual(analyze_wav_envelope_and_sync(silent)["stereo_correlation"], 1.0)

            one_side = Path(td) / "one_side.wav"
            _write_wav(one_side, [(0.5 * math.sin(2 * math.pi * 440 * i / sr), 0.0) for i in range(480)], sr=sr)
            self.assertEqual(analyze_wav_envelope_and_sync(one_side)["stereo_correlation"], 0.0)

            # P2-3: reject nch > 2
            quad = Path(td) / "quad.wav"
            with wave.open(str(quad), "wb") as wf:
                wf.setnchannels(4)
                wf.setsampwidth(2)
                wf.setframerate(sr)
                wf.writeframes(b"\x00\x00" * 4 * 10)
            with self.assertRaises(ValueError):
                analyze_wav_envelope_and_sync(quad)

            # P1-5: malformed and truncated WAVs raise ValueError
            bad_wav = Path(td) / "bad.wav"
            bad_wav.write_bytes(b"NOT_A_WAV_HEADER")
            with self.assertRaises(ValueError):
                analyze_wav_envelope_and_sync(bad_wav)

            trunc = Path(td) / "trunc.wav"
            raw_good = wp.read_bytes()
            trunc.write_bytes(raw_good[:-5])
            with self.assertRaises(ValueError):
                analyze_wav_envelope_and_sync(trunc)

    def test_adapt_filter_untuned_vs_pitched_atempo_chaining_and_bounds(self) -> None:
        u = build_sfx_adapt_filter_args(sample_rate=48000, playback_rate=1.2, tuning="untuned")
        self.assertIn("asetrate=57600", u[1])
        p = build_sfx_adapt_filter_args(
            sample_rate=48000,
            playback_rate=1.1,
            tuning="C major pentatonic",
            under_voiceover_db=-5.0,
            sub_bass_db=-12.0,
        )
        self.assertIn("atempo=1.10000", p[1])
        self.assertIn("lowshelf=f=110", p[1])
        t = build_sfx_adapt_filter_args(
            sample_rate=48000,
            playback_rate=1.0,
            tuning="A minor",
            transpose_semitones=2.0,
        )
        self.assertIn("asetrate=", t[1])
        self.assertIn("atempo=", t[1])

        # P1-4: atempo chaining outside [0.5, 2.0] and strict parameter bounds
        fast = build_sfx_adapt_filter_args(
            sample_rate=48000,
            playback_rate=4.0,
            tuning="C major",
            adapt_rate_bounds=(0.25, 4.0),
        )
        self.assertEqual(fast[1], "atempo=2.00000,atempo=2.00000")
        slow = build_sfx_adapt_filter_args(
            sample_rate=48000,
            playback_rate=0.25,
            tuning="C major",
            adapt_rate_bounds=(0.25, 4.0),
        )
        self.assertEqual(slow[1], "atempo=0.50000,atempo=0.50000")

        with self.assertRaises(ValueError):
            build_sfx_adapt_filter_args(sample_rate=48000, playback_rate=2.0, tuning="untuned")
        with self.assertRaises(ValueError):
            build_sfx_adapt_filter_args(sample_rate=True, playback_rate=1.0)  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            build_sfx_adapt_filter_args(sample_rate=48000, playback_rate=math.nan)
        with self.assertRaises(ValueError):
            build_sfx_adapt_filter_args(sample_rate=1_000_000)
        with self.assertRaises(ValueError):
            build_sfx_adapt_filter_args(sample_rate=48000, adapt_rate_bounds=(0.01, 2.0))
        with self.assertRaises(ValueError):
            build_sfx_adapt_filter_args(sample_rate=48000, under_voiceover_db=50.0)
        with self.assertRaises(ValueError):
            build_sfx_adapt_filter_args(sample_rate=48000, sub_bass_db=-200.0)

    def test_catalog_two_tier_validation_spdx_and_plan_speech_overlap(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cat_p = Path(td) / "sounds.json"
            cat_p.write_text(
                json.dumps(
                    {
                        "spdx": "CC0-1.0",
                        "sounds": [
                            {
                                "id": "tick_01",
                                "category": "ui",
                                "file": "ui/tick_01.wav",
                                "duration_s": 0.2,
                                "tuning": "untuned",
                                "timing": {"onset": 0.01, "body_end": 0.08},
                                "sync": {"at": 0.01, "meets": "instant"},
                                "parts": [{"at": 0.01}],
                                "sub_bass_db": -14.0,
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            idx = SfxCatalogIndex.from_json(cat_p)
            rows = idx.query(category="ui")
            self.assertEqual(len(rows), 1)
            self.assertNotIn("parts", rows[0])
            plan = plan_sfx_cue(
                idx.get("tick_01"),
                visual_s=2.0,
                speech_segments=[(1.9, 2.3)],
                target_duck_db=-6.0,
            )
            self.assertTrue(plan["overlaps_speech"])
            self.assertEqual(plan["under_voiceover_db"], -6.0)
            self.assertEqual(plan["sub_bass_shelf_hz"], 110)

            # P1-6: TypeError on non-str category, reject bad id / sync / traversal file / disallowed SPDX
            with self.assertRaises(TypeError):
                idx.query(category=123)  # type: ignore[arg-type]
            with self.assertRaises(ValueError):
                idx.query(limit=True)  # type: ignore[arg-type]

            for bad_payload in (
                {"sounds": [{"id": "../bad"}]},
                {"sounds": [{"id": "ok", "sync": "not-a-map"}]},
                {"sounds": [{"id": "ok", "file": "../escape.wav"}]},
                {"sounds": [{"id": "ok", "license": "Mixkit Sound Effects Free License"}]},
                {"sounds": [{"id": "ok", "spdx": "GPL-3.0"}]},
                {"spdx": "NOASSERTION", "sounds": [{"id": "ok"}]},
            ):
                bad_p = Path(td) / "bad_cat.json"
                bad_p.write_text(json.dumps(bad_payload), encoding="utf-8")
                with self.assertRaises(ValueError, msg=f"expected ValueError for {bad_payload!r}"):
                    SfxCatalogIndex.from_json(bad_p)

            # P2-2: onset/body_end order, 2-element speech segment, finite start_s, overflow int
            with self.assertRaises(ValueError):
                plan_sfx_cue(idx.get("tick_01"), visual_s=math.inf)
            with self.assertRaises(ValueError):
                plan_sfx_cue(idx.get("tick_01"), visual_s=10**400)  # type: ignore[arg-type]
            with self.assertRaises(ValueError):
                plan_sfx_cue(
                    {"id": "bad_t", "timing": {"onset": 0.5, "body_end": 0.2}},
                    visual_s=1.0,
                )
            with self.assertRaises(ValueError):
                plan_sfx_cue(
                    idx.get("tick_01"),
                    visual_s=2.0,
                    speech_segments=[(1.0, 2.0, 3.0)],  # type: ignore[list-item]
                )
            with self.assertRaises(ValueError):
                plan_sfx_cue(
                    {"id": "ovf", "sync": {"at": 1e308, "meets": "instant"}},
                    visual_s=1.0,
                    playback_rate=1e-308,
                )
            # P2-1: sync_land_s overflow, malformed parts, missing sync['at'] / timing keys
            with self.assertRaises(ValueError):
                plan_sfx_cue(
                    {"id": "land_ovf", "sync": {"at": 1e308, "meets": "instant"}},
                    visual_s=1e308,
                    first_transient_s=1e308,
                )
            with self.assertRaises(ValueError):
                plan_sfx_cue({"id": "no_at", "sync": {"meets": "instant"}}, visual_s=1.0)
            with self.assertRaises(ValueError):
                plan_sfx_cue({"id": "no_onset", "timing": {"body_end": 0.5}}, visual_s=1.0)
            with self.assertRaises(ValueError):
                plan_sfx_cue({"id": "bad_part", "parts": ["not-a-map"]}, visual_s=1.0)
            with self.assertRaises(ValueError):
                plan_sfx_cue({"id": "bad_part_key", "parts": [{}]}, visual_s=1.0)

    def test_pack_sha256_provenance_pins_and_traversal_symlink_hardening(self) -> None:
        self.assertEqual(WYZOWL_SFX_KIT_TAG, "v1.0.0")
        self.assertEqual(WYZOWL_SFX_KIT_SPDX, "CC0-1.0")
        self.assertEqual(len(WYZOWL_SFX_KIT_COMMIT), 40)
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            sub = root / "ui"
            sub.mkdir()
            wp = sub / "a.wav"
            sha = _write_wav(wp, [0.1, 0.2, 0.0])
            self.assertEqual(verify_pack_manifest_sha256(root, {"ui/a.wav": sha}), [])
            self.assertEqual(len(verify_pack_manifest_sha256(root, {"ui/a.wav": "0" * 64})), 1)

            # P0-3: reject traversal, absolute, empty/dot segments, colons/drive letters, ctrl chars
            errs = verify_pack_manifest_sha256(
                root,
                {
                    "../outside.wav": sha,
                    "/etc/passwd": sha,
                    "a.wav\x00.png": sha,
                    "ui//a.wav": sha,
                    "ui/./a.wav": sha,
                    "C:a.wav": sha,
                },
            )
            self.assertEqual(len(errs), 6)
            self.assertTrue(all("unsafe path" in e for e in errs))

            # Reject symlinks inside pack_dir, symlinked pack_dir, and direct WAV reads
            link = root / "sym.wav"
            dir_link = root / "sym_pack"
            try:
                os.symlink(wp, link)
                os.symlink(sub, dir_link)
            except OSError:
                self.skipTest("symlinks unavailable on this platform")
            sym_errs = verify_pack_manifest_sha256(root, {"sym.wav": sha})
            self.assertEqual(len(sym_errs), 1)
            self.assertIn("symlink refused", sym_errs[0])
            pack_sym_errs = verify_pack_manifest_sha256(dir_link, {"a.wav": sha})
            self.assertEqual(len(pack_sym_errs), 1)
            self.assertIn("symlink pack_dir refused", pack_sym_errs[0])
            with self.assertRaises(ValueError):
                analyze_wav_envelope_and_sync(link)

    @unittest.skipUnless(hasattr(os, "mkfifo"), "POSIX mkfifo required")
    def test_fifo_refused_without_blocking(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            fifo = root / "trap.wav"
            os.mkfifo(fifo)
            errs = verify_pack_manifest_sha256(root, {"trap.wav": "a" * 64})
            self.assertEqual(len(errs), 1)
            self.assertIn("non-regular file refused", errs[0])
            with self.assertRaises(ValueError):
                analyze_wav_envelope_and_sync(fifo)


if __name__ == "__main__":
    unittest.main()
