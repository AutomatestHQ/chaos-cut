#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Clean-room Living Wiki Bundle + FUSE-free MCP Asset/Tool Shelf for ChaosCut.

Unites:
  1. ICM Knowledge bundle pipeline: `sources/raw/` -> `concepts/` -> `claims/` -> `plans/`
     with bilingual verbatim quote verification, negation-flip detection, and `keep-out.txt` filtering.
  2. ChaosBrain 4-Pillar wiki shelves (`01_business-domain/`, `02_product/`, `03_technical/`,
     `04_decisions/`), compatible with `automatest-brain` / `omg-brain` overlays.
  3. SHA-256-verified MCP media/SFX resource projection with mtime-on-byte-delta caching
     so Remotion/FFmpeg builds never re-render unchanged assets.

Zero `/dev/fuse` dependency; identical behavior on workstation GPU and CPU-only Cloud-VM failover.
"""

from __future__ import annotations

import argparse
import errno
import hashlib
import json
import os
import re
import stat
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

_SHARED_SCRIPTS = str(Path(__file__).resolve().parents[1] / "shared" / "scripts")
if _SHARED_SCRIPTS not in sys.path:
    sys.path.insert(0, _SHARED_SCRIPTS)
from icm_episode_bundle_gate import (  # noqa: E402
    _extract_negations,
    _find_boundary_aligned,
    _fold_keep_out,
    _has_symlink_ancestor,
    _read_utf8_nofollow,
    check_keep_out,
    normalize_bilingual,
)

ICM_STAGES: tuple[str, ...] = (
    "sources/raw",
    "concepts",
    "claims",
    "plans",
)

WIKI_PILLARS: tuple[str, ...] = (
    "01_business-domain",
    "02_product",
    "03_technical",
    "04_decisions",
)

_SAFE_REL_PART = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._-]{0,127}\Z")
_SAFE_CLAIM_ID = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._-]{0,127}\Z")
_LOWER_HEX_64 = re.compile(r"\A[0-9a-f]{64}\Z")
_EXTRA_NEGATIONS = frozenset({"zero"})


class WikiBundleError(ValueError):
    """Fail-closed validation error for ChaosCut Living Wiki & VFS projection."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(f"{code}: {message}")


@dataclass(frozen=True)
class ClaimRecord:
    claim_id: str
    source_name: str
    quote: str
    statement: str


@dataclass(frozen=True)
class McpAssetSpec:
    logical_id: str
    projected_rel_path: str
    expected_sha256: str
    payload: bytes


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _assert_no_symlink_root(root: Path) -> None:
    if _has_symlink_ancestor(root):
        raise WikiBundleError("SYMLINK_TARGET_FORBIDDEN", f"Refusing symlink root or ancestor: {root}")


def _assert_no_symlink_components(root: Path, parts: Sequence[str]) -> None:
    cur = root
    for part in parts:
        cur = cur / part
        try:
            st = os.lstat(cur)
        except OSError as exc:
            if exc.errno == errno.ENOENT:
                break
            if exc.errno == errno.ENOTDIR:
                raise WikiBundleError("NON_DIRECTORY_COMPONENT", f"Non-directory path component: {cur}") from exc
            raise
        if stat.S_ISLNK(st.st_mode):
            raise WikiBundleError("SYMLINK_TARGET_FORBIDDEN", f"Refusing symlink path component: {cur}")


def _assert_parent_dirs_and_leaf(root: Path, parts: Sequence[str]) -> None:
    cur = root
    for idx, part in enumerate(parts):
        cur = cur / part
        try:
            st = os.lstat(cur)
        except OSError as exc:
            if exc.errno == errno.ENOENT:
                break
            if exc.errno == errno.ENOTDIR:
                raise WikiBundleError("NON_DIRECTORY_COMPONENT", f"Non-directory path component: {cur}") from exc
            raise
        if stat.S_ISLNK(st.st_mode):
            raise WikiBundleError("SYMLINK_TARGET_FORBIDDEN", f"Refusing symlink path component: {cur}")
        is_leaf = idx == len(parts) - 1
        if is_leaf and not stat.S_ISREG(st.st_mode):
            raise WikiBundleError("NON_REGULAR_TARGET", f"Refusing non-regular target: {cur}")
        if not is_leaf and not stat.S_ISDIR(st.st_mode):
            raise WikiBundleError("NON_DIRECTORY_COMPONENT", f"Expected directory component: {cur}")


