#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""normalize_words.py RAW.json OUT.source.json [--script SCRIPT.txt] [--decisions D.json] [--glossary G.json] [--emphasis E.json] [--deviations-out DEV.json]

Generic replacement for the old hand-written per-episode normaliser. Raw ASR is evidence and is never changed; this writes a SEPARATE
source-timeline file (words.source.json) that onset_snap.py, remap_timeline.py and the caption builder read.

Steps
 1. Strip ASR tokens to words, tag every word lang=ar|en|num by script (Arabic letters -> ar, Latin letters -> en, digits only -> num;
    Arabic-Indic digits U+0660-0669 and U+06F0-06F9 count as ASCII digits, so "٣" folds to "3" and is tagged num).
 2. --script: align the raw tokens to the approved script with difflib on folded forms (Arabic diacritics/alef/ya/ta-marbuta variants,
    Arabic-Indic digits, Latin case, punctuation ignored).
      equal                  -> script spelling, raw times
      split/merge (the folded text is identical once joined, e.g. ASR split one word in two) -> script words, times shared by character length
      anything else (replace / insert / delete) -> a DEVIATION with an id and times. Default decision is SPOKEN (house captions.text_source:
      what was actually said wins; the script is never forced onto audio that says something else).
    --decisions {"<id>": "script"|"spoken"|"drop"} records the human listen. script = what the script says at that place (the script words timed
    from the spoken span; nothing at all for an ad-lib the script does not have), spoken = the ASR words, drop = remove the ASR words (hallucination).
    Deviation ids are content based: d@T-HHHHHH, T = the start of the raw span (the end of the previous raw token for a missing word) and HHHHHH =
    the first 6 hex digits of the SHA1 of kind, script text and spoken text. They do not depend on the other deviations or on earlier decisions, so
    a saved decisions file keeps its meaning when another deviation appears or disappears (a changed script or ASR text at that place changes its id). An id in --decisions that matches no deviation, or a decision
    other than script|spoken|drop, is an error (exit 2), so a stale decisions file cannot pass silently.
 3. --glossary: canonical spellings. Either {"alias": "Canonical"} or {"Canonical": ["alias", ...]}; aliases may be several tokens and in
    Arabic script ("سيلينيوم ويب درايفر" -> "Selenium WebDriver"); matching is on folded tokens, longest alias first, and a multi-word canonical
    spelling becomes several words that share the matched time span. --emphasis {"<folded word>": "hot|bad|good|info"} adds key.
