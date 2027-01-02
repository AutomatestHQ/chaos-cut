#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""publish_gate.py: retro and Automatest pre-publish compliance gate. Reads a per-video publish manifest and the final file; never uploads, posts,
renames on Drive or touches any platform setting. It only reads files, runs ffprobe/ffmpeg locally and writes a report.

Usage:
  publish_gate.py MANIFEST.json [--final FILE] [--phase ingest|pre-delivery|pre-public] [--only GROUP[,GROUP...]]
                  [--plan plan.yaml] [--root DIR] [--out-dir DIR] [--today YYYY-MM-DD] [--json] [--log FILE]

Phases (shift-left): ingest = cheap static checks of the manifest (licence log, publisher policies, publish flag); pre-delivery = everything on the
final file, run before immediate Drive upload and the idempotent "(Done) " prefix (Owner Directive #2, 2026-12-18; YouTube upload/publish/schedule of any
visibility still requires explicit owner yes); pre-public = adds the owner's private-upload copyright result, the AI checkbox choice and the publish yes. Groups: structure, publish.flag, rights.policy, rights.broll,
rights.audio, rights.private_check, declarations.kids, declarations.ads, declarations.originality, ai.flags, ai.provenance, ai.hygiene, dubbing,
final.format, final.flash, final.sidecars, metadata, delivery. --only also takes a prefix such as rights or final.
Exit: 0 pass (notes and warnings allowed), 1 any FAIL, 2 unreadable manifest or usage. Numbers: house keys publish_gate.*, broll.max_clip_s, delivery.*.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import hmac
import importlib.util
import json
import math
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(REPO / "shared/scripts"))
import house_standards  # noqa: E402
import srtlib  # noqa: E402

SCHEMA = "video-producer/publish-manifest/v1"
PHASES = {"ingest": 0, "pre-delivery": 1, "pre-public": 2}
GROUPS = [("structure", 0), ("publish.flag", 0), ("rights.policy", 0), ("rights.broll", 0), ("rights.audio", 0), ("rights.private_check", 0),
          ("declarations.kids", 1), ("declarations.ads", 1), ("declarations.originality", 1), ("ai.flags", 1), ("ai.provenance", 1), ("ai.hygiene", 1),
          ("dubbing", 1), ("final.format", 1), ("final.flash", 1), ("final.sidecars", 1), ("metadata", 1), ("delivery", 1)]
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
SPAN_RE = re.compile(r"^\d+(:\d{2}){1,2}(\.\d+)?\s*-\s*\d+(:\d{2}){1,2}(\.\d+)?$")
AR = re.compile(r"[\u0600-\u06FF]")
REMINDER = ("REMINDER for the owner: the YouTube 'altered or synthetic content' box stays OFF by your choice and the AI disclosure is embedded metadata only; "
            "YouTube's policy expects disclosure for a realistic synthetic voice of a real person (its page lists cloning your own voice for dubs as not needing it), "
            "YouTube may label or act on undisclosed content, and how much embedded metadata survives YouTube's re-encode is unknown.")
THIRD_PARTY = {"royalty-free", "public-domain", "cc-by", "cc-by-sa"}
LICENCE_CANDS = (
    "licences.md",
    "plan/licences.md",
    "docs/licences.md",
    "notes/licences.md",
    "pack/notes/licences.md",
    "output/licences.md",
    "output/delivery_staging/licences.md",
)
SHA256_HEX_RE = re.compile(r"^[0-9a-f]{64}$")


_MISSING = object()


def hs(key: str):
    return house_standards.get(key)


