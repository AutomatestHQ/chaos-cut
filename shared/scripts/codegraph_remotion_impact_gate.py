#!/usr/bin/env python3
"""Clean-room cross-language Remotion, Brand Registry, and audio-stage impact gate.

Builds a dependency graph across Remotion `.tsx`/`.ts` modules, brand/standards JSON
registries (`registry.json`, `house-standards.json`, `brand.json`), and Python
audio/caption/OTIO stage scripts using only the Python standard library.

Security & resilience properties:
  - Uses `O_NOFOLLOW`, `O_NONBLOCK`, `O_CLOEXEC`, and `stat.S_ISREG` before reading
    to prevent symlink traversal (CWE-59) and FIFO hangs.
  - Skips generated directories (`out`, `build`, `node_modules`, `.git`), logs symlinked
    and unreadable directories via `os.walk(..., onerror=...)`, and degrades
    `completeness` whenever files/dirs are skipped or dynamic imports appear.
  - Uses bounded 4,000-char, statement-scoped regex matching for `.ts`/`.tsx` imports
    and stdlib `ast.parse` (with regex fallback) for `.py` imports.
"""

from __future__ import annotations

import argparse
import ast
import json
import math
import os
import posixpath
import re
import stat
import sys
from collections import deque
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Set, Tuple

CHARS_PER_TOKEN: float = 2.25
L0_MAX_TOKENS: int = 600
L1_MAX_TOKENS: int = 2_200
L2_MAX_TOKENS: int = 5_500
TIER_TOKEN_CAPS: Dict[str, int] = {
    "L0": L0_MAX_TOKENS,
    "L1": L1_MAX_TOKENS,
    "L2": L2_MAX_TOKENS,
}
RESIDUAL_RECEIPT_MAX_TOKENS: int = 40

SKIPPED_DIRS: Set[str] = {
    ".git",
    "node_modules",
    "out",
    "build",
    "dist",
    "__pycache__",
    ".pytest_cache",
    ".remotion",
}
SUPPORTED_EXTS: Set[str] = {".ts", ".tsx", ".js", ".jsx", ".mjs", ".py", ".json"}
JS_EXTS: Tuple[str, ...] = (".ts", ".tsx", ".js", ".jsx", ".mjs")
MANDATORY_GATE_TOKENS: Tuple[str, ...] = (
    "OfficialLogoSuite",
    "ColdOpen",
    "registry.json",
    "house-standards.json",
    "brand.json",
    "loudness",
    "dereverb",
    "audio_bus",
    "build_continuous_audio_bus",
)
JSON_BASENAMES: Set[str] = {"registry.json", "house-standards.json", "brand.json"}

IMPORT_RE = re.compile(
    r"""\b(?:import|export)\s*(?:type\b\s*)?(?:(?:\*|\{|['"]|[A-Za-z_$])[^;'"`]{0,4000}?\bfrom\s*)?(?P<q1>['"])(?P<t1>[^'"]+)(?P=q1)"""
    r"""|\brequire\(\s*(?P<q2>['"])(?P<t2>[^'"]+)(?P=q2)\s*\)"""
)
PY_IMPORT_RE = re.compile(
    r"""^\s*(?:from\s+(\.+(?:[A-Za-z_][A-Za-z_0-9.]*)?|[A-Za-z_][A-Za-z_0-9.]*)\s+import|import\s+([A-Za-z_][A-Za-z0-9_.,\s]*))""",
    re.MULTILINE,
)
JSON_REF_RE = re.compile(r"""['"]([A-Za-z0-9_./-]*(?:registry|house-standards|brand)\.json)['"]""")
DYNAMIC_IMPORT_RE = re.compile(r"""\bimport\s*\(\s*[^)\s]""")
MAX_FILE_BYTES: int = 1_048_576


def estimate_codegraph_tokens(text: str) -> int:
    """Estimate token count using the canonical 2.25 chars/token ratio."""
    return math.ceil(len(text) / CHARS_PER_TOKEN) if text else 0


def _norm_rel(path_str: str) -> str:
    """Normalize a relative workspace path to clean POSIX form."""
    replaced = path_str.replace("\\", "/")
    norm = posixpath.normpath(replaced)
    return "" if norm == "." else norm


