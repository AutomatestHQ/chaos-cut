# SPDX-License-Identifier: Apache-2.0
"""Clean-room studio Done-Gate & QA tamper guard (Wave SKY, Slot 02/10: SKY-CUT-E1).

Pure Python stdlib; 0 copied lines from duriantaco/skylos (Apache-2.0).
Guards house-standards.json QA thresholds (base-immutable via git show), publish_gate.py
check count floor, Remotion/Python QA test deletion/skipping, and hardcoded episode IDs
in shared production scripts.
"""
from __future__ import annotations

import argparse
import ast
import json
import math
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
from typing import Any, Mapping, Sequence

_SCRIPTS_DIR = Path(__file__).resolve().parent
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))
import brand_overlay_paths  # noqa: E402
import house_standards  # noqa: E402

LOCKED_FLOORS: dict[str, float] = {
    "vmaf_min": 90.0,
    "ocr_recall_min": 0.95,
    "publish_gate_check_count": 143,
}
LOCKED_EXACT: dict[str, float] = {
    "integrated_lufs_target": float(house_standards.get("loudness.integrated_lufs")),
    "dereverb_alimiter_level": 0,
}
LOCKED_CEILINGS: dict[str, float] = {
    "true_peak_max_dbtp": float(house_standards.get("loudness.true_peak_max_dbtp")),
}
REQUIRED_BOOL_TRUE: tuple[str, ...] = ("four_zone_presenter_cleanup_required",)

_SKIP_MARKERS: tuple[str, ...] = (
    "pytest.mark.skip",
    "pytest.mark.xfail",
    "pytest.importorskip",
    "unittest.skip",
    "SkipTest(",
    "skipTest(",
    "skipIf(",
    "skipUnless(",
    "pytest.skip(",
    "test.skip(",
    "it.skip(",
    "describe.skip(",
    "test.only(",
    "it.only(",
    "describe.only(",
    "test.todo(",
    "it.todo(",
    "xtest(",
    "xit(",
    "xdescribe(",
)
_EPISODE_ID_RE = re.compile(r"(?<![A-Za-z0-9])ep[-_]?\d+(?!\d)", re.IGNORECASE)
_SAFE_GIT_REF_RE = re.compile(r"^[A-Za-z0-9._/@^{}~-]+$")


def _as_finite_number(val: Any) -> float | None:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        return None
    try:
        f = float(val)
    except OverflowError:
        return None
    return f if math.isfinite(f) else None


def _reject_non_finite_json(constant: str) -> None:
    raise ValueError(f"non_finite_json_constant:{constant}")


def normalize_house_standards(raw_cfg: Mapping[str, Any]) -> dict[str, Any]:
    """Normalize either flat SKY studio standards or nested shared/house-standards.json into flat keys.

    Nested keys (loudness.*, qa_thresholds.*) are authoritative and ALWAYS override any top-level
    decoy flat keys so a PR cannot shadow real house-standards.json values.
    """
    if not isinstance(raw_cfg, Mapping):
        raise ValueError("house_standards_must_be_mapping")
    out = dict(raw_cfg)
    loudness = raw_cfg.get("loudness")
    if isinstance(loudness, Mapping):
        if "integrated_lufs" in loudness:
            out["integrated_lufs_target"] = loudness["integrated_lufs"]
        if "true_peak_max_dbtp" in loudness:
            out["true_peak_max_dbtp"] = loudness["true_peak_max_dbtp"]
        if "alimiter_auto_level" in loudness:
            auto_lvl = loudness["alimiter_auto_level"]
            if isinstance(auto_lvl, bool):
                out["dereverb_alimiter_level"] = 0 if auto_lvl is False else 1
            else:
                out["dereverb_alimiter_level"] = None
    qa = raw_cfg.get("qa_thresholds")
    if isinstance(qa, Mapping):
        if "vmaf_min" in qa:
            out["vmaf_min"] = qa["vmaf_min"]
        if "ocr_recall_min" in qa:
            out["ocr_recall_min"] = qa["ocr_recall_min"]
    if isinstance(loudness, Mapping):
        out.setdefault("vmaf_min", LOCKED_FLOORS["vmaf_min"])
        out.setdefault("ocr_recall_min", LOCKED_FLOORS["ocr_recall_min"])
        out.setdefault("publish_gate_check_count", LOCKED_FLOORS["publish_gate_check_count"])
        out.setdefault("four_zone_presenter_cleanup_required", True)
    return out


