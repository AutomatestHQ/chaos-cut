#!/usr/bin/env python3
"""check_updates.py: REPORT newer upstream versions/revisions and stale verifications. Never edits a lock, never installs.

Usage:
  python3 scripts/setup/check_updates.py [--stale-days 90] [--md FILE] [--json FILE] [--offline] [--timeout 8] [--only ID,ID] [--strict]
Sources: PyPI (python pins), npm (Remotion package.json pins), crates.io (fframes), Hugging Face (revision of each model repo),
GitHub releases and commits (binaries, chatterbox), Google Fonts (sha256 of the file on main vs the lock).
Status per entry: current | newer | stale | newer+stale | unreachable | not-checkable | unverified.
Offline or a failing source never aborts the run: the entry becomes 'unreachable' and the stale check still runs from the lock dates.
Env (optional, name only): GITHUB_TOKEN raises the GitHub API rate limit.
Exit code is 0 unless --strict (then 1 when anything is newer or stale). A newer version is NOT permission to switch:
replacing a verified pin needs a passing A/B record (docs/setup/DEPENDENCY-POLICY.md)."""
import argparse
import datetime as dt
import hashlib
import json
import os
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _lock  # noqa: E402
import _verify as V  # noqa: E402


class Offline(Exception):
    pass


def make_fetch(timeout=8, offline=False):
    def fetch(url, raw=False):
        if offline:
            raise Offline("offline")
        headers = {"User-Agent": "video-producer-check-updates/1", "Accept": "application/json"}
        if "api.github.com" in url and os.environ.get("GITHUB_TOKEN"):
            headers["Authorization"] = "Bearer " + os.environ["GITHUB_TOKEN"]
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=timeout) as r:
                body = r.read()
        except (urllib.error.URLError, OSError, TimeoutError) as exc:
            raise Offline(str(exc)) from exc
        return body if raw else json.loads(body.decode("utf-8"))
    return fetch


def vkey(s):
    return [int(x) if x.isdigit() else x for x in re.split(r"[.+-]", str(s).lstrip("v"))]


def remotion_hold_violation(pkg: str, version_spec: str) -> str | None:
    """Delegate Remotion <5.0.0 exact-pin enforcement to shared/scripts/validate_licences.py."""
    scripts_dir = str(_lock.REPO / "shared" / "scripts")
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    import validate_licences as _vl  # noqa: E402

    errs = _vl.check_remotion_spec(pkg, version_spec)
    return errs[0] if errs else None


def newer(latest, pinned):
    try:
        return vkey(latest) > vkey(pinned)
    except TypeError:
        return str(latest) != str(pinned)


def gh_repo(url):
    m = re.search(r"github\.com/([^/]+/[^/]+?)(?:\.git)?/(?:releases|raw|blob)|github\.com/([^/]+/[^/]+?)(?:\.git)?(?:$|/)", url or "")
    return (m.group(1) or m.group(2)) if m else None


def check_entry(kind, e, fetch):
    """-> (upstream_pin_or_None, note). Raises Offline when the source is unreachable."""
    if kind == "hf":
        info = fetch(f"https://huggingface.co/api/models/{e['repo']}")
        sha = info.get("sha")
        return (sha if sha != e["revision"] else None), f"HF main is {str(sha)[:12]} (lastModified {info.get('lastModified', '?')[:10]})"
    if kind == "pypi":
        info = fetch(f"https://pypi.org/pypi/{e['pkg']}/json")["info"]["version"]
        return (info if newer(info, e["pinned"]) else None), f"PyPI latest {info}"
    if kind == "npm":
        v = fetch(f"https://registry.npmjs.org/{e['pkg'].replace('/', '%2F')}/latest")["version"]
        return (v if newer(v, e["pinned"]) else None), f"npm latest {v}"
    if kind == "crates":
        v = fetch(f"https://crates.io/api/v1/crates/{e['pkg']}")["crate"]["max_stable_version"]
        return (v if newer(v, e["pinned"]) else None), f"crates.io latest stable {v}"
    if kind == "gh-release":
        rel = fetch(f"https://api.github.com/repos/{e['repo']}/releases/latest")
        tag = rel["tag_name"]
        names = [a.get("name") for a in rel.get("assets") or []] if "assets" in rel else None
        if e.get("asset") and names is not None and e["asset"] not in names:
            # a newer release that does not ship the pinned file is not an update of that file (Real-ESRGAN v0.3.0 has no anime_6B weights)
            return None, f"GitHub latest release {tag} does not ship {e['asset']}; the pinned {e['pinned']} file is the newest copy"
        return (tag if newer(tag, e["pinned"]) else None), f"GitHub latest release {tag}"
    if kind == "gh-commit":
        sha = fetch(f"https://api.github.com/repos/{e['repo']}/commits/HEAD")["sha"]
        return (sha if not sha.startswith(e["pinned"][:7]) else None), f"default branch HEAD {sha[:12]}"
    if kind == "font":
        body = fetch(e["latest_url"], raw=True)
        h = hashlib.sha256(body).hexdigest()
        return (h if h != e["sha256"] else None), f"file on google/fonts main sha256 {h[:12]}"
    raise ValueError(kind)


