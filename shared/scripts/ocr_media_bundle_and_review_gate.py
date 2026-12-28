#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Chaos Cut coupled Remotion/DSP media bundler, cold-start scanner & Formula v9.3 review gate (OCR-CUT-E1).

Pairs Remotion `.tsx` compositions, Zod props schemas, AR/EN caption tracks, and Python FFmpeg/DSP
scripts into bounded review bundles (`<= 10` files), supports Git-less `scan` directory audits with
kernel-enforced `O_NOFOLLOW` symlink rejection and CWE-798 path/content quarantine, runs zero-token
Formula v9.3 static rules (`alimiter level=0`, `rim_yellow_mean <= 2.0`, non-commercial GAN ban,
Remotion determinism, `-c:v copy` dereverb remux), and applies hunk line re-anchoring + diff-only
falsification with workstation GPU and Cloud-VM CPU parity.
"""
from __future__ import annotations

from dataclasses import dataclass
import errno
import math
import os
from pathlib import Path, PurePosixPath
import re
import stat
from typing import Any, Mapping, Sequence
import unicodedata

MEDIA_REVIEW_EXTENSIONS: frozenset[str] = frozenset(
    {".tsx", ".ts", ".py", ".json", ".srt", ".vtt", ".sh", ".css"}
)
FORBIDDEN_SECRET_NAMES: frozenset[str] = frozenset(
    {
        ".env",
        ".env.local",
        ".env.production",
        ".envrc",
        "credentials.json",
        ".npmrc",
        ".netrc",
        "id_rsa",
        "id_ed25519",
        "id_ecdsa",
        "id_dsa",
    }
)
_SECRET_NAME_GLOB_RE = re.compile(
    r"(?:^\.env(?:\..+)?$|\.env$|secret.*\.json$|oauth.*\.json$"
    r"|credentials(?:\..+)?\.json$|service[-_]?account.*\.json$"
    r"|(?:^|[_-])(?:oauth|auth|access|refresh|api)?[_-]?token\.json$"
    r"|\.(?:pem|key|p12|pfx|keystore)$)",
    re.IGNORECASE,
)
_EXCLUDED_SCAN_DIRS: frozenset[str] = frozenset({".git", "node_modules", "__pycache__", "out"})
MAX_SCAN_FILE_BYTES = 2 * 1024 * 1024
MAX_SCAN_DEPTH = 32
MAX_HUNK_REANCHOR_DISTANCE = 10

_SECRET_PREFIXES = (
    "gh" + "p_",
    "gh" + "o_",
    "gh" + "s_",
    "gh" + "u_",
    "gh" + "r_",
    "github" + "_pat_",
    "AI" + "za",
    "x" + "ox[baprs]-",
    "gl" + "pat-",
    "sk" + "_live_",
    "sk" + "-",
    "AK" + "IA",
    "AS" + "IA",
)
_AWS_KEY_PREFIXES = frozenset({"AK" + "IA", "AS" + "IA"})
_SECRET_CONTENT_RE = re.compile(
    "(?:(?<![A-Za-z0-9_-])(?:"
    + "|".join(
        p + (r"[0-9A-Z]{16}" if p in _AWS_KEY_PREFIXES else r"[0-9A-Za-z_-]{20,}")
        for p in _SECRET_PREFIXES
    )
    + ")|"
    + "-----BEGIN "
    + r"[A-Z ]*PRIVATE KEY-----)"
)

NON_COMMERCIAL_GAN_RE = re.compile(r"(?<![A-Za-z])(?:real[-_]?esrgan|gfpgan|codeformer)", re.IGNORECASE)
REMOTION_NONDETERMINISTIC_RE = re.compile(
    r"(?:\bMath\.random\s*\(|\bDate\.now\s*\(|\bnew\s+Date\s*\(|\brequestAnimationFrame\s*\("
    r"|\bperformance\.now\s*\(|\bcrypto\.randomUUID\s*\(|\btransition\s*:)"
)
ALIMITER_RE = re.compile(r"\balimiter\b(?P<params>=[^,'\"\s\];|]*)?")
_ALIMITER_LEVEL_RE = re.compile(r"^level=(?P<val>[^:]+)$", re.IGNORECASE)
_ALIMITER_DISABLED_VALS: frozenset[str] = frozenset({"0", "false", "disabled"})
RIM_YELLOW_RE = re.compile(
    r"""(?:"|')?\brim_yellow_mean\b(?:"|')?\s*(?:=|:)\s*(?P<val>[-+]?(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)(?:[eE][-+]?[0-9]+)?)"""
)
_CTRL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]")
_DRIVE_LETTER_RE = re.compile(r"^[A-Za-z]:")
_JS_EXPR_KW_BEFORE_QUOTE = frozenset(
    {
        "return",
        "case",
        "throw",
        "in",
        "of",
        "typeof",
        "yield",
        "await",
        "delete",
        "void",
        "new",
        "from",
        "import",
        "export",
    }
)
_REGEX_PREV_CHARS = frozenset("(,=:[!&|?{;~+-*%^")
_REGEX_PREV_KEYWORDS = frozenset(
    {"return", "case", "throw", "in", "of", "typeof", "yield", "await", "delete", "void", "new"}
)


