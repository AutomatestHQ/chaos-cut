#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""ICM factory-vs-product & bilingual Knowledge-Bundle gate for ChaosCut (#ICM-CUT-E1).

Enforces:
  1. Factory-vs-product separation: `_shared/` holds Caliber v2.0 brand/voice rules
     while each episode owns `stages/NN_*/output/` + `check.md` first-line verdicts
     (`pass` | `fail: <why>`). Episode outputs must never declare writes into `_shared/`.
  2. Bilingual Arabic + English Unicode-safe verbatim transcript quote verification
     (NFC normalization, zero-width stripping, optional Arabic diacritic/tatweel folding).
  3. Reversed/non-finite timestamp-range rejection (`end_s < start_s`, negative, NaN/Inf, #51).
  4. EN/AR ellipsis-cut negation-drop detection (`not`, `never`, `لا`, `لم`, `لن`, `ليس`,
     `مش`, `بدون`, `مكانش`, etc. dropped across an ellipsis cut `...` / `…`).
  5. `_meta/keep-out.txt` PII/embargo phrase blocking (comments `#` ignored).

Zero personal names, channel handles, or Drive IDs (CWE-798 clean).
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import stat
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any

STAGE_DIR_RE = re.compile(r"^(\d{2})_([A-Za-z0-9._-]+)$")
CHECK_PASS_RE = re.compile(r"^pass(?:\s*(?::|\(|-)\s*.*)?$", re.IGNORECASE)
CHECK_FAIL_WORD_RE = re.compile(r"\b(?:fail|failed|failing|failure)\b", re.IGNORECASE)
CHECK_FAIL_RE = re.compile(r"^fail:\s*(.+)$", re.IGNORECASE)
ELLIPSIS_RE = re.compile(r"(?:\.{3,}|…+|\.(?:\s+\.){2,})")
# Arabic diacritics (tashkeel) and tatweel
AR_DIACRITICS_RE = re.compile(r"[\u064B-\u065F\u0670\u0640]")
ZERO_WIDTH_RE = re.compile(r"[\u034f\u061c\u180e\u200b-\u200f\u202a-\u202e\u2060-\u2069\ufeff\u00ad\ufe00-\ufe0f]")
WS_RE = re.compile(r"\s+")
_SHARED_REF_RE = re.compile(r"(?:\.\./)*\.?/?_shared(?:/|\\|\b)", re.IGNORECASE)
_SHARED_NEGATED_RULE_RE = re.compile(r"^\s*(?:[-*]\s+)?(?:never|do\s+not|don't|must\s+not|cannot)\b", re.IGNORECASE)
_SHARED_MUTATOR_RE = re.compile(
    r"(?:\b(?:writ(?:e|es|ing)|output(?:s|ting)?|sav(?:e|es|ing)|append(?:s|ed|ing)?|"
    r"edit(?:s|ed|ing)?|updat(?:e|es|ing)|modif(?:y|ies|ied|ying)|overwrit(?:e|es|ing)|"
    r"mutat(?:e|es|ing)|delet(?:e|es|ing)|creat(?:e|es|ing)|cop(?:y|ies|ying)|"
    r"mov(?:e|es|ing)|stor(?:e|es|ing)|persist(?:s|ed|ing)?|patch(?:es|ed|ing)?|"
    r"truncat(?:e|es|ing)|put|cp|mv|rm|tee|ln|sed|rsync|touch|dd|install|chmod|mkdir|tar|"
    r"write_text|write_bytes|shutil\.\w+|open)\b|(?<![-=])>>?(?!=))",
    re.IGNORECASE,
)
_SHARED_LINE_TARGET_RE = re.compile(
    r"(?:(?:\b(?:writ(?:e|es|ing)|output(?:s|ting)?|sav(?:e|es|ing)|append(?:s|ed|ing)?|"
    r"edit(?:s|ed|ing)?|updat(?:e|es|ing)|modif(?:y|ies|ied|ying)|overwrit(?:e|es|ing)|"
    r"mutat(?:e|es|ing)|delet(?:e|es|ing)|creat(?:e|es|ing)|cop(?:y|ies|ying)|"
    r"mov(?:e|es|ing)|stor(?:e|es|ing)|persist(?:s|ed|ing)?|patch(?:es|ed|ing)?|"
    r"truncat(?:e|es|ing)|put|cp|mv|rm|tee|ln|sed|rsync|touch|dd|install|chmod|mkdir|tar|"
    r"write_text|write_bytes|shutil\.\w+|open)\b|(?<![-=])>>?(?!=))[^\n]*?(?:\.\./)*\.?/?_shared(?:/|\\|\b)"
    r"|(?:\.\./)*\.?/?_shared(?:/|\\|\b)[^\n]{0,80}\.(?:write_text|write_bytes|unlink)\()",
    re.IGNORECASE,
)
MAX_READ_BYTES = 16 * 1024 * 1024
KEEP_OUT_SUFFIXES = frozenset({
    ".md", ".txt", ".json", ".srt", ".vtt", ".ass", ".svg",
    ".xml", ".html", ".csv", ".yaml", ".yml", ".js", ".ts", ".tsx",
})
_AR_FOLD_TABLE = str.maketrans({
    "أ": "ا", "إ": "ا", "آ": "ا", "ٱ": "ا",
    "ى": "ي", "ة": "ه", "ؤ": "و", "ئ": "ي",
})

EN_NEGATIONS = frozenset({
    "not", "never", "no", "none", "nothing", "nobody", "nowhere", "neither", "nor",
    "without", "hardly", "barely", "rarely", "seldom", "scarcely", "unless", "except",
    "impossible", "refuse", "deny", "forbid", "cannot",
    "can't", "don't", "doesn't", "didn't", "won't", "wouldn't", "shouldn't",
    "couldn't", "haven't", "hasn't", "hadn't", "mustn't", "needn't", "shan't",
    "ain't", "isn't", "aren't", "wasn't", "weren't", "daren't", "oughtn't", "mightn't",
})
AR_NEGATIONS = frozenset({
    "لا", "ولا", "فلا", "لم", "ولم", "فلم", "لن", "ولن", "فلن",
    "ليس", "وليس", "ليست", "ليسوا", "لست", "لسنا", "لستم",
    "مش", "ومش", "بدون", "وبدون", "دون", "عدم", "مستحيل", "ممنوع",
    "غير", "وغير", "بغير", "ما", "بلا", "بلاش", "مافيش", "مفيش", "مب",
    "مكانش", "ماكانش", "محدش", "ماحدش", "مبقاش", "ألا", "إلا", "الا",
})
TOKEN_RE = re.compile(r"[A-Za-z\u0600-\u06FF]+(?:'[A-Za-z]+)?")
WORD_CHAR_RE = re.compile(r"[A-Za-z0-9\u0600-\u06FF]")


@dataclass(frozen=True)
class GateIssue:
    code: str
    message: str

    def to_dict(self) -> dict[str, str]:
        return {"code": self.code, "message": self.message}


def _has_symlink_ancestor(path: Path) -> bool:
    """Walk the unresolved path from anchor/cwd and detect any symlink component."""
    cur = path if path.is_absolute() else (Path.cwd() / path)
    if cur.is_symlink():
        return True
    return any(anc.is_symlink() for anc in cur.parents)


def _read_utf8_nofollow(path: Path, *, errors: str = "strict") -> tuple[str | None, str | None]:
    """Read a regular non-symlink UTF-8 file up to MAX_READ_BYTES, returning (text, error_code)."""
    if _has_symlink_ancestor(path):
        return None, "SYMLINK_PATH_FORBIDDEN"
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(str(path), flags)
    except OSError:
        return None, "UNREADABLE_FILE"
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            return None, "NOT_REGULAR_FILE"
        if st.st_size > MAX_READ_BYTES:
            return None, "FILE_TOO_LARGE"
        chunks: list[bytes] = []
        total = 0
        while True:
            buf = os.read(fd, 65536)
            if not buf:
                break
            total += len(buf)
            if total > MAX_READ_BYTES:
                return None, "FILE_TOO_LARGE"
            chunks.append(buf)
        try:
            return b"".join(chunks).decode("utf-8", errors=errors), None
        except UnicodeDecodeError:
            return None, "INVALID_UTF8"
    finally:
        os.close(fd)


def normalize_bilingual(text: str, *, fold_arabic_diacritics: bool = True) -> str:
    """Unicode NFC-normalize, strip zero-width chars, fold quotes & Arabic diacritics, collapse whitespace."""
    out = unicodedata.normalize("NFC", text or "")
    out = ZERO_WIDTH_RE.sub("", out)
    out = (
        out.replace("\u2019", "'")
        .replace("\u2018", "'")
        .replace("\u02bc", "'")
        .replace("\u201c", '"')
        .replace("\u201d", '"')
    )
    if fold_arabic_diacritics:
        out = AR_DIACRITICS_RE.sub("", out)
    out = WS_RE.sub(" ", out).strip()
    return out


def _fold_keep_out(text: str) -> str:
    return normalize_bilingual(text).translate(_AR_FOLD_TABLE).casefold()


def _extract_negations(text: str) -> set[str]:
    norm = normalize_bilingual(text).casefold()
    folded_toks = TOKEN_RE.findall(norm)
    hits: set[str] = set()
    for t in folded_toks:
        t_ar = t.translate(_AR_FOLD_TABLE)
        if t in EN_NEGATIONS or t.endswith("n't") or t in AR_NEGATIONS or t_ar in AR_NEGATIONS:
            hits.add(t)
    return hits


def _context_writes_shared(ctx_text: str) -> bool:
    pending_mutator = False
    for raw_line in ctx_text.splitlines():
        line = raw_line.strip()
        if not line:
            pending_mutator = False
            continue
        if _SHARED_NEGATED_RULE_RE.match(line):
            pending_mutator = False
            continue
        if pending_mutator and _SHARED_REF_RE.search(line):
            return True
        if _SHARED_LINE_TARGET_RE.search(line):
            return True
        pending_mutator = bool(line.endswith(":") and _SHARED_MUTATOR_RE.search(line))
    return False


def _find_boundary_aligned(haystack: str, needle: str, start: int) -> int:
    """Find needle in haystack at or after start without splitting ASCII/Arabic word tokens."""
    pos = start
    check_left = bool(WORD_CHAR_RE.match(needle[0]))
    check_right = bool(WORD_CHAR_RE.match(needle[-1]))
    while True:
        idx = haystack.find(needle, pos)
        if idx == -1:
            return -1
        end = idx + len(needle)
        left_ok = not check_left or idx == 0 or not WORD_CHAR_RE.match(haystack[idx - 1])
        right_ok = not check_right or end == len(haystack) or not WORD_CHAR_RE.match(haystack[end])
        if left_ok and right_ok:
            return idx
        pos = idx + 1


def parse_check_md(text: str) -> tuple[str, str]:
    cleaned = text.lstrip("\ufeff")
    for raw in cleaned.splitlines():
        line = raw.strip()
        if not line:
            continue
        m_fail = CHECK_FAIL_RE.match(line)
        if m_fail:
            return "fail", m_fail.group(1).strip()
        if CHECK_PASS_RE.match(line) and "?" not in line and not CHECK_FAIL_WORD_RE.search(line):
            return "pass", line
        return "fail", f"invalid first line in check.md: {line[:120]}"
    return "fail", "empty check.md"


def load_keep_out_phrases(keep_out_path: Path) -> list[str]:
    if _has_symlink_ancestor(keep_out_path):
        raise PermissionError(f"Refusing symlinked keep-out path: {keep_out_path}")
    if not keep_out_path.exists():
        return []
    raw_text, err = _read_utf8_nofollow(keep_out_path)
    if raw_text is None:
        raise PermissionError(f"Unable to safely read keep-out path ({err}): {keep_out_path}")
    phrases: list[str] = []
    for raw in raw_text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        folded = _fold_keep_out(line)
        if folded:
            phrases.append(folded)
    return phrases


def check_keep_out(text: str, phrases: list[str]) -> list[GateIssue]:
    if not phrases:
        return []
    raw_s = text or ""
    norm_joined = _fold_keep_out(raw_s)
    norm_spaced = _fold_keep_out(ZERO_WIDTH_RE.sub(" ", raw_s))
    has_zw = bool(ZERO_WIDTH_RE.search(raw_s))
    norm_no_ws = WS_RE.sub("", norm_joined) if has_zw else ""
    issues: list[GateIssue] = []
    for phrase in phrases:
        if not phrase:
            continue
        matched = phrase in norm_joined or phrase in norm_spaced
        if not matched and has_zw:
            matched = WS_RE.sub("", phrase) in norm_no_ws
        if matched:
            issues.append(GateIssue("KEEP_OUT_MATCH", f"blocked phrase from _meta/keep-out.txt detected: {phrase!r}"))
    return issues


def check_factory_product_separation(episode_root: Path) -> list[GateIssue]:
    """Validate `_shared/` factory isolation vs per-episode `stages/NN_*/output/` + `check.md`."""
    issues: list[GateIssue] = []
    if _has_symlink_ancestor(episode_root):
        return [GateIssue("SYMLINK_PATH_FORBIDDEN", "episode_root must not traverse symlinks")]

    shared_dir = episode_root / "_shared"
    stages_dir = episode_root / "stages"

    if shared_dir.is_symlink():
        issues.append(GateIssue("SYMLINK_PATH_FORBIDDEN", "_shared/ must not be a symlink"))
    elif not shared_dir.is_dir():
        issues.append(GateIssue("MISSING_SHARED_FACTORY", "missing _shared/ factory rules directory"))

    if stages_dir.is_symlink():
        issues.append(GateIssue("SYMLINK_PATH_FORBIDDEN", "stages/ must not be a symlink"))
        return issues
    if not stages_dir.is_dir():
        issues.append(GateIssue("MISSING_STAGES_DIR", "missing stages/ product pipeline directory"))
        return issues

    all_stage_entries = sorted(stages_dir.iterdir(), key=lambda p: p.name)
    for item in all_stage_entries:
        if item.is_symlink() and not STAGE_DIR_RE.match(item.name):
            issues.append(GateIssue("SYMLINK_PATH_FORBIDDEN", f"stages/{item.name}: symlinks forbidden"))

    stage_dirs = [p for p in all_stage_entries if STAGE_DIR_RE.match(p.name) and (p.is_dir() or p.is_symlink())]
    if not stage_dirs:
        issues.append(GateIssue("NO_STAGES", "no stages/NN_*/ directories found"))
        return issues

    seen_nums: dict[str, str] = {}
    for sdir in stage_dirs:
        m = STAGE_DIR_RE.match(sdir.name)
        assert m is not None
        num = m.group(1)
        if num in seen_nums:
            issues.append(GateIssue("DUPLICATE_STAGE_NUMBER", f"{sdir.name}: duplicates stage prefix {num} ({seen_nums[num]})"))
        else:
            seen_nums[num] = sdir.name

        if sdir.is_symlink():
            issues.append(GateIssue("SYMLINK_PATH_FORBIDDEN", f"{sdir.name}: stage directory must not be a symlink"))
            continue

        ctx_path = sdir / "CONTEXT.md"
        chk_path = sdir / "check.md"
        out_dir = sdir / "output"

        if ctx_path.is_symlink():
            issues.append(GateIssue("SYMLINK_PATH_FORBIDDEN", f"{sdir.name}: CONTEXT.md must not be a symlink"))
        elif not ctx_path.is_file():
            issues.append(GateIssue("MISSING_CONTEXT", f"{sdir.name}: missing CONTEXT.md"))
        else:
            ctx_text, ctx_err = _read_utf8_nofollow(ctx_path, errors="replace")
            if ctx_text is None:
                issues.append(GateIssue(ctx_err or "UNREADABLE_FILE", f"{sdir.name}: unsafe CONTEXT.md"))
            elif _context_writes_shared(ctx_text):
                issues.append(GateIssue("SHARED_WRITE_VIOLATION", f"{sdir.name}: CONTEXT.md must not write outputs into _shared/"))

        if out_dir.is_symlink():
            issues.append(GateIssue("SYMLINK_PATH_FORBIDDEN", f"{sdir.name}: output/ must not be a symlink"))
        elif not out_dir.is_dir():
            issues.append(GateIssue("MISSING_OUTPUT_DIR", f"{sdir.name}: missing output/ directory"))
        else:
            for cur_root, dirnames, filenames in os.walk(out_dir, followlinks=False):
                cur_p = Path(cur_root)
                for dname in sorted(dirnames):
                    dp = cur_p / dname
                    if dp.is_symlink():
                        issues.append(GateIssue("SYMLINK_PATH_FORBIDDEN", f"{dp.relative_to(episode_root)}: symlinks forbidden"))
                for fname in sorted(filenames):
                    fp = cur_p / fname
                    if fp.is_symlink():
                        issues.append(GateIssue("SYMLINK_PATH_FORBIDDEN", f"{fp.relative_to(episode_root)}: symlinks forbidden"))

        if chk_path.is_symlink():
            issues.append(GateIssue("SYMLINK_PATH_FORBIDDEN", f"{sdir.name}: check.md must not be a symlink"))
        elif not chk_path.is_file():
            issues.append(GateIssue("MISSING_CHECK_MD", f"{sdir.name}: missing check.md"))
        else:
            chk_text, chk_err = _read_utf8_nofollow(chk_path, errors="replace")
            if chk_text is None:
                issues.append(GateIssue(chk_err or "UNREADABLE_FILE", f"{sdir.name}: unsafe check.md"))
            else:
                verdict, detail = parse_check_md(chk_text)
                if verdict != "pass":
                    issues.append(GateIssue("STAGE_CHECK_FAILED", f"{sdir.name}: {detail}"))

    return issues


def verify_quote_entry(
    entry: dict[str, Any],
    transcript: str,
    keep_out_phrases: list[str],
) -> list[GateIssue]:
    """Verify one quote entry against transcript (bilingual EN/AR, timestamps, negation-drop, keep-out)."""
    issues: list[GateIssue] = []
    if not isinstance(entry, dict):
        return [GateIssue("INVALID_QUOTE_ENTRY", "quote entry must be a JSON object")]
    if not isinstance(transcript, str):
        return [GateIssue("INVALID_TRANSCRIPT", "transcript must be a string")]
    qid = str(entry.get("id") or "quote")
    raw_q = entry.get("quote")
    quote_raw = raw_q if isinstance(raw_q, str) else ""
    start_s = entry.get("start_s")
    end_s = entry.get("end_s")

    # 1. Timestamp validation (#51)
    if start_s is not None or end_s is not None:
        if (
            not isinstance(start_s, (int, float))
            or isinstance(start_s, bool)
            or not isinstance(end_s, (int, float))
            or isinstance(end_s, bool)
            or not math.isfinite(float(start_s))
            or not math.isfinite(float(end_s))
        ):
            issues.append(GateIssue("INVALID_TIMESTAMP", f"{qid}: start_s/end_s must be finite numbers"))
        elif start_s < 0 or end_s < 0:
            issues.append(GateIssue("NEGATIVE_TIMESTAMP", f"{qid}: negative timestamp ({start_s}, {end_s})"))
        elif end_s < start_s:
            issues.append(GateIssue("REVERSED_TIMESTAMP", f"{qid}: reversed range start_s={start_s} > end_s={end_s}"))

    # 2. Keep-out phrase blocking
    issues.extend(check_keep_out(quote_raw, keep_out_phrases))

    # 3. Verbatim bilingual matching (supports ellipsis cuts)
    norm_tx = normalize_bilingual(transcript).casefold()
    norm_q = normalize_bilingual(quote_raw).casefold()
    if not norm_q:
        issues.append(GateIssue("EMPTY_QUOTE", f"{qid}: empty quote text"))
        return issues

    parts = [p.strip() for p in ELLIPSIS_RE.split(norm_q) if p.strip()]
    if not parts:
        issues.append(GateIssue("EMPTY_QUOTE", f"{qid}: quote contains only ellipsis"))
        return issues

    cursor = 0
    spans: list[tuple[int, int]] = []
    for part in parts:
        idx = _find_boundary_aligned(norm_tx, part, cursor)
        if idx == -1:
            issues.append(GateIssue("QUOTE_NOT_VERBATIM", f"{qid}: segment not found verbatim in transcript: {part[:80]!r}"))
            return issues
        spans.append((idx, idx + len(part)))
        cursor = idx + len(part)

    # 4. EN/AR ellipsis-cut negation-drop detection
    if len(spans) > 1:
        for i in range(len(spans) - 1):
            omitted = norm_tx[spans[i][1] : spans[i + 1][0]]
            dropped_negs = _extract_negations(omitted)
            if dropped_negs:
                issues.append(
                    GateIssue(
                        "NEGATION_DROPPED_IN_ELLIPSIS",
                        f"{qid}: ellipsis cut dropped negation token(s): {sorted(dropped_negs)}",
                    )
                )

    return issues


def validate_episode_bundle(
    episode_root: Path,
    *,
    transcript: str | None = None,
    quotes: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Run full ICM episode bundle gate and return structured verdict."""
    issues = check_factory_product_separation(episode_root)
    keep_out: list[str] = []
    if not _has_symlink_ancestor(episode_root):
        try:
            keep_out = load_keep_out_phrases(episode_root / "_meta" / "keep-out.txt")
        except PermissionError as exc:
            issues.append(GateIssue("SYMLINK_PATH_FORBIDDEN", str(exc)))

    if (transcript is None) != (quotes is None):
        code = "MISSING_TRANSCRIPT" if transcript is None else "MISSING_QUOTES"
        issues.append(GateIssue(code, "transcript and quotes must both be provided when verifying quotes"))
    elif transcript is not None and quotes is not None:
        if not isinstance(quotes, list):
            issues.append(GateIssue("INVALID_QUOTES_LIST", "quotes must be a list of objects"))
        else:
            for entry in quotes:
                issues.extend(verify_quote_entry(entry, transcript, keep_out))

    if keep_out and not _has_symlink_ancestor(episode_root):
        stages_dir = episode_root / "stages"
        if stages_dir.is_dir() and not stages_dir.is_symlink():
            for sdir in sorted(stages_dir.iterdir(), key=lambda p: p.name):
                if sdir.is_symlink() or not sdir.is_dir() or not STAGE_DIR_RE.match(sdir.name):
                    continue
                for meta_name in ("CONTEXT.md", "check.md"):
                    mp = sdir / meta_name
                    if mp.is_file() and not mp.is_symlink():
                        txt, err = _read_utf8_nofollow(mp, errors="replace")
                        if txt is None:
                            issues.append(GateIssue(err or "UNREADABLE_FILE", f"{sdir.name}/{meta_name}"))
                        else:
                            issues.extend(check_keep_out(txt, keep_out))
                out_dir = sdir / "output"
                if not out_dir.is_dir() or out_dir.is_symlink():
                    continue
                for cur_root, _dirnames, filenames in os.walk(out_dir, followlinks=False):
                    cur_p = Path(cur_root)
                    for fname in sorted(filenames):
                        fp = cur_p / fname
                        if fp.is_symlink():
                            continue
                        if fp.is_file() and fp.suffix.lower() in KEEP_OUT_SUFFIXES:
                            txt, err = _read_utf8_nofollow(fp, errors="replace")
                            if txt is None:
                                issues.append(GateIssue(err or "UNREADABLE_FILE", f"unsafe output file: {fp.relative_to(episode_root)}"))
                            else:
                                issues.extend(check_keep_out(txt, keep_out))

    return {
        "ok": len(issues) == 0,
        "issue_count": len(issues),
        "issues": [i.to_dict() for i in issues],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="ChaosCut ICM episode bundle & bilingual quote gate")
    parser.add_argument("--episode-root", type=Path, required=True)
    parser.add_argument("--transcript", type=Path, default=None)
    parser.add_argument("--quotes-json", type=Path, default=None)
    args = parser.parse_args(argv)

    tx: str | None = None
    qs: list[dict[str, Any]] | None = None
    if args.transcript is not None:
        tx, err = _read_utf8_nofollow(args.transcript)
        if tx is None:
            print(json.dumps({"ok": False, "issue_count": 1, "issues": [{"code": err or "UNSAFE_INPUT", "message": "unsafe transcript path"}]}))
            return 1
    if args.quotes_json is not None:
        raw_qs, err = _read_utf8_nofollow(args.quotes_json)
        if raw_qs is None:
            print(json.dumps({"ok": False, "issue_count": 1, "issues": [{"code": err or "UNSAFE_INPUT", "message": "unsafe quotes-json path"}]}))
            return 1
        try:
            qs = json.loads(raw_qs)
        except json.JSONDecodeError as exc:
            print(json.dumps({"ok": False, "issue_count": 1, "issues": [{"code": "INVALID_JSON", "message": str(exc)}]}))
            return 1
    res = validate_episode_bundle(args.episode_root, transcript=tx, quotes=qs)
    print(json.dumps(res, ensure_ascii=False))
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