def _safe_read_text(path: Path) -> Tuple[Optional[str], Optional[str]]:
    """Read a regular file without following symlinks or blocking on FIFOs.

    Returns `(text, None)` on success or `(None, reason)` on skip/failure.
    """
    flags = os.O_RDONLY
    for flag_name in ("O_NOFOLLOW", "O_NONBLOCK", "O_CLOEXEC"):
        flags |= getattr(os, flag_name, 0)
    try:
        fd = os.open(str(path), flags)
    except OSError:
        return None, "unreadable"
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            return None, "non_regular"
        if st.st_size > MAX_FILE_BYTES:
            return None, "too_large"
        chunks: List[bytes] = []
        remaining = MAX_FILE_BYTES
        while remaining > 0:
            data = os.read(fd, min(65_536, remaining))
            if not data:
                break
            chunks.append(data)
            remaining -= len(data)
        return b"".join(chunks).decode("utf-8", errors="replace"), None
    except OSError:
        return None, "unreadable"
    finally:
        try:
            os.close(fd)
        except OSError:
            pass


def _build_basename_index(known_files: Set[str]) -> Dict[str, List[str]]:
    """Map exact basenames to sorted workspace-relative paths once per scan."""
    idx: Dict[str, List[str]] = {}
    for kf in sorted(known_files):
        base = posixpath.basename(kf)
        idx.setdefault(base, []).append(kf)
    return idx


def _resolve_target(
    source_rel: str,
    ref: str,
    known_files: Set[str],
    basename_index: Dict[str, List[str]],
) -> Optional[str]:
    """Resolve an import or JSON reference against discovered workspace files."""
    if not ref:
        return None
    norm_ref = _norm_rel(ref)
    if norm_ref in known_files:
        return norm_ref
    base_dir = posixpath.dirname(source_rel)
    source_lower = source_rel.lower()

    if ref.startswith("."):
        if source_lower.endswith(".py") and "/" not in ref:
            dots = len(ref) - len(ref.lstrip("."))
            mod = ref[dots:]
            cur_dir = base_dir
            for _ in range(max(0, dots - 1)):
                cur_dir = posixpath.dirname(cur_dir)
            if mod:
                rel_mod = mod.replace(".", "/")
                cand = _norm_rel(posixpath.join(cur_dir, rel_mod) if cur_dir else rel_mod)
                for suffix in (".py", "/__init__.py"):
                    if cand + suffix in known_files:
                        return cand + suffix
            elif cur_dir and f"{cur_dir}/__init__.py" in known_files:
                return f"{cur_dir}/__init__.py"
            return None

        cand = _norm_rel(posixpath.join(base_dir, ref) if base_dir else ref)
        if not cand:
            for idx_name in ("index.ts", "index.tsx", "index.js", "index.jsx", "index.mjs"):
                if idx_name in known_files:
                    return idx_name
            return None
        candidates: List[str] = [cand]
        if cand.endswith(".js"):
            candidates.extend((cand[:-3] + ".ts", cand[:-3] + ".tsx"))
        elif cand.endswith(".jsx"):
            candidates.append(cand[:-4] + ".tsx")
        for base_cand in candidates:
            for suffix in (
                "",
                ".ts",
                ".tsx",
                ".js",
                ".jsx",
                ".mjs",
                ".py",
                ".json",
                "/index.ts",
                "/index.tsx",
                "/index.js",
                "/index.jsx",
                "/index.mjs",
            ):
                if base_cand + suffix in known_files:
                    return base_cand + suffix
        return None

    if source_lower.endswith(".py"):
        py_path = ref.replace(".", "/")
        search_roots = (py_path, _norm_rel(posixpath.join(base_dir, py_path)) if base_dir else "")
        for root_cand in search_roots:
            if not root_cand:
                continue
            for suffix in (".py", "/__init__.py"):
                if root_cand + suffix in known_files:
                    return root_cand + suffix

    base_name = posixpath.basename(norm_ref)
    if base_name in JSON_BASENAMES:
        matches = basename_index.get(base_name, [])
        if len(matches) == 1:
            return matches[0]
    return None


def _extract_python_refs(text: str) -> List[str]:
    """Extract Python import references using stdlib AST with regex fallback."""
    refs: List[str] = []
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        for m in PY_IMPORT_RE.finditer(text):
            if m.group(1):
                refs.append(m.group(1))
            elif m.group(2):
                for part in m.group(2).split(","):
                    mod = part.strip().split(" as ")[0].strip()
                    if mod:
                        refs.append(mod)
        return refs

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                refs.append(alias.name)
        elif isinstance(node, ast.ImportFrom):
            prefix = "." * node.level
            if node.module:
                refs.append(f"{prefix}{node.module}")
            elif node.level:
                for alias in node.names:
                    refs.append(f"{prefix}{alias.name}")
    return refs


