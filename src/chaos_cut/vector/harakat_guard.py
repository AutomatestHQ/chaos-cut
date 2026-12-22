"""Keep Arabic base letters and combining Harakat in one unbroken shaped run."""
from __future__ import annotations

import unicodedata

HARAKAT = frozenset(
    chr(c)
    for c in list(range(0x064B, 0x0660)) + [0x0670] + list(range(0x06D6, 0x06EE))
)


def _is_arabic_base(ch: str) -> bool:
    return "\u0600" <= ch <= "\u06FF" and ch not in HARAKAT and unicodedata.category(ch).startswith("L")


def clusters(text: str) -> list[str]:
    out: list[str] = []
    buf = ""
    for ch in text:
        if ch in HARAKAT:
            if not buf:
                raise ValueError("Harakat without a base letter")
            buf += ch
            continue
        if buf:
            out.append(buf)
        buf = ch
    if buf:
        out.append(buf)
    return out


def split_breaks_harakat(parts: list[str]) -> bool:
    """True when a color/weight/box split lands between a base letter and its Harakat."""
    for i, part in enumerate(parts):
        if part and part[0] in HARAKAT:
            return True
        if (
            i + 1 < len(parts)
            and part
            and parts[i + 1]
            and part[-1] not in HARAKAT
            and _is_arabic_base(part[-1])
            and parts[i + 1][0] in HARAKAT
        ):
            return True
    return False


def assert_unbroken_arabic_clusters(text: str, spans: list[str] | None = None) -> None:
    clusters(text)
    if spans is not None and split_breaks_harakat(spans):
        raise ValueError("Arabic base letter split from combining Harakat")
