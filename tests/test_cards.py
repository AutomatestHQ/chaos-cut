"""Card restructure drift guard (REVAMP 2026-12-11).

Level 1 media cards hold only ordered links plus an overrides table; Level 2 aspect cards are the ONLY home of their
rules and numbers. Every house-standards key is owned by exactly one aspect card, and its values (filter chains,
commands, numbers with units) may not appear in any other card, the root entry point or the router index.
"""
from __future__ import annotations

from functools import lru_cache
import json
import re
import unittest
from pathlib import Path
import sys as _sys
if str(Path(__file__).resolve().parent) not in _sys.path:
    _sys.path.insert(0, str(Path(__file__).resolve().parent))
from overlay_support import overlay_path  # private brand overlay fallback

ROOT = Path(__file__).resolve().parents[1]
ASPECTS = sorted((ROOT / "cards/aspects").glob("*.md"))
MEDIA = sorted((ROOT / "cards/media-types").glob("*.md"))
# Whole-repo docs are covered by the drift check. Only the research evidence file may quote raw numbers (it is the source
# the cards cite); episode data is per-episode content, not rules. Add to this set only with an owner-visible reason.
ALLOWLIST = {"references/house/revamp-quality-findings.md",
             "references/house/repo-study-top10.md",  # top-10 repo study evidence file (owner request t29u, 2026-12-11)
             "references/house/agy-anime-lessons.md"}  # agy anime-broadcast job: verified claims and caption-sync measurements (owner request pt40u)


@lru_cache(maxsize=1)
def tracked_docs() -> list[Path]:
    import subprocess
    out = subprocess.check_output(["git", "ls-files", "*.md"], cwd=ROOT, text=True).split()   # tracked files only (never the working tree)
    return [ROOT / f for f in out if f not in ALLOWLIST and not f.startswith("episodes/") and (ROOT / f).is_file()]


