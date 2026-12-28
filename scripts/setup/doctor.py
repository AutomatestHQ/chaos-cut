#!/usr/bin/env python3
"""doctor.py: check every prerequisite, model and font of the video pipeline. Prints PASS/FAIL/WARN per row with a one-line fix.

Usage:
  python3 scripts/setup/doctor.py [--profile minimal|gpu|extras|all] [--light] [--json]
  --light  : CI mode. Manifest integrity, brand-kit font declarations, core tools and core Python imports only
             (no model files, no GPU, no accounts). Exit 1 on any FAIL.
Exit code: 0 = no FAIL (WARN allowed), 1 = at least one FAIL, 2 = bad arguments.
Profiles: required rows of the chosen profile FAIL when missing; rows of other profiles are not checked;
'extras' rows are WARN-only (optional).
Read-only: it never installs, downloads or deletes anything.
"""
import argparse
import importlib.metadata as md
import importlib.util
import json
import math
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _lock  # noqa: E402
import _verify  # noqa: E402

GENERIC_FONTS = {"sans-serif", "serif", "monospace", "system-ui", "cursive", "fantasy", "inherit"}
ROWS = []


def row(status, check, detail="", fix=""):
    ROWS.append({"status": status, "check": check, "detail": detail, "fix": fix})


def run(cmd, timeout=20):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return p.returncode, (p.stdout or "") + (p.stderr or "")
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 127, str(exc)


def fix_for(item):
    ins = item.get("install", {})
    if sys.platform == "darwin" and ins.get("brew"):
        return "brew install " + ins["brew"]
    if ins.get("apt"):
        return "sudo apt-get install -y " + ins["apt"]
    return ins.get("other") or ins.get("pip") or ins.get("npm") or ins.get("cargo") or "see docs/setup/INSTALL.md"


def in_profile(item, profile):
    want = {"minimal": {"minimal"}, "gpu": {"minimal", "gpu"}, "extras": {"extras"}, "all": set(_lock.PROFILES)}[profile]
    return bool(want & set(item.get("profiles", [])))


def level(item, profile):
    """FAIL for required rows of the profile, WARN for optional rows."""
    profs = set(item.get("profiles", []))
    if "extras" in profs and not (profs & {"minimal", "gpu"}):
        return "WARN"
    return "FAIL"


def check_binaries(deps, profile, light):
    for it in deps["items"]:
        if it.get("layer") in ("python", "env") or not it.get("binaries") or not in_profile(it, profile):
            continue
        if light and not it.get("required"):
            continue
        if it.get("pending_branch"):
            row("TODO", it["id"], f"pending on {it['pending_branch']}", "merge that branch")
            continue
        found = [b for b in it["binaries"] if shutil.which(b)]
        need_all = it["id"] not in ("chrome-headless", "asus-fan-tools")
        if (need_all and len(found) == len(it["binaries"])) or (not need_all and found):
            ver = ""
            if found:
                rc, out = run([found[0], "--version"], 10)
                ver = out.strip().splitlines()[0][:70] if out.strip() else ""
            row("PASS", it["id"], ver or ",".join(found))
        elif it["id"] == "chrome-headless" and (os.environ.get("REMOTION_BROWSER_EXECUTABLE") or list(Path.home().glob(".cache/remotion/**/chrome-headless-shell"))):
            row("PASS", it["id"], "REMOTION_BROWSER_EXECUTABLE or Remotion chrome-headless-shell cache")
        else:
            missing = sorted(set(it["binaries"]) - set(found))
            row(level(it, profile), it["id"], "missing: " + " ".join(missing), fix_for(it))


def check_ffmpeg(deps):
    it = next(i for i in deps["items"] if i["id"] == "ffmpeg")
    if not shutil.which("ffmpeg"):
        return
    feats = it["check"]["ffmpeg_features"]
    _, enc = run(["ffmpeg", "-hide_banner", "-encoders"])
    _, flt = run(["ffmpeg", "-hide_banner", "-filters"])
    miss = [e for e in feats["encoders"] if not re.search(r"\s" + re.escape(e) + r"\s", enc)]
    miss += [f for f in feats["filters"] if not re.search(r"^\s*\S+\s+" + re.escape(f) + r"\s", flt, re.M)]
    if miss:
        row("FAIL", "ffmpeg-features", "missing " + ",".join(miss), "install a full ffmpeg build (Debian/Ubuntu 'ffmpeg' package or a static build with libass, libx264, librubberband, libzimg)")
    else:
        row("PASS", "ffmpeg-features", "encoders " + ",".join(feats["encoders"]) + "; filters " + ",".join(feats["filters"]))
    check_ffmpeg_buildconf()