@dataclass(frozen=True)
class MediaReviewFile:
    path: str
    content: str
    delta_lines: int = 0


def _normalize_posix_rel_path(raw_path: str) -> str:
    """Normalize a repo-relative path to NFC POSIX form, rejecting traversal, absolute, and control chars."""
    if not isinstance(raw_path, str) or _CTRL_CHARS_RE.search(raw_path):
        raise ValueError("INVALID_MEDIA_PATH")
    norm = unicodedata.normalize("NFC", raw_path).strip().replace("\\", "/")
    if not norm or norm.startswith("/") or _DRIVE_LETTER_RE.match(norm):
        raise ValueError("INVALID_MEDIA_PATH")
    parts: list[str] = []
    for part in norm.split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            raise ValueError("INVALID_MEDIA_PATH")
        parts.append(part)
    if not parts:
        raise ValueError("INVALID_MEDIA_PATH")
    return "/".join(parts)


def _is_secret_filename(name: str) -> bool:
    low = name.lower()
    return low in FORBIDDEN_SECRET_NAMES or bool(_SECRET_NAME_GLOB_RE.search(low))


def _contains_secret_material(text: str) -> bool:
    return bool(_SECRET_CONTENT_RE.search(text))


def _prev_sig_token(out: list[str]) -> tuple[str, str]:
    idx = len(out) - 1
    while idx >= 0 and out[idx].isspace():
        idx -= 1
    if idx < 0:
        return "", ""
    ch = out[idx]
    if ch.isalnum() or ch in "_$":
        end = idx + 1
        while idx >= 0 and (out[idx].isalnum() or out[idx] in "_$"):
            idx -= 1
        return ch, "".join(out[idx + 1 : end])
    return ch, ""


def _strip_hash_comment(line: str, *, allow_sq_escape: bool = False) -> str:
    """Strip inline # comments outside single/double quotes in Python or shell lines."""
    in_sq = in_dq = esc = False
    for i, ch in enumerate(line):
        if esc:
            esc = False
            continue
        if ch == "\\" and (allow_sq_escape or not in_sq):
            esc = True
            continue
        if ch == "'" and not in_dq:
            in_sq = not in_sq
        elif ch == '"' and not in_sq:
            in_dq = not in_dq
        elif ch == "#" and not in_sq and not in_dq:
            return line[:i]
    return line