@lru_cache(maxsize=None)
def _read_doc(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def strip_keyed(text: str, key: str) -> str:
    """A literal house value may stay in prose only on a line that names its house key ("(house key <key>)"); such lines are
    checked separately (test_keyed_literals_match_the_house_value) and removed before the drift search."""
    top = key.split(".")[0]
    return "\n".join(l for l in text.splitlines() if f"house key {top}" not in l and f"house key `{top}" not in l)

HOUSE = json.loads((ROOT / "shared/house-standards.json").read_text(encoding="utf-8"))
META = {"decided", "source", "_note", "_doc", "_evidence", "measured"}
# Numbers that are house values, written the way people quote them. Key -> regex that must only appear in the owner card.
NUMBER_PATTERNS = {
    "loudness.integrated_lufs": r"-14(\.0)?\s*LUFS|LUFS\s*(of\s*)?-14\b",
    "loudness.true_peak_max_dbtp": r"-1\.5\s*dBTP|TP\s*(<=|≤)\s*-1\.5",
    "bgm.under_voice_lufs": r"-25\s*LUFS",
    "broll.max_clip_s": r"\b3\s*s or less|<=\s*3\s*s\b",
    "cold_open.min_s": r">=\s*3\s*s\b",
    "qa_thresholds.face_speckle_pct_max": r"speckle[^.\n|]{0,30}(<=|≤)\s*0\.6\s*%|0\.6\s*%\s*(face\s*)?speckle",
    "qa_thresholds.alpha_edge_shimmer_max": r"shimmer\s*(<=|≤)\s*3",
    "encode.final": r"crf[ =]18\b",
    "denoise.deepfilternet_atten_lim_db": r"-a 24\b|atten-lim-db\"?,? \"?24",
    "picture.sharpen_last_vf": r"cas=strength=0\.15",
    "picture.temporal_denoise_vf": r"fftdnoiz=sigma=3",
    "framing.split_headroom.panel_pct_min": r"headroom[^.\n|]{0,40}(>=|≥|about|at least)\s*4\s*%",
    "bgm.long_dialogue.bgm_stem_lufs": r"-32\.5\s*LUFS",
    "workstation.thermal.pause_c": r"\b89\s*°?\s*C\b",
    "captions.sync.pause_min_ms": r"(?:silences?|pauses?)[^.\n]{0,40}\b450\s*ms\b",
}


def frontmatter(text: str) -> dict[str, str]:
    m = re.match(r"---\n(.*?)\n---\n", text, re.S)
    out: dict[str, str] = {}
    if m:
        cur = None
        for line in m.group(1).splitlines():
            if re.match(r"^[A-Za-z_][\w-]*:", line):
                cur, v = line.split(":", 1); out[cur] = v.strip().removeprefix(">-").strip()
            elif cur:
                out[cur] = (out[cur] + " " + line.strip()).strip()
    return out


def leaves(d, prefix=""):
    for k, v in d.items():
        if k in META or k.startswith("_"):
            continue
        key = f"{prefix}{k}"
        if isinstance(v, dict):
            yield from leaves(v, key + ".")
        else:
            yield key, v


@lru_cache(maxsize=None)
def owns(card: Path) -> list[str]:
    raw = frontmatter(_read_doc(card)).get("owns", "[]").strip("[] ")
    return [x.strip() for x in raw.split(",") if x.strip()]


def owner_of(key: str) -> list[Path]:
    return [c for c in ASPECTS if any(key == o or key.startswith(o + ".") for o in owns(c))]


class TestCards(unittest.TestCase):
    def test_aspect_card_shape(self) -> None:
        self.assertGreaterEqual(len(ASPECTS), 17)
        for c in ASPECTS:
            t = c.read_text(encoding="utf-8"); fm = frontmatter(t)
            self.assertEqual(fm.get("name"), c.stem, c.name)
            self.assertTrue(fm.get("description", "").startswith("Use when"), c.name)
            for sec in ("## Inputs", "## Params (house keys)", "## Commands", "## Do not use when", "## QA checks"):
                self.assertIn(sec, t, f"{c.name}: missing {sec}")

    def test_every_house_key_has_exactly_one_owner(self) -> None:
        for key, _ in leaves(HOUSE):
            o = owner_of(key)
            self.assertEqual(len(o), 1, f"house key {key} owned by {[p.stem for p in o]}")
        for c in ASPECTS:
            for k in owns(c):
                node = HOUSE
                for part in k.split("."):
                    self.assertIn(part, node, f"{c.name} owns missing key {k}"); node = node[part]

    def _others(self, owner: Path) -> list[Path]:
        return [p for p in tracked_docs() if p != owner]   # other aspect cards are compared too (agy P0-8)

    def test_house_values_live_only_in_their_owner_card(self) -> None:
        for key, val in leaves(HOUSE):
            owner = owner_of(key)[0]
            vals = [val] if isinstance(val, str) else []
            for v in vals:
                if len(v) < 12 or (" " in v and not re.search(r"[=:]", v)) or not re.search(r"[\s=:]", v) or "scripts/" in v:
                    continue  # prose values and script paths are references, not rule text
                for p in self._others(owner):
                    self.assertNotIn(v, strip_keyed(_read_doc(p), key), f"value of {key} copied into {p.relative_to(ROOT)}; link the owner card instead")
        for key, pat in NUMBER_PATTERNS.items():
            owner = owner_of(key)[0]
            for p in self._others(owner):
                m = re.search(pat, strip_keyed(_read_doc(p).replace("\u2212", "-"), key), re.I)
                self.assertIsNone(m, f"house number {key} ('{m.group(0) if m else ''}') written in {p.relative_to(ROOT)}; it lives in {owner.relative_to(ROOT)}")

    def test_keyed_literals_match_the_house_value(self) -> None:
        def num(v):
            return re.sub(r"\.0\b", "", str(v))
        for p in tracked_docs():
            for line in _read_doc(p).splitlines():
                for m in re.finditer(r"([^()]{1,60}?)\s*\(house key `?([\w.-]+)`?\)", line):
                    key = m.group(2); val = HOUSE
                    for part in key.split("."):
                        self.assertIn(part, val, f"{p.relative_to(ROOT)} names unknown house key {key}"); val = val[part]
                    if isinstance(val, (int, float)):
                        self.assertIn(num(val), num(m.group(1)), f"{p.relative_to(ROOT)}: literal next to {key} is not the house value {val}: {m.group(0)}")
                    elif isinstance(val, str) and len(val) < 60:
                        self.assertIn(val, m.group(1) + " " + line, f"{p.relative_to(ROOT)}: literal next to {key} differs from the house value")

    def test_media_cards_are_links_and_overrides_only(self) -> None:
        self.assertGreaterEqual(len(MEDIA), 8)
        for c in MEDIA:
            t = c.read_text(encoding="utf-8"); fm = frontmatter(t)
            self.assertEqual(fm.get("name"), c.stem, c.name)
            self.assertTrue(fm.get("description", "").startswith("Use when"), c.name)
            body = t.split("\n---\n", 1)[1]
            section = None; rows = 0; qa = 0
            for line in body.splitlines():
                if not line.strip() or line.startswith("# Media card:") or line.startswith("Ordered links only;"):
                    continue
                if line.startswith("## "):
                    section = line; continue
                if section == "## Steps":
                    m = re.fullmatch(r"\d+\. \[[^\]]+\]\(([^)]+)\)", line)
                    self.assertIsNotNone(m, f"{c.name}: step is not a single link: {line!r}")
                    self.assertTrue((c.parent / m.group(1)).resolve().is_file(), f"{c.name}: broken link {m.group(1)}")
                elif section == "## QA checklist":
                    self.assertTrue(line.startswith("- [ ] "), f"{c.name}: QA section holds only checklist items: {line!r}")
                    qa += 1
                elif section == "## Overrides":
                    self.assertTrue(line.startswith("|"), f"{c.name}: rule text outside the overrides table: {line!r}")
                    rows += 1
                else:
                    self.fail(f"{c.name}: unexpected content outside Steps/Overrides: {line!r}")
            self.assertLessEqual(rows - 2, 6, f"{c.name}: overrides table too long; move rules into an aspect card")
            self.assertLessEqual(qa, 4, f"{c.name}: QA checklist too long")


    def test_level3_skills_point_to_their_cards_and_old_names_redirect(self) -> None:
        for sk, card in {"loudness-mastering": "loudness-mastering", "voice-cleanup-loudness": "voice-cleanup", "presenter-matting": "matting-cutout",
                         "video-qa-gate": "qa-gate", "remotion-vertical-short": "encoding-delivery", "workstation-fan-control": "thermal-gpu-session"}.items():
            self.assertIn(f"cards/aspects/{card}.md", (ROOT / "skills" / sk / "SKILL.md").read_text(encoding="utf-8"), sk)
        self.assertFalse((ROOT / "skills/ai-video-restore-relight").exists())
        self.assertTrue((ROOT / "skills/presenter-plate-cleanup/SKILL.md").is_file())
        retired = json.loads((ROOT / "retired_skills.json").read_text(encoding="utf-8"))
        self.assertEqual(retired["retired"]["ai-video-restore-relight"]["superseded_by"], "presenter-plate-cleanup")
        self.assertEqual(
            retired["retired"]["automatest-motion-graphics"]["superseded_by"],
            ["automatest-shorts", "automatest-launch-video"],
        )

    def test_thermal_card_has_fan_control_section_and_owns_workstation_fan(self) -> None:
        card = (ROOT / "cards/aspects/thermal-gpu-session.md").read_text(encoding="utf-8")
        self.assertIn("\n## Fan control during renders\n", card)
        self.assertEqual([c.stem for c in owner_of("workstation.fan")], ["thermal-gpu-session"])

    def test_asr_and_video_denoise_decisions_live_in_their_cards(self) -> None:
        self.assertEqual([c.stem for c in owner_of("asr")], ["captions-ar-en"])
        self.assertEqual([c.stem for c in owner_of("picture.video_denoise")], ["denoise"])
        asr = HOUSE["asr"]
        self.assertEqual((asr["gpu"]["model"], asr["gpu"]["compute_type"], asr["gpu"]["device"]), ("large-v3", "int8_float16", "cuda"))
        self.assertEqual((asr["cpu_fallback"]["model"], asr["cpu_fallback"]["device"]), ("medium", "cpu"))
        self.assertIn("fftdnoiz", HOUSE["picture"]["video_denoise"]["decision"])
        self.assertIn("FastDVDnet", HOUSE["picture"]["video_denoise"]["rejected"])

    def test_shorts_formula_is_shared_and_style_is_a_brand_kit_key(self) -> None:
        self.assertEqual([c.stem for c in owner_of("shorts_formula")], ["shorts-formula"])
        self.assertEqual([c.stem for c in owner_of("framing")], ["framing-safe-zones"])
        self.assertEqual([c.stem for c in owner_of("style_packs")], ["motion-graphics-beats"])
        self.assertEqual([c.stem for c in owner_of("qa_thresholds.face_keepout_overlap_px_max")], ["qa-gate"])
        f = HOUSE["framing"]
        self.assertEqual(f["face_keepout"]["overlap_px_max"], 0)
        self.assertEqual((f["split_headroom"]["panel_pct_min"], f["split_headroom"]["min_px_gt"], f["split_headroom"]["head_and_hair_panel"]), (4, 0, "top"))
        self.assertTrue(HOUSE["shorts_formula"]["mascot"]["required"])
        self.assertGreaterEqual(HOUSE["shorts_formula"]["broll"]["min_clips_per_38s"], 5)
        packs = HOUSE["style_packs"]
        self.assertEqual(set(packs), {"retro-8bit", "automatest-tech", "neutral"})
        self.assertTrue(packs["retro-8bit"]["keep_v2_effects"] and packs["retro-8bit"]["keep_v3_effects"])
        self.assertTrue(packs["automatest-tech"]["effects"])
        kit = json.loads((ROOT / "skills/brand-kit-manifest/templates/brand-kit.example.json").read_text(encoding="utf-8"))
        self.assertIn(kit["style_pack"], packs)
        # every short media card links the shared formula and the framing card; none restates the rules or numbers
        for name in ("vertical-short", "unbranded"):
            card = (ROOT / f"cards/media-types/{name}.md").read_text(encoding="utf-8")
            self.assertIn("../aspects/shorts-formula.md", card, name)
            self.assertIn("../aspects/framing-safe-zones.md", card, name)
            self.assertNotRegex(card, r"(?i)keep-out|headroom|B-roll density|top/bottom split", name)
        self.assertIn("retro-8bit", (overlay_path("cards/media-types/omg-short.md")).read_text(encoding="utf-8"))
        self.assertIn("automatest-tech", (overlay_path("cards/media-types/automatest-short.md")).read_text(encoding="utf-8"))
        for card in ("framing-safe-zones", "qa-gate", "shorts-formula"):
            txt = (ROOT / f"cards/aspects/{card}.md").read_text(encoding="utf-8")
            self.assertRegex(txt, r"(?i)keep-out")
        self.assertRegex((ROOT / "cards/aspects/framing-safe-zones.md").read_text(encoding="utf-8"), r"headroom")

    def test_crafting_apps_are_gone_from_the_workflow(self) -> None:
        for gone in ("skills/artcraft-suite", "shared/scripts/artcraft_studio_master.py", "shared/scripts/00_ensure_artcraft_creator_pro.sh"):
            self.assertFalse((ROOT / gone).exists(), gone)
        self.assertEqual(list((ROOT / "shared").rglob("*.ectemplate")), [])
        pat = re.compile(r"lightcraft-cli|filmcraft-cli|effectcraft-cli|photocraft-cli|artcraft-suite|artcraft_studio_master|\.ectemplate", re.I)
        allow = {"references/house/revamp-quality-findings.md"}
        for p in tracked_docs():
            rel = str(p.relative_to(ROOT))
            if rel in allow:
                continue
            self.assertIsNone(pat.search(p.read_text(encoding="utf-8")), f"{rel} still points at the removed Crafting Apps")
        self.assertNotIn("artcraft", json.dumps(HOUSE).lower())
        for p in (ROOT / "cards").rglob("*.md"):
            self.assertNotIn("artcraft-suite", p.read_text(encoding="utf-8"))

    def test_avatar_cards_carry_the_no_mouth_warp_rule(self) -> None:
        for name in ("avatar-anime-cartoon", "avatar-digital-twin"):
            t = (ROOT / "cards/media-types" / f"{name}.md").read_text(encoding="utf-8")
            self.assertRegex(t, r"NO mouth-warp lip-sync")
            self.assertIn("avatar-likeness-voice-acceptance", t)
        self.assertIn("60 fps", (ROOT / "cards/media-types/avatar-anime-cartoon.md").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