def audit_ffmpeg_buildconf(conf_text: str) -> dict:
    """Classify ffmpeg -buildconf flags for LGPL-2.1+, GPL, and forbidden --enable-nonfree (#25)."""
    text = conf_text or ""
    has_nonfree = "--enable-nonfree" in text
    has_gpl = "--enable-gpl" in text
    nonfree_libs = [lib for lib in ("--enable-libfdk-aac", "--enable-openssl") if lib in text]
    lgpl_codecs = [
        c for c in ("--enable-libopenh264", "--enable-libsvtav1", "--enable-nvenc", "--enable-vaapi", "--enable-vulkan")
        if c in text
    ]
    gpl_codecs = [c for c in ("--enable-libx264", "--enable-libx265") if c in text]
    licence_class = "nonfree" if has_nonfree else ("gpl" if has_gpl else "lgpl-2.1+")
    return {
        "ok": not has_nonfree,
        "licence_class": licence_class,
        "has_nonfree": has_nonfree,
        "has_gpl": has_gpl,
        "nonfree_libs": nonfree_libs,
        "lgpl_codecs": lgpl_codecs,
        "gpl_codecs": gpl_codecs,
    }


def check_ffmpeg_buildconf():
    """Probe ffmpeg -buildconf and flag --enable-nonfree while classifying LGPL vs GPL (#25)."""
    if not shutil.which("ffmpeg"):
        return
    rc, out = run(["ffmpeg", "-hide_banner", "-buildconf"], 10)
    if rc != 0:
        row("WARN", "ffmpeg-buildconf", "unable to probe ffmpeg -buildconf", "verify ffmpeg binary")
        return
    rep = audit_ffmpeg_buildconf(out)
    if rep["has_nonfree"]:
        row(
            "FAIL",
            "ffmpeg-buildconf",
            f"forbidden --enable-nonfree build detected ({', '.join(rep['nonfree_libs']) or 'nonfree'})",
            "replace with an LGPL or standard distro ffmpeg build without --enable-nonfree",
        )
    else:
        row(
            "PASS",
            "ffmpeg-buildconf",
            f"class={rep['licence_class']} (subprocess-only, 0 libav* linking, nonfree=false)",
        )


def check_brand_overlay():
    """Wire brand_overlay.overlay_status() into doctor (--light and --profile) (#23)."""
    shared_dir = Path(__file__).resolve().parents[2] / "shared" / "scripts"
    if str(shared_dir) not in sys.path:
        sys.path.insert(0, str(shared_dir))
    import brand_overlay  # noqa: E402

    env_vars = ("CHAOSCUT_BRAND_OVERLAY", "AUTOMATEST_BRAIN_DIR", "CHAOSCUT_BRAND_OVERLAY_PATH")
    explicit_sets = [(k, os.environ.get(k, "").strip()) for k in env_vars if os.environ.get(k, "").strip()]
    for env_k, raw_v in explicit_sets:
        for part in [p.strip() for p in raw_v.split(os.pathsep) if p.strip()]:
            p = Path(part).expanduser()
            if not p.is_dir():
                row(
                    "FAIL",
                    "Brand Overlay",
                    f"{env_k} points to missing directory: {p}",
                    f"unset {env_k} or point it to a valid overlay directory (or run `chaos-cut init-brand`)",
                )
                return
            expanded = brand_overlay.expand_overlay_entry(p)
            for ov in expanded:
                kit_file = next((ov / fn for fn in ("brand-kit.json", "brand.json") if (ov / fn).is_file()), None)
                if kit_file is not None:
                    try:
                        kit_data = json.loads(kit_file.read_text(encoding="utf-8"))
                        if not isinstance(kit_data, dict):
                            raise ValueError("top-level JSON must be an object")
                        fonts = kit_data.get("fonts")
                        if fonts is not None and not isinstance(fonts, dict):
                            raise ValueError("fonts must be an object")
                    except Exception as exc:
                        row(
                            "FAIL",
                            "Brand Overlay",
                            f"malformed {kit_file}: {exc}",
                            f"fix JSON syntax in {kit_file} or regenerate via `chaos-cut init-brand`",
                        )
                        return
    st = brand_overlay.overlay_status()
    if st["active"]:
        parts = []
        for c in (st.get("configured_overlays") or []):
            if isinstance(c, dict):
                parts.append(f"{c.get('brands') or ['overlay']}@{c.get('path')}")
            else:
                cp = Path(str(c))
                bnames = sorted(brand_overlay.overlay_brand_names(cp)) if cp.is_dir() else []
                parts.append(f"{bnames or ['overlay']}@{cp}")
        loaded = ", ".join(parts) or str(st.get("overlay_dir"))
        row("PASS", "Brand Overlay", f"private-overlay: {loaded}")
    else:
        row("PASS", "Brand Overlay", "neutral-default: shared/brand/brand.json - Example Studio")


