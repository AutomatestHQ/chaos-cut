#!/usr/bin/env python3
"""verify_models.py NAME FILE [NAME FILE ...] | --list: check downloaded model files against shared/models-manifest.json (SHA256).
Exit 1 on any mismatch; never run a model whose hash does not match (supply-chain and licence guard)."""
import hashlib, json, sys
from pathlib import Path

MANIFEST = Path(__file__).resolve().parents[1] / "models-manifest.json"


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main(argv: list[str]) -> int:
    models = json.loads(MANIFEST.read_text(encoding="utf-8"))["models"]
    if not argv or argv[0] == "--list":
        for k, v in models.items():
            print(k, v["sha256"], v.get("license", ""))
        return 0
    if len(argv) % 2:
        print(__doc__, file=sys.stderr); return 2
    bad = 0
    for name, file in zip(argv[::2], argv[1::2]):
        want = models[name]["sha256"]; got = sha256(Path(file))
        print(("OK   " if got == want else "FAIL ") + f"{name} {file}"); bad |= got != want
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