def ensure_bundle_layout(bundle_root: str | Path) -> dict[str, Path]:
    """Create both ICM knowledge-bundle stages and 4-Pillar wiki shelf directories."""
    root = Path(bundle_root)
    _assert_no_symlink_root(root)
    paths: dict[str, Path] = {}
    for rel in (*ICM_STAGES, *WIKI_PILLARS):
        parts = rel.split("/")
        fd = _ensure_dir_chain_from_anchor(root / rel)
        os.close(fd)
        paths[rel] = root / rel
    return paths


def load_keep_out_terms(keep_out_path: str | Path) -> list[str]:
    """Read non-comment keep-out terms safely (no symlink, regular file, size-capped)."""
    path = Path(keep_out_path)
    _assert_no_symlink_root(path)
    try:
        os.lstat(path)
    except OSError as exc:
        if exc.errno == errno.ENOENT:
            return []
        if exc.errno == errno.ENOTDIR:
            raise WikiBundleError("NON_DIRECTORY_COMPONENT", f"Non-directory path component: {path}") from exc
        raise
    text, err = _read_utf8_nofollow(path)
    if err is not None:
        raise WikiBundleError(err, f"Cannot safely read keep-out file: {path}")
    assert text is not None
    terms: list[str] = []
    for raw in text.splitlines():
        line = raw.strip()
        if line and not line.startswith("#"):
            folded = _fold_keep_out(line)
            if folded:
                terms.append(folded)
    return terms


def _find_keep_out_hits(text: str, keep_out_terms: Sequence[str]) -> list[str]:
    phrases = [norm for term in keep_out_terms if (norm := _fold_keep_out(term))]
    if not phrases:
        return []
    return [f"KEEP_OUT_TERM_HIT:{issue.message}" for issue in check_keep_out(text, phrases)]


def _claim_negations(text: str) -> set[str]:
    hits = set(_extract_negations(text))
    norm = normalize_bilingual(text).casefold()
    for token in re.findall(r"[a-z]+", norm):
        if token in _EXTRA_NEGATIONS:
            hits.add(token)
    return hits


def verify_claim_against_source(
    claim: ClaimRecord,
    source_text: str,
    keep_out_terms: Sequence[str] = (),
) -> list[str]:
    """Return failure codes for boundary-aligned verbatim quote, negation-flip, and keep-out checks."""
    failures: list[str] = []
    norm_quote = normalize_bilingual(claim.quote)
    norm_source = normalize_bilingual(source_text)
    if not norm_quote or _find_boundary_aligned(norm_source, norm_quote, 0) == -1:
        failures.append("CLAIM_QUOTE_NOT_VERBATIM")

    quote_has_neg = bool(_claim_negations(claim.quote))
    stmt_has_neg = bool(_claim_negations(claim.statement))
    if quote_has_neg != stmt_has_neg:
        failures.append("CLAIM_NEGATION_FLIP")

    failures.extend(_find_keep_out_hits(f"{claim.quote}\n{claim.statement}", keep_out_terms))
    return failures


def _open_dir_nofollow(parent_fd: int | None, name: str, *, create: bool) -> int:
    dir_flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        return os.open(name, dir_flags, dir_fd=parent_fd)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise WikiBundleError("SYMLINK_TARGET_FORBIDDEN", f"Refusing symlink directory: {name}") from exc
        if exc.errno == errno.ENOTDIR:
            raise WikiBundleError("NON_DIRECTORY_COMPONENT", f"Non-directory path component: {name}") from exc
        if exc.errno != errno.ENOENT or not create:
            raise
    try:
        os.mkdir(name, mode=0o755, dir_fd=parent_fd)
    except FileExistsError:
        pass
    try:
        return os.open(name, dir_flags, dir_fd=parent_fd)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise WikiBundleError("SYMLINK_TARGET_FORBIDDEN", f"Refusing symlink directory: {name}") from exc
        if exc.errno == errno.ENOTDIR:
            raise WikiBundleError("NON_DIRECTORY_COMPONENT", f"Non-directory path component: {name}") from exc
        raise