def build_targets(lock, deps, root=V.REPO):
    """Entries to query: (id, layer, pinned_text, kind, params, verification dict)."""
    t = []

    def ver(e):
        return {k: e.get(k) for k in V.FIELDS}

    for e in lock.get("models", []):
        if e.get("kind") == "hf":
            t.append((e["id"], "model", e["revision"][:12], "hf", {"repo": e["repo"], "revision": e["revision"]}, ver(e)))
        else:
            for f in e.get("files", []):
                repo = gh_repo(f.get("url"))
                if repo:
                    tag = re.search(r"/(?:download|raw)/(v?[0-9][^/]*)/", f["url"])
                    if tag:
                        t.append((e["id"], "model", tag.group(1), "gh-release", {"repo": repo, "pinned": tag.group(1), "asset": f["url"].rsplit("/", 1)[-1]}, ver(e)))
                    break
            else:
                t.append((e["id"], "model", "url", "none", {}, ver(e)))
    for e in lock.get("binaries", []):
        f = e["files"][0]
        tag = re.search(r"/(?:download|raw)/(v?[0-9][^/]*)/", f["url"])
        pinned = tag.group(1) if tag else "v" + e.get("version", "0")
        t.append((e["id"], "binary", pinned, "gh-release", {"repo": gh_repo(f["url"]), "pinned": pinned}, ver(e)))
    gf = re.compile(r"raw\.githubusercontent\.com/google/fonts/([0-9a-f]{40})/(.+)")
    for e in lock.get("fonts", []):
        if not e.get("files"):
            t.append((e["id"], "font", "system", "none", {}, ver(e)))
            continue
        f = e["files"][0]
        m = gf.search(f["url"])
        t.append((e["id"], "font", m.group(1)[:8] if m else "url", "font" if m else "none",
                  {"latest_url": f"https://raw.githubusercontent.com/google/fonts/main/{m.group(2)}", "sha256": f["sha256"]} if m else {}, ver(e)))
    for e in deps["items"]:
        src_repo = gh_repo(e.get("source")) if "github.com" in (e.get("source") or "") else None
        if e["layer"] == "python" and src_repo and re.match(r"^[0-9][0-9.]*$", (e.get("version") or "").split()[0] if e.get("version") else ""):
            # installed from git, not PyPI (earshot: the PyPI name belongs to another project): compare GitHub releases of the source repo
            t.append((e["id"], "python", e["version"].split()[0], "gh-release", {"repo": src_repo, "pinned": e["version"].split()[0]}, ver(e)))
        elif e["layer"] == "python" and re.match(r"^[0-9][0-9.]*$", e.get("version", "").split()[0] if e.get("version") else ""):
            t.append((e["id"], "python", e["version"].split()[0], "pypi", {"pkg": e["id"].split(" ")[0], "pinned": e["version"].split()[0]}, ver(e)))
        elif e["id"] == "fframes":
            t.append((e["id"], "rust", "1.4.4", "crates", {"pkg": "fframes", "pinned": "1.4.4"}, ver(e)))
        elif e["id"] == "chatterbox-tts":
            t.append((e["id"], "python", "ab55923c", "gh-commit", {"repo": "resemble-ai/chatterbox", "pinned": "ab55923c27757c90cfcc407baa57dc25a7d25217"}, ver(e)))
        elif e["id"] == "gitleaks":
            t.append((e["id"], "system", e["version"], "gh-release", {"repo": "gitleaks/gitleaks", "pinned": e["version"]}, ver(e)))
        elif e["id"] == "remotion":
            for pj_rel in ("skills/remotion-vertical-short/templates/package.json", "remotion/package.json", "web/studio-muxer/package.json"):
                pj_path = Path(root) / pj_rel
                if not pj_path.is_file():
                    continue
                pj = json.loads(pj_path.read_text())
                for name, v in {**pj.get("dependencies", {}), **pj.get("devDependencies", {})}.items():
                    t.append((f"npm:{name}", "node", v, "npm", {"pkg": name, "pinned": v}, ver(e)))
    return t