def _strip_js_comments_preserve_lines(src: str) -> str:
    """Linear O(N) JS/TS comment stripper preserving newlines, strings, template expressions, and regexes."""
    out: list[str] = []
    i = 0
    n = len(src)
    # Track brace depth for each active template literal `${...}` expression.
    tpl_stack: list[int] = []
    while i < n:
        ch = src[i]
        if ch == "'" and i > 0 and src[i - 1].isalpha():
            _, prev_kw = _prev_sig_token(out)
            if prev_kw not in _JS_EXPR_KW_BEFORE_QUOTE:
                out.append(ch)
                i += 1
                continue
        if ch in ("'", '"'):
            q = ch
            j = i + 1
            while j < n:
                sc = src[j]
                if sc == "\\" and j + 1 < n:
                    j += 2
                    continue
                if sc == q:
                    j += 1
                    break
                j += 1
            out.append(src[i:j])
            i = j
            continue
        if ch == "`":
            out.append(ch)
            i += 1
            while i < n:
                tc = src[i]
                if tc == "\\" and i + 1 < n:
                    out.append(src[i : i + 2])
                    i += 2
                    continue
                if tc == "$" and i + 1 < n and src[i + 1] == "{":
                    out.append("${")
                    tpl_stack.append(0)
                    i += 2
                    break
                out.append(tc)
                i += 1
                if tc == "`":
                    break
            continue
        if tpl_stack:
            if ch == "{":
                tpl_stack[-1] += 1
                out.append(ch)
                i += 1
                continue
            if ch == "}":
                if tpl_stack[-1] == 0:
                    tpl_stack.pop()
                    out.append(ch)
                    i += 1
                    while i < n:
                        tc = src[i]
                        if tc == "\\" and i + 1 < n:
                            out.append(src[i : i + 2])
                            i += 2
                            continue
                        if tc == "$" and i + 1 < n and src[i + 1] == "{":
                            out.append("${")
                            tpl_stack.append(0)
                            i += 2
                            break
                        out.append(tc)
                        i += 1
                        if tc == "`":
                            break
                    continue
                tpl_stack[-1] -= 1
                out.append(ch)
                i += 1
                continue
        if ch == "/" and i + 1 < n and src[i + 1] == "/":
            # Do not strip URL schemes such as https:// or file:// inside JSX/text.
            if i > 0 and src[i - 1] == ":":
                out.append("//")
                i += 2
                continue
            nl = src.find("\n", i + 2)
            i = n if nl == -1 else nl
            continue
        if ch == "/" and i + 1 < n and src[i + 1] == "*":
            end = src.find("*/", i + 2)
            chunk = src[i:] if end == -1 else src[i : end + 2]
            out.append("\n" * chunk.count("\n") or " ")
            i = n if end == -1 else end + 2
            continue
        if ch == "/" and i + 1 < n:
            prev_ch, prev_kw = _prev_sig_token(out)
            if prev_ch == "" or prev_ch in _REGEX_PREV_CHARS or prev_kw in _REGEX_PREV_KEYWORDS:
                j = i + 1
                in_class = False
                closed = False
                while j < n and src[j] != "\n":
                    rc = src[j]
                    if rc == "\\" and j + 1 < n:
                        j += 2
                        continue
                    if rc == "[":
                        in_class = True
                    elif rc == "]":
                        in_class = False
                    elif rc == "/" and not in_class:
                        closed = True
                        j += 1
                        break
                    j += 1
                if closed:
                    out.append(src[i:j])
                    i = j
                    continue
        out.append(ch)
        i += 1
    return "".join(out)


def _dereverb_remux_uses_video_copy(line: str) -> bool:
    """Return True only when every ffmpeg remux_dereverb segment keeps output video as `copy`."""
    tokens: list[str] = []
    for m in re.finditer(r'"([^"]*)"|\'([^\']*)\'|(&&|\|\||[;|]|[^\s,\[\]();|&]+)', line):
        if m.group(1) is not None or m.group(2) is not None:
            raw_str = m.group(1) if m.group(1) is not None else m.group(2)
            for part in re.split(r"(\s+|&&|\|\||[;|])", raw_str):
                if part and not part.isspace():
                    tokens.append(part)
        else:
            tokens.append(m.group(3))

    segments: list[list[str]] = [[]]
    for tok in tokens:
        if tok in {"&&", "||", ";", "|"}:
            segments.append([])
        else:
            segments[-1].append(tok)

    matched_segments = [
        seg
        for seg in segments
        if any("remux_dereverb" in t for t in seg)
        and any(
            t.lower() == "ffmpeg" or t.lower().endswith("/ffmpeg") or t.lower() == "ffmpeg.exe"
            for t in seg
        )
    ]
    if not matched_segments:
        return False

    explicit_flags = {"-c:v", "-codec:v", "-vcodec", "-c:v:0", "-codec:v:0"}
    generic_flags = {"-c", "-codec"}
    for seg in matched_segments:
        ff_idx = next(
            idx
            for idx, tok in enumerate(seg)
            if tok.lower() == "ffmpeg" or tok.lower().endswith("/ffmpeg") or tok.lower() == "ffmpeg.exe"
        )
        tail = seg[ff_idx + 1 :]
        last_input_end = -1
        i = 0
        while i < len(tail):
            if tail[i] == "-i" and i + 1 < len(tail):
                last_input_end = i + 2
                i += 2
                continue
            i += 1
        if last_input_end < 0:
            return False

        explicit_vcodec: str | None = None
        generic_codec: str | None = None
        out_toks = tail[last_input_end:]
        i = 0
        while i < len(out_toks):
            tok = out_toks[i].lower()
            if "=" in tok:
                flag, val = tok.split("=", 1)
                if flag in explicit_flags:
                    explicit_vcodec = val
                elif flag in generic_flags:
                    generic_codec = val
                i += 1
                continue
            if tok in explicit_flags and i + 1 < len(out_toks):
                explicit_vcodec = out_toks[i + 1].lower()
                i += 2
                continue
            if tok in generic_flags and i + 1 < len(out_toks):
                generic_codec = out_toks[i + 1].lower()
                i += 2
                continue
            i += 1
        effective = explicit_vcodec if explicit_vcodec is not None else generic_codec
        if effective != "copy":
            return False
    return True


