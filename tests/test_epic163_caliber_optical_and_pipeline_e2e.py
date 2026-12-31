#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Epic #163: Brand-neutral Caliber v2.1 Remotion optical alignment, brand-overlay/v1,
SPDX allowlist, and real offline 5-second full-pipeline render E2E tests.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
SHARED_SCRIPTS = REPO_ROOT / "shared" / "scripts"
CI_SCRIPTS = REPO_ROOT / "scripts" / "ci"
PUBLISH_GATE_DIR = REPO_ROOT / "skills" / "publish-gate" / "scripts"
for _p in (SHARED_SCRIPTS, CI_SCRIPTS, PUBLISH_GATE_DIR):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import astryx_token_bleed_and_motion_spec_gate as astryx_gate  # noqa: E402
import brand_overlay  # noqa: E402
import check_caliber_brand  # noqa: E402
import house_standards  # noqa: E402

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

PRIMITIVES_TS = REPO_ROOT / "remotion" / "src" / "caliber" / "CaliberV21MotionPrimitives.ts"
MOTION_KIT_TSX = REPO_ROOT / "remotion" / "src" / "caliber" / "CaliberV21MotionKit.tsx"
REMOTION_INDEX_TS = REPO_ROOT / "remotion" / "src" / "index.ts"

HAS_NODE = shutil.which("node") is not None
HAS_FFMPEG = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))
HAS_MEDIA_DEPS = all(
    importlib.util.find_spec(mod) is not None
    for mod in ("numpy", "soundfile", "PIL", "yaml")
)
REQUIRE_TOOLS = os.environ.get("REQUIRE_TOOLS", "").strip() == "1"
TODAY = "2026-12-31"
_OVERLAY_ENV_VARS = ("CHAOSCUT_BRAND_OVERLAY", "AUTOMATEST_BRAIN_DIR", "CHAOSCUT_BRAND_OVERLAY_PATH", "CHAOSCUT_BRAND_OVERLAY_STRICT")
SCALE_ZERO_RE = re.compile(r"\bscale(?:3d|x|y|z)?\(\s*0+(?:\.0+)?\s*[,)]", re.IGNORECASE)
BARE_100VH_RE = re.compile(r"\b100(?:\.0+)?vh\b", re.IGNORECASE)
BANNED_LICENSE_RE = re.compile(r"\b(?:cc-by-nc|gpl|agpl|s-lab|non-commercial|community\s+license)\b", re.IGNORECASE)


def _run(
    cmd: list[str],
    *,
    cwd: Path = REPO_ROOT,
    env: dict[str, str] | None = None,
    timeout: int = 90,
) -> subprocess.CompletedProcess[str]:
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


def _valid_brand_overlay_v1() -> dict[str, Any]:
    return {
        "schema": "brand-overlay/v1",
        "designSystem": "caliber-v2.1",
        "brandId": "neutral-test-studio",
        "brandName": "Neutral Test Studio",
        "shortName": "NTS",
        "handle": "@neutral-test",
        "palettes": {
            "light": {
                "canvas": "#FFFFFF",
                "raised": "#F8FAFC",
                "ink": "#0F172A",
                "border": "#CBD5E1",
                "accent": "#00335C",
            },
            "dark": {
                "canvas": "#0F172A",
                "raised": "#162033",
                "ink": "#F8FAFC",
                "border": "#64748B",
                "accent": "#4ADE32",
            },
        },
        "fonts": {
            "latinPrimary": "IBM Plex Sans",
            "arabicPrimary": "IBM Plex Sans Arabic",
            "mono": "IBM Plex Mono",
            "rtl": {
                "direction": "rtl",
                "fontFamily": "IBM Plex Sans Arabic",
                "logicalAlignment": "start",
                "fallbackStack": ["IBM Plex Sans", "sans-serif"],
            },
        },
        "motion": {
            "curves": {
                "enter": [0.22, 1.0, 0.36, 1.0],
                "exit": [0.4, 0.0, 1.0, 1.0],
                "standard": {"type": "spring", "stiffness": 260, "damping": 24, "mass": 1},
            },
            "reducedMotionMs": 0,
            "rtlLogical": True,
        },
        "videoSpec": {"width": 1080, "height": 1920, "fps": 30, "aspectRatio": "9:16"},
    }


