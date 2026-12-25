#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Safe FFmpeg command guards, bounded runner, and masked-still compositing helper.

Prevents infinite-loop / multi-GB output incidents caused by pairing `-loop 1` or
`-stream_loop -1` with multi-input filters (`maskedmerge`, `overlay`, `alphamerge`,
`blend`, `xfade`, `hstack`, `vstack`, `xstack`, `concat`) without filter-level
`shortest=1` / `eof_action=endall` or explicit `-t` / `-frames:v` bounds.
"""
from __future__ import annotations

import argparse
import ast
import json
import math
import os
import re
import shlex
import shutil
import signal
import stat
import subprocess
import sys
from pathlib import Path
from typing import Any, Mapping, Sequence

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))
import house_standards  # noqa: E402

FRAMESYNC_FILTERS = ("overlay", "alphamerge", "blend")
NON_FRAMESYNC_MULTI_INPUT_FILTERS = ("maskedmerge", "xfade", "hstack", "vstack", "xstack", "concat")
MULTI_INPUT_VFILTERS = FRAMESYNC_FILTERS + NON_FRAMESYNC_MULTI_INPUT_FILTERS

_FILTER_TOKEN_RE = re.compile(
    r"(?<![A-Za-z0-9_./-])("
    + "|".join(MULTI_INPUT_VFILTERS)
    + r")(?![A-Za-z0-9_./-])([^;,\"]*)"
)
_FILTER_BOUND_RE = re.compile(r"\b(?:shortest=1|eof_action=endall)\b")
_FFMPEG_CMD_RE = re.compile(r"(?<![A-Za-z0-9_./-])ffmpeg(?![A-Za-z0-9_./-])")


class FFmpegGuardError(RuntimeError):
    """Raised when an FFmpeg command violates safety guards or post-encode checks."""


class FFmpegTimeoutError(FFmpegGuardError, TimeoutError):
    """Raised when an FFmpeg invocation exceeds its wall-clock timeout."""

    exit_code = 124
    kind = "timeout"


_ORIG_SUBPROCESS_RUN = subprocess.run
_PROTOCOL_PREFIX_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*:")
_WINDOWS_DRIVE_RE = re.compile(r"^[A-Za-z]:[\\/]")
_UNSAFE_PLAYLIST_SUFFIXES = (".m3u", ".m3u8", ".pls", ".mpd", ".xspf", ".sdp")


def _is_special_device_mode(mode: int) -> bool:
    return (
        stat.S_ISFIFO(mode)
        or stat.S_ISCHR(mode)
        or stat.S_ISBLK(mode)
        or stat.S_ISSOCK(mode)
    )


def _dev_ino(path: Path) -> tuple[int, int] | None:
    """Resolve (st_dev, st_ino) for a path."""
    try:
        st = os.stat(path)
        return (st.st_dev, st.st_ino)
    except OSError:
        return None


def _lstat_safe(path: Path) -> os.stat_result | None:
    """Non-blocking cross-platform lstat wrapper."""
    try:
        return os.lstat(path)
    except OSError:
        return None


def check_output_is_input(inputs: Sequence[str | Path], output_path: str | Path) -> None:
    """Refuse overwriting any input file (matching cli_path_guard.sh vp_guard_io), catching symlinks, hardlinks, and FIFO/device outputs."""
    out_p = Path(output_path)
    out_lstat = _lstat_safe(out_p)
    if out_lstat is not None and _is_special_device_mode(out_lstat.st_mode):
        raise FFmpegGuardError(f"unsafe_output_device: refused FIFO/device/socket output {out_p}")
    try:
        out_stat = os.stat(out_p)
    except OSError:
        out_stat = None
    if out_stat is not None and _is_special_device_mode(out_stat.st_mode):
        raise FFmpegGuardError(f"unsafe_output_device: refused FIFO/device/socket target for output {out_p}")

    out_real = os.path.realpath(str(out_p))
    out_id = (out_stat.st_dev, out_stat.st_ino) if out_stat is not None else None

    for raw_in in inputs:
        in_str = str(raw_in)
        if not in_str or in_str == "-":
            continue
        in_p = Path(in_str)
        if os.path.realpath(str(in_p)) == out_real:
            raise FFmpegGuardError(f"output_is_input: refused overwriting input {in_p} via {out_p}")
        in_id = _dev_ino(in_p)
        if out_id is not None and in_id is not None and out_id == in_id:
            raise FFmpegGuardError(f"output_is_input: hardlink/inode collision between {in_p} and {out_p}")
        if out_lstat is not None and stat.S_ISLNK(out_lstat.st_mode):
            if out_id is not None and in_id is not None and out_id == in_id:
                raise FFmpegGuardError(f"output_is_input: symlink {out_p} resolves to input {in_p}")


def check_input_safety(inputs: Sequence[str | Path]) -> None:
    """Reject any protocol/URL scheme (except Windows drive letters), playlists, and FIFO/device/socket inputs."""
    for raw_in in inputs:
        s = str(raw_in).strip()
        if not s or s == "-":
            continue
        if _PROTOCOL_PREFIX_RE.match(s) and not _WINDOWS_DRIVE_RE.match(s):
            raise FFmpegGuardError(f"unsafe_input_scheme: refused URL/protocol input {s!r}")
        base = s.split("?", 1)[0].split("#", 1)[0].lower()
        if base.endswith(_UNSAFE_PLAYLIST_SUFFIXES):
            raise FFmpegGuardError(f"unsafe_playlist_input: refused playlist input {s!r}")
        p = Path(s)
        lst = _lstat_safe(p)
        if lst is not None and _is_special_device_mode(lst.st_mode):
            raise FFmpegGuardError(f"unsafe_device_input: refused FIFO/device/socket input {s!r}")
        try:
            st = os.stat(p)
            if _is_special_device_mode(st.st_mode):
                raise FFmpegGuardError(f"unsafe_device_input: refused FIFO/device/socket input {s!r}")
        except OSError:
            pass


def _is_ffmpeg_bin(tok: str) -> bool:
    """Return True if tok refers to an ffmpeg binary (e.g. ffmpeg, /usr/bin/ffmpeg, C:\\bin\\ffmpeg.exe)."""
    leaf = re.split(r"[/\\]", str(tok))[-1]
    return Path(leaf).stem.lower() == "ffmpeg"


def _extract_cli_inputs(cmd: Sequence[str]) -> tuple[list[str], bool]:
    """Return (input_paths, uses_lavfi_or_pipe) from an FFmpeg argv list."""
    inputs: list[str] = []
    uses_nonfile_demuxer = False
    last_fmt = ""
    i = 0
    while i < len(cmd):
        tok = str(cmd[i])
        if tok == "-f" and i + 1 < len(cmd):
            last_fmt = str(cmd[i + 1]).lower()
            i += 2
            continue
        if tok == "-i" and i + 1 < len(cmd):
            val = str(cmd[i + 1])
            if last_fmt == "lavfi" or val == "-" or val.startswith("pipe:"):
                uses_nonfile_demuxer = True
            else:
                inputs.append(val)
            last_fmt = ""
            i += 2
            continue
        i += 1
    return inputs, uses_nonfile_demuxer


def ensure_protocol_whitelist(cmd: Sequence[str], *, whitelist: str = "file") -> list[str]:
    """Insert `-protocol_whitelist file` immediately before every local-file `-i` input (skipping lavfi/pipe)."""
    cmd_list = [str(x) for x in cmd]
    if not any(_is_ffmpeg_bin(tok) for tok in cmd_list):
        return cmd_list

    out: list[str] = []
    last_fmt = ""
    has_wl_for_next = False
    i = 0
    while i < len(cmd_list):
        tok = cmd_list[i]
        if tok == "-protocol_whitelist" and i + 1 < len(cmd_list):
            has_wl_for_next = True
            out.extend([tok, cmd_list[i + 1]])
            i += 2
            continue
        if tok == "-f" and i + 1 < len(cmd_list):
            last_fmt = cmd_list[i + 1].lower()
            out.extend([tok, cmd_list[i + 1]])
            i += 2
            continue
        if tok == "-i" and i + 1 < len(cmd_list):
            val = cmd_list[i + 1]
            is_nonfile = last_fmt == "lavfi" or val == "-" or val.startswith("pipe:")
            if not is_nonfile and not has_wl_for_next:
                out.extend(["-protocol_whitelist", whitelist])
            out.extend([tok, val])
            last_fmt = ""
            has_wl_for_next = False
            i += 2
            continue
        out.append(tok)
        i += 1
    return out


class FFmpegDurationError(FFmpegGuardError):
    """Raised when post-encode ffprobe duration fails sanity bounds."""


def _tokenize_cmd(cmd: str | Sequence[str]) -> list[str]:
    if not isinstance(cmd, str):
        return [str(t) for t in cmd if str(t) != ""]
    try:
        return shlex.split(cmd)
    except ValueError:
        return cmd.split()


def _extract_filter_expressions(tokens: Sequence[str]) -> list[str]:
    exprs: list[str] = []
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if tok in ("-filter_complex", "-lavfi", "-vf", "-filter:v"):
            if i + 1 < len(tokens):
                exprs.append(tokens[i + 1])
                i += 2
                continue
        elif tok.startswith(("-filter_complex=", "-lavfi=", "-vf=", "-filter:v=")):
            exprs.append(tok.split("=", 1)[1])
        i += 1
    if not exprs:
        # Fallback for partial/interpolated command snippets
        joined = " ".join(tokens)
        if _FILTER_TOKEN_RE.search(joined):
            exprs.append(joined)
    return exprs


def _analyze_inputs_and_outputs(tokens: Sequence[str]) -> tuple[list[dict[str, Any]], dict[str, bool]]:
    """Split FFmpeg flags into per-`-i` input groups and trailing output options."""
    inputs: list[dict[str, Any]] = []
    cur: dict[str, Any] = {"loop": None, "bounded": False}

    # Skip leading wrapper binaries/args up to `ffmpeg`
    start = 0
    for idx, tok in enumerate(tokens):
        if _is_ffmpeg_bin(tok):
            start = idx + 1
            break

    i = start
    while i < len(tokens):
        tok = tokens[i]
        nxt = tokens[i + 1] if i + 1 < len(tokens) else ""
        if tok == "-loop" and nxt == "1":
            cur["loop"] = "-loop 1"
            i += 2
            continue
        if tok == "-stream_loop" and nxt == "-1":
            cur["loop"] = "-stream_loop -1"
            i += 2
            continue
        if tok in ("-t", "-frames:v", "-vframes") and nxt:
            cur["bounded"] = True
            i += 2
            continue
        if tok.startswith(("-t=", "-frames:v=", "-vframes=")):
            cur["bounded"] = True
            i += 1
            continue
        if tok == "-i" and nxt:
            inputs.append(cur)
            cur = {"loop": None, "bounded": False}
            i += 2
            continue
        i += 1

    # Remaining flags after the last `-i` apply to the output
    return inputs, {"bounded": bool(cur["bounded"])}


def check_command_loop_safety(cmd: str | Sequence[str]) -> str | None:
    """Return an error reason if `cmd` pairs `-loop 1`/`-stream_loop -1` with a
    multi-input video filter without proper filter-level `shortest=1`/`eof_action=endall`
    on every framesync stage OR explicit `-t`/`-frames:v` on the looped input or output.
    Returns None when safe.
    """
    tokens = _tokenize_cmd(cmd)
    if not any(_is_ffmpeg_bin(t) or _FFMPEG_CMD_RE.fullmatch(t) for t in tokens):
        return None

    inputs, output_opts = _analyze_inputs_and_outputs(tokens)
    unbounded_loops = [inp["loop"] for inp in inputs if inp["loop"] and not inp["bounded"]]
    if not unbounded_loops:
        return None

    filter_exprs = _extract_filter_expressions(tokens)
    stages: list[tuple[str, str]] = []
    for expr in filter_exprs:
        for m in _FILTER_TOKEN_RE.finditer(expr):
            stages.append((m.group(1), m.group(2)))
    if not stages:
        return None

    if output_opts["bounded"]:
        return None

    bad_stages: list[str] = []
    for fname, fargs in stages:
        if fname in NON_FRAMESYNC_MULTI_INPUT_FILTERS:
            bad_stages.append(fname)
        elif not _FILTER_BOUND_RE.search(fargs):
            bad_stages.append(fname)

    if not bad_stages:
        return None

    return (
        f"unguarded `{unbounded_loops[0]}` with multi-input filter `{bad_stages[0]}` "
        "(missing `-t`/`-frames:v` on the looped input or output, or filter-level "
        "`shortest=1`/`eof_action=endall` on every framesync stage; output-level `-shortest` alone can loop infinitely)"
    )


def _ast_expr_to_text(node: ast.AST, str_vars: Mapping[str, str] | None = None) -> str | None:
    if isinstance(node, ast.Name) and str_vars and node.id in str_vars:
        return str_vars[node.id]
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        parts: list[str] = []
        for v in node.values:
            if isinstance(v, ast.Constant) and isinstance(v.value, str):
                parts.append(v.value)
            elif isinstance(v, ast.FormattedValue):
                inner = _ast_expr_to_text(v.value, str_vars)
                parts.append(inner if inner is not None else "ARG")
            else:
                parts.append("ARG")
        return "".join(parts)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left = _ast_expr_to_text(node.left, str_vars)
        right = _ast_expr_to_text(node.right, str_vars)
        if left is not None and right is not None:
            return left + right
    if isinstance(node, ast.Call):
        if isinstance(node.func, ast.Name) and node.func.id == "str":
            return "ARG"
        if isinstance(node.func, ast.Attribute) and node.func.attr == "format":
            base = _ast_expr_to_text(node.func.value, str_vars)
            if base is not None:
                return re.sub(r"\{[^}]*\}", "ARG", base)
    return None


def _collect_seq_tokens(node: ast.AST, str_vars: Mapping[str, str] | None = None) -> list[str]:
    if not isinstance(node, (ast.List, ast.Tuple)):
        return []
    out: list[str] = []
    for elt in node.elts:
        if isinstance(elt, ast.Starred):
            out.append("ARG")
            continue
        txt = _ast_expr_to_text(elt, str_vars)
        out.append(txt if txt is not None else "ARG")
    return out


def _is_docstring_stmt(stmt: ast.stmt, idx: int) -> bool:
    return (
        idx == 0
        and isinstance(stmt, ast.Expr)
        and isinstance(stmt.value, ast.Constant)
        and isinstance(stmt.value.value, str)
    )


def _is_ffmpeg_tokens(toks: Sequence[str]) -> bool:
    return any(_is_ffmpeg_bin(t) for t in toks)


def _extract_python_scope_commands(
    stmts: Sequence[ast.stmt],
    inherited_str_vars: Mapping[str, str] | None = None,
) -> list[tuple[int, list[str]]]:
    found: list[tuple[int, list[str]]] = []
    cmd_vars: dict[str, tuple[int, list[str]]] = {}
    str_vars: dict[str, str] = dict(inherited_str_vars or {})

    def _flush_var(vname: str) -> None:
        if vname in cmd_vars:
            found.append(cmd_vars.pop(vname))

    def _scan_inline_exprs(root: ast.AST) -> None:
        for sub in ast.walk(root):
            if isinstance(sub, (ast.List, ast.Tuple)):
                toks = _collect_seq_tokens(sub, str_vars)
                if _is_ffmpeg_tokens(toks):
                    found.append((getattr(sub, "lineno", 1), toks))
            elif isinstance(sub, (ast.Constant, ast.JoinedStr)):
                txt = _ast_expr_to_text(sub, str_vars)
                if txt and _FFMPEG_CMD_RE.search(txt) and ("-i " in txt or "-filter_complex" in txt or "-vf " in txt):
                    found.append((getattr(sub, "lineno", 1), _tokenize_cmd(txt)))

    for idx, stmt in enumerate(stmts):
        if _is_docstring_stmt(stmt, idx):
            continue
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            found.extend(_extract_python_scope_commands(stmt.body, str_vars))
            continue

        if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name):
            vname = stmt.targets[0].id
            # Support `cmd = cmd + [...]`
            if isinstance(stmt.value, ast.BinOp) and isinstance(stmt.value.op, ast.Add):
                if isinstance(stmt.value.left, ast.Name) and stmt.value.left.id == vname and vname in cmd_vars:
                    toks = _collect_seq_tokens(stmt.value.right, str_vars)
                    cmd_vars[vname][1].extend(toks if toks else ["ARG"])
                    continue
            toks = _collect_seq_tokens(stmt.value, str_vars)
            if _is_ffmpeg_tokens(toks):
                _flush_var(vname)
                cmd_vars[vname] = (stmt.lineno, list(toks))
                continue
            s_val = _ast_expr_to_text(stmt.value, str_vars)
            if s_val is not None:
                str_vars[vname] = s_val
        elif isinstance(stmt, ast.AugAssign) and isinstance(stmt.target, ast.Name) and isinstance(stmt.op, ast.Add):
            vname = stmt.target.id
            if vname in cmd_vars:
                toks = _collect_seq_tokens(stmt.value, str_vars)
                cmd_vars[vname][1].extend(toks if toks else ["ARG"])
                continue
            if vname in str_vars:
                s_add = _ast_expr_to_text(stmt.value, str_vars)
                if s_add is not None:
                    str_vars[vname] += s_add
        elif (
            isinstance(stmt, ast.Expr)
            and isinstance(stmt.value, ast.Call)
            and isinstance(stmt.value.func, ast.Attribute)
            and isinstance(stmt.value.func.value, ast.Name)
            and stmt.value.func.value.id in cmd_vars
            and stmt.value.func.attr in ("extend", "append")
            and len(stmt.value.args) == 1
        ):
            vname = stmt.value.func.value.id
            arg = stmt.value.args[0]
            if stmt.value.func.attr == "extend":
                toks = _collect_seq_tokens(arg, str_vars)
                cmd_vars[vname][1].extend(toks if toks else ["ARG"])
            else:
                txt = _ast_expr_to_text(arg, str_vars)
                cmd_vars[vname][1].append(txt if txt is not None else "ARG")
            continue

        nested_blocks: list[Sequence[ast.stmt]] = []
        for field in ("body", "orelse", "finalbody"):
            val = getattr(stmt, field, None)
            if isinstance(val, list):
                nested_blocks.append(val)
        if isinstance(stmt, ast.Try):
            for h in stmt.handlers:
                nested_blocks.append(h.body)
        if nested_blocks:
            for blk in nested_blocks:
                for sub_stmt in blk:
                    if isinstance(sub_stmt, ast.AugAssign) and isinstance(sub_stmt.target, ast.Name) and sub_stmt.target.id in cmd_vars:
                        toks = _collect_seq_tokens(sub_stmt.value, str_vars)
                        cmd_vars[sub_stmt.target.id][1].extend(toks if toks else ["ARG"])
                    elif (
                        isinstance(sub_stmt, ast.Assign)
                        and len(sub_stmt.targets) == 1
                        and isinstance(sub_stmt.targets[0], ast.Name)
                        and isinstance(sub_stmt.value, ast.BinOp)
                        and isinstance(sub_stmt.value.op, ast.Add)
                        and isinstance(sub_stmt.value.left, ast.Name)
                        and sub_stmt.value.left.id == sub_stmt.targets[0].id
                        and sub_stmt.targets[0].id in cmd_vars
                    ):
                        toks = _collect_seq_tokens(sub_stmt.value.right, str_vars)
                        cmd_vars[sub_stmt.targets[0].id][1].extend(toks if toks else ["ARG"])
                    elif (
                        isinstance(sub_stmt, ast.Expr)
                        and isinstance(sub_stmt.value, ast.Call)
                        and isinstance(sub_stmt.value.func, ast.Attribute)
                        and isinstance(sub_stmt.value.func.value, ast.Name)
                        and sub_stmt.value.func.value.id in cmd_vars
                        and sub_stmt.value.func.attr in ("extend", "append")
                        and len(sub_stmt.value.args) == 1
                    ):
                        vname = sub_stmt.value.func.value.id
                        arg = sub_stmt.value.args[0]
                        if sub_stmt.value.func.attr == "extend":
                            toks = _collect_seq_tokens(arg, str_vars)
                            cmd_vars[vname][1].extend(toks if toks else ["ARG"])
                        else:
                            txt = _ast_expr_to_text(arg, str_vars)
                            cmd_vars[vname][1].append(txt if txt is not None else "ARG")
                found.extend(_extract_python_scope_commands(blk, str_vars))
        else:
            _scan_inline_exprs(stmt)

    for item in cmd_vars.values():
        found.append(item)
    return found


def extract_ffmpeg_commands_from_python(source: str) -> list[tuple[int, list[str]]]:
    """Extract (lineno, token_list) pairs for FFmpeg commands in Python source."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return []
    return _extract_python_scope_commands(tree.body)