Every output word keeps word,start,end,lang (+prob, key); words changed from the raw text carry src="script"|"split"|"merge"|"glossary".
--deviations-out writes ids, kinds, script text, spoken text, t0, t1, decision and decided (true when a decisions file named that id);
asr_qa.py --require-decisions fails while any deviation is undecided."""
from __future__ import annotations

import argparse
import difflib
import hashlib
import json
import re
import sys
import unicodedata
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / "shared/scripts"))
sys.path.insert(0, str(HERE))
import house_standards  # noqa: E402
from words_schema import SCHEMA_VERSION, is_finite_number, load_envelope, missing_fields  # noqa: E402

_DIA = re.compile(r"[\u064B-\u0655\u0640]")
_FOLD = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ة": "ه", "ى": "ي"})
_DIGITS = {**{0x0660 + i: ord("0") + i for i in range(10)}, **{0x06F0 + i: ord("0") + i for i in range(10)}}
_AR = re.compile(r"[\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF\uFB50-\uFDFF\uFE70-\uFEFF]")
_LAT = re.compile(r"[A-Za-z]")
_DASH_ONLY_RE = re.compile(r"^[-\u2013\u2014]+$")
_NEG_NUM_RE = re.compile(r"^-\d+(?:[.,]\d+)?[%.,;:!?]*$")
DECISIONS = ("script", "spoken", "drop")


def ascii_digits(w: str) -> str:
    """Arabic-Indic and extended Arabic-Indic digits -> ASCII digits."""
    return w.translate(_DIGITS)


def fold(w: str) -> str:
    w = _DIA.sub("", unicodedata.normalize("NFKD", ascii_digits(w))).translate(_FOLD).lower()
    return re.sub(r"[^\w']", "", w, flags=re.U)


_PHONETIC_FOLD = str.maketrans({"ذ": "ز", "ث": "ت", "ض": "د", "ظ": "ز", "ق": "ك", "ى": "ي"})


def _phonetic_fold(w: str) -> str:
    return fold(w).translate(_PHONETIC_FOLD)


def _subalign_script_sync_replace(sc: list[str], rw: list[dict], min_ratio: float = 0.55) -> list[tuple[str, list[str], list[dict]]]:
    """Sub-align mismatched-length `replace` blocks so near-matching script words don't swallow extra spoken words."""
    m, n = len(sc), len(rw)
    if m == 0 or n == 0 or m * n > 400:
        return [("block", sc, rw)]
    sf = [_phonetic_fold(x) for x in sc]
    rf = [_phonetic_fold(str(w.get("word", ""))) for w in rw]
    dp = [[0.0] * (n + 1) for _ in range(m + 1)]
    bt = [[""] * (n + 1) for _ in range(m + 1)]
    for i in range(1, m + 1):
        bt[i][0] = "up"
    for j in range(1, n + 1):
        bt[0][j] = "left"
    for i in range(1, m + 1):
        for j in range(1, n + 1):
            r = difflib.SequenceMatcher(None, sf[i - 1], rf[j - 1]).ratio() if (sf[i - 1] and rf[j - 1]) else 0.0
            best, step = dp[i - 1][j], "up"
            if dp[i][j - 1] > best:
                best, step = dp[i][j - 1], "left"
            if r >= min_ratio and dp[i - 1][j - 1] + (r - min_ratio + 0.1) > best:
                best, step = dp[i - 1][j - 1] + (r - min_ratio + 0.1), "diag"
            dp[i][j], bt[i][j] = best, step
    ops: list[tuple[str, list[str], list[dict]]] = []
    i, j = m, n
    while i > 0 or j > 0:
        step = bt[i][j]
        if step == "diag":
            ops.append(("match", [sc[i - 1]], [rw[j - 1]]))
            i -= 1
            j -= 1
        elif step == "left":
            ops.append(("spoken", [], [rw[j - 1]]))
            j -= 1
        else:
            ops.append(("missing", [sc[i - 1]], []))
            i -= 1
    ops.reverse()
    return ops if any(k == "match" for k, _, _ in ops) else [("block", sc, rw)]


def _is_near_script_match(sc: list[str], rw: list[dict], min_ratio: float = 0.55) -> bool:
    """True when ASR `rw` tokens are a dialect/phonetic/spelling near-match to Drive script `sc`."""
    if not sc or not rw:
        return False
    sf = [_phonetic_fold(x) for x in sc]
    rf = [_phonetic_fold(str(w.get("word", ""))) for w in rw]
    if not all(sf) or not all(rf):
        return False
    if len(sf) == len(rf):
        ratios = [difflib.SequenceMatcher(None, a, b).ratio() for a, b in zip(sf, rf)]
        if min(ratios) >= min_ratio:
            return True
    joined_s = "".join(sf)
    joined_r = "".join(rf)
    return difflib.SequenceMatcher(None, joined_s, joined_r).ratio() >= max(min_ratio, 0.58)


def detect_lang(token: str) -> str:
    """Script of the token: ar if it has an Arabic letter, else en if it has a Latin letter, else num (digits are mapped to ASCII first,
    so a token of only Arabic-Indic digits is num, not ar)."""
    t = ascii_digits(token)
    if _AR.search(t):
        return "ar"
    if _LAT.search(t):
        return "en"
    return "num"