def _ensure_dir_chain_from_anchor(directory: Path) -> int:
    """Open/create `directory` walking from anchor via O_DIRECTORY | O_NOFOLLOW dir_fd chain."""
    abs_dir = directory if directory.is_absolute() else (Path.cwd() / directory)
    _assert_no_symlink_root(abs_dir)
    anchor = abs_dir.anchor or "/"
    parts = [p for p in abs_dir.parts[1:] if p]
    if any(p in (".", "..") for p in parts):
        raise WikiBundleError("ASSET_PATH_UNSAFE", f"Unsafe directory segment in: {abs_dir}")
    cur_fd = _open_dir_nofollow(None, anchor, create=False)
    try:
        for part in parts:
            nxt_fd = _open_dir_nofollow(cur_fd, part, create=True)
            os.close(cur_fd)
            cur_fd = nxt_fd
    except BaseException:
        os.close(cur_fd)
        raise
    return cur_fd


def _open_parent_dir_fd(dest: Path, *, trusted_root: Path | None = None) -> tuple[int, str]:
    """Open dest.parent via O_DIRECTORY | O_NOFOLLOW dir_fd chain (rejects traversal outside root)."""
    abs_dest = dest if dest.is_absolute() else (Path.cwd() / dest)
    if any(p in (".", "..") for p in abs_dest.parts):
        raise WikiBundleError("ASSET_PATH_UNSAFE", f"Refusing dot-segment path: {dest}")
    _assert_no_symlink_root(abs_dest.parent)
    if trusted_root is not None:
        abs_root = trusted_root if trusted_root.is_absolute() else (Path.cwd() / trusted_root)
        if any(p in (".", "..") for p in abs_root.parts):
            raise WikiBundleError("ASSET_PATH_UNSAFE", f"Refusing dot-segment root: {trusted_root}")
        try:
            rel = abs_dest.relative_to(abs_root)
        except ValueError as exc:
            raise WikiBundleError("ASSET_PATH_UNSAFE", f"Target escapes trusted root: {dest}") from exc
        if not rel.parts or any(not p or p in (".", "..") for p in rel.parts):
            raise WikiBundleError("ASSET_PATH_UNSAFE", f"Unsafe relative target: {dest}")
        cur_fd = _ensure_dir_chain_from_anchor(abs_root)
        walk_parts = rel.parts[:-1]
    else:
        cur_fd = _ensure_dir_chain_from_anchor(abs_dest.parent)
        walk_parts = ()

    try:
        for part in walk_parts:
            nxt_fd = _open_dir_nofollow(cur_fd, part, create=True)
            os.close(cur_fd)
            cur_fd = nxt_fd
    except BaseException:
        os.close(cur_fd)
        raise
    return cur_fd, abs_dest.name