def _strip_bash_comments_and_join(source: str) -> list[tuple[int, str]]:
    """Join bash line continuations and strip unquoted # comments, preserving start line numbers."""
    logical: list[tuple[int, str]] = []
    cur_parts: list[str] = []
    cur_start = 1
    in_sq = False
    in_dq = False

    for lineno, raw in enumerate(source.splitlines(), start=1):
        if not cur_parts:
            cur_start = lineno
        out_chars: list[str] = []
        i = 0
        n = len(raw)
        escaped = False
        ends_with_cont = False
        while i < n:
            ch = raw[i]
            if escaped:
                out_chars.append(ch)
                escaped = False
                i += 1
                continue
            if ch == "\\" and not in_sq:
                if i == n - 1:
                    ends_with_cont = True
                    break
                escaped = True
                out_chars.append(ch)
                i += 1
                continue
            if ch == "'" and not in_dq:
                in_sq = not in_sq
                out_chars.append(ch)
            elif ch == '"' and not in_sq:
                in_dq = not in_dq
                out_chars.append(ch)
            elif ch == "#" and not in_sq and not in_dq and (i == 0 or raw[i - 1].isspace() or raw[i - 1] in ";(&|"):
                break
            else:
                out_chars.append(ch)
            i += 1

        seg = "".join(out_chars)
        cur_parts.append(seg)
        if not ends_with_cont:
            joined = " ".join(p.strip() for p in cur_parts if p.strip())
            if joined:
                logical.append((cur_start, joined))
            cur_parts = []
    if cur_parts:
        joined = " ".join(p.strip() for p in cur_parts if p.strip())
        if joined:
            logical.append((cur_start, joined))
    return logical


