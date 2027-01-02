"""Verification metadata + A/B replacement policy, shared by check_ab_policy.py, check_updates.py, doctor.py and tests.

Every lock entry (docs/setup/dependencies.json items, docs/setup/models.lock.json models/binaries/fonts, skill-local
skills/*/models.lock.json, and the requirements pin files through scripts/setup/requirements/verification.json) carries:
  verification  "verified" | "unverified"   ("n/a" for env-var names and accounts: no pin)
  verified_at   ISO date (YYYY-MM-DD)
  verified_by   agent or person
  verified_on   device or profile
  evidence      repo path or link of the test / benchmark / A/B record; unverified entries use "pinned-from-<source>-<date>" or "unverified"
  ab_record     optional: id of docs/setup/ab-records/<id>.json (the passing A/B or security exemption that put this pin in place)
  replaces      optional: id of the entry this one supersedes (forces an A/B record)
Policy (docs/setup/DEPENDENCY-POLICY.md): a verified entry's pin may change, or the entry be removed/replaced, only with a passing
A/B record (or a named security exemption, which passes with a warning). New entries need the fields but no A/B.
"""
import datetime as dt
import hashlib
import json
import re
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
AB_DIR = "docs/setup/ab-records"
SIDECAR = "scripts/setup/requirements/verification.json"
NPM_PIN_FILES = (
    "skills/remotion-vertical-short/templates/package.json",
    "shared/templates/automatest-launch-video/mc-launch/package.json",
)
FIELDS = ("verification", "verified_at", "verified_by", "verified_on", "evidence")
UNVERIFIED_EVIDENCE = re.compile(r"^(unverified|pinned-from-.+)$")
REPO_PATH = re.compile(r"^(skills|shared|tests|references|docs|\.github|episodes|cards|scripts)/[^\s;,]+")
METHODS = {"blind_perceptual", "benchmark_regression", "security_exemption", "retirement"}
RESULTS = {"pass", "fail", "exempt"}
ISO = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def parse_date(s):
    try:
        return dt.date.fromisoformat(s)
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------- state loading
class Source:
    """read(path)->str|None and ls()->list[str], from the worktree or a git ref."""

    def __init__(self, ref=None, root=REPO):
        self.ref, self.root = ref, Path(root)

    def read(self, path):
        if self.ref is None:
            p = self.root / path
            return p.read_text(encoding="utf-8") if p.is_file() else None
        r = subprocess.run(["git", "show", f"{self.ref}:{path}"], cwd=self.root, capture_output=True, text=True, timeout=30)
        return r.stdout if r.returncode == 0 else None

    def ls(self):
        if self.ref is None:
            r = subprocess.run(["git", "ls-files", "-co", "--exclude-standard"], cwd=self.root, capture_output=True, text=True, timeout=30)
        else:
            r = subprocess.run(["git", "ls-tree", "-r", "--name-only", self.ref], cwd=self.root, capture_output=True, text=True, timeout=30)
        return r.stdout.split()


def lock_files(src):
    out = ["docs/setup/dependencies.json", "docs/setup/models.lock.json"]
    out += sorted(p for p in src.ls() if re.fullmatch(r"skills/[^/]+/models\.lock\.json", p))
    return out


def _entries_of(doc):
    """Yield entry dicts from a lock document: sections of lists (id) or dicts keyed by name."""
    for section in ("items", "models", "binaries", "fonts"):
        sec = doc.get(section)
        if isinstance(sec, list):
            for e in sec:
                if isinstance(e, dict) and "id" in e:
                    yield e
        elif isinstance(sec, dict):
            for k, e in sec.items():
                if isinstance(e, dict):
                    yield {"id": k, **e} if "id" not in e else e


def pin_sig(entry):
    sig = {}
    for k in ("version", "revision", "commit", "repo"):
        if entry.get(k) not in (None, ""):
            sig[k] = entry[k]
    files = {}
    for f in entry.get("files", []) or []:
        if isinstance(f, dict):
            path = f.get("path") or f.get("file")
            files[path] = {k: v for k, v in (("url", f.get("url")), ("sha256", f.get("sha256"))) if v}
    if files:
        sig["files"] = files
    return sig


