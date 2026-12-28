#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""production_loop.py: state, fail-triage, vN+1 planner, and checkpoint helper for the mandatory iterative loop.

Reads preflight JSON, qa_gate.sh text reports, publish_gate_report.json, and preflight-skip taint markers.
Classifies every fail strictly as own_processing (blocking) or input_limited (non-blocking warning with shoot feedback),
never loosens thresholds, writes <run-dir>/loop_state.json + markdown checkpoints, and prints a machine-readable next_action.

Exit codes: 0 = ready to advance (PROCEED_TO_RENDER_AND_QA / RUN_PUBLISH_GATE / RUN_RETROSPECTIVE / READY_FOR_NEXT_EPISODE),
1 = blocking fail, missing preflight evidence, or preflight-skip taint (FIX_AND_RERENDER), 2 = usage / unreadable input.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
from pathlib import Path
from typing import Any

SCHEMA = "chaoscut/production-loop-state/v1"
INHERITED_STATUSES = ("resolved", "carried", "open", "na")
EPISODE_START_STAGES = frozenset({"init", "episode-start", "episode_start", "pre-render", "pre_render"})
FAIL_RE = re.compile(r"^FAIL\s+([^\s:]+):?\s*(.*)$")
WARN_IL_RE = re.compile(r"^WARN\s+([^\s:]+)\s+.*(?:INPUT-LIMITED|RESHOOT_FLAG)(.*)$", re.IGNORECASE)
STATUS_PREFIX_RE = re.compile(r"^\[(resolved|carried|open|na)\]\s*(.*)$", re.IGNORECASE)
LICENCE_OPEN_RE = re.compile(r"\b(?:TODO|FIXME|TBD|FILL|PENDING|UNVERIFIED|MISSING|OPEN(?!\s*-?\s*source\b))\b|^\s*[-*]\s*\[\s\]", re.IGNORECASE)
LICENCE_CLEAR_RE = re.compile(r"\b(?:zero|no)\s+(?:open|pending|unresolved|unverified|missing)\b", re.IGNORECASE)
VRAM_THERMAL_RE = re.compile(
    r"\b(?:vram|cuda\s+(?:error:\s*)?out\s+of\s+memory|out\s+of\s+memory|oom|thermal|overheat\w*|temperatures?|gpusched|gpuwatch|fan\s+fail\w*)\b|\btemp\s*(?:>=|>|=\s*-?\d)",
    re.IGNORECASE,
)


def classify_abort_hint(blocking_fails: list[dict[str, str]]) -> tuple[str | None, str | None]:
    """Classify VRAM/thermal/scheduler preflight aborts with concrete operator recovery guidance."""
    for f in blocking_fails:
        blob = f"{f.get('check', '')} {f.get('detail', '')}"
        if VRAM_THERMAL_RE.search(blob):
            return (
                "vram_or_thermal",
                "Wait for GPU/thermal recovery, serialize via `gpusched run`, and re-run `python3 shared/scripts/workstation_preflight.py` before retrying.",
            )
    return (None, None)