def check_cross_os_audio_env(
    *,
    platform_name: str | None = None,
    pedalboard_version: str | None = None,
    setuptools_version: str | None = None,
    pkg_resources_asr_active: bool = False,
    env: dict | None = None,
) -> list[dict]:
    """Audit cross-OS audio runtime hazards (#28): pedalboard >=0.9.21 SIGILL, setuptools >=80, Windows ctrl handler."""
    plat = platform_name or sys.platform
    env_map = os.environ if env is None else env
    findings: list[dict] = []

    def _ver_tuple(v: str) -> tuple[int, ...]:
        nums = re.findall(r"\d+", v)
        return tuple(int(x) for x in nums[:3]) if nums else (0,)

    pb_ver = pedalboard_version
    if pb_ver is None:
        try:
            pb_ver = md.version("pedalboard")
        except md.PackageNotFoundError:
            pb_ver = None
    if pb_ver is not None and plat.startswith("linux") and _ver_tuple(pb_ver) >= (0, 9, 21):
        findings.append({
            "status": "FAIL",
            "check": "audio-env:pedalboard",
            "detail": f"pedalboard=={pb_ver} >= 0.9.21 risks -march=native SIGILL on Linux x86_64",
            "fix": "pip install 'pedalboard<0.9.21'",
        })

    st_ver = setuptools_version
    if st_ver is None and pkg_resources_asr_active:
        try:
            st_ver = md.version("setuptools")
        except md.PackageNotFoundError:
            st_ver = None
    if pkg_resources_asr_active and st_ver is not None and _ver_tuple(st_ver) >= (80,):
        findings.append({
            "status": "FAIL",
            "check": "audio-env:setuptools",
            "detail": f"setuptools=={st_ver} >= 80 breaks pkg_resources ASR plugins",
            "fix": "pip install 'setuptools<80'",
        })

    if plat.startswith("win") and env_map.get("FOR_DISABLE_CONSOLE_CTRL_HANDLER") != "1":
        findings.append({
            "status": "WARN",
            "check": "audio-env:win-ctrl-handler",
            "detail": "FOR_DISABLE_CONSOLE_CTRL_HANDLER!=1 on Windows worker",
            "fix": "set FOR_DISABLE_CONSOLE_CTRL_HANDLER=1 before starting audio/Fortran workers",
        })

    if not findings:
        findings.append({
            "status": "PASS",
            "check": "audio-env:cross-os",
            "detail": f"platform={plat} pedalboard={pb_ver or 'absent'} cross-OS audio guards ok",
            "fix": "",
        })
    return findings


def check_python(deps, profile, light):
    v = sys.version_info
    row("PASS" if v >= (3, 10) else "FAIL", "python-version", f"{v.major}.{v.minor}.{v.micro} at {sys.executable}", "uv python install 3.12")
    for it in deps["items"]:
        if it.get("layer") != "python" or not in_profile(it, profile):
            continue
        venv = it.get("venv", "")
        if not venv.startswith("core"):
            continue  # other venvs are checked by check_venvs
        if light and not it.get("required"):
            continue
        for name in it["import_names"]:
            if importlib.util.find_spec(name) is None:
                row(level(it, profile) if it.get("required") or not light else "WARN", f"py:{name}", f"not importable in {sys.executable}",
                    "uv pip install --python " + sys.executable + " -c requirements-lock.txt -e '.[test,media]'")
                continue
            want = it["version"].split()[0]
            dist = it["id"].split(" ")[0]
            try:
                have = md.version(dist)
            except md.PackageNotFoundError:
                have = "?"
            if re.fullmatch(r"[0-9][0-9.]*", want) and have not in ("?", want):
                row("WARN", f"py:{name}", f"{dist} {have} (lock pins {want})", "uv pip install -c requirements-lock.txt " + dist + "==" + want)
            else:
                row("PASS", f"py:{name}", f"{dist} {have}")