def load_state(src):
    """-> (entries {key: {entry, sig, file}}, records {id: dict}, errors [str])"""
    entries, errors = {}, []
    for path in lock_files(src):
        txt = src.read(path)
        if txt is None:
            continue
        try:
            doc = json.loads(txt)
        except ValueError as exc:
            errors.append(f"{path}: invalid JSON ({exc})")
            continue
        for e in _entries_of(doc):
            if e.get("layer") == "env" or e.get("verification") == "n/a":
                continue
            key = f"{path}::{e['id']}"
            entries[key] = {"entry": e, "sig": pin_sig(e), "file": path, "id": e["id"]}
    side = src.read(SIDECAR)
    if side:
        for path, meta in json.loads(side).get("files", {}).items():
            txt = src.read(path) or ""
            pkgs = npm_packages(txt) if path.endswith("package.json") else req_packages(txt)
            entries[f"{SIDECAR}::{path}"] = {"entry": {"id": path, **meta}, "sig": {"packages": pkgs}, "file": SIDECAR, "id": path}
    records = {}
    for p in src.ls():
        if p.startswith(AB_DIR + "/") and p.endswith(".json"):
            try:
                records[Path(p).stem] = json.loads(src.read(p))
            except ValueError:
                errors.append(f"{p}: invalid JSON")
    return entries, records, errors


def req_packages(text):
    pk = {}
    for line in text.splitlines():
        s = line.split("#", 1)[0].strip()
        if not s or s.startswith(("-", "git+")) and "@" not in s:
            continue
        m = re.match(r"^([A-Za-z0-9_.-]+)\s*==\s*(\S+)", s)
        if m:
            pk[m.group(1).lower().replace("_", "-")] = m.group(2)
        elif " @ " in s:
            name, url = s.split(" @ ", 1)
            pk[name.strip().lower()] = url.strip()
    return pk


def _flatten_npm_overrides(obj, prefix="overrides:"):
    out = {}
    if not isinstance(obj, dict):
        return out
    for name, val in sorted(obj.items()):
        key = f"{prefix}{name}"
        if isinstance(val, dict):
            out.update(_flatten_npm_overrides(val, f"{key}>"))
        else:
            out[key] = str(val)
    return out


def npm_packages(text):
    """Extract normalized {package: version} pin map from a package.json document."""
    try:
        doc = json.loads(text)
    except ValueError:
        return {}
    if not isinstance(doc, dict):
        return {}
    pk = {}
    for sec in ("dependencies", "devDependencies"):
        deps = doc.get(sec)
        if isinstance(deps, dict):
            for name, ver in sorted(deps.items()):
                pk[str(name)] = str(ver)
    overrides = doc.get("overrides")
    if isinstance(overrides, dict):
        pk.update(_flatten_npm_overrides(overrides))
    return pk


# ---------------------------------------------------------------- schema checks
def validate_entry(key, e, root=REPO):
    """Problems in the verification fields of one entry (list of str)."""
    bad = []
    for f in FIELDS:
        if not e.get(f):
            bad.append(f"{key}: missing {f}")
    if bad:
        return bad
    if e["verification"] not in ("verified", "unverified"):
        bad.append(f"{key}: verification must be verified|unverified")
    if not parse_date(e["verified_at"]):
        bad.append(f"{key}: verified_at must be an ISO date")
    if e["verification"] == "verified" and UNVERIFIED_EVIDENCE.match(e["evidence"]):
        bad.append(f"{key}: verified entry has no real evidence ('{e['evidence']}'); mark it unverified or add the test/benchmark/A-B record")
    if e["verification"] == "unverified" and not UNVERIFIED_EVIDENCE.match(e["evidence"]):
        bad.append(f"{key}: unverified entry must use evidence 'unverified' or 'pinned-from-<source>-<date>'")
    if e["verification"] == "verified":
        for part in re.split(r";\s*", e["evidence"]):
            m = REPO_PATH.match(part.strip())
            if m:
                path = re.split(r"[#:]", m.group(0))[0].rstrip(").")
                if not (Path(root) / path).exists():
                    bad.append(f"{key}: evidence path not in the repo: {path}")
    return bad