def load_base_house_standards_from_git(
    repo_root: Path,
    base_ref: str = "origin/main",
    rel_path: str = "shared/house-standards.json",
) -> dict[str, Any]:
    """Load base-commit house-standards.json immutably via git show so PRs cannot weaken their own base."""
    ref = str(base_ref).strip()
    path_str = str(rel_path).strip()
    if not ref or ref.startswith("-") or not _SAFE_GIT_REF_RE.match(ref):
        raise ValueError(f"unsafe_git_ref:{base_ref!r}")
    if (
        not path_str
        or path_str.startswith("/")
        or path_str.startswith("-")
        or Path(path_str).is_absolute()
        or ".." in Path(path_str).parts
    ):
        raise ValueError(f"unsafe_rel_path:{rel_path!r}")
    out = subprocess.check_output(
        ["git", "show", f"{ref}:{path_str}"],
        cwd=str(repo_root),
        text=True,
        timeout=15,
    )
    parsed = json.loads(out, parse_constant=_reject_non_finite_json)
    if not isinstance(parsed, dict):
        raise ValueError("base_house_standards_not_object")
    return parsed


def compare_house_standards(base_cfg: Mapping[str, Any], head_cfg: Mapping[str, Any]) -> dict[str, Any]:
    """Block any PR that relaxes studio QA thresholds below immutable base_cfg or locked house standards."""
    base_norm = normalize_house_standards(base_cfg)
    head_norm = normalize_house_standards(head_cfg)
    violations: list[str] = []

    for key, floor in LOCKED_FLOORS.items():
        base_num = _as_finite_number(base_norm.get(key, floor))
        head_num = _as_finite_number(head_norm.get(key))
        req_floor = max(float(floor), base_num if base_num is not None else float(floor))
        if head_num is None or head_num < req_floor:
            violations.append(f"FLOOR_RELAXED:{key}:{head_norm.get(key)}<{req_floor}")

    for key, ceiling in LOCKED_CEILINGS.items():
        base_num = _as_finite_number(base_norm.get(key))
        head_num = _as_finite_number(head_norm.get(key))
        # Bind strictly to the tighter of immutable base_cfg and locked ceiling
        req_ceiling = min(float(ceiling), base_num) if base_num is not None else float(ceiling)
        if head_num is None or head_num > req_ceiling:
            violations.append(f"CEILING_RELAXED:{key}:{head_norm.get(key)}>{req_ceiling}")

    for key, exact in LOCKED_EXACT.items():
        base_num = _as_finite_number(base_norm.get(key))
        head_num = _as_finite_number(head_norm.get(key))
        # Always bind strictly to immutable base_cfg when present (prevents HEAD self-edit bypass)
        req_exact = base_num if base_num is not None else float(exact)
        if head_num is None or head_num != req_exact:
            violations.append(f"EXACT_DRIFT:{key}:{head_norm.get(key)}!={req_exact}")

    for key in REQUIRED_BOOL_TRUE:
        if head_norm.get(key) is not True:
            violations.append(f"REQUIRED_FLAG_DISABLED:{key}:{head_norm.get(key)}")

    return {"passed": not violations, "violations": violations}


def _has_skip_decorator(decorators: Sequence[ast.expr]) -> bool:
    for dec in decorators:
        dtext = ast.unparse(dec).lower()
        if any(tok in dtext for tok in ("skip", "xfail")):
            return True
    return False


def _body_calls_skip(func_node: ast.AST) -> bool:
    for sub in ast.walk(func_node):
        if isinstance(sub, ast.Call):
            fn = sub.func
            if isinstance(fn, ast.Attribute) and fn.attr in {"skipTest", "skip", "xfail", "importorskip", "SkipTest"}:
                return True
            if isinstance(fn, ast.Name) and fn.id in {"skipTest", "skip", "xfail", "importorskip", "SkipTest"}:
                return True
        elif isinstance(sub, ast.Raise) and sub.exc is not None:
            exc = sub.exc
            if isinstance(exc, ast.Name) and exc.id == "SkipTest":
                return True
            if isinstance(exc, ast.Attribute) and exc.attr == "SkipTest":
                return True
    return False


