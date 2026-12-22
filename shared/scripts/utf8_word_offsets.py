#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Map UTF-8 byte spans to Unicode code-point spans for mixed Arabic-English captions.

Providers that emit `word_info` start/end offsets in UTF-8 bytes shift Python
string indexes by +1 per 2-byte Arabic letter. This converter keeps `<bdi>`
caption pills aligned. Custom vocabulary is capped at 1000 terms.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

MAX_CUSTOM_VOCABULARY = 1000


class OffsetError(ValueError):
    """Invalid byte span or vocabulary."""


def utf8_byte_span_to_char_span(text: str, start_byte: int, end_byte: int) -> tuple[int, int]:
    """Return `[start_char, end_char)` for a UTF-8 byte span on `text`."""
    if not isinstance(text, str):
        raise OffsetError("text must be a Unicode string")
    encoded = text.encode("utf-8")
    start_byte = int(start_byte)
    end_byte = int(end_byte)
    if start_byte < 0 or end_byte < start_byte or end_byte > len(encoded):
        raise OffsetError(
            f"byte span [{start_byte}, {end_byte}) is outside 0..{len(encoded)}"
        )
    try:
        prefix = encoded[:start_byte].decode("utf-8")
        mid = encoded[start_byte:end_byte].decode("utf-8")
    except UnicodeDecodeError as exc:
        raise OffsetError("byte span splits a UTF-8 sequence") from exc
    start_char = len(prefix)
    end_char = start_char + len(mid)
    if text[start_char:end_char] != mid:
        raise OffsetError("character slice drifted from the decoded byte span")
    return start_char, end_char


def slice_by_utf8_bytes(text: str, start_byte: int, end_byte: int) -> str:
    start_char, end_char = utf8_byte_span_to_char_span(text, start_byte, end_byte)
    return text[start_char:end_char]


def load_custom_vocabulary(path: Path) -> list[str]:
    raw = path.read_text(encoding="utf-8")
    if path.suffix.lower() == ".json":
        data = json.loads(raw)
        if isinstance(data, dict):
            terms = data.get("terms") or data.get("custom_vocabulary") or []
        else:
            terms = data
        if not isinstance(terms, list):
            raise OffsetError("vocabulary JSON must be a list or an object with terms")
        words = [str(item).strip() for item in terms if str(item).strip()]
    else:
        words = [line.strip() for line in raw.splitlines() if line.strip() and not line.lstrip().startswith("#")]
    seen: set[str] = set()
    ordered: list[str] = []
    for word in words:
        if word not in seen:
            seen.add(word)
            ordered.append(word)
    if len(ordered) > MAX_CUSTOM_VOCABULARY:
        raise OffsetError(f"custom vocabulary has {len(ordered)} terms; max is {MAX_CUSTOM_VOCABULARY}")
    return ordered


def map_word_info(text: str, word_info: list[dict]) -> list[dict]:
    mapped = []
    for item in word_info:
        start_byte = int(item["start_byte"] if "start_byte" in item else item["start"])
        end_byte = int(item["end_byte"] if "end_byte" in item else item["end"])
        start_char, end_char = utf8_byte_span_to_char_span(text, start_byte, end_byte)
        mapped.append({
            **item,
            "start_char": start_char,
            "end_char": end_char,
            "word": text[start_char:end_char],
        })
    return mapped


def ingest_caption_words(payload: dict) -> dict:
    """Remap provider UTF-8 byte offsets onto caption word records.

    Accepts a transcript envelope with `text` and `word_info` or `words`.
    Records that already use character times and no byte fields pass through.
    """
    if not isinstance(payload, dict):
        raise OffsetError("caption ingest payload must be an object")
    text = payload.get("text") or payload.get("transcript") or ""
    records = payload.get("word_info") or payload.get("words") or []
    if not isinstance(records, list):
        raise OffsetError("word_info/words must be a list")
    needs_map = any(
        isinstance(item, dict) and ("start_byte" in item or "end_byte" in item)
        for item in records
    )
    if not needs_map:
        return payload
    if not isinstance(text, str) or not text:
        raise OffsetError("byte-offset ingest needs the transcript text")
    mapped = map_word_info(text, records)
    out = dict(payload)
    key = "word_info" if "word_info" in payload else "words"
    out[key] = mapped
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--text")
    ap.add_argument("--start-byte", type=int)
    ap.add_argument("--end-byte", type=int)
    ap.add_argument("--vocab")
    ap.add_argument("--ingest-json", help="Caption JSON with text plus UTF-8 byte word offsets")
    ap.add_argument("--out", help="Write remapped caption JSON here")
    args = ap.parse_args(argv)
    try:
        if args.ingest_json:
            payload = ingest_caption_words(json.loads(Path(args.ingest_json).read_text(encoding="utf-8")))
            if args.vocab:
                payload["custom_vocabulary"] = load_custom_vocabulary(Path(args.vocab))
            rendered = json.dumps(payload, ensure_ascii=False, indent=2)
            if args.out:
                Path(args.out).write_text(rendered + "\n", encoding="utf-8")
            else:
                print(rendered)
            return 0
        if args.text is None or args.start_byte is None or args.end_byte is None:
            raise OffsetError("--text, --start-byte and --end-byte are required unless --ingest-json is set")
        start_char, end_char = utf8_byte_span_to_char_span(args.text, args.start_byte, args.end_byte)
        payload = {
            "start_char": start_char,
            "end_char": end_char,
            "slice": args.text[start_char:end_char],
        }
        if args.vocab:
            payload["custom_vocabulary"] = load_custom_vocabulary(Path(args.vocab))
    except (OffsetError, OSError, json.JSONDecodeError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print(json.dumps(payload, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