def validate_record(rid, rec):
    bad = []
    if not isinstance(rec, dict):
        return [f"ab-record {rid}: not an object"]
    if rec.get("id") != rid:
        bad.append(f"ab-record {rid}: id must equal the file name")
    for f in ("candidate", "incumbent", "date", "method", "result", "approver"):
        if not rec.get(f):
            bad.append(f"ab-record {rid}: missing {f}")
    if bad:
        return bad
    if rec["method"] not in METHODS:
        bad.append(f"ab-record {rid}: method must be one of {sorted(METHODS)}")
    if rec["result"] not in RESULTS:
        bad.append(f"ab-record {rid}: result must be pass|fail|exempt")
    if not parse_date(rec["date"]):
        bad.append(f"ab-record {rid}: date must be ISO")
    for side in ("candidate", "incumbent"):
        v = rec[side]
        if rec["method"] == "retirement" and side == "candidate" and v in (None, {}):
            continue
        if not isinstance(v, dict) or not v.get("id") or not isinstance(v.get("pin"), dict):
            bad.append(f"ab-record {rid}: {side} needs id and pin {{...}}")
    appr = rec["approver"]
    if rec["method"] == "blind_perceptual":
        if not (isinstance(appr, dict) and appr.get("role") == "owner"):
            bad.append(f"ab-record {rid}: blind perceptual tests are judged by the owner (approver.role = owner)")
        if rec.get("blind") is not True:
            bad.append(f"ab-record {rid}: blind_perceptual needs blind: true")
    if rec["method"] in ("blind_perceptual", "benchmark_regression") and not rec.get("metrics"):
        bad.append(f"ab-record {rid}: metrics required")
    if rec["method"] == "security_exemption":
        if rec["result"] != "exempt":
            bad.append(f"ab-record {rid}: security exemptions use result: exempt")
        if not re.fullmatch(r"CVE-\d{4}-\d{4,}", str(rec.get("cve", ""))):
            bad.append(f"ab-record {rid}: security exemption must name the CVE (CVE-YYYY-NNNN)")
        if not parse_date(rec.get("ab_due")):
            bad.append(f"ab-record {rid}: security exemption needs ab_due (ISO date for the follow-up A/B)")
    elif rec["result"] == "exempt":
        bad.append(f"ab-record {rid}: result exempt is only for security_exemption")
    return bad


def subset(want, have):
    if isinstance(want, dict):
        return isinstance(have, dict) and all(k in have and subset(v, have[k]) for k, v in want.items())
    return want == have


# Exact SHA-256 (base_version, new_version) pairs for audited wording-only
# host-label migrations in docs/setup/dependencies.json where every version
# constraint and token stayed identical. Prevents any generic prose-stripping bypass.
_WORDING_MIGRATION_PAIR_DIGESTS: frozenset[tuple[str, str]] = frozenset({
    ("8a28451fbb58ba7aecefad9eccb06f568fcff972f2d07573eb15ef9cf83384d8", "99aa36666f3c885ad589a249a2774caa90513ceebdbcb9717756f0eb8b2bfb7e"),  # ffmpeg
    ("257b9ae9b0b8f1a6be8586b32e498b9c9c415a1b4184d7c705456458bea667a8", "3c478761c571beac593ca39275eabca432ceafcf2145655d5187e1cfa0a68c70"),  # uv
    ("f813dc66268f99b23668e0cd2d7c4a80dc4e35c605a2a25f367fa9c40baddd53", "aae5a0cd36159939868cc1eef25eda2191c7c4eb005efc66775c0301527af9a0"),  # yt-dlp
    ("af974c3648d805ecaf1f6c85fb2d9598fe17b554c563c86bc9a40b78ddf31b60", "ffa613557e7d5988d553321749ad2ba0cd75d0c51901ddadda435a319f90eec7"),  # rclone
    ("2d8f64ec875349d48414d8d43840034773f2664ccf5899fc48dcebaebbaaf832", "2d86c25a31d094bec13ee725b316adc4c071d6438efc3120fdd40de0998001ce"),  # nodejs
    ("1530b1a7d83f2d6f6fdacc62c8165ede02d7db69be81c32471f2134f5e6c2757", "7473f8fe7d4d920a851a4fc74be6f0ea2b10ba6ad30044749e48cfdd32cd56d6"),  # nvidia-driver
    ("639cdab28819ab2a14031b6667a6fb955cbc5272b11a040b569ffa20e27a1634", "cd591e5b0e2f07a4960893b533829a8c44c9f609ca7154939ed44c2a1aa91916"),  # kdenlive
})