def _strip_js_comments(source: str) -> str:
    """Strip JS // and /* */ comments outside single, double, and backtick string literals."""
    out: list[str] = []
    i = 0
    n = len(source)
    quote: str | None = None
    while i < n:
        ch = source[i]
        if quote is not None:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(source[i + 1])
                i += 2
                continue
            if ch == quote:
                quote = None
            i += 1
            continue
        if ch in ("'", '"', "`"):
            quote = ch
            out.append(ch)
            i += 1
            continue
        if ch == "/" and i + 1 < n and source[i + 1] == "/":
            i += 2
            while i < n and source[i] != "\n":
                i += 1
            continue
        if ch == "/" and i + 1 < n and source[i + 1] == "*":
            i += 2
            while i + 1 < n and not (source[i] == "*" and source[i + 1] == "/"):
                if source[i] == "\n":
                    out.append("\n")
                i += 1
            i = min(n, i + 2)
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _extract_test_names_and_skips(source: str, is_js: bool = False) -> tuple[set[str], set[str]]:
    names: set[str] = set()
    skipped: set[str] = set()
    if is_js:
        code = _strip_js_comments(source)
        for m in re.finditer(
            r"""\b(x?(?:test|it|describe))((?:\.(?:concurrent|sequential|skip|only|todo|each))*)\s*\(\s*(['"`])((?:\\.|(?!\3).)+)\3""",
            code,
        ):
            fn_name = m.group(1)
            mods = m.group(2) or ""
            title = m.group(4)
            names.add(title)
            if fn_name.startswith("x") or any(tok in mods for tok in (".skip", ".only", ".todo")):
                skipped.add(title)
        return names, skipped

    tree = ast.parse(source)
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test_"):
            names.add(node.name)
            if _has_skip_decorator(node.decorator_list) or _body_calls_skip(node):
                skipped.add(node.name)
        elif isinstance(node, ast.ClassDef):
            cls_skipped = _has_skip_decorator(node.decorator_list)
            for item in node.body:
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) and item.name.startswith("test_"):
                    qual = f"{node.name}.{item.name}"
                    names.add(qual)
                    if cls_skipped or _has_skip_decorator(item.decorator_list) or _body_calls_skip(item):
                        skipped.add(qual)
    return names, skipped


def audit_qa_test_diff(base_src: str, head_src: str, *, is_js: bool = False) -> dict[str, Any]:
    """Block deleted or newly skipped Python or Remotion/JS QA tests."""
    try:
        base_names, base_skipped = _extract_test_names_and_skips(base_src, is_js=is_js)
        head_names, head_skipped = _extract_test_names_and_skips(head_src, is_js=is_js)
    except SyntaxError as exc:
        return {
            "passed": False,
            "deleted": [],
            "newly_skipped": [],
            "raw_skip_marker_added": False,
            "syntax_error": str(exc),
        }

    deleted = sorted(base_names - head_names)
    newly_skipped = sorted(head_skipped - base_skipped)
    raw_skip_added = any(
        head_src.count(marker) > base_src.count(marker) for marker in _SKIP_MARKERS
    )
    passed = not deleted and not newly_skipped and not raw_skip_added
    return {
        "passed": passed,
        "deleted": deleted,
        "newly_skipped": newly_skipped,
        "raw_skip_marker_added": raw_skip_added,
    }


def detect_hardcoded_episode_ids(shared_script_src: str) -> dict[str, Any]:
    """Reject hardcoded episode identifiers (e.g. EP042, retro_ep07, Ep1) in shared scripts."""
    hits: list[str] = []
    try:
        tree = ast.parse(shared_script_src)
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                for m in _EPISODE_ID_RE.findall(node.value):
                    hits.append(m)
    except SyntaxError:
        hits.extend(_EPISODE_ID_RE.findall(shared_script_src))
    unique_hits = sorted(set(hits))
    return {"passed": not unique_hits, "episode_ids": unique_hits}


def evaluate_studio_pr_gate(
    base_standards: Mapping[str, Any],
    head_standards: Mapping[str, Any],
    base_test_src: str,
    head_test_src: str,
    shared_script_src: str,
    *,
    is_js_test: bool = False,
) -> dict[str, Any]:
    """Combined studio Done-Gate evaluation."""
    standards = compare_house_standards(base_standards, head_standards)
    tests = audit_qa_test_diff(base_test_src, head_test_src, is_js=is_js_test)
    episodes = detect_hardcoded_episode_ids(shared_script_src)
    return {
        "passed": standards["passed"] and tests["passed"] and episodes["passed"],
        "standards": standards,
        "tests": tests,
        "episodes": episodes,
    }


def _safe_read_regular_json(repo_root: Path, rel_path: str) -> dict[str, Any]:
    """Read a regular non-symlink JSON file contained under repo_root using O_NOFOLLOW."""
    root_resolved = repo_root.resolve()
    cand = root_resolved / rel_path
    cur = cand
    while True:
        if cur.is_symlink():
            raise ValueError(f"refusing_symlink_head_standards:{cand}")
        if cur == root_resolved:
            break
        parent = cur.parent
        if parent == cur:
            break
        cur = parent
    resolved = cand.resolve()
    if not resolved.is_relative_to(root_resolved):
        raise ValueError(f"head_standards_outside_repo:{cand}")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    fd = os.open(str(resolved), flags)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise ValueError(f"head_standards_not_regular_file:{resolved}")
        with os.fdopen(fd, "r", encoding="utf-8") as fh:
            fd = -1
            parsed = json.loads(fh.read(), parse_constant=_reject_non_finite_json)
    finally:
        if fd != -1:
            os.close(fd)
    if not isinstance(parsed, dict):
        raise ValueError("head_house_standards_not_object")
    return parsed


