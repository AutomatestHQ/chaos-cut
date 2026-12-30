# SPDX-License-Identifier: Apache-2.0
"""Real end-to-end user journey tests for ChaosCut Wave E studio guards (#138-#142)."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "shared" / "scripts"
PUBLISH_GATE = REPO_ROOT / "skills" / "publish-gate" / "scripts" / "publish_gate.py"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import house_standards  # noqa: E402
import multimodal_render_trajectory_and_eval_judge as fag  # noqa: E402
import strata_studio_vram_lease_and_caption_guard as strata  # noqa: E402
import studio_disney_12principles_remotion_gate as dmp  # noqa: E402
import studio_done_gate_and_qa_tamper_guard as sky  # noqa: E402
import studio_trace_dataset_and_caption_judge_gate as ovm  # noqa: E402


class TestWaveEStudioGuardsE2E(unittest.TestCase):
    """Cross-wave studio journey: STR -> OVM (+publish_gate CLI) -> FAG -> SKY -> DMP."""

    def test_publish_gate_cli_exports_immutable_ovm_trace_cell_and_blocks_leakage(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            manifest_path = root / "publish_manifest.json"
            final_mp4 = root / "final_short.mp4"
            final_mp4.write_bytes(b"synthetic-studio-render-bytes-v1")
            expected_sha = hashlib.sha256(final_mp4.read_bytes()).hexdigest()

            manifest = {
                "schema": "video-producer/publish-manifest/v1",
                "video_id": "demo-ep-alpha",
                "aspect_ratio": "9:16",
                "publish": False,
                "visibility": "private",
                "final_file": final_mp4.name,
            }
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            trace_out = root / "qa" / "trace_cell_dev.json"

            proc = subprocess.run(
                [
                    sys.executable,
                    str(PUBLISH_GATE),
                    str(manifest_path),
                    "--phase",
                    "ingest",
                    "--only",
                    "publish.flag",
                    "--today",
                    "2026-12-30",
                    "--out-dir",
                    str(root / "qa"),
                    "--trace-cell-out",
                    str(trace_out),
                    "--trace-partition",
                    "dev",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, msg=f"stdout={proc.stdout}\nstderr={proc.stderr}")
            self.assertTrue(trace_out.is_file(), "publish_gate --trace-cell-out must emit TraceCell JSON")

            exported = json.loads(trace_out.read_text(encoding="utf-8"))
            self.assertEqual(exported["schema"], "chaos-cut/studio-trace-cell/v1")
            self.assertEqual(exported["partition"], "dev")
            self.assertEqual(exported["episode_slugs"], ["demo-ep-alpha"])
            self.assertEqual(len(exported["sha256"]), 64)
            record_obj = json.loads(exported["records"][0][1])
            self.assertEqual(record_obj["render_sha256"], expected_sha)
            self.assertEqual(record_obj["aspect"], "9:16")

            dev_cell = ovm.build_trace_cell(
                exported["cell_id"],
                exported["partition"],
                [record_obj],
            )
            self.assertEqual(dev_cell.sha256, exported["sha256"])

            held_out_clean = ovm.build_trace_cell(
                "publish-gate:demo-ep-beta:ingest",
                "held_out_final",
                [{"episode_slug": "demo-ep-beta", "aspect": "16:9", "take_id": "t1", "render_sha256": "deadbeef"}],
            )
            self.assertTrue(ovm.verify_no_episode_leakage(dev_cell, held_out_clean))

            held_out_leaked = ovm.build_trace_cell(
                "publish-gate:demo-ep-alpha:pre-delivery",
                "held_out_final",
                [{"episode_slug": "demo-ep-alpha", "aspect": "9:16", "take_id": "t2", "render_sha256": expected_sha}],
            )
            with self.assertRaises(ValueError):
                ovm.verify_no_episode_leakage(dev_cell, held_out_leaked)

            # Long-form manifest without aspect_ratio maps to 16:9 and symlink final_file fails closed
            long_mp4 = root / "long_lesson.mp4"
            long_mp4.write_bytes(b"long-form-16x9-render")
            long_manifest = root / "long_manifest.json"
            long_manifest.write_text(
                json.dumps({
                    "schema": "video-producer/publish-manifest/v1",
                    "video_id": "demo-course-01",
                    "format": "long",
                    "publish": False,
                    "visibility": "private",
                    "final_file": long_mp4.name,
                }),
                encoding="utf-8",
            )
            long_trace = root / "qa" / "trace_cell_long.json"
            proc_long = subprocess.run(
                [
                    sys.executable,
                    str(PUBLISH_GATE),
                    str(long_manifest),
                    "--phase",
                    "ingest",
                    "--only",
                    "publish.flag",
                    "--today",
                    "2026-12-30",
                    "--out-dir",
                    str(root / "qa_long"),
                    "--trace-cell-out",
                    str(long_trace),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc_long.returncode, 0, msg=proc_long.stderr)
            long_rec = json.loads(json.loads(long_trace.read_text(encoding="utf-8"))["records"][0][1])
            self.assertEqual(long_rec["aspect"], "16:9")

            # Symlink final_file must fail closed with exit 2
            sym_mp4 = root / "sym_final.mp4"
            sym_mp4.symlink_to(long_mp4)
            sym_manifest = root / "sym_manifest.json"
            sym_manifest.write_text(
                json.dumps({
                    "schema": "video-producer/publish-manifest/v1",
                    "video_id": "demo-sym",
                    "format": "long",
                    "publish": False,
                    "visibility": "private",
                    "final_file": sym_mp4.name,
                }),
                encoding="utf-8",
            )
            proc_sym = subprocess.run(
                [
                    sys.executable,
                    str(PUBLISH_GATE),
                    str(sym_manifest),
                    "--phase",
                    "ingest",
                    "--only",
                    "publish.flag",
                    "--today",
                    "2026-12-30",
                    "--out-dir",
                    str(root / "qa_sym"),
                    "--trace-cell-out",
                    str(root / "qa_sym" / "trace.json"),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc_sym.returncode, 2)

    def test_full_five_wave_studio_episode_render_journey(self) -> None:
        vram_guard = house_standards.vram_limits()["guard_mib"]
        lufs_target = float(house_standards.get("loudness.integrated_lufs"))
        tp_ceiling = float(house_standards.get("loudness.true_peak_max_dbtp"))

        # 1. Wave STR: plan VRAM lease for NVENC export on 6 GB ROG + validate AR/EN caption tokens
        lease = strata.plan_studio_vram_lease(
            stage="nvenc_export",
            gpu_total_gb=6.0,
            strata_vram_mib=4367,
            stage_gpu_mib=1200,
            requested_vision_mode="gpu",
        )
        self.assertTrue(lease.within_cap)
        self.assertEqual(lease.active_endpoint, strata.OP13_ENDPOINT)
        self.assertEqual(lease.vision_mode, "cpu")
        cap_ok, cap_reasons = strata.validate_bilingual_caption_tokens(
            logits=[0.8, 1.4, 2.1],
            text="\u064a\u0644\u0627 \u0646\u0628\u062f\u0623 Caliber Studio",
        )
        self.assertTrue(cap_ok)
        self.assertEqual(cap_reasons, ())

        # 2. Wave DMP: validate Remotion 12-principles choreography on the rendered frame
        motion = dmp.evaluate_remotion_motion_gate(
            frame=60,
            fps=30,
            expression="interpolate(frame, [0, 30], [0, 1])",
            scale_x=1.04,
            scale_y=0.9615,
            is_rare_hero=True,
            anticipation_ms=96.0,
            anticipation_scale=0.96,
            palette_hexes=("#0F172A", "#162033", "#00335C", "#4ADE32"),
            rog_vram_mib=lease.projected_vram_mib,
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

        # 3. Wave FAG: judge hierarchical render span tree & diff against baseline trajectory
        spans = [
            fag.RenderSpan("demo-ep-alpha", st, "OK", 1000, lease.projected_vram_mib, "#4ADE32", None, "unknown")
            for st in fag.REQUIRED_STAGES
        ]
        fag_verdict = fag.judge_render_span_tree(spans)
        self.assertEqual(fag_verdict["verdict"], "PASS")
        self.assertEqual(fag_verdict["cost_kind"], "unknown")
        self.assertIsNone(fag_verdict["total_cost_usd"])
        self.assertLessEqual(fag_verdict["peak_vram_mib"], vram_guard)

        lcs = fag.diff_stage_trajectories_lcs(list(fag.REQUIRED_STAGES), list(fag.REQUIRED_STAGES))
        self.assertEqual(lcs["similarity"], 1.0)
        self.assertEqual(lcs["added_stages"], [])
        self.assertEqual(lcs["removed_stages"], [])

        # 4. Wave OVM: score trace span & verify paired adapter promotion delta
        ovm_eval = ovm.evaluate_studio_trace_span({
            "status": "scored",
            "integrated_lufs": lufs_target,
            "true_peak_dbtp": tp_ceiling - 0.1,
            "vram_peak_mib": fag_verdict["peak_vram_mib"],
            "palette_hexes": ["#0F172A", "#4ADE32"],
            "audio_filters": ["deep-filter --pf", "alimiter=level=0:limit=0.84"],
            "bilingual_caption_spans": [
                {"ar_text": "\u064a\u0644\u0627 \u0646\u0628\u062f\u0623", "en_text": "Caliber Studio", "evidence_span_id": "span-1"}
            ],
        })
        self.assertTrue(ovm_eval["passed"], msg=f"ovm reasons: {ovm_eval['reasons']}")
        delta = ovm.compute_paired_adapter_delta(
            [{"row_id": "demo-ep-alpha", "status": "scored", "score": 0.85}],
            [{"row_id": "demo-ep-alpha", "status": "scored", "score": ovm_eval["score"]}],
        )
        self.assertEqual(delta["paired_scored_count"], 1)
        self.assertGreater(delta["mean_delta"], 0.0)

        # 5. Wave SKY: verify combined PR Done-Gate passes against immutable house-standards
        std_snapshot = {
            "integrated_lufs_target": lufs_target,
            "true_peak_max_dbtp": tp_ceiling,
            "vmaf_min": 92.0,
            "ocr_recall_min": 0.97,
            "dereverb_alimiter_level": 0,
            "publish_gate_check_count": 143,
            "four_zone_presenter_cleanup_required": True,
        }
        sky_res = sky.evaluate_studio_pr_gate(
            std_snapshot,
            dict(std_snapshot),
            "def test_lufs():\n    assert True\n",
            "def test_lufs():\n    assert True\n",
            "def render_episode(slug: str) -> str:\n    return slug\n",
        )
        self.assertTrue(sky_res["passed"])

    def test_wave_e_modules_have_zero_legacy_blue_and_neutral_brand(self) -> None:
        brand = json.loads((REPO_ROOT / "shared/brand/brand.json").read_text(encoding="utf-8"))
        self.assertEqual(brand["brandName"], "Example Studio")
        forbidden_hex = "#" + "005596"
        wave_e_files = [
            SCRIPTS_DIR / "strata_studio_vram_lease_and_caption_guard.py",
            SCRIPTS_DIR / "studio_trace_dataset_and_caption_judge_gate.py",
            SCRIPTS_DIR / "multimodal_render_trajectory_and_eval_judge.py",
            SCRIPTS_DIR / "studio_done_gate_and_qa_tamper_guard.py",
            SCRIPTS_DIR / "studio_disney_12principles_remotion_gate.py",
        ]
        for path in wave_e_files:
            text = path.read_text(encoding="utf-8")
            self.assertNotIn(forbidden_hex.lower(), text.lower(), msg=f"Forbidden legacy blue in {path.name}")
            self.assertNotIn("\u2014", text, msg=f"Forbidden em-dash in {path.name}")


if __name__ == "__main__":
    unittest.main()