def _version_note_only_change(bv, nv) -> bool:
    """Return True strictly for exact audited wording-only version-note migrations."""
    if not isinstance(bv, str) or not isinstance(nv, str):
        return False
    bh = hashlib.sha256(bv.encode("utf-8")).hexdigest()
    nh = hashlib.sha256(nv.encode("utf-8")).hexdigest()
    return (bh, nh) in _WORDING_MIGRATION_PAIR_DIGESTS


def changed_fields(base_sig, new_sig):
    """Pin fields whose existing (non-empty) base value differs or vanished in new."""
    out = []
    for k, bv in base_sig.items():
        nv = new_sig.get(k)
        if k in ("files", "packages"):
            for fk, fv in bv.items():
                nf = (nv or {}).get(fk)
                if nf is None:
                    out.append(f"{k}[{fk}] removed")
                elif isinstance(fv, dict):
                    for sk, sv in fv.items():
                        if nf.get(sk) not in (None, sv):
                            out.append(f"{k}[{fk}].{sk} changed")
                elif nf != fv:
                    out.append(f"{k}[{fk}] {fv} -> {nf}")
            if k == "packages" and isinstance(nv, dict):
                for fk, nf in sorted(nv.items()):
                    if fk.startswith("overrides:") and fk not in bv:
                        out.append(f"{k}[{fk}] added -> {nf}")
        elif nv != bv:
            if k == "version" and _version_note_only_change(bv, nv):
                continue
            out.append(f"{k} {bv} -> {nv}")
    return out