def _extract_refs(rel: str, text: str) -> Tuple[List[str], bool]:
    """Extract outgoing references and flag dynamic imports for completeness reporting."""
    refs: List[str] = []
    is_dynamic = False
    rel_lower = rel.lower()
    if rel_lower.endswith(JS_EXTS):
        is_dynamic = bool(DYNAMIC_IMPORT_RE.search(text))
        for m in IMPORT_RE.finditer(text):
            target = m.group("t1") or m.group("t2")
            if target:
                refs.append(target)
        for m in JSON_REF_RE.finditer(text):
            refs.append(m.group(1))
    elif rel_lower.endswith(".py"):
        refs.extend(_extract_python_refs(text))
        for m in JSON_REF_RE.finditer(text):
            refs.append(m.group(1))
    elif rel_lower.endswith(".json"):
        for m in JSON_REF_RE.finditer(text):
            refs.append(m.group(1))
    return refs, is_dynamic


def build_remotion_dependency_graph(root: Path) -> Dict[str, object]:
    """Scan a ChaosCut workspace and return its cross-language dependency graph."""
    root = Path(root)
    if not root.is_dir():
        return {
            "nodes": [],
            "edges": {},
            "reverse_edges": {},
            "skipped_paths": [f"missing_root:{root}"],
            "unresolved_count": 0,
            "completeness": "PARTIAL_SKIPPED_PATHS",
        }

    file_texts: Dict[str, str] = {}
    skipped: List[str] = []

    def _on_walk_error(exc: OSError) -> None:
        raw_name = exc.filename or ""
        try:
            rel_err = _norm_rel(str(Path(raw_name).relative_to(root)))
        except ValueError:
            rel_err = raw_name
        skipped.append(f"unreadable_dir:{rel_err or '.'}")

    for dirpath, dirnames, filenames in os.walk(str(root), followlinks=False, onerror=_on_walk_error):
        kept_dirs: List[str] = []
        for d in sorted(dirnames):
            if d in SKIPPED_DIRS:
                continue
            full_d = os.path.join(dirpath, d)
            if os.path.islink(full_d):
                rel_d = _norm_rel(str(Path(full_d).relative_to(root)))
                skipped.append(f"symlink_dir:{rel_d}")
                continue
            kept_dirs.append(d)
        dirnames[:] = kept_dirs

        for fname in sorted(filenames):
            full = Path(dirpath) / fname
            rel = _norm_rel(str(full.relative_to(root)))
            if full.suffix.lower() not in SUPPORTED_EXTS:
                continue
            if os.path.islink(str(full)):
                skipped.append(f"symlink:{rel}")
                continue
            text, reason = _safe_read_text(full)
            if text is None:
                skipped.append(f"{reason or 'unreadable'}:{rel}")
                continue
            file_texts[rel] = text

    known: Set[str] = set(file_texts.keys())
    basename_index = _build_basename_index(known)
    edges: Dict[str, List[str]] = {}
    reverse_edges: Dict[str, List[str]] = {n: [] for n in sorted(known)}
    partial_dynamic = False
    unresolved_count = 0

    for rel in sorted(known):
        raw_refs, is_dyn = _extract_refs(rel, file_texts[rel])
        if is_dyn:
            partial_dynamic = True
        targets: Set[str] = set()
        for ref in raw_refs:
            resolved = _resolve_target(rel, ref, known, basename_index)
            if resolved and resolved in known:
                if resolved != rel:
                    targets.add(resolved)
            elif ref.startswith(".") or posixpath.basename(_norm_rel(ref)) in JSON_BASENAMES:
                unresolved_count += 1
        ordered = sorted(targets)
        edges[rel] = ordered
        for tgt in ordered:
            reverse_edges.setdefault(tgt, []).append(rel)

    for node in reverse_edges:
        reverse_edges[node] = sorted(set(reverse_edges[node]))

    if partial_dynamic:
        completeness = "PARTIAL_DYNAMIC_IMPORTS"
    elif skipped:
        completeness = "PARTIAL_SKIPPED_PATHS"
    else:
        completeness = "COMPLETE"

    return {
        "nodes": sorted(known),
        "edges": edges,
        "reverse_edges": reverse_edges,
        "skipped_paths": sorted(skipped),
        "unresolved_count": unresolved_count,
        "completeness": completeness,
    }