def _split_bash_statements(line: str) -> list[str]:
    stmts: list[str] = []
    cur: list[str] = []
    in_sq = False
    in_dq = False
    i = 0
    n = len(line)
    while i < n:
        ch = line[i]
        if ch == "\\" and not in_sq and i + 1 < n:
            cur.append(ch)
            cur.append(line[i + 1])
            i += 2
            continue
        if ch == "'" and not in_dq:
            in_sq = not in_sq
            cur.append(ch)
            i += 1
            continue
        if ch == '"' and not in_sq:
            in_dq = not in_dq
            cur.append(ch)
            i += 1
            continue
        if not in_sq and not in_dq:
            if line[i:i + 2] in ("&&", "||"):
                s = "".join(cur).strip()
                if s:
                    stmts.append(s)
                cur = []
                i += 2
                continue
            if ch == ";":
                s = "".join(cur).strip()
                if s:
                    stmts.append(s)
                cur = []
                i += 1
                continue
        cur.append(ch)
        i += 1
    s = "".join(cur).strip()
    if s:
        stmts.append(s)
    return stmts


def extract_ffmpeg_commands_from_bash(source: str) -> list[tuple[int, str]]:
    """Extract (lineno, statement) pairs invoking ffmpeg from Bash source."""
    found: list[tuple[int, str]] = []
    for lineno, line in _strip_bash_comments_and_join(source):
        for stmt in _split_bash_statements(line):
            if _FFMPEG_CMD_RE.search(stmt):
                found.append((lineno, stmt))
    return found