def check_venvs(deps, profile):
    root = Path(os.path.expanduser("~/.local/share/video-producer/venvs"))
    for name in ("dfn3", "nano"):
        spec = deps["venvs"][name]
        if not in_profile(spec, profile):
            continue
        py = root / name / "bin" / "python"
        mod = {"dfn3": "df", "nano": "chatterbox"}[name]
        if not py.exists():
            row("FAIL", f"venv:{name}", f"{py} missing (Python {spec['python']})", spec["create"] + " && " + spec["install"])
            continue
        rc, out = run([str(py), "-c", f"import {mod},sys;print(sys.version.split()[0])"], 60)
        row("PASS" if rc == 0 else "FAIL", f"venv:{name}", out.strip().splitlines()[-1][:80] if out.strip() else "", spec["install"])


def check_node():
    if not shutil.which("node"):
        return
    _, out = run(["node", "-v"])
    m = re.match(r"v(\d+)", out.strip())
    major = int(m.group(1)) if m else 0
    row("PASS" if major >= 22 else "FAIL", "node-version", out.strip(), "install Node 24 LTS (nvm install 24)")
    pin = _lock.REPO / "skills/remotion-vertical-short/templates/package.json"
    try:
        deps = json.loads(pin.read_text())["dependencies"]
        row("PASS" if deps.get("remotion") == deps.get("@remotion/cli") else "FAIL", "remotion-pin", f"remotion {deps.get('remotion')} / @remotion/cli {deps.get('@remotion/cli')}", "keep remotion and @remotion/cli on the same exact version")
    except (OSError, ValueError, KeyError) as exc:
        row("FAIL", "remotion-pin", str(exc), "restore skills/remotion-vertical-short/templates/package.json")


def check_verification(stale_days):
    """Every lock entry has its verification fields; unverified and stale entries are WARN (flagged, not hidden)."""
    import datetime as dt
    entries, records, errs = _verify.load_state(_verify.Source(None, _lock.REPO))
    problems = errs + _verify.schema_problems(entries, _lock.REPO)
    for p in problems[:20]:
        row("FAIL", "verification", p, "fill verified_at/verified_by/verified_on/evidence (docs/setup/DEPENDENCY-POLICY.md)")
    if not problems:
        row("PASS", "verification-fields", f"{len(entries)} entries carry verification fields")
    un = _verify.unverified(entries)
    if un:
        row("WARN", "unverified", f"{len(un)} entries pinned but not verified: " + ", ".join(k.split("::")[-1] for k in un[:8]) + (" ..." if len(un) > 8 else ""), "verify with a test/benchmark and record it as evidence (DEPENDENCY-POLICY.md)")
    today = dt.date.today()
    stale = [k for k, n in entries.items() if (_verify.parse_date(n["entry"].get("verified_at")) or dt.date.min) < today - dt.timedelta(days=stale_days)]
    if stale:
        row("WARN", "stale-verification", f"{len(stale)} entries verified more than {stale_days} days ago", "python3 scripts/setup/check_updates.py")


TAINTED_SPDX_RE = re.compile(
    r"(?i)(?<!without\s)(?<!not\s)(?<!no\s)(?<!zero\s)"
    r"\b(?:div2k|flickr2k|vimeo[-_ ]?90k|flying[-_ ]?chairs|flying[-_ ]?things(?:3d)?|ffhq|lrs2|videomatte240k"
    r"|cc-by-nc(?:-[a-z0-9.]+)*|s-lab-1\.0-nc|nvidia-nc|bria-nc|oneway-nc|flux\.1-dev"
    r"|agpl-3\.0|gpl-3\.0|non-commercial|academic-dataset|academic-only"
    r"|unverified-academic-dataset-taint)\b"
)


NC_BLOCKED_RE = re.compile(r"(?i)\bnc_blocked\b")


def _valid_opt_in_flag(val) -> bool:
    return isinstance(val, str) and bool(re.fullmatch(r"--[A-Za-z0-9][A-Za-z0-9_-]*", val.strip()))