def _is_composition_module(path_str: str) -> bool:
    """Return True for Remotion composition modules."""
    low = path_str.lower()
    if not low.endswith((".tsx", ".ts")):
        return False
    stem = posixpath.splitext(posixpath.basename(path_str))[0]
    return (
        low.startswith("compositions/")
        or "/compositions/" in low
        or stem in {"Root", "ColdOpen"}
        or stem.startswith("ColdOpen")
    )


def compute_episode_blast_radius(graph: Dict[str, object], changed_files: Sequence[str]) -> Dict[str, object]:
    """Compute affected Remotion compositions, mandatory gates, and selective skip list."""
    nodes: List[str] = list(graph.get("nodes", []))
    node_set: Set[str] = set(nodes)
    reverse_edges: Dict[str, List[str]] = dict(graph.get("reverse_edges", {}))
    edges: Dict[str, List[str]] = dict(graph.get("edges", {}))

    norm_changed: List[str] = []
    unknown_changed: List[str] = []
    visited: Set[str] = set()
    queue: deque[str] = deque()
    for cf in changed_files:
        norm = _norm_rel(cf)
        if not norm:
            unknown_changed.append(cf if cf else ".")
            continue
        norm_changed.append(norm)
        if norm in node_set or norm in edges or norm in reverse_edges:
            if norm not in visited:
                visited.add(norm)
                queue.append(norm)
        else:
            unknown_changed.append(norm)

    while queue:
        cur = queue.popleft()
        for dep in reverse_edges.get(cur, []):
            if dep not in visited:
                visited.add(dep)
                queue.append(dep)

    affected = sorted(visited)
    escalate_reasons: List[str] = []
    for candidate in sorted(set(affected) | set(norm_changed)):
        cand_lower = candidate.lower()
        for token in MANDATORY_GATE_TOKENS:
            if token.lower() in cand_lower:
                escalate_reasons.append(f"{candidate}:{token}")
    for unk in sorted(set(unknown_changed)):
        escalate_reasons.append(f"{unk}:unknown_or_unindexed")

    comp = str(graph.get("completeness", "COMPLETE"))
    if comp != "COMPLETE":
        escalate_reasons.append(f"graph:incomplete:{comp}")
    unresolved_cnt = int(graph.get("unresolved_count", 0))
    if unresolved_cnt > 0:
        escalate_reasons.append(f"graph:unresolved_refs:{unresolved_cnt}")

    mandatory_full_gate = bool(escalate_reasons)
    affected_compositions = [n for n in affected if _is_composition_module(n)]
    skippable_renders = [] if mandatory_full_gate else [
        n for n in nodes if n.lower().endswith(".tsx") and n not in visited
    ]

    return {
        "changed_files": norm_changed,
        "unknown_changed_files": sorted(set(unknown_changed)),
        "affected_nodes": affected,
        "affected_compositions": affected_compositions,
        "skippable_renders": skippable_renders,
        "mandatory_full_gate": mandatory_full_gate,
        "required_gates": ["qa_gate.sh", "publish_gate.py"] if mandatory_full_gate else [],
        "escalation_triggers": sorted(set(escalate_reasons)),
        "completeness": graph.get("completeness", "COMPLETE"),
    }


def detect_import_cycles(graph: Dict[str, object]) -> List[List[str]]:
    """Detect directed import cycles iteratively (clean-room `cycles --json`)."""
    edges: Dict[str, List[str]] = dict(graph.get("edges", {}))
    all_nodes: List[str] = sorted(set(graph.get("nodes", [])) | set(edges.keys()))
    color: Dict[str, int] = {}
    cycles: List[List[str]] = []
    seen_keys: Set[Tuple[str, ...]] = set()

    for start in all_nodes:
        if color.get(start, 0) != 0:
            continue
        color[start] = 1
        path: List[str] = [start]
        path_pos: Dict[str, int] = {start: 0}
        frames: List[Tuple[str, int]] = [(start, 0)]

        while frames:
            u, idx = frames[-1]
            nbrs = edges.get(u, [])
            if idx >= len(nbrs):
                frames.pop()
                path.pop()
                del path_pos[u]
                color[u] = 2
                continue
            frames[-1] = (u, idx + 1)
            v = nbrs[idx]
            c = color.get(v, 0)
            if c == 1:
                pos = path_pos[v]
                cyc_nodes = path[pos:]
                min_idx = min(range(len(cyc_nodes)), key=cyc_nodes.__getitem__)
                canon = tuple(cyc_nodes[min_idx:] + cyc_nodes[:min_idx])
                if canon not in seen_keys:
                    seen_keys.add(canon)
                    cycles.append(cyc_nodes + [v])
            elif c == 0:
                color[v] = 1
                path_pos[v] = len(path)
                path.append(v)
                frames.append((v, 0))
    return cycles