def write_if_bytes_changed(target: str | Path, payload: bytes, *, trusted_root: Path | None = None) -> bool:
    """Write `payload` via dir_fd + O_NOFOLLOW + fsync only when absent or bytes differ."""
    dest = Path(target)
    dir_fd, leaf = _open_parent_dir_fd(dest, trusted_root=trusted_root)
    try:
        read_flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        try:
            rfd = os.open(leaf, read_flags, dir_fd=dir_fd)
        except OSError as exc:
            if exc.errno == errno.ELOOP:
                raise WikiBundleError("SYMLINK_TARGET_FORBIDDEN", f"Refusing symlink target: {dest}") from exc
            if exc.errno != errno.ENOENT:
                raise
        else:
            try:
                st = os.fstat(rfd)
                if not stat.S_ISREG(st.st_mode):
                    raise WikiBundleError("NON_REGULAR_TARGET", f"Refusing non-regular target: {dest}")
                if st.st_size == len(payload):
                    chunks: list[bytes] = []
                    total = 0
                    limit = len(payload) + 1
                    while total < limit:
                        buf = os.read(rfd, min(65536, limit - total))
                        if not buf:
                            break
                        chunks.append(buf)
                        total += len(buf)
                    if total == len(payload) and b"".join(chunks) == payload:
                        return False
            finally:
                os.close(rfd)

        tmp_name = f".{leaf}.tmp.{os.getpid()}.{os.urandom(8).hex()}"
        write_flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
        wfd = os.open(tmp_name, write_flags, mode=0o600, dir_fd=dir_fd)
        try:
            view = memoryview(payload)
            written_total = 0
            while written_total < len(view):
                n = os.write(wfd, view[written_total:])
                if n <= 0:
                    raise OSError("short write")
                written_total += n
            os.fsync(wfd)
        except BaseException:
            os.close(wfd)
            try:
                os.unlink(tmp_name, dir_fd=dir_fd)
            except OSError:
                pass
            raise
        os.close(wfd)
        try:
            os.replace(tmp_name, leaf, src_dir_fd=dir_fd, dst_dir_fd=dir_fd)
            try:
                os.fsync(dir_fd)
            except OSError:
                pass
        except BaseException:
            try:
                os.unlink(tmp_name, dir_fd=dir_fd)
            except OSError:
                pass
            raise
        return True
    finally:
        os.close(dir_fd)


def _resolve_safe_rel(root: Path, rel_path: str) -> tuple[Path, tuple[str, ...]]:
    if (
        not rel_path
        or "\x00" in rel_path
        or "\n" in rel_path
        or "\r" in rel_path
        or "\\" in rel_path
        or rel_path.startswith("/")
        or rel_path.endswith("/")
    ):
        raise WikiBundleError("ASSET_PATH_UNSAFE", f"Unsafe path: {rel_path!r}")
    parts = tuple(rel_path.split("/"))
    for part in parts:
        if not part or part in (".", "..") or not _SAFE_REL_PART.fullmatch(part):
            raise WikiBundleError("ASSET_PATH_UNSAFE", f"Unsafe path segment: {part!r}")
    _assert_parent_dirs_and_leaf(root, parts)
    return root.joinpath(*parts), parts


def _assert_no_prefix_collisions(rel_paths: Sequence[tuple[str, ...]]) -> None:
    seen: set[tuple[str, ...]] = set()
    dir_prefixes: set[tuple[str, ...]] = set()
    for parts in rel_paths:
        if parts in seen:
            raise WikiBundleError("ASSET_PATH_DUPLICATE", f"Duplicate projected path: {'/'.join(parts)}")
        if parts in dir_prefixes:
            raise WikiBundleError("ASSET_PATH_COLLISION", f"File collides with directory prefix: {'/'.join(parts)}")
        for i in range(1, len(parts)):
            prefix = parts[:i]
            if prefix in seen:
                raise WikiBundleError("ASSET_PATH_COLLISION", f"Directory prefix collides with file: {'/'.join(prefix)}")
            dir_prefixes.add(prefix)
        seen.add(parts)


def project_mcp_assets_fuse_free(
    shelf_root: str | Path,
    assets: Sequence[McpAssetSpec],
) -> tuple[list[Path], list[Path]]:
    """Project SHA-256-verified MCP media/SFX assets with mtime-on-byte-delta caching."""
    root = Path(shelf_root)
    _assert_no_symlink_root(root)

    validated: list[tuple[Path, bytes]] = []
    rel_tuples: list[tuple[str, ...]] = []
    for asset in sorted(assets, key=lambda a: a.projected_rel_path):
        digest = asset.expected_sha256.lower()
        if digest.startswith("sha256:"):
            digest = digest[len("sha256:") :]
        if not _LOWER_HEX_64.fullmatch(digest):
            raise WikiBundleError("ASSET_DIGEST_INVALID", f"{asset.logical_id}: invalid sha256 digest")
        actual = sha256_hex(asset.payload)
        if actual != digest:
            raise WikiBundleError(
                "ASSET_DIGEST_MISMATCH",
                f"{asset.logical_id}: expected {digest}, got {actual}",
            )
        dest, parts = _resolve_safe_rel(root, asset.projected_rel_path)
        rel_tuples.append(parts)
        validated.append((dest, asset.payload))
    _assert_no_prefix_collisions(rel_tuples)

    os.close(_ensure_dir_chain_from_anchor(root))
    written: list[Path] = []
    cached: list[Path] = []
    for dest, payload in validated:
        if write_if_bytes_changed(dest, payload, trusted_root=root):
            written.append(dest)
        else:
            cached.append(dest)
    return written, cached