def _dataset_provenance_parts(dp) -> tuple[str, str | None, str | None]:
    """Return (text_to_scan, commercial_status_upper_or_none, schema_error_or_none) for string or structured dict provenance."""
    if dp is None:
        return "", None, None
    if isinstance(dp, str):
        return dp, None, None
    if isinstance(dp, dict):
        datasets = dp.get("datasets")
        status = dp.get("commercial_status")
        errs = []
        if not isinstance(datasets, list) or not datasets or not all(isinstance(x, str) and x.strip() for x in datasets):
            errs.append("datasets must be a non-empty list of strings")
        if not isinstance(status, str) or not status.strip():
            errs.append("commercial_status must be a non-empty string")
        text = " ".join(x for x in datasets if isinstance(x, str)) if isinstance(datasets, list) else ""
        st_norm = status.strip().upper() if isinstance(status, str) and status.strip() else None
        return text, st_norm, ("; ".join(errs) if errs else None)
    return "", None, f"dataset_provenance must be string or dict, got {type(dp).__name__}"


def check_model_dataset_spdx(lock, profile):
    """Fail if any default commercial profile (minimal/gpu) carries academic/NC dataset taint; WARN for opt-in extras."""
    fails = 0
    for section, e in _lock.entries(lock):
        if section not in ("models", "binaries"):
            continue
        dp_text, dp_status, dp_err = _dataset_provenance_parts(e.get("dataset_provenance"))
        if dp_err:
            fails += 1
            row("FAIL", f"spdx-dataset:{e['id']}", f"invalid dataset_provenance schema: {dp_err}",
                "use a non-empty string or {'datasets': [...], 'commercial_status': '...'}")
            continue
        blob = " ".join([*(str(e.get(k, "")) for k in ("licence", "code_licence", "weights_licence")), dp_text])
        m = TAINTED_SPDX_RE.search(blob)
        nc_hit = "NC_BLOCKED" if (dp_status == "NC_BLOCKED" or NC_BLOCKED_RE.search(dp_text)) else None
        token = m.group(0) if m else nc_hit
        if not token:
            continue
        profs = set(e.get("profiles", []))
        flag = e.get("opt_in_flag")
        if profs & {"minimal", "gpu"}:
            fails += 1
            row("FAIL", f"spdx-dataset:{e['id']}", f"academic/NC token {token!r} in default commercial profile {sorted(profs)}",
                "move to extras with opt_in_flag or replace with dataset-clean weights/shaders")
        elif not _valid_opt_in_flag(flag):
            fails += 1
            row("FAIL", f"spdx-dataset:{e['id']}", f"academic/NC token {token!r} in extras without valid --opt_in_flag",
                "add opt_in_flag documenting explicit non-commercial override")
        else:
            row("WARN", f"spdx-dataset:{e['id']}", f"dataset-restricted ({token}); opt-in only via {flag.strip()}",
                "use default dataset-clean backend in commercial builds")
    if fails == 0:
        row("PASS", "spdx-dataset-audit", f"no unflagged academic/NC dataset tokens in locked models/binaries (run profile: {profile})")


def check_model_two_axis_licences(lock, profile):
    """Verify production-profile models carry explicit non-UNSTATED weights_licence and non-NC_BLOCKED dataset_provenance."""
    fails = 0
    for e in lock.get("models", []):
        if "accept_required" in e and not isinstance(e["accept_required"], bool):
            fails += 1
            row("FAIL", f"lock-schema:{e['id']}", "accept_required must be a boolean",
                "set accept_required to true/false or omit it")
        if "reference_parity" in e:
            rp = e["reference_parity"]
            mad = rp.get("max_abs_diff") if isinstance(rp, dict) else None
            if not isinstance(rp, dict) or isinstance(mad, bool) or not isinstance(mad, (int, float)) or not math.isfinite(mad) or mad < 0:
                fails += 1
                row("FAIL", f"lock-schema:{e['id']}", "reference_parity must be {'max_abs_diff': <non-negative finite number>}",
                    "fix reference_parity.max_abs_diff in docs/setup/models.lock.json")
        profs = set(e.get("profiles", []))
        if not (profs & {"minimal", "gpu"}):
            continue
        wl = e.get("weights_licence")
        if not isinstance(wl, str) or not wl.strip() or wl.strip().upper() == "UNSTATED":
            fails += 1
            row("FAIL", f"weights-licence:{e['id']}",
                f"production profile {sorted(profs)} requires explicit non-UNSTATED weights_licence (never inherits code_licence)",
                "set an explicit weights_licence in docs/setup/models.lock.json or move entry out of minimal/gpu")
        dp = e.get("dataset_provenance")
        dp_text, dp_status, dp_err = _dataset_provenance_parts(dp)
        if dp is None or dp_err or (isinstance(dp, str) and not dp.strip()):
            fails += 1
            row("FAIL", f"dataset-provenance:{e['id']}",
                dp_err or f"production profile {sorted(profs)} missing dataset_provenance",
                "record string or {'datasets': [...], 'commercial_status': '...'} in docs/setup/models.lock.json")
        elif dp_status == "NC_BLOCKED" or NC_BLOCKED_RE.search(dp_text):
            fails += 1
            row("FAIL", f"dataset-provenance:{e['id']}",
                f"production profile {sorted(profs)} carries NC_BLOCKED dataset_provenance",
                "remove from minimal/gpu or replace with commercially permitted weights")
    if fails == 0:
        row("PASS", "two-axis-licence-audit", f"production-profile models have explicit weights_licence and non-NC_BLOCKED dataset_provenance (run profile: {profile})")