def compact_studio_slice(
    graph: Dict[str, object],
    changed_files: Sequence[str],
    tier: str = "L0",
    blast_radius: Optional[Dict[str, object]] = None,
) -> Dict[str, object]:
    """Emit a 2.25-chars/token compact studio graph summary for subagent render planning."""
    tier_key = tier.upper()
    if tier_key not in TIER_TOKEN_CAPS:
        raise ValueError(f"Unsupported tier {tier!r}; expected one of {sorted(TIER_TOKEN_CAPS)}")
    max_tokens = TIER_TOKEN_CAPS[tier_key]
    max_chars = int(max_tokens * CHARS_PER_TOKEN)
    radius = blast_radius if blast_radius is not None else compute_episode_blast_radius(graph, changed_files)
    completeness_detail = str(radius["completeness"])
    completeness_norm = "complete" if completeness_detail == "COMPLETE" else "partial"

    lines = [
        f"tier={tier_key} completeness={completeness_detail} mandatory_gate={radius['mandatory_full_gate']}",
        f"nodes={len(graph.get('nodes', []))} affected={len(radius['affected_nodes'])}",
    ]
    cur_len = sum(len(x) for x in lines) + max(0, len(lines) - 1)
    spilled_count = 0
    trunc_marker = " - [truncated]"
    affected_nodes = radius["affected_nodes"]
    total = len(affected_nodes)
    for idx, node in enumerate(affected_nodes):
        candidate = f" - {node}"
        projected = cur_len + 1 + len(candidate)
        reserve = 0 if idx == total - 1 else (1 + len(trunc_marker))
        if projected + reserve > max_chars:
            spilled_count = total - idx
            lines.append(trunc_marker)
            break
        lines.append(candidate)
        cur_len = projected

    body = "\n".join(lines)[:max_chars]
    est_tokens = estimate_codegraph_tokens(body)
    return {
        "tier": tier_key,
        "token_cap": max_tokens,
        "max_tokens": max_tokens,
        "estimated_tokens": est_tokens,
        "spilled": spilled_count > 0,
        "spilled_count": spilled_count,
        "dropped_low_relevance": 0,
        "unresolved_count": int(graph.get("unresolved_count", 0)),
        "completeness": completeness_norm,
        "completeness_detail": completeness_detail,
        "mandatory_full_gate": radius["mandatory_full_gate"],
        "content": body,
        "summary": body,
    }


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="ChaosCut Remotion & brand impact gate")
    parser.add_argument("--root", default=".", help="Workspace root directory")
    parser.add_argument("--changed", nargs="*", default=[], help="Changed relative file paths")
    parser.add_argument("--tier", type=str.upper, choices=["L0", "L1", "L2"], default="L0", help="Disclosure tier")
    parser.add_argument("--json", action="store_true", help="Emit JSON report")
    args = parser.parse_args(argv)

    root = Path(args.root)
    if not root.is_dir():
        print(f"ERROR: workspace root is not a directory: {root}", file=sys.stderr)
        return 1

    graph = build_remotion_dependency_graph(root)
    radius = compute_episode_blast_radius(graph, args.changed)
    report = {
        "completeness": graph["completeness"],
        "node_count": len(graph["nodes"]),
        "skipped_paths": graph["skipped_paths"],
        "unresolved_count": graph["unresolved_count"],
        "cycles": detect_import_cycles(graph),
        "blast_radius": radius,
        "slice": compact_studio_slice(graph, args.changed, tier=args.tier, blast_radius=radius),
    }
    if args.json:
        print(json.dumps(report, indent=2, sort_keys=True))
    else:
        print(report["slice"]["summary"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