def _single_line_md(text: str) -> str:
    return " ".join(line.strip() for line in text.splitlines() if line.strip())


def compile_wiki_bundle(
    bundle_root: str | Path,
    raw_sources: Mapping[str, str],
    claims: Sequence[ClaimRecord],
    pillar_notes: Mapping[str, Mapping[str, str]],
    keep_out_terms: Sequence[str] = (),
) -> dict[str, object]:
    """Validate all inputs and targets before writing ICM knowledge bundle + 4-Pillar wiki shelf."""
    root = Path(bundle_root)
    _assert_no_symlink_root(root)

    # Validate stage directories, all paths, keep-out rules, and claims before creating or writing files.
    source_targets: list[tuple[Path, bytes]] = []
    all_rel_tuples: list[tuple[str, ...]] = []
    for name, text in sorted(raw_sources.items()):
        _assert_no_symlink_components(root, ("sources", "raw"))
        dest, parts = _resolve_safe_rel(root / "sources/raw", name)
        hits = _find_keep_out_hits(f"{name}\n{text}", keep_out_terms)
        if hits:
            raise WikiBundleError("KEEP_OUT_TERM_HIT", f"raw source {name!r}: {hits}")
        all_rel_tuples.append(("sources", "raw", *parts))
        source_targets.append((dest, text.encode("utf-8")))

    violations: dict[str, list[str]] = {}
    seen_claim_ids: set[str] = set()
    claim_lines = ["# Verified Claims\n"]
    for claim in sorted(claims, key=lambda c: c.claim_id):
        if not _SAFE_CLAIM_ID.fullmatch(claim.claim_id):
            raise WikiBundleError("INVALID_CLAIM_ID", f"Unsafe claim_id: {claim.claim_id!r}")
        if claim.claim_id in seen_claim_ids:
            raise WikiBundleError("DUPLICATE_CLAIM_ID", f"Duplicate claim_id: {claim.claim_id}")
        seen_claim_ids.add(claim.claim_id)
        id_hits = _find_keep_out_hits(claim.claim_id, keep_out_terms)
        if id_hits:
            raise WikiBundleError("KEEP_OUT_TERM_HIT", f"claim_id {claim.claim_id!r}: {id_hits}")
        if claim.source_name not in raw_sources:
            violations[claim.claim_id] = ["CLAIM_SOURCE_MISSING"]
            continue
        errs = verify_claim_against_source(claim, raw_sources[claim.source_name], keep_out_terms)
        if errs:
            violations[claim.claim_id] = errs
            continue
        claim_lines.append(
            f"- **{claim.claim_id}** (`{claim.source_name}`): {_single_line_md(claim.statement)}\n"
        )
        claim_lines.append(f"  > {_single_line_md(claim.quote)}\n")

    if violations:
        raise WikiBundleError("CLAIM_VERIFICATION_FAILED", f"Failed claims: {violations}")

    note_targets: list[tuple[Path, bytes]] = []
    for pillar, notes in sorted(pillar_notes.items()):
        if pillar not in WIKI_PILLARS:
            raise WikiBundleError("WIKI_PILLAR_INVALID", f"Invalid pillar: {pillar}")
        _assert_no_symlink_components(root, (pillar,))
        for note_name, body in sorted(notes.items()):
            dest, parts = _resolve_safe_rel(root / pillar, note_name)
            hits = _find_keep_out_hits(f"{note_name}\n{body}", keep_out_terms)
            if hits:
                raise WikiBundleError("KEEP_OUT_TERM_HIT", f"pillar note {pillar}/{note_name!r}: {hits}")
            all_rel_tuples.append((pillar, *parts))
            note_targets.append((dest, body.encode("utf-8")))

    _assert_parent_dirs_and_leaf(root, ("claims", "claims.md"))
    all_rel_tuples.append(("claims", "claims.md"))
    _assert_no_prefix_collisions(all_rel_tuples)

    layout = ensure_bundle_layout(root)
    written = 0
    cached = 0

    for dest, payload in source_targets:
        if write_if_bytes_changed(dest, payload, trusted_root=root):
            written += 1
        else:
            cached += 1

    if write_if_bytes_changed(
        layout["claims"] / "claims.md",
        "".join(claim_lines).encode("utf-8"),
        trusted_root=root,
    ):
        written += 1
    else:
        cached += 1

    for dest, payload in note_targets:
        if write_if_bytes_changed(dest, payload, trusted_root=root):
            written += 1
        else:
            cached += 1

    return {
        "written": written,
        "cached": cached,
        "claim_count": len(claims),
        "fuse_required": False,
    }


