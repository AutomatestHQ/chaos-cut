"""Dynamic QA checklist: per-skill qa.yaml declarations, the builder, and the two video templates."""
from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "shared/scripts"))
import build_qa_checklist as qa  # noqa: E402
import sys as _sys
if str(Path(__file__).resolve().parent) not in _sys.path:
    _sys.path.insert(0, str(Path(__file__).resolve().parent))
from overlay_support import overlay_path  # private brand overlay fallback

HOUSE = qa.load_json(qa.HOUSE_PATH)
REGISTRY = qa.load_registry()


def _load_check_plan():
    spec = importlib.util.spec_from_file_location("check_plan", REPO_ROOT / "templates/check_plan.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


check_plan = _load_check_plan()


def _plan(path: str) -> dict:
    target = overlay_path(path) if path.startswith("templates/omg-short/") else REPO_ROOT / path
    return yaml.safe_load(target.read_text(encoding="utf-8"))


def _ids(res: dict) -> set[str]:
    return {m["id"] for m in res["items"]} | {a for m in res["items"] for a in m["also_declared_as"]}


def _build_plan(plan: dict, skills: list[str] | None = None) -> dict:
    return qa.build(skills or plan["skills_used"], qa.derive_features(plan, REGISTRY), HOUSE, REGISTRY)


MIXED_SPRITE_PLAN = {
    "template": "omg-short/v1", "brand": {"name": "retro"}, "episode": {"raw_take": "x.mp4"},
    "sprite": {"required": True, "character": "Pixel Companion", "mode": "movement"},
    "captions": {"language_mode": "ar-primary-en-inline"}, "features": [],
}
PLAIN_PLAN = {
    "template": "automatest-anime-short/v1", "brand": {"name": "Automatest"},
    "sprite": {"use": False}, "captions": {"language_mode": "en"}, "features": [],
}
SPRITE_AND_TYPOGRAPHY = ["avatar-pixel-companion", "word-captions-arabic-english"]


class DeclarationsTest(unittest.TestCase):
    def test_every_skill_declares_qa_items_or_none(self) -> None:
        dirs = qa.skill_dirs()
        self.assertGreater(len(dirs), 50)
        missing = sorted(n for n, d in dirs.items() if not (d / "qa.yaml").is_file())
        self.assertEqual(missing, [], msg=f"skills without qa.yaml (declare items or none: <reason>): {missing}")

    def test_every_manifest_skill_is_covered(self) -> None:
        manifest = qa.load_json(qa.MANIFEST_PATH)
        retired_path = REPO_ROOT / "retired_skills.json"
        retired = set((qa.load_json(retired_path).get("retired") or {}).keys()) if retired_path.is_file() else set()
        decls = qa.find_decls()
        uncovered = [s["name"] for s in manifest["skills"] if s["name"] not in decls and s["name"] not in retired]
        self.assertEqual(uncovered, [])

    def test_all_declarations_are_valid(self) -> None:
        dirs = qa.skill_dirs()
        errs: list[str] = []
        for name, p in qa.find_decls(REPO_ROOT, dirs).items():
            errs += qa.validate_decl(qa.load_yaml(p), p, HOUSE, REGISTRY, dirs)
        self.assertEqual(errs, [])

    def test_ids_unique_and_no_numbers_in_declarations(self) -> None:
        seen: dict[str, str] = {}
        for name, p in qa.find_decls().items():
            raw = qa.load_yaml(p)
            for it in raw.get("items") or []:
                self.assertNotIn(it["id"], seen, msg=f"{it['id']} in {name} and {seen.get(it['id'])}")
                seen[it["id"]] = name
                for th in it.get("thresholds") or []:
                    self.assertEqual(set(th) - {"key", "op", "label"}, set(), msg=f"threshold with a literal value in {it['id']}")
        self.assertGreater(len(seen), 80)

    def test_none_needs_a_reason_and_items_exclude_none(self) -> None:
        dirs = qa.skill_dirs()
        p = dirs["shorts-producer"] / "qa.yaml"
        doc = qa.load_yaml(p)
        self.assertTrue(doc["none"])
        bad = dict(doc, none="too short")
        self.assertTrue(qa.validate_decl(bad, p, HOUSE, REGISTRY, dirs))
        both = dict(doc, items=[{"id": "shorts-producer.x"}])
        self.assertTrue(qa.validate_decl(both, p, HOUSE, REGISTRY, dirs))
        empty = {k: v for k, v in doc.items() if k != "none"}
        self.assertTrue(qa.validate_decl(empty, p, HOUSE, REGISTRY, dirs))

    def test_validator_rejects_bad_items(self) -> None:
        dirs = qa.skill_dirs()
        p = dirs["loudness-mastering"] / "qa.yaml"
        base = {"schema": qa.SCHEMA_ID, "skill": "loudness-mastering", "items": []}
        good = {"id": "loudness-mastering.t", "title": "t", "description": "d", "kind": "manual", "severity": "major",
                "manual": {"how": "h", "evidence": "e"}}
        self.assertEqual(qa.validate_decl(dict(base, items=[good]), p, HOUSE, REGISTRY, dirs), [])
        cases = [
            dict(good, severity="huge"), dict(good, kind="mechanical"), dict(good, manual={"how": "h"}),
            dict(good, id="other.t"), dict(good, thresholds=[{"key": "no.such.key", "op": "=="}]),
            dict(good, thresholds=[{"key": "loudness.integrated_lufs", "op": "between"}]),
            dict(good, when_any=["not_a_feature"]), dict(good, stage="nowhere"), dict(good, extra=1),
            dict(good, kind="mechanical", manual=None, check={"script": "skill:nope/x.py", "pass": "ok"}),
        ]
        for c in cases:
            c = {k: v for k, v in c.items() if v is not None}
            self.assertTrue(qa.validate_decl(dict(base, items=[c]), p, HOUSE, REGISTRY, dirs), msg=str(c))


class BuilderTest(unittest.TestCase):
    def test_sprite_and_mixed_script_captions_get_their_items(self) -> None:
        ids = _ids(_build_plan(MIXED_SPRITE_PLAN, SPRITE_AND_TYPOGRAPHY))
        for want in ("avatar-pixel-companion.motion", "avatar-pixel-companion.presence_retro",
                     "word-captions-arabic-english.inline_ltr_terms", "word-captions-arabic-english.arabic_connected_glyphs"):
            self.assertIn(want, ids)

    def test_video_without_sprite_or_mixed_script_does_not(self) -> None:
        res = _build_plan(PLAIN_PLAN, SPRITE_AND_TYPOGRAPHY)
        ids = _ids(res)
        for unwanted in ("avatar-pixel-companion.motion", "avatar-pixel-companion.presence_retro", "avatar-pixel-companion.crisp_pixels",
                         "word-captions-arabic-english.inline_ltr_terms", "word-captions-arabic-english.arabic_connected_glyphs"):
            self.assertNotIn(unwanted, ids)
        self.assertIn("word-captions-arabic-english.legibility", ids)  # unconditional captions items stay

    def test_english_only_captions_with_sprite_gets_sprite_not_typography(self) -> None:
        plan = dict(PLAIN_PLAN, sprite={"use": True, "character": "Guest", "mode": "pop_in_out"})
        ids = _ids(_build_plan(plan, SPRITE_AND_TYPOGRAPHY))
        self.assertIn("avatar-pixel-companion.motion", ids)
        self.assertNotIn("avatar-pixel-companion.presence_retro", ids)  # OMG-only
        self.assertNotIn("word-captions-arabic-english.inline_ltr_terms", ids)

    def test_base_gate_is_always_included(self) -> None:
        res = qa.build([], set(), HOUSE, REGISTRY)
        ids = {m["id"] for m in res["items"]}
        for want in ("video-qa-gate.contact_sheets", "video-qa-gate.handoff_honesty", "video-qa-gate.no_publish", "video-qa-gate.loudness_report"):
            self.assertIn(want, ids)
        self.assertEqual(res["skills"], ["video-qa-gate"])

    def test_duplicates_merge_and_thresholds_are_resolved_from_house(self) -> None:
        res = qa.build(["loudness-mastering"], set(), HOUSE, REGISTRY)
        loud = [m for m in res["items"] if m["dedupe_key"] == "audio.loudness_master"]
        self.assertEqual(len(loud), 1)
        self.assertEqual(loud[0]["sources"], ["loudness-mastering", "video-qa-gate"])
        vals = {t["key"]: t["value"] for t in loud[0]["thresholds"]}
        self.assertEqual(vals["loudness.integrated_lufs"], HOUSE["loudness"]["integrated_lufs"])
        self.assertEqual(vals["loudness.true_peak_max_dbtp"], HOUSE["loudness"]["true_peak_max_dbtp"])

    def test_merge_rules_strictest_severity_mechanical_wins_and_features_register(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            for name, doc in {
                "video-qa-gate": {"items": [{"id": "video-qa-gate.a", "title": "A", "description": "d", "kind": "manual", "severity": "minor",
                                             "manual": {"how": "h", "evidence": "e"}, "dedupe_key": "x.same"}]},
                "skill-b": {"items": [{"id": "skill-b.a", "title": "B", "description": "d", "kind": "mechanical", "severity": "major",
                                       "check": {"script": "repo:run.sh", "args": "{final}", "pass": "exit code 0"}, "dedupe_key": "x.same"},
                                      {"id": "skill-b.gated", "title": "G", "description": "d", "kind": "manual", "severity": "minor",
                                       "manual": {"how": "h", "evidence": "e"}, "when_all": ["my_feature"]}],
                            "features": {"my_feature": {"description": "d", "derive_any": [{"path": "sprite.use", "truthy": True}]}}},
            }.items():
                d = root / "skills" / name
                d.mkdir(parents=True)
                (d / "SKILL.md").write_text("---\nname: x\n---\n")
                (d / "qa.yaml").write_text(yaml.safe_dump(dict(schema=qa.SCHEMA_ID, skill=name, **doc)))
            (root / "run.sh").write_text("#!/bin/sh\n")
            reg = qa.load_registry(root)
            self.assertIn("my_feature", reg)
            off = qa.build(["skill-b"], set(), HOUSE, reg, {"final": "F.mp4"}, root)
            self.assertEqual(off["errors"], [])
            self.assertEqual([m["id"] for m in off["items"]], ["skill-b.a"])
            m = off["items"][0]
            self.assertEqual((m["severity"], m["kind"], m["sources"], m["also_declared_as"]), ("major", "mechanical", ["skill-b", "video-qa-gate"], ["video-qa-gate.a"]))
            self.assertEqual(m["check"]["args"], "F.mp4")
            on = qa.build(["skill-b"], qa.derive_features({"sprite": {"use": True}}, reg), HOUSE, reg, None, root)
            self.assertIn("skill-b.gated", {x["id"] for x in on["items"]})

    def test_unknown_skill_and_missing_declaration_are_errors_pending_is_a_warning(self) -> None:
        res = qa.build(["no-such-skill", "text-alignment-gate"], set(), HOUSE, REGISTRY)
        self.assertEqual(len(res["errors"]), 1)
        self.assertIn("no-such-skill", res["errors"][0])
        self.assertEqual(res["unregistered"], ["text-alignment-gate"])
        with tempfile.TemporaryDirectory() as td:
            d = Path(td) / "skills" / "lonely"
            d.mkdir(parents=True)
            (d / "SKILL.md").write_text("x")
            res = qa.build(["lonely"], set(), HOUSE, REGISTRY, None, Path(td))
            self.assertTrue(any("no qa.yaml" in e for e in res["errors"]))

    def test_unknown_plan_feature_is_rejected(self) -> None:
        plan = dict(MIXED_SPRITE_PLAN, skills_used=["avatar-pixel-companion"], features=["nonsense"])
        r = check_plan.Report()
        check_plan.check_qa_skills(plan, r)
        self.assertTrue(any("nonsense" in e for e in r.errors))

    def test_cli_builds_markdown_and_json(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            md, js = Path(td) / "qa.md", Path(td) / "qa.json"
            rc = qa.main(["--plan", str(overlay_path("templates/omg-short/plan.example.yaml")), "--out-md", str(md), "--out-json", str(js)])
            self.assertEqual(rc, 0)
            data = json.loads(js.read_text())
            self.assertEqual(data["schema"], qa.OUT_SCHEMA_ID)
            self.assertIn("generated", md.read_text().lower())
            self.assertEqual(data["counts"]["items"], len(data["items"]))
            for m in data["items"]:
                self.assertEqual(m["kind"] == "mechanical", m["check"] is not None)
                if m["check"]:
                    self.assertTrue((REPO_ROOT / m["check"]["script"]).exists(), msg=m["id"])
            self.assertEqual(qa.main(["--validate-all"]), 0)


class TemplatePlansTest(unittest.TestCase):
    def test_example_plans_pass_and_checklists_follow_the_plan(self) -> None:
        omg = _plan("templates/omg-short/plan.example.yaml")
        at = _plan("templates/automatest-anime-short/plan.example.yaml")
        for plan in (omg, at):
            self.assertEqual(check_plan.validate(plan).errors, [])
        omg_ids, at_ids = _ids(_build_plan(omg)), _ids(_build_plan(at))
        self.assertIn("avatar-pixel-companion.presence_retro", omg_ids)      # OMG: sprite required
        self.assertIn("word-captions-arabic-english.inline_ltr_terms", omg_ids)
        self.assertIn("presenter-matting.edge_halo", omg_ids)              # plan declares features: [matte]
        self.assertNotIn("anime-portrait-talking-rig.drawn_mouth_only", omg_ids)
        self.assertIn("anime-portrait-talking-rig.drawn_mouth_only", at_ids)
        self.assertIn("workstation-gpu-session.session_logged", at_ids)
        self.assertIn("automatest-shorts.ai_disclosure", at_ids)
        self.assertNotIn("avatar-pixel-companion.motion", at_ids)          # optional sprite not used in the example
        self.assertNotIn("word-captions-arabic-english.inline_ltr_terms", at_ids)  # English only
        self.assertNotIn("presenter-matting.edge_halo", at_ids)

    def test_enabling_the_optional_sprite_adds_sprite_items_for_automatest(self) -> None:
        overlay_path("skills/automatest-shorts/SKILL.md")
        at = _plan("templates/automatest-anime-short/plan.example.yaml")
        at["sprite"] = {"use": True, "character": "Guest", "mode": "pop_in_out", "distinct_frames": None}
        self.assertEqual(check_plan.validate(at).errors, [])
        ids = _ids(_build_plan(at))
        self.assertIn("avatar-pixel-companion.motion", ids)
        self.assertNotIn("avatar-pixel-companion.presence_retro", ids)

    def test_blank_plans_are_incomplete_not_valid(self) -> None:
        for p in ("templates/omg-short/plan.yaml", "templates/automatest-anime-short/plan.yaml"):
            self.assertEqual(check_plan.main([str(overlay_path(p))]), 2)
            plan = _plan(p)
            self.assertTrue(plan["skills_used"])
            self.assertEqual(len(plan["skills_used"]), len(set(plan["skills_used"])))

    def test_plan_with_unknown_or_undeclared_skill_fails(self) -> None:
        omg = _plan("templates/omg-short/plan.example.yaml")
        omg["skills_used"] = omg["skills_used"] + ["made-up-skill"]
        self.assertTrue(any("made-up-skill" in e for e in check_plan.validate(omg).errors))
        omg["skills_used"] = []
        self.assertTrue(check_plan.validate(omg).errors)

    def test_schemas_require_the_same_top_level_keys_as_the_validator(self) -> None:
        for tpl, d in (("omg-short/v1", "omg-short"), ("automatest-anime-short/v1", "automatest-anime-short")):
            schema = qa.load_json(overlay_path(f"templates/{d}/plan.schema.json"))
            self.assertEqual(set(schema["required"]), set(check_plan.REQUIRED_TOP[tpl]))
            self.assertEqual(schema["properties"]["template"]["const"], tpl)

    def test_features_registry_and_schema_files_parse(self) -> None:
        for name, spec in REGISTRY.items():
            self.assertTrue(spec["description"], msg=name)
        schema = qa.load_json(REPO_ROOT / "docs/skill-map/qa.schema.json")
        self.assertEqual(schema["properties"]["schema"]["const"], qa.SCHEMA_ID)
        for tpl in ("omg-short", "automatest-anime-short"):
            self.assertTrue(overlay_path(f"templates/{tpl}/QA_CHECKLIST.md").read_text().startswith("# QA checklist"))


if __name__ == "__main__":
    unittest.main()