def _alimiter_level_disabled(params: str) -> bool:
    """Return True only when the last explicit `level=` option disables auto-leveling."""
    if not params:
        return False
    last_level_val: str | None = None
    for part in params.lstrip("=").split(":"):
        m = _ALIMITER_LEVEL_RE.match(part.strip())
        if m:
            last_level_val = m.group("val").strip().lower()
    return last_level_val is not None and last_level_val in _ALIMITER_DISABLED_VALS


def _episode_bundle_key(rel_path: str) -> str:
    p = PurePosixPath(rel_path)
    if len(p.parts) >= 2 and p.parts[0] in {"episodes", "shorts", "compositions", "shared"}:
        return f"{p.parts[0]}:{p.parts[1] if len(p.parts) > 2 else p.stem.lower()}"
    stem = p.stem.lower()
    for suffix in (".schema", "_schema", "_captions", ".ar", ".en", "_dsp", "_test"):
        if stem.endswith(suffix) and len(stem) > len(suffix) + 1:
            stem = stem[: -len(suffix)]
    return f"root:{stem}"


def _read_fd_bounded(fd: int, max_bytes: int) -> bytes | None:
    """Read up to max_bytes from an already-opened fd; return None if it exceeds max_bytes."""
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = os.read(fd, min(65536, max_bytes - total + 1))
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            return None
        chunks.append(chunk)
    return b"".join(chunks)


def _open_dir_nofollow(name: str, dir_fd: int | None = None) -> int:
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    if dir_fd is None:
        return os.open(name, flags)
    return os.open(name, flags, dir_fd=dir_fd)