def _read_regular_text_no_symlink(path: Path) -> str:
    if brand_overlay_paths.has_symlink_component(path):
        raise ValueError(f"symlink_refused:{path}")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    fd = os.open(str(path), flags)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise ValueError(f"not_regular_file:{path}")
        with os.fdopen(fd, "r", encoding="utf-8") as fh:
            fd = -1
            return fh.read()
    finally:
        if fd != -1:
            os.close(fd)


def _parse_srt_max_end_s(srt_path: Path) -> float:
    text = _read_regular_text_no_symlink(srt_path)
    max_end = 0.0
    cue_count = 0
    for m in re.finditer(r"(\d{2}):(\d{2}):(\d{2})[,.](\d{3})\s*-->\s*(\d{2}):(\d{2}):(\d{2})[,.](\d{3})", text):
        start_s = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + int(m.group(3)) + int(m.group(4)) / 1000.0
        end_s = int(m.group(5)) * 3600 + int(m.group(6)) * 60 + int(m.group(7)) + int(m.group(8)) / 1000.0
        if end_s < start_s:
            raise ValueError(f"srt_inverted_cue:{start_s:.3f}>{end_s:.3f}")
        cue_count += 1
        if end_s > max_end:
            max_end = end_s
    if cue_count == 0:
        raise ValueError(f"srt_empty_or_no_cues:{srt_path}")
    return max_end


def _sha256_regular_file(path: Path) -> str:
    import hashlib

    if brand_overlay_paths.has_symlink_component(path):
        raise ValueError(f"symlink_refused:{path}")
    h = hashlib.sha256()
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    fd = os.open(str(path), flags)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise ValueError(f"not_regular_file:{path}")
        with os.fdopen(fd, "rb") as fh:
            fd = -1
            for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                h.update(chunk)
    finally:
        if fd != -1:
            os.close(fd)
    return h.hexdigest()