@unittest.skipUnless(
    REQUIRE_TOOLS or (HAS_FFMPEG and HAS_MEDIA_DEPS),
    "ffmpeg/ffprobe + numpy/soundfile/Pillow/pyyaml required",
)
class TestEpic163OfflineFullPipelineE2E(unittest.TestCase):
    """Test 1: Real offline 5-second synthetic-plate full-pipeline render & TraceCell export."""

    def test_five_second_offline_full_pipeline_e2e(self) -> None:
        self.assertTrue(HAS_FFMPEG, "ffmpeg/ffprobe required")
        self.assertTrue(HAS_MEDIA_DEPS, "numpy/soundfile/Pillow/pyyaml required")

        import srtlib
        import studio_trace_dataset_and_caption_judge_gate as ovm
        import synthetic_studio_plate as plate_gen
        import universal_safegrid_thumbnail_engine as thumb_engine
        import yaml

        with tempfile.TemporaryDirectory(prefix="chaoscut-ep163-e2e-") as td:
            ep = Path(td) / "ep163"
            for sub in ("intake", "data", "audio", "work", "renders", "qa", "plan", "remotion/public/brand"):
                (ep / sub).mkdir(parents=True, exist_ok=True)

            # 1. Real synthetic 5-second 1080x1920 30fps video + clean speech WAV
            plate = plate_gen.generate_synthetic_plate(ep / "source", duration_s=5.0)
            raw_mp4: Path = plate["raw_mp4"]
            raw_wav: Path = plate["raw_wav"]
            words_src: Path = plate["words_source"]
            raw_sha_before = _sha256(raw_mp4)
            self.assertEqual((plate["width"], plate["height"], plate["fps"]), (1080, 1920, 30))
            self.assertAlmostEqual(plate["duration_s"], 5.0, places=3)

            # 2. ingest_probe
            ingest_proc = _run([
                sys.executable,
                str(INGEST_PROBE),
                str(raw_mp4),
                "--role",
                "presenter",
                "--out-dir",
                str(ep / "intake"),
            ])
            self.assertEqual(ingest_proc.returncode, 0, ingest_proc.stdout + ingest_proc.stderr)
            intake_rep = json.loads((ep / "intake" / "intake_report.json").read_text(encoding="utf-8"))
            self.assertIn(intake_rep["verdict"], ("pass", "warn"), intake_rep)
            file_checks = {c["id"]: c["verdict"] for c in intake_rep["files"][0]["checks"]}
            self.assertNotIn("fail", file_checks.values(), file_checks)
            self.assertEqual(_sha256(raw_mp4), raw_sha_before)

            # 3. speech-trim (propose_edl -> review_edl approve -> render_trim)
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
            self.assertEqual(p_edl.returncode, 0, p_edl.stdout + p_edl.stderr)
            edl_data = json.loads(edl_path.read_text(encoding="utf-8"))
            kept_s = sum(float(s["outDur"]) for s in edl_data["segments"])
            self.assertGreater(kept_s, 0.5)
            self.assertLess(kept_s, 5.0)

            p_app = _run([
                sys.executable,
                str(REVIEW_EDL),
                "approve",
                "--edl",
                str(edl_path),
                "--by",
                "ep163-offline-e2e",
            ])
            self.assertEqual(p_app.returncode, 0, p_app.stdout + p_app.stderr)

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
            self.assertEqual(p_trim.returncode, 0, p_trim.stdout + p_trim.stderr)
            trim_log = json.loads(p_trim.stdout)
            self.assertLess(trim_log["av_diff_frames"], 1.0, trim_log)

            # 4. Bilingual Arabic/English word caption timing (remap -> chunk -> sidecar SRT)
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
            self.assertEqual(p_remap.returncode, 0, p_remap.stdout + p_remap.stderr)
            words_doc = json.loads(edited_words.read_text(encoding="utf-8"))
            self.assertEqual(words_doc.get("timeline"), "edited")
            edited_line = " ".join(w["word"] for w in words_doc["words"])
            self.assertIn("Lab", edited_line)
            self.assertIn("كاليبر", edited_line)

            groups_json = ep / "data" / "caption_groups.json"
            p_chunk = _run([
                sys.executable,
                str(CHUNK_WORDS),
                str(edited_words),
                "--out",
                str(groups_json),
                "--check",
            ])
            self.assertEqual(p_chunk.returncode, 0, p_chunk.stdout + p_chunk.stderr)
            self.assertEqual(json.loads(p_chunk.stdout)["orphans"], 0)

            ar_srt = ep / "renders" / "final.ar.srt"
            en_srt = ep / "renders" / "final.en.srt"
            en_cues_json = ep / "data" / "cues_en.json"
            en_cues_json.write_text(
                json.dumps([{"start": 0.12, "end": 1.72, "text": "Welcome to Caliber Lab."}]),
                encoding="utf-8",
            )
            self.assertEqual(
                _run([sys.executable, str(EXPORT_SRT), "--words", str(edited_words), "--lang", "ar", "--out", str(ar_srt)]).returncode,
                0,
            )
            self.assertEqual(
                _run([sys.executable, str(EXPORT_SRT), "--cues", str(en_cues_json), "--lang", "en", "--out", str(en_srt)]).returncode,
                0,
            )
            self.assertEqual(srtlib.main(["check", str(ar_srt), "--duration", str(trim_log["out_video_s"] + 0.5)]), 0)
            self.assertEqual(srtlib.main(["check", str(en_srt), "--duration", str(trim_log["out_video_s"] + 0.5)]), 0)

            if REQUIRE_TOOLS:
                self.assertTrue(HAS_NODE, "node runtime required when REQUIRE_TOOLS=1")
            if HAS_NODE:
                bdi_script = (
                    f'import assert from "node:assert/strict";'
                    f'import {{ wrapMixedScriptBdi }} from {json.dumps(PRIMITIVES_TS.as_uri())};'
                    f'const wrapped = wrapMixedScriptBdi({json.dumps(edited_line)});'
                    f'assert.ok(wrapped.includes(\'<bdi dir="ltr">Lab</bdi>\'), wrapped);'
                    f'console.log("bdi_ok");'
                )
                bdi_proc = _run(["node", "--input-type=module", "-e", bdi_script], timeout=30)
                self.assertEqual(bdi_proc.returncode, 0, bdi_proc.stderr + bdi_proc.stdout)
                self.assertIn("bdi_ok", bdi_proc.stdout)

            # 5. Thumbnail v5.0 safe-grid PNG
            thumb_spec = thumb_engine.build_thumbnail_spec(
                aspect="9:16",
                hook_text="CALIBER // تجربة",
                requested_logo_id="Playwright®",
                mentioned_entities=["Playwright"],
                crown_y=360,
                hook_pill_w=780,
            )
            thumb_png = ep / "renders" / "thumbnail_v5.png"
            thumb_meta = plate_gen.render_thumbnail_v5_png(thumb_spec, thumb_png)
            thumb_eval = plate_gen.verify_thumbnail_v5_shorts_tiktok_contract(
                thumb_spec, thumb_png, render_meta=thumb_meta
            )
            self.assertTrue(thumb_eval["passed"], thumb_eval["errors"])

            # 6. Loudness mastering & measurement (-14.0 LUFS +/- 1.0, peak <= -1.5 dBTP)
            mastered_mp4 = ep / "work" / "mastered.mp4"
            loudness_rep = ep / "qa" / "loudness_report.txt"
            sub_env = {**os.environ, "PATH": f"{Path(sys.executable).parent}:{os.environ.get('PATH', '')}"}
            p_master = _run(["bash", str(MASTER_LINEAR), str(trim_mp4), str(mastered_mp4), str(loudness_rep)], env=sub_env)
            self.assertEqual(p_master.returncode, 0, p_master.stdout + p_master.stderr)

            measure_rep = ep / "qa" / "measure_loudness.txt"
            p_meas = _run(["bash", str(MEASURE_LOUDNESS), str(mastered_mp4), str(measure_rep)], env=sub_env)
            self.assertEqual(p_meas.returncode, 0, p_meas.stdout + p_meas.stderr)
            measured_lufs, measured_tp = _parse_measure_loudness(p_meas.stdout)
            target_lufs = float(house_standards.get("loudness.integrated_lufs"))
            lufs_tol = float(house_standards.get("qa_thresholds.loudness_tol_lu"))
            tp_max = float(house_standards.get("loudness.true_peak_max_dbtp"))
            self.assertLessEqual(abs(measured_lufs - target_lufs), lufs_tol, f"LUFS={measured_lufs}")
            self.assertLessEqual(measured_tp, tp_max, f"TP={measured_tp}")

            # 7. embed_provenance
            allowed_dst = house_standards.get("publish_gate.ai_disclosure.allowed_digital_source_types")
            digital_source_uri = next(u for u in allowed_dst if u.endswith("/compositeWithTrainedAlgorithmicMedia"))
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
            self.assertEqual(p_emb.returncode, 0, p_emb.stdout + p_emb.stderr)
            p_ver = _run([sys.executable, str(EMBED_PROVENANCE), "verify", str(final_mp4), "--json"])
            self.assertEqual(p_ver.returncode, 0, p_ver.stdout + p_ver.stderr)
            self.assertIs(json.loads(p_ver.stdout)["ok"], True)

            # 8. publish_gate TraceCell export
            speech_end = float(words_doc["words"][-1]["end"])
            end_card_dur = float(house_standards.get("qa_thresholds.end_card_min_s"))
            end_card_start = round(speech_end + 0.15, 3)
            plan = {
                "episode": {"id": "ep163-offline-e2e", "title": "Epic 163 Offline E2E"},
                "brand": {"name": "Example Studio"},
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
                ) + "\n",
                encoding="utf-8",
            )
            (ep / "licences.md").write_text(
                "# Licences\n"
                "- audio/voice_trim.wav: own-recording (synthetic offline test plate, Apache-2.0)\n"
                "- renders/thumbnail_v5.png: self-made (Caliber v2.1 safe-grid Pillow plate, Apache-2.0)\n",
                encoding="utf-8",
            )
            (ep / "data" / "publish_metadata.json").write_text(
                json.dumps(
                    {
                        "youtubeShorts": {
                            "title": "تجربة كاليبر المحايدة بالكامل",
                            "description": "اختبار خط الإنتاج الكامل دون اتصال.\n#اختبار #كاليبر",
                            "pinnedComment": "كيف تبدو المحاذاة البصرية؟",
                        }
                    },
                    ensure_ascii=False,
                    indent=2,
                ) + "\n",
                encoding="utf-8",
            )
            final_sha = _sha256(final_mp4)
            manifest = {
                "schema": "video-producer/publish-manifest/v1",
                "video_id": "ep163-offline-e2e",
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
                        "reviewed_by": "ep163-offline-e2e",
                        "reviewed_on": TODAY,
                    },
                    "originality": {
                        "note": "Original offline synthetic 5s studio pipeline validation plate with bilingual captions and Thumbnail v5.0 safe-grid.",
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
                    "job_folder": "offline-e2e-ep163",
                    "done_prefix_rename": {"status": "not_renamed", "owner_yes": None},
                },
            }
            manifest_path = ep / "data" / "publish_manifest.json"
            manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

            trace_out = ep / "qa" / "trace_cell_ep163.json"
            pg_proc = _run([
                sys.executable,
                str(PUBLISH_GATE),
                str(manifest_path),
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
            self.assertEqual(pg_proc.returncode, 0, pg_proc.stdout + pg_proc.stderr)
            rep = json.loads(pg_proc.stdout)
            self.assertEqual(rep["verdict"], "PASS", json.dumps(rep, indent=2))
            self.assertEqual(rep["counts"]["FAIL"], 0)
            self.assertLessEqual(abs(rep["loudness"]["integrated_lufs"] - target_lufs), lufs_tol)
            self.assertLessEqual(rep["loudness"]["true_peak_dbtp"], tp_max)

            exported = json.loads(trace_out.read_text(encoding="utf-8"))
            self.assertEqual(exported["schema"], "chaos-cut/studio-trace-cell/v1")
            rec = json.loads(exported["records"][0][1])
            self.assertEqual(rec["render_sha256"], final_sha)
            rebuilt = ovm.build_trace_cell(exported["cell_id"], exported["partition"], [rec])
            self.assertEqual(rebuilt.sha256, exported["sha256"])


class TestEpic163MotionPrimitivesAndOpticalAlignment(unittest.TestCase):
    """Test 2: Node TS runtime proof + AST hygiene + Pillow pixel-centroid optical alignment proof."""

    def test_remotion_kit_exports_optical_metadata_and_passes_ast_hygiene(self) -> None:
        kit_src = MOTION_KIT_TSX.read_text(encoding="utf-8")
        prim_src = PRIMITIVES_TS.read_text(encoding="utf-8")
        idx_src = REMOTION_INDEX_TS.read_text(encoding="utf-8")

        for path, src in ((PRIMITIVES_TS, prim_src), (MOTION_KIT_TSX, kit_src), (REMOTION_INDEX_TS, idx_src)):
            self.assertNotIn("\u2014", src, f"U+2014 em-dash in {path}")
            self.assertIsNone(SCALE_ZERO_RE.search(src), f"scale(0) in {path}")
            self.assertIsNone(BARE_100VH_RE.search(src), f"bare 100vh in {path}")
            found_hexes = {h.upper() for h in re.findall(r"#[0-9A-Fa-f]{6}\b", src)}
            banned = sorted(found_hexes & set(check_caliber_brand.BANNED_LEGACY_HEX))
            self.assertEqual(banned, [], f"banned legacy hexes in {path}: {banned}")
            fx = astryx_gate.audit_remotion_react_effects(src)
            self.assertTrue(fx["ok"], f"{path}: {fx}")
            self.assertEqual(astryx_gate.audit_rtl_logical_props_and_arabic_spans(src), [], f"{path}")

        self.assertIn("export const CALIBER_OPTICAL_MIDLINE_TOLERANCE_PX = 1.5 as const;", prim_src)
        self.assertIn("export function evaluateOpticalAlignment(", prim_src)
        self.assertIn("export const OpticalAlignedRow", kit_src)
        self.assertIn("data-optical-midline-tolerance-px={CALIBER_OPTICAL_MIDLINE_TOLERANCE_PX}", kit_src)
        self.assertIn("data-inline-polarity={isRtl ? -1 : 1}", kit_src)
        self.assertIn("assertNonNegativeSpacing(gapPx", kit_src)
        self.assertIn("assertNonNegativeSpacing(paddingInlinePx", kit_src)
        self.assertIn("assertNonNegativeSpacing(paddingBlockPx", kit_src)
        self.assertIn("OpticalAlignedRow", idx_src)
        self.assertIn("type OpticalAlignedRowProps", idx_src)

    @unittest.skipUnless(HAS_NODE, "node runtime required")
    def test_node_motion_primitives_reduced_motion_rtl_and_optical_alignment(self) -> None:
        script = f"""
import assert from "node:assert/strict";
import {{
  CALIBER_BANNED_LEGACY_HEXES,
  CALIBER_NEUTRAL_BRAND_NAME,
  CALIBER_OPTICAL_MIDLINE_TOLERANCE_PX,
  CALIBER_SHAFT_SAPPHIRE_HEX,
  evaluateConfirmPulse,
  evaluateOpticalAlignment,
  evaluateOpticalIconSwap,
  evaluateSharedElementMorph,
  resolveOverlayBrandTokens,
}} from {json.dumps(PRIMITIVES_TS.as_uri())};

assert.equal(CALIBER_OPTICAL_MIDLINE_TOLERANCE_PX, 1.5);
assert.equal(CALIBER_NEUTRAL_BRAND_NAME, "Example Studio");

// ConfirmPulse (220ms), SharedElementMorph (320ms), OpticalIconSwap (180ms) + reducedMotion 0ms
const pulse = evaluateConfirmPulse(3, 30, {{ durationMs: 220 }});
const pulseRm = evaluateConfirmPulse(3, 30, {{ durationMs: 220, reducedMotion: true }});
assert.ok(pulse.scale > 1.0 && pulse.scale <= 1.04);
assert.equal(pulseRm.scale, 1);

const morph = evaluateSharedElementMorph(
  5, 30,
  {{ x: 0, y: 0, scaleX: 0.94, scaleY: 0.94 }},
  {{ x: 100, y: 40, scaleX: 1, scaleY: 1 }},
  {{ durationMs: 320 }},
);
const morphRm = evaluateSharedElementMorph(
  5, 30,
  {{ x: 0, y: 0, scaleX: 0.94, scaleY: 0.94 }},
  {{ x: 100, y: 40, scaleX: 1, scaleY: 1 }},
  {{ durationMs: 320, reducedMotion: true }},
);
assert.ok(morph.x > 0 && morph.x < 100);
assert.equal(morphRm.x, 100);
assert.equal(morphRm.y, 40);

const swap = evaluateOpticalIconSwap(2, 30, {{ durationMs: 180 }});
const swapRm = evaluateOpticalIconSwap(2, 30, {{ durationMs: 180, reducedMotion: true }});
assert.ok(swap.incomingOpacity > 0 && swap.incomingOpacity < 1);
assert.equal(swapRm.outgoingOpacity, 0);
assert.equal(swapRm.incomingOpacity, 1);

// Neutral fallback and legacy hex blocklist
const dark = resolveOverlayBrandTokens("dark");
assert.equal(dark.brandName, "Example Studio");
assert.equal(dark.reduced_motion_ms, 0);
for (const hex of CALIBER_BANNED_LEGACY_HEXES) {{
  assert.throws(() => resolveOverlayBrandTokens("dark", {{ accent: hex }}), RangeError);
}}
assert.throws(() => resolveOverlayBrandTokens("dark", {{ accent: CALIBER_SHAFT_SAPPHIRE_HEX }}), RangeError);

// Optical alignment pass at 0px and exact 1.5px boundary, LTR (+1) and RTL (-1)
const container = {{ x: 0, y: 0, width: 400, height: 120 }};
const passLtrExact = evaluateOpticalAlignment(
  {{ x: 24, y: 36, width: 200, height: 48 }},
  {{ x: 328, y: 37.5, width: 48, height: 48 }},
  {{ direction: "ltr", requireHorizontalBalance: true, containerBox: container }},
);
assert.equal(passLtrExact.withinTolerance, true);
assert.equal(passLtrExact.verticalMidlineDeltaPx, 1.5);
assert.equal(passLtrExact.horizontalBalanceDeltaPx, 0);
assert.equal(passLtrExact.logicalInlinePolarity, 1);
assert.deepEqual(passLtrExact.violations, []);

const passRtl = evaluateOpticalAlignment(
  {{ x: 176, y: 36, width: 200, height: 48 }},
  {{ x: 24, y: 37.2, width: 48, height: 48 }},
  {{ direction: "rtl", requireHorizontalBalance: true, containerBox: container }},
);
assert.equal(passRtl.withinTolerance, true);
assert.equal(passRtl.logicalInlinePolarity, -1);
assert.equal(passRtl.verticalMidlineDeltaPx, 1.2);
assert.deepEqual(passRtl.violations, []);

// Fail-closed at 1.6px vertical midline drift
const failDrift = evaluateOpticalAlignment(
  {{ x: 24, y: 36, width: 200, height: 48 }},
  {{ x: 328, y: 37.6, width: 48, height: 48 }},
  {{ direction: "ltr" }},
);
assert.equal(failDrift.withinTolerance, false);
assert.equal(failDrift.verticalMidlineDeltaPx, 1.6);
assert.ok(failDrift.violations.includes("OPTICAL_VERTICAL_MIDLINE_DRIFT"));

// Fail-closed horizontal imbalance and container overflow
const failBal = evaluateOpticalAlignment(
  {{ x: 12, y: 36, width: 200, height: 48 }},
  {{ x: 328, y: 36, width: 48, height: 48 }},
  {{ direction: "ltr", requireHorizontalBalance: true, containerBox: container }},
);
assert.equal(failBal.withinTolerance, false);
assert.ok(failBal.violations.includes("OPTICAL_HORIZONTAL_BALANCE_DRIFT"));

const failOverflow = evaluateOpticalAlignment(
  {{ x: -4, y: 36, width: 200, height: 48 }},
  {{ x: 356, y: 36, width: 48, height: 48 }},
  {{ direction: "ltr", requireHorizontalBalance: true, containerBox: container }},
);
assert.equal(failOverflow.withinTolerance, false);
assert.ok(failOverflow.violations.includes("OPTICAL_HORIZONTAL_BALANCE_DRIFT"));

// Fail-closed invalid box and invalid direction
const failBox = evaluateOpticalAlignment(
  {{ x: 0, y: 0, width: 0, height: 48 }},
  {{ x: 10, y: 0, width: 48, height: 48 }},
);
assert.equal(failBox.withinTolerance, false);
assert.ok(failBox.violations.includes("INVALID_OPTICAL_BOX"));

const failDir = evaluateOpticalAlignment(
  {{ x: 24, y: 36, width: 200, height: 48 }},
  {{ x: 328, y: 36, width: 48, height: 48 }},
  {{ direction: "ttb" }},
);
assert.equal(failDir.withinTolerance, false);
assert.ok(failDir.violations.includes("INVALID_DIRECTION"));

// Adv R1 P1 #1: finite-overflow intermediates (1.5e308) fail closed
const failOverflowNum = evaluateOpticalAlignment(
  {{ x: 1.5e308, y: 1.5e308, width: 1.5e308, height: 1.5e308 }},
  {{ x: 1.5e308, y: 1.5e308, width: 1.5e308, height: 1.5e308 }},
  {{ direction: "ltr", containerBox: {{ x: 1.5e308, y: 1.5e308, width: 1.5e308, height: 1.5e308 }} }},
);
assert.equal(failOverflowNum.withinTolerance, false);
assert.ok(Number.isNaN(failOverflowNum.verticalMidlineDeltaPx));
assert.ok(Number.isNaN(failOverflowNum.horizontalBalanceDeltaPx));
assert.ok(failOverflowNum.violations.includes("INVALID_OPTICAL_BOX"));

// Adv R1 P2 #1: horizontal & vertical containerBox overflow fail even without requireHorizontalBalance
const failHorizNoFlag = evaluateOpticalAlignment(
  {{ x: -4, y: 36, width: 200, height: 48 }},
  {{ x: 356, y: 36, width: 48, height: 48 }},
  {{ direction: "ltr", containerBox: container }},
);
assert.equal(failHorizNoFlag.withinTolerance, false);
assert.ok(failHorizNoFlag.violations.includes("OPTICAL_HORIZONTAL_BALANCE_DRIFT"));

const failVertNoFlag = evaluateOpticalAlignment(
  {{ x: 24, y: -2, width: 200, height: 48 }},
  {{ x: 328, y: -2, width: 48, height: 48 }},
  {{ direction: "ltr", containerBox: container }},
);
assert.equal(failVertNoFlag.withinTolerance, false);
assert.ok(failVertNoFlag.violations.includes("OPTICAL_HORIZONTAL_BALANCE_DRIFT"));

// Adv R1 P2 #2: unrounded delta boundary (1.50004 > 1.5) & null maxMidlineDeltaPx fail closed
const failUnrounded = evaluateOpticalAlignment(
  {{ x: 24, y: 36, width: 200, height: 48 }},
  {{ x: 328, y: 37.50004, width: 48, height: 48 }},
  {{ direction: "ltr" }},
);
assert.equal(failUnrounded.withinTolerance, false);
assert.ok(failUnrounded.violations.includes("OPTICAL_VERTICAL_MIDLINE_DRIFT"));

const failNullTol = evaluateOpticalAlignment(
  {{ x: 24, y: 36, width: 200, height: 48 }},
  {{ x: 328, y: 36, width: 48, height: 48 }},
  {{ maxMidlineDeltaPx: null }},
);
assert.equal(failNullTol.withinTolerance, false);
assert.ok(failNullTol.violations.includes("INVALID_OPTICAL_BOX"));

console.log("epic163_node_optical_ok");
"""
        proc = _run(["node", "--input-type=module", "-e", script], timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
        self.assertIn("epic163_node_optical_ok", proc.stdout)

        # Adv R1 P2 #3: verify extracted OpticalAlignedRow spacing validator rejects negative/non-finite inputs
        kit_src = MOTION_KIT_TSX.read_text(encoding="utf-8")
        helper_match = re.search(r"(function assertNonNegativeSpacing[\s\S]*?\n\})", kit_src)
        self.assertIsNotNone(helper_match, "assertNonNegativeSpacing helper missing")
        spacing_script = f"""
import assert from "node:assert/strict";
{helper_match.group(1)}
assert.equal(assertNonNegativeSpacing(0, "gapPx"), 0);
assert.equal(assertNonNegativeSpacing(12, "paddingInlinePx"), 12);
for (const bad of [-1, -0.01, NaN, Infinity, -Infinity, null]) {{
  assert.throws(() => assertNonNegativeSpacing(bad, "gapPx"), RangeError);
}}
console.log("spacing_guard_ok");
"""
        proc_sp = _run(["node", "--input-type=module-typescript", "-e", spacing_script], timeout=30)
        self.assertEqual(proc_sp.returncode, 0, proc_sp.stderr + proc_sp.stdout)
        self.assertIn("spacing_guard_ok", proc_sp.stdout)

    @unittest.skipUnless(HAS_NODE and HAS_MEDIA_DEPS, "node + Pillow/numpy required")
    def test_pixel_centroid_optical_alignment_plates_and_banned_hex_scan(self) -> None:
        import numpy as np
        from PIL import Image, ImageDraw

        # Strictly Caliber v2.1 palette (zero banned legacy hexes)
        bg = (15, 23, 42)        # #0F172A
        header_rgb = (248, 250, 252)  # #F8FAFC
        icon_rgb = (74, 222, 50)      # #4ADE32
        border_rgb = (100, 116, 139)  # #64748B
        banned_rgbs = {
            (int(h[1:3], 16), int(h[3:5], 16), int(h[5:7], 16))
            for h in check_caliber_brand.BANNED_LEGACY_HEX
        }

        def _centroid_box(arr: np.ndarray, rgb: tuple[int, int, int]) -> dict[str, float]:
            ys, xs = np.where((arr[:, :, 0] == rgb[0]) & (arr[:, :, 1] == rgb[1]) & (arr[:, :, 2] == rgb[2]))
            self.assertGreater(ys.size, 0, f"missing pixels for {rgb}")
            x0, x1 = float(xs.min()), float(xs.max()) + 1.0
            y0, y1 = float(ys.min()), float(ys.max()) + 1.0
            return {"x": x0, "y": y0, "width": x1 - x0, "height": y1 - y0}

        def _render_plate(path: Path, header_rect: tuple[int, int, int, int], icon_rect: tuple[int, int, int, int]) -> np.ndarray:
            img = Image.new("RGB", (400, 120), bg)
            draw = ImageDraw.Draw(img)
            draw.rectangle((0, 0, 399, 119), outline=border_rgb, width=1)
            draw.rectangle(header_rect, fill=header_rgb)
            draw.rectangle(icon_rect, fill=icon_rgb)
            img.save(path, format="PNG")
            arr = np.asarray(img)
            # Zero banned legacy hex pixels in rendered plate
            uniq = {tuple(int(c) for c in px) for px in np.unique(arr.reshape(-1, 3), axis=0)}
            self.assertEqual(uniq & banned_rgbs, set(), f"banned legacy RGB in {path}: {uniq & banned_rgbs}")
            return arr

        with tempfile.TemporaryDirectory(prefix="chaoscut-ep163-optical-") as td:
            root = Path(td)
            aligned_ltr = _render_plate(root / "aligned_ltr.png", (24, 36, 223, 83), (328, 37, 375, 84))
            aligned_rtl = _render_plate(root / "aligned_rtl.png", (176, 36, 375, 83), (24, 37, 71, 84))
            misaligned = _render_plate(root / "misaligned.png", (24, 36, 223, 83), (328, 40, 375, 87))

            payload = {
                "aligned_ltr": {
                    "header": _centroid_box(aligned_ltr, header_rgb),
                    "icon": _centroid_box(aligned_ltr, icon_rgb),
                    "direction": "ltr",
                },
                "aligned_rtl": {
                    "header": _centroid_box(aligned_rtl, header_rgb),
                    "icon": _centroid_box(aligned_rtl, icon_rgb),
                    "direction": "rtl",
                },
                "misaligned": {
                    "header": _centroid_box(misaligned, header_rgb),
                    "icon": _centroid_box(misaligned, icon_rgb),
                    "direction": "ltr",
                },
            }
            script = f"""
import assert from "node:assert/strict";
import {{ evaluateOpticalAlignment }} from {json.dumps(PRIMITIVES_TS.as_uri())};

const data = {json.dumps(payload)};
const c = {{ x: 0, y: 0, width: 400, height: 120 }};
const rLtr = evaluateOpticalAlignment(data.aligned_ltr.header, data.aligned_ltr.icon, {{ direction: "ltr", requireHorizontalBalance: true, containerBox: c }});
const rRtl = evaluateOpticalAlignment(data.aligned_rtl.header, data.aligned_rtl.icon, {{ direction: "rtl", requireHorizontalBalance: true, containerBox: c }});
const rBad = evaluateOpticalAlignment(data.misaligned.header, data.misaligned.icon, {{ direction: "ltr", requireHorizontalBalance: true, containerBox: c }});

assert.equal(rLtr.withinTolerance, true);
assert.ok(rLtr.verticalMidlineDeltaPx <= 1.5);
assert.ok(rLtr.horizontalBalanceDeltaPx <= 1.5);
assert.equal(rLtr.logicalInlinePolarity, 1);

assert.equal(rRtl.withinTolerance, true);
assert.ok(rRtl.verticalMidlineDeltaPx <= 1.5);
assert.ok(rRtl.horizontalBalanceDeltaPx <= 1.5);
assert.equal(rRtl.logicalInlinePolarity, -1);

assert.equal(rBad.withinTolerance, false);
assert.ok(rBad.verticalMidlineDeltaPx > 1.5);
assert.ok(rBad.violations.includes("OPTICAL_VERTICAL_MIDLINE_DRIFT"));
console.log("pixel_optical_ok");
"""
            proc = _run(["node", "--input-type=module", "-e", script], timeout=30)
            self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
            self.assertIn("pixel_optical_ok", proc.stdout)


class TestEpic163BrandOverlayV1AndSpdxAllowlist(unittest.TestCase):
    """Test 3: Versioned brand-overlay/v1 compatibility, neutral fallback, and SPDX allowlist."""

    def setUp(self) -> None:
        self._saved = {k: os.environ.get(k) for k in _OVERLAY_ENV_VARS}
        for k in _OVERLAY_ENV_VARS:
            os.environ.pop(k, None)

    def tearDown(self) -> None:
        for k, v in self._saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def test_neutral_fallback_when_env_unset_or_empty(self) -> None:
        for val in (None, ""):
            if val is None:
                os.environ.pop("CHAOSCUT_BRAND_OVERLAY_PATH", None)
            else:
                os.environ["CHAOSCUT_BRAND_OVERLAY_PATH"] = val
            kit = brand_overlay.load_brand_kit()
            self.assertEqual(kit["brandName"], "Example Studio")
            self.assertEqual(kit["_overlay_source"], "neutral-default")

        brand = json.loads((REPO_ROOT / "shared" / "brand" / "brand.json").read_text(encoding="utf-8"))
        self.assertEqual(brand["brandName"], "Example Studio")
        manifest = json.loads((REPO_ROOT / "docs" / "brand" / "brand-manifest.json").read_text(encoding="utf-8"))
        self.assertIs(manifest["rerender_locked_episodes"], False)
        self.assertEqual(check_caliber_brand.audit_caliber_brand(REPO_ROOT), [])

    def test_brand_overlay_v1_valid_and_fail_closed_rejections(self) -> None:
        with tempfile.TemporaryDirectory(prefix="chaoscut-ep163-overlay-") as td:
            ov = Path(td) / "overlay"
            ov.mkdir()
            valid = _valid_brand_overlay_v1()
            kit_path = ov / "brand-kit.json"
            kit_path.write_text(json.dumps(valid, indent=2), encoding="utf-8")

            os.environ["CHAOSCUT_BRAND_OVERLAY_PATH"] = str(ov)
            loaded = brand_overlay.load_brand_kit(strict_schema=True)
            self.assertEqual(loaded["schema"], "brand-overlay/v1")
            self.assertEqual(loaded["brandName"], "Neutral Test Studio")

            cli_ok = _run([
                sys.executable,
                str(SHARED_SCRIPTS / "brand_overlay.py"),
                "--validate",
                str(kit_path),
                "--require-caliber-v21",
            ])
            self.assertEqual(cli_ok.returncode, 0, cli_ok.stdout + cli_ok.stderr)

            bad_cases: list[tuple[str, dict[str, Any]]] = []
            b_hex = json.loads(json.dumps(valid))
            b_hex["palettes"]["dark"]["accent"] = "#005596"
            bad_cases.append(("sapphire", b_hex))

            b_legacy = json.loads(json.dumps(valid))
            b_legacy["palettes"]["light"]["accent"] = "#FF3B4D"
            bad_cases.append(("legacy_hex", b_legacy))

            b_canvas = json.loads(json.dumps(valid))
            b_canvas["palettes"]["dark"]["canvas"] = "#1E2022"
            bad_cases.append(("non_obsidian_dark", b_canvas))

            b_schema = json.loads(json.dumps(valid))
            b_schema["schema"] = "brand-overlay/v99"
            bad_cases.append(("bad_schema", b_schema))

            b_rm = json.loads(json.dumps(valid))
            b_rm["motion"]["reducedMotionMs"] = 120
            bad_cases.append(("nonzero_reduced_motion", b_rm))

            for label, payload in bad_cases:
                with self.subTest(case=label):
                    kit_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
                    with self.assertRaises(brand_overlay.BrandOverlaySchemaError):
                        brand_overlay.load_brand_kit(strict_schema=True)
                    cli_bad = _run([
                        sys.executable,
                        str(SHARED_SCRIPTS / "brand_overlay.py"),
                        "--validate",
                        str(kit_path),
                        "--require-caliber-v21",
                    ])
                    self.assertEqual(cli_bad.returncode, 1, f"{label}: {cli_bad.stdout}")

    def test_spdx_allowlist_and_models_manifest_zero_banned_licenses(self) -> None:
        allowlist = json.loads((REPO_ROOT / "shared" / "model-weights-allowlist.json").read_text(encoding="utf-8"))
        manifest = json.loads((REPO_ROOT / "shared" / "models-manifest.json").read_text(encoding="utf-8"))

        allowed_spdx = set(allowlist["allowed_spdx"])
        blocked_keys = set(allowlist["blocked"].keys())
        self.assertTrue(allowed_spdx)
        self.assertTrue(blocked_keys)

        def _assert_spdx_ok(lic: str, ctx: str) -> None:
            self.assertIsNone(BANNED_LICENSE_RE.search(lic), f"{ctx}: banned license {lic!r}")
            parts = [p.strip() for p in lic.split(" OR ")]
            self.assertTrue(parts and all(p in allowed_spdx for p in parts), f"{ctx}: {lic!r} not in {allowed_spdx}")

        for model_id, entry in allowlist["allowed"].items():
            self.assertNotIn(model_id, blocked_keys, f"{model_id} in both allowed and blocked")
            self.assertIs(entry.get("commercial_outputs_ok"), True, f"{model_id} missing commercial_outputs_ok=True")
            for field in ("code_spdx", "weights_spdx", "tokenizer_spdx"):
                _assert_spdx_ok(str(entry[field]), f"allowlist.{model_id}.{field}")

        for name, entry in manifest["models"].items():
            self.assertNotIn(name, blocked_keys, f"models-manifest contains blocked key {name}")
            _assert_spdx_ok(str(entry["license"]), f"models-manifest.{name}.license")
            self.assertIsNone(BANNED_LICENSE_RE.search(str(entry.get("repo", ""))), name)


if __name__ == "__main__":
    unittest.main()
