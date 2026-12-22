#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Tests for split-key PCM vs mix/gain/mute caching (VS-CC-S1, #184)."""
from __future__ import annotations

import hashlib
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
NR = REPO / "shared" / "scripts" / "narration_render"
sys.path.insert(0, str(NR))
import cache_split as cs  # noqa: E402


def _base_seg(**overrides):
    seg = {
        "model": "chatterbox-nano",
        "weights_sha": "a" * 40,
        "text": "Hello from ChaosCut.",
        "seed": 9999,
        "ref_clip_sha": "b" * 64,
        "speed": 1.0,
        "sample_rate": 24000,
        "gain_db": 0.0,
        "mute": False,
        "pan": 0.0,
        "fade_in_s": 0.0,
        "fade_out_s": 0.0,
    }
    seg.update(overrides)
    return seg


class TestVoicestudioCacheSplit(unittest.TestCase):
    def test_gain_mute_pan_fade_loudness_reuse_pcm_with_zero_resynth(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cache = cs.SplitAudioCache(td)
            synth_calls = 0
            mix_calls = 0

            def synth_fn(seg):
                nonlocal synth_calls
                synth_calls += 1
                return f"PCM:{seg['model']}:{seg['text']}".encode("utf-8")

            def mix_fn(blobs, seg_mix, loudness_target):
                nonlocal mix_calls
                mix_calls += 1
                return b"|".join(blobs) + f"::{seg_mix}::{loudness_target}".encode("utf-8")

            r1 = cs.render_with_split_cache([_base_seg()], cache, synth_fn, mix_fn, loudness_target=-14.0)
            self.assertEqual(synth_calls, 1)
            self.assertEqual(mix_calls, 1)
            self.assertEqual((r1["pcm_hits"], r1["pcm_misses"], r1["mix_hit"]), (0, 1, False))

            # Repeat exact request: hits both PCM and mix caches.
            r_same = cs.render_with_split_cache([_base_seg()], cache, synth_fn, mix_fn, loudness_target=-14.0)
            self.assertEqual(synth_calls, 1)
            self.assertEqual(mix_calls, 1)
            self.assertEqual(r_same["pcm_hashes"], r1["pcm_hashes"])
            self.assertEqual(r_same["mix_fingerprint"], r1["mix_fingerprint"])
            self.assertTrue(r_same["mix_hit"])

            # Mutate gain, mute, pan, fades, and loudness_target: 0 re-synth calls!
            variants = [
                ({"gain_db": -3.5}, {"loudness_target": -14.0}),
                ({"mute": True}, {"loudness_target": -14.0}),
                ({"pan": -0.5}, {"loudness_target": -14.0}),
                ({"fade_in_s": 0.1, "fade_out_s": 0.25}, {"loudness_target": -14.0}),
                ({}, {"loudness_target": -16.0}),
                ({}, {"gain_db": 2.0, "loudness_target": -14.0}),
            ]
            seen_fps = {r1["mix_fingerprint"]}
            for seg_patch, mix_kw in variants:
                synth_before = synth_calls
                mix_before = mix_calls
                ri = cs.render_with_split_cache([_base_seg(**seg_patch)], cache, synth_fn, mix_fn, **mix_kw)
                self.assertEqual(synth_calls - synth_before, 0, f"unexpected re-synth for {seg_patch} {mix_kw}")
                self.assertEqual(mix_calls - mix_before, 1)
                self.assertEqual(ri["pcm_hashes"], r1["pcm_hashes"])
                self.assertEqual((ri["pcm_hits"], ri["pcm_misses"], ri["mix_hit"]), (1, 0, False))
                self.assertNotIn(ri["mix_fingerprint"], seen_fps)
                seen_fps.add(ri["mix_fingerprint"])

    def test_model_text_weights_seed_ref_speed_sr_invalidate_pcm_and_resynth(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cache = cs.SplitAudioCache(td)
            synth_calls = 0

            def synth_fn(seg):
                nonlocal synth_calls
                synth_calls += 1
                return f"PCM:{synth_calls}".encode("utf-8")

            def mix_fn(blobs, seg_mix, loudness_target):
                return b"|".join(blobs)

            base = _base_seg()
            r0 = cs.render_with_split_cache([base], cache, synth_fn, mix_fn)
            self.assertEqual(synth_calls, 1)

            invalidators = [
                {"model": "other-tts-engine"},
                {"text": "Different spoken text."},
                {"weights_sha": "c" * 40},
                {"seed": 1234},
                {"ref_clip_sha": "d" * 64},
                {"speed": 1.15},
                {"sample_rate": 48000},
                {"extra": {"style": "warm"}},
            ]
            seen_pcm = {r0["pcm_hashes"][0]}
            for patch in invalidators:
                synth_before = synth_calls
                ri = cs.render_with_split_cache([_base_seg(**patch)], cache, synth_fn, mix_fn)
                self.assertEqual(synth_calls - synth_before, 1, f"expected re-synth for {patch}")
                self.assertEqual((ri["pcm_hits"], ri["pcm_misses"]), (0, 1))
                self.assertNotIn(ri["pcm_hashes"][0], seen_pcm)
                seen_pcm.add(ri["pcm_hashes"][0])

    def test_numeric_normalization_and_validation(self) -> None:
        h_int = cs.segment_pcm_hash("m", "w", "hi", 1, "r", speed=1, sample_rate=24000)
        h_flt = cs.segment_pcm_hash("m", "w", "hi", 1, "r", speed=1.0, sample_rate=24000)
        self.assertEqual(h_int, h_flt)
        self.assertEqual(len(h_int), 64)

        m_int = cs.output_mix_fingerprint([h_int], gain_db=0, pan=0, fade_in_s=0, fade_out_s=0)
        m_flt = cs.output_mix_fingerprint([h_int], gain_db=-0.0, pan=0.0, fade_in_s=0.0, fade_out_s=0.0)
        self.assertEqual(m_int, m_flt)

        with self.assertRaises(ValueError):
            cs.segment_pcm_hash("", "w", "hi", 1, "r")
        with self.assertRaises(ValueError):
            cs.segment_pcm_hash("m", "w", "hi", True, "r")
        with self.assertRaises(ValueError):
            cs.segment_pcm_hash("m", "w", "hi", 1, "r", speed=0.0)
        with self.assertRaises(ValueError):
            cs.segment_pcm_hash("m", "w", "hi", 1, "r", sample_rate=0)
        with self.assertRaises(ValueError):
            cs.segment_pcm_hash("m", "w", "hi", 1, "r", speed=float("nan"))

        with self.assertRaises(TypeError):
            cs.output_mix_fingerprint(h_int)  # string instead of sequence
        with self.assertRaises(ValueError):
            cs.output_mix_fingerprint([h_int], pan=1.5)
        with self.assertRaises(ValueError):
            cs.output_mix_fingerprint([h_int], fade_in_s=-0.1)
        with self.assertRaises(ValueError):
            cs.output_mix_fingerprint([h_int], per_segment_mix=[{}, {}])
        with self.assertRaises(ValueError):
            cs.output_mix_fingerprint([h_int], per_segment_mix=[{"bogus": 1}])

    def test_atomic_write_cleanup_traversal_guard_and_sha256_file(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            sample = root / "clip.bin"
            sample.write_bytes(b"hello-audio")
            self.assertEqual(cs.sha256_file(sample), hashlib.sha256(b"hello-audio").hexdigest())

            cache = cs.SplitAudioCache(root / "cache")
            with self.assertRaises(ValueError):
                cache.get_or_synthesize("../escape", lambda: b"x")

            good_key = cs.segment_pcm_hash("m", "w", "t", 0, "r")
            with self.assertRaises(RuntimeError):
                cache.get_or_synthesize(good_key, lambda: (_ for _ in ()).throw(RuntimeError("boom")))
            self.assertEqual(list(cache.pcm_dir.glob("*.part.*")) if cache.pcm_dir.exists() else [], [])


if __name__ == "__main__":
    unittest.main()
