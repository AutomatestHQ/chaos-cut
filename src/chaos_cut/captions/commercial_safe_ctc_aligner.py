"""Commercial-safe mixed Arabic-English CTC aligner guards. Does not load NC weights."""
from __future__ import annotations

from typing import Iterable

ALLOWED_CHECKPOINTS = frozenset(
    {
        "jonatasgrosman/wav2vec2-large-xlsr-53-arabic",
        "facebook/wav2vec2-large-xlsr-53",
    }
)
BANNED_CHECKPOINTS = frozenset(
    {
        "MahmoudAshraf/mms-300m-1130-forced-aligner",
        "facebook/mms-300m",
        "mms-300m",
    }
)
ISO_ARA = "ara"


class NonCommercialAlignerError(ValueError):
    pass


def assert_checkpoint_allowed(repo: str) -> str:
    key = repo.strip()
    lowered = key.lower()
    if key in BANNED_CHECKPOINTS or "mms-300m" in lowered or "whisperx" in lowered:
        raise NonCommercialAlignerError(f"banned aligner checkpoint: {repo}")
    if key not in ALLOWED_CHECKPOINTS:
        raise NonCommercialAlignerError(f"checkpoint is not on the Apache-2.0 allowlist: {repo}")
    return key


def clamp_star_index(star_id: int, vocab_size: int) -> int:
    if vocab_size <= 0:
        raise ValueError("vocab_size must be positive")
    if star_id < 0 or star_id >= vocab_size:
        raise ValueError(f"<star> token {star_id} is outside vocab 0..{vocab_size - 1}")
    return star_id


def require_iso_ara(code: str) -> str:
    if code != ISO_ARA:
        raise ValueError(f"Arabic alignment requires iso={ISO_ARA!r}, got {code!r}")
    return code


def preserve_display_tokens(tokens: Iterable[str]) -> list[str]:
    """Keep original Arabic script and inline English technical terms."""
    return [str(t) for t in tokens]


def align_display_tokens(
    display_tokens: list[str],
    spans: list[tuple[int, int]],
    *,
    iso: str = ISO_ARA,
    checkpoint: str = "jonatasgrosman/wav2vec2-large-xlsr-53-arabic",
) -> list[dict]:
    assert_checkpoint_allowed(checkpoint)
    require_iso_ara(iso)
    kept = preserve_display_tokens(display_tokens)
    if len(kept) != len(spans):
        raise ValueError("display tokens and spans must have the same length")
    out = []
    prev_end = -1
    for token, (start, end) in zip(kept, spans):
        if start < 0 or end < start:
            raise ValueError("invalid span")
        if start < prev_end:
            raise ValueError("token spans must be monotonic")
        out.append({"text": token, "start_sample": start, "end_sample": end})
        prev_end = end
    return out