def audit_ffmpeg_loop_safety_in_text(source: str, *, kind: str, rel_path: str = "<snippet>") -> list[str]:
    """Audit Python (`kind='py'`) or Bash (`kind='sh'`) source text for unsafe ffmpeg loop + filter commands."""
    cmds: Sequence[tuple[int, str | Sequence[str]]] = (
        extract_ffmpeg_commands_from_python(source)
        if kind == "py"
        else extract_ffmpeg_commands_from_bash(source)
    )
    errors: list[str] = []
    seen: set[tuple[int, str]] = set()
    for lineno, cmd in cmds:
        reason = check_command_loop_safety(cmd)
        if reason:
            key = (lineno, reason)
            if key not in seen:
                seen.add(key)
                errors.append(f"{rel_path}:{lineno}: {reason}")
    return errors


def probe_video_info(path: str | Path, *, timeout: float = 15.0) -> dict[str, Any]:
    """Probe duration, r_frame_rate, dimensions, and audio presence via ffprobe."""
    p = Path(path)
    if not p.is_file():
        raise FileNotFoundError(f"Media file not found: {p}")
    cmd = [
        "ffprobe",
        "-v", "error",
        "-show_entries", "format=duration:stream=codec_type,width,height,r_frame_rate",
        "-of", "json",
        str(p),
    ]
    proc = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout, check=False)
    if proc.returncode != 0:
        raise FFmpegGuardError(f"ffprobe failed on {p} (rc={proc.returncode}): {proc.stderr.strip()}")
    data = json.loads(proc.stdout or "{}")
    dur_raw = (data.get("format") or {}).get("duration")
    try:
        duration_s = float(dur_raw)
    except (TypeError, ValueError) as exc:
        raise FFmpegDurationError(f"ffprobe returned invalid duration {dur_raw!r} for {p}") from exc
    if not math.isfinite(duration_s) or duration_s <= 0.0:
        raise FFmpegDurationError(f"ffprobe returned non-positive duration {duration_s!r} for {p}")
    streams = data.get("streams") or []
    v_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
    a_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)
    return {
        "duration_s": duration_s,
        "width": int(v_stream["width"]) if v_stream and v_stream.get("width") else None,
        "height": int(v_stream["height"]) if v_stream and v_stream.get("height") else None,
        "r_frame_rate": str(v_stream.get("r_frame_rate") or "30/1") if v_stream else "30/1",
        "has_audio": a_stream is not None,
    }