def _share(total_s: float, e: float, weights):
    """Split [total_s, e] by weights; returns list of (start, end)."""
    span, tot, t, out = e - total_s, float(sum(weights)) or 1.0, total_s, []
    for i, wt in enumerate(weights):
        nt = e if i == len(weights) - 1 else t + span * wt / tot
        out.append((round(t, 3), round(nt, 3)))
        t = nt
    return out


def _regroup(sf, rf):
    """Partition folded script words sf and folded raw tokens rf into consecutive groups whose joined text is identical
    (1:1, many raw -> one script word = merge, one raw -> many script words = split). None when no such partition exists."""
    i = j = 0
    groups = []
    while i < len(sf) and j < len(rf):
        gi, gj, ss, rr = [i], [j], sf[i], rf[j]
        i, j = i + 1, j + 1
        while ss != rr:
            if len(ss) < len(rr) and i < len(sf) and rr.startswith(ss):
                ss += sf[i]; gi.append(i); i += 1
            elif len(rr) < len(ss) and j < len(rf) and ss.startswith(rr):
                rr += rf[j]; gj.append(j); j += 1
            else:
                return None
        groups.append((gi, gj))
    return groups if i == len(sf) and j == len(rf) else None


def glossary_entries(glossary):
    """{alias: canonical} or {canonical: [aliases]} (mixed is fine) -> [(folded alias tokens tuple, canonical)] longest alias first."""
    out = []
    for k, v in (glossary or {}).items():
        if str(k).startswith("_"):
            continue                       # "_doc" style comment keys
        pairs = [(a, v) for a in [k]] if isinstance(v, str) else [(a, k) for a in v]
        for alias, canon in pairs:
            toks = tuple(t for t in (fold(x) for x in str(alias).split()) if t)
            if toks:
                out.append((toks, canon))
    out.sort(key=lambda e: -len(e[0]))
    return out


def apply_glossary(words, entries):
    """Replace runs of words whose folded tokens equal an alias (several tokens, any script) with the canonical spelling.
    A multi-word canonical becomes several words that share the matched span by character length; probability = the weakest of the run."""
    if not entries:
        return words
    folds = [fold(w["word"]) for w in words]
    out, i = [], 0
    while i < len(words):
        hit = next(((toks, canon) for toks, canon in entries if tuple(folds[i:i + len(toks)]) == toks), None)
        if hit is None:
            out.append(words[i]); i += 1
            continue
        toks, canon = hit
        run = words[i:i + len(toks)]
        names = canon.split() or [canon]
        if len(run) == 1 and len(names) == 1 and run[0]["word"] == canon:
            out.append(run[0]); i += 1
            continue
        probs = [w["prob"] for w in run if isinstance(w.get("prob"), (int, float))]
        base = {k: v for k, v in run[0].items() if k not in ("word", "start", "end", "lang", "src", "prob")}
        for name, (s, e) in zip(names, _share(run[0]["start"], run[-1]["end"], [max(1, len(n)) for n in names])):
            d = {**base, "word": name, "start": s, "end": e, "lang": detect_lang(name), "src": "glossary"}
            if probs:
                d["prob"] = min(probs)
            out.append(d)
        i += len(toks)
    return out


def _is_dash_only(txt: str) -> bool:
    return bool(_DASH_ONLY_RE.match(txt))


def _is_negative_number(txt: str) -> bool:
    return bool(_NEG_NUM_RE.match(ascii_digits(txt)))


def _gap_touches(prev: dict, cur: dict, max_gap_s: float) -> bool:
    p_end, c_start = prev.get("end"), cur.get("start")
    if not (is_finite_number(p_end) and is_finite_number(c_start)):
        return False
    return (float(c_start) - float(p_end)) <= float(max_gap_s) + 1e-9


def _min_prob(*items: dict):
    probs = [it.get("prob") for it in items if isinstance(it.get("prob"), (int, float)) and not isinstance(it.get("prob"), bool)]
    return min(probs) if probs else None