def scan_cold_start_episode_dir(
    root_dir: str | Path,
    *,
    max_file_bytes: int = MAX_SCAN_FILE_BYTES,
    max_depth: int = MAX_SCAN_DEPTH,
) -> dict[str, Any]:
    """Git-less `scan` mode auditing an episode directory with kernel `O_NOFOLLOW` enforcement."""
    if isinstance(max_file_bytes, bool) or not isinstance(max_file_bytes, int) or max_file_bytes <= 0:
        raise ValueError("max_file_bytes must be a positive int")
    if isinstance(max_depth, bool) or not isinstance(max_depth, int) or max_depth < 0:
        raise ValueError("max_depth must be a non-negative int")

    root = Path(root_dir)
    try:
        root_fd = _open_dir_nofollow(os.fspath(root))
    except OSError as exc:
        if exc.errno in (errno.ELOOP, errno.ENOTDIR):
            raise PermissionError("SYMLINK_OR_NONDIR_SCAN_ROOT_FORBIDDEN") from exc
        raise

    selected: list[MediaReviewFile] = []
    ledger: list[dict[str, str]] = []

    def _walk(cur_fd: int, rel_prefix: str, depth: int) -> None:
        entries: list[tuple[str, bool, bool]] = []
        with os.scandir(cur_fd) as it:
            for entry in sorted(it, key=lambda e: e.name):
                name = entry.name
                if _CTRL_CHARS_RE.search(name) or "/" in name or "\\" in name or name in (".", ".."):
                    rel_bad = f"{rel_prefix}/{name}" if rel_prefix else name
                    ledger.append({"path": rel_bad, "disposition": "skipped", "reason": "invalid_path"})
                    continue
                is_lnk = entry.is_symlink()
                is_dir = False if is_lnk else entry.is_dir(follow_symlinks=False)
                entries.append((name, is_lnk, is_dir))

        for name, is_lnk, is_dir in entries:
            rel_p = f"{rel_prefix}/{name}" if rel_prefix else name
            if is_dir:
                if name in _EXCLUDED_SCAN_DIRS:
                    continue
                if depth >= max_depth:
                    ledger.append({"path": rel_p, "disposition": "skipped", "reason": "max_depth_exceeded"})
                    continue
                try:
                    sub_fd = _open_dir_nofollow(name, dir_fd=cur_fd)
                except OSError as exc:
                    if exc.errno in (errno.ELOOP, errno.ENOTDIR):
                        ledger.append({"path": rel_p, "disposition": "skipped", "reason": "symlink_quarantined"})
                        continue
                    ledger.append({"path": rel_p, "disposition": "skipped", "reason": "unreadable_dir"})
                    continue
                try:
                    _walk(sub_fd, rel_p, depth + 1)
                finally:
                    os.close(sub_fd)
                continue

            if is_lnk:
                ledger.append({"path": rel_p, "disposition": "skipped", "reason": "symlink_or_special_file"})
                continue

            if _is_secret_filename(name):
                ledger.append({"path": rel_p, "disposition": "skipped", "reason": "secret_exclude"})
                continue

            ext = PurePosixPath(rel_p).suffix.lower()
            if ext not in MEDIA_REVIEW_EXTENSIONS:
                try:
                    st_chk = os.lstat(name, dir_fd=cur_fd)
                except OSError:
                    ledger.append({"path": rel_p, "disposition": "skipped", "reason": "unreadable_file"})
                    continue
                if not stat.S_ISREG(st_chk.st_mode):
                    ledger.append({"path": rel_p, "disposition": "skipped", "reason": "symlink_or_special_file"})
                else:
                    ledger.append({"path": rel_p, "disposition": "skipped", "reason": "unsupported_ext"})
                continue

            flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
            try:
                file_fd = os.open(name, flags, dir_fd=cur_fd)
            except OSError as exc:
                reason = "symlink_or_special_file" if exc.errno == errno.ELOOP else "unreadable_file"
                ledger.append({"path": rel_p, "disposition": "skipped", "reason": reason})
                continue
            try:
                st = os.fstat(file_fd)
                if not stat.S_ISREG(st.st_mode):
                    ledger.append({"path": rel_p, "disposition": "skipped", "reason": "symlink_or_special_file"})
                    continue
                if st.st_size > max_file_bytes:
                    ledger.append({"path": rel_p, "disposition": "skipped", "reason": "file_too_large"})
                    continue
                raw = _read_fd_bounded(file_fd, max_file_bytes)
                if raw is None:
                    ledger.append({"path": rel_p, "disposition": "skipped", "reason": "file_too_large"})
                    continue
            finally:
                os.close(file_fd)

            try:
                text = raw.decode("utf-8")
            except UnicodeDecodeError:
                ledger.append({"path": rel_p, "disposition": "skipped", "reason": "binary_or_non_utf8"})
                continue

            if _contains_secret_material(text):
                ledger.append({"path": rel_p, "disposition": "skipped", "reason": "secret_content_exclude"})
                continue

            selected.append(MediaReviewFile(path=rel_p, content=text, delta_lines=len(text.splitlines())))
            ledger.append({"path": rel_p, "disposition": "reviewed", "reason": "cold_start_scan"})

    try:
        root_st = os.fstat(root_fd)
        if not stat.S_ISDIR(root_st.st_mode):
            raise PermissionError("SYMLINK_OR_NONDIR_SCAN_ROOT_FORBIDDEN")
        _walk(root_fd, "", 0)
    finally:
        os.close(root_fd)

    return {
        "status": "READY" if selected else "NO_REVIEWABLE_FILES",
        "files": selected,
        "coverage_ledger": ledger,
    }