EXIT_PASS = 0
EXIT_FAIL = 1
EXIT_USAGE = 2


def _reject_json_constant(token: str) -> None:
    raise ValueError(f"Non-standard JSON constant rejected: {token}")


def _no_duplicate_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    out: dict[str, object] = {}
    for key, val in pairs:
        if key in out:
            raise ValueError(f"Duplicate JSON key rejected: {key!r}")
        out[key] = val
    return out


def _read_json_object(path: Path) -> dict[str, object]:
    text, err = _read_utf8_nofollow(path)
    if err is not None:
        raise WikiBundleError(err, f"Cannot safely read JSON file: {path}")
    assert text is not None
    data = json.loads(text, parse_constant=_reject_json_constant, object_pairs_hook=_no_duplicate_keys)
    if not isinstance(data, dict):
        raise ValueError("Manifest JSON must be an object.")
    return data


def _require_str_map(raw: object, label: str) -> dict[str, str]:
    if not isinstance(raw, dict):
        raise ValueError(f"{label} must be an object mapping strings to strings.")
    out: dict[str, str] = {}
    for k, v in raw.items():
        if not isinstance(k, str) or not isinstance(v, str):
            raise ValueError(f"{label} keys and values must be strings.")
        out[k] = v
    return out


_MANIFEST_KEYS = frozenset({"raw_sources", "claims", "pillar_notes", "keep_out_terms"})
_CLAIM_KEYS = frozenset({"claim_id", "source_name", "quote", "statement"})


