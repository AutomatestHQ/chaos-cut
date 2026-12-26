#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Clean-room Living Wiki Bundle + FUSE-free MCP Asset/Tool Shelf for ChaosCut.

Unites:
  1. ICM Knowledge bundle pipeline: `sources/raw/` -> `concepts/` -> `claims/` -> `plans/`
     with verbatim quote verification, negation-flip detection, and `keep-out.txt` filtering.
  2. ChaosBrain 4-Pillar wiki shelves (`01_business-domain/`, `02_product/`, `03_technical/`,
     `04_decisions/`), compatible with `automatest-brain` / `omg-brain` overlays.
  3. SHA-256-verified MCP media/SFX resource projection with mtime-on-byte-delta caching
     so Remotion/FFmpeg builds never re-render unchanged assets.

Zero `/dev/fuse` dependency; identical behavior on ROG GPU and CPU-only Cloud-VM failover.
"""

from __future__ import annotations

import errno
import hashlib
import os
import re
import stat
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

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

_NEGATION_TOKENS = re.compile(
    r"\b(?:not|never|no|without|cannot|can't|don't|doesn't|isn't|aren't|zero)\b",
    re.IGNORECASE,
)
_SAFE_REL_PART = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_LOWER_HEX_64 = re.compile(r"^[0-9a-f]{64}$")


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


def ensure_bundle_layout(bundle_root: str | Path) -> dict[str, Path]:
    """Create both ICM knowledge-bundle stages and 4-Pillar wiki shelf directories."""
    root = Path(bundle_root)
    paths: dict[str, Path] = {}
    for rel in (*ICM_STAGES, *WIKI_PILLARS):
        target = root / rel
        _assert_no_symlink_components(root, rel.split("/"))
        target.mkdir(parents=True, exist_ok=True)
        paths[rel] = target
    return paths


def load_keep_out_terms(keep_out_path: str | Path) -> list[str]:
    path = Path(keep_out_path)
    if not path.exists():
        return []
    terms: list[str] = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if line and not line.startswith("#"):
            terms.append(line.lower())
    return terms


def verify_claim_against_source(
    claim: ClaimRecord,
    source_text: str,
    keep_out_terms: Sequence[str] = (),
) -> list[str]:
    """Return list of failure codes for verbatim quote, negation-flip, and keep-out checks."""
    failures: list[str] = []
    if not claim.quote.strip() or claim.quote not in source_text:
        failures.append("CLAIM_QUOTE_NOT_VERBATIM")

    quote_has_neg = bool(_NEGATION_TOKENS.search(claim.quote))
    stmt_has_neg = bool(_NEGATION_TOKENS.search(claim.statement))
    if quote_has_neg != stmt_has_neg:
        failures.append("CLAIM_NEGATION_FLIP")

    combined = f"{claim.quote}\n{claim.statement}".lower()
    for term in keep_out_terms:
        norm = term.lower().strip()
        if norm and norm in combined:
            failures.append(f"KEEP_OUT_TERM_HIT:{norm}")
    return failures


def _assert_no_symlink_components(root: Path, parts: Sequence[str]) -> None:
    cur = root
    for part in parts:
        cur = cur / part
        try:
            st = os.lstat(cur)
        except OSError as exc:
            if exc.errno == errno.ENOENT:
                break
            raise
        if stat.S_ISLNK(st.st_mode):
            raise WikiBundleError("SYMLINK_TARGET_FORBIDDEN", f"Refusing symlink path component: {cur}")


def write_if_bytes_changed(target: str | Path, payload: bytes) -> bool:
    """Write `payload` only when target is absent or bytes differ (preserves mtime otherwise)."""
    dest = Path(target)
    try:
        st = os.lstat(dest)
    except OSError as exc:
        if exc.errno != errno.ENOENT:
            raise
    else:
        if stat.S_ISLNK(st.st_mode):
            raise WikiBundleError("SYMLINK_TARGET_FORBIDDEN", f"Refusing symlink target: {dest}")
        if not stat.S_ISREG(st.st_mode):
            raise WikiBundleError("NON_REGULAR_TARGET", f"Refusing non-regular target: {dest}")
        if st.st_size == len(payload) and dest.read_bytes() == payload:
            return False

    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{dest.name}.tmp.", dir=dest.parent)
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(payload)
        os.replace(tmp, dest)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return True


def _resolve_safe_rel(root: Path, rel_path: str) -> Path:
    if not rel_path or "\x00" in rel_path or "\\" in rel_path or rel_path.startswith("/") or rel_path.endswith("/"):
        raise WikiBundleError("ASSET_PATH_UNSAFE", f"Unsafe path: {rel_path!r}")
    parts = rel_path.split("/")
    for part in parts:
        if not part or part in (".", "..") or not _SAFE_REL_PART.match(part):
            raise WikiBundleError("ASSET_PATH_UNSAFE", f"Unsafe path segment: {part!r}")
    _assert_no_symlink_components(root, parts)
    return root.joinpath(*parts)


def project_mcp_assets_fuse_free(
    shelf_root: str | Path,
    assets: Sequence[McpAssetSpec],
) -> tuple[list[Path], list[Path]]:
    """Project SHA-256-verified MCP media/SFX assets with mtime-on-byte-delta caching."""
    root = Path(shelf_root)
    if root.is_symlink():
        raise WikiBundleError("SYMLINK_TARGET_FORBIDDEN", f"Refusing symlink shelf root: {root}")

    validated: list[tuple[Path, bytes]] = []
    for asset in sorted(assets, key=lambda a: a.projected_rel_path):
        digest = asset.expected_sha256.lower()
        if digest.startswith("sha256:"):
            digest = digest[len("sha256:") :]
        if not _LOWER_HEX_64.match(digest):
            raise WikiBundleError("ASSET_DIGEST_INVALID", f"{asset.logical_id}: invalid sha256 digest")
        actual = sha256_hex(asset.payload)
        if actual != digest:
            raise WikiBundleError(
                "ASSET_DIGEST_MISMATCH",
                f"{asset.logical_id}: expected {digest}, got {actual}",
            )
        dest = _resolve_safe_rel(root, asset.projected_rel_path)
        validated.append((dest, asset.payload))

    root.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    cached: list[Path] = []
    for dest, payload in validated:
        if write_if_bytes_changed(dest, payload):
            written.append(dest)
        else:
            cached.append(dest)
    return written, cached


def compile_wiki_bundle(
    bundle_root: str | Path,
    raw_sources: Mapping[str, str],
    claims: Sequence[ClaimRecord],
    pillar_notes: Mapping[str, Mapping[str, str]],
    keep_out_terms: Sequence[str] = (),
) -> dict[str, object]:
    """Compile a verified ICM knowledge bundle + 4-Pillar wiki shelf atomically on validation."""
    root = Path(bundle_root)
    if root.is_symlink():
        raise WikiBundleError("SYMLINK_TARGET_FORBIDDEN", f"Refusing symlink bundle root: {root}")

    # Validate all paths, pillars, and claims before creating or modifying any files.
    source_targets: list[tuple[Path, bytes]] = []
    for name, text in sorted(raw_sources.items()):
        dest = _resolve_safe_rel(root / "sources/raw", name)
        source_targets.append((dest, text.encode("utf-8")))

    violations: dict[str, list[str]] = {}
    claim_lines = ["# Verified Claims\n"]
    for claim in sorted(claims, key=lambda c: c.claim_id):
        source_text = raw_sources.get(claim.source_name, "")
        errs = verify_claim_against_source(claim, source_text, keep_out_terms)
        if errs:
            violations[claim.claim_id] = errs
            continue
        claim_lines.append(f"- **{claim.claim_id}** (`{claim.source_name}`): {claim.statement}\n")
        claim_lines.append(f"  > {claim.quote}\n")

    if violations:
        raise WikiBundleError("CLAIM_VERIFICATION_FAILED", f"Failed claims: {violations}")

    note_targets: list[tuple[Path, bytes]] = []
    for pillar, notes in sorted(pillar_notes.items()):
        if pillar not in WIKI_PILLARS:
            raise WikiBundleError("WIKI_PILLAR_INVALID", f"Invalid pillar: {pillar}")
        for note_name, body in sorted(notes.items()):
            dest = _resolve_safe_rel(root / pillar, note_name)
            note_targets.append((dest, body.encode("utf-8")))

    layout = ensure_bundle_layout(root)
    written = 0
    cached = 0

    for dest, payload in source_targets:
        if write_if_bytes_changed(dest, payload):
            written += 1
        else:
            cached += 1

    if write_if_bytes_changed(layout["claims"] / "claims.md", "".join(claim_lines).encode("utf-8")):
        written += 1
    else:
        cached += 1

    for dest, payload in note_targets:
        if write_if_bytes_changed(dest, payload):
            written += 1
        else:
            cached += 1

    return {
        "written": written,
        "cached": cached,
        "claim_count": len(claims),
        "fuse_required": False,
    }