LOW_CONFIDENCE_REVIEW_THRESHOLD = 0.65


def _span_min_confidence(rw: list[dict]) -> float | None:
    """Lowest finite word confidence (CTC ctc_score or ASR prob) across a raw word span."""
    vals = []
    for item in rw:
        for key in ("ctc_score", "prob"):
            v = item.get(key)
            if is_finite_number(v):
                vals.append(float(v))
    return round(min(vals), 4) if vals else None


def _deviation_priority(kind: str, decided: bool, min_conf: float | None, low_conf_threshold: float = LOW_CONFIDENCE_REVIEW_THRESHOLD) -> str:
    if decided:
        return "resolved"
    if (min_conf is not None and min_conf < low_conf_threshold) or kind == "extra_spoken":
        return "high"
    return "normal"


def prioritize_deviations(devs: list[dict], *, low_conf_threshold: float = LOW_CONFIDENCE_REVIEW_THRESHOLD) -> list[dict]:
    """Order undecided deviations so low-confidence spans and ad-libs surface first for human review."""
    undecided = [d for d in devs if not d.get("decided")]

    def _sort_key(d: dict):
        mc = d.get("min_confidence")
        prio = d.get("review_priority") or _deviation_priority(
            str(d.get("kind", "")), False, mc if is_finite_number(mc) else None, low_conf_threshold
        )
        tier = 0 if prio == "high" else 1
        conf_rank = float(mc) if is_finite_number(mc) else 1.0
        return (tier, conf_rank, float(d.get("t0", 0.0)))

    return sorted(undecided, key=_sort_key)


def merge_hyphenated_tokens(words: list[dict], *, max_gap_s: float | None = None) -> list[dict]:
    """Merge touching ASR-split hyphenated compounds (`one` + `-time`, `zero-` + `flake`, `re` + `-` + `run`).

    Requires adjacent tokens to touch within `max_gap_s` (default: house key `captions.hyphen_merge_max_gap_s`).
    Standalone `-` or en/em dashes with a pause on either side stay boundaries; negative numbers (`-5`) are never glued.
    """
    if not words:
        return []
    limit = float(house_standards.get("captions.hyphen_merge_max_gap_s")) if max_gap_s is None else float(max_gap_s)
    cleaned = [dict(item) for item in words if str(item.get("word", "")).strip()]
    merged: list[dict] = []
    i = 0
    while i < len(cleaned):
        cur = cleaned[i]
        txt = str(cur.get("word", "")).strip()
        if txt == "-":
            if merged and i + 1 < len(cleaned):
                prev = merged[-1]
                nxt = cleaned[i + 1]
                prev_txt = str(prev.get("word", "")).strip()
                nxt_txt = str(nxt.get("word", "")).strip()
                if (
                    not _is_dash_only(prev_txt)
                    and not prev_txt.endswith("-")
                    and not _is_dash_only(nxt_txt)
                    and not nxt_txt.startswith("-")
                    and not _is_negative_number(nxt_txt)
                    and _gap_touches(prev, cur, limit)
                    and _gap_touches(cur, nxt, limit)
                ):
                    prev["word"] = f"{prev_txt}-{nxt_txt}"
                    prev["end"] = nxt.get("end", prev.get("end"))
                    prev["lang"] = detect_lang(prev["word"])
                    prev["src"] = "hyphen_merge"
                    mp = _min_prob(prev, cur, nxt)
                    if mp is not None:
                        prev["prob"] = mp
                    i += 2
                    continue
            merged.append(cur)
            i += 1
            continue
        if _is_dash_only(txt):
            merged.append(cur)
            i += 1
            continue
        if merged:
            prev = merged[-1]
            prev_txt = str(prev.get("word", "")).strip()
            attach_left = (
                txt.startswith("-")
                and not txt.startswith("--")
                and len(txt) > 1
                and not _is_negative_number(txt)
                and not _is_dash_only(prev_txt)
                and not prev_txt.endswith("-")
                and _gap_touches(prev, cur, limit)
            )
            attach_right = (
                prev_txt.endswith("-")
                and not prev_txt.endswith("--")
                and len(prev_txt) > 1
                and not _is_dash_only(prev_txt)
                and not txt.startswith("-")
                and not _is_negative_number(txt)
                and _gap_touches(prev, cur, limit)
            )
            if attach_left or attach_right:
                prev["word"] = f"{prev_txt}{txt}"
                prev["end"] = cur.get("end", prev.get("end"))
                prev["lang"] = detect_lang(prev["word"])
                prev["src"] = "hyphen_merge"
                mp = _min_prob(prev, cur)
                if mp is not None:
                    prev["prob"] = mp
                i += 1
                continue
        merged.append(cur)
        i += 1
    return merged


