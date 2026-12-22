#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Split an approved narration script into render chunks (jobs.json) and prove the chunks equal the script.

usage: plan_chunks.py --script script.md [--section "Full script"] --set full --out jobs.json
                      [--prefix F] [--max-chars 380] [--para-gap 0.8] [--sentence-gap 0.5] [--end-gap 0]
       plan_chunks.py --check-only --jobs jobs.json --set full --script script.md [--section ...]

The script is spoken text in paragraphs (blank-line separated). Markdown headings, bold marks, backticks and [stage cues] are
removed. A paragraph longer than --max-chars is split on sentence boundaries. Each chunk gets a gap_after (seconds of silence
that assemble.py inserts after it). Numbers must already be written as spoken words in the script.
Validation (always run, exit 3 on failure): the chunk texts joined equal the spoken script word for word (this catches the
duplicated-text bug that hit chunk F14 of the first job), no chunk repeats the previous one, no unresolved placeholder
such as [link] or TODO is left.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import narr_common as nc  # noqa: E402

PLACEHOLDER = re.compile(r"\[\s*(link|url|todo|tbd|name|date|version|number)[^\]]*\]|\bTODO\b|\bTBD\b", re.I)


def section_text(md: str, heading: str | None) -> str:
    """Text of the section whose heading contains the requested heading, up to the next heading of the same or a higher
    level (sub-headings inside the section are kept)."""
    if not heading:
        return md
    out, on, level = [], False, 0
    for ln in md.splitlines():
        m = re.match(r"^(#{1,6})\s", ln)
        if m:
            lvl = len(m.group(1))
            if on:
                if lvl <= level:
                    break
                continue                      # a sub-heading inside the section: not spoken, but does not end it
            if heading.lower() in ln.lower():
                on, level = True, lvl
            continue
        if on:
            out.append(ln)
    if not out:
        raise SystemExit(f"section not found or empty: {heading!r}")
    return "\n".join(out)


HEADER_LINE = re.compile(r"^\s*(Speaker|Draft)\b.*$", re.I)


def spoken_paragraphs(md: str) -> list[str]:
    bad = PLACEHOLDER.search(md)
    if bad:
        raise SystemExit(f"unresolved placeholder in the script: {bad.group(0)!r}. Replace it with the words to be spoken.")
    md = re.sub(r"\[[^\]]*\]", " ", md)               # [pause], [screen: ...], [B-roll: ...] stage cues
    md = md.replace("**", "").replace(chr(96), "")
    # The template header is the text before the first "## " heading ("Speaker: ... Draft by ..."). Only there may a
    # Speaker/Draft line be dropped, and the drop is reported. Anywhere else such a line is spoken text and is kept.
    lines = md.splitlines()
    first_h2 = next((i for i, ln in enumerate(lines) if re.match(r"^##\s", ln)), None)
    paras: list[str] = []
    cursor = 0
    for block in re.split(r"\n\s*\n", md):
        kept = []
        for ln in block.splitlines():
            idx = lines.index(ln, cursor) if ln in lines[cursor:] else cursor
            cursor = idx + 1
            if not ln.strip() or ln.lstrip().startswith("#"):
                continue
            in_header = first_h2 is not None and idx < first_h2
            if HEADER_LINE.match(ln):
                if in_header:
                    print(f"note: dropped the template header line: {ln.strip()[:80]!r}", file=sys.stderr)
                    continue
                print(f"WARNING: kept {ln.strip()[:60]!r}: it starts with Speaker/Draft but is not in the template header, so it is treated as spoken text", file=sys.stderr)
            kept.append(ln.strip())
        text = " ".join(" ".join(kept).split())
        if text:
            paras.append(text)
    return paras


def split_sentences(text: str, limit: int) -> list[str]:
    parts, cur = [], ""
    for s in re.split(r"(?<=[.!?])\s+", text):
        if cur and len(cur) + 1 + len(s) > limit:
            parts.append(cur)
            cur = s
        else:
            cur = (cur + " " + s).strip()
    if cur:
        parts.append(cur)
    return parts


