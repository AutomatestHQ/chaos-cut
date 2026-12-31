#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Epic #149: Offline Headless End-to-End Studio Render & Publish-Gate TraceCell Journey Suite.

Exercises the real ChaosCut pipeline completely offline (zero copyrighted media, zero external downloads):
  synthetic 3s FFmpeg plate -> ingest_probe -> speech-trim (propose/approve/render)
  -> word captions (remap/chunk/SRT export) -> Thumbnail v5.0 safe-grid PNG (Caliber v2.1)
  -> master_linear.sh (-14.0 LUFS / -1.5 dBTP) -> embed_provenance -> publish_gate TraceCell export
  -> Wave E studio guards + fail-closed rejection paths.
"""
from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SHARED_SCRIPTS = REPO_ROOT / "shared" / "scripts"
CI_SCRIPTS = REPO_ROOT / "scripts" / "ci"
PUBLISH_GATE_DIR = REPO_ROOT / "skills" / "publish-gate" / "scripts"
for _p in (SHARED_SCRIPTS, CI_SCRIPTS, PUBLISH_GATE_DIR):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

INGEST_PROBE = REPO_ROOT / "skills" / "source-ingest" / "scripts" / "ingest_probe.py"
PROPOSE_EDL = REPO_ROOT / "skills" / "speech-trim" / "scripts" / "propose_edl.py"
REVIEW_EDL = REPO_ROOT / "skills" / "speech-trim" / "scripts" / "review_edl.py"
RENDER_TRIM = REPO_ROOT / "skills" / "speech-trim" / "scripts" / "render_trim.py"
REMAP_TIMELINE = REPO_ROOT / "skills" / "word-captions-arabic-english" / "scripts" / "remap_timeline.py"
CHUNK_WORDS = REPO_ROOT / "skills" / "word-captions-arabic-english" / "scripts" / "chunk_words.py"
EXPORT_SRT = PUBLISH_GATE_DIR / "export_sidecar_srt.py"
EMBED_PROVENANCE = PUBLISH_GATE_DIR / "embed_provenance.py"
PUBLISH_GATE = PUBLISH_GATE_DIR / "publish_gate.py"
MASTER_LINEAR = REPO_ROOT / "skills" / "loudness-mastering" / "scripts" / "master_linear.sh"
MEASURE_LOUDNESS = REPO_ROOT / "skills" / "loudness-mastering" / "scripts" / "measure_loudness.sh"
QA_GATE = REPO_ROOT / "skills" / "video-qa-gate" / "scripts" / "qa_gate.sh"

HAS_FFMPEG = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))
HAS_MEDIA_DEPS = all(
    importlib.util.find_spec(mod) is not None
    for mod in ("numpy", "soundfile", "PIL", "yaml")
)
REQUIRE_TOOLS = os.environ.get("REQUIRE_TOOLS", "").strip() == "1"
TODAY = "2026-12-30"


def _run(cmd: list[str], *, cwd: Path = REPO_ROOT, env: dict[str, str] | None = None, timeout: int = 60) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _parse_measure_loudness(text: str) -> tuple[float, float]:
    i_m = re.findall(r"(?m)^\s*I:\s*(-?\d+(?:\.\d+)?)\s*LUFS\b", text)
    tp_m = re.findall(r"(?m)^\s*Peak:\s*(-?\d+(?:\.\d+)?)\s*dBFS\b", text)
    assert i_m and tp_m, f"failed to parse ebur128 output:\n{text}"
    return float(i_m[-1]), float(tp_m[-1])


def _build_full_studio_episode(ep: Path) -> dict:
    """Execute the full offline synthetic studio pipeline inside ``ep`` and return stage artifacts."""
    import house_standards
    import srtlib
    import synthetic_studio_plate as plate_gen
    import universal_safegrid_thumbnail_engine as thumb_engine
    import yaml

    for sub in (
        "intake",
        "data",
        "audio",
        "work",
        "renders",
        "qa",
        "plan",
        "remotion/public/brand",
    ):
        (ep / sub).mkdir(parents=True, exist_ok=True)

    # 1. Synthetic 3-second AV test plate (zero copyright, zero downloads)
    plate = plate_gen.generate_synthetic_plate(ep / "source", duration_s=3.0)
    raw_mp4: Path = plate["raw_mp4"]
    raw_wav: Path = plate["raw_wav"]
    words_src: Path = plate["words_source"]
    raw_sha_before = _sha256(raw_mp4)

    # 2. Ingest probe (read-only verification of original synthetic plate)
    ingest_proc = _run([
        sys.executable,
        str(INGEST_PROBE),
        str(raw_mp4),
        "--role",
        "presenter",
        "--out-dir",
        str(ep / "intake"),
    ])
    assert ingest_proc.returncode == 0, f"ingest_probe failed:\nstdout={ingest_proc.stdout}\nstderr={ingest_proc.stderr}"
    intake_rep = json.loads((ep / "intake" / "intake_report.json").read_text(encoding="utf-8"))
    assert intake_rep["verdict"] in ("pass", "warn"), f"unexpected intake verdict: {intake_rep}"
    file_checks = {c["id"]: c["verdict"] for c in intake_rep["files"][0]["checks"]}
    assert "fail" not in file_checks.values(), f"ingest_probe had failed checks: {file_checks}"
    for req_chk in (
        "duration",
        "resolution",
        "fps",
        "frame_rate_mode",
        "video_bitrate",
        "colour",
        "audio_sample_rate",
        "audio_channels",
        "audio_clipping",
        "audio_level",
        "original_unchanged",
    ):
        assert file_checks.get(req_chk) == "pass", f"ingest check {req_chk} not pass: {file_checks}"
    assert "audio_bitrate" not in file_checks, f"unexpected audio_bitrate warning: {file_checks}"
    assert _sha256(raw_mp4) == raw_sha_before, "ingest_probe mutated raw input"

    # 3. Speech trim (propose EDL -> approve EDL -> frame-accurate audio+video trim)
    edl_path = ep / "data" / "edl.json"
    p_edl = _run([
        sys.executable,
        str(PROPOSE_EDL),
        "--words",
        str(words_src),
        "--audio",
        str(raw_wav),
        "--profile",
        "shorts",
        "--fps",
        str(plate["fps"]),
        "--out",
        str(edl_path),
    ])
    assert p_edl.returncode == 0, f"propose_edl failed:\n{p_edl.stdout}\n{p_edl.stderr}"
    edl_data = json.loads(edl_path.read_text(encoding="utf-8"))
    kept_s = sum(float(s["outDur"]) for s in edl_data["segments"])
    assert 0.5 < kept_s < plate["duration_s"], f"expected middle pause to be trimmed: kept_s={kept_s}"

    p_app = _run([
        sys.executable,
        str(REVIEW_EDL),
        "approve",
        "--edl",
        str(edl_path),
        "--by",
        "offline-e2e-suite",
    ])
    assert p_app.returncode == 0, f"review_edl failed:\n{p_app.stdout}\n{p_app.stderr}"

    trim_wav = ep / "audio" / "voice_trim.wav"
    trim_mp4 = ep / "work" / "aroll_trim.mp4"
    p_trim = _run([
        sys.executable,
        str(RENDER_TRIM),
        "--edl",
        str(edl_path),
        "--audio",
        str(raw_wav),
        "--video",
        str(raw_mp4),
        "--out-audio",
        str(trim_wav),
        "--out-video",
        str(trim_mp4),
    ])
    assert p_trim.returncode == 0, f"render_trim failed:\n{p_trim.stdout}\n{p_trim.stderr}"
    trim_log = json.loads(p_trim.stdout)
    assert trim_log["av_diff_frames"] < 1.0, f"A/V sync drift: {trim_log}"

    # 4. Word captions (remap timeline -> orphan-free chunking -> Arabic & English sidecar SRTs)
    edited_words = ep / "words.json"
    p_remap = _run([
        sys.executable,
        str(REMAP_TIMELINE),
        "--edl",
        str(edl_path),
        "--words",
        str(words_src),
        "--out",
        str(edited_words),
    ])
    assert p_remap.returncode == 0, f"remap_timeline failed:\n{p_remap.stdout}\n{p_remap.stderr}"
    words_doc = json.loads(edited_words.read_text(encoding="utf-8"))
    assert words_doc.get("timeline") == "edited"
    assert len(words_doc.get("words") or []) == 6

    groups_json = ep / "data" / "caption_groups.json"
    p_chunk = _run([
        sys.executable,
        str(CHUNK_WORDS),
        str(edited_words),
        "--out",
        str(groups_json),
        "--check",
    ])
    assert p_chunk.returncode == 0, f"chunk_words failed:\n{p_chunk.stdout}\n{p_chunk.stderr}"
    chunk_summary = json.loads(p_chunk.stdout)
    assert chunk_summary["orphans"] == 0 and chunk_summary["chunks"] >= 1

    ar_srt = ep / "renders" / "final.ar.srt"
    en_srt = ep / "renders" / "final.en.srt"
    en_cues_json = ep / "data" / "cues_en.json"
    en_cues_json.write_text(
        json.dumps([{"start": 0.12, "end": 1.72, "text": "Welcome to Caliber Lab."}]),
        encoding="utf-8",
    )
    p_srt_ar = _run([
        sys.executable,
        str(EXPORT_SRT),
        "--words",
        str(edited_words),
        "--lang",
        "ar",
        "--out",
        str(ar_srt),
    ])
    p_srt_en = _run([
        sys.executable,
        str(EXPORT_SRT),
        "--cues",
        str(en_cues_json),
        "--lang",
        "en",
        "--out",
        str(en_srt),
    ])
    assert p_srt_ar.returncode == 0, f"export ar srt failed: {p_srt_ar.stdout}\n{p_srt_ar.stderr}"
    assert p_srt_en.returncode == 0, f"export en srt failed: {p_srt_en.stdout}\n{p_srt_en.stderr}"
    assert srtlib.main(["check", str(ar_srt), "--duration", str(trim_log["out_video_s"] + 0.5)]) == 0
    assert srtlib.main(["check", str(en_srt), "--duration", str(trim_log["out_video_s"] + 0.5)]) == 0

    # 5. Thumbnail v5.0 safe-grid PNG (Caliber v2.1 + YouTube Shorts/TikTok UI occlusion guard)
    thumb_spec = thumb_engine.build_thumbnail_spec(
        aspect="9:16",
        hook_text="CALIBER // تجربة",
        requested_logo_id="Playwright®",
        mentioned_entities=["Playwright"],
        crown_y=360,
        hook_pill_w=780,  # centered at x=540 -> [150, 930], strictly clear of YT Shorts/TikTok right rail x>=936
    )
    thumb_png = ep / "renders" / "thumbnail_v5.png"
    thumb_render_meta = plate_gen.render_thumbnail_v5_png(thumb_spec, thumb_png)
    thumb_eval = plate_gen.verify_thumbnail_v5_shorts_tiktok_contract(
        thumb_spec, thumb_png, render_meta=thumb_render_meta
    )
    assert thumb_eval["passed"], f"Thumbnail v5.0 safe-grid failed: {thumb_eval['errors']}"

    # 6. Loudness mastering (-14.0 LUFS / <= -1.5 dBTP) via master_linear.sh + measure_loudness.sh
    mastered_mp4 = ep / "work" / "mastered.mp4"
    loudness_rep = ep / "qa" / "loudness_report.txt"
    sub_env = {**os.environ, "PATH": f"{Path(sys.executable).parent}:{os.environ.get('PATH', '')}"}
    p_master = _run(
        ["bash", str(MASTER_LINEAR), str(trim_mp4), str(mastered_mp4), str(loudness_rep)],
        env=sub_env,
    )
    assert p_master.returncode == 0, f"master_linear.sh failed:\n{p_master.stdout}\n{p_master.stderr}"

    measure_rep = ep / "qa" / "measure_loudness.txt"
    p_meas = _run(
        ["bash", str(MEASURE_LOUDNESS), str(mastered_mp4), str(measure_rep)],
        env=sub_env,
    )
    assert p_meas.returncode == 0, f"measure_loudness.sh failed:\n{p_meas.stdout}\n{p_meas.stderr}"
    measured_lufs, measured_tp = _parse_measure_loudness(p_meas.stdout)

    target_lufs = float(house_standards.get("loudness.integrated_lufs"))
    lufs_tol = float(house_standards.get("qa_thresholds.loudness_tol_lu"))
    tp_ceiling = float(house_standards.get("loudness.true_peak_max_dbtp"))
    assert abs(measured_lufs - target_lufs) <= lufs_tol, f"LUFS out of range: {measured_lufs}"
    assert measured_tp <= tp_ceiling, f"True peak exceeded ceiling: {measured_tp} > {tp_ceiling}"

    # 7. Embed invisible IPTC/XMP provenance as the final MP4 step
    allowed_dst = house_standards.get("publish_gate.ai_disclosure.allowed_digital_source_types")
    digital_source_uri = next(
        u for u in allowed_dst if u.endswith("/compositeWithTrainedAlgorithmicMedia")
    )
    final_mp4 = ep / "renders" / "final.mp4"
    p_emb = _run([
        sys.executable,
        str(EMBED_PROVENANCE),
        "embed",
        str(mastered_mp4),
        str(final_mp4),
        "--source-type",
        "compositeWithTrainedAlgorithmicMedia",
    ])
    assert p_emb.returncode == 0, f"embed_provenance failed:\n{p_emb.stdout}\n{p_emb.stderr}"
    p_ver = _run([sys.executable, str(EMBED_PROVENANCE), "verify", str(final_mp4), "--json"])
    assert p_ver.returncode == 0 and json.loads(p_ver.stdout)["ok"] is True

    # 8. Assemble episode pack metadata, plan, licences.md, and publish_manifest.json
    speech_end = float(words_doc["words"][-1]["end"])
    end_card_dur = float(house_standards.get("qa_thresholds.end_card_min_s"))
    end_card_start = round(speech_end + 0.15, 3)
    plan = {
        "episode": {"id": "ep149-offline-e2e", "title": "Offline Studio E2E Test"},
        "brand": {"name": "Automatest"},
        "skills_used": ["source-ingest", "speech-trim", "word-captions-arabic-english", "loudness-mastering", "publish-gate"],
        "features": {"has_presenter": True, "has_bgm": False},
        "timing": {
            "speech": {"first_s": float(words_doc["words"][0]["start"]), "last_s": speech_end},
            "end_card": {"start_s": end_card_start, "duration_s": end_card_dur},
            "total_s": round(end_card_start + end_card_dur, 3),
        },
        "publish": False,
    }
    (ep / "plan" / "plan.yaml").write_text(yaml.safe_dump(plan, sort_keys=False), encoding="utf-8")
    (ep / "remotion" / "public" / "brand" / "brand-kit.json").write_text(
        json.dumps(
            {
                "brand": "Example Studio",
                "palette": {"bg": "#0F172A", "surface": "#162033", "accent": "#4ADE32"},
                "fonts": {"caption": "IBM Plex Sans Arabic"},
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    (ep / "licences.md").write_text(
        "# Licences\n"
        "- audio/voice_trim.wav: own-recording (synthetic offline studio presenter test plate, Apache-2.0)\n"
        "- renders/thumbnail_v5.png: self-made (Caliber v2.1 Safe-Grid v5.0 Pillow plate, Apache-2.0)\n",
        encoding="utf-8",
    )
    metadata = {
        "youtubeShorts": {
            "title": "تجربة معمارية استوديو كاليبر الجديدة",
            "description": "اختبار كامل لخط إنتاج الصوت والصورة والترجمة دون اتصال.\n#اختبار #برمجة",
            "pinnedComment": "ما رأيكم في خط الإنتاج الجديد؟",
        }
    }
    (ep / "data" / "publish_metadata.json").write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    final_sha = _sha256(final_mp4)
    manifest = {
        "schema": "video-producer/publish-manifest/v1",
        "video_id": "ep149-offline-e2e",
        "brand": "Automatest",
        "format": "short",
        "aspect_ratio": "9:16",
        "platform": "youtube",
        "final_file": "renders/final.mp4",
        "final_sha256": final_sha,
        "duration_s": trim_log["out_video_s"],
        "publish": False,
        "visibility": "private",
        "owner_yes": None,
        "metadata_file": "data/publish_metadata.json",
        "games": [],
        "rights": {
            "monetised": False,
            "owner_is_individual_creator": True,
            "commentary_present": True,
            "owner_policy_acceptance": {},
            "notices": [],
            "game_audio_in_final": False,
            "assets_complete": True,
            "third_party_audio_present": False,
            "broll_clips": [],
            "audio_assets": [
                {
                    "kind": "voice",
                    "file": "audio/voice_trim.wav",
                    "provenance": "own-recording",
                    "performer": "synthetic-offline-presenter",
                    "recorded_on": TODAY,
                },
                {
                    "kind": "image",
                    "file": "renders/thumbnail_v5.png",
                    "provenance": "self-made",
                    "source_note": "Generated offline via universal_safegrid_thumbnail_engine + Pillow",
                },
            ],
            "private_upload_check": {
                "status": "not_done",
                "performed_by": "owner",
                "checked_on": None,
                "evidence_file": None,
                "claim_text": None,
                "owner_decision": None,
            },
        },
        "declarations": {
            "made_for_kids": {"value": "no", "decided_by": "owner", "decided_on": TODAY},
            "ad_suitability": {
                "graphic_violence_in_first_s": False,
                "graphic_violence_in_thumbnail": False,
                "profanity_in_title_or_thumbnail": False,
                "sexual_content_in_game_story_or_title": False,
                "shocking_gameplay_focus": False,
                "first_seconds_checked_s": 15,
                "self_rating": "all_ads",
                "reviewed_by": "offline-e2e-suite",
                "reviewed_on": TODAY,
            },
            "originality": {
                "note": "Original offline synthetic studio pipeline validation plate with bespoke bilingual captions and Thumbnail v5.0 safe-grid.",
                "human_inputs": ["commentary", "original_script", "original_edit"],
                "template_only": False,
                "foreign_watermark_free": True,
                "repetition_check": {"compared_last_n": 5, "verdict": "distinct", "owner_override": False},
            },
        },
        "ai": {
            "voice_clone": False,
            "ai_dub": False,
            "realistic_ai_media": True,
            "ai_music_main_focus": False,
            "ai_presenter": False,
            "embedded_provenance": {
                "methods": ["xmp-iptc", "mdta"],
                "digital_source_type": digital_source_uri,
            },
            "on_screen_ai_text": False,
            "spoken_ai_disclosure": False,
            "studio_checkbox": {
                "value": "off",
                "decided_by": "owner",
                "decided_on": TODAY,
                "reminder_shown": True,
            },
        },
        "dubbing": {
            "auto_dub": {"state": "review_first", "read_on": TODAY, "read_from": "studio_settings"},
            "languages": [],
            "own_dubs": [],
        },
        "captions": {
            "burned_in": True,
            "burned_in_language": "ar",
            "sidecars": [
                {"lang": "ar", "file": "renders/final.ar.srt", "default_on": False},
                {"lang": "en", "file": "renders/final.en.srt", "default_on": False},
            ],
        },
        "delivery": {
            "target": "drive-job-folder",
            "job_folder": "offline-e2e-ep149",
            "done_prefix_rename": {"status": "not_renamed", "owner_yes": None},
        },
    }
    manifest_path = ep / "data" / "publish_manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    return {
        "ep": ep,
        "manifest_path": manifest_path,
        "manifest": manifest,
        "final_mp4": final_mp4,
        "final_sha": final_sha,
        "mastered_mp4": mastered_mp4,
        "thumb_png": thumb_png,
        "thumb_spec": thumb_spec,
        "thumb_eval": thumb_eval,
        "thumb_render_meta": thumb_render_meta,
        "edited_words": words_doc["words"],
        "measured_lufs": measured_lufs,
        "measured_tp": measured_tp,
        "trim_log": trim_log,
    }


@unittest.skipUnless(
    REQUIRE_TOOLS or (HAS_FFMPEG and HAS_MEDIA_DEPS),
    "ffmpeg/ffprobe + numpy/soundfile/Pillow/pyyaml required",
)
class TestEpic149OfflineStudioE2ETraceCellJourney(unittest.TestCase):
    """Real offline headless E2E studio render, Thumbnail v5.0, loudness, & publish_gate TraceCell suite."""

    def test_offline_headless_full_studio_pipeline_e2e(self) -> None:
        self.assertTrue(HAS_FFMPEG, "ffmpeg and ffprobe must be installed when REQUIRE_TOOLS=1")
        self.assertTrue(HAS_MEDIA_DEPS, "numpy, soundfile, Pillow, pyyaml must be installed when REQUIRE_TOOLS=1")

        import house_standards
        import multimodal_render_trajectory_and_eval_judge as fag
        import strata_studio_vram_lease_and_caption_guard as strata
        import studio_disney_12principles_remotion_gate as dmp
        import studio_done_gate_and_qa_tamper_guard as sky
        import studio_trace_dataset_and_caption_judge_gate as ovm

        t0 = time.monotonic()
        with tempfile.TemporaryDirectory(prefix="chaoscut-ep149-e2e-") as td:
            ep = Path(td) / "ep149"
            art = _build_full_studio_episode(ep)
            trace_out = ep / "qa" / "trace_cell_dev.json"

            # Run full publish_gate pre-delivery + live ffmpeg ebur128 loudness check + TraceCell export
            pg_proc = _run([
                sys.executable,
                str(PUBLISH_GATE),
                str(art["manifest_path"]),
                "--phase",
                "pre-delivery",
                "--check-loudness",
                "--today",
                TODAY,
                "--out-dir",
                str(ep / "qa" / "publish_gate"),
                "--trace-cell-out",
                str(trace_out),
                "--trace-partition",
                "dev",
                "--json",
            ])
            self.assertEqual(
                pg_proc.returncode,
                0,
                msg=f"publish_gate failed:\nstdout={pg_proc.stdout}\nstderr={pg_proc.stderr}",
            )
            rep = json.loads(pg_proc.stdout)
            self.assertEqual(rep["verdict"], "PASS", msg=json.dumps(rep, indent=2))
            self.assertEqual(rep["counts"]["FAIL"], 0)
            self.assertIn("loudness", rep)

            target_lufs = float(house_standards.get("loudness.integrated_lufs"))
            lufs_tol = float(house_standards.get("qa_thresholds.loudness_tol_lu"))
            tp_max = float(house_standards.get("loudness.true_peak_max_dbtp"))
            self.assertLessEqual(abs(rep["loudness"]["integrated_lufs"] - target_lufs), lufs_tol)
            self.assertLessEqual(rep["loudness"]["true_peak_dbtp"], tp_max)

            # Verify real artifacts on disk: mastered MP4 + Thumbnail PNG + TraceCell JSON receipt
            self.assertTrue(art["final_mp4"].is_file() and art["final_mp4"].stat().st_size > 10_000)
            self.assertTrue(art["thumb_png"].is_file() and art["thumb_png"].stat().st_size > 5_000)
            self.assertTrue(trace_out.is_file())
            self.assertGreaterEqual(art["thumb_eval"]["text_contrast_ratio"], 4.5)
            self.assertGreaterEqual(art["thumb_eval"]["border_contrast_ratio"], 3.0)
            self.assertGreaterEqual(art["thumb_eval"]["pixel_metrics"]["hook_pill_ink_px"], 100)
            for k, v in art["thumb_eval"]["pixel_metrics"].items():
                if k.endswith("_bleed_px"):
                    self.assertEqual(v, 0, f"Thumbnail overlay bled into UI occlusion zone: {k}={v}")

            # Verify immutable TraceCell receipt integrity and cross-partition leakage firewall
            exported = json.loads(trace_out.read_text(encoding="utf-8"))
            self.assertEqual(exported["schema"], "chaos-cut/studio-trace-cell/v1")
            self.assertEqual(exported["partition"], "dev")
            self.assertEqual(exported["episode_slugs"], ["ep149-offline-e2e"])
            self.assertEqual(len(exported["sha256"]), 64)
            rec = json.loads(exported["records"][0][1])
            self.assertEqual(rec["render_sha256"], art["final_sha"])
            self.assertEqual(rec["aspect"], "9:16")

            dev_cell = ovm.build_trace_cell(exported["cell_id"], exported["partition"], [rec])
            self.assertEqual(dev_cell.sha256, exported["sha256"])

            held_out_clean = ovm.build_trace_cell(
                "publish-gate:ep149-heldout-clean:pre-delivery",
                "held_out_final",
                [{"episode_slug": "ep149-heldout-clean", "aspect": "9:16", "take_id": "t1", "render_sha256": "f" * 64}],
            )
            self.assertTrue(ovm.verify_no_episode_leakage(dev_cell, held_out_clean))

            held_out_same_sha = ovm.build_trace_cell(
                "publish-gate:ep149-other-slug:pre-delivery",
                "held_out_final",
                [{"episode_slug": "ep149-other-slug", "aspect": "9:16", "take_id": "t2", "render_sha256": art["final_sha"]}],
            )
            with self.assertRaises(ValueError):
                ovm.verify_no_episode_leakage(dev_cell, held_out_same_sha)

            # Validate Wave E studio guards using real outputs from the executed offline pipeline
            # (real measured integrated_lufs/true_peak_dbtp, real edited bilingual caption text,
            # real Caliber v2.1 thumbnail palette, and real elapsed stage duration).
            edited_caption_line = " ".join(w["word"] for w in art["edited_words"])
            cap_ok, cap_reasons = strata.validate_bilingual_caption_tokens(
                logits=[0.9, 1.5, 2.2],
                text=edited_caption_line,
            )
            self.assertTrue(cap_ok, msg=f"caption token guard failed: {cap_reasons}")

            elapsed_ms = max(1, int((time.monotonic() - t0) * 1000))
            spans = [
                fag.RenderSpan("ep149-offline-e2e", st, "OK", elapsed_ms, 0, "#4ADE32", None, "unknown")
                for st in fag.REQUIRED_STAGES
            ]
            fag_verdict = fag.judge_render_span_tree(spans)
            self.assertEqual(fag_verdict["verdict"], "PASS")

            # Verify OVM trace span evaluator accepts the real measured LUFS & true peak from master_linear.sh
            # alongside our real Caliber v2.1 palette and exported bilingual captions (CPU runner validates
            # Formula v9.3 filter contract strings without claiming GPU deep-filter ran on CPU).
            ovm_eval = ovm.evaluate_studio_trace_span({
                "status": "scored",
                "integrated_lufs": rep["loudness"]["integrated_lufs"],
                "true_peak_dbtp": rep["loudness"]["true_peak_dbtp"],
                "vram_peak_mib": fag_verdict["peak_vram_mib"],
                "palette_hexes": ["#0F172A", "#162033", "#64748B", "#4ADE32"],
                "audio_filters": ["deep-filter --pf", "alimiter=level=0:limit=0.7943"],
                "bilingual_caption_spans": [
                    {"ar_text": edited_caption_line, "en_text": "Welcome to Caliber Lab.", "evidence_span_id": "span-ep149"}
                ],
            })
            self.assertTrue(ovm_eval["passed"], msg=f"OVM span failed: {ovm_eval['reasons']}")

            # Verify Caliber v2.1 motion & house-standards immutability contracts
            motion = dmp.evaluate_remotion_motion_gate(
                frame=45,
                fps=30,
                expression="interpolate(frame, [0, 30], [0, 1])",
                scale_x=1.04,
                scale_y=0.9615,
                is_rare_hero=True,
                anticipation_ms=96.0,
                anticipation_scale=0.96,
                palette_hexes=("#0F172A", "#162033", "#00335C", "#4ADE32"),
                rog_vram_mib=0,
                animated_properties=("transform", "opacity"),
                stagger_ms=50.0,
                stagger_item_count=4,
                animation_fill_mode="both",
                perspective_px=800.0,
                receding_darkening_ratio=0.22,
                enter_ms=280.0,
                exit_ms=154.0,
                rtl_caption_bounce=0.04,
            )
            self.assertTrue(motion["ok"], msg=f"motion violations: {motion['violations']}")

            std_snapshot = {
                "integrated_lufs_target": target_lufs,
                "true_peak_max_dbtp": tp_max,
                "vmaf_min": 92.0,
                "ocr_recall_min": 0.97,
                "dereverb_alimiter_level": 0,
                "publish_gate_check_count": 143,
                "four_zone_presenter_cleanup_required": True,
            }
            sample_qa_src = "def test_lufs(val: float) -> None:\n    assert val <= -13.0\n"
            sky_res = sky.evaluate_studio_pr_gate(
                std_snapshot,
                dict(std_snapshot),
                sample_qa_src,
                sample_qa_src,
                "def export_trace(slug: str) -> str:\n    return slug\n",
            )
            self.assertTrue(sky_res["passed"])

        elapsed = time.monotonic() - t0
        self.assertLess(elapsed, 60.0, f"Offline E2E journey exceeded 60s budget: {elapsed:.2f}s")

    def test_fail_closed_true_peak_missing_provenance_banned_model_and_thumbnail_occlusion(self) -> None:
        self.assertTrue(HAS_FFMPEG, "ffmpeg and ffprobe must be installed when REQUIRE_TOOLS=1")
        self.assertTrue(HAS_MEDIA_DEPS, "numpy, soundfile, Pillow, pyyaml must be installed when REQUIRE_TOOLS=1")

        import studio_trace_dataset_and_caption_judge_gate as ovm
        import synthetic_studio_plate as plate_gen

        with tempfile.TemporaryDirectory(prefix="chaoscut-ep149-failclosed-") as td:
            base = Path(td)
            ep = base / "ep149"
            art = _build_full_studio_episode(ep)

            def _run_gate_on(
                pack_dir: Path,
                final_override: Path | None = None,
                trace_out: Path | None = None,
            ) -> tuple[int, dict, set[str]]:
                cmd = [
                    sys.executable,
                    str(PUBLISH_GATE),
                    str(pack_dir / "data" / "publish_manifest.json"),
                    "--phase",
                    "pre-delivery",
                    "--check-loudness",
                    "--today",
                    TODAY,
                    "--out-dir",
                    str(pack_dir / "qa" / "publish_gate_neg"),
                    "--json",
                ]
                if final_override is not None:
                    cmd += ["--final", str(final_override)]
                if trace_out is not None:
                    cmd += ["--trace-cell-out", str(trace_out)]
                proc = _run(cmd)
                self.assertIn(proc.returncode, (0, 1), msg=f"unexpected rc={proc.returncode} stderr={proc.stderr}")
                rep = json.loads(proc.stdout)
                failed_ids = {r["id"] for r in rep["results"] if r["status"] == "FAIL"}
                return proc.returncode, rep, failed_ids

            # 1. Fail-closed: Loudness exceeds true-peak ceiling (> -1.5 dBTP)
            hot_raw = ep / "work" / "hot_clipping_raw.mp4"
            hot_final = ep / "renders" / "hot_clipping_final.mp4"
            plate_gen.generate_hot_true_peak_mp4(hot_raw, duration_s=2.0)
            p_emb_hot = _run([
                sys.executable,
                str(EMBED_PROVENANCE),
                "embed",
                str(hot_raw),
                str(hot_final),
                "--source-type",
                "compositeWithTrainedAlgorithmicMedia",
            ])
            self.assertEqual(p_emb_hot.returncode, 0, p_emb_hot.stderr)

            ep_hot = base / "ep_hot"
            shutil.copytree(ep, ep_hot)
            m_hot = json.loads((ep_hot / "data" / "publish_manifest.json").read_text(encoding="utf-8"))
            m_hot["final_file"] = "renders/hot_clipping_final.mp4"
            m_hot["final_sha256"] = _sha256(ep_hot / "renders" / "hot_clipping_final.mp4")
            (ep_hot / "data" / "publish_manifest.json").write_text(json.dumps(m_hot, ensure_ascii=False, indent=2), encoding="utf-8")

            hot_trace = ep_hot / "qa" / "must_not_exist_trace.json"
            rc_hot, rep_hot, fails_hot = _run_gate_on(ep_hot, trace_out=hot_trace)
            self.assertEqual(rc_hot, 1)
            self.assertEqual(rep_hot["verdict"], "FAIL")
            self.assertIn("final.format.true_peak", fails_hot, msg=f"fails={fails_hot}")
            self.assertFalse(hot_trace.exists(), "publish_gate must not write TraceCell receipt on FAIL")

            # Confirm OVM trace evaluator and qa_gate.sh ALSO fail closed on the hot file's measured true peak
            ovm_hot = ovm.evaluate_studio_trace_span({
                "status": "scored",
                "integrated_lufs": rep_hot["loudness"]["integrated_lufs"],
                "true_peak_dbtp": rep_hot["loudness"]["true_peak_dbtp"],
                "vram_peak_mib": 4000,
                "palette_hexes": ["#0F172A", "#4ADE32"],
                "audio_filters": ["deep-filter --pf", "alimiter=level=0:limit=0.7943"],
                "bilingual_caption_spans": [{"ar_text": "اختبار", "en_text": "Test", "evidence_span_id": "s1"}],
            })
            self.assertFalse(ovm_hot["passed"])
            self.assertIn("true_peak_exceeded", ovm_hot["reasons"])

            qa_env = {**os.environ, "QA_PROFILE": "generic", "VP_PYTHON": sys.executable}
            qa_hot = _run(["bash", str(QA_GATE), str(ep_hot / "renders" / "hot_clipping_final.mp4")], env=qa_env)
            self.assertNotEqual(qa_hot.returncode, 0, msg=qa_hot.stdout)
            self.assertIn("FAIL true_peak", qa_hot.stdout)

            # 2. Fail-closed: Provenance log missing (licences.md removed) AND missing embedded XMP provenance
            ep_no_prov = base / "ep_no_prov"
            shutil.copytree(ep, ep_no_prov)
            (ep_no_prov / "licences.md").unlink()
            rc_np, rep_np, fails_np = _run_gate_on(ep_no_prov)
            self.assertEqual(rc_np, 1)
            self.assertEqual(rep_np["verdict"], "FAIL")
            self.assertIn("structure.licences_md", fails_np, msg=f"fails={fails_np}")
            self.assertIn("rights.audio.licences_md", fails_np, msg=f"fails={fails_np}")

            # Mastered MP4 before embed_provenance lacks XMP digitalSourceType -> fails ai.provenance.embedded
            ep_no_xmp = base / "ep_no_xmp"
            shutil.copytree(ep, ep_no_xmp)
            m_noxmp = json.loads((ep_no_xmp / "data" / "publish_manifest.json").read_text(encoding="utf-8"))
            m_noxmp["final_file"] = "work/mastered.mp4"
            m_noxmp["final_sha256"] = _sha256(ep_no_xmp / "work" / "mastered.mp4")
            (ep_no_xmp / "data" / "publish_manifest.json").write_text(json.dumps(m_noxmp, ensure_ascii=False, indent=2), encoding="utf-8")
            rc_nx, rep_nx, fails_nx = _run_gate_on(ep_no_xmp)
            self.assertEqual(rc_nx, 1)
            self.assertIn("ai.provenance.embedded", fails_nx, msg=f"fails={fails_nx}")

            # 3. Fail-closed: Banned non-commercial model name appears in metadata (incl. ZWSP/versioned/nested AI)
            for idx, banned_model in enumerate((
                "Fish-Speech",
                "Fish\u200b-Speech",
                "MusicGen",
                "RVRT",
                "GFPGANv1.4",
                "RealESRGANx4plus",
            )):
                with self.subTest(banned_model=banned_model):
                    ep_ban = base / f"ep_ban_{idx}"
                    shutil.copytree(ep, ep_ban)
                    meta_p = ep_ban / "data" / "publish_metadata.json"
                    meta = json.loads(meta_p.read_text(encoding="utf-8"))
                    meta["youtubeShorts"]["description"] += f"\nأداة محظورة: {banned_model}"
                    meta_p.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
                    rc_ban, rep_ban, fails_ban = _run_gate_on(ep_ban)
                    self.assertEqual(rc_ban, 1)
                    self.assertEqual(rep_ban["verdict"], "FAIL")
                    self.assertIn("ai.hygiene.no_banned_models", fails_ban, msg=f"fails={fails_ban}")

            # Nested AI manifest dict with banned model must also fail closed
            ep_nested = base / "ep_ban_nested_ai"
            shutil.copytree(ep, ep_nested)
            m_nested = json.loads((ep_nested / "data" / "publish_manifest.json").read_text(encoding="utf-8"))
            m_nested["ai"]["models"] = [{"name": "MuseTalk1.5"}]
            (ep_nested / "data" / "publish_manifest.json").write_text(json.dumps(m_nested, ensure_ascii=False, indent=2), encoding="utf-8")
            rc_nest, rep_nest, fails_nest = _run_gate_on(ep_nested)
            self.assertEqual(rc_nest, 1)
            self.assertIn("ai.hygiene.no_banned_models", fails_nest, msg=f"fails={fails_nest}")

            # 4. Fail-closed: Thumbnail v5.0 safe-grid guards against YouTube Shorts / TikTok & IG UI occlusion zones
            # 4a. Bottom Shorts/TikTok chrome occlusion (y >= 1500) verified on BOTH geometry and rendered PNG pixels
            spec_bottom = copy.deepcopy(art["thumb_spec"])
            spec_bottom["geometry"]["rects"]["hookPill"] = {"x0": 150, "y0": 1520, "x1": 930, "y1": 1600}
            bad_png = base / "thumb_bottom_occluded.png"
            bad_meta = plate_gen.render_thumbnail_v5_png(spec_bottom, bad_png)
            ev_bottom = plate_gen.verify_thumbnail_v5_shorts_tiktok_contract(spec_bottom, bad_png, render_meta=bad_meta)
            self.assertFalse(ev_bottom["passed"])
            self.assertTrue(
                any("shorts_tiktok_bottom_chrome" in e for e in ev_bottom["errors"]),
                msg=ev_bottom["errors"],
            )
            self.assertTrue(
                any("thumbnail.pixel_occlusion.shorts_tiktok_bottom_chrome" in e for e in ev_bottom["errors"]),
                msg=ev_bottom["errors"],
            )

            # 4b. Right-rail Shorts/TikTok action buttons occlusion (x >= 936)
            spec_right = copy.deepcopy(art["thumb_spec"])
            spec_right["geometry"]["rects"]["hookPill"] = {"x0": 110, "y0": 1416, "x1": 970, "y1": 1496}
            ev_right = plate_gen.verify_thumbnail_v5_shorts_tiktok_contract(spec_right)
            self.assertFalse(ev_right["passed"])
            self.assertTrue(
                any("shorts_tiktok_right_rail" in e for e in ev_right["errors"]),
                msg=ev_right["errors"],
            )

            # 4c. Top Shorts/TikTok bar occlusion (y < 180)
            spec_top = copy.deepcopy(art["thumb_spec"])
            spec_top["geometry"]["rects"]["brandCornerBug"] = {"x0": 76, "y0": 60, "x1": 296, "y1": 132}
            ev_top = plate_gen.verify_thumbnail_v5_shorts_tiktok_contract(spec_top)
            self.assertFalse(ev_top["passed"])
            self.assertTrue(
                any("shorts_tiktok_top_bar" in e for e in ev_top["errors"]),
                msg=ev_top["errors"],
            )

            # 4d. IG Pin/Reel badge occlusion
            spec_ig = copy.deepcopy(art["thumb_spec"])
            spec_ig["geometry"]["rects"]["brandCornerBug"] = {"x0": 890, "y0": 260, "x1": 1060, "y1": 332}
            ev_ig = plate_gen.verify_thumbnail_v5_shorts_tiktok_contract(spec_ig)
            self.assertFalse(ev_ig["passed"])
            self.assertTrue(
                any("ig_pin_reel_badge" in e for e in ev_ig["errors"]),
                msg=ev_ig["errors"],
            )

    def test_r2_chunk_words_and_validate_licences_edge_cases(self) -> None:
        import validate_licences as vl

        cw_spec = importlib.util.spec_from_file_location("chunk_words_r2", str(CHUNK_WORDS))
        assert cw_spec is not None and cw_spec.loader is not None
        cw = importlib.util.module_from_spec(cw_spec)
        cw_spec.loader.exec_module(cw)

        # Consecutive Arabic boundary prepositions must not ping-pong or leave dangling orphans
        for words_list, mw in (
            (["في", "من", "في", "عرض"], 2),
            (["كلمة", "في", "من", "إن", "عرض", "جديد"], 3),
        ):
            timed = [{"word": w, "start": i * 0.22, "end": i * 0.22 + 0.20} for i, w in enumerate(words_list)]
            groups = cw.build_word_groups(timed, max_words=mw)
            self.assertEqual(cw.find_dangling_orphans(timed, groups), [], msg=(words_list, groups))

        # Single-group out-of-bounds indices must raise ValueError (not silently pass)
        sample_w = [{"word": "أهلاً", "start": 0.0, "end": 0.2}]
        for bad_groups in ([[0, 99]], [[-1, 0]], [[True, 0]]):
            with self.assertRaises(ValueError):
                cw.find_dangling_orphans(sample_w, bad_groups)

        # Invalid max_words (bool / zero / negative) raises ValueError
        for bad_mw in (False, True, 0, -2):
            with self.assertRaises(ValueError):
                cw.build_word_groups(sample_w, max_words=bad_mw)

        # Nested dict with ZWSP banned model & cloud path traversal fail closed in validate_licences
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            nested_probs = vl.check_asset(root, {"id": "a1", "extra": {"model": "Fish\u200b-Speech"}})
            self.assertTrue(any("fish-speech" in p for p in nested_probs), nested_probs)
            trav_probs = vl.check_asset(
                root,
                {"id": "c1", "source": "cloud", "provenance_md": "../outside.md", "original_file": "../secret.mp4"},
            )
            self.assertTrue(any("unsafe provenance path" in p for p in trav_probs), trav_probs)
            self.assertTrue(any("unsafe original C2PA" in p for p in trav_probs), trav_probs)


if __name__ == "__main__":
    unittest.main()