def _deduplicate_media_files(files: Sequence[MediaReviewFile]) -> tuple[list[MediaReviewFile], int]:
    """Normalize paths and deduplicate collisions deterministically (latest entry wins)."""
    by_path: dict[str, MediaReviewFile] = {}
    collisions = 0
    for item in files:
        norm = _normalize_posix_rel_path(item.path)
        if norm in by_path:
            collisions += 1
        by_path[norm] = MediaReviewFile(path=norm, content=item.content, delta_lines=item.delta_lines)
    return [by_path[k] for k in sorted(by_path)], collisions


def bundle_media_files(
    files: Sequence[MediaReviewFile],
    *,
    small_merge_threshold: int = 200,
    max_files_per_bundle: int = 10,
) -> list[dict[str, Any]]:
    if isinstance(max_files_per_bundle, bool) or not isinstance(max_files_per_bundle, int) or max_files_per_bundle < 1:
        raise ValueError("max_files_per_bundle must be >= 1")
    if isinstance(small_merge_threshold, bool) or not isinstance(small_merge_threshold, int) or small_merge_threshold < 0:
        raise ValueError("small_merge_threshold must be >= 0")

    unique_files, _ = _deduplicate_media_files(files)
    grouped: dict[str, list[MediaReviewFile]] = {}
    for item in unique_files:
        grouped.setdefault(_episode_bundle_key(item.path), []).append(item)

    carry_cap = min(3, max_files_per_bundle)
    bundles: list[dict[str, Any]] = []
    carry: list[MediaReviewFile] = []
    carry_lines = 0

    for key in sorted(grouped):
        grp = grouped[key]
        grp_lines = sum(max(0, f.delta_lines) for f in grp)
        if (
            len(grp) <= 2
            and 0 < grp_lines < small_merge_threshold
            and len(carry) + len(grp) <= carry_cap
            and (carry_lines + grp_lines) < small_merge_threshold
        ):
            carry.extend(grp)
            carry_lines += grp_lines
            continue
        if carry:
            bundles.append({"bundle_id": f"media-{len(bundles) + 1:02d}", "files": [f.path for f in carry]})
            carry = []
            carry_lines = 0
        for idx in range(0, len(grp), max_files_per_bundle):
            chunk = grp[idx : idx + max_files_per_bundle]
            bundles.append({"bundle_id": f"media-{len(bundles) + 1:02d}", "files": [f.path for f in chunk]})

    if carry:
        bundles.append({"bundle_id": f"media-{len(bundles) + 1:02d}", "files": [f.path for f in carry]})
    return bundles