def _parse_manifest(data: dict[str, object]) -> tuple[dict[str, str], list[ClaimRecord], dict[str, dict[str, str]], list[str]]:
    unknown = sorted(set(data) - _MANIFEST_KEYS)
    if unknown:
        raise ValueError(f"Unknown manifest key(s): {unknown}")
    raw_sources = _require_str_map(data.get("raw_sources"), "raw_sources")

    raw_claims = data.get("claims", [])
    if not isinstance(raw_claims, list):
        raise ValueError("claims must be a list.")
    claims: list[ClaimRecord] = []
    for idx, item in enumerate(raw_claims):
        if not isinstance(item, dict):
            raise ValueError(f"claims[{idx}] must be an object.")
        unknown_claim = sorted(set(item) - _CLAIM_KEYS)
        if unknown_claim:
            raise ValueError(f"Unknown claims[{idx}] key(s): {unknown_claim}")
        fields: dict[str, str] = {}
        for key in ("claim_id", "source_name", "quote", "statement"):
            val = item.get(key)
            if not isinstance(val, str):
                raise ValueError(f"claims[{idx}].{key} must be a string.")
            fields[key] = val
        claims.append(ClaimRecord(**fields))

    raw_notes = data.get("pillar_notes", {})
    if not isinstance(raw_notes, dict):
        raise ValueError("pillar_notes must be an object mapping pillars to note objects.")
    pillar_notes: dict[str, dict[str, str]] = {}
    for pillar, notes in raw_notes.items():
        if not isinstance(pillar, str):
            raise ValueError("pillar_notes keys must be strings.")
        pillar_notes[pillar] = _require_str_map(notes, f"pillar_notes[{pillar!r}]")

    raw_keep_out = data.get("keep_out_terms", [])
    if not isinstance(raw_keep_out, list) or not all(isinstance(t, str) for t in raw_keep_out):
        raise ValueError("keep_out_terms must be a list of strings.")
    return raw_sources, claims, pillar_notes, list(raw_keep_out)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="ChaosCut Living Wiki Bundle & FUSE-free MCP Shelf CLI.")
    sub = parser.add_subparsers(dest="command", required=True)

    p_layout = sub.add_parser("ensure-layout", help="Create ICM bundle stages and 4-Pillar wiki directories.")
    p_layout.add_argument("--bundle-root", required=True)

    p_claim = sub.add_parser("verify-claim", help="Verify a verbatim claim quote against a regular UTF-8 source file.")
    p_claim.add_argument("--source", required=True)
    p_claim.add_argument("--claim-id", required=True)
    p_claim.add_argument("--quote", required=True)
    p_claim.add_argument("--statement", required=True)
    p_claim.add_argument("--keep-out")

    p_compile = sub.add_parser("compile", help="Validate and compile a wiki bundle from a JSON manifest.")
    p_compile.add_argument("--bundle-root", required=True)
    p_compile.add_argument("--manifest", required=True)

    args = parser.parse_args(argv)
    try:
        if args.command == "ensure-layout":
            if not args.bundle_root.strip():
                raise ValueError("--bundle-root must be a non-empty path.")
            layout = ensure_bundle_layout(args.bundle_root)
            print(json.dumps({"ok": True, "paths": {k: str(v) for k, v in layout.items()}, "fuse_required": False}))
            return EXIT_PASS

        if args.command == "verify-claim":
            if not _SAFE_CLAIM_ID.fullmatch(args.claim_id):
                raise WikiBundleError("INVALID_CLAIM_ID", f"Unsafe claim_id: {args.claim_id!r}")
            text, err = _read_utf8_nofollow(Path(args.source))
            if err is not None:
                raise WikiBundleError(err, f"Cannot safely read source file: {args.source}")
            assert text is not None
            keep_out: list[str] = []
            if args.keep_out is not None:
                if not args.keep_out.strip():
                    raise ValueError("--keep-out must be a non-empty path.")
                ko_path = Path(args.keep_out)
                _assert_no_symlink_root(ko_path)
                try:
                    os.lstat(ko_path)
                except OSError as exc:
                    if exc.errno == errno.ENOENT:
                        raise WikiBundleError("KEEP_OUT_FILE_MISSING", f"Keep-out file does not exist: {ko_path}") from exc
                    raise
                keep_out = load_keep_out_terms(ko_path)
            claim = ClaimRecord(
                claim_id=args.claim_id,
                source_name=Path(args.source).name,
                quote=args.quote,
                statement=args.statement,
            )
            failures = _find_keep_out_hits(claim.claim_id, keep_out)
            failures.extend(verify_claim_against_source(claim, text, keep_out))
            print(json.dumps({"ok": not failures, "claim_id": claim.claim_id, "failures": failures}))
            return EXIT_PASS if not failures else EXIT_FAIL

        if not args.bundle_root.strip():
            raise ValueError("--bundle-root must be a non-empty path.")
        manifest = _read_json_object(Path(args.manifest))
        raw_sources, claims, pillar_notes, keep_out = _parse_manifest(manifest)
        res = compile_wiki_bundle(args.bundle_root, raw_sources, claims, pillar_notes, keep_out)
        print(json.dumps({"ok": True, **res}))
        return EXIT_PASS
    except WikiBundleError as exc:
        print(json.dumps({"ok": False, "code": exc.code, "error": str(exc)}))
        return EXIT_FAIL
    except OSError as exc:
        print(json.dumps({"ok": False, "code": "IO_ERROR", "error": str(exc)}), file=sys.stderr)
        return EXIT_FAIL
    except (ValueError, TypeError, RecursionError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return EXIT_USAGE


if __name__ == "__main__":
    raise SystemExit(main())
