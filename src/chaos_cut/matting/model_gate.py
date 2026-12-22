"""Commercial matting allowlist loaded from PROVENANCE.md. Fail closed on blocked backbones and VRAM."""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
PROVENANCE = ROOT / "PROVENANCE.md"
VRAM_CAP_MIB = 4740


class NonPermissiveBackboneOrVramCapError(ValueError):
    """Raised when a matting repo is blocked or exceeds the workstation VRAM cap."""


def _parse_rows(text: str) -> list[dict]:
    rows = []
    for line in text.splitlines():
        if not line.startswith("|"):
            continue
        cells = [c.strip() for c in line.strip("|").split("|")]
        if len(cells) < 5 or cells[0] in {"Model", "---"} or set(cells[0]) <= {"-"}:
            continue
        peak = cells[3]
        rows.append(
            {
                "model": cells[0],
                "revision": cells[1],
                "licence": cells[2],
                "peak_mib": None if peak in {"n/a", ""} else int(peak),
                "status": cells[4],
            }
        )
    return rows


def load_allowlist(path: Path = PROVENANCE) -> list[dict]:
    return _parse_rows(path.read_text(encoding="utf-8"))


def _match(repo: str, model: str) -> bool:
    repo_l = repo.strip().lower()
    model_l = model.strip().lower()
    return repo_l == model_l or repo_l in model_l or model_l.startswith(repo_l)


def assert_model_allowed(
    repo: str,
    *,
    revision: str | None = None,
    trust_remote_code: bool = False,
    peak_mib: int | None = None,
) -> dict:
    if trust_remote_code:
        raise NonPermissiveBackboneOrVramCapError("trust_remote_code must stay false")
    rows = load_allowlist()
    matched = [row for row in rows if _match(repo, row["model"])]
    if not matched:
        raise NonPermissiveBackboneOrVramCapError(f"matting repo is not on the commercial allowlist: {repo}")
    row = matched[0]
    if row["status"] != "allowed":
        raise NonPermissiveBackboneOrVramCapError(
            f"NonPermissiveBackboneOrVramCapError: {repo} is firewalled ({row['status']})"
        )
    if revision and row["revision"] not in {"blocked", revision}:
        raise NonPermissiveBackboneOrVramCapError(f"revision mismatch for {repo}")
    declared = peak_mib if peak_mib is not None else row["peak_mib"]
    if declared is not None and declared > VRAM_CAP_MIB:
        raise NonPermissiveBackboneOrVramCapError(
            f"peak {declared} MiB exceeds {VRAM_CAP_MIB} MiB cap"
        )
    return row