def _validate_reconciliations(reconciliations) -> list[dict]:
    if reconciliations is None:
        return []
    if not isinstance(reconciliations, list) or any(not isinstance(rule, dict) for rule in reconciliations):
        raise ValueError("reconciliations must be a JSON list of objects")
    return reconciliations


def _find_reconciliation_spans(words: list[dict], reconciliations: list[dict]) -> list[tuple[dict, int, int]]:
    """Return non-overlapping (rule, start_idx, end_idx) matches for reconciliation rules on words."""
    if not words or not reconciliations:
        return []
    folded = [fold(w.get("word", "")) for w in words]
    claimed: set[int] = set()
    matches: list[tuple[dict, int, int]] = []
    for rule in reconciliations:
        spoken = str(rule.get("spoken", "")).strip()
        display = str(rule.get("display", "")).strip()
        if not spoken or not display:
            continue
        needle = [fold(t) for t in spoken.split() if fold(t)]
        if not needle:
            continue
        n = len(needle)
        idx = 0
        while idx <= len(words) - n:
            if folded[idx : idx + n] == needle and not any(k in claimed for k in range(idx, idx + n)):
                matches.append((rule, idx, idx + n))
                claimed.update(range(idx, idx + n))
                idx += n
            else:
                idx += 1
    return matches


def reconcile_asr_verbatim_vs_display(
    words: list[dict],
    reconciliations: list[dict] | None,
) -> tuple[list[dict], list[dict]]:
    """Keep spoken `asr_verbatim` tokens in captions/visemes while emitting literal `display_card_text` overrides."""
    rules = _validate_reconciliations(reconciliations)
    if not words:
        return [], []
    out_words = [dict(w) for w in words]
    if not rules:
        return out_words, []
    overrides: list[dict] = []
    for rule, start_idx, end_idx in _find_reconciliation_spans(out_words, rules):
        spoken = str(rule.get("spoken", "")).strip()
        display = str(rule.get("display", "")).strip()
        kind = str(rule.get("kind", "term")).strip() or "term"
        span = out_words[start_idx:end_idx]
        overrides.append(
            {
                "spoken": spoken,
                "display": display,
                "kind": kind,
                "t0": span[0]["start"],
                "t1": span[-1]["end"],
                "word_indices": list(range(start_idx, end_idx)),
            }
        )
        for w in span:
            w["display_card_text"] = display
    return out_words, overrides


def _regroup_introduces_literal_syntax(sc: list[str], rw: list[dict], groups) -> bool:
    """True when regrouping would rewrite spelled-out spoken tokens into literal CLI/flag syntax (e.g. 'R M R F' -> 'rm -rf')."""
    for gs, gr in groups:
        if len(gr) > 1:
            if any(sc[k].startswith("-") for k in gs) and not str(rw[gr[0]].get("word", "")).startswith("-"):
                return True
            if all(len(fold(str(rw[idx].get("word", "")))) == 1 and _LAT.search(str(rw[idx].get("word", ""))) for idx in gr):
                return True
    return False