class Gate:
    def __init__(
        self,
        manifest: dict,
        root: Path,
        final: Path | None,
        phase: str,
        today: dt.date,
        out_dir: Path,
        plan: Path | None,
        *,
        require_trusted_c2pa: bool = False,
        check_loudness: bool = False,
        check_postmux_echo: bool = False,
    ):
        self.m, self.root, self.final, self.phase, self.today, self.out_dir, self.plan = manifest, root, final, phase, today, out_dir, plan
        self.require_trusted_c2pa = require_trusted_c2pa
        self.check_loudness = check_loudness
        self.check_postmux_echo = check_postmux_echo
        self.p = PHASES[phase]
        self.results: list[dict] = []
        self.group = ""
        self._normalise(self.m)
        self._probe: dict | None = None
        self._loudness: dict | None = None
        self._postmux_echo: dict | None = None
        self._meta: dict | None = None
        self._meta_raw = None
        self._meta_error: str | None = None

    OBJECT_KEYS = {"rights", "ai", "declarations", "dubbing", "captions", "delivery", "private_upload_check", "owner_decision", "made_for_kids", "ad_suitability", "originality",
                   "repetition_check", "auto_dub", "embedded_provenance", "audio_watermark", "studio_checkbox", "voice_clone_consent", "reviewed", "owner_override",
                   "done_prefix_rename", "owner_yes", "owner_policy_acceptance"}
    LIST_KEYS = {"games", "broll_clips", "audio_assets", "notices", "languages", "own_dubs", "sidecars", "methods", "human_inputs", "cloud_media_assets"}

    def _normalise(self, node) -> None:
        """A null where the schema wants an object or list means 'unset': treat it as empty so checks fail cleanly instead of crashing."""
        if isinstance(node, dict):
            for k, v in list(node.items()):
                if v is None and k in self.OBJECT_KEYS:
                    node[k] = {}
                elif v is None and k in self.LIST_KEYS:
                    node[k] = []
                else:
                    self._normalise(v)
        elif isinstance(node, list):
            for v in node:
                self._normalise(v)

    # -- helpers
    def add(self, cid: str, status: str, msg: str, hint: str = "") -> None:
        self.results.append({"group": self.group, "id": f"{self.group}.{cid}", "status": status, "msg": msg, "hint": hint})

    def ok(self, cid: str, cond: bool, msg: str, hint: str = "", level: str = "FAIL") -> bool:
        self.add(cid, "PASS" if cond else level, msg, "" if cond else hint)
        return cond

    def get(self, path: str, default=None):
        cur = self.m
        for part in path.split("."):
            if not isinstance(cur, dict) or part not in cur:
                return default
            cur = cur[part]
        return cur

    def date(self, s) -> dt.date | None:
        if isinstance(s, str) and DATE_RE.match(s):
            try:
                return dt.date.fromisoformat(s)
            except ValueError:
                return None
        return None

    def path(self, rel: str) -> Path:
        q = Path(rel)
        return q if q.is_absolute() else self.root / q

    def sha(self, p: Path) -> str:
        import verify_models as _vm
        digest, _ = _vm.sha256_regular_nofollow(p)
        return digest

    def probe(self, p: Path) -> dict:
        try:
            out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration:stream=codec_type,width,height,r_frame_rate", "-of", "json", str(p)],
                                 capture_output=True, text=True, timeout=30)
        except subprocess.TimeoutExpired:
            return {"error": "ffprobe timed out after 30s"}
        if out.returncode != 0:
            return {"error": out.stderr.strip()[:200] or "ffprobe failed"}
        d = json.loads(out.stdout or "{}")
        v = [s for s in d.get("streams", []) if s.get("codec_type") == "video"]
        a = [s for s in d.get("streams", []) if s.get("codec_type") == "audio"]
        num, den = (v[0].get("r_frame_rate", "0/1").split("/") + ["1"])[:2] if v else ("0", "1")
        return {"duration": float(d.get("format", {}).get("duration", 0) or 0), "width": int(v[0]["width"]) if v else 0, "height": int(v[0]["height"]) if v else 0,
                "fps": (float(num) / float(den)) if float(den) else 0.0, "has_audio": bool(a), "has_video": bool(v)}

    def final_probe(self) -> dict:
        if self._probe is None:
            self._probe = self.probe(self.final) if self.final and self.final.is_file() else {"error": "final file missing"}
        return self._probe

    def duration(self) -> float | None:
        d = self.final_probe().get("duration")
        return float(d) if d else (float(self.m["duration_s"]) if isinstance(self.m.get("duration_s"), (int, float)) else None)

    def metadata(self) -> dict:
        if self._meta is None:
            rel = self.m.get("metadata_file")
            if not rel:
                self._meta_raw = {}
                self._meta = {}
            else:
                try:
                    loaded = json.loads(self.path(rel).read_text(encoding="utf-8"))
                except (OSError, ValueError) as e:
                    self._meta_error = f"metadata file unreadable or invalid JSON: {e}"
                    loaded = {}
                else:
                    if not isinstance(loaded, dict):
                        self._meta_error = "metadata JSON root must be an object"
                self._meta_raw = loaded
                self._meta = loaded if isinstance(loaded, dict) else {}
        return self._meta

    def metadata_texts(self) -> list[str]:
        self.metadata()
        out: list[str] = []

        def _collect(node) -> None:
            if isinstance(node, str):
                out.append(node)
            elif isinstance(node, dict):
                for v in node.values():
                    _collect(v)
            elif isinstance(node, list):
                for v in node:
                    _collect(v)

        _collect(self._meta_raw)
        return out

    def metadata_copy_texts(self) -> list[str]:
        """Primary user-facing copy fields (title/description/caption) used to decide RTL checks."""
        m = self.metadata()
        out: list[str] = []
        for k in ("title", "description", "pinnedComment", "pinned_comment"):
            if isinstance(m.get(k), str):
                out.append(m[k])
        for pk in ("youtubeShorts", "youtube", "tiktok"):
            blk = m.get(pk)
            if isinstance(blk, dict):
                for k in ("title", "description", "caption", "pinnedComment", "pinned_comment"):
                    if isinstance(blk.get(k), str):
                        out.append(blk[k])
        return out

    @staticmethod
    def _lang_subtag(val) -> str:
        return val.strip().split("-")[0].lower() if isinstance(val, str) else ""

    def required_sidecar_langs(self) -> tuple[str, ...]:
        if self.m.get("brand") == "retro":
            return ("ar", "en")
        cap = self.m.get("captions") if isinstance(self.m.get("captions"), dict) else {}
        dub = self.m.get("dubbing") if isinstance(self.m.get("dubbing"), dict) else {}
        sidecars = cap.get("sidecars") if isinstance(cap.get("sidecars"), list) else []
        dub_raw = dub.get("languages") if isinstance(dub.get("languages"), list) else []
        listed = {self._lang_subtag(s.get("lang")) for s in sidecars if isinstance(s, dict)}
        dub_langs = {self._lang_subtag(lg) for lg in dub_raw}
        has_ar = (
            "ar" in listed
            or "ar" in dub_langs
            or (cap.get("burned_in") is True and self._lang_subtag(cap.get("burned_in_language")) == "ar")
            or any(AR.search(t) for t in self.metadata_texts())
        )
        return ("ar", "en") if has_ar else ("en",)

    def uses_ai(self) -> bool:
        a = self.m.get("ai", {})
        return any(a.get(k) is True for k in ("voice_clone", "ai_dub", "realistic_ai_media", "ai_music_main_focus", "ai_presenter"))

    def strict(self) -> bool:
        return self.p >= 1

    def _find_licences_md(self) -> Path | None:
        roots = [self.root]
        if (self.root / "pack").is_dir():
            roots.append(self.root / "pack")
        for base in roots:
            for rel in LICENCE_CANDS:
                cand = base / rel
                if cand.is_file() and not cand.is_symlink():
                    return cand
        return None

    def _load_licences_text(self) -> tuple[Path | None, str | None, str | None]:
        """Return (path, stripped_lowercased_text, error_msg) after running pack_check bgm_and_licences content checks."""
        lp = self._find_licences_md()
        if lp is None:
            return None, None, "licences.md missing"
        pc_dir = str(HERE.parents[1] / "episode-pack-contract/scripts")
        if pc_dir not in sys.path:
            sys.path.insert(0, pc_dir)
        import pack_check as _pc
        err = _pc._content_problem("bgm_and_licences", lp)
        if err:
            return lp, None, err
        raw = lp.read_text(encoding="utf-8", errors="ignore")
        no_comments = re.sub(r"<!--.*?-->", "", raw, flags=re.DOTALL)
        stripped = "\n".join(
            ln.strip().lower()
            for ln in no_comments.splitlines()
            if ln.strip() and not ln.strip().startswith("#")
        )
        return lp, stripped, None

    @staticmethod
    def _item_logged_in_licences(item: dict, lic_lc: str) -> bool:
        tokens: list[str] = []
        for k in ("id", "file", "path", "source_url"):
            val = item.get(k)
            if isinstance(val, str) and val.strip():
                vs = val.strip()
                tokens.append(vs)
                if "/" in vs:
                    tokens.append(vs.rstrip("/").rsplit("/", 1)[-1])
        for tok in tokens:
            tl = tok.lower()
            if len(tl) < 3:
                continue
            if re.search(r"(?<![a-z0-9_./-])" + re.escape(tl) + r"(?![a-z0-9_./-])", lic_lc):
                return True
        return False

    def _safe_root_path(self, rel: str) -> tuple[Path | None, str | None]:
        raw = str(rel or "").strip()
        if not raw:
            return None, "empty path"
        rp = Path(raw)
        if rp.is_absolute() or ".." in rp.parts:
            return None, f"path traversal or absolute path refused: {raw!r}"
        cand = self.root / rp
        cur = self.root
        for part in rp.parts:
            cur = cur / part
            if cur.is_symlink():
                return None, f"refusing symlink path component: {raw!r}"
        try:
            if not cand.resolve(strict=False).is_relative_to(self.root.resolve(strict=False)):
                return None, f"path escapes episode root: {raw!r}"
        except (OSError, ValueError):
            return None, f"invalid path: {raw!r}"
        return cand, None

    def _load_validate_licences(self):
        vl_path = REPO / "shared/scripts/validate_licences.py"
        if not vl_path.is_file():
            raise RuntimeError(f"required helper missing: {vl_path}")
        spec = importlib.util.spec_from_file_location("validate_licences", vl_path)
        if spec is None or spec.loader is None:
            raise RuntimeError(f"cannot load helper: {vl_path}")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod

    def _verify_item_sha256(self, cid: str, label: str, item: dict) -> None:
        if "sha256" not in item or item.get("sha256") is None:
            return
        want = item.get("sha256")
        if not isinstance(want, str) or not SHA256_HEX_RE.match(want.strip().lower()):
            self.ok(cid, False, f"{label}: invalid sha256 format {want!r}", "Provide a 64-hex lowercase SHA-256 digest")
            return
        f = item.get("file")
        if isinstance(f, str) and f.strip():
            fp, perr = self._safe_root_path(f)
            if perr:
                self.ok(cid, False, f"{label}: unsafe file path: {perr}", "Keep asset paths relative inside the episode root without symlinks")
                return
            if self.strict() and fp and fp.is_file():
                got = self.sha(fp)
                self.ok(cid, hmac.compare_digest(got.lower(), want.strip().lower()), f"{label}: sha256 matches the log", "The asset changed after it was logged; re-log it")

    # -- groups
    def structure(self) -> None:
        if self.strict():
            pc_dir = str(HERE.parents[1] / "episode-pack-contract/scripts")
            if pc_dir not in sys.path:
                sys.path.insert(0, pc_dir)
            import pack_check as _pc
            _pc_root = self.root
            if not (_pc_root / "plan/plan.yaml").is_file() and (_pc_root / "pack/plan/plan.yaml").is_file():
                _pc_root = _pc_root / "pack"
            if not (_pc_root / "plan/plan.yaml").is_file():
                self.ok("pack_contract", False, "plan/plan.yaml missing: episode-pack-contract pre-delivery checks cannot run",
                        "Add plan/plan.yaml (or generate it with pack_check.py --generate); a missing plan never skips the contract")
            else:
                _pc_rep = _pc.validate_pack(_pc_root, stage="pre-delivery", skip_ids=("gate_reports",))  # this run writes publish_gate_report.json itself
                self.ok("pack_contract", bool(_pc_rep.get("ok")), "episode-pack-contract pre-delivery checks pass", "; ".join(_pc_rep.get("fails") or [])[:240])
            _lp, _lic_txt, _lic_err = self._load_licences_text()
            self.ok("licences_md", _lic_err is None, f"licences.md valid ({_lp.name})" if _lp and not _lic_err else f"licences.md invalid: {_lic_err}",
                    "Add a non-empty licences.md with clean provenance entries (no NC/GPL/AGPL/Mixkit/Arphic/TBD/TODO)")
        m = self.m
        self.ok("schema", m.get("schema") == SCHEMA, f"schema is {m.get('schema')!r}, expected {SCHEMA}", "Start from skills/publish-gate/templates/publish_manifest.example.json")
        for k in ("video_id", "brand", "format", "platform", "publish", "visibility", "metadata_file", "games", "rights", "ai", "declarations", "dubbing", "captions", "delivery"):
            self.ok(f"key_{k}", k in m, f"manifest key {k} present", f"Add {k} (see the schema)")
        formats = hs("publish_gate.brand_formats")
        brand, fmt = m.get("brand"), m.get("format")
        if self.ok("brand", brand in formats, f"brand {brand!r} is one of {sorted(formats)}", "Brand must be retro or Automatest"):
            self.ok("format_for_brand", fmt in formats[brand], f"{brand} format {fmt!r} allowed ({', '.join(formats[brand])})",
                    f"{brand} may only publish {formats[brand]} (owner decision {hs('publish_gate.brand_formats_decided')})")
        self.ok("platform", m.get("platform") == "youtube", f"platform {m.get('platform')!r}", "Only the youtube platform is gated so far")
        try:
            vl_mod = self._load_validate_licences()
        except RuntimeError as exc:
            self.add("remotion_and_spdx_hold", "FAIL", str(exc), "Restore shared/scripts/validate_licences.py")
            return
        pkg_problems: list[str] = []
        for rel in ("package.json", "remotion/package.json", "web/studio-muxer/package.json", "skills/remotion-vertical-short/templates/package.json"):
            pkg_problems.extend(vl_mod.check_package_json_licences(self.root / rel))
        if self.root.resolve() != REPO.resolve():
            pkg_problems.extend(vl_mod.check_package_json_licences(REPO / "skills/remotion-vertical-short/templates/package.json"))
        if pkg_problems:
            self.add("remotion_and_spdx_hold", "FAIL", "; ".join(pkg_problems), "Pin remotion/@remotion/* strictly <5.0.0 and remove denylisted dependencies")

    def publish_flag(self) -> None:
        m = self.m
        yes = m.get("owner_yes")
        yes_on = self.date(yes.get("on")) if isinstance(yes, dict) else None
        yes_ok = (
            isinstance(yes, dict)
            and isinstance(yes.get("by"), str)
            and yes.get("by") == "owner"
            and bool(yes_on)
            and yes_on <= self.today
            and isinstance(yes.get("channel"), str)
            and bool(yes.get("channel").strip())
            and isinstance(yes.get("final_text_ref"), str)
            and bool(yes.get("final_text_ref").strip())
        )
        pub = m.get("publish")
        self.ok("publish_is_false", pub is False or (pub is True and bool(yes_ok)), f"publish is {pub!r}" + (" with the owner's recorded yes" if pub is True else ""),
                "Set publish to false until the owner says yes in words naming channel and final text; an agent message is not the yes")
        vis = m.get("visibility")
        self.ok("visibility", vis in ("private", "unlisted") or (vis == "public" and bool(yes_ok)), f"visibility {vis!r}",
                "Keep private or unlisted until the owner's recorded yes")
        if self.plan:
            try:
                import yaml
                plan = yaml.safe_load(self.plan.read_text(encoding="utf-8")) or {}
            except Exception as e:  # noqa: BLE001
                self.add("plan_flag", "FAIL", f"cannot read plan {self.plan}: {e}", "Pass a readable plan.yaml")
                return
            self.ok("plan_flag", plan.get("publish") is False or (plan.get("publish") is True and bool(yes_ok)), f"plan publish is {plan.get('publish')!r}",
                    "Set publish: false in the plan until the owner says yes")

    def rights_policy(self) -> None:
        pols: dict[str, dict] = {}
        for row_item in json.loads((HERE.parent / "references/publisher-policies.json").read_text(encoding="utf-8"))["publishers"]:
            pols[row_item["id"]] = row_item
            for alias in row_item.get("aliases") or []:
                pols.setdefault(alias, row_item)
        r = self.m.get("rights", {})
        games = self.m.get("games", [])
        monetised = r.get("monetised")
        self.ok("monetised_set", isinstance(monetised, bool), f"rights.monetised is {monetised!r}", "Owner field: true if the channel is or plans to be monetised, else false")
        self.ok("commentary_flag", isinstance(r.get("commentary_present"), bool), "rights.commentary_present recorded", "Say whether the video has the presenter's own commentary")
        if not games:
            self.add("games", "PASS", "no game footage or characters declared (games is empty)")
        max_age = int(hs("publish_gate.policy_max_age_days"))
        for g in games:
            pid = g.get("publisher") if isinstance(g, dict) else None
            title = g.get("title", pid) if isinstance(g, dict) else str(g)
            row = pols.get(pid)
            if not self.ok(f"row_{pid}", row is not None, f"{title}: publisher policy row {pid!r} exists", f"Add a row to references/publisher-policies.json from the publisher's own page for {title}"):
                continue
            rd = self.date(row["read_on"])
            age = (self.today - rd).days if rd else None
            self.ok(f"fresh_{pid}", age is not None and 0 <= age <= max_age, f"{row['name']}: policy read {row['read_on']} ({age} days old, max {max_age})",
                    "Re-read the publisher page and update read_on and the row")
            mon = row["monetisation"]
            opa = r.get("owner_policy_acceptance")
            acc = (opa.get(pid) or opa.get(row["id"])) if isinstance(opa, dict) else None
            acc_date = self.date(acc.get("decided_on")) if isinstance(acc, dict) else None
            acc_stmt = acc.get("statement") if isinstance(acc, dict) else None
            acc_ok = (
                isinstance(acc, dict)
                and acc.get("decided_by") == "owner"
                and bool(acc_date)
                and acc_date <= self.today
                and isinstance(acc_stmt, str)
                and len(acc_stmt.strip()) >= 10
            )
            if mon == "unknown":
                self.add(f"monetisation_{pid}", "FAIL", f"{row['name']}: no verified policy for this channel", "Read the publisher's policy for the channel's region and update the row before using the game")
            elif mon == "allowed":
                self.add(f"monetisation_{pid}", "PASS", f"{row['name']}: monetisation allowed by the publisher page")
            elif mon == "allowed_via_named_method":
                self.ok(f"monetisation_{pid}", "YouTube Partner Program" in row.get("named_methods", []) or monetised is False, f"{row['name']}: monetisation only through the publisher's named methods", "Check the named methods list")
            else:
                if monetised is False:
                    self.add(f"monetisation_{pid}", "PASS", f"{row['name']}: {mon}; channel is not monetised")
                elif acc_ok:
                    self.add(f"monetisation_{pid}", "WARN", f"{row['name']}: {mon}; the owner accepted this on {acc['decided_on']}")
                else:
                    self.add(f"monetisation_{pid}", "FAIL", f"{row['name']}: policy is {mon} and the channel is or may be monetised, no owner acceptance recorded",
                             "Owner decides: record rights.owner_policy_acceptance with decided_by owner, decided_on and a statement, or do not monetise")
            if row.get("individual_only"):
                ind = r.get("owner_is_individual_creator")
                self.ok(f"individual_{pid}", ind is True or bool(acc_ok), f"{row['name']}: guidelines cover individual creators only (owner attests: {ind!r})",
                        "Owner must attest rights.owner_is_individual_creator or accept the risk in owner_policy_acceptance")
            if row.get("commentary_required"):
                self.ok(f"commentary_{pid}", r.get("commentary_present") is True, f"{row['name']}: own commentary required and present", "Add the presenter's commentary; mere copies are not allowed")
            if row.get("required_notice"):
                notes = r.get("notices", [])
                match_ids = {pid, row["id"]}
                has = any(isinstance(n, dict) and n.get("publisher") in match_ids and n.get("text") == row["required_notice"] for n in notes)
                self.ok(f"notice_{pid}", has, f"{row['name']}: required notice recorded", f"Show the notice and record it in rights.notices: {row['required_notice']}")

    def rights_broll(self) -> None:
        r = self.m.get("rights", {})
        clips = r.get("broll_clips")
        if not self.ok("list", isinstance(clips, list), "rights.broll_clips is a list (empty if no B-roll)", "Add rights.broll_clips"):
            return
        mx = float(hs("broll.max_clip_s"))
        total = 0.0
        fw_dir = str(HERE.parents[1] / "asset-licences-log/scripts")
        if fw_dir not in sys.path:
            sys.path.insert(0, fw_dir)
        import pack_spdx_firewall as _spdx_fw
        try:
            vl_mod = self._load_validate_licences()
        except RuntimeError as exc:
            self.add("validate_licences", "FAIL", str(exc), "Restore shared/scripts/validate_licences.py")
            return
        lic_lc: str | None = None
        if self.strict() and clips:
            _lp, lic_lc, lic_err = self._load_licences_text()
            self.ok("licences_md", lic_err is None, "licences.md present and valid for B-roll cross-check" if not lic_err else f"licences.md invalid: {lic_err}",
                    "Create a clean licences.md logging every B-roll clip")
        for i, c in enumerate(clips, 1):
            n = f"clip{i}"
            d = c.get("used_duration_s")
            total += d if isinstance(d, (int, float)) else 0
            self.ok(f"{n}_len", isinstance(d, (int, float)) and 0 < d <= mx + 0.05, f"B-roll {i}: {d} s on screen (max {mx:g} s, house key broll.max_clip_s)", f"Trim clip {i} to {mx:g} s or less")
            self.ok(f"{n}_source", str(c.get("source_url", "")).startswith("https://") and bool(SPAN_RE.match(str(c.get("source_span", "")))),
                    f"B-roll {i}: source URL and source span logged", "Log the https source URL and the span like 0:30-0:33")
            self.ok(f"{n}_audio", c.get("audio_stripped") is True, f"B-roll {i}: original game audio stripped (attested)", "Strip the clip audio; Valve and Nintendo forbid separate use of game sound")
            fw_row = dict(c)
            if not (fw_row.get("licence") or fw_row.get("license")):
                prov = fw_row.get("provenance")
                fw_row["licence"] = prov.strip() if isinstance(prov, str) and prov.strip() else "fair-use"
            broll_spdx_errs = list(_spdx_fw.audit([fw_row])) + list(vl_mod.check_asset(self.root, c))
            self.ok(f"{n}_spdx", not broll_spdx_errs, f"B-roll {i}: commercial SPDX firewall pass" if not broll_spdx_errs else "; ".join(broll_spdx_errs),
                    "Remove NC/ND/GPL/AGPL/Mixkit/Arphic/unapproved B-roll clips")
            self._verify_item_sha256(f"{n}_sha", f"B-roll {i}", c)
            if self.strict() and lic_lc is not None:
                self.ok(f"{n}_in_licences", self._item_logged_in_licences(c, lic_lc), f"B-roll {i} ({c.get('file') or c.get('id')}) logged in licences.md",
                        "Add a provenance row for this B-roll clip in licences.md")
            f = c.get("file")
            if f:
                sfp, perr = self._safe_root_path(f)
                if perr:
                    self.add(f"{n}_file", "FAIL", f"B-roll {i}: unsafe file path: {perr}", "Keep B-roll clip paths relative inside the episode root without symlinks")
                    continue
                if self.strict() and sfp and sfp.is_file():
                    pr = self.probe(sfp)
                    if "error" in pr:
                        self.add(f"{n}_file", "FAIL", f"B-roll {i}: cannot probe {f}: {pr['error']}", "Re-export the clip")
                    else:
                        self.ok(f"{n}_file", (not pr["has_audio"]) and pr["duration"] <= mx + 0.1, f"B-roll {i}: file has no audio stream and is {pr['duration']:.2f} s", f"Re-cut {f} without audio and at {mx:g} s or less")
                elif self.strict():
                    self.add(f"{n}_file", "FAIL", f"B-roll {i}: file {f} not found", "Point file at the used clip, relative to the episode root")
        dur = self.duration()
        warn = float(hs("publish_gate.third_party_picture_share_warn"))
        if clips and dur:
            share = total / dur
            self.add("share", "WARN" if share > warn else "PASS", f"third-party picture is {100 * share:.0f} percent of the runtime (warn above {100 * warn:.0f}, provisional house judgement)")

    def rights_audio(self) -> None:
        r = self.m.get("rights", {})
        assets = r.get("audio_assets")
        if not self.ok("list", isinstance(assets, list), "rights.audio_assets is a list", "List every music, SFX, voice and image asset"):
            return
        self.ok("complete", r.get("assets_complete") is True, "owner or agent attests every music, SFX, voice and image asset in the final is listed", "Walk the final's asset list against this log, then set assets_complete true")
        self.ok("no_game_audio", r.get("game_audio_in_final") is False, "no game audio in the final mix", "Remove game sound; strip B-roll audio")
        allowed = hs("publish_gate.audio_provenance_allowed")
        fw_dir = str(HERE.parents[1] / "asset-licences-log/scripts")
        if fw_dir not in sys.path:
            sys.path.insert(0, fw_dir)
        import pack_spdx_firewall as _spdx_fw
        try:
            vl_mod = self._load_validate_licences()
        except RuntimeError as exc:
            self.add("validate_licences", "FAIL", str(exc), "Restore shared/scripts/validate_licences.py")
            return
        lic_lc: str | None = None
        if self.strict():
            _lp, lic_lc, lic_err = self._load_licences_text()
            self.ok("licences_md", lic_err is None, "licences.md present and valid for asset cross-check" if not lic_err else f"licences.md invalid: {lic_err}",
                    "Create a clean licences.md logging every audio/visual asset")
        third_party_audio = False
        for i, a in enumerate(assets, 1):
            n = f"a{i}"
            kind, prov = a.get("kind"), a.get("provenance")
            label = f"{kind} {a.get('file', i)}"
            fw_row = dict(a)
            if not (fw_row.get("licence") or fw_row.get("license")) and isinstance(prov, str) and prov.strip():
                fw_row["licence"] = prov.strip()
            spdx_errs = list(_spdx_fw.audit([fw_row])) + list(vl_mod.check_asset(self.root, a))
            self.ok(f"{n}_spdx", not spdx_errs, f"{label}: commercial SPDX firewall pass" if not spdx_errs else "; ".join(spdx_errs),
                    "Remove NC/ND/GPL/AGPL/Mixkit/Arphic/unattributed CC-BY assets")
            self._verify_item_sha256(f"{n}_sha", label, a)
            if self.strict() and lic_lc is not None:
                self.ok(f"{n}_in_licences", self._item_logged_in_licences(a, lic_lc), f"{label}: logged in licences.md",
                        "Add a provenance row for this asset in licences.md")
            ai_music_ok = False
            if kind == "music" and prov == "ai-generated":
                appr = a.get("owner_approval")
                ai_music_ok = (isinstance(appr, dict) and appr.get('by') == 'owner' and bool(self.date(appr.get('on'))) and self.date(appr.get('on')) <= self.today and isinstance(appr.get('text'), str) and bool(appr['text'].strip()))
                self.ok(f"{n}_prov", ai_music_ok, f"{label}: AI-generated music with owner approval recorded" if ai_music_ok else f"{label}: AI-generated music without owner approval",
                        "AI-generated music (e.g. a generated track supplied in the episode pack) needs owner_approval {by: 'owner', on: YYYY-MM-DD <= today, text: the owner's approval}")
                if not ai_music_ok:
                    continue
            elif not self.ok(f"{n}_prov", kind in allowed and prov in allowed.get(kind, []), f"{label}: provenance {prov!r} is allowed for {kind}",
                           f"Allowed for {kind}: {allowed.get(kind)}. Music and SFX: self-synthesised or royalty-free; images may also be CC BY or CC BY-SA with credit"):
                continue
            if kind in ("music", "sfx") and prov in THIRD_PARTY:
                third_party_audio = True
            f = a.get("file")
            fp, perr = self._safe_root_path(f) if isinstance(f, str) and f.strip() else (None, None)
            if perr:
                self.ok(f"{n}_file", False, f"{label}: unsafe file path: {perr}", "Keep asset paths relative inside the episode root without symlinks")
                continue
            if self.strict():
                self.ok(f"{n}_file", bool(fp and fp.is_file()), f"{label}: file exists", "Point file at the asset in the episode")
            if prov in ("self-synthesised", "self-made"):
                if prov == "self-synthesised":
                    gs = a.get("generator_script")
                    self.ok(f"{n}_gen", bool(gs) and bool(re.fullmatch(r"[0-9a-f]{64}", str(a.get("generator_sha256", "")))), f"{label}: generator script and its sha256 logged", "Log generator_script and generator_sha256 (and the seed or params)")
                    if self.strict() and gs and a.get("generator_sha256"):
                        gs_fp, gs_err = self._safe_root_path(str(gs))
                        if gs_err:
                            self.ok(f"{n}_genhash", False, f"{label}: unsafe generator_script path: {gs_err}", "Keep generator_script relative inside the episode root without symlinks")
                        elif gs_fp and gs_fp.is_file():
                            self.ok(f"{n}_genhash", hmac.compare_digest(self.sha(gs_fp).lower(), str(a["generator_sha256"]).lower()), f"{label}: generator script hash matches", "Re-log the generator after changing it")
                else:
                    self.ok(f"{n}_made", bool(a.get("source_note")), f"{label}: how it was made is noted", "Add source_note")
            elif ai_music_ok:
                self.ok(f"{n}_ai_note", bool(str(a.get("source_note", "")).strip()) or bool(str(a.get("generator", "")).strip()),
                        f"{label}: AI music source noted", "Record source_note or generator (tool and how the track was supplied)")
            elif prov == "own-recording":
                self.ok(f"{n}_rec", bool(a.get("performer")) and bool(self.date(a.get("recorded_on"))), f"{label}: performer and recording date logged", "Log performer and recorded_on")
            else:
                self.ok(f"{n}_lic", str(a.get("licence_url", "")).startswith("https://") and bool(self.date(a.get("retrieved_on"))), f"{label}: licence URL and retrieval date logged", "Log licence_url and retrieved_on")
                if self.strict():
                    lf = a.get("licence_file")
                    if lf:
                        lf_fp, lf_err = self._safe_root_path(str(lf))
                        self.ok(f"{n}_licfile", (lf_err is None) and bool(lf_fp and lf_fp.is_file()), f"{label}: saved copy of the licence text exists" if not lf_err else f"{label}: unsafe licence_file path: {lf_err}", "Save the licence text inside the episode root without symlinks and set licence_file")
                    else:
                        self.ok(f"{n}_licfile", False, f"{label}: saved copy of the licence text exists", "Save the licence text next to the log and set licence_file")
                if prov in ("cc-by", "cc-by-sa"):
                    credit = str(a.get("attribution_text", ""))
                    where = a.get("credit_shown_in")
                    self.ok(f"{n}_credit", bool(credit) and where in ("description", "on_screen", "end_card"), f"{label}: credit text and where it is shown are logged", "CC BY and CC BY-SA need credit: set attribution_text and credit_shown_in")
                    if where == "description" and self.strict():
                        self.ok(f"{n}_credit_in_desc", any(credit in t for t in self.metadata_texts()), f"{label}: credit text appears in the description", "Paste the attribution into the description")
                    if prov == "cc-by-sa":
                        self.add(f"{n}_sa", "WARN" if a.get("modified") is True else "PASS", f"{label}: CC BY-SA image" + ("; it was modified, so the adaptation must carry the same licence (owner decision)" if a.get("modified") is True else ", used unmodified with credit"))
        derived = third_party_audio
        self.ok("third_party_flag", r.get("third_party_audio_present") is derived, f"third_party_audio_present is {r.get('third_party_audio_present')!r}; the log implies {derived}", "Make the flag match the audio log")
        dur = self.duration()
        if self.m.get("format") == "short" and dur and dur > float(hs("publish_gate.claim_block_over_s")):
            self.ok("claim_risk", not derived, f"Short of {dur:.0f} s with {'third-party' if derived else 'no third-party'} music or SFX (claims on Shorts over {hs('publish_gate.claim_block_over_s')} s block the video)",
                    "Use only self-synthesised audio for a Short over a minute, or cut it to a minute or less (house conservative reading of the YouTube rule)")

    def rights_private_check(self) -> None:
        c = self.m.get("rights", {}).get("private_upload_check", {})
        st = c.get("status", "not_done")
        valid = {"not_done", "pending", "clean", "claim_found", "claim_released", "claim_disputed", "claim_accepted"}
        self.ok("status_valid", st in valid, f"private upload check status {st!r}", f"One of {sorted(valid)}")
        dur = self.duration()
        long_short = self.m.get("format") == "short" and bool(dur) and dur > float(hs("publish_gate.claim_block_over_s"))
        if self.p < 2:
            self.add("result", "NOTE", f"Copyright check result is read after delivery: the owner uploads Private, reads YouTube's Checks result, records it (status {st}); this gate never uploads",
                     "Then run publish_gate.py --phase pre-public")
            return
        ev = c.get("evidence_file")
        chk_on = self.date(c.get("checked_on"))
        ev_fp, ev_err = self._safe_root_path(ev) if isinstance(ev, str) and ev.strip() else (None, "missing")
        self.ok("evidence", (ev_err is None) and bool(ev_fp and ev_fp.is_file()) and bool(chk_on) and chk_on <= self.today, "Checks result evidence file and date recorded" if ev_err is None or ev_err == "missing" else f"unsafe evidence_file path: {ev_err}", "Save a screenshot or text of the Studio Checks result inside the episode root without symlinks and set evidence_file and checked_on (<= today)")
        self.ok("by_owner", c.get("performed_by") == "owner", "the private upload and the read were done by the owner or with his yes", "Record performed_by: owner")
        if st in ("clean", "claim_released"):
            self.add("result", "PASS", f"copyright check {st}")
        elif st in ("claim_found", "claim_accepted") and not long_short:
            od = c.get("owner_decision")
            od_on = self.date(od.get("decided_on")) if isinstance(od, dict) else None
            self.ok("result", isinstance(od, dict) and od.get("decision") == "publish" and od.get("decided_by") == "owner" and bool(od_on) and od_on <= self.today, f"copyright claim found; owner decision {od.get('decision') if isinstance(od, dict) else None!r}", "Owner decides: fix and re-check, or record decision publish with decided_on <= today")
        else:
            self.add("result", "FAIL", f"copyright check is {st}" + (" and a Short over a minute with a claim is blocked" if long_short else ""), "Remove the claimed content or wait for the dispute; re-run the check")

    def decl_kids(self) -> None:
        k = self.m.get("declarations", {}).get("made_for_kids")
        if k is None or not isinstance(k, dict):
            self.add("set", "FAIL", "made_for_kids is not set: this is a required owner field with no default", "Owner decides 'yes' or 'no' per video (YouTube: legal duty of the creator under COPPA; Owner Directive #1 uses string 'no' for retro and Automatest channels, still recorded explicitly with decided_by: 'owner' and decided_on; booleans fail)")
            return
        self.ok("value", k.get("value") in ("yes", "no"), f"made_for_kids value {k.get('value')!r}", "Set value to yes or no; unset, null and unsure all fail")
        self.ok("owner", k.get("decided_by") == "owner" and bool(self.date(k.get("decided_on"))) and self.date(k.get("decided_on")) <= self.today, "decided_by owner with a date", "Record decided_by owner and decided_on")
        if k.get("value") == "yes":
            self.add("yes_note", "NOTE", "Owner marked this video made for kids; YouTube limits features on such videos")

    def decl_ads(self) -> None:
        a = self.m.get("declarations", {}).get("ad_suitability", {})
        keys = ("graphic_violence_in_first_s", "graphic_violence_in_thumbnail", "profanity_in_title_or_thumbnail", "sexual_content_in_game_story_or_title", "shocking_gameplay_focus")
        self.ok("answers", all(isinstance(a.get(k), bool) for k in keys), "all five ad-suitability answers are yes or no", f"Answer each of {', '.join(keys)} with true or false")
        win = float(hs("publish_gate.ad_check_window_s"))
        self.ok("window", isinstance(a.get("first_seconds_checked_s"), (int, float)) and a["first_seconds_checked_s"] >= win, f"first {a.get('first_seconds_checked_s')} s checked (need {win:g} s, house key publish_gate.ad_check_window_s)", "Look at frames of the first 15 s and the thumbnail")
        rev_on = self.date(a.get("reviewed_on"))
        self.ok("reviewer", isinstance(a.get("reviewed_by"), str) and bool(a["reviewed_by"].strip()) and bool(rev_on) and rev_on <= self.today, "reviewer and date recorded", "Record reviewed_by and reviewed_on (<= today)")
        any_true = any(a.get(k) is True for k in keys)
        rating = a.get("self_rating")
        self.ok("rating", rating in ("all_ads", "limited", "none") and not (any_true and rating == "all_ads"), f"self rating {rating!r}" + (" with a flagged issue" if any_true else ""), "A flagged issue means limited or none, not all_ads")
        if any_true:
            self.add("expect_limited", "WARN", "an ad-suitability issue is flagged: expect limited or no ads on this video")

    def decl_originality(self) -> None:
        o = self.m.get("declarations", {}).get("originality", {})
        mn = int(hs("publish_gate.originality_note_min_chars"))
        self.ok("note", len(str(o.get("note", "")).strip()) >= mn, f"originality note has {len(str(o.get('note', '')).strip())} characters (min {mn}, provisional)", "Say what is new in this video: commentary, script, presenter, edit")
        hi = o.get("human_inputs")
        self.ok("human_inputs", isinstance(hi, list) and bool(set(hi) & {"commentary", "original_script", "presenter", "original_edit", "research"}), f"human inputs recorded: {hi}", "List at least one of commentary, original_script, presenter, original_edit, research")
        self.ok("not_template_only", o.get("template_only") is False, "not template-only or mass-produced (attested)", "YouTube's inauthentic-content policy: add real human input")
        self.ok("watermark_free", o.get("foreign_watermark_free") is True, "clean master without a foreign platform watermark (attested)", "Re-export without watermarks before cross-posting")
        rc = o.get("repetition_check", {})
        self.ok("repetition", isinstance(rc.get("compared_last_n"), int) and rc["compared_last_n"] >= 5 and (rc.get("verdict") == "distinct" or (rc.get("verdict") == "similar" and rc.get("owner_override") is True)),
                f"compared with the last {rc.get('compared_last_n')} videos: {rc.get('verdict')!r}", "Compare title, hook and script with the last 5 or more videos; similar ones need the owner's override")

    def ai_flags(self) -> None:
        a = self.m.get("ai", {})
        for k in ("voice_clone", "ai_dub", "realistic_ai_media", "ai_music_main_focus"):
            self.ok(k, isinstance(a.get(k), bool), f"ai.{k} is {a.get(k)!r}", f"Record ai.{k} as true or false")
        if a.get("voice_clone") is True:
            c = a.get("voice_clone_consent")
            c_on = self.date(c.get("on")) if isinstance(c, dict) else None
            self.ok("consent", isinstance(c, dict) and isinstance(c.get("by"), str) and bool(c["by"].strip()) and bool(c_on) and c_on <= self.today and isinstance(c.get("ref"), str) and bool(c["ref"].strip()), "voice owner's consent for the clone is logged", "Log voice_clone_consent {by, on (<= today), ref}")
        chk = a.get("studio_checkbox")
        if self.p >= 2:
            chk_on = self.date(chk.get("decided_on")) if isinstance(chk, dict) else None
            self.ok("checkbox_recorded", isinstance(chk, dict) and chk.get("value") in ("off", "on") and chk.get("decided_by") == "owner" and bool(chk_on) and chk_on <= self.today and chk.get("reminder_shown") is True,
                    f"owner's choice for the YouTube altered-or-synthetic box recorded: {chk.get('value') if isinstance(chk, dict) else None!r}", "Show the reminder, then record studio_checkbox {value, decided_by owner, decided_on (<= today), reminder_shown true}")
        else:
            self.add("checkbox_default", "PASS", f"YouTube altered-or-synthetic box default: {hs('publish_gate.ai_disclosure.studio_checkbox_default')}" + ("" if not chk else f" (recorded {chk.get('value')!r})"))
        if self.uses_ai() and (not isinstance(chk, dict) or chk.get("value") != "on"):
            self.add("reminder", "NOTE", REMINDER)

    def _cloud_media_provenance(self) -> None:
        assets = (self.m.get("ai") or {}).get("cloud_media_assets") or []
        if not assets:
            return
        helper = REPO / "shared/scripts/validate_licences.py"
        spec = importlib.util.spec_from_file_location("validate_licences", helper)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        problems = []
        for asset in assets:
            if isinstance(asset, dict):
                problems.extend(mod.check_asset(self.root, asset))
        self.ok(
            "cloud_c2pa",
            not problems,
            "cloud-generated assets keep PROVENANCE.md and the untouched original C2PA ingredient"
            if not problems else "; ".join(problems),
            "Keep the original cloud file with its C2PA manifest and write PROVENANCE.md beside it",
        )

    def ai_provenance(self) -> None:
        a = self.m.get("ai", {})
        self._cloud_media_provenance()
        wm = a.get("audio_watermark")
        if isinstance(wm, dict) and wm.get("used") is True:
            self.ok("wm_licence", bool(wm.get("method")) and bool(wm.get("licence")), f"audio watermark {wm.get('method')} with licence {wm.get('licence')} recorded", "Record method and licence of the watermarker (AudioSeal is MIT, code and weights)")
            det = wm.get("detected_in_final")
            self.add("wm_detect", "FAIL" if det is False else ("WARN" if det is None else "PASS"), f"watermark detected in the final file: {det!r}", "Run the detector on the final audio and record the result")
        if not self.uses_ai():
            try:
                raw_mode = hs("publish_gate.hidden_markers.c2pa.signing_mode")
            except KeyError:
                raw_mode = _MISSING
            if self.require_trusted_c2pa or (raw_mode is not _MISSING and raw_mode != "local_dev_ca"):
                self._check_trusted_c2pa([])
            else:
                self.add("embedded", "PASS", "no voice clone, AI dub or realistic AI media declared: no provenance mark required")
            return
        ep = a.get("embedded_provenance", {})
        methods = ep.get("methods", [])
        self.ok("method", "xmp-iptc" in methods, f"embedded provenance methods {methods}", "AI use needs the XMP/IPTC digitalSourceType mark (run embed_provenance.py embed as the last step)")
        if not (self.final and self.final.is_file()):
            self.add("embedded", "FAIL", "final file missing, cannot verify the embedded mark", "Pass --final")
            return
        spec = importlib.util.spec_from_file_location("embed_provenance", HERE / "embed_provenance.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        rep = mod.verify(self.final)
        self.ok("embedded", rep["ok"], f"final file carries digitalSourceType {rep['xmp_digital_source_type']}" if rep["ok"] else "; ".join(rep["problems"]),
                "Run embed_provenance.py embed on the final master as the last step; a later remux drops the XMP box")
        if rep["ok"] and ep.get("digital_source_type"):
            self.ok("type_matches", ep["digital_source_type"] == rep["xmp_digital_source_type"], "manifest digital_source_type matches the file", "Fix the manifest or re-embed")
        self.add("mdta", "PASS" if rep.get("mdta_tag") else "WARN", f"mdta tag {rep.get('mdta_tag')!r} (second, simpler copy of the mark)")
        try:
            raw_mode = hs("publish_gate.hidden_markers.c2pa.signing_mode")
        except KeyError:
            raw_mode = _MISSING
        force_c2pa = bool(self.require_trusted_c2pa or (raw_mode is not _MISSING and raw_mode != "local_dev_ca"))
        if force_c2pa:
            self._check_trusted_c2pa(methods)
            if a.get("ai_presenter") is True:
                self.hidden_markers(a)
        elif a.get("ai_presenter") is True:
            self.hidden_markers(a)
        elif "c2pa" in methods:
            self._check_trusted_c2pa(methods)
        self.add("survival", "NOTE", "How much of the embedded mark survives YouTube's re-encode is unknown; the gate only proves it on the file we deliver")

    def _check_trusted_c2pa(self, methods: list[str]) -> None:
        strict = self.require_trusted_c2pa
        try:
            raw_mode = hs("publish_gate.hidden_markers.c2pa.signing_mode")
        except KeyError:
            raw_mode = _MISSING
        if raw_mode is not _MISSING:
            import owner_gate_harness as ogh
            try:
                mode = ogh.parse_signing_mode(raw_mode)
            except ValueError as exc:
                self.add("c2pa_signing_mode", "FAIL", str(exc), "Set c2pa.signing_mode to 'local_dev_ca' or 'public_trust_cert'")
                return
            if mode == "public_trust_cert":
                strict = True
                cert_res = ogh.resolve_c2pa_signing_config(house_path=house_standards.PATH, signing_mode_override=mode)
                if not cert_res["ok"]:
                    self.add("c2pa_signing_mode", "FAIL", "; ".join(cert_res["errors"]), "Configure an external non-symlink 0o600/0o400 PEM cert chain outside the repo and replace accepted_validation_failure with a non-empty non-waiver string (e.g. 'none (public CA enrolled)')")
                    return
        if strict:
            try:
                acc = hs("publish_gate.hidden_markers.c2pa.accepted_validation_failure")
            except KeyError:
                self.add("c2pa_schema", "FAIL", "publish_gate.hidden_markers.c2pa.accepted_validation_failure key missing", "Restore house-standards.json schema")
                acc = None
            waiver_tokens = ("untrusted", "local test ca", "self-signed", "expired", "revoked", "todo")
            if acc is not None and (not isinstance(acc, str) or not acc.strip()):
                self.add("c2pa_schema", "FAIL", "publish_gate.hidden_markers.c2pa.accepted_validation_failure must be a non-empty string", "Restore house-standards.json schema")
            elif isinstance(acc, str) and any(tok in acc.lower() for tok in waiver_tokens):
                self.add("c2pa_accepted_override", "FAIL", f"--require-trusted-c2pa forbids validation waiver ({acc})", "Install a publicly trusted C2PA signing certificate and replace accepted_validation_failure with a non-empty non-waiver string (e.g. 'none (public CA enrolled)')")
        elif "c2pa" not in methods:
            return
        if not (self.final and self.final.is_file()):
            self.add("c2pa", "FAIL" if strict else "WARN", "final file missing, cannot verify C2PA credentials", "Pass --final")
            return
        tool = shutil.which("c2patool")
        if not tool:
            self.add("c2pa", "FAIL" if strict else "WARN", "C2PA content credentials cannot be verified: c2patool is not installed", "Install c2patool and sign the final with a publicly trusted C2PA cert")
            return
        try:
            done = subprocess.run([tool, str(self.final)], capture_output=True, text=True, timeout=60)
        except subprocess.TimeoutExpired:
            self.add("c2pa", "FAIL", "c2patool timed out after 60s", "Check the final file and c2patool")
            return
        out = (done.stdout or "").strip()
        if done.returncode != 0:
            self.add("c2pa", "FAIL", f"c2patool exit {done.returncode}", "Re-sign the final with the C2PA tool as the last step")
            return
        if not strict:
            self.add("c2pa", "PASS", f"c2patool exit {done.returncode}", "")
            return
        try:
            doc = json.loads(out)
        except ValueError:
            self.add("c2pa", "FAIL", "c2patool returned empty or non-JSON output under --require-trusted-c2pa", "Sign with a publicly trusted C2PA certificate")
            return
        active_id = doc.get("active_manifest") if isinstance(doc, dict) else None
        manifests = doc.get("manifests") if isinstance(doc, dict) else None
        if not isinstance(active_id, str) or not active_id.strip() or not isinstance(manifests, dict) or active_id not in manifests:
            self.add("c2pa", "FAIL", "c2patool JSON missing valid active_manifest in manifests", "Sign the final with a publicly trusted C2PA cert")
            return
        vr = doc.get("validation_results")
        if not isinstance(vr, dict):
            self.add("c2pa", "FAIL", "c2patool JSON missing object validation_results", "Upgrade c2patool or re-sign with a trusted C2PA cert")
            return
        am = vr.get("activeManifest")
        if not isinstance(am, dict) or not isinstance(am.get("failure"), list):
            self.add("c2pa", "FAIL", "c2patool JSON missing validation_results.activeManifest.failure list", "Re-sign with a publicly trusted C2PA cert")
            return
        failures = list(am["failure"])
        deltas = vr.get("ingredientDeltas")
        if deltas is not None and not isinstance(deltas, list):
            self.add("c2pa", "FAIL", "c2patool validation_results.ingredientDeltas must be a list", "Verify c2patool output format")
            return
        for delta in deltas or []:
            if not isinstance(delta, dict) or (delta.get("failure") is not None and not isinstance(delta.get("failure"), list)):
                self.add("c2pa", "FAIL", "c2patool ingredientDeltas entry malformed", "Verify c2patool output format")
                return
            failures.extend(delta.get("failure") or [])
        val_status = doc.get("validation_status")
        pass_suffixes = (".validated", ".match", ".trusted", ".present", ".verified", ".insidevalidity", ".notrevoked")
        bad_tokens = ("untrusted", "invalid", "mismatch", "failed", "error", "expired", "revoked")

        def _status_ok(entry: Any) -> bool:
            if not isinstance(entry, dict):
                return False
            code = str(entry.get("code") or "").strip().lower()
            if not code.endswith(pass_suffixes):
                return False
            scrubbed = code.removesuffix(".notrevoked")
            return not any(tok in scrubbed for tok in bad_tokens)

        if failures:
            self.add("c2pa", "FAIL", f"c2patool validation failures: {failures}", "Sign with a publicly trusted C2PA certificate")
        elif val_status is not None and not isinstance(val_status, list):
            self.add("c2pa", "FAIL", "c2patool validation_status must be a list", "Verify c2patool output format")
        elif isinstance(val_status, list) and any(not _status_ok(v) for v in val_status):
            self.add("c2pa", "FAIL", f"c2patool validation_status contains non-passing entry: {val_status}", "Sign with a publicly trusted C2PA certificate")
        else:
            self.add("c2pa", "PASS", "c2patool verified trusted C2PA manifest", "")

    def hidden_markers(self, a: dict) -> None:
        """Informational only (owner decision 2026-12-15 09:52, pt167u): read back the optional provenance stamp
        (hidden_markers.py stamp) and record it as a NOTE. It never fails or warns; a missing tool is a NOTE too."""
        py = os.environ.get("PROV_PYTHON") or sys.executable
        cmd = [py, str(HERE / "hidden_markers.py"), "report", "--video", str(self.final), "--json"]
        try:
            rep = json.loads(subprocess.run(cmd, capture_output=True, text=True, timeout=60).stdout)
        except (OSError, ValueError, subprocess.TimeoutExpired):
            rep = None
        if not isinstance(rep, dict):
            self.add("provenance_stamp", "NOTE", "provenance stamp not read (provenance venv not available); informational only")
            return
        keep = {k: v for k, v in rep.items() if k != "video"}
        self.add("provenance_stamp", "NOTE", "provenance stamp (informational, never blocks): " + json.dumps(keep, ensure_ascii=False)[:300])

    def ai_hygiene(self) -> None:
        a = self.m.get("ai", {})
        if self.uses_ai():
            self.ok("no_onscreen", a.get("on_screen_ai_text") is False, "no AI disclosure text on screen (owner rule, attested)", "Owner rule: disclosure is invisible; remove on-screen AI text")
            self.ok("no_spoken", a.get("spoken_ai_disclosure") is False, "no spoken AI disclosure (owner rule, attested)", "Owner rule: nothing spoken")
        phrases = [p.lower() for p in hs("publish_gate.ai_disclosure.forbidden_phrases")]
        meta_texts = self.metadata_texts()
        hits = sorted({p for t in meta_texts for p in phrases if p in t.lower()})
        if self._meta_error:
            self.add("no_text_disclosure", "FAIL", self._meta_error, "Fix metadata_file JSON before checking AI wording")
            self.add("no_banned_models", "FAIL", self._meta_error, "Fix metadata_file JSON before checking commercial model denylist")
            return
        self.ok("no_text_disclosure", not hits, "title, description, pinned comment and captions carry no AI disclosure wording" if not hits else f"AI disclosure wording in the metadata: {hits}", "Owner rule: nothing in title or description; remove the wording")
        try:
            vl_mod = self._load_validate_licences()
        except RuntimeError as exc:
            self.add("no_banned_models", "FAIL", str(exc), "Restore shared/scripts/validate_licences.py")
            return
        banned_hits: list[str] = []

        def _scan_strings(node: object, label: str) -> None:
            if isinstance(node, str):
                if node.strip():
                    banned_hits.extend(vl_mod.check_banned_token(node, label=label))
            elif isinstance(node, dict):
                for k, v in node.items():
                    if isinstance(k, str) and k.strip():
                        banned_hits.extend(vl_mod.check_banned_token(k, label=f"{label}.key"))
                    _scan_strings(v, f"{label}.{k}")
            elif isinstance(node, list):
                for idx, item in enumerate(node):
                    _scan_strings(item, f"{label}[{idx}]")

        _scan_strings(self._meta_raw, "metadata")
        if isinstance(a, dict):
            _scan_strings(a, "ai")
        banned_unique = list(dict.fromkeys(banned_hits))
        self.ok(
            "no_banned_models",
            not banned_unique,
            "metadata and AI manifest carry zero banned non-commercial model names" if not banned_unique else "; ".join(banned_unique),
            "Remove banned non-commercial/copyleft model dependencies and re-render with commercial-safe models",
        )

    def dubbing(self) -> None:
        d = self.m.get("dubbing", {})
        ad = d.get("auto_dub", {})
        st = ad.get("state") if isinstance(ad, dict) else None
        allowed = hs("publish_gate.auto_dub_states_allowed")
        ov = ad.get("owner_override", {}) if isinstance(ad, dict) else {}
        ad_on = self.date(ad.get("read_on")) if isinstance(ad, dict) else None
        ov_on = self.date(ov.get("decided_on")) if isinstance(ov, dict) else None
        self.ok("recorded", isinstance(ad, dict) and bool(ad_on) and ad_on <= self.today and isinstance(ad.get("read_from"), str) and bool(ad["read_from"].strip()), f"channel auto-dub setting recorded: {st!r} read on {ad.get('read_on') if isinstance(ad, dict) else None}", "Read Studio Settings > Channel > Dubbing and record state, read_on (<= today), read_from")
        if st in allowed:
            self.add("policy", "PASS", f"auto-dub is {st} (policy {hs('publish_gate.auto_dub_policy')}: our own reviewed dub track, not auto-dub)")
        elif st == "on" and isinstance(ov, dict) and ov.get("decided_by") == "owner" and bool(ov_on) and ov_on <= self.today:
            self.add("policy", "PASS", "auto-dub is ON by the owner's recorded decision (owner_override decided_by owner, decided_on)")
            self.add("policy_note", "NOTE", "auto-dub is ON: YouTube dubs cannot be edited and may mistranslate dialect slang")
        else:
            self.add("policy", "FAIL", f"auto-dub state {st!r} is not allowed", "Turn auto-dub off or set Publish manually (review first) in Studio, then record it; the owner changes the setting")
        langs = d.get("languages", [])
        dubs = {x.get("language"): x for x in d.get("own_dubs", []) if isinstance(x, dict)}
        if not langs:
            self.add("tracks", "PASS", "no dub language shipped")
        dur = self.duration()
        for lg in langs:
            x = dubs.get(lg)
            if not self.ok(f"{lg}_entry", x is not None, f"own dub entry for {lg}", f"Add an own_dubs entry for {lg}"):
                continue
            if x.get("voice_source") != "human":
                self.ok(f"{lg}_ai_flag", self.m.get("ai", {}).get("ai_dub") is True, f"{lg} dub is not a human recording, so ai.ai_dub must be true", "Set ai.ai_dub true; the embedded mark is then required")
            rv = x.get("reviewed")
            rv_on = self.date(rv.get("on")) if isinstance(rv, dict) else None
            self.ok(
                f"{lg}_reviewed",
                isinstance(rv, dict) and isinstance(rv.get("by"), str) and bool(rv["by"].strip()) and bool(rv_on) and rv_on <= self.today and isinstance(rv.get("method"), str) and bool(rv["method"].strip()),
                f"{lg} dub reviewed by {rv.get('by') if isinstance(rv, dict) else None} on {rv.get('on') if isinstance(rv, dict) else None}",
                "Listen to the full dub and record reviewed {by, on (<= today), method}",
            )
            raw_t, raw_de = x.get("translated_title"), x.get("translated_description")
            t = raw_t.strip() if isinstance(raw_t, str) else ""
            de = raw_de if isinstance(raw_de, str) else ""
            self.ok(f"{lg}_meta", 0 < len(t) <= 100 and bool(de.strip()), f"{lg} translated title ({len(t)} chars) and description present", "Add translated_title (100 characters or less) and translated_description")
            if lg == "en":
                self.add(f"{lg}_script", "WARN" if AR.search(t + de) else "PASS", "English title and description contain no Arabic letters" if not AR.search(t + de) else "English metadata contains Arabic letters")
            self.ok(f"{lg}_method", x.get("upload_method") in ("extra_audio_track", "separate_video"), f"upload method {x.get('upload_method')!r}", "Use extra_audio_track or separate_video")
            if x.get("upload_method") == "extra_audio_track":
                self.add(f"{lg}_access", "PASS" if x.get("multi_audio_access") is True else "WARN", f"multi-language audio access: {x.get('multi_audio_access')!r} (YouTube offers it to creators with Advanced features)")
            self.ok(f"{lg}_autodub_gone", x.get("auto_dub_exists") is False or x.get("auto_dub_deleted") is True, "no auto dub in that language (or it was deleted first, as YouTube requires)", "Delete the auto dub of that language in Studio before uploading ours")
            af = x.get("audio_file")
            if self.strict():
                af_fp, af_err = self._safe_root_path(af) if isinstance(af, str) and af.strip() else (None, "missing")
                if self.ok(f"{lg}_file", (af_err is None) and bool(af_fp and af_fp.is_file()), f"{lg} dub audio file exists" if af_err is None or af_err == "missing" else f"{lg} unsafe audio_file path: {af_err}", "Point audio_file at the reviewed dub inside the episode root without symlinks"):
                    pr = self.probe(af_fp)
                    tol = float(hs("publish_gate.dub_duration_tolerance_s"))
                    if dur and "error" not in pr:
                        self.add(f"{lg}_len", "PASS" if abs(pr["duration"] - dur) <= tol else "WARN", f"{lg} dub is {pr['duration']:.1f} s against the video's {dur:.1f} s (tolerance {tol:g} s, provisional)")

    def _measure_final_loudness(self, p: Path) -> dict:
        try:
            proc = subprocess.run(
                [
                    "ffmpeg",
                    "-nostdin",
                    "-hide_banner",
                    "-nostats",
                    "-i",
                    str(p),
                    "-map",
                    "0:a:0",
                    "-af",
                    "ebur128=peak=true",
                    "-f",
                    "null",
                    "-",
                ],
                capture_output=True,
                text=True,
                timeout=60,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            return {"error": f"ebur128 measurement failed: {exc}"}
        if proc.returncode != 0:
            return {"error": (proc.stderr or "ffmpeg ebur128 failed").strip()[:200]}
        summary_idx = proc.stderr.rfind("Summary:")
        if summary_idx == -1:
            return {"error": "ffmpeg ebur128 output missing Summary block"}
        tail = proc.stderr[summary_idx:]
        if re.search(r"(?im)^\s*(?:I:|Peak:)\s*-?inf\b", tail):
            return {"error": "audio stream is silent (-inf LUFS/dBFS)"}
        i_matches = re.findall(r"(?m)^\s*I:\s*([+-]?\d+(?:\.\d+)?)\s*LUFS\b", tail)
        tp_matches = re.findall(r"(?m)^\s*Peak:\s*([+-]?\d+(?:\.\d+)?)\s*dBFS\b", tail)
        if not i_matches or not tp_matches:
            return {"error": "could not parse integrated LUFS and true peak from ffmpeg ebur128 summary"}
        integrated = float(i_matches[-1])
        true_peak = float(tp_matches[-1])
        if not (math.isfinite(integrated) and math.isfinite(true_peak)):
            return {"error": f"non-finite ebur128 metrics: I={integrated!r} TP={true_peak!r}"}
        return {"integrated_lufs": integrated, "true_peak_dbtp": true_peak}

    def final_format(self) -> None:
        if not self.ok("file", bool(self.final and self.final.is_file()), f"final file {self.final}", "Pass --final or set final_file"):
            return
        taint = Path(f"{self.final}.preflight_skipped.json")
        self.ok("preflight_taint", not taint.is_file(), f"no preflight-skip taint marker ({taint.name})", "Re-run full preflight and render vN+1 without SKIP_PREFLIGHT")
        pr = self.final_probe()
        if not self.ok("probe", "error" not in pr and pr.get("has_video"), "final file probes as a video", f"ffprobe: {pr.get('error')}"):
            return
        self.ok("audio", pr["has_audio"], "final file has an audio stream", "Mux the audio")
        brand, fmt, dur = self.m.get("brand"), self.m.get("format"), pr["duration"]
        w, h = pr["width"], pr["height"]
        if fmt == "short":
            sw, sh = int(hs("delivery.short_width")), int(hs("delivery.short_height"))
            self.ok("size", (w, h) == (sw, sh), f"size {w}x{h}, Short delivery size is {sw}x{sh}", "Re-render at the house Short size")
            cap = float(hs("delivery.short_max_s")) if brand == "retro" else float(hs("publish_gate.shorts_platform_max_s"))
            self.ok("length", 0 < dur <= cap + 0.05, f"{brand} Short is {dur:.1f} s (max {cap:g} s: " + ("house key delivery.short_max_s" if brand == "retro" else "YouTube Shorts limit, publish_gate.shorts_platform_max_s") + ")", "Cut the video")
            if dur > float(hs("publish_gate.claim_block_over_s")):
                self.add("claim_rule", "NOTE", f"over {hs('publish_gate.claim_block_over_s')} s: an active copyright claim blocks this Short on YouTube; the private check is mandatory")
        elif fmt == "long":
            self.ok("size", w > h and h >= 1080, f"size {w}x{h}, long-form is landscape at 1080p or more", "Re-render 16:9")
        raw_vl = self.m.get("verify_loudness")
        if raw_vl is not None and not isinstance(raw_vl, bool):
            self.add(
                "verify_loudness_type",
                "FAIL",
                f"verify_loudness must be a boolean, got {type(raw_vl).__name__}",
                "Set verify_loudness to true or false (or omit it)",
            )
        if self.check_loudness or raw_vl is True:
            target_lufs = float(hs("loudness.integrated_lufs"))
            tol_lu = float(hs("qa_thresholds.loudness_tol_lu"))
            tp_max = float(hs("loudness.true_peak_max_dbtp"))
            lm = self._measure_final_loudness(self.final) if pr.get("has_audio") else {"error": "final file has no audio stream"}
            if "error" in lm:
                self.add("loudness", "FAIL", lm["error"], "Run skills/loudness-mastering/scripts/master_linear.sh before publish_gate")
                self.add("true_peak", "FAIL", lm["error"], "Run skills/loudness-mastering/scripts/master_linear.sh before publish_gate")
            else:
                self._loudness = {
                    "integrated_lufs": lm["integrated_lufs"],
                    "true_peak_dbtp": lm["true_peak_dbtp"],
                    "target_lufs": target_lufs,
                    "loudness_tol_lu": tol_lu,
                    "true_peak_max_dbtp": tp_max,
                }
                self.ok(
                    "loudness",
                    abs(lm["integrated_lufs"] - target_lufs) <= tol_lu,
                    f"integrated loudness {lm['integrated_lufs']:.2f} LUFS (target {target_lufs:.1f} +/- {tol_lu:.1f} LU)",
                    "Re-master with skills/loudness-mastering/scripts/master_linear.sh to hit house loudness.integrated_lufs",
                )
                self.ok(
                    "true_peak",
                    lm["true_peak_dbtp"] <= tp_max,
                    f"true peak {lm['true_peak_dbtp']:.2f} dBTP (ceiling {tp_max:.1f} dBTP)",
                    "Re-master with skills/loudness-mastering/scripts/master_linear.sh so true peak stays <= loudness.true_peak_max_dbtp",
                )
        raw_vpe = self.m.get("verify_postmux_echo")
        if raw_vpe is not None and not isinstance(raw_vpe, bool):
            self.add(
                "verify_postmux_echo_type",
                "FAIL",
                f"verify_postmux_echo must be a boolean, got {type(raw_vpe).__name__}",
                "Set verify_postmux_echo to true or false (or omit it)",
            )
        has_echo_payload = ("postmux_echo_telemetry" in self.m) or ("postmux_echo_telemetry_file" in self.m)
        if self.check_postmux_echo or raw_vpe is True or has_echo_payload:
            import postmux_echo_gate as _peg

            telem_obj = self.m.get("postmux_echo_telemetry")
            unsafe_telem_err: str | None = None
            if telem_obj is None and "postmux_echo_telemetry_file" in self.m:
                raw_tf = self.m.get("postmux_echo_telemetry_file")
                if not isinstance(raw_tf, str) or not raw_tf.strip():
                    unsafe_telem_err = "postmux_echo_telemetry_file must be a non-empty string path"
                else:
                    tf_p, tf_err = self._safe_root_path(raw_tf)
                    if tf_err is not None:
                        unsafe_telem_err = f"unsafe postmux_echo_telemetry_file path: {tf_err}"
                    elif tf_p is None or not tf_p.is_file():
                        unsafe_telem_err = f"missing postmux_echo_telemetry_file: {raw_tf!r}"
                    else:
                        try:
                            loaded_telem = json.loads(tf_p.read_text(encoding="utf-8"))
                            if isinstance(loaded_telem, dict):
                                telem_obj = loaded_telem
                            else:
                                unsafe_telem_err = "postmux_echo_telemetry_file JSON root must be an object"
                        except (OSError, ValueError) as exc:
                            unsafe_telem_err = f"unreadable postmux_echo_telemetry_file: {exc}"
            raw_no_wpe = self.m.get("allow_no_wpe_flag", False)
            raw_exempt = self.m.get("explicit_echo_exempt_reason", "")
            if unsafe_telem_err is not None:
                self._postmux_echo = {"ok": False, "errors": [unsafe_telem_err]}
                self.add(
                    "postmux_echo",
                    "FAIL",
                    unsafe_telem_err,
                    "Point postmux_echo_telemetry_file at a regular JSON file inside the episode root without symlinks",
                )
            elif not isinstance(raw_no_wpe, bool) or not isinstance(raw_exempt, str):
                self.add(
                    "postmux_echo",
                    "FAIL",
                    "invalid allow_no_wpe_flag or explicit_echo_exempt_reason type in manifest",
                    "Use boolean allow_no_wpe_flag and string explicit_echo_exempt_reason",
                )
            else:
                verdict = _peg.evaluate_postmux_echo_telemetry(
                    telem_obj if isinstance(telem_obj, dict) else None,
                    allow_no_wpe_flag=raw_no_wpe,
                    explicit_non_echo_reason=raw_exempt,
                )
                self._postmux_echo = verdict
                self.ok(
                    "postmux_echo",
                    bool(verdict.get("ok")),
                    "post-mux echo/reverb-tail telemetry passed"
                    if verdict.get("ok")
                    else f"post-mux echo gate failed: {', '.join(verdict.get('errors', []))}",
                    "Re-run presenter dereverb and verify with shared/scripts/postmux_echo_gate.py",
                )
        sha = self.m.get("final_sha256")
        actual = self.sha(self.final)
        if sha:
            self.ok("sha", isinstance(sha, str) and hmac.compare_digest(sha.strip().lower(), actual.lower()), "final sha256 matches the manifest", "The file changed after the manifest was written; re-run the gate and update final_sha256")
        else:
            self.add("sha", "NOTE", f"final sha256 {actual} (put it in final_sha256 to pin this exact file)")

    def final_flash(self) -> None:
        if not (self.final and self.final.is_file()):
            self.add("screen", "FAIL", "final file missing, flash screen not run", "Pass --final")
            return
        spec = importlib.util.spec_from_file_location("flash_screen", HERE / "flash_screen.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        try:
            rep = mod.screen(str(self.final))
        except Exception as e:  # noqa: BLE001
            self.add("screen", "FAIL", f"flash screen could not run: {e}", "Check ffmpeg and the file")
            return
        self.out_dir.mkdir(parents=True, exist_ok=True)
        (self.out_dir / "flash_report.json").write_text(json.dumps(rep, indent=1), encoding="utf-8")
        w = self.m.get("flash_waiver") or {}
        w_on = self.date(w.get("decided_on")) if isinstance(w, dict) else None
        w_reason = w.get("reason") if isinstance(w, dict) else None
        waived = (
            isinstance(w, dict)
            and w.get("decided_by") == "owner"
            and bool(w_on)
            and w_on <= self.today
            and isinstance(w_reason, str)
            and len(w_reason.strip()) >= 20
        )
        msg = (f"whole-video flash screen over {rep['seconds']} s: worst {rep['stats']['worst_flashes_per_s']} flashes/s, whole-frame {rep['stats']['global_flashes_per_s']}/s"
               + ("" if rep["ok"] else f"; worst {rep['window_s']} s window starts at {rep['worst_window_starts_s']} s; " + "; ".join(rep["problems"])))
        if not rep["ok"] and waived:
            self.add("screen", "WARN", msg + f"; owner waiver of {w['decided_on']}: {w['reason']}")
            return
        self.ok("screen", rep["ok"], msg, "Soften the shake, glitch or strobe in that window and re-render. The screen is per-pixel and not calibrated against PEAT: if you judge it a false positive, the owner records flash_waiver {decided_by, decided_on, reason}")

    def final_sidecars(self) -> None:
        cap = self.m.get("captions", {})
        side = {self._lang_subtag(s.get("lang")): s for s in cap.get("sidecars", []) if isinstance(s, dict)}
        self.ok("burned_flag", isinstance(cap.get("burned_in"), bool), f"captions.burned_in is {cap.get('burned_in')!r}", "Record whether captions are burned in")
        dur = self.duration()
        fps = self.final_probe().get("fps") or float(hs("delivery.short_fps"))
        req_langs = self.required_sidecar_langs()
        if self._meta_error:
            self.add("metadata_error", "FAIL", self._meta_error, "Fix metadata_file JSON so language detection cannot fail open")
        for lg in req_langs:
            s = side.get(lg)
            if not self.ok(f"{lg}_listed", s is not None, f"{lg} sidecar listed", f"Export the {lg} SRT with scripts/export_sidecar_srt.py and list it in captions.sidecars"):
                continue
            fp = self.path(s.get("file", ""))
            if not self.ok(f"{lg}_file", fp.is_file(), f"{lg} sidecar {s.get('file')} exists", "Export it"):
                continue
            raw = fp.read_bytes()
            try:
                text = raw.decode("utf-8")
            except UnicodeDecodeError:
                self.add(f"{lg}_utf8", "FAIL", f"{lg} sidecar is not UTF-8", "Save as UTF-8 without BOM")
                continue
            try:
                cues = srtlib.parse_srt(text)
            except ValueError as e:
                self.add(f"{lg}_parse", "FAIL", f"{lg} sidecar does not parse: {e}", "Re-export it")
                continue
            probs = srtlib.cue_problems(cues, dur, fps)
            self.ok(f"{lg}_cues", not probs, f"{lg} sidecar: {len(cues)} cues follow the house cue rules" if not probs else f"{lg} sidecar: {len(probs)} cue problems, first: {probs[0]}", "Re-export with export_sidecar_srt.py or fix the named cue")
            letters = [c for c in srtlib.strip_marks(text) if c.isalpha() and not c.isdigit()]
            share = (sum(1 for c in letters if srtlib.AR.match(c)) / len(letters)) if letters else 0
            self.ok(f"{lg}_script", share >= 0.5 if lg == "ar" else share <= 0.1, f"{lg} sidecar is {100 * share:.0f} percent Arabic letters", "The file holds the wrong language")
            if shutil.which("ffmpeg"):
                try:
                    done = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-f", "srt", "-i", str(fp), "-f", "srt", "-"], capture_output=True, text=True, timeout=30)
                    self.ok(f"{lg}_ffmpeg", done.returncode == 0 and not done.stderr.strip(), f"ffmpeg parses the {lg} sidecar", "Fix the SRT syntax")
                except subprocess.TimeoutExpired:
                    self.add(f"{lg}_ffmpeg", "FAIL", f"ffmpeg SRT probe timed out for {lg} sidecar", "Fix the SRT file")
        bl = self._lang_subtag(cap.get("burned_in_language"))
        if cap.get("burned_in") is True and bl in side:
            self.ok("no_double_text", side[bl].get("default_on") is False, f"the burned-in language ({bl}) sidecar is not default-on (no double text)", "Set that sidecar's default_on to false in Studio")

    def metadata_group(self) -> None:
        rel = self.m.get("metadata_file")
        if not self.ok("file", bool(rel) and self.path(rel).is_file(), f"metadata file {rel}", "Create data/publish_metadata.json"):
            return
        self.metadata()
        if self._meta_error:
            self.ok("preflight", False, self._meta_error, "Fix metadata_file JSON (must be a valid JSON object)")
            return
        spec = importlib.util.spec_from_file_location("publish_metadata_check", REPO / "skills/publish-metadata-preflight/scripts/publish_metadata_check.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        cap = self.m.get("captions") if isinstance(self.m.get("captions"), dict) else {}
        rtl = (
            self.m.get("brand") == "retro"
            or (cap.get("burned_in") is True and self._lang_subtag(cap.get("burned_in_language")) == "ar")
            or any(AR.search(t) for t in self.metadata_copy_texts())
        )
        bad, checks = mod.check_metadata(self._meta_raw, rtl=rtl)
        fails = [c["message"] for c in checks if c["status"] == "FAIL"]
        self.ok("preflight", bad == 0, f"publish-metadata-preflight: {len(checks)} checks pass" if bad == 0 else f"publish-metadata-preflight failed: {fails[:3]}", "Fix the metadata lines named")

    def delivery(self) -> None:
        dl = self.m.get("delivery", {})
        self.ok("target", dl.get("target") == "drive-job-folder", f"delivery target {dl.get('target')!r}", "Delivery goes into the presenter's shared Drive job folder")
        ren = dl.get("done_prefix_rename", {})
        status = ren.get("status", "not_renamed")
        yes = ren.get("owner_yes")
        yes_on = self.date(yes.get("on")) if isinstance(yes, dict) else None
        yes_ok = (
            isinstance(yes, dict)
            and isinstance(yes.get("by"), str)
            and yes.get("by") == "owner"
            and bool(yes_on)
            and yes_on <= self.today
            and isinstance(yes.get("text"), str)
            and bool(yes.get("text").strip())
        )
        ren_on = self.date(ren.get("renamed_on"))
        directive_ok = ren.get("standing_directive") == "owner-directive-2" and bool(ren_on) and ren_on <= self.today
        self.ok("rename_needs_yes", status == "not_renamed" or (status == "renamed" and (yes_ok or directive_ok)),
                f"Drive rename status {status!r}",
                "For status='renamed', record explicit owner_yes (by='owner', on, non-empty text) or standing_directive='owner-directive-2' with renamed_on (YYYY-MM-DD <= today).")
        ood = dl.get("owner_ordered_delivery")
        if ood is not None:
            rec = ood.get("record") if isinstance(ood, dict) else None
            items = ood.get("open_items") if isinstance(ood, dict) else None
            self.ok("owner_ordered_record", isinstance(ood, dict) and (isinstance(ood.get('owner_order'), dict) and ood.get('owner_order').get('by') == 'owner' and bool(self.date(ood.get('owner_order').get('on'))) and self.date(ood.get('owner_order').get('on')) <= self.today and isinstance(ood.get('owner_order').get('text'), str) and bool(ood.get('owner_order')['text'].strip())),
                    "owner-ordered delivery records the owner's order (by owner, on, text)",
                    "Record delivery.owner_ordered_delivery.owner_order {by: 'owner', on, text}")
            self.ok("owner_ordered_open_items", isinstance(items, list) and isinstance(rec, str) and bool(rec.strip()) and self.path(rec).is_file(),
                    f"owner-ordered delivery lists open items ({len(items) if isinstance(items, list) else 'missing'}) in a written record {rec!r}",
                    "Write the open-items record (e.g. a licences.md section or annotated gate report) and set owner_ordered_delivery {record: <path>, open_items: [...]} so a '(Done)' rename is not read as all gates passed")
            if isinstance(items, list) and items:
                self.add("owner_ordered_open", "WARN", f"delivered by owner order with {len(items)} open item(s): gates did NOT all pass; see {rec}")
        self.add("next", "NOTE", "When every FAIL is cleared (alongside qa_gate.sh): immediately upload final deliverables and debug trace logs to the Drive job folder and apply the idempotent '(Done) ' prefix (Owner Directive #2, 2026-12-18). YouTube upload, publish, or schedule of any visibility still requires the owner's explicit yes. This gate does neither.")

    def run(self, only: list[str] | None) -> None:
        fns = {"structure": self.structure, "publish.flag": self.publish_flag, "rights.policy": self.rights_policy, "rights.broll": self.rights_broll, "rights.audio": self.rights_audio,
               "rights.private_check": self.rights_private_check, "declarations.kids": self.decl_kids, "declarations.ads": self.decl_ads, "declarations.originality": self.decl_originality,
               "ai.flags": self.ai_flags, "ai.provenance": self.ai_provenance, "ai.hygiene": self.ai_hygiene, "dubbing": self.dubbing, "final.format": self.final_format,
               "final.flash": self.final_flash, "final.sidecars": self.final_sidecars, "metadata": self.metadata_group, "delivery": self.delivery}
        for name, minp in GROUPS:
            if only and not any(name == o or name.startswith(o + ".") for o in only):
                continue
            self.group = name
            if self.p < minp:
                self.add("deferred", "INFO", f"checked from phase {[k for k, v in PHASES.items() if v == minp][0]}")
                continue
            try:
                fns[name]()
            except Exception as e:  # noqa: BLE001  a malformed manifest must fail the gate, not crash it
                self.add("error", "FAIL", f"group {name} could not run on this manifest: {type(e).__name__}: {e}", "Fix the manifest shape (see schemas/publish_manifest.schema.json)")


def render_md(rep: dict) -> str:
    lines = [f"# Publish gate: {rep['video_id']} ({rep['phase']})", "", f"Result: **{rep['verdict']}**  fails {rep['counts']['FAIL']}, warnings {rep['counts']['WARN']}", ""]
    for r in rep["results"]:
        if r["status"] != "INFO":
            lines.append(f"- [{r['status']}] {r['id']}: {r['msg']}" + (f" Fix: {r['hint']}" if r["hint"] else ""))
    return "\n".join(lines) + "\n"


def build_publish_trace_cell(
    manifest: dict,
    rep: dict,
    final: Path | None,
    *,
    root: Path | None = None,
    partition: str = "dev",
):
    """Build an immutable SHA-256 TraceCell manifest from a publish_gate run (Wave OVM #139)."""
    import brand_overlay_paths
    import studio_trace_dataset_and_caption_judge_gate as ovm_gate

    video_id = str(manifest.get("video_id") or "unknown-episode").strip() or "unknown-episode"
    aspect = str(manifest.get("aspect_ratio") or "").strip()
    if aspect not in ovm_gate.VALID_ASPECTS:
        fmt = str(manifest.get("format") or "").strip().lower()
        aspect = "16:9" if (fmt == "long" or "16:9" in fmt or "16x9" in fmt or "landscape" in fmt) else "9:16"
    render_sha = ""
    if final is not None:
        if brand_overlay_paths.has_symlink_component(final):
            raise ValueError(f"refusing_symlink_final_file:{final}")
        if root is not None:
            resolved_root = root.resolve()
            resolved_final = final.resolve()
            if not resolved_final.is_relative_to(resolved_root):
                raise ValueError(f"final_file_outside_root:{final}")
        if final.exists():
            if not final.is_file():
                raise ValueError(f"final_file_not_regular_file:{final}")
            import verify_models as _vm

            render_sha, _ = _vm.sha256_regular_nofollow(final)
        elif isinstance(manifest.get("final_sha256"), str):
            cand_sha = manifest["final_sha256"].strip().lower()
            if cand_sha and not SHA256_HEX_RE.fullmatch(cand_sha):
                raise ValueError(f"invalid_manifest_final_sha256:{cand_sha!r}")
            render_sha = cand_sha
    elif isinstance(manifest.get("final_sha256"), str):
        cand_sha = manifest["final_sha256"].strip().lower()
        if cand_sha and not SHA256_HEX_RE.fullmatch(cand_sha):
            raise ValueError(f"invalid_manifest_final_sha256:{cand_sha!r}")
        render_sha = cand_sha
    if not render_sha:
        raise ValueError("missing_render_sha256_for_trace_cell")
    take_id = f"{rep.get('phase', 'pre-delivery')}:{rep.get('verdict', 'FAIL')}:{rep.get('date', '')}"
    cell_id = f"publish-gate:{video_id}:{rep.get('phase', 'pre-delivery')}"
    return ovm_gate.build_trace_cell(
        cell_id,
        partition,
        [
            {
                "episode_slug": video_id,
                "aspect": aspect,
                "take_id": take_id,
                "render_sha256": render_sha,
            }
        ],
    )


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("manifest", type=Path)
    ap.add_argument("--final", type=Path)
    ap.add_argument("--phase", choices=list(PHASES), default="pre-delivery")
    ap.add_argument("--only")
    ap.add_argument("--plan", type=Path)
    ap.add_argument("--root", type=Path)
    ap.add_argument("--out-dir", type=Path)
    ap.add_argument("--today")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--log", type=Path)
    ap.add_argument("--require-trusted-c2pa", action="store_true", help="Fail closed on missing c2patool, unsigned MP4, or signingCredential.untrusted")
    ap.add_argument("--check-loudness", action="store_true", help="Measure final MP4 integrated LUFS and true peak via ffmpeg ebur128 against house-standards.json")
    ap.add_argument("--check-postmux-echo", action="store_true", help="Enforce post-mux echo/reverb-tail gate via shared/scripts/postmux_echo_gate.py")
    ap.add_argument("--trace-cell-out", type=Path, help="Optional output path for immutable Wave OVM SHA-256 TraceCell JSON manifest")
    ap.add_argument("--trace-partition", choices=["dev", "held_out_final"], default="dev", help="Dataset partition for --trace-cell-out")
    a = ap.parse_args(argv)
    req_trusted = bool(a.require_trusted_c2pa or os.environ.get("CHAOSCUT_REQUIRE_TRUSTED_C2PA", "").strip() == "1")
    try:
        m = json.loads(a.manifest.read_text(encoding="utf-8"))
        if not isinstance(m, dict):
            raise ValueError("manifest must be a JSON object")
        today = dt.date.fromisoformat(a.today) if a.today else dt.date.today()
    except (OSError, ValueError) as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2
    mp = a.manifest.resolve()
    root = (a.root or (mp.parent.parent if mp.parent.name == "data" else mp.parent)).resolve()
    raw_final = m.get("final_file")
    if a.final is None and raw_final is not None:
        if not isinstance(raw_final, str) or not raw_final.strip():
            print(f"ERROR: manifest final_file must be a non-empty string path, got {raw_final!r}", file=sys.stderr)
            return 2
        raw_final = raw_final.strip()
    fin = a.final or (Path(raw_final) if raw_final else None)
    if fin is not None and not fin.is_absolute():
        fin = root / fin
    out = (a.out_dir or (root / "qa" / "publish_gate")).resolve()
    g = Gate(m, root, fin, a.phase, today, out, a.plan, require_trusted_c2pa=req_trusted, check_loudness=bool(a.check_loudness), check_postmux_echo=bool(a.check_postmux_echo))
    g.run([x for x in a.only.split(",") if x] if a.only else None)
    counts = {k: sum(1 for r in g.results if r["status"] == k) for k in ("PASS", "FAIL", "WARN", "NOTE", "INFO")}
    next_act = "FIX_PUBLISH_GATE_FAILS" if counts["FAIL"] else ("DELIVER_THEN_RUN_RETROSPECTIVE" if a.phase == "pre-delivery" else "READY_FOR_OWNER_PUBLISH_YES")
    rep = {"schema": "video-producer/publish-gate-report/v1", "video_id": m.get("video_id"), "phase": a.phase, "date": today.isoformat(), "final": str(fin) if fin else None,
           "counts": counts, "verdict": "FAIL" if counts["FAIL"] else "PASS", "next_action": next_act, "results": g.results}
    if g._loudness is not None:
        rep["loudness"] = g._loudness
    if g._postmux_echo is not None:
        rep["postmux_echo"] = g._postmux_echo
    if a.trace_cell_out:
        if counts["FAIL"] > 0:
            print(
                f"TraceCell export refused (fail-closed): publish_gate verdict is FAIL ({counts['FAIL']} failure(s))",
                file=sys.stderr,
            )
        else:
            import studio_trace_dataset_and_caption_judge_gate as ovm_gate

            try:
                cell = build_publish_trace_cell(m, rep, fin, root=root, partition=a.trace_partition)
                ovm_gate.export_trace_cell_manifest(cell, a.trace_cell_out)
            except (OSError, ValueError) as e:
                print(f"ERROR: cannot export TraceCell manifest: {e}", file=sys.stderr)
                return 2
    try:
        out.mkdir(parents=True, exist_ok=True)
        (out / "publish_gate_report.json").write_text(json.dumps(rep, indent=1, ensure_ascii=False), encoding="utf-8")
        (out / "publish_gate_report.md").write_text(render_md(rep), encoding="utf-8")
    except OSError as e:
        print(f"WARN: cannot write the report: {e}", file=sys.stderr)
    if a.json:
        print(json.dumps(rep, indent=1, ensure_ascii=False))
    else:
        for r in g.results:
            if r["status"] != "INFO":
                print(f"[{r['status']}] {r['id']}: {r['msg']}" + (f"  -> {r['hint']}" if r["hint"] else ""))
        print(f"{rep['verdict']}: {counts['FAIL']} fail, {counts['WARN']} warn, {counts['PASS']} pass ({a.phase})")
    if a.log:
        a.log.parent.mkdir(parents=True, exist_ok=True)
        with open(a.log, "a", encoding="utf-8") as f:
            f.write(f"{today} {m.get('video_id')} {a.phase} {rep['verdict']} fail={counts['FAIL']} warn={counts['WARN']}\n")
    return 1 if counts["FAIL"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