# ---------------------------------------------------------------- the policy
def evaluate(base, new, records, today=None):
    """base/new: entries dict from load_state; records: id->record (from the new tree). -> (fails [str], warns [str], notes [str])"""
    today = today or dt.date.today()
    fails, warns, notes = [], [], []
    for rid, rec in records.items():
        fails += validate_record(rid, rec)
    new_ids = {v["id"] for v in new.values()}

    def find(key, e, label, base_entry=None, base_sig=None, new_sig=None, need_replaces=None):
        rid = e.get("ab_record")
        if not rid:
            fails.append(f"{key}: {label} needs ab_record (docs/setup/ab-records/<id>.json with a passing A/B, or a security exemption)")
            return
        rec = records.get(rid)
        if rec is None:
            fails.append(f"{key}: ab_record '{rid}' does not exist in {AB_DIR}/")
            return
        if validate_record(rid, rec):
            return
        if rec["result"] == "fail":
            fails.append(f"{key}: ab_record '{rid}' FAILED ({rec['method']}); the incumbent stays")
            return
        if rec["candidate"] and rec["candidate"].get("id") != e["id"] and rec["method"] != "retirement":
            fails.append(f"{key}: ab_record '{rid}' candidate is {rec['candidate'].get('id')}, not {e['id']}")
            return
        if need_replaces and rec["incumbent"].get("id") != need_replaces:
            fails.append(f"{key}: ab_record '{rid}' incumbent is {rec['incumbent'].get('id')}, but the entry replaces {need_replaces}")
            return
        if base_entry is not None:
            if rec["incumbent"].get("id") != e["id"] and not need_replaces:
                fails.append(f"{key}: ab_record '{rid}' incumbent is {rec['incumbent'].get('id')}, not {e['id']}")
                return
            if not subset(rec["incumbent"]["pin"], base_sig):
                fails.append(f"{key}: ab_record '{rid}' incumbent pin {rec['incumbent']['pin']} does not match the merge-base pin {base_sig}")
                return
        if rec["candidate"] and new_sig is not None and not subset(rec["candidate"]["pin"], new_sig):
            fails.append(f"{key}: ab_record '{rid}' candidate pin {rec['candidate']['pin']} does not match the new pin {new_sig}")
            return
        if rid not in e.get("evidence", ""):
            fails.append(f"{key}: evidence must cite the A/B record '{rid}'")
            return
        if rec["result"] == "exempt":
            due = parse_date(rec["ab_due"])
            warns.append(f"{key}: SECURITY exemption '{rid}' ({rec['cve']}); A/B follow-up due {rec['ab_due']}" + (" OVERDUE" if due < today else ""))
        else:
            notes.append(f"{key}: replaced under passing A/B '{rid}' ({rec['method']})")

    for key, n in new.items():
        e = n["entry"]
        b = base.get(key)
        if e.get("replaces"):
            if e["replaces"] not in new_ids and e["replaces"] not in {v["id"] for v in base.values()}:
                fails.append(f"{key}: replaces unknown entry {e['replaces']}")
            find(key, e, f"replacing {e['replaces']}", need_replaces=e["replaces"], new_sig=n["sig"])
            continue
        if b is None:
            continue  # new entry: fields only (validated elsewhere), no A/B
        if b["entry"].get("verification") != "verified":
            continue  # only verified pins are protected
        diff = changed_fields(b["sig"], n["sig"])
        if diff:
            find(key, e, "changed pin (" + "; ".join(diff[:3]) + ")", base_entry=b["entry"], base_sig=b["sig"], new_sig=n["sig"])
    for key, b in base.items():
        if key in new or b["entry"].get("verification") != "verified":
            continue
        cands = [r for r in records.values() if r.get("incumbent", {}).get("id") == b["id"] and r.get("result") in ("pass", "exempt")]
        if not cands:
            fails.append(f"{key}: verified entry removed/replaced without a passing A/B or retirement record naming it as incumbent")
        else:
            notes.append(f"{key}: removal covered by ab_record '{cands[0]['id']}'")
    return fails, warns, notes


def schema_problems(entries, root=REPO):
    bad = []
    for key, n in entries.items():
        bad += validate_entry(key, n["entry"], root)
    root_p = Path(root)
    if (root_p / SIDECAR).is_file():
        for npm_rel in NPM_PIN_FILES:
            if (root_p / npm_rel).is_file() and f"{SIDECAR}::{npm_rel}" not in entries:
                bad.append(f"{SIDECAR}: missing npm pin file entry for {npm_rel}")
    for key, n in entries.items():
        e = n["entry"]
        chk = e.get("check") if isinstance(e, dict) else None
        pin_rel = chk.get("npm_pin_file") if isinstance(chk, dict) else None
        if not pin_rel:
            continue
        side_n = entries.get(f"{SIDECAR}::{pin_rel}")
        if not side_n:
            bad.append(f"{key}: check.npm_pin_file '{pin_rel}' is missing from {SIDECAR}")
            continue
        pkgs = (side_n.get("sig") or {}).get("packages") or {}
        ver_str = str(e.get("version") or "")
        primary = ver_str.split()[0] if ver_str else ""
        if e.get("id") in pkgs and primary and pkgs[e["id"]] != primary:
            bad.append(f"{key}: version '{primary}' drifted from {pin_rel} ({e['id']}=={pkgs[e['id']]})")
        for m in re.finditer(r"([@A-Za-z0-9_./-]+)\s+([0-9]+\.[0-9]+\.[0-9]+[^\s,)]*)", ver_str):
            pkg_name, pkg_ver = m.group(1), m.group(2)
            if pkg_name in pkgs and pkgs[pkg_name] != pkg_ver:
                bad.append(f"{key}: {pkg_name} '{pkg_ver}' drifted from {pin_rel} ({pkgs[pkg_name]})")
    return bad


def unverified(entries):
    return sorted(k for k, n in entries.items() if n["entry"].get("verification") != "verified")