def check_manifest(lock):
    ids = set()
    for section, e in _lock.entries(lock):
        if e["id"] in ids:
            row("FAIL", "lock:" + e["id"], "duplicate id", "rename one entry")
        ids.add(e["id"])
        if not e.get("licence"):
            row("FAIL", "lock:" + e["id"], "no licence recorded", "add the licence to docs/setup/models.lock.json")
        if e.get("unresolved"):
            row("TODO", "lock:" + e["id"], e["unresolved"], "supply source + licence")
            continue
        for f in e.get("files", []):
            if not f.get("url") or (f.get("sha256") is None and (f.get("size") or 0) > 10_000_000):
                row("FAIL", "lock:" + e["id"], f"{f.get('path')}: large file without url/sha256", "record url and sha256")
    row("PASS", "lock-integrity", f"{len(ids)} entries parsed")


def brand_kit_files():
    pats = ["shared/brand/*.json", "**/brand-kit*.json", "**/brand_kit*.json", "brands/**/*.json"]
    seen = []
    for p in pats:
        for f in _lock.REPO.glob(p):
            if ".git" in f.parts or "node_modules" in f.parts or f in seen:
                continue
            seen.append(f)
    return seen


def font_families(obj, inside=False):
    out = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k.startswith("_"):
                continue
            if k == "fonts":
                out += font_families(v, True)
            elif inside and k in ("family", "name"):
                out += font_families(v, True)
            elif inside and (k in ("file", "files", "url", "licence", "license", "source", "weights", "weight", "sha256") or k.endswith(("_file", "_files", "_path"))):
                continue
            else:
                out += font_families(v, inside)
    elif isinstance(obj, list):
        for v in obj:
            out += font_families(v, inside)
    elif inside and isinstance(obj, str):
        for fam in obj.split(","):
            fam = fam.strip().strip("'\"")
            if fam and not fam.startswith("<") and fam.lower() not in GENERIC_FONTS and not fam.endswith((".ttf", ".otf", ".woff2", ".txt")) and "/" not in fam:
                out.append(fam)
    return out


def installed_families():
    if not shutil.which("fc-list"):
        return None
    _, out = run(["fc-list", ":", "family"])
    fams = set()
    for line in out.splitlines():
        for f in line.split(","):
            fams.add(f.strip().lower())
    return fams