def run(lock, deps, fetch, today=None, stale_days=90, only=None, root=V.REPO):
    today = today or dt.date.today()
    rows = []
    for id_, layer, pinned, kind, params, vf in build_targets(lock, deps, root):
        if only and id_ not in only:
            continue
        status, upstream, note = [], None, ""
        if kind == "none":
            status.append("not-checkable")
            note = "no upstream feed for this source"
        else:
            try:
                upstream, note = check_entry(kind, params, fetch)
                status.append("newer" if upstream else "current")
            except Offline as exc:
                status.append("unreachable")
                note = f"upstream unreachable ({str(exc)[:60]})"
            except (KeyError, ValueError, TypeError, AttributeError) as exc:
                status.append("unreachable")
                note = f"unexpected upstream answer ({type(exc).__name__})"
        if id_.startswith("npm:"):
            pkg_name = id_.split(":", 1)[1]
            hold_err = remotion_hold_violation(pkg_name, pinned)
            if hold_err:
                status.append("HOLD_REMOTION_5_LICENSE_REVIEW")
                note = f"{hold_err}; {note}".strip("; ")
            elif upstream and remotion_hold_violation(pkg_name, upstream):
                status.append("HOLD_REMOTION_5_LICENSE_REVIEW")
                note = f"upstream {upstream} held (<5.0.0); {note}".strip("; ")
        va = V.parse_date(vf.get("verified_at"))
        age = (today - va).days if va else None
        if age is None or age > stale_days:
            status.append("stale")
        if vf.get("verification") != "verified":
            status.append("unverified")
        rows.append({"id": id_, "layer": layer, "pinned": pinned, "upstream": upstream, "status": "+".join(status), "note": note,
                     "verification": vf.get("verification"), "verified_at": vf.get("verified_at"), "age_days": age, "evidence": vf.get("evidence")})
    return rows


def to_markdown(rows, today, stale_days):
    n = lambda s: sum(s in r["status"].split("+") for r in rows)  # noqa: E731
    L = [f"# Dependency update report ({today.isoformat()})", "",
         f"Report only: nothing was changed. Staleness window {stale_days} days. {len(rows)} entries: {n('newer')} newer upstream, {n('stale')} stale, {n('unreachable')} unreachable, {n('unverified')} unverified.", "",
         "A newer version is not permission to switch: replacing a verified pin needs a passing A/B record (docs/setup/DEPENDENCY-POLICY.md).", "",
         "| Entry | Layer | Pinned | Upstream newer | Status | Verified at (age) | Evidence | Note |", "|-|-|-|-|-|-|-|-|"]
    for r in sorted(rows, key=lambda r: (r["status"] == "current", r["id"])):
        L.append(f"| {r['id']} | {r['layer']} | {r['pinned']} | {r['upstream'] or ''} | {r['status']} | {r['verified_at']} ({r['age_days']} d) | {str(r['evidence'])[:60].replace('|', '/')} | {r['note'].replace('|', '/')} |")
    return "\n".join(L) + "\n"


def main(argv=None, fetch=None, today=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--stale-days", type=int, default=int(os.environ.get("VP_STALE_DAYS", "90")))
    ap.add_argument("--md")
    ap.add_argument("--json")
    ap.add_argument("--offline", action="store_true")
    ap.add_argument("--timeout", type=float, default=8)
    ap.add_argument("--only", default="")
    ap.add_argument("--strict", action="store_true")
    a = ap.parse_args(argv)
    today = today or dt.date.today()
    fetch = fetch or make_fetch(a.timeout, a.offline)
    rows = run(_lock.load(), _lock.load_deps(), fetch, today, a.stale_days, {x for x in a.only.split(",") if x} or None)
    md = to_markdown(rows, today, a.stale_days)
    if a.md:
        Path(a.md).parent.mkdir(parents=True, exist_ok=True)
        Path(a.md).write_text(md, encoding="utf-8")
    else:
        print(md)
    if a.json:
        Path(a.json).parent.mkdir(parents=True, exist_ok=True)
        Path(a.json).write_text(json.dumps({"date": today.isoformat(), "stale_days": a.stale_days, "rows": rows}, indent=1), encoding="utf-8")
    flagged = [r for r in rows if {"newer", "stale", "HOLD_REMOTION_5_LICENSE_REVIEW"} & set(r["status"].split("+"))]
    print(f"check_updates: {len(rows)} entries, {len(flagged)} newer or stale (report only; no lock changed)")
    return 1 if (a.strict and flagged) else 0


if __name__ == "__main__":
    sys.exit(main())