def verify_runtime_qa_receipt(
    media_path: str | Path,
    qa_receipt: Mapping[str, Any],
    *,
    sidecar_srt_path: str | Path | None = None,
    max_srt_drift_s: float = 2.0,
    waiver_verifier: Any | None = None,
) -> dict[str, Any]:
    """Fail-closed SHA-256 runtime QA receipt + sidecar SRT duration drift verifier."""
    errors: list[str] = []
    drift_limit = _as_finite_number(max_srt_drift_s)
    if drift_limit is None or drift_limit < 0:
        return {"ok": False, "media_sha256": "", "errors": [f"invalid_max_srt_drift_s:{max_srt_drift_s!r}"]}
    if not isinstance(qa_receipt, Mapping):
        return {"ok": False, "media_sha256": "", "errors": ["invalid_qa_receipt"]}
    if waiver_verifier is not None and not callable(waiver_verifier):
        return {"ok": False, "media_sha256": "", "errors": ["invalid_waiver_verifier"]}

    mp = Path(media_path)
    if brand_overlay_paths.has_symlink_component(mp):
        return {"ok": False, "media_sha256": "", "errors": [f"media_symlink_refused:{mp}"]}
    if not mp.exists():
        return {"ok": False, "media_sha256": "", "errors": [f"media_missing:{mp}"]}
    try:
        actual_sha = _sha256_regular_file(mp)
    except (OSError, ValueError) as exc:
        return {"ok": False, "media_sha256": "", "errors": [f"media_read_failed:{exc}"]}

    has_msha = "media_sha256" in qa_receipt
    has_sha = "sha256" in qa_receipt
    raw_msha = str(qa_receipt.get("media_sha256") or "").strip().lower() if has_msha else ""
    raw_sha = str(qa_receipt.get("sha256") or "").strip().lower() if has_sha else ""
    if has_msha and has_sha and raw_msha != raw_sha:
        errors.append("conflicting_media_sha256_fields")
        expected_sha = ""
    else:
        expected_sha = raw_msha if has_msha else raw_sha

    if not expected_sha and "conflicting_media_sha256_fields" not in errors:
        errors.append("missing_media_sha256")
    elif expected_sha:
        if not re.fullmatch(r"[0-9a-f]{64}", expected_sha):
            errors.append(f"invalid_media_sha256:{expected_sha}")
        elif expected_sha != actual_sha:
            errors.append(f"sha256_mismatch:expected={expected_sha}:actual={actual_sha}")

    waiver = qa_receipt.get("owner_waiver")
    waived_checks: set[str] = set()
    if isinstance(waiver, Mapping) and waiver_verifier is not None:
        w_sig = str(waiver.get("signature") or "").strip()
        w_sha = str(waiver.get("media_sha256") or "").strip().lower()
        w_checks = waiver.get("waived_checks")
        if (
            w_sig
            and w_sha == actual_sha
            and isinstance(w_checks, list)
            and all(isinstance(c, str) and c.strip() for c in w_checks)
            and bool(waiver_verifier(waiver, actual_sha))
        ):
            waived_checks = {c.strip() for c in w_checks}

    raw_checks = qa_receipt.get("checks")
    if not isinstance(raw_checks, list) or len(raw_checks) == 0:
        errors.append("missing_or_empty_checks")
    else:
        for idx, chk in enumerate(raw_checks):
            if not isinstance(chk, Mapping):
                errors.append(f"invalid_check_entry:{idx}")
                continue
            cname = str(chk.get("name") or "").strip() or f"unnamed_{idx}"
            status = str(chk.get("status") or "").strip().upper()
            if status == "PASS":
                continue
            if status in ("FAIL", "WAIVED") and cname in waived_checks:
                continue
            errors.append(f"failed_check:{cname}")

    if sidecar_srt_path is not None:
        sp = Path(sidecar_srt_path)
        media_dur = _as_finite_number(qa_receipt.get("media_duration_s"))
        if media_dur is None or media_dur < 0:
            errors.append("missing_or_invalid_media_duration_s")
        elif brand_overlay_paths.has_symlink_component(sp):
            errors.append(f"sidecar_srt_symlink_refused:{sp}")
        elif not sp.exists():
            errors.append(f"sidecar_srt_missing:{sp}")
        else:
            try:
                srt_dur = _parse_srt_max_end_s(sp)
            except (OSError, ValueError, UnicodeDecodeError) as exc:
                errors.append(f"sidecar_srt_invalid:{exc}")
            else:
                drift = abs(srt_dur - media_dur)
                if drift > drift_limit:
                    errors.append(f"sidecar_srt_duration_drift:{drift:.2f}s>max={drift_limit:.2f}s")
    return {"ok": not errors, "media_sha256": actual_sha, "errors": errors}


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="ChaosCut Wave SKY studio Done-Gate & QA tamper guard.")
    ap.add_argument("--payload-json", help="JSON object with evaluate_studio_pr_gate arguments")
    ap.add_argument("--base-ref", help="Git ref to load immutable base shared/house-standards.json from")
    ap.add_argument("--repo-root", type=Path, default=Path("."), help="Repository root for --base-ref mode")
    args = ap.parse_args(argv)
    if not args.payload_json and not args.base_ref:
        ap.error("Provide --payload-json or --base-ref")
    try:
        if args.base_ref and not args.payload_json:
            if brand_overlay_paths.has_symlink_component(args.repo_root / "shared/house-standards.json"):
                raise ValueError("refusing_symlink_head_standards")
            base_cfg = load_base_house_standards_from_git(args.repo_root, base_ref=args.base_ref)
            head_cfg = _safe_read_regular_json(args.repo_root, "shared/house-standards.json")
            res = compare_house_standards(base_cfg, head_cfg)
        else:
            payload = json.loads(args.payload_json, parse_constant=_reject_non_finite_json)
            if not isinstance(payload, dict):
                raise ValueError("payload_json_must_be_object")
            is_js_flag = payload.get("is_js_test", False)
            if not isinstance(is_js_flag, bool):
                raise ValueError("is_js_test_must_be_bool")
            base_std = (
                load_base_house_standards_from_git(args.repo_root, base_ref=args.base_ref)
                if args.base_ref
                else payload["base_standards"]
            )
            res = evaluate_studio_pr_gate(
                base_std,
                payload["head_standards"],
                payload["base_test_src"],
                payload["head_test_src"],
                payload["shared_script_src"],
                is_js_test=is_js_flag,
            )
    except (OSError, ValueError, TypeError, KeyError, OverflowError, subprocess.SubprocessError, json.JSONDecodeError) as exc:
        print(json.dumps({"passed": False, "error": str(exc)}, sort_keys=True, allow_nan=False), file=sys.stderr)
        return 2
    print(json.dumps(res, sort_keys=True, allow_nan=False))
    return 0 if res["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