def check_fonts(lock, light):
    declared = {}
    for e in lock.get("fonts", []):
        declared.setdefault(e["family"].lower(), []).append(e)
    have = None if light else installed_families()
    kit_fams = {}
    for kit in brand_kit_files():
        try:
            data = json.loads(kit.read_text(encoding="utf-8"))
        except ValueError:
            continue
        for fam in font_families(data):
            kit_fams.setdefault(fam, set()).add(str(kit.relative_to(_lock.REPO)))
    for fam, kits in sorted(kit_fams.items()):
        ents = declared.get(fam.lower())
        where = ", ".join(sorted(kits))
        if not ents:
            row("FAIL", f"font:{fam}", f"declared in {where} but not in docs/setup/models.lock.json", "add a fonts[] entry with source url, sha256 and licence (or bundle the file under shared/brand/fonts/)")
            continue
        if any(e.get("unresolved") for e in ents):
            row("TODO", f"font:{fam}", f"in {where}; " + ents[0]["unresolved"], "supply the font file and its licence")
            continue
        if light:
            row("PASS", f"font:{fam}", f"declared ({ents[0]['licence']}); used by {where}")
            continue
        bundled = list((_lock.REPO / "shared/brand/fonts").glob("*")) if (_lock.REPO / "shared/brand/fonts").exists() else []
        if have is None:
            row("WARN", f"font:{fam}", "fc-list missing; cannot verify", "sudo apt-get install -y fontconfig")
        elif fam.lower() in have or any(fam.lower().replace(" ", "") in b.name.lower() for b in bundled):
            row("PASS", f"font:{fam}", f"installed ({ents[0]['licence']}); used by {where}")
        else:
            row("FAIL", f"font:{fam}", f"not installed; used by {where}", "python3 scripts/setup/fetch_models.py --only " + ",".join(e["id"] for e in ents))
    for e in lock.get("fonts", []):
        if e["family"] not in kit_fams and not e.get("unresolved") and not light and have is not None and e.get("kind") == "font":
            row("PASS" if e["family"].lower() in have else "WARN", f"font:{e['family']}", "used by Remotion compositions / QA sheets",
                "python3 scripts/setup/fetch_models.py --only " + e["id"])


def check_models(lock, profile):
    for section, e in _lock.selected(lock, profile):
        if section == "fonts" or e.get("unresolved"):
            continue
        sev = "WARN" if set(e.get("profiles", [])) == {"extras"} else "FAIL"
        target = _lock.expand(e["target_dir"])
        plat = _lock.platform_tag()
        files = [f for f in e.get("files", []) if not f.get("platforms") or plat in f["platforms"]]
        miss = [f["path"] for f in files if not (target / f["path"]).is_file() or ((target / f["path"]).stat().st_size != f.get("size", (target / f["path"]).stat().st_size))]
        if miss:
            row(sev, f"model:{e['id']}", f"{len(miss)}/{len(files)} files missing or wrong size in {target}", f"python3 scripts/setup/fetch_models.py --only {e['id']}")
        else:
            row("PASS", f"model:{e['id']}", f"{len(files)} files in {target} (sizes match; sha256: fetch_models.py --verify-only)")


def _vram_limits():
    scripts_dir = str(_lock.REPO / "shared" / "scripts")
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    import house_standards  # noqa: E402

    return house_standards.vram_limits()


def check_gpu():
    if not shutil.which("nvidia-smi"):
        row("FAIL", "gpu", "nvidia-smi not found", "install the NVIDIA driver (ubuntu-drivers install), reboot")
        return
    rc, out = run(["nvidia-smi", "--query-gpu=name,driver_version,memory.total,memory.free,memory.used,temperature.gpu", "--format=csv,noheader,nounits"])
    row("PASS" if rc == 0 else "FAIL", "gpu", out.strip()[:120], "check the driver: nvidia-smi must run without error")
    if rc != 0 or not out.strip():
        return
    parts = [p.strip() for p in out.strip().splitlines()[0].split(",")]
    if len(parts) < 4:
        row("WARN", "gpu-vram-budget", f"unexpected nvidia-smi output: {out.strip()[:80]}", "verify nvidia-smi CSV format")
        return
    try:
        total_mib = int(float(parts[2]))
        free_mib = int(float(parts[3]))
    except ValueError:
        row("WARN", "gpu-vram-budget", f"non-numeric VRAM fields: {parts[2:4]}", "check nvidia-smi output")
        return
    limits = _vram_limits()
    guard_mib = int(limits["guard_mib"])
    if total_mib < guard_mib:
        row("FAIL", "gpu-vram-budget", f"total VRAM {total_mib} MiB < derived guard {guard_mib} MiB", "use a GPU meeting workstation.vram.peak_ceiling_gb")
    elif free_mib < guard_mib:
        row("WARN", "gpu-vram-budget", f"free VRAM {free_mib}/{total_mib} MiB < derived guard {guard_mib} MiB", "stop resident GPU services (workstation-gpu-session) before GPU renders")
    else:
        row("PASS", "gpu-vram-budget", f"free {free_mib}/{total_mib} MiB >= derived guard {guard_mib} MiB")