def probe_video_stream(
    path: str | Path,
    *,
    default_pix_fmt: str = "unknown",
    timeout: float = 15.0,
) -> tuple[int, int, str, str]:
    """Probe primary video stream `(width, height, r_frame_rate, pix_fmt)` via ffprobe JSON output."""
    if isinstance(timeout, bool) or not math.isfinite(timeout) or timeout <= 0.0:
        raise ValueError(f"timeout must be positive and finite, got {timeout!r}")
    p = Path(path)
    if not p.is_file():
        raise FileNotFoundError(f"Media file not found: {p}")
    cmd = [
        "ffprobe",
        "-v", "error",
        "-select_streams", "v:0",
        "-show_entries", "stream=width,height,r_frame_rate,pix_fmt,side_data_list:stream_tags=rotate",
        "-of", "json",
        str(p),
    ]
    try:
        proc = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout, check=False)
    except subprocess.TimeoutExpired as exc:
        raise FFmpegTimeoutError(f"ffprobe timed out after {timeout:.1f}s on {p}") from exc
    if proc.returncode != 0:
        raise FFmpegGuardError(f"ffprobe failed on {p} (rc={proc.returncode}): {proc.stderr.strip()}")
    try:
        data = json.loads(proc.stdout or "{}")
    except json.JSONDecodeError as exc:
        raise FFmpegGuardError(f"ffprobe returned invalid JSON for {p}: {exc}") from exc
    if not isinstance(data, dict):
        raise FFmpegGuardError(f"ffprobe returned non-object JSON for {p}")
    streams = data.get("streams")
    if not isinstance(streams, list) or not streams or not isinstance(streams[0], dict):
        raise FFmpegGuardError(f"ffprobe found no video stream in {p}")
    st = streams[0]
    raw_w, raw_h = st.get("width"), st.get("height")
    if isinstance(raw_w, bool) or isinstance(raw_h, bool) or not isinstance(raw_w, int) or not isinstance(raw_h, int):
        raise FFmpegGuardError(f"ffprobe returned non-integer dimensions for {p}: {raw_w!r}x{raw_h!r}")
    if raw_w <= 0 or raw_h <= 0:
        raise FFmpegGuardError(f"Invalid video dimensions {raw_w}x{raw_h} for {p}")
    rotation = 0.0
    tags = st.get("tags")
    if isinstance(tags, dict) and tags.get("rotate") is not None:
        try:
            rotation = float(tags["rotate"])
        except (TypeError, ValueError):
            rotation = 0.0
    for sd in st.get("side_data_list") or []:
        if isinstance(sd, dict) and sd.get("rotation") is not None:
            try:
                rotation = float(sd["rotation"])
                break
            except (TypeError, ValueError):
                pass
    if math.isfinite(rotation) and int(round(abs(rotation))) % 180 == 90:
        raw_w, raw_h = raw_h, raw_w
    fps_str = str(st.get("r_frame_rate") or "").strip()
    fps_ok = False
    if "/" in fps_str:
        parts = fps_str.split("/")
        if len(parts) == 2:
            try:
                num, den = float(parts[0]), float(parts[1])
                fps_ok = math.isfinite(num) and math.isfinite(den) and num > 0.0 and den > 0.0
            except ValueError:
                fps_ok = False
    elif fps_str:
        try:
            fps_val = float(fps_str)
            fps_ok = math.isfinite(fps_val) and fps_val > 0.0
        except ValueError:
            fps_ok = False
    if not fps_ok:
        raise FFmpegGuardError(f"Invalid r_frame_rate {fps_str!r} for {p}")
    pix_fmt = str(st.get("pix_fmt") or "").strip() or default_pix_fmt
    return raw_w, raw_h, fps_str, pix_fmt