def plan(paras: list[str], prefix: str, max_chars: int, para_gap: float, sent_gap: float, end_gap: float) -> list[dict]:
    jobs: list[dict] = []
    for pi, para in enumerate(paras):
        parts = split_sentences(para, max_chars)
        for k, part in enumerate(parts):
            last_in_para = k == len(parts) - 1
            jobs.append({"id": f"{prefix}{len(jobs):02d}", "text": part, "gap_after": para_gap if last_in_para else sent_gap})
    if jobs:
        jobs[-1]["gap_after"] = end_gap
    return jobs


def validate(jobs: list[dict], paras: list[str]) -> list[str]:
    errs: list[str] = []
    if nc.norm_tokens(" ".join(j["text"] for j in jobs)) != nc.norm_tokens(" ".join(paras)):
        a, b = nc.norm_tokens(" ".join(j["text"] for j in jobs)), nc.norm_tokens(" ".join(paras))
        errs.append(f"chunk text differs from the script ({len(a)} chunk words vs {len(b)} script words)")
        for i, (x, y) in enumerate(zip(a, b)):
            if x != y:
                errs.append(f"first difference at word {i}: chunks say {' '.join(a[max(0, i - 3):i + 4])!r}, script says {' '.join(b[max(0, i - 3):i + 4])!r}")
                break
    ids = [j["id"] for j in jobs]
    if len(set(ids)) != len(ids):
        errs.append("duplicate chunk ids")
    for prev, cur in zip(jobs, jobs[1:]):
        if len(cur["text"]) > 40 and cur["text"] == prev["text"]:
            errs.append(f"chunk {cur['id']} repeats chunk {prev['id']}")
    for j in jobs:
        if not j["text"].strip():
            errs.append(f"chunk {j['id']} is empty")
        if re.search(r"\d", j["text"]):
            errs.append(f"chunk {j['id']} contains digits: write numbers as spoken words in the script")
    return errs


def script_hash(jobs: list[dict]) -> str:
    """Hash of the chunk ids and texts: identifies which script the takes and ASR rows of a workdir belong to."""
    import hashlib
    h = hashlib.sha256()
    for j in jobs:
        h.update((j["id"] + "\x1f" + " ".join(j["text"].split()) + "\x1e").encode("utf-8"))
    return h.hexdigest()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--script", required=True)
    ap.add_argument("--section", default=None)
    ap.add_argument("--set", dest="set_name", required=True)
    ap.add_argument("--out", default=None)
    ap.add_argument("--jobs", default=None, help="with --check-only: the jobs.json to validate")
    ap.add_argument("--check-only", action="store_true")
    ap.add_argument("--prefix", default="F")
    ap.add_argument("--max-chars", type=int, default=380)
    ap.add_argument("--para-gap", type=float, default=0.8)
    ap.add_argument("--sentence-gap", type=float, default=0.5)
    ap.add_argument("--end-gap", type=float, default=0.0)
    a = ap.parse_args()
    paras = spoken_paragraphs(section_text(Path(a.script).read_text(encoding="utf-8"), a.section))
    if a.check_only:
        if not a.jobs:
            raise SystemExit("--check-only needs --jobs")
        jobs = json.loads(Path(a.jobs).read_text(encoding="utf-8"))[a.set_name]
    else:
        if not a.out:
            raise SystemExit("--out is required")
        jobs = plan(paras, a.prefix, a.max_chars, a.para_gap, a.sentence_gap, a.end_gap)
    errs = validate(jobs, paras)
    if errs:
        print("PLAN INVALID:\n- " + "\n- ".join(errs), file=sys.stderr)
        return 3
    if not a.check_only:
        out = Path(a.out)
        data = json.loads(out.read_text(encoding="utf-8")) if out.is_file() else {}
        data[a.set_name] = jobs
        data.setdefault("_meta", {})[a.set_name] = {"script_sha256": script_hash(jobs), "prefix": a.prefix}
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    words = len(nc.norm_tokens(" ".join(j["text"] for j in jobs)))
    print(f"PLAN OK set={a.set_name} chunks={len(jobs)} words={words} chars_max={max(len(j['text']) for j in jobs)} -> {a.out or a.jobs}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