def check_accounts():
    if shutil.which("gh"):
        rc, _ = run(["gh", "auth", "status"])
        row("PASS" if rc == 0 else "WARN", "account:github", "gh auth status " + ("ok" if rc == 0 else "not logged in"), "gh auth login")
    if shutil.which("rclone"):
        rc, out = run(["rclone", "listremotes"])
        row("PASS" if "gdrive:" in out else "WARN", "account:google-drive", "rclone remote gdrive: " + ("present" if "gdrive:" in out else "absent"), "rclone config (docs/setup/ACCOUNTS.md)")


def _fframes_home_has_build(ff_path: Path) -> bool:
    if not ff_path.is_dir():
        return False
    target = ff_path / "target"
    if target.is_dir():
        for sub in ("release", "debug"):
            sub_dir = target / sub
            if sub_dir.is_dir() and any(sub_dir.iterdir()):
                return True
    for cand in (ff_path / "bin" / "fframes", ff_path / "fframes"):
        if cand.is_file():
            return True
    return False


def check_optional_studio_tools(profile):
    """Non-destructive optional status rows for fframes and resemble-perth (extras/all profiles only; WARN-only)."""
    if profile not in ("extras", "all"):
        return
    ff_home = os.environ.get("FFRAMES_HOME", "").strip()
    ff_path = Path(ff_home).expanduser() if ff_home else None
    cargo = shutil.which("cargo")
    if ff_path is not None and _fframes_home_has_build(ff_path):
        row("PASS", "extra:fframes", f"FFRAMES_HOME={ff_home} (build present)")
    elif cargo:
        _, ver = run([cargo, "--version"], 10)
        detail = f"cargo present, fframes not built ({ver.strip()[:60]})" if ver.strip() else "cargo present, fframes not built"
        row("WARN", "extra:fframes", detail, "build fframes in FFRAMES_HOME (skills/anime-character-package/references/FFRAMES-BUILD.md)")
    else:
        detail = (
            "FFRAMES_HOME has no build and cargo not on PATH"
            if (ff_path is not None and ff_path.exists())
            else "FFRAMES_HOME not set and cargo not on PATH"
        )
        row("WARN", "extra:fframes", detail, "install rust/cargo and build fframes (skills/anime-character-package/references/FFRAMES-BUILD.md)")

    has_perth = importlib.util.find_spec("perth") is not None
    if has_perth:
        row("PASS", "extra:resemble-perth", "perth importable in current Python")
    else:
        row("WARN", "extra:resemble-perth", "perth not installed in current Python (audio watermark optional)", "install pinned resemble-perth if watermarking is enabled")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--profile", default="minimal", choices=["minimal", "gpu", "extras", "all"])
    ap.add_argument("--light", action="store_true")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    ROWS.clear()
    deps, lock = _lock.load_deps(), _lock.load()
    check_manifest(lock)
    check_brand_overlay()
    check_model_dataset_spdx(lock, args.profile)
    check_model_two_axis_licences(lock, args.profile)
    check_verification(int(os.environ.get('VP_STALE_DAYS', '90')))
    check_fonts(lock, args.light)
    check_binaries(deps, args.profile, args.light)
    check_ffmpeg(deps)
    check_python(deps, args.profile, args.light)
    for finding in check_cross_os_audio_env():
        row(finding["status"], finding["check"], finding["detail"], finding["fix"])
    if not args.light:
        check_node()
        check_venvs(deps, args.profile)
        check_models(lock, args.profile)
        check_optional_studio_tools(args.profile)
        if args.profile in ("gpu", "all"):
            check_gpu()
        check_accounts()
    if args.json:
        print(json.dumps(ROWS, indent=1))
    else:
        for r in ROWS:
            fix = f"  -> fix: {r['fix']}" if r["status"] in ("FAIL", "WARN", "TODO") and r["fix"] else ""
            print(f"{r['status']:4}  {r['check']:28} {r['detail']}{fix}")
    n = {s: sum(r["status"] == s for r in ROWS) for s in ("PASS", "FAIL", "WARN", "TODO")}
    print(f"doctor ({args.profile}{', light' if args.light else ''}): PASS {n['PASS']}  FAIL {n['FAIL']}  WARN {n['WARN']}  TODO {n['TODO']}")
    return 1 if n["FAIL"] else 0


if __name__ == "__main__":
    sys.exit(main())