def probe_duration(path: str | Path, *, timeout: float = 15.0) -> float:
    """Return finite positive duration in seconds from ffprobe."""
    return float(probe_video_info(path, timeout=timeout)["duration_s"])


def validate_ffmpeg_cmd(cmd: Sequence[str]) -> None:
    """Raise FFmpegGuardError if `cmd` violates the `-loop 1` + multi-input filter safety rule."""
    reason = check_command_loop_safety(cmd)
    if reason:
        raise FFmpegGuardError(f"Refused unsafe FFmpeg command: {reason}")


def _ensure_nostdin(cmd: Sequence[str]) -> list[str]:
    cmd_list = [str(x) for x in cmd]
    if "-nostdin" in cmd_list:
        return cmd_list
    for idx, tok in enumerate(cmd_list):
        if _is_ffmpeg_bin(tok):
            return cmd_list[: idx + 1] + ["-nostdin"] + cmd_list[idx + 1 :]
    return cmd_list


def run_ffmpeg_safe(
    cmd: Sequence[str],
    *,
    output_path: str | Path | None = None,
    primary_input: str | Path | None = None,
    expected_duration_s: float | None = None,
    max_duration_ratio: float = 2.0,
    min_duration_ratio: float | None = None,
    timeout: float = 600.0,
    check_loop_guard: bool = True,
    check_protocol_whitelist: bool = True,
    cwd: str | Path | None = None,
    env: Mapping[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run FFmpeg with loop-guard, input/output safety, -protocol_whitelist file, process-tree timeout cleanup, and ffprobe sanity check."""
    if timeout <= 0 or not math.isfinite(timeout):
        raise ValueError(f"timeout must be > 0 (got {timeout})")
    if max_duration_ratio <= 0 or not math.isfinite(max_duration_ratio):
        raise ValueError(f"max_duration_ratio must be > 0 (got {max_duration_ratio})")

    cmd_list = _ensure_nostdin(cmd)
    cli_inputs, _ = _extract_cli_inputs(cmd_list)
    if cli_inputs:
        check_input_safety(cli_inputs)
    if output_path is not None:
        check_output_is_input(cli_inputs, output_path)
    if check_protocol_whitelist:
        cmd_list = ensure_protocol_whitelist(cmd_list)
    if check_loop_guard:
        validate_ffmpeg_cmd(cmd_list)

    exp_dur: float | None = None
    if expected_duration_s is not None:
        exp_dur = float(expected_duration_s)
        if not math.isfinite(exp_dur) or exp_dur <= 0.0:
            raise ValueError(f"expected_duration_s must be positive finite (got {expected_duration_s})")
    elif primary_input is not None:
        exp_dur = probe_duration(primary_input)

    out_existed_before = (Path(output_path).exists() or Path(output_path).is_symlink()) if output_path is not None else False
    use_new_session = os.name != "nt"

    def _cleanup_partial() -> None:
        if output_path is not None and not out_existed_before:
            out_p = Path(output_path)
            if out_p.is_file() and not out_p.is_symlink():
                try:
                    out_p.unlink()
                except OSError:
                    pass

    if subprocess.run is not _ORIG_SUBPROCESS_RUN:
        try:
            proc = subprocess.run(
                cmd_list,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=timeout,
                cwd=cwd,
                env=dict(env) if env is not None else None,
                start_new_session=use_new_session,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            _cleanup_partial()
            raise FFmpegTimeoutError(
                f"FFmpeg timed out after {timeout:g}s (exit 124, kind=timeout): "
                f"{' '.join(shlex.quote(c) for c in cmd_list[:12])}"
            ) from exc
    else:
        proc_obj = subprocess.Popen(
            cmd_list,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            cwd=cwd,
            env=dict(env) if env is not None else None,
            start_new_session=use_new_session,
        )
        try:
            stdout_txt, stderr_txt = proc_obj.communicate(timeout=timeout)
        except subprocess.TimeoutExpired as exc:
            if use_new_session and hasattr(os, "killpg"):
                try:
                    os.killpg(proc_obj.pid, signal.SIGKILL)
                except OSError:
                    proc_obj.kill()
            else:
                proc_obj.kill()
            try:
                proc_obj.wait(timeout=5)
            except Exception:
                pass
            _cleanup_partial()
            raise FFmpegTimeoutError(
                f"FFmpeg timed out after {timeout:g}s (exit 124, kind=timeout): "
                f"{' '.join(shlex.quote(c) for c in cmd_list[:12])}"
            ) from exc
        proc = subprocess.CompletedProcess(cmd_list, proc_obj.returncode, stdout_txt, stderr_txt)

    if proc.returncode != 0:
        tail = (proc.stderr or proc.stdout or "").strip()[-600:]
        raise FFmpegGuardError(f"FFmpeg failed (rc={proc.returncode}): {tail}")

    if output_path is not None:
        out_p = Path(output_path)
        if not out_p.is_file() or out_p.stat().st_size == 0:
            raise FFmpegGuardError(f"FFmpeg produced missing or empty output: {out_p}")
        out_dur = probe_duration(out_p)
        if exp_dur is not None:
            limit = exp_dur * max_duration_ratio
            if out_dur > limit:
                raise FFmpegDurationError(
                    f"Output duration {out_dur:.3f}s exceeds {max_duration_ratio:g}x expected "
                    f"{exp_dur:.3f}s (limit {limit:.3f}s) for {out_p}"
                )
            if min_duration_ratio is not None and out_dur < exp_dur * min_duration_ratio:
                raise FFmpegDurationError(
                    f"Output duration {out_dur:.3f}s is below {min_duration_ratio:g}x expected "
                    f"{exp_dur:.3f}s for {out_p}"
                )
    return proc


def _parse_fps_float(fps: str | float) -> float:
    if isinstance(fps, bool):
        raise ValueError(f"fps must be positive and finite (got {fps!r})")
    if isinstance(fps, (int, float)):
        val = float(fps)
    else:
        raw = str(fps).strip()
        if "/" in raw:
            parts = raw.split("/")
            if len(parts) != 2:
                raise ValueError(f"fps fraction must have form num/den (got {fps!r})")
            num, den = float(parts[0]), float(parts[1])
            if not (math.isfinite(num) and math.isfinite(den) and num > 0.0 and den > 0.0):
                raise ValueError(f"fps fraction must have positive finite terms (got {fps!r})")
            val = num / den
        else:
            val = float(raw)
    if not math.isfinite(val) or val <= 0.0:
        raise ValueError(f"fps must be positive and finite (got {fps!r})")
    return val


# LGPL-2.1+ luma-lift default (replaces legacy GPL eq filter; matches skills/broll-fair-use-sourcing/SKILL.md:68;
# max(val-16,0) prevents FFmpeg rc=234 pow(negative, frac) LUT evaluation error when val < 16).
DEFAULT_BOOST_FILTER = "lutyuv=y='clip(pow(max(val-16,0)/219,1/1.18)*219+16,16,235)'"


def build_masked_overlay_cmd(
    primary_video: str | Path,
    mask_image: str | Path,
    output_path: str | Path,
    *,
    duration_s: float,
    fps: str | float = "30/1",
    size: tuple[int, int] | None = None,
    boost_filter: str = DEFAULT_BOOST_FILTER,
    pix_fmt: str = "yuv420p",
    codec_args: Sequence[str] | None = None,
    allow_cpu_fallback: bool = False,
    frames: int | None = None,
    copy_audio: bool = False,
    mode: str = "alphamerge_overlay",
) -> list[str]:
    """Build a bounded FFmpeg command for masked still / luma-boost compositing.

    Resolves default `codec_args` via `house_standards.resolve_final_encode_args()` (Owner Directive #3:
    NVENC default; refuses silent CPU fallback unless `allow_cpu_fallback=True` or CPU test mode).
    Uses `alphamerge=shortest=1:eof_action=endall` + `overlay=0:0:shortest=1:eof_action=endall`
    (default) or `maskedmerge` (with trimmed full-range YUV444 mask via `mergeplanes`) plus
    explicit `-loop 1 -framerate <fps> -t <dur>` on the mask input and explicit `-t <dur>`
    (or `-frames:v`) on the output.
    """
    dur = float(duration_s)
    if not math.isfinite(dur) or dur <= 0.0:
        raise ValueError(f"duration_s must be > 0 (got {duration_s})")
    if frames is not None and int(frames) <= 0:
        raise ValueError(f"frames must be > 0 (got {frames})")
    if mode not in ("alphamerge_overlay", "maskedmerge"):
        raise ValueError(f"Unsupported mode {mode!r}; use 'alphamerge_overlay' or 'maskedmerge'")
    fps_val = _parse_fps_float(fps)
    if codec_args is None and pix_fmt != "yuv420p":
        raise ValueError(
            f"Default house encode args target yuv420p; pass explicit codec_args for pix_fmt={pix_fmt!r}"
        )
    eff_codec_args = (
        list(codec_args)
        if codec_args is not None
        else house_standards.resolve_final_encode_args(
            fps_val, allow_cpu_fallback=allow_cpu_fallback
        )
    )

    mask_in_t = dur + 0.25
    fps_s = str(fps).strip().replace(" ", "")
    scale_part = f"scale={int(size[0])}:{int(size[1])}:flags=bilinear," if size else ""

    if mode == "alphamerge_overlay":
        fc = (
            f"[0:v]split=2[base][src];"
            f"[src]{boost_filter},format=yuva444p[lit];"
            f"[1:v]{scale_part}format=gray[mask];"
            f"[lit][mask]alphamerge=shortest=1:eof_action=endall[fg];"
            f"[base]format=yuv444p[base_444];"
            f"[base_444][fg]overlay=0:0:shortest=1:eof_action=endall:format=yuv444,format={pix_fmt}[out]"
        )
    else:
        # Replicate full-range 0..255 gray mask across Y/U/V planes without TV-range crush or 128-chroma bleed
        fc = (
            f"[0:v]split=2[base][src];"
            f"[src]{boost_filter},format=yuv444p[lit];"
            f"[base]format=yuv444p[base_444];"
            f"[1:v]trim=duration={dur:.6f},{scale_part}format=gray,split=3[my][mu][mv];"
            f"[my][mu][mv]mergeplanes=0x001020:yuv444p[mask];"
            f"[base_444][lit][mask]maskedmerge,format={pix_fmt}[out]"
        )

    # Budget concurrent thread caps across filter_complex + inputs + output so sum <= 7.
    cmd = [
        *(["nice", "-n", "10"] if shutil.which("nice") else []),
        "ffmpeg", "-nostdin", "-v", "error", "-y",
        "-filter_complex_threads", "2",
        "-threads", "2", "-i", str(primary_video),
        "-threads", "1", "-loop", "1", "-framerate", fps_s, "-t", f"{mask_in_t:.6f}", "-i", str(mask_image),
        "-filter_complex", fc,
        "-map", "[out]", "-threads", "2",
    ]
    if copy_audio:
        cmd += ["-map", "0:a?", "-c:a", "copy"]
    else:
        cmd += ["-an"]
    cmd += [*eff_codec_args]
    if not any(tok == "-pix_fmt" or tok.startswith("-pix_fmt:") for tok in eff_codec_args):
        cmd += ["-pix_fmt", pix_fmt]
    cmd += ["-t", f"{dur:.6f}"]
    if frames is not None:
        cmd += ["-frames:v", str(int(frames))]
    cmd.append(str(output_path))
    return cmd


def apply_masked_still(
    primary_video: str | Path,
    mask_image: str | Path,
    output_path: str | Path,
    *,
    boost_filter: str = DEFAULT_BOOST_FILTER,
    pix_fmt: str = "yuv420p",
    codec_args: Sequence[str] | None = None,
    allow_cpu_fallback: bool = False,
    frames: int | None = None,
    copy_audio: bool | None = None,
    mode: str = "alphamerge_overlay",
    timeout: float = 600.0,
    max_duration_ratio: float = 2.0,
) -> Path:
    """Safely composite a masked boost/still over `primary_video` with timeout and ffprobe duration sanity check."""
    info = probe_video_info(primary_video)
    dur = float(info["duration_s"])
    use_audio = info["has_audio"] if copy_audio is None else bool(copy_audio)
    size = (int(info["width"]), int(info["height"])) if info.get("width") and info.get("height") else None

    out_p = Path(output_path)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    tmp_p = out_p.with_name(f".{out_p.name}.{os.getpid()}.tmp{out_p.suffix or '.mp4'}")
    cmd = build_masked_overlay_cmd(
        primary_video,
        mask_image,
        tmp_p,
        duration_s=dur,
        fps=info["r_frame_rate"],
        size=size,
        boost_filter=boost_filter,
        pix_fmt=pix_fmt,
        codec_args=codec_args,
        allow_cpu_fallback=allow_cpu_fallback,
        frames=frames,
        copy_audio=use_audio,
        mode=mode,
    )
    try:
        run_ffmpeg_safe(
            cmd,
            output_path=tmp_p,
            expected_duration_s=dur,
            max_duration_ratio=max_duration_ratio,
            timeout=timeout,
        )
        os.replace(tmp_p, out_p)
    finally:
        if tmp_p.exists():
            tmp_p.unlink()
    return out_p


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Safe FFmpeg guards & masked still compositing helper.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_ms = sub.add_parser("masked-still", help="Apply a bounded masked still filter over a primary video.")
    p_ms.add_argument("primary_video")
    p_ms.add_argument("mask_image")
    p_ms.add_argument("output_path")
    p_ms.add_argument("--boost-filter", default=DEFAULT_BOOST_FILTER)
    p_ms.add_argument("--pix-fmt", default="yuv420p")
    p_ms.add_argument("--allow-cpu-fallback", action="store_true")
    p_ms.add_argument("--mode", choices=("alphamerge_overlay", "maskedmerge"), default="alphamerge_overlay")
    p_ms.add_argument("--timeout", type=float, default=600.0)
    p_ms.add_argument("--max-duration-ratio", type=float, default=2.0)

    p_chk = sub.add_parser("check-cmd", help="Validate an FFmpeg command string for loop+filter hazards.")
    p_chk.add_argument("command", help="FFmpeg command line string")

    args = ap.parse_args(list(argv) if argv is not None else None)
    if args.cmd == "check-cmd":
        err = check_command_loop_safety(args.command)
        if err:
            print(f"FAIL: {err}", file=sys.stderr)
            return 1
        print("OK")
        return 0
    if args.cmd == "masked-still":
        apply_masked_still(
            args.primary_video,
            args.mask_image,
            args.output_path,
            boost_filter=args.boost_filter,
            pix_fmt=args.pix_fmt,
            allow_cpu_fallback=args.allow_cpu_fallback,
            mode=args.mode,
            timeout=args.timeout,
            max_duration_ratio=args.max_duration_ratio,
        )
        print(args.output_path)
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
