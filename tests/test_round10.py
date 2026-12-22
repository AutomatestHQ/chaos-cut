"""Round 10: house standards (b) headroom band + golden-ratio eye line, (d) final encode rate cap, (f) SFX density, (g) music under voice."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
QA = ROOT / "skills/video-qa-gate/scripts"
FIX = ROOT / "tests/fixtures/headroom"
sys.path.insert(0, str(ROOT / "shared/scripts"))
import house_standards as hs  # noqa: E402

TOOLS = shutil.which("ffmpeg") and shutil.which("ffprobe")
needs_tools = unittest.skipUnless(TOOLS or os.environ.get("REQUIRE_TOOLS") == "1", "ffmpeg required")


def run(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, *args], capture_output=True, text=True, cwd=ROOT)


class HouseKeysRound10(unittest.TestCase):
    def test_eye_line_and_headroom_band_keys(self) -> None:
        el = hs.get("framing.eye_line")
        self.assertEqual((el["target_frac"], el["min_frac"], el["max_frac"]), (0.382, 0.33, 0.42))
        self.assertAlmostEqual(el["target_frac"], 1 / ((1 + 5 ** 0.5) / 2) ** 2, places=3)
        self.assertEqual(el["full_frame"], {"target_px": round(0.382 * 1920), "min_px": round(0.33 * 1920), "max_px": round(0.42 * 1920)})
        hr = hs.get("framing.headroom")
        self.assertEqual((hr["min_frac"], hr["max_frac"]), (0.04, 0.23))
        self.assertEqual(hr["full_frame"]["min_px"], 96)
        self.assertEqual(hr["full_frame"]["max_px"], round(hr["max_frac"] * 1920))
        self.assertLess(hr["min_frac"], hr["max_frac"])
        self.assertNotIn("more is better", json.dumps(hr))
        self.assertEqual(hr["source_cropped_hair"], "RESHOOT_FLAG")
        # max derived from the eye-line max and the typical hair-to-eye distance
        self.assertAlmostEqual(hr["max_frac"], el["max_frac"] - hr["hair_to_eye_frac_of_panel"]["value"], places=2)

    def test_encode_sfx_bgm_keys(self) -> None:
        self.assertEqual(hs.encode_rate_cap(30), ["-maxrate", "11.8M", "-bufsize", "20M"])
        self.assertEqual(hs.encode_rate_cap(60), ["-maxrate", "15.8M", "-bufsize", "28M"])
        self.assertEqual(hs.get("qa_thresholds.video_bitrate_bps_max_30fps"), 12_000_000)
        self.assertEqual(hs.get("sfx_mix.hits_per_min_max"), 18)
        self.assertEqual(hs.get("bgm.under_voice_lu_range"), [10, 13])

    def test_final_encoders_apply_the_rate_cap(self) -> None:
        for f in ("skills/remotion-vertical-short/scripts/render_short.sh", "shared/scripts/03_render_and_qc_sheet.sh"):
            txt = (ROOT / f).read_text(encoding="utf-8")
            self.assertTrue("rate-cap" in txt or "final-encode-args" in txt, f)
        self.assertIn("-maxrate", hs.resolve_final_encode_args(30, allow_cpu_fallback=True, force_cpu=True))
        for f in ("shared/scripts/rog_digital_twin_runner.py", "shared/scripts/produce_unified_episode.py"):
            self.assertIn("encode_rate_cap", (ROOT / f).read_text(encoding="utf-8"), f)

    def test_qa_gate_runs_the_new_checks(self) -> None:
        g = (QA / "qa_gate.sh").read_text(encoding="utf-8")
        for s in ("headroom.py", "--require-eye-line", "sfx_density.py", "bgm_under_voice.py", "video_bitrate"):
            self.assertIn(s, g, s)


@needs_tools
class HeadroomBand(unittest.TestCase):
    def hr(self, name: str, *extra: str) -> tuple[int, dict]:
        r = run(str(QA / "headroom.py"), str(FIX / f"{name}_alpha.mkv"), "--size", "1080x1920", "--video", str(FIX / f"{name}_video.mkv"), *extra)
        return r.returncode, json.loads(r.stdout.strip().splitlines()[-1])

    def test_good_fixture_passes(self) -> None:
        rc, rep = self.hr("good")
        self.assertEqual(rc, 0, rep)
        self.assertTrue(rep["eye_line_checked"])

    def test_too_high_fails(self) -> None:
        rc, rep = self.hr("eyes_too_high")
        self.assertEqual(rc, 1, rep)
        why = {f["why"] for f in rep["failures"]}
        self.assertIn("eye line too high", why)
        self.assertIn("headroom below minimum", why)

    def test_too_low_fails(self) -> None:
        rc, rep = self.hr("eyes_too_low")
        self.assertEqual(rc, 1, rep)
        why = {f["why"] for f in rep["failures"]}
        self.assertIn("eye line too low", why)
        self.assertIn("headroom above maximum (subject looks like it is sinking)", why)

    def test_source_cut_hair_is_a_reshoot_flag(self) -> None:
        rc, rep = self.hr("good", "--source-alpha", str(FIX / "src_cropped_alpha.mkv"))
        self.assertEqual(rc, 3, rep)
        self.assertIn("SOURCE_CROPPED_HAIR", rep["reshoot_flag"])

    def test_eye_line_required_needs_the_video(self) -> None:
        r = run(str(QA / "headroom.py"), str(FIX / "good_alpha.mkv"), "--size", "1080x1920", "--require-eye-line")
        self.assertEqual(r.returncode, 1, r.stdout)


@needs_tools
class SfxDensity(unittest.TestCase):
    def plan(self, sfx, dur=38.0, **kw):
        d = Path(tempfile.mkdtemp(dir=os.environ.get("TMPDIR")))
        self.addCleanup(shutil.rmtree, d, True)
        p = d / "plan.json"
        p.write_text(json.dumps({"duration_s": dur, "sfx": sfx, **kw}), encoding="utf-8")
        r = run(str(QA / "sfx_density.py"), str(p))
        return r.returncode, r.stdout

    def test_sparse_passes(self) -> None:
        rc, out = self.plan([{"t": t, "name": f"s{i}"} for i, t in enumerate(range(1, 38, 6))])
        self.assertEqual(rc, 0, out)

    def test_too_dense_overall_fails(self) -> None:
        rc, out = self.plan([{"t": 0.5 + i * 2.5, "name": f"s{i}"} for i in range(15)])
        self.assertEqual(rc, 1, out)

    def test_burst_fails(self) -> None:
        rc, out = self.plan([{"t": 5 + i * 1.2, "name": f"b{i}"} for i in range(6)] + [{"t": 30, "name": "x"}])
        self.assertEqual(rc, 1, out)
        self.assertIn("10 s window", out)

    def test_instances_within_100ms_merge(self) -> None:
        rc, out = self.plan([{"t": 1.0, "name": "a"}, {"t": 1.05, "name": "b"}])
        self.assertEqual(rc, 0, out)
        self.assertEqual(json.loads(out.splitlines()[0])["hits"], 1)

    def test_dialogue_beat_cap(self) -> None:
        sfx = [{"t": 1 + i * 2.0, "name": f"d{i}"} for i in range(6)]   # 6 hits in 20 s of dialogue = 18/min > 12
        rc, out = self.plan(sfx, shots=[{"layout": "presenter", "t0": 0, "t1": 20}, {"layout": "split", "t0": 20, "t1": 38}])
        self.assertEqual(rc, 1, out)
        self.assertIn("dialogue beats", out)


@needs_tools
class BgmUnderVoice(unittest.TestCase):
    def stems(self, music_gain_db: float):
        d = Path(tempfile.mkdtemp(dir=os.environ.get("TMPDIR")))
        self.addCleanup(shutil.rmtree, d, True)
        voice, music, final = d / "v.wav", d / "m.wav", d / "f.wav"
        # voice: speech-like bursts; music: steady tone bed
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "sine=f=220:r=48000:d=20", "-af",
                        "volume='if(lt(mod(t,2),1.4),1,0.02)':eval=frame,aformat=channel_layouts=stereo", str(voice)], check=True)
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "sine=f=110:r=48000:d=20", "-af",
                        f"volume={music_gain_db}dB,aformat=channel_layouts=stereo", str(music)], check=True)
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(voice), "-i", str(music), "-filter_complex", "amix=inputs=2:normalize=0", str(final)], check=True)
        return final, voice, music

    def gap_for(self, music_gain_db: float):
        f, v, m = self.stems(music_gain_db)
        r = run(str(QA / "bgm_under_voice.py"), str(f), str(v), str(m))
        return r.returncode, json.loads(r.stdout.strip().splitlines()[-1])

    def test_gap_inside_band_passes_and_outside_fails(self) -> None:
        results = {g: self.gap_for(g) for g in (0, -6, -11, -12, -20)}
        gaps = {g: rep["gap_lu"] for g, (_, rep) in results.items()}
        inside = [g for g, (rc, _) in results.items() if rc == 0]
        self.assertTrue(inside, gaps)
        for g, (rc, rep) in results.items():
            lo, hi = hs.get("bgm.under_voice_lu_range")
            self.assertEqual(rc == 0, lo <= rep["gap_lu"] <= hi, (g, rep))
        loud = min(results, key=lambda g: results[g][1]["gap_lu"])
        quiet = max(results, key=lambda g: results[g][1]["gap_lu"])
        self.assertEqual(results[loud][0], 1, results[loud])
        self.assertEqual(results[quiet][0], 1, results[quiet])


if __name__ == "__main__":
    unittest.main()