def normalise(
    raw_words,
    script_words=None,
    decisions=None,
    glossary=None,
    emphasis=None,
    *,
    merge_hyphens: bool = False,
    reconciliations: list[dict] | None = None,
    script_sync: bool = False,
):
    """Return (words, deviations). raw_words: canonical dicts. script_words: list[str] or None. Raises ValueError for a decision id that matches
    no deviation, a decision value outside script|spoken|drop, or a malformed reconciliations list."""
    if decisions is not None and not isinstance(decisions, dict):
        raise ValueError("decisions must be a JSON object {\"<id>\": \"script|spoken|drop\"}")
    decisions = dict(decisions or {})
    bad = {k: v for k, v in decisions.items() if v not in DECISIONS}
    if bad:
        raise ValueError(f"invalid decision value(s) {bad}; allowed: {', '.join(DECISIONS)}")
    rec_rules = _validate_reconciliations(reconciliations)
    emphasis = {fold(k): v for k, v in (emphasis or {}).items()}
    raw = [dict(w) for w in raw_words if str(w.get("word", "")).strip()]
    problems = missing_fields(raw)
    if problems:
        raise ValueError("raw words with a missing or non-finite word/start/end/prob (nothing is written): "
                         + ", ".join(f"word[{i}] {raw[i].get('word')!r} {k}" for i, k in problems[:8]))
    if merge_hyphens:
        raw = merge_hyphenated_tokens(raw)
    reconciled_raw_indices = {
        idx
        for _rule, start_idx, end_idx in _find_reconciliation_spans(raw, rec_rules)
        for idx in range(start_idx, end_idx)
    }
    out, devs = [], []

    def emit(word, start, end, src=None, base=None):
        d = {k: v for k, v in (base or {}).items() if k not in ("word", "start", "end", "lang", "src")}
        d.update({"word": word, "start": round(start, 3), "end": round(end, 3), "lang": detect_lang(word)})
        if src:
            d["src"] = src
        out.append(d)

    def finish():
        words = apply_glossary(out, glossary_entries(glossary))
        words, _ = reconcile_asr_verbatim_vs_display(words, rec_rules)
        for w in words:
            k = emphasis.get(fold(w["word"]))
            if k:
                w["key"] = k
        return words

    if script_words is None:
        if decisions:
            raise ValueError("decisions given without a script: nothing to decide")
        for w in raw:
            emit(w["word"], w["start"], w["end"], base=w)
        return finish(), devs
    a, b = [fold(w) for w in script_words], [fold(w["word"]) for w in raw]
    for tag, i0, i1, j0, j1 in difflib.SequenceMatcher(a=a, b=b, autojunk=False).get_opcodes():
        if tag == "equal":
            for k in range(i1 - i0):
                r = raw[j0 + k]
                emit(script_words[i0 + k], r["start"], r["end"], "script" if script_words[i0 + k] != r["word"] else None, r)
            continue
        sc, rw = script_words[i0:i1], raw[j0:j1]
        block_reconciled = any(idx in reconciled_raw_indices for idx in range(j0, j1))
        groups = _regroup(a[i0:i1], b[j0:j1]) if (sc and rw and not block_reconciled) else None
        if groups is not None and _regroup_introduces_literal_syntax(sc, rw, groups):
            groups = None
        if groups is not None:
            for gs, gr in groups:      # split/merge groups inside the block, each timed from its own raw tokens
                kind = "merge" if len(gs) < len(gr) else ("split" if len(gs) > len(gr) else None)
                spans = _share(rw[gr[0]]["start"], rw[gr[-1]]["end"], [max(1, len(a[i0 + k])) for k in gs])
                for k, (s_, e_) in zip(gs, spans):
                    emit(sc[k], s_, e_, kind or ("script" if sc[k] != rw[gr[0]]["word"] else None), rw[gr[0]])
            continue
        kind = {"replace": "replace", "insert": "extra_spoken", "delete": "missing_spoken"}[tag]
        # times come from the RAW file only (the end of the previous raw token for a word the speaker skipped), never from earlier output
        t0 = rw[0]["start"] if rw else (raw[j0 - 1]["end"] if j0 > 0 else 0.0)
        t1 = rw[-1]["end"] if rw else t0
        sc_txt, rw_txt = " ".join(sc), " ".join(w["word"] for w in rw)
        dev_id = f"d@{t0:.2f}-{hashlib.sha1(chr(31).join((kind, sc_txt, rw_txt)).encode('utf-8')).hexdigest()[:6]}"
        while dev_id in {d["id"] for d in devs}:      # the very same text at the very same time twice: still distinct, still independent of other ids
            dev_id += "+"
        decided = dev_id in decisions
        if dev_id in decisions:
            decision = decisions[dev_id]
        elif script_sync and kind == "replace" and len(sc) != len(rw):
            sub_ops = _subalign_script_sync_replace(sc, rw)
            if len(sub_ops) > 1 or (len(sub_ops) == 1 and sub_ops[0][0] != "block"):
                for sub_kind, s_sub, r_sub in sub_ops:
                    st0 = r_sub[0]["start"] if r_sub else t0
                    st1 = r_sub[-1]["end"] if r_sub else st0
                    sk = {"match": "replace", "spoken": "extra_spoken", "missing": "missing_spoken"}[sub_kind]
                    s_txt = " ".join(s_sub)
                    r_txt = " ".join(w["word"] for w in r_sub)
                    sd_id = f"d@{st0:.2f}-{hashlib.sha1(chr(31).join((sk, s_txt, r_txt)).encode('utf-8')).hexdigest()[:6]}"
                    while sd_id in {d["id"] for d in devs}:
                        sd_id += "+"
                    sub_mc = _span_min_confidence(r_sub)
                    if sub_kind == "match":
                        sub_decided = sd_id in decisions
                        sub_dec = decisions[sd_id] if sub_decided else "script"
                        devs.append({
                            "id": sd_id, "kind": sk, "script": s_txt, "spoken": r_txt,
                            "t0": round(st0, 3), "t1": round(st1, 3), "decision": sub_dec, "decided": True,
                            "min_confidence": sub_mc, "review_priority": "resolved",
                        })
                        if sub_dec == "script":
                            emit(s_sub[0], r_sub[0]["start"], r_sub[0]["end"], "script", r_sub[0])
                        elif sub_dec == "spoken":
                            for r in r_sub:
                                emit(r["word"], r["start"], r["end"], base=r)
                    elif sub_kind == "spoken":
                        sub_decided = sd_id in decisions
                        sub_dec = decisions[sd_id] if sub_decided else "spoken"
                        devs.append({
                            "id": sd_id, "kind": sk, "script": "", "spoken": r_txt,
                            "t0": round(st0, 3), "t1": round(st1, 3), "decision": sub_dec, "decided": sub_decided,
                            "min_confidence": sub_mc, "review_priority": _deviation_priority(sk, sub_decided, sub_mc),
                        })
                        if sub_dec == "spoken":
                            for r in r_sub:
                                emit(r["word"], r["start"], r["end"], base=r)
                    else:
                        sub_decided = sd_id in decisions
                        sub_dec = decisions[sd_id] if sub_decided else "spoken"
                        devs.append({
                            "id": sd_id, "kind": sk, "script": s_txt, "spoken": "",
                            "t0": round(st0, 3), "t1": round(st1, 3), "decision": sub_dec, "decided": sub_decided,
                            "min_confidence": sub_mc, "review_priority": _deviation_priority(sk, sub_decided, sub_mc),
                        })
                continue
            decision = "script" if _is_near_script_match(sc, rw) else "spoken"
            decided = (decision == "script")
        elif script_sync and kind == "replace" and _is_near_script_match(sc, rw):
            decision = "script"
            decided = True
        else:
            decision = "spoken"
        dev_mc = _span_min_confidence(rw)
        devs.append({"id": dev_id, "kind": kind, "script": sc_txt, "spoken": rw_txt, "t0": round(t0, 3), "t1": round(t1, 3),
                     "decision": decision, "decided": decided,
                     "min_confidence": dev_mc, "review_priority": _deviation_priority(kind, decided, dev_mc)})
        if decision == "drop":
            continue
        if decision == "script":
            if sc and rw:
                if len(sc) == len(rw):
                    for wtxt, r in zip(sc, rw):
                        emit(wtxt, r["start"], r["end"], "script", r)
                else:
                    for wtxt, (s, e) in zip(sc, _share(rw[0]["start"], rw[-1]["end"], [max(1, len(x)) for x in sc])):
                        emit(wtxt, s, e, "script", rw[0])
            continue   # script has nothing here (ad-lib) or nothing was spoken to time its words against: the script side shows nothing
        for r in rw:
            emit(r["word"], r["start"], r["end"], base=r)
    unknown = sorted(set(decisions) - {d["id"] for d in devs})
    if unknown:
        raise ValueError(f"decision id(s) match no deviation: {unknown}; ids are {[d['id'] for d in devs]}")
    return finish(), devs


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("raw"); ap.add_argument("out")
    ap.add_argument("--script"); ap.add_argument("--decisions"); ap.add_argument("--glossary"); ap.add_argument("--emphasis")
    ap.add_argument("--deviations-out")
    ap.add_argument("--merge-hyphens", action="store_true",
                    help="opt-in: merge touching ASR-split hyphenated tokens (gap <= house captions.hyphen_merge_max_gap_s)")
    ap.add_argument("--reconciliations")
    ap.add_argument("--display-overrides-out")
    ap.add_argument("--script-sync", action="store_true", help="auto-adopt Drive script spelling for phonetic/dialect ASR near-matches")
    a = ap.parse_args(argv)
    jl = lambda p: json.loads(Path(p).read_text(encoding="utf-8")) if p else None  # noqa: E731
    try:
        env = load_envelope(a.raw)
        script = Path(a.script).read_text(encoding="utf-8-sig").replace("\ufeff", "").split() if a.script else None
        rec = jl(a.reconciliations)
        words, devs = normalise(
            env["words"],
            script,
            jl(a.decisions),
            jl(a.glossary),
            jl(a.emphasis),
            merge_hyphens=a.merge_hyphens,
            reconciliations=rec,
            script_sync=a.script_sync,
        )
    except (ValueError, OSError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    meta = {k: v for k, v in env.items() if k not in ("words", "segments", "run")}
    meta.update({"schemaVersion": SCHEMA_VERSION, "timeline": "source", "normalised_from": Path(a.raw).name, "script_aligned": bool(script)})
    with open(a.out, "w", encoding="utf-8") as fh:
        json.dump({**meta, "words": words}, fh, ensure_ascii=False, indent=1)
    if a.deviations_out:
        review_order = [d["id"] for d in prioritize_deviations(devs)]
        with open(a.deviations_out, "w", encoding="utf-8") as fh:
            json.dump(
                {"script_words": len(script) if script else None, "review_order": review_order, "deviations": devs},
                fh, ensure_ascii=False, indent=1,
            )
    if a.display_overrides_out:
        _, ovs = reconcile_asr_verbatim_vs_display(words, rec)
        with open(a.display_overrides_out, "w", encoding="utf-8") as fh:
            json.dump({"overrides": ovs}, fh, ensure_ascii=False, indent=1)
    for d in devs:
        print(f"{d['id']} {d['kind']:15} t={d['t0']:.2f}-{d['t1']:.2f} script={d['script']!r} spoken={d['spoken']!r} -> {d['decision']}{'' if d['decided'] else ' (default, undecided)'}")
    print(f"{len(words)} words ({sum(1 for w in words if w['lang']=='en')} en), {len(devs)} deviation(s) -> {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