def _now_iso() -> str:
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def _read_json(path: Path, label: str) -> dict[str, Any]:
    if not path.is_file():
        raise ValueError(f"{label} file not found: {path}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"unreadable {label} JSON ({path}): {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError(f"{label} JSON must be an object: {path}")
    return data


def load_state(path: Path) -> dict[str, Any]:
    if path.is_file():
        return _read_json(path, "state")
    return {
        "schema": SCHEMA,
        "version": 1,
        "stage": "init",
        "job_ids": [],
        "deviations": [],
        "blocking_fails": [],
        "abort_category": None,
        "operator_hint": None,
        "input_limited_warnings": [],
        "tainted": False,
        "preflight_passed": False,
        "publish_passed": False,
        "retro_done": False,
        "retro_yaml": None,
        "next_action": "RUN_PREFLIGHT_AND_RENDER",
        "next_version_plan": None,
        "root_causes": [],
        "queue_paused": False,
        "pause_after": False,
        "pause_reason": None,
        "inherited_open_items": None,
        "history": [],
    }


def _extract_status_and_summary(raw: str, default_status: str) -> tuple[str, str]:
    txt = raw.strip()
    m = STATUS_PREFIX_RE.match(txt)
    if m:
        return m.group(1).lower(), m.group(2).strip()
    return default_status, txt


def _read_retro_open_items(path: Path, default_status: str) -> list[dict[str, str]]:
    if not path.is_file():
        raise ValueError(f"prev_retro file not found: {path}")
    import yaml

    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise ValueError(f"unreadable prev_retro YAML ({path}): {exc}") from exc
    if data is None:
        return []
    if not isinstance(data, dict):
        raise ValueError(f"prev_retro YAML must be a mapping: {path}")

    items: list[dict[str, str]] = []
    for section, key in (("failed", None), ("open_items", None), ("qa_misses", "caught"), ("lessons", "lesson")):
        rows = data.get(section)
        if not isinstance(rows, list):
            continue
        for idx, row in enumerate(rows, 1):
            explicit_status = None
            if isinstance(row, dict):
                st = str(row.get("status") or "").strip().lower()
                if st in INHERITED_STATUSES:
                    explicit_status = st
                raw_txt = str(row.get(key) if key else (row.get("summary") or row.get("item") or row.get("detail") or "")).strip()
                if section == "qa_misses" and row.get("missed_by"):
                    raw_txt = f"{raw_txt} (missed_by: {row['missed_by']})".strip()
                if section == "lessons" and row.get("target"):
                    raw_txt = f"{raw_txt} (target: {row['target']})".strip()
            else:
                raw_txt = str(row).strip()
            if not raw_txt:
                continue
            status, summary = _extract_status_and_summary(raw_txt, explicit_status or default_status)
            items.append({
                "id": f"retro:{section}:{idx}",
                "source": "retrospective",
                "source_file": str(path),
                "summary": summary,
                "status": status,
            })

    prov = data.get("provisional")
    if isinstance(prov, list):
        for idx, row in enumerate(prov, 1):
            if not isinstance(row, dict):
                continue
            p_status = str(row.get("status") or "").strip().lower()
            if p_status in ("retune", "promote", "open"):
                pkey = str(row.get("key") or idx).strip()
                ev = str(row.get("evidence") or "").strip()
                items.append({
                    "id": f"retro:provisional:{pkey}",
                    "source": "retrospective",
                    "source_file": str(path),
                    "summary": f"provisional '{pkey}' ({p_status}): {ev}".strip(),
                    "status": default_status,
                })
    return items


def _read_checkpoint_open_items(path: Path, default_status: str) -> list[dict[str, str]]:
    if not path.is_file():
        raise ValueError(f"prev_checkpoint file not found: {path}")
    items: list[dict[str, str]] = []
    if path.suffix.lower() == ".json":
        state = _read_json(path, "prev_checkpoint")
        for idx, f in enumerate(state.get("blocking_fails") or [], 1):
            if isinstance(f, dict):
                items.append({
                    "id": f"checkpoint:blocking:{idx}",
                    "source": "checkpoint",
                    "source_file": str(path),
                    "summary": f"[{f.get('source', 'gate')}] {f.get('check', '')}: {f.get('detail', '')}".strip(),
                    "status": default_status,
                })
        for idx, w in enumerate(state.get("input_limited_warnings") or [], 1):
            if isinstance(w, dict):
                items.append({
                    "id": f"checkpoint:input_limited:{idx}",
                    "source": "checkpoint",
                    "source_file": str(path),
                    "summary": f"[{w.get('source', 'gate')}] {w.get('check', '')}: {w.get('detail', '')}".strip(),
                    "status": default_status,
                })
        for idx, d in enumerate(state.get("deviations") or [], 1):
            if str(d).strip():
                items.append({
                    "id": f"checkpoint:deviation:{idx}",
                    "source": "checkpoint",
                    "source_file": str(path),
                    "summary": str(d).strip(),
                    "status": default_status,
                })
        for idx, oi in enumerate(state.get("open_items") or [], 1):
            if isinstance(oi, dict):
                st = str(oi.get("status") or "").strip().lower()
                st = st if st in INHERITED_STATUSES else default_status
                txt = str(oi.get("summary") or oi.get("detail") or "").strip()
            else:
                st, txt = _extract_status_and_summary(str(oi), default_status)
            if txt:
                items.append({
                    "id": f"checkpoint:open:{idx}",
                    "source": "checkpoint",
                    "source_file": str(path),
                    "summary": txt,
                    "status": st,
                })
        return items

    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError as exc:
        raise ValueError(f"unreadable prev_checkpoint ({path}): {exc}") from exc

    active_section: str | None = None
    counts: dict[str, int] = {}
    for raw in lines:
        stripped = raw.strip()
        if not stripped:
            continue
        low = stripped.lower()
        if stripped.startswith(("- ", "## ", "# ")) and not raw.startswith(("  -", "    -")):
            if "blocking fails" in low:
                active_section = "blocking"
            elif "input-limited warnings" in low:
                active_section = "input_limited"
            elif "run-local deviations" in low:
                active_section = "deviation"
            elif "open items" in low:
                active_section = "open"
            else:
                active_section = None
            continue
        if active_section and raw.lstrip().startswith(("- ", "* ")):
            bullet = raw.lstrip()[2:].strip()
            if not bullet or bullet.lower() == "none":
                continue
            status, summary = _extract_status_and_summary(bullet, default_status)
            if not summary:
                continue
            counts[active_section] = counts.get(active_section, 0) + 1
            items.append({
                "id": f"checkpoint:{active_section}:{counts[active_section]}",
                "source": "checkpoint",
                "source_file": str(path),
                "summary": summary,
                "status": status,
            })
    return items


def _read_licences_open_items(path: Path, default_status: str) -> list[dict[str, str]]:
    if not path.is_file():
        raise ValueError(f"prev_licences file not found: {path}")
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError as exc:
        raise ValueError(f"unreadable prev_licences ({path}): {exc}") from exc

    items: list[dict[str, str]] = []
    in_open_heading = False
    for raw in lines:
        stripped = raw.strip()
        if not stripped:
            continue
        if stripped.startswith("#"):
            low = re.sub(r"\bopen[\s-]+source\b", "", stripped.lower())
            in_open_heading = any(k in low for k in ("open", "pending", "todo", "unresolved", "missing"))
            continue
        remainder = LICENCE_CLEAR_RE.sub("", stripped)
        if LICENCE_CLEAR_RE.search(stripped) and not LICENCE_OPEN_RE.search(remainder):
            continue
        is_bullet = stripped.startswith(("- ", "* ")) or bool(re.match(r"^\d+\.\s+", stripped))
        if in_open_heading and is_bullet:
            body = re.sub(r"^(?:[-*]|\d+\.)\s+", "", stripped).strip()
            if body.lower() not in ("none", "n/a", "na"):
                status, summary = _extract_status_and_summary(body, default_status)
                items.append({
                    "id": f"licences:open:{len(items) + 1}",
                    "source": "licences",
                    "source_file": str(path),
                    "summary": summary,
                    "status": status,
                })
        elif LICENCE_OPEN_RE.search(stripped):
            body = re.sub(r"^(?:[-*]|\d+\.)\s+", "", stripped).strip()
            body = re.sub(r"^\[\s\]\s*", "", body).strip()
            status, summary = _extract_status_and_summary(body, default_status)
            items.append({
                "id": f"licences:open:{len(items) + 1}",
                "source": "licences",
                "source_file": str(path),
                "summary": summary,
                "status": status,
            })
    return items


def read_inherited_open_items(
    *,
    prev_retro: Path | None = None,
    prev_checkpoint: Path | None = None,
    prev_licences: Path | None = None,
    default_status: str = "open",
    status_overrides: dict[str, str] | None = None,
    no_previous_episode: bool = False,
) -> dict[str, Any]:
    """Read open items from previous episode retro, checkpoint, and licences into a recorded structure."""
    if default_status not in INHERITED_STATUSES:
        raise ValueError(f"invalid default_status '{default_status}' (expected one of {INHERITED_STATUSES})")
    if not any((prev_retro, prev_checkpoint, prev_licences, no_previous_episode)):
        raise ValueError("inherit-open-items requires at least one of --prev-retro, --prev-checkpoint, --prev-licences, or --no-previous-episode")
    items: list[dict[str, str]] = []
    if prev_retro is not None:
        items.extend(_read_retro_open_items(prev_retro, default_status))
    if prev_checkpoint is not None:
        items.extend(_read_checkpoint_open_items(prev_checkpoint, default_status))
    if prev_licences is not None:
        items.extend(_read_licences_open_items(prev_licences, default_status))

    if status_overrides:
        by_id = {it["id"]: it for it in items}
        for item_id, st in status_overrides.items():
            if st not in INHERITED_STATUSES:
                raise ValueError(f"invalid status '{st}' for '{item_id}' (expected one of {INHERITED_STATUSES})")
            if item_id not in by_id:
                raise ValueError(f"status override references unknown inherited item id '{item_id}'")
            by_id[item_id]["status"] = st

    if not items:
        summary = (
            "no previous episode (--no-previous-episode)"
            if no_previous_episode
            else "no open items found in supplied previous episode sources"
        )
        items.append({"id": "inherited:none", "source": "none", "source_file": "", "summary": summary, "status": "na"})

    return {
        "recorded": True,
        "recorded_at": _now_iso(),
        "no_previous_episode": bool(no_previous_episode),
        "sources": {
            "prev_retro": str(prev_retro) if prev_retro else None,
            "prev_checkpoint": str(prev_checkpoint) if prev_checkpoint else None,
            "prev_licences": str(prev_licences) if prev_licences else None,
        },
        "items": items,
    }


def validate_inherited_open_items(state: dict[str, Any]) -> tuple[bool, str]:
    """Fail closed unless inherited_open_items is recorded with non-empty items and valid statuses."""
    rec = state.get("inherited_open_items")
    if not isinstance(rec, dict) or rec.get("recorded") is not True:
        return False, "inherited_open_items step omitted (run production_loop.py inherit-open-items before pre-render)"
    items = rec.get("items")
    if not isinstance(items, list) or not items:
        return False, "inherited_open_items.items is empty (record items or explicit status=na entry)"
    for idx, it in enumerate(items, 1):
        if not isinstance(it, dict):
            return False, f"inherited_open_items.items[{idx}] must be an object"
        st = str(it.get("status") or "").strip().lower()
        if st not in INHERITED_STATUSES:
            return False, f"inherited_open_items.items[{idx}] has invalid status '{st}' (expected {INHERITED_STATUSES})"
        if not str(it.get("summary") or it.get("detail") or it.get("text") or "").strip():
            return False, f"inherited_open_items.items[{idx}] missing non-empty summary"
    return True, f"{len(items)} item(s) recorded"


def parse_preflight(path: Path) -> tuple[list[dict[str, str]], bool]:
    rep = _read_json(path, "preflight")
    if rep.get("non_deliverable"):
        return [{"source": "preflight", "check": "non_deliverable", "detail": "preflight report is marked non_deliverable (partial run or skipped sub-check)"}], False
    if rep.get("ok") is True:
        return [], True
    fails: list[dict[str, str]] = []
    for key in ("geometry", "paired_stills", "vbv_probe"):
        sec = rep.get(key)
        if isinstance(sec, dict) and sec.get("ok") is False:
            fails.append({"source": "preflight", "check": key, "detail": str(sec.get("error") or sec.get("failed") or "preflight check failed")})
    errs = rep.get("errors")
    if isinstance(errs, list) and errs:
        for e in errs:
            fails.append({"source": "preflight", "check": "preflight", "detail": str(e)})
    elif not fails:
        fails.append({"source": "preflight", "check": "preflight", "detail": str(rep.get("error") or "preflight ok=false")})
    return fails, False


def parse_qa_report(path: Path) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    if not path.is_file():
        raise ValueError(f"qa_report file not found: {path}")
    own_fails: list[dict[str, str]] = []
    il_warns: list[dict[str, str]] = []
    recognized = 0
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if line.startswith(("PASS ", "FAIL ", "WARN ", "NOTE ", "NEXT_ACTION:", "I=")):
            recognized += 1
        m_fail = FAIL_RE.match(line)
        if m_fail:
            own_fails.append({"source": "qa_gate", "check": m_fail.group(1), "detail": m_fail.group(2).strip()})
            continue
        m_il = WARN_IL_RE.match(line)
        if m_il:
            il_warns.append({"source": "qa_gate", "check": m_il.group(1), "detail": line})
    if recognized == 0:
        raise ValueError(f"qa_report has no recognized gate lines: {path}")
    return own_fails, il_warns


def parse_publish_report(path: Path) -> tuple[list[dict[str, str]], bool]:
    rep = _read_json(path, "publish_report")
    fails = [
        {"source": "publish_gate", "check": str(r.get("id", "unknown")), "detail": str(r.get("msg", ""))}
        for r in rep.get("results", [])
        if isinstance(r, dict) and r.get("status") == "FAIL"
    ]
    return fails, (rep.get("verdict") == "PASS" and not fails)


def check_taint(final_path: Path | None) -> dict[str, str] | None:
    if not final_path:
        return None
    marker = Path(f"{final_path}.preflight_skipped.json")
    if marker.is_file():
        return {"source": "render_short", "check": "preflight_skipped", "detail": f"non-deliverable taint marker present: {marker.name}"}
    return None


def build_next_version_plan(version: int, blocking_fails: list[dict[str, str]]) -> dict[str, Any]:
    return {
        "target_version": f"v{version + 1}",
        "protocol": [
            "Isolate root cause with a single-variable probe on the existing raw plate before full re-render.",
            "Verify the fix across the full clip, never a single frame.",
            "Keep thresholds unchanged; re-run full preflight and render without SKIP_PREFLIGHT.",
        ],
        "items": [
            {"check": f"{f['source']}.{f['check']}", "detail": f["detail"], "action": "diagnose_root_cause_and_fix"}
            for f in blocking_fails
        ],
    }


def write_checkpoint(checkpoint_dir: Path, state: dict[str, Any]) -> Path:
    checkpoint_dir.mkdir(parents=True, exist_ok=True)
    slug = re.sub(r"[^A-Za-z0-9._-]+", "-", str(state.get("stage", "stage"))).strip("-") or "stage"
    cp = checkpoint_dir / f"checkpoint-{slug}-v{state['version']}.md"
    lines = [
        f"# Checkpoint: {state['stage']} (v{state['version']})",
        f"- Updated: {state['updated_at']}",
        f"- Next action: `{state['next_action']}`",
        f"- Tainted (SKIP_PREFLIGHT): {state['tainted']}",
        f"- Job IDs: {', '.join(state['job_ids']) or 'none'}",
        f"- Blocking fails ({len(state['blocking_fails'])}):",
    ]
    for f in state["blocking_fails"]:
        lines.append(f"  - [{f['source']}] {f['check']}: {f['detail']}")
    lines.append(f"- INPUT-LIMITED warnings ({len(state['input_limited_warnings'])}):")
    for w in state["input_limited_warnings"]:
        lines.append(f"  - [{w['source']}] {w['check']}: {w['detail']}")
    if state["deviations"]:
        lines.append("- Run-local deviations:")
        for d in state["deviations"]:
            lines.append(f"  - {d}")
    if state.get("root_causes"):
        lines.append("- Root causes recorded:")
        for rc in state["root_causes"]:
            lines.append(f"  - v{rc.get('version')}: {rc.get('root_cause')}")
    if state.get("queue_paused") or state.get("pause_after"):
        lines.append(f"- Queue paused: queue_paused={bool(state.get('queue_paused'))}, pause_after={bool(state.get('pause_after'))}"
                     + (f" ({state.get('pause_reason')})" if state.get("pause_reason") else ""))
    if state.get("operator_hint"):
        lines.append(f"- Abort category: `{state.get('abort_category')}` -> {state['operator_hint']}")
    inh = state.get("inherited_open_items")
    if isinstance(inh, dict) and inh.get("recorded") is True:
        inh_items = inh.get("items") if isinstance(inh.get("items"), list) else []
        lines.append(f"- Inherited open items ({len(inh_items)}):")
        for it in inh_items:
            if isinstance(it, dict):
                lines.append(f"  - [{it.get('status', 'open')}] ({it.get('id', '?')}, {it.get('source', '?')}) {it.get('summary', '')}")
    if state.get("defect_attempts"):
        lines.append("- Defect attempts: " + ", ".join(f"{k}={v}" for k, v in sorted(state["defect_attempts"].items())))
    if state.get("defect_budget_exceeded"):
        lines.append("- Defect time budget exceeded: " + ", ".join(state["defect_budget_exceeded"]))
    if state.get("next_action") == "EDITORIAL_COVER":
        lines.append("- Next action is an editorial cover (cutaway, layout hide, or overlay), not another technical retry.")
    if state.get("next_version_plan"):
        lines.append(f"- Next version plan: `{state['next_version_plan'].get('target_version', '?')}` (fix all blocking fails above)")
    cp.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return cp


def cmd_triage(args: argparse.Namespace) -> int:
    state_path = Path(args.state)
    try:
        state = load_state(state_path)
        pf_fails, pf_ok = parse_preflight(Path(args.preflight)) if args.preflight else ([], False)
        qa_fails, il_warns = parse_qa_report(Path(args.qa_report)) if args.qa_report else ([], [])
        pub_fails, pub_passed = parse_publish_report(Path(args.publish_report)) if args.publish_report else ([], False)
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    taint = check_taint(Path(args.final) if args.final else None)
    if not any([args.preflight, args.qa_report, args.publish_report, taint]):
        print("ERROR: triage requires at least one gate report (--preflight, --qa-report, or --publish-report)", file=sys.stderr)
        return 2

    version = args.version if args.version is not None else int(state.get("version", 1))
    prev_version = int(state.get("version", 1))
    root_cause = (args.root_cause or "").strip()
    retry_after_fail = bool(state.get("blocking_fails")) and (version > prev_version or str(state.get("next_action", "")) == "FIX_AND_RERENDER")
    if retry_after_fail and not root_cause:
        print(f"ERROR: retry after blocking fails in v{prev_version} requires --root-cause "
              "(what caused each blocking fail, found by a single-variable probe) before re-render", file=sys.stderr)
        return 2
    recorded_jobs = sorted(set(state.get("job_ids", [])) | {j.strip() for j in (args.job_id or []) if j.strip()})
    preflight_passed = pf_ok if args.preflight else (bool(state.get("preflight_passed")) and version == int(state.get("version", 1)))
    blocking = pf_fails + qa_fails + pub_fails + ([taint] if taint else [])
    if args.qa_report and not qa_fails and not preflight_passed and not taint:
        blocking.append({"source": "preflight", "check": "missing_preflight_evidence", "detail": "QA report supplied without passing preflight evidence for this version"})
    effective_stage = str(args.stage or state.get("stage", "triage")).strip().lower()
    if effective_stage in EPISODE_START_STAGES or getattr(args, "require_inherited_open_items", False):
        inh_ok, inh_detail = validate_inherited_open_items(state)
        if not inh_ok:
            blocking.append({"source": "production_loop", "check": "inherited_open_items", "detail": inh_detail})

    defect_attempts = dict(state.get("defect_attempts") or {})
    defect_started = dict(state.get("defect_started_at") or {})
    retry_cap = 2
    budget_min = 60.0
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import house_standards
        retry_cap = int(house_standards.get("production_loop.defect_retry_cap"))
        budget_min = float(house_standards.get("production_loop.defect_budget_min"))
    except Exception:
        pass
    editorial = []
    over_budget = []
    now = dt.datetime.now(dt.timezone.utc)
    if blocking:
        for item in blocking:
            key = str(item.get("check") or "unknown")
            defect_attempts[key] = int(defect_attempts.get(key, 0)) + 1
            defect_started.setdefault(key, now.isoformat())
            if defect_attempts[key] >= retry_cap:
                editorial.append(key)
            started = defect_started.get(key)
            if started:
                try:
                    elapsed_min = (now - dt.datetime.fromisoformat(started)).total_seconds() / 60.0
                except ValueError:
                    elapsed_min = 0.0
                if elapsed_min > budget_min:
                    over_budget.append(key)
                    if key not in editorial:
                        editorial.append(key)
        if editorial:
            next_action = "EDITORIAL_COVER"
        else:
            next_action = "FIX_AND_RERENDER"
        plan = build_next_version_plan(version, blocking)
        if editorial:
            plan = dict(plan or {})
            plan["editorial_cover"] = editorial
            plan["reason"] = "defect retry cap reached; cover the span instead of another technical fix"
    elif pub_passed and not state.get("retro_done"):
        next_action = "RUN_RETROSPECTIVE"
        plan = None
    elif pub_passed and state.get("retro_done"):
        next_action = "QUEUE_PAUSED" if (state.get("queue_paused") or state.get("pause_after")) else "READY_FOR_NEXT_EPISODE"
        plan = None
    elif args.qa_report and preflight_passed:
        next_action = "RUN_PUBLISH_GATE"
        plan = None
    else:
        next_action = "PROCEED_TO_RENDER_AND_QA"
        plan = None

    root_causes = list(state.get("root_causes", []))
    if root_cause:
        root_causes.append({"version": version, "root_cause": root_cause, "at": _now_iso()})
    deviations = list(dict.fromkeys(state.get("deviations", []) + (args.deviation or [])))
    if not recorded_jobs:
        deviations = list(dict.fromkeys(deviations + ["no scheduler job id recorded (pass --job-id <gpusched id>)"]))
    abort_category, operator_hint = classify_abort_hint(blocking) if blocking else (None, None)
    state.update({
        "schema": SCHEMA,
        "version": version,
        "stage": args.stage or state.get("stage", "triage"),
        "updated_at": _now_iso(),
        "job_ids": recorded_jobs,
        "deviations": deviations,
        "root_causes": root_causes,
        "blocking_fails": blocking,
        "abort_category": abort_category,
        "operator_hint": operator_hint,
        "input_limited_warnings": il_warns,
        "tainted": bool(taint),
        "preflight_passed": bool(preflight_passed and not taint),
        "publish_passed": bool(pub_passed and not blocking),
        "next_action": next_action,
        "next_version_plan": plan,
        "defect_attempts": defect_attempts,
        "defect_started_at": defect_started,
        "defect_budget_exceeded": over_budget,
    })
    state.setdefault("history", []).append({
        "at": state["updated_at"], "version": version, "stage": state["stage"],
        "blocking": len(blocking), "input_limited": len(il_warns), "next_action": next_action,
    })
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")

    cp_path = write_checkpoint(Path(args.checkpoint_dir), state) if args.checkpoint_dir else None
    out = {"ok": not blocking, "version": f"v{version}", "next_action": next_action,
           "abort_category": abort_category, "operator_hint": operator_hint,
           "blocking_count": len(blocking), "input_limited_count": len(il_warns),
           "tainted": bool(taint), "state_file": str(state_path),
           "checkpoint_file": str(cp_path) if cp_path else None, "next_version_plan": plan}
    summary_line = f"NEXT_ACTION: {next_action} (v{version}, blocking={len(blocking)}, input_limited={len(il_warns)})"
    if operator_hint:
        summary_line += f" | HINT [{abort_category}]: {operator_hint}"
    print(json.dumps(out, indent=2) if args.json else summary_line)
    return 1 if blocking else 0


def cmd_resume(args: argparse.Namespace) -> int:
    state_path = Path(args.state)
    try:
        state = _read_json(state_path, "state")
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(state, indent=2) if args.json else f"RESUME v{state['version']} stage={state['stage']} NEXT_ACTION: {state['next_action']} (blocking={len(state['blocking_fails'])})")
    return 1 if state.get("blocking_fails") else 0


def cmd_mark_retro(args: argparse.Namespace) -> int:
    state_path = Path(args.state)
    retro_path = Path(args.retro_yaml)
    if not state_path.is_file() or not retro_path.is_file():
        print("ERROR: state file and retro YAML must both exist", file=sys.stderr)
        return 2
    try:
        state = _read_json(state_path, "state")
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    state["retro_done"] = True
    state["retro_yaml"] = str(retro_path)
    state["updated_at"] = _now_iso()
    if state.get("publish_passed") and not state.get("blocking_fails"):
        state["next_action"] = "QUEUE_PAUSED" if (state.get("queue_paused") or state.get("pause_after")) else "READY_FOR_NEXT_EPISODE"
    state_path.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
    print(f"NEXT_ACTION: {state['next_action']} (retro recorded: {retro_path.name})")
    return 0


def _load_existing(path: Path) -> dict[str, Any]:
    return _read_json(path, "state")


def cmd_pause(args: argparse.Namespace) -> int:
    """Owner pause of the sequential episode queue (G4)."""
    state_path = Path(args.state)
    try:
        state = load_state(state_path) if not state_path.is_file() else _load_existing(state_path)
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    if args.after:
        state["pause_after"] = True
    else:
        state["queue_paused"] = True
    state["pause_reason"] = (args.reason or "").strip() or None
    state["updated_at"] = _now_iso()
    if state.get("next_action") == "READY_FOR_NEXT_EPISODE":
        state["next_action"] = "QUEUE_PAUSED"
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
    print(f"QUEUE_PAUSED ({'after current episode' if args.after else 'now'})")
    return 0


def cmd_unpause(args: argparse.Namespace) -> int:
    state_path = Path(args.state)
    try:
        state = _load_existing(state_path)
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    state["queue_paused"] = False
    state["pause_after"] = False
    state["pause_reason"] = None
    state["updated_at"] = _now_iso()
    if state.get("next_action") == "QUEUE_PAUSED" and state.get("publish_passed") and state.get("retro_done") and not state.get("blocking_fails"):
        state["next_action"] = "READY_FOR_NEXT_EPISODE"
    state_path.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
    print(f"QUEUE_RESUMED (next_action={state.get('next_action')})")
    return 0


def cmd_can_start_next(args: argparse.Namespace) -> int:
    """A11/G4: the next episode may start only after the previous one passed, its retro is done, and the queue is not paused."""
    try:
        state = _load_existing(Path(args.prev_state))
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    reasons: list[str] = []
    if state.get("queue_paused"):
        reasons.append("queue paused by owner (queue_paused)")
    if state.get("pause_after"):
        reasons.append("owner asked to pause after the current episode (pause_after)")
    if state.get("blocking_fails"):
        reasons.append(f"previous episode still has {len(state['blocking_fails'])} blocking fail(s)")
    if not state.get("publish_passed"):
        reasons.append("previous episode has not passed the publish gate")
    if not state.get("retro_done"):
        reasons.append("previous episode retrospective not done (mark-retro)")
    ok = not reasons
    out = {"ok": ok, "next_action": "START_NEXT_EPISODE" if ok else "DO_NOT_START_NEXT_EPISODE", "reasons": reasons}
    print(json.dumps(out, indent=2) if args.json else f"{out['next_action']}" + ("" if ok else ": " + "; ".join(reasons)))
    return 0 if ok else 1


def _timing_keys() -> dict[str, float]:
    hs = Path(__file__).resolve().parents[1] / "house-standards.json"
    data = json.loads(hs.read_text(encoding="utf-8"))
    t = data.get("production_loop", {}).get("run_timing_min", {})
    need = ("stage_cap", "wrap_up", "hard_kill")
    missing = [k for k in need if not isinstance(t.get(k), (int, float))]
    if missing:
        raise ValueError(f"house key production_loop.run_timing_min missing {missing}")
    return {k: float(t[k]) for k in need}


def cmd_check_timing(args: argparse.Namespace) -> int:
    """D1: run timing from house keys production_loop.run_timing_min (stage cap, wrap-up, hard kill)."""
    try:
        t = _timing_keys()
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    e = float(args.elapsed_min)
    if e >= t["hard_kill"]:
        verdict, rc = "KILLED_WRITE_CHECKPOINT_BEFORE_KILL", 1
    elif e >= t["stage_cap"]:
        verdict, rc = "STAGE_CAP_REACHED_STOP", 1
    elif e >= t["wrap_up"]:
        verdict, rc = "WRAP_UP_WRITE_CHECKPOINT", 0
    else:
        verdict, rc = "CONTINUE", 0
    out = {"verdict": verdict, "elapsed_min": e, "run_timing_min": t}
    print(json.dumps(out) if args.json else f"{verdict} (elapsed {e:g} min; wrap {t['wrap_up']:g}, cap {t['stage_cap']:g}, kill {t['hard_kill']:g})")
    return rc


def cmd_inherit_open_items(args: argparse.Namespace) -> int:
    """Consume previous episode retro/checkpoint/licences open items and record statuses in loop state and checkpoint."""
    state_path = Path(args.state)
    overrides: dict[str, str] = {}
    for entry in args.status or []:
        if "=" not in entry:
            print(f"ERROR: invalid --status '{entry}' (expected ID=STATUS)", file=sys.stderr)
            return 2
        item_id, st = entry.split("=", 1)
        overrides[item_id.strip()] = st.strip().lower()
    try:
        state = load_state(state_path)
        record = read_inherited_open_items(
            prev_retro=Path(args.prev_retro) if args.prev_retro else None,
            prev_checkpoint=Path(args.prev_checkpoint) if args.prev_checkpoint else None,
            prev_licences=Path(args.prev_licences) if args.prev_licences else None,
            default_status=str(args.default_status).strip().lower(),
            status_overrides=overrides,
            no_previous_episode=bool(args.no_previous_episode),
        )
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    state["inherited_open_items"] = record
    if state.get("stage") == "init":
        state["stage"] = args.stage or "episode-start"
    elif args.stage:
        state["stage"] = args.stage
    state["updated_at"] = _now_iso()
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
    if args.out_json:
        out_p = Path(args.out_json)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(json.dumps({"inherited_open_items": record}, indent=2) + "\n", encoding="utf-8")
    cp_path = write_checkpoint(Path(args.checkpoint_dir), state) if args.checkpoint_dir else None
    counts = {st: sum(1 for it in record["items"] if it["status"] == st) for st in INHERITED_STATUSES}
    out = {
        "ok": True,
        "item_count": len(record["items"]),
        "status_counts": counts,
        "state_file": str(state_path),
        "out_json": str(args.out_json) if args.out_json else None,
        "checkpoint_file": str(cp_path) if cp_path else None,
        "inherited_open_items": record,
    }
    print(json.dumps(out, indent=2) if args.json else f"INHERITED_OPEN_ITEMS: {len(record['items'])} recorded ({counts})")
    return 0


def cmd_check_inherited(args: argparse.Namespace) -> int:
    """Fail closed if inherited_open_items was omitted or invalid in loop state / standalone JSON."""
    try:
        data = _read_json(Path(args.state), "state")
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    ok, detail = validate_inherited_open_items(data)
    out = {"ok": ok, "detail": detail}
    print(json.dumps(out, indent=2) if args.json else f"{'PASS' if ok else 'FAIL'} inherited_open_items: {detail}")
    return 0 if ok else 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Iterative production loop state, triage, and checkpoint helper.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p_tr = sub.add_parser("triage")
    p_tr.add_argument("--state", required=True)
    p_tr.add_argument("--stage", default="triage")
    p_tr.add_argument("--version", type=int, default=None)
    p_tr.add_argument("--final", default=None)
    p_tr.add_argument("--preflight", default=None)
    p_tr.add_argument("--qa-report", default=None)
    p_tr.add_argument("--publish-report", default=None)
    p_tr.add_argument("--checkpoint-dir", default=None)
    p_tr.add_argument("--job-id", action="append", default=[])
    p_tr.add_argument("--root-cause", default=None, help="root cause found before retrying vN+1 (required when version advances after blocking fails)")
    p_tr.add_argument("--deviation", action="append", default=[])
    p_tr.add_argument("--require-inherited-open-items", action="store_true")
    p_tr.add_argument("--json", action="store_true")
    p_tr.set_defaults(func=cmd_triage)

    p_in = sub.add_parser("inherit-open-items", help="read previous episode retro/checkpoint/licences open items into new state/checkpoint")
    p_in.add_argument("--state", required=True)
    p_in.add_argument("--stage", default=None)
    p_in.add_argument("--prev-retro", default=None)
    p_in.add_argument("--prev-checkpoint", default=None)
    p_in.add_argument("--prev-licences", default=None)
    p_in.add_argument("--no-previous-episode", action="store_true")
    p_in.add_argument("--default-status", choices=INHERITED_STATUSES, default="open")
    p_in.add_argument("--status", action="append", default=[], help="override item status: ID=resolved|carried|open|na")
    p_in.add_argument("--checkpoint-dir", default=None)
    p_in.add_argument("--out-json", default=None)
    p_in.add_argument("--json", action="store_true")
    p_in.set_defaults(func=cmd_inherit_open_items)

    p_ci = sub.add_parser("check-inherited", help="exit 0 only if inherited_open_items is recorded with valid statuses")
    p_ci.add_argument("--state", required=True)
    p_ci.add_argument("--json", action="store_true")
    p_ci.set_defaults(func=cmd_check_inherited)

    p_rs = sub.add_parser("resume")
    p_rs.add_argument("--state", required=True)
    p_rs.add_argument("--json", action="store_true")
    p_rs.set_defaults(func=cmd_resume)

    p_mr = sub.add_parser("mark-retro")
    p_mr.add_argument("--state", required=True)
    p_mr.add_argument("--retro-yaml", required=True)
    p_mr.set_defaults(func=cmd_mark_retro)
    p_pa = sub.add_parser("pause", help="owner pause of the sequential episode queue")
    p_pa.add_argument("--state", required=True)
    p_pa.add_argument("--after", action="store_true", help="pause after the current episode finishes")
    p_pa.add_argument("--reason", default=None)
    p_pa.set_defaults(func=cmd_pause)

    p_un = sub.add_parser("unpause")
    p_un.add_argument("--state", required=True)
    p_un.set_defaults(func=cmd_unpause)

    p_cn = sub.add_parser("can-start-next", help="exit 0 only if previous episode passed, retro done, and queue not paused")
    p_cn.add_argument("--prev-state", required=True)
    p_cn.add_argument("--json", action="store_true")
    p_cn.set_defaults(func=cmd_can_start_next)

    p_ct = sub.add_parser("check-timing", help="compare elapsed minutes against house run-timing keys")
    p_ct.add_argument("--elapsed-min", type=float, required=True)
    p_ct.add_argument("--json", action="store_true")
    p_ct.set_defaults(func=cmd_check_timing)
    args = ap.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
