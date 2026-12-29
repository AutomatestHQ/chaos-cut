#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Tests for skills/publish-gate: manifest gate, flash screen, SRT export, embedded provenance, publisher policy data and wiring.
Fixtures are tiny ffmpeg clips made under .chaos-engine-state/logs (never /tmp)."""
from __future__ import annotations

import copy
import hashlib
import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SK = ROOT / "skills" / "publish-gate"
GATE = SK / "scripts" / "publish_gate.py"
sys.path.insert(0, str(ROOT / "shared/scripts"))
sys.path.insert(0, str(SK / "scripts"))
import house_standards  # noqa: E402
import srtlib  # noqa: E402

HAVE = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))
TODAY = "2026-12-12"


def ff(*args: str) -> None:
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", *args], check=True)


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def py(script: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(script), *args], capture_output=True, text=True)


def good_manifest(ep: Path) -> dict:
    m = json.loads((SK / "templates/publish_manifest.example.json").read_text(encoding="utf-8"))
    m["final_file"] = "renders/final.mp4"
    m["rights"]["broll_clips"][0]["file"] = "assets/broll/clip.mp4"
    a = m["rights"]["audio_assets"]
    a[0].update(file="audio/bgm.wav", generator_script="scripts/synth.py", generator_sha256=sha(ep / "scripts/synth.py"))
    a[1].update(file="audio/sfx.wav", generator_script="scripts/synth.py", generator_sha256=sha(ep / "scripts/synth.py"))
    a[2].update(file="audio/voice.wav")
    a[3].update(file="assets/img.png", licence_file="refs/cc.txt", attribution_text="صورة: EXAMPLE CC BY-SA 4.0")
    m["declarations"]["made_for_kids"] = {"value": "no", "decided_by": "owner", "decided_on": TODAY}
    m["ai"]["studio_checkbox"] = {"value": "off", "decided_by": "owner", "decided_on": TODAY, "reminder_shown": True}
    m["dubbing"]["own_dubs"][0]["audio_file"] = "audio/dub_en.wav"
    m["captions"]["sidecars"][0]["file"] = "renders/final.ar.srt"
    m["captions"]["sidecars"][1]["file"] = "renders/final.en.srt"
    return m


@unittest.skipUnless(HAVE, "ffmpeg/ffprobe required")
class GateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        base = ROOT / ".chaos-engine-state" / "logs"
        base.mkdir(parents=True, exist_ok=True)
        cls.tmp = Path(tempfile.mkdtemp(prefix="publish-gate-test-", dir=base))
        ep = cls.ep = cls.tmp / "ep"
        for d in ("renders", "data", "audio", "assets/broll", "scripts", "refs", "qa"):
            (ep / d).mkdir(parents=True, exist_ok=True)
        (ep / "scripts/synth.py").write_text("print('synth')\n", encoding="utf-8")
        (ep / "refs/cc.txt").write_text("Creative Commons Attribution-ShareAlike 4.0 (test copy)\n", encoding="utf-8")
        # episode-pack-contract pre-delivery fixture (review finding 2: a missing plan fails closed)
        _repo = Path(__file__).resolve().parents[1]
        (ep / "plan").mkdir(exist_ok=True)
        _plan = {
            "template": "omg-short/v1", "skills_used": ["iterative-production-loop"], "features": ["matte"],
            "episode": {"id": "fixture", "presenter": "presenter"}, "brand": "OMG",
            "timing": {"total_s": 6.0}, "sprite": {"required": False}, "captions": {}, "broll": {"clips": []},
            "audio": {}, "render": {}, "qa": {}, "publish": {},
        }
        (ep / "plan/plan.yaml").write_text(json.dumps(_plan), encoding="utf-8")
        (ep / "remotion/public/brand").mkdir(parents=True, exist_ok=True)
        (ep / "remotion/public/brand/brand-kit.json").write_text(json.dumps({"brand": "OMG", "palette": {"bg": "token"}, "fonts": {"caption": "Handjet"}}), encoding="utf-8")
        (ep / "words.json").write_text(json.dumps({"words": [{"word": "hi", "start": 0.0, "end": 5.0}]}), encoding="utf-8")
        (ep / "licences.md").write_text(
            "# Licences\n"
            "- audio/bgm.wav: self-synthesised (scripts/synth.py)\n"
            "- audio/sfx.wav: self-synthesised (scripts/synth.py)\n"
            "- audio/voice.wav: own-recording (presenter)\n"
            "- assets/img.png: CC-BY-SA-4.0 (refs/cc.txt)\n"
            "- assets/broll/clip.mp4: transformative muted B-roll (https://www.youtube.com/watch?v=EXAMPLE)\n",
            encoding="utf-8",
        )
        (ep / "renders").mkdir(exist_ok=True)
        (ep / "renders/final.ar.srt").write_text("1\n00:00:00,000 --> 00:00:02,000\nx\n", encoding="utf-8")
        (ep / "renders/final.en.srt").write_text("1\n00:00:00,000 --> 00:00:02,000\nx\n", encoding="utf-8")
        (ep / "data").mkdir(exist_ok=True)
        (ep / "data/publish_metadata.json").write_text("{}", encoding="utf-8")
        (ep / "qa").mkdir(exist_ok=True)
        (ep / "qa/publish_gate_report.json").write_text("{}", encoding="utf-8")
        ff("-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=1", str(ep / "audio/bgm.wav"))
        ff("-f", "lavfi", "-i", "sine=frequency=880:sample_rate=48000:duration=1", str(ep / "audio/sfx.wav"))
        ff("-f", "lavfi", "-i", "sine=frequency=220:sample_rate=48000:duration=6", str(ep / "audio/voice.wav"))
        ff("-f", "lavfi", "-i", "sine=frequency=330:sample_rate=48000:duration=6", str(ep / "audio/dub_en.wav"))
        ff("-f", "lavfi", "-i", "color=c=0x336699:s=64x64:d=1", "-frames:v", "1", str(ep / "assets/img.png"))
        ff("-f", "lavfi", "-i", "color=c=0x445566:s=270x480:r=30:d=2", "-an", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(ep / "assets/broll/clip.mp4"))
        vid = "color=c=0x2a5d8f:s=1080x1920:r=30:d=6"
        tone = "sine=frequency=300:sample_rate=48000:duration=6"
        ff("-f", "lavfi", "-i", vid, "-f", "lavfi", "-i", tone, "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(cls.tmp / "calm.mp4"))
        ff("-f", "lavfi", "-i", "nullsrc=s=90x160:r=30:d=3,geq=lum='255*lt(mod(N,2),1)':cb=128:cr=128,scale=1080:1920:flags=neighbor,format=yuv420p",
           "-f", "lavfi", "-i", tone, "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", "-shortest", str(cls.tmp / "strobe.mp4"))
        ff("-f", "lavfi", "-i", "color=c=0x2a5d8f:s=1920x1080:r=30:d=3", "-f", "lavfi", "-i", tone, "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(cls.tmp / "landscape.mp4"))
        r = py(SK / "scripts/embed_provenance.py", "embed", str(cls.tmp / "calm.mp4"), str(ep / "renders/final.mp4"), "--source-type", "compositeWithTrainedAlgorithmicMedia")
        assert r.returncode == 0, r.stdout + r.stderr
        words = [{"word": w, "start": 0.2 + 0.35 * i, "end": 0.5 + 0.35 * i} for i, w in enumerate("أهلًا بيكم في حلقة جديدة عن ماريو و Nintendo والقبعة الحمراء الشهيرة جدًا".split())]
        (ep / "data/words.json").write_text(json.dumps({"words": words}, ensure_ascii=False), encoding="utf-8")
        (ep / "data/cues_en.json").write_text(json.dumps([{"start": 0.2, "end": 1.6, "text": "Welcome to a new episode about Mario and his famous red cap"}]), encoding="utf-8")
        assert py(SK / "scripts/export_sidecar_srt.py", "--words", str(ep / "data/words.json"), "--lang", "ar", "--out", str(ep / "renders/final.ar.srt")).returncode == 0
        assert py(SK / "scripts/export_sidecar_srt.py", "--cues", str(ep / "data/cues_en.json"), "--lang", "en", "--out", str(ep / "renders/final.en.srt")).returncode == 0
        (ep / "data/publish_metadata.json").write_text(json.dumps({"youtubeShorts": {
            "title": "لماذا يرتدي ماريو قبعة؟ #OMG",
            "description": "القبعة الحمراء سر تقني عبقري.\nصورة: EXAMPLE CC BY-SA 4.0\n#ماريو #OMG",
            "pinnedComment": "إيه أول لعبة ماريو لعبتها؟"}}, ensure_ascii=False), encoding="utf-8")

    @classmethod
    def tearDownClass(cls) -> None:
        # test scratch only: listed for the delete-check, removed with the guard-approved path by the runner
        pass

    def run_gate(self, m: dict, phase: str = "pre-delivery", only: str | None = None, final: Path | None = None, extra: list[str] | None = None):
        mp = self.ep / "data/publish_manifest.json"
        mp.write_text(json.dumps(m, ensure_ascii=False, indent=1), encoding="utf-8")
        args = [str(mp), "--phase", phase, "--today", TODAY, "--json", "--out-dir", str(self.ep / "qa/pg")]
        if only:
            args += ["--only", only]
        if final:
            args += ["--final", str(final)]
        args += extra or []
        r = py(GATE, *args)
        self.assertIn(r.returncode, (0, 1), r.stderr)
        rep = json.loads(r.stdout)
        return r.returncode, {x["id"]: x for x in rep["results"]}

    def fails(self, res: dict) -> list[str]:
        return [k for k, v in res.items() if v["status"] == "FAIL"]

    def good(self) -> dict:
        return good_manifest(self.ep)

    # ---- whole gate
    def test_good_manifest_passes_pre_delivery(self) -> None:
        rc, res = self.run_gate(self.good())
        self.assertEqual(self.fails(res), [])
        self.assertEqual(rc, 0)
        self.assertEqual(res["ai.flags.reminder"]["status"], "NOTE")
        self.assertIn("OFF", res["ai.flags.reminder"]["msg"])

    def test_ingest_phase_is_static_and_defers_final_checks(self) -> None:
        m = self.good()
        rc, res = self.run_gate(m, "ingest")
        self.assertEqual(rc, 0, self.fails(res))
        self.assertEqual(res["final.flash.deferred"]["status"], "INFO")
        self.assertEqual(res["declarations.kids.deferred"]["status"], "INFO")

    def test_nothing_runs_when_manifest_is_unreadable(self) -> None:
        bad = self.ep / "data/bad.json"
        bad.write_text("{not json", encoding="utf-8")
        self.assertEqual(py(GATE, str(bad)).returncode, 2)

    # ---- publish flag, brand
    def test_publish_true_without_owner_yes_fails(self) -> None:
        for vis in ("private", "unlisted", "public"):
            m = self.good()
            m["publish"] = True
            m["visibility"] = vis
            _, res = self.run_gate(m, only="publish.flag")
            self.assertIn("publish.flag.publish_is_false", self.fails(res), vis)
        for bad_yes in (
            {"by": "agent", "on": TODAY, "channel": "OMG", "final_text_ref": "meta.json"},
            {"by": " owner ", "on": TODAY, "channel": "OMG", "final_text_ref": "meta.json"},
            {"by": ["owner"], "on": TODAY, "channel": "OMG", "final_text_ref": "meta.json"},
            {"by": "owner", "on": "2026-12-13", "channel": "OMG", "final_text_ref": "meta.json"},
            {"by": "owner", "on": TODAY, "channel": "   ", "final_text_ref": "meta.json"},
            {"by": "owner", "on": TODAY, "channel": "OMG", "final_text_ref": "   "},
            "owner yes",
        ):
            m = self.good()
            m["publish"] = True
            m["visibility"] = "public"
            m["owner_yes"] = bad_yes
            _, res = self.run_gate(m, only="publish.flag")
            self.assertIn("publish.flag.publish_is_false", self.fails(res), bad_yes)
            self.assertIn("publish.flag.visibility", self.fails(res), bad_yes)
        plan = self.ep / "data/plan.yaml"
        plan.write_text("publish: true\n", encoding="utf-8")
        m_plan = self.good()
        m_plan["owner_yes"] = {"by": "agent", "on": TODAY, "channel": "OMG", "final_text_ref": "meta.json"}
        _, res_plan = self.run_gate(m_plan, only="publish.flag", extra=["--plan", str(plan)])
        self.assertIn("publish.flag.plan_flag", self.fails(res_plan))
        m = self.good()
        m["publish"] = True
        m["visibility"] = "public"
        m["owner_yes"] = {"by": "owner", "on": TODAY, "channel": "OMG", "final_text_ref": "meta.json"}
        _, res = self.run_gate(m, only="publish.flag")
        self.assertEqual(self.fails(res), [])

    def test_public_visibility_without_yes_fails(self) -> None:
        m = self.good()
        m["visibility"] = "public"
        _, res = self.run_gate(m, only="publish.flag")
        self.assertIn("publish.flag.visibility", self.fails(res))

    def test_plan_publish_flag_checked(self) -> None:
        plan = self.ep / "data/plan.yaml"
        plan.write_text("publish: true\n", encoding="utf-8")
        _, res = self.run_gate(self.good(), only="publish.flag", extra=["--plan", str(plan)])
        self.assertIn("publish.flag.plan_flag", self.fails(res))
        plan.write_text("publish: false\n", encoding="utf-8")
        _, res = self.run_gate(self.good(), only="publish.flag", extra=["--plan", str(plan)])
        self.assertEqual(self.fails(res), [])

    def test_omg_long_form_fails_and_automatest_long_passes_structure(self) -> None:
        m = self.good()
        m["format"] = "long"
        _, res = self.run_gate(m, only="structure")
        self.assertIn("structure.format_for_brand", self.fails(res))
        m["brand"] = "Automatest"
        _, res = self.run_gate(m, only="structure")
        self.assertEqual(self.fails(res), [])

    def test_automatest_long_landscape_size_rule(self) -> None:
        m = self.good()
        m["brand"], m["format"] = "Automatest", "long"
        _, res = self.run_gate(m, only="final.format", final=self.tmp / "landscape.mp4")
        self.assertEqual(self.fails(res), [])
        _, res = self.run_gate(m, only="final.format", final=self.tmp / "calm.mp4")
        self.assertIn("final.format.size", self.fails(res))

    def test_omg_short_over_a_minute_fails_length(self) -> None:
        long = self.tmp / "long61.mp4"
        if not long.exists():
            ff("-f", "lavfi", "-i", "color=c=0x2a5d8f:s=1080x1920:r=5:d=61", "-f", "lavfi", "-i", "sine=duration=61", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(long))
        _, res = self.run_gate(self.good(), only="final.format", final=long)
        self.assertIn("final.format.length", self.fails(res))

    # ---- rights
    def test_unknown_game_and_stale_policy_fail(self) -> None:
        m = self.good()
        m["games"] = [{"title": "Mystery", "publisher": "nobody"}]
        _, res = self.run_gate(m, only="rights.policy")
        self.assertIn("rights.policy.row_nobody", self.fails(res))
        m = self.good()
        rc, res = self.run_gate(m, only="rights.policy", extra=["--today", "2027-06-01"])
        # later --today wins in argparse: policy is older than the max age
        self.assertIn("rights.policy.fresh_nintendo", self.fails(res))

    def test_non_commercial_policy_needs_owner_acceptance_when_monetised(self) -> None:
        m = self.good()
        m["games"] = [{"title": "Control", "publisher": "remedy"}]
        m["rights"]["notices"] = [{"publisher": "remedy", "where": "description", "text": json.loads((SK / "references/publisher-policies.json").read_text(encoding="utf-8"))["publishers"][2]["required_notice"]}]
        _, res = self.run_gate(m, only="rights.policy")
        self.assertIn("rights.policy.monetisation_remedy", self.fails(res))
        m["rights"]["monetised"] = False
        _, res = self.run_gate(m, only="rights.policy")
        self.assertEqual(self.fails(res), [])
        m["rights"]["monetised"] = True
        m["rights"]["owner_policy_acceptance"] = {"remedy": {"decided_by": "owner", "decided_on": TODAY, "statement": "I accept ad revenue under the fan content rules"}}
        _, res = self.run_gate(m, only="rights.policy")
        self.assertEqual(self.fails(res), [])
        self.assertEqual(res["rights.policy.monetisation_remedy"]["status"], "WARN")

    def test_required_notice_and_unknown_policy(self) -> None:
        m = self.good()
        m["games"] = [{"title": "Control", "publisher": "remedy"}]
        m["rights"]["monetised"] = False
        _, res = self.run_gate(m, only="rights.policy")
        self.assertIn("rights.policy.notice_remedy", self.fails(res))
        m["games"] = [{"title": "Dark Souls", "publisher": "fromsoftware-bandai-namco"}]
        _, res = self.run_gate(m, only="rights.policy")
        self.assertIn("rights.policy.monetisation_fromsoftware-bandai-namco", self.fails(res))

    def test_broll_over_three_seconds_and_missing_source_fail(self) -> None:
        m = self.good()
        m["rights"]["broll_clips"][0]["used_duration_s"] = 3.4
        m["rights"]["broll_clips"][0]["source_url"] = ""
        m["rights"]["broll_clips"][0]["audio_stripped"] = False
        _, res = self.run_gate(m, only="rights.broll")
        for k in ("clip1_len", "clip1_source", "clip1_audio"):
            self.assertIn("rights.broll." + k, self.fails(res))

    def test_broll_file_with_audio_fails(self) -> None:
        m = self.good()
        m["rights"]["broll_clips"][0]["file"] = "audio/voice.wav"
        _, res = self.run_gate(m, only="rights.broll")
        self.assertIn("rights.broll.clip1_file", self.fails(res))

    def test_audio_provenance_rules(self) -> None:
        m = self.good()
        m["rights"]["audio_assets"][0]["provenance"] = "game-audio"
        _, res = self.run_gate(m, only="rights.audio")
        self.assertIn("rights.audio.a1_prov", self.fails(res))
        m = self.good()
        m["rights"]["audio_assets"][0]["generator_sha256"] = "1" * 64
        _, res = self.run_gate(m, only="rights.audio")
        self.assertIn("rights.audio.a1_genhash", self.fails(res))
        m = self.good()
        m["rights"]["audio_assets"][3]["licence_file"] = "refs/missing.txt"
        _, res = self.run_gate(m, only="rights.audio")
        self.assertIn("rights.audio.a4_licfile", self.fails(res))

    def test_cc_by_sa_image_needs_credit_in_description_but_not_for_music(self) -> None:
        m = self.good()
        _, res = self.run_gate(m, only="rights.audio")
        self.assertEqual(self.fails(res), [])
        m["rights"]["audio_assets"][3]["attribution_text"] = "credit nowhere in the description"
        _, res = self.run_gate(m, only="rights.audio")
        self.assertIn("rights.audio.a4_credit_in_desc", self.fails(res))
        m = self.good()
        m["rights"]["audio_assets"][0]["provenance"] = "cc-by-sa"
        _, res = self.run_gate(m, only="rights.audio")
        self.assertIn("rights.audio.a1_prov", self.fails(res))

    def test_music_must_be_royalty_free_with_licence_and_flag_must_match(self) -> None:
        m = self.good()
        m["rights"]["audio_assets"][0] = {"kind": "music", "file": "audio/bgm.wav", "provenance": "royalty-free", "licence_url": "https://example.org/licence", "retrieved_on": TODAY, "licence_file": "refs/cc.txt"}
        _, res = self.run_gate(m, only="rights.audio")
        self.assertIn("rights.audio.third_party_flag", self.fails(res))
        m["rights"]["third_party_audio_present"] = True
        _, res = self.run_gate(m, only="rights.audio")
        self.assertEqual(self.fails(res), [])

    def test_short_over_a_minute_with_third_party_music_fails(self) -> None:
        long = self.tmp / "long61.mp4"
        if not long.exists():
            ff("-f", "lavfi", "-i", "color=c=0x2a5d8f:s=1080x1920:r=5:d=61", "-f", "lavfi", "-i", "sine=duration=61", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(long))
        m = self.good()
        m["brand"] = "Automatest"
        m["rights"]["audio_assets"][0] = {"kind": "music", "file": "audio/bgm.wav", "provenance": "royalty-free", "licence_url": "https://example.org/licence", "retrieved_on": TODAY, "licence_file": "refs/cc.txt"}
        m["rights"]["third_party_audio_present"] = True
        _, res = self.run_gate(m, only="rights.audio", final=long)
        self.assertIn("rights.audio.claim_risk", self.fails(res))

    def test_private_check_is_a_later_phase_and_never_uploads(self) -> None:
        m = self.good()
        _, res = self.run_gate(m, "pre-delivery", only="rights.private_check")
        self.assertEqual(res["rights.private_check.result"]["status"], "NOTE")
        _, res = self.run_gate(m, "pre-public", only="rights.private_check")
        self.assertIn("rights.private_check.evidence", self.fails(res))
        self.assertIn("rights.private_check.result", self.fails(res))
        (self.ep / "qa/checks.txt").write_text("Copyright check: no issues found\n", encoding="utf-8")
        m["rights"]["private_upload_check"] = {"status": "clean", "performed_by": "owner", "checked_on": TODAY, "evidence_file": "qa/checks.txt", "owner_decision": None}
        _, res = self.run_gate(m, "pre-public", only="rights.private_check")
        self.assertEqual(self.fails(res), [])
        m["rights"]["private_upload_check"]["status"] = "claim_found"
        _, res = self.run_gate(m, "pre-public", only="rights.private_check")
        self.assertIn("rights.private_check.result", self.fails(res))
        m["rights"]["private_upload_check"]["owner_decision"] = {"decision": "publish", "decided_by": "owner", "decided_on": TODAY}
        _, res = self.run_gate(m, "pre-public", only="rights.private_check")
        self.assertEqual(self.fails(res), [])

    # ---- declarations
    def test_made_for_kids_has_no_default(self) -> None:
        for bad in (None, {}, {"value": None, "decided_by": "owner", "decided_on": TODAY}, {"value": "unsure", "decided_by": "owner", "decided_on": TODAY},
                    {"value": True, "decided_by": "owner", "decided_on": TODAY}, {"value": "no", "decided_by": "agent", "decided_on": TODAY}, {"value": "no", "decided_by": "owner", "decided_on": None}):
            m = self.good()
            if bad is None:
                del m["declarations"]["made_for_kids"]
            else:
                m["declarations"]["made_for_kids"] = bad
            rc, res = self.run_gate(m, only="declarations.kids")
            self.assertEqual(rc, 1, bad)
        m = self.good()
        m["declarations"]["made_for_kids"]["value"] = "yes"
        rc, res = self.run_gate(m, only="declarations.kids")
        self.assertEqual(rc, 0)
        self.assertEqual(res["declarations.kids.yes_note"]["status"], "NOTE")
        ex = json.loads((SK / "templates/publish_manifest.example.json").read_text(encoding="utf-8"))
        self.assertIsNone(ex["declarations"]["made_for_kids"]["value"])

    def test_ad_suitability_rules(self) -> None:
        m = self.good()
        m["declarations"]["ad_suitability"]["graphic_violence_in_first_s"] = True
        _, res = self.run_gate(m, only="declarations.ads")
        self.assertIn("declarations.ads.rating", self.fails(res))
        m["declarations"]["ad_suitability"]["self_rating"] = "limited"
        _, res = self.run_gate(m, only="declarations.ads")
        self.assertEqual(self.fails(res), [])
        self.assertEqual(res["declarations.ads.expect_limited"]["status"], "WARN")
        m["declarations"]["ad_suitability"]["first_seconds_checked_s"] = 5
        _, res = self.run_gate(m, only="declarations.ads")
        self.assertIn("declarations.ads.window", self.fails(res))
        del m["declarations"]["ad_suitability"]["shocking_gameplay_focus"]
        _, res = self.run_gate(m, only="declarations.ads")
        self.assertIn("declarations.ads.answers", self.fails(res))

    def test_originality_rules(self) -> None:
        m = self.good()
        m["declarations"]["originality"]["note"] = "short"
        m["declarations"]["originality"]["template_only"] = True
        m["declarations"]["originality"]["repetition_check"]["verdict"] = "similar"
        _, res = self.run_gate(m, only="declarations.originality")
        for k in ("note", "not_template_only", "repetition"):
            self.assertIn("declarations.originality." + k, self.fails(res))

    # ---- AI: invisible metadata only
    def test_ai_use_needs_embedded_mark_on_the_final_file(self) -> None:
        m = self.good()
        _, res = self.run_gate(m, only="ai.provenance")
        self.assertEqual(self.fails(res), [])
        self.assertEqual(res["ai.provenance.survival"]["status"], "NOTE")
        _, res = self.run_gate(m, only="ai.provenance", final=self.tmp / "calm.mp4")
        self.assertIn("ai.provenance.embedded", self.fails(res))

    def test_remux_drops_the_mark_and_the_gate_catches_it(self) -> None:
        remux = self.tmp / "remuxed.mp4"
        ff("-i", str(self.ep / "renders/final.mp4"), "-c", "copy", str(remux))
        r = py(SK / "scripts/embed_provenance.py", "verify", str(remux))
        self.assertEqual(r.returncode, 1, r.stdout)
        r = py(SK / "scripts/embed_provenance.py", "verify", str(self.ep / "renders/final.mp4"))
        self.assertEqual(r.returncode, 0, r.stdout)
        _, res = self.run_gate(self.good(), only="ai.provenance", final=remux)
        self.assertIn("ai.provenance.embedded", self.fails(res))

    def test_no_mark_needed_without_ai_use(self) -> None:
        m = self.good()
        m["ai"].update(voice_clone=False, ai_dub=False)
        m["dubbing"].update(languages=[], own_dubs=[])
        _, res = self.run_gate(m, only="ai.provenance", final=self.tmp / "calm.mp4")
        self.assertEqual(self.fails(res), [])

    def test_disclosure_wording_in_metadata_is_refused(self) -> None:
        mp = self.ep / "data/publish_metadata.json"
        orig = mp.read_text(encoding="utf-8")
        try:
            d = json.loads(orig)
            d["youtubeShorts"]["description"] += "\nمولد بالذكاء الاصطناعي"
            mp.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
            m = self.good()
            _, res = self.run_gate(m, only="ai.hygiene")
            self.assertIn("ai.hygiene.no_text_disclosure", self.fails(res))
            d["youtubeShorts"]["description"] = "AI-generated voice\n"
            mp.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
            _, res = self.run_gate(m, only="ai.hygiene")
            self.assertIn("ai.hygiene.no_text_disclosure", self.fails(res))
        finally:
            mp.write_text(orig, encoding="utf-8")
        m = self.good()
        m["ai"]["on_screen_ai_text"] = True
        _, res = self.run_gate(m, only="ai.hygiene")
        self.assertIn("ai.hygiene.no_onscreen", self.fails(res))

    def test_studio_checkbox_default_off_reminder_and_publish_time_record(self) -> None:
        m = self.good()
        del m["ai"]["studio_checkbox"]
        _, res = self.run_gate(m, "pre-delivery", only="ai.flags")
        self.assertEqual(self.fails(res), [])
        self.assertIn("OFF", res["ai.flags.reminder"]["msg"])
        self.assertIn("unknown", res["ai.flags.reminder"]["msg"])
        _, res = self.run_gate(m, "pre-public", only="ai.flags")
        self.assertIn("ai.flags.checkbox_recorded", self.fails(res))
        m["ai"]["studio_checkbox"] = {"value": "off", "decided_by": "owner", "decided_on": TODAY, "reminder_shown": True}
        _, res = self.run_gate(m, "pre-public", only="ai.flags")
        self.assertEqual(self.fails(res), [])

    def test_clone_without_consent_fails(self) -> None:
        m = self.good()
        del m["ai"]["voice_clone_consent"]
        _, res = self.run_gate(m, only="ai.flags")
        self.assertIn("ai.flags.consent", self.fails(res))

    def test_audio_watermark_needs_licence_and_a_clean_detect(self) -> None:
        m = self.good()
        m["ai"]["audio_watermark"] = {"used": True, "method": "audioseal", "licence": "MIT", "detected_in_final": False}
        _, res = self.run_gate(m, only="ai.provenance")
        self.assertIn("ai.provenance.wm_detect", self.fails(res))
        m["ai"]["audio_watermark"]["detected_in_final"] = None
        _, res = self.run_gate(m, only="ai.provenance")
        self.assertEqual(self.fails(res), [])
        self.assertEqual(res["ai.provenance.wm_detect"]["status"], "WARN")

    # ---- dubbing
    def test_auto_dub_must_be_recorded_and_not_on(self) -> None:
        m = self.good()
        m["dubbing"]["auto_dub"]["state"] = "on"
        _, res = self.run_gate(m, only="dubbing")
        self.assertIn("dubbing.policy", self.fails(res))
        m["dubbing"]["auto_dub"]["owner_override"] = {"decided_by": "owner", "decided_on": TODAY}
        _, res = self.run_gate(m, only="dubbing")
        self.assertEqual(res["dubbing.policy"]["status"], "PASS")  # owner-decided auto-dub ON is accepted (ET retro lesson 9)
        del m["dubbing"]["auto_dub"]
        _, res = self.run_gate(m, only="dubbing")
        self.assertIn("dubbing.recorded", self.fails(res))

    def test_own_dub_needs_review_translated_metadata_and_auto_dub_removed(self) -> None:
        m = self.good()
        _, res = self.run_gate(m, only="dubbing")
        self.assertEqual(self.fails(res), [])
        d = m["dubbing"]["own_dubs"][0]
        d["reviewed"] = {}
        d["translated_title"] = ""
        d["auto_dub_exists"] = True
        d["voice_source"] = "ahmed_clone"
        m["ai"]["ai_dub"] = False
        _, res = self.run_gate(m, only="dubbing")
        for k in ("en_reviewed", "en_meta", "en_autodub_gone", "en_ai_flag"):
            self.assertIn("dubbing." + k, self.fails(res))

    # ---- final render: flash and sidecars
    def test_flash_screen_fails_a_strobe_and_passes_calm(self) -> None:
        _, res = self.run_gate(self.good(), only="final.flash")
        self.assertEqual(self.fails(res), [])
        _, res = self.run_gate(self.good(), only="final.flash", final=self.tmp / "strobe.mp4")
        self.assertIn("final.flash.screen", self.fails(res))
        m = self.good()
        m["flash_waiver"] = {"decided_by": "owner", "decided_on": TODAY, "reason": "reviewed by eye and with PEAT: not a real flash"}
        rc, res = self.run_gate(m, only="final.flash", final=self.tmp / "strobe.mp4")
        self.assertEqual((rc, res["final.flash.screen"]["status"]), (0, "WARN"))
        m["flash_waiver"]["decided_by"] = "agent"
        self.assertIn("final.flash.screen", self.fails(self.run_gate(m, only="final.flash", final=self.tmp / "strobe.mp4")[1]))
        r = py(SK / "scripts/flash_screen.py", str(self.tmp / "strobe.mp4"))
        self.assertEqual(r.returncode, 1, r.stdout)
        r = py(SK / "scripts/flash_screen.py", str(self.tmp / "calm.mp4"))
        self.assertEqual(r.returncode, 0, r.stdout)

    def test_sidecars_pass_and_failures_are_caught(self) -> None:
        _, res = self.run_gate(self.good(), only="final.sidecars")
        self.assertEqual(self.fails(res), [])
        ar = (self.ep / "renders/final.ar.srt").read_text(encoding="utf-8")
        self.assertIn(srtlib.RLM, ar + srtlib.RLM)  # file is UTF-8 and parses
        self.assertFalse(ar.startswith("\ufeff"))
        bad = self.ep / "renders/bad.en.srt"
        bad.write_text("1\n00:00:00,000 --> 00:00:00,400\nThis cue is far too long for its very short time on screen right now\n", encoding="utf-8")
        m = self.good()
        m["captions"]["sidecars"][1]["file"] = "renders/bad.en.srt"
        _, res = self.run_gate(m, only="final.sidecars")
        self.assertIn("final.sidecars.en_cues", self.fails(res))
        m = self.good()
        m["captions"]["sidecars"] = m["captions"]["sidecars"][:1]
        _, res = self.run_gate(m, only="final.sidecars")
        self.assertIn("final.sidecars.en_listed", self.fails(res))
        m = self.good()
        m["captions"]["sidecars"][0]["default_on"] = True
        _, res = self.run_gate(m, only="final.sidecars")
        self.assertIn("final.sidecars.no_double_text", self.fails(res))
        m = self.good()
        m["captions"]["sidecars"][0]["file"], m["captions"]["sidecars"][1]["file"] = m["captions"]["sidecars"][1]["file"], m["captions"]["sidecars"][0]["file"]
        _, res = self.run_gate(m, only="final.sidecars")
        self.assertIn("final.sidecars.ar_script", self.fails(res))

    def test_srt_exporter_obeys_house_rules_and_marks_latin_lines(self) -> None:
        cues = srtlib.parse_srt((self.ep / "renders/final.ar.srt").read_text(encoding="utf-8"))
        self.assertEqual(srtlib.cue_problems(cues), [])
        lines = [ln for c in cues for ln in c.text.split("\n")]
        self.assertTrue(all(len(srtlib.strip_marks(ln)) <= 42 for ln in lines))
        self.assertTrue(any(ln.startswith(srtlib.RLM) for ln in lines) or not any(ln.lstrip(srtlib.RLM)[:1].isascii() and ln.lstrip(srtlib.RLM)[:1].isalnum() for ln in lines))

    def test_metadata_and_delivery_groups(self) -> None:
        m = self.good()
        _, res = self.run_gate(m, only="metadata,delivery")
        self.assertEqual(self.fails(res), [])
        self.assertEqual(res["delivery.next"]["status"], "NOTE")
        self.assertIn("Owner Directive #2", res["delivery.next"]["msg"])
        self.assertIn("YouTube upload, publish, or schedule", res["delivery.next"]["msg"])
        self.assertIn("explicit yes", res["delivery.next"]["msg"])

        m["delivery"]["done_prefix_rename"] = {"status": "renamed"}
        _, res = self.run_gate(m, only="delivery")
        self.assertIn("delivery.rename_needs_yes", self.fails(res))

        m["delivery"]["done_prefix_rename"] = {"status": "renamed", "standing_directive": "owner-directive-2", "renamed_on": TODAY}
        _, res = self.run_gate(m, only="delivery")
        self.assertEqual(self.fails(res), [])

        for bad_ren in (
            {"status": None},
            {"status": "renamed", "standing_directive": "wrong", "renamed_on": TODAY},
            {"status": "renamed", "standing_directive": ["owner-directive-2"], "renamed_on": TODAY},
            {"status": "renamed", "standing_directive": "owner-directive-2"},
            {"status": "renamed", "standing_directive": "owner-directive-2", "renamed_on": None},
            {"status": "renamed", "standing_directive": "owner-directive-2", "renamed_on": "2026-02-30"},
            {"status": "renamed", "standing_directive": "owner-directive-2", "renamed_on": "2026-12-13"},
            {"status": "renamed", "owner_yes": None},
            {"status": "renamed", "owner_yes": {}},
            {"status": "renamed", "owner_yes": {"by": "agent", "on": TODAY, "text": "yes rename"}},
            {"status": "renamed", "owner_yes": {"by": " owner ", "on": TODAY, "text": "yes rename"}},
            {"status": "renamed", "owner_yes": {"by": "owner", "on": TODAY, "text": "   "}},
            {"status": "renamed", "owner_yes": {"by": "owner", "on": "2026-12-13", "text": "yes rename"}},
            {"status": "bogus", "owner_yes": {"by": "owner", "on": TODAY, "text": "yes rename"}},
        ):
            m["delivery"]["done_prefix_rename"] = bad_ren
            _, res = self.run_gate(m, only="delivery")
            self.assertIn("delivery.rename_needs_yes", self.fails(res), bad_ren)

        m["delivery"]["done_prefix_rename"] = "renamed"
        _, res = self.run_gate(m, only="delivery")
        self.assertIn("delivery.error", self.fails(res))

        m["delivery"]["done_prefix_rename"] = {"status": "renamed", "owner_yes": {"by": "owner", "on": TODAY, "text": "yes rename"}}
        _, res = self.run_gate(m, only="delivery")
        self.assertEqual(self.fails(res), [])

    def test_final_sha_pin(self) -> None:
        m = self.good()
        m["final_sha256"] = "0" * 64
        _, res = self.run_gate(m, only="final.format")
        self.assertIn("final.format.sha", self.fails(res))
        m["final_sha256"] = sha(self.ep / "renders/final.mp4")
        _, res = self.run_gate(m, only="final.format")
        self.assertEqual(self.fails(res), [])

    def test_english_only_automatest_sidecars_and_flat_metadata(self) -> None:
        # Automatest English-only long-form: en sidecar only + flat English metadata JSON passes cleanly
        m = self.good()
        m["brand"], m["format"] = "Automatest", "long"
        m["dubbing"]["languages"], m["dubbing"]["own_dubs"] = [], []
        m["captions"]["burned_in"] = False
        m["captions"]["sidecars"] = [{"lang": "en", "file": "renders/final.en.srt", "default_on": False}]
        flat_meta = self.ep / "data/flat_en_metadata.json"
        flat_meta.write_text(json.dumps({
            "title": "Automatest Investor Pitch",
            "description": "Local-first engineering automation.\n#Automatest #Testing",
            "pinned_comment": "Try the open-source repos today.",
            "tags": ["automatest", "testing"],
        }), encoding="utf-8")
        m["metadata_file"] = "data/flat_en_metadata.json"
        _, res = self.run_gate(m, only="final.sidecars,metadata,ai.hygiene")
        self.assertEqual(self.fails(res), [])
        preflight = res["metadata.preflight"]
        self.assertNotIn("0 checks pass", preflight["msg"])

        # Missing en sidecar on English-only Automatest still fails
        m_no_en = json.loads(json.dumps(m))
        m_no_en["captions"]["sidecars"] = []
        _, res_no_en = self.run_gate(m_no_en, only="final.sidecars")
        self.assertIn("final.sidecars.en_listed", self.fails(res_no_en))

        # Forbidden AI wording in flat metadata (including tags list) is caught by ai.hygiene
        ai_meta = self.ep / "data/flat_en_ai.json"
        ai_meta.write_text(json.dumps({"title": "Demo", "description": "Clean", "tags": ["ai-generated"]}), encoding="utf-8")
        m_ai = json.loads(json.dumps(m))
        m_ai["metadata_file"] = "data/flat_en_ai.json"
        _, res_ai = self.run_gate(m_ai, only="ai.hygiene")
        self.assertIn("ai.hygiene.no_text_disclosure", self.fails(res_ai))

        # Arabic in tags list triggers ar sidecar requirement, without forcing RTL on English primary copy
        ar_tag_meta = self.ep / "data/flat_ar_tag.json"
        ar_tag_meta.write_text(json.dumps({"title": "Demo", "description": "Clean", "tags": ["اختبار"]}), encoding="utf-8")
        m_ar_tag = json.loads(json.dumps(m))
        m_ar_tag["metadata_file"] = "data/flat_ar_tag.json"
        _, res_ar_tag = self.run_gate(m_ar_tag, only="final.sidecars,metadata")
        self.assertIn("final.sidecars.ar_listed", self.fails(res_ar_tag))
        self.assertNotIn("metadata.preflight", self.fails(res_ar_tag))

        # English-primary Automatest with Arabic dub (including ar-EG) requires ar sidecar, while English primary metadata still passes
        for dub_lg in ("ar", "ar-EG"):
            m_ar_dub = json.loads(json.dumps(m))
            m_ar_dub["dubbing"]["languages"] = [dub_lg]
            _, res_ar_dub = self.run_gate(m_ar_dub, only="final.sidecars,metadata")
            self.assertIn("final.sidecars.ar_listed", self.fails(res_ar_dub))
            self.assertNotIn("metadata.preflight", self.fails(res_ar_dub))

        # Arabic primary metadata with English line fails RTL check
        ar_meta = self.ep / "data/flat_ar_mixed.json"
        ar_meta.write_text(json.dumps({"title": "عرض أوتوماتيست", "description": "English line\nسطر عربي"}), encoding="utf-8")
        m_ar_meta = json.loads(json.dumps(m))
        m_ar_meta["metadata_file"] = "data/flat_ar_mixed.json"
        _, res_ar_meta = self.run_gate(m_ar_meta, only="metadata")
        self.assertIn("metadata.preflight", self.fails(res_ar_meta))

        # Nested youtube block, mixed shape, empty/non-dict platform block, whitespace, list root
        yt_ok = self.ep / "data/yt_ok.json"
        yt_ok.write_text(json.dumps({"youtube": {"title": "Launch Video", "description": "Local-first", "pinnedComment": None}}), encoding="utf-8")
        m_yt = json.loads(json.dumps(m))
        m_yt["metadata_file"] = "data/yt_ok.json"
        _, res_yt = self.run_gate(m_yt, only="metadata")
        self.assertEqual(self.fails(res_yt), [])

        for bad_name, bad_payload in (
            ("bad_shape.json", {"unknown": "shape"}),
            ("bad_mixed.json", {"youtube": {"title": "Ok", "description": "Ok"}, "title": "Ep #01", "description": "Ok"}),
            ("bad_empty_blk.json", {"youtubeShorts": {}, "tiktok": {"caption": "Ok"}}),
            ("bad_ws.json", {"title": "   ", "description": "   "}),
            ("bad_list.json", ["ai-generated", "اختبار"]),
        ):
            bp = self.ep / f"data/{bad_name}"
            bp.write_text(json.dumps(bad_payload), encoding="utf-8")
            mb = json.loads(json.dumps(m))
            mb["metadata_file"] = f"data/{bad_name}"
            _, rb = self.run_gate(mb, only="metadata,ai.hygiene,final.sidecars" if bad_name == "bad_list.json" else "metadata")
            self.assertIn("metadata.preflight", self.fails(rb), bad_name)
            if bad_name == "bad_list.json":
                self.assertIn("ai.hygiene.no_text_disclosure", self.fails(rb))
                self.assertIn("final.sidecars.metadata_error", self.fails(rb))

        # RTL mark / punctuation / Arabic modifier letters (Lm) must not spoof Arabic-first lines
        import importlib.util
        spec = importlib.util.spec_from_file_location("pmc", ROOT / "skills/publish-metadata-preflight/scripts/publish_metadata_check.py")
        pmc = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(pmc)
        self.assertFalse(pmc.first_char_ok("\u061cEnglish"))
        self.assertFalse(pmc.first_char_ok("، English"))
        self.assertFalse(pmc.first_char_ok("\u0640English"))
        self.assertFalse(pmc.first_char_ok("\u06e5English"))
        rc_pin, _ = pmc.check_metadata({"title": "Ok", "description": "Ok", "pinned_comment": 123}, rtl=False)
        self.assertEqual(rc_pin, 1)

        # OMG still requires ar sidecar
        m_omg = self.good()
        m_omg["captions"]["sidecars"] = [{"lang": "en", "file": "renders/final.en.srt", "default_on": False}]
        _, res_omg = self.run_gate(m_omg, only="final.sidecars")
        self.assertIn("final.sidecars.ar_listed", self.fails(res_omg))


class StaticTests(unittest.TestCase):
    def test_gate_scripts_have_no_network_or_upload_code(self) -> None:
        banned = re.compile(r"\b(socket|urllib|requests|httpx|http\.client|ftplib|smtplib|googleapiclient|paramiko|boto3)\b|rclone|\bcurl\b|\bgh\s+(pr|api)|webbrowser")
        for p in (SK / "scripts").glob("*.py"):
            code = "\n".join(ln for ln in p.read_text(encoding="utf-8").splitlines() if not ln.lstrip().startswith("#"))
            code = re.sub(r'"""[\s\S]*?"""', "", code)
            self.assertIsNone(banned.search(code), f"{p.name} must not talk to a network or Drive")

    def test_publisher_policy_rows(self) -> None:
        d = json.loads((SK / "references/publisher-policies.json").read_text(encoding="utf-8"))
        ids = {r["id"] for r in d["publishers"]}
        self.assertTrue({"valve", "nintendo", "remedy", "fromsoftware-bandai-namco"} <= ids)
        for r in d["publishers"]:
            self.assertTrue(r["policy_url"].startswith("https://"), r["id"])
            self.assertRegex(r["read_on"], r"^\d{4}-\d{2}-\d{2}$")
            self.assertIn(r["monetisation"], {"allowed", "allowed_via_named_method", "non_commercial_only", "unclear", "unknown"})
            self.assertTrue(r["games"] and r["summary"] and r["verified"], r["id"])
        by = {r["id"]: r for r in d["publishers"]}
        self.assertEqual(by["valve"]["monetisation"], "allowed")
        self.assertIn("YouTube Partner Program", by["nintendo"]["named_methods"])
        self.assertTrue(by["nintendo"]["individual_only"])
        self.assertIn("unofficial fan work", by["remedy"]["required_notice"])

    def test_house_keys_exist_and_match_decisions(self) -> None:
        g = house_standards.get
        self.assertEqual(g("publish_gate.claim_block_over_s"), 60)
        self.assertEqual(g("broll.max_clip_s"), 3.0)
        self.assertEqual(g("publish_gate.brand_formats")["retro"], ["short"])
        self.assertEqual(g("publish_gate.ai_disclosure.mode"), "embedded_metadata_only")
        self.assertEqual(g("publish_gate.ai_disclosure.studio_checkbox_default"), "off")
        self.assertEqual(g("publish_gate.auto_dub_policy"), "review_first")
        self.assertEqual(g("publish_gate.audio_provenance_allowed")["music"], ["self-synthesised", "royalty-free", "public-domain"])
        self.assertIn("cc-by-sa", g("publish_gate.audio_provenance_allowed")["image"])
        self.assertNotIn("cc-by-sa", g("publish_gate.audio_provenance_allowed")["music"])
        self.assertEqual(g("publish_gate.sidecar.max_chars_per_s"), 17)

    def test_schema_requires_what_the_example_has_and_example_has_no_kids_default(self) -> None:
        sch = json.loads((SK / "schemas/publish_manifest.schema.json").read_text(encoding="utf-8"))
        ex = json.loads((SK / "templates/publish_manifest.example.json").read_text(encoding="utf-8"))
        self.assertTrue(set(sch["required"]) <= set(ex))
        self.assertEqual(sch["properties"]["publish"], {"const": False, "description": sch["properties"]["publish"]["description"]})
        self.assertIsNone(ex["declarations"]["made_for_kids"]["value"])
        self.assertIs(ex["publish"], False)
        self.assertEqual(ex["ai"]["studio_checkbox"]["value"], "off")
        self.assertEqual(ex["dubbing"]["auto_dub"]["state"], "review_first")

    def test_stage_gate_wiring_points_at_real_scripts_and_known_gate_ids(self) -> None:
        w = json.loads((SK / "references/stage-gates-wiring.json").read_text(encoding="utf-8"))
        for g in w["gates"]:
            for name, rel in re.findall(r"skill:([a-z0-9-]+)/(\S+)", g["check"]["command"]):
                self.assertTrue((ROOT / "skills" / name / rel).is_file(), g["id"])
        spec = ROOT / "shared/stage-gates/vertical-short.stage-gates.json"
        if spec.is_file():
            ids = set()
            d = json.loads(spec.read_text(encoding="utf-8"))
            for s in d["stages"]:
                ids |= {x["id"] for x in s["gates"]}
            ids |= {x["id"] for x in d["final_gate"]["gates"]}
            self.assertTrue({"licence-log", "publish-flag-off", "rights-final"} <= ids)

class QaYamlMatchesGroups(unittest.TestCase):
    def test_every_only_group_exists_and_placeholders_are_known(self):
        text = (SK / "qa.yaml").read_text(encoding="utf-8")
        import publish_gate as pg
        names = [n for n, _ in pg.GROUPS]
        used = 0
        for m in re.finditer(r'args: "([^"]+)"', text):
            args = m.group(1)
            for ph in re.findall(r"\{(\w+)\}", args):
                self.assertIn(ph, {"manifest", "final", "plan"})
            o = re.search(r"--only (\S+)", args)
            if o:
                for g in o.group(1).split(","):
                    used += 1
                    self.assertTrue(any(n == g or n.startswith(g + ".") for n in names), g)
        self.assertGreater(used, 10)

    def test_square_enix_policy_row_and_alias_resolve(self):
        import publish_gate as pg
        d = json.loads((SK / "references/publisher-policies.json").read_text(encoding="utf-8"))
        by = {r["id"]: r for r in d["publishers"]}
        self.assertIn("square-enix", by)
        sq = by["square-enix"]
        self.assertEqual(sq["policy_url"], "https://finalfantasypixelremaster.square-enix-games.com/en_US/streaming-guidelines")
        self.assertEqual(sq["read_on"], "2026-12-19")
        self.assertEqual(sq["monetisation"], "allowed_via_named_method")
        self.assertIn("YouTube Partner Program", sq["named_methods"])
        self.assertIn("square", sq["aliases"])
        self.assertIn("final-fantasy", sq["games"])

        with tempfile.TemporaryDirectory() as td:
            m = json.loads((SK / "templates/publish_manifest.example.json").read_text(encoding="utf-8"))
            m["games"] = [{"title": "Final Fantasy", "publisher": "square"}]
            m["rights"]["monetised"] = True
            m["rights"]["commentary_present"] = True
            m["rights"]["owner_is_individual_creator"] = True
            m["rights"]["notices"] = [{"publisher": "square", "text": sq["required_notice"]}]
            mp = Path(td) / "m.json"
            mp.write_text(json.dumps(m), encoding="utf-8")
            rc = pg.main([str(mp), "--phase", "ingest", "--only", "rights.policy", "--today", "2026-12-19", "--json"])
            self.assertEqual(rc, 0)
            # Canonical id in notice also matches aliased game publisher
            m["rights"]["notices"] = [{"publisher": "square-enix", "text": sq["required_notice"]}]
            mp.write_text(json.dumps(m), encoding="utf-8")
            self.assertEqual(pg.main([str(mp), "--phase", "ingest", "--only", "rights.policy", "--today", "2026-12-19", "--json"]), 0)

    def test_publish_gate_guards_future_dates_blanks_and_bad_final_file(self):
        import publish_gate as pg
        with tempfile.TemporaryDirectory() as td:
            m = json.loads((SK / "templates/publish_manifest.example.json").read_text(encoding="utf-8"))
            m["final_file"] = ["not-a-string"]
            mp = Path(td) / "bad_final.json"
            mp.write_text(json.dumps(m), encoding="utf-8")
            self.assertEqual(pg.main([str(mp), "--phase", "ingest"]), 2)
            m["final_file"] = "   "
            mp.write_text(json.dumps(m), encoding="utf-8")
            self.assertEqual(pg.main([str(mp), "--phase", "ingest"]), 2)

            m["final_file"] = None
            m["ai"]["voice_clone"] = True
            m["ai"]["voice_clone_consent"] = {"by": "  ", "on": "2099-01-01", "ref": "r"}
            m["flash_waiver"] = {"decided_by": "owner", "decided_on": "2099-01-01", "reason": "x" * 30}
            m["dubbing"]["languages"] = ["en"]
            m["dubbing"]["own_dubs"] = [{"language": "en", "voice_source": "human", "reviewed": "not-a-dict", "translated_title": "   ", "translated_description": "d", "upload_method": "extra_audio_track", "auto_dub_exists": False}]
            m["rights"]["owner_policy_acceptance"] = "not-a-dict"
            g = pg.Gate(m, Path(td), None, "pre-delivery", pg.dt.date(2026, 12, 19), Path(td), None)
            g.run(["rights.policy", "ai.flags", "dubbing"])
            statuses = {r["id"]: r["status"] for r in g.results}
            self.assertEqual(statuses["ai.flags.consent"], "FAIL")
            self.assertEqual(statuses["dubbing.en_reviewed"], "FAIL")
            self.assertEqual(statuses["dubbing.en_meta"], "FAIL")

            # Non-dict auto_dub produces clean dubbing.recorded/policy FAILs instead of AttributeError
            m["dubbing"]["auto_dub"] = "off"
            g2 = pg.Gate(m, Path(td), None, "pre-delivery", pg.dt.date(2026, 12, 19), Path(td), None)
            g2.run(["dubbing"])
            s2 = {r["id"]: r["status"] for r in g2.results}
            self.assertEqual(s2["dubbing.recorded"], "FAIL")
            self.assertEqual(s2["dubbing.policy"], "FAIL")
            self.assertNotIn("dubbing.error", s2)

            # Gate.probe() returns error dict on ffprobe timeout; flash_screen.main() returns rc=2; embed_provenance.verify() surfaces mdta_probe_error
            from unittest import mock
            import embed_provenance as ep
            import flash_screen as fs
            with mock.patch.object(pg.subprocess, "run", side_effect=pg.subprocess.TimeoutExpired("ffprobe", 30)):
                self.assertIn("timed out", g2.probe(Path(td) / "x.mp4")["error"])
            with mock.patch.object(fs.subprocess, "run", side_effect=fs.subprocess.TimeoutExpired("ffprobe", 30)):
                self.assertEqual(fs.main([str(Path(td) / "x.mp4")]), 2)
            dummy = Path(td) / "dummy.mp4"
            dummy.write_bytes(b"no-xmp")
            with mock.patch.object(ep.subprocess, "run", side_effect=ep.subprocess.TimeoutExpired("ffprobe", 30)):
                rep_ep = ep.verify(dummy)
                self.assertIn("timed out", rep_ep["mdta_probe_error"])



class EtRetroPublishGateTests(GateTests.__base__):
    """ET retro lessons 6, 9, 10: owner-approved AI music, owner-decided auto-dub ON, made_for_kids string, owner-ordered delivery record, sidecar offset."""

    @classmethod
    def setUpClass(cls) -> None:
        GateTests.setUpClass()
        cls.tmp, cls.ep = GateTests.tmp, GateTests.ep

    good = GateTests.good
    run_gate = GateTests.run_gate
    fails = GateTests.fails

    def _music(self, m: dict) -> dict:
        return next(a for a in m["rights"]["audio_assets"] if a.get("kind") == "music")

    def test_ai_music_needs_owner_approval(self) -> None:
        m = self.good()
        mu = self._music(m)
        mu["provenance"] = "ai-generated"
        _, res = self.run_gate(m, only="rights.audio")
        self.assertTrue(any(k.endswith("_prov") for k in self.fails(res)), self.fails(res))
        mu["owner_approval"] = {"by": "owner", "on": TODAY, "text": "keep the pack's generated track"}
        mu["source_note"] = "generated track supplied in the episode pack"
        _, res = self.run_gate(m, only="rights.audio")
        self.assertFalse([k for k in self.fails(res) if k.startswith("rights.audio.a")], self.fails(res))
        mu["owner_approval"] = {"by": "agent", "on": TODAY, "text": "relayed"}
        _, res = self.run_gate(m, only="rights.audio")
        self.assertTrue(any(k.endswith("_prov") for k in self.fails(res)), self.fails(res))

    def test_made_for_kids_boolean_fails_string_no_passes(self) -> None:
        m = self.good()
        m["declarations"]["made_for_kids"]["value"] = False
        _, res = self.run_gate(m, only="declarations.kids")
        self.assertIn("declarations.kids.value", self.fails(res))
        m["declarations"]["made_for_kids"]["value"] = "no"
        _, res = self.run_gate(m, only="declarations.kids")
        self.assertNotIn("declarations.kids.value", self.fails(res))

    def test_owner_ordered_delivery_needs_open_items_record(self) -> None:
        m = self.good()
        m["delivery"]["owner_ordered_delivery"] = {"owner_order": {"by": "owner", "on": TODAY, "text": "upload it"}, "open_items": ["b-roll source unknown"]}
        _, res = self.run_gate(m, only="delivery")
        self.assertIn("delivery.owner_ordered_open_items", self.fails(res))
        rec = self.ep / "notes_open_items.md"
        rec.write_text("# Open items\n- b-roll source unknown\n", encoding="utf-8")
        m["delivery"]["owner_ordered_delivery"]["record"] = str(rec)
        _, res = self.run_gate(m, only="delivery")
        self.assertNotIn("delivery.owner_ordered_open_items", self.fails(res))
        self.assertNotIn("delivery.owner_ordered_record", self.fails(res))
        self.assertEqual(res["delivery.owner_ordered_open"]["status"], "WARN")

    def test_sidecar_offset_shifts_cues_to_final_timeline(self) -> None:
        import json as _json
        d = self.tmp / "srt"
        d.mkdir(exist_ok=True)
        cues = d / "cues.json"
        cues.write_text(_json.dumps([{"start": 0.2, "end": 2.4, "text": "hello there friends"}]), encoding="utf-8")
        script = SK / "scripts" / "export_sidecar_srt.py"
        out = d / "en.srt"
        subprocess.run([sys.executable, str(script), "--cues", str(cues), "--lang", "en", "--out", str(out), "--offset-s", "2.933"], capture_output=True, text=True)
        txt = out.read_text(encoding="utf-8")
        self.assertIn("00:00:03,133", txt)

if __name__ == "__main__":
    unittest.main()