def run_formula_v93_static_and_falsified_review(
    files: Sequence[MediaReviewFile],
    *,
    diff_hunks_by_path: Mapping[str, Mapping[int, str]] | None = None,
    llm_candidates: Sequence[Mapping[str, Any]] = (),
) -> dict[str, Any]:
    if not files:
        return {"status": "NO_REVIEWABLE_FILES", "verified": [], "falsified": [], "bundles": []}

    unique_files, collisions = _deduplicate_media_files(files)
    bundles = bundle_media_files(unique_files)
    verified: list[dict[str, Any]] = []
    falsified: list[dict[str, Any]] = []

    for mf in unique_files:
        ext = PurePosixPath(mf.path).suffix.lower()
        is_js_like = ext in {".tsx", ".ts", ".jsx", ".js"}
        scan_text = _strip_js_comments_preserve_lines(mf.content) if is_js_like else mf.content
        for line_no, raw_line in enumerate(scan_text.splitlines(), start=1):
            line = (
                _strip_hash_comment(raw_line, allow_sq_escape=(ext == ".py"))
                if (not is_js_like and ext in {".py", ".sh"})
                else raw_line
            )
            if not line.strip():
                continue

            if any(not _alimiter_level_disabled(m.group("params") or "") for m in ALIMITER_RE.finditer(line)):
                verified.append(
                    {
                        "path": mf.path,
                        "line": line_no,
                        "rule_id": "ALIMITER_MISSING_LEVEL_ZERO",
                        "source": "deterministic_static",
                        "verdict": "VERIFIED",
                    }
                )
            if any(float(m.group("val")) > 2.0 for m in RIM_YELLOW_RE.finditer(line)):
                verified.append(
                    {
                        "path": mf.path,
                        "line": line_no,
                        "rule_id": "PRESENTER_YELLOW_HALO_EXCEEDED",
                        "source": "deterministic_static",
                        "verdict": "VERIFIED",
                    }
                )
            if NON_COMMERCIAL_GAN_RE.search(line):
                verified.append(
                    {
                        "path": mf.path,
                        "line": line_no,
                        "rule_id": "NON_COMMERCIAL_GAN_FORBIDDEN",
                        "source": "deterministic_static",
                        "verdict": "VERIFIED",
                    }
                )
            if is_js_like and REMOTION_NONDETERMINISTIC_RE.search(line):
                verified.append(
                    {
                        "path": mf.path,
                        "line": line_no,
                        "rule_id": "REMOTION_NONDETERMINISTIC_API",
                        "source": "deterministic_static",
                        "verdict": "VERIFIED",
                    }
                )
            if "remux_dereverb" in line and "ffmpeg" in line.lower() and not _dereverb_remux_uses_video_copy(line):
                verified.append(
                    {
                        "path": mf.path,
                        "line": line_no,
                        "rule_id": "DEREVERB_REMUX_REENCODE_FORBIDDEN",
                        "source": "deterministic_static",
                        "verdict": "VERIFIED",
                    }
                )

    norm_hunks: dict[str, dict[int, str]] = {}
    for raw_hp, hunk_map in (diff_hunks_by_path or {}).items():
        try:
            norm_key = _normalize_posix_rel_path(raw_hp)
        except ValueError:
            continue
        norm_hunks.setdefault(norm_key, {}).update(hunk_map)

    for cand in llm_candidates:
        rule_id = str(cand.get("rule_id", "MEDIA-SEMANTIC"))
        raw_c_path = cand.get("path", "")
        raw_c_line = cand.get("line")
        try:
            c_path = _normalize_posix_rel_path(raw_c_path)
        except ValueError:
            falsified.append(
                {
                    "path": str(raw_c_path),
                    "line": 0,
                    "rule_id": rule_id,
                    "source": "llm_agent",
                    "verdict": "FALSIFIED",
                    "reason": "invalid_path",
                }
            )
            continue
        if isinstance(raw_c_line, bool) or not isinstance(raw_c_line, int) or raw_c_line < 1:
            falsified.append(
                {
                    "path": c_path,
                    "line": 0,
                    "rule_id": rule_id,
                    "source": "llm_agent",
                    "verdict": "FALSIFIED",
                    "reason": "invalid_line",
                }
            )
            continue

        raw_snip = cand.get("existing_code")
        snippet = raw_snip.strip() if isinstance(raw_snip, str) else ""
        file_hunk = norm_hunks.get(c_path, {})
        matches: list[tuple[int, int]] = []
        if snippet:
            for ln, txt in file_hunk.items():
                if isinstance(ln, bool) or not isinstance(ln, int) or ln < 1 or not isinstance(txt, str):
                    continue
                dist = abs(ln - raw_c_line)
                if dist <= MAX_HUNK_REANCHOR_DISTANCE and snippet in txt:
                    matches.append((dist, ln))
        if matches:
            _, anchored = min(matches)
            verified.append(
                {
                    "path": c_path,
                    "line": anchored,
                    "rule_id": rule_id,
                    "source": "llm_agent",
                    "verdict": "VERIFIED",
                }
            )
        else:
            falsified.append(
                {
                    "path": c_path,
                    "line": raw_c_line,
                    "rule_id": rule_id,
                    "source": "llm_agent",
                    "verdict": "FALSIFIED",
                }
            )

    return {
        "status": "READY",
        "bundles": bundles,
        "verified": verified,
        "falsified": falsified,
        "deduplicated_collisions": collisions,
        "coverage_complete": sum(len(b["files"]) for b in bundles) == len(unique_files),
    }
