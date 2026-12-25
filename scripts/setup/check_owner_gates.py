#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Advisory CI report (and --strict-production-ready gate) for open ChaosCut owner gates (#5)."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Sequence

REPO_ROOT = Path(__file__).resolve().parents[2]
HOUSE_JSON = REPO_ROOT / "shared" / "house-standards.json"
WAIVER_TOKENS = ("untrusted", "local test ca", "self-signed", "expired", "revoked", "todo")


def _get(node: dict[str, Any], key: str) -> Any:
    cur: Any = node
    for part in key.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return None
        cur = cur[part]
    return cur


def inspect_owner_gates(house_path: Path = HOUSE_JSON) -> dict[str, Any]:
    data = json.loads(house_path.read_text(encoding="utf-8"))
    open_gates: list[dict[str, str]] = []

    c2pa_obj = _get(data, "publish_gate.hidden_markers.c2pa")
    if isinstance(c2pa_obj, dict) and "signing_mode" in c2pa_obj:
        c2pa_mode = c2pa_obj["signing_mode"]
        if isinstance(c2pa_mode, bool) or not isinstance(c2pa_mode, str) or not c2pa_mode or c2pa_mode != c2pa_mode.strip():
            open_gates.append({
                "id": "c2pa.signing_mode.schema",
                "detail": f"invalid c2pa.signing_mode value: {c2pa_mode!r}",
            })
        elif c2pa_mode == "local_dev_ca":
            open_gates.append({
                "id": "c2pa.signing_mode",
                "detail": "signing_mode=local_dev_ca (pending public_trust_cert enrollment)",
            })
        elif c2pa_mode != "public_trust_cert":
            open_gates.append({
                "id": "c2pa.signing_mode.schema",
                "detail": f"unknown c2pa.signing_mode value: {c2pa_mode!r}",
            })

    c2pa_acc = _get(data, "publish_gate.hidden_markers.c2pa.accepted_validation_failure")
    if not isinstance(c2pa_acc, str) or not c2pa_acc.strip():
        open_gates.append({
            "id": "c2pa.accepted_validation_failure.schema",
            "detail": "missing or non-string accepted_validation_failure schema entry",
        })
    elif any(tok in c2pa_acc.lower() for tok in WAIVER_TOKENS):
        open_gates.append({"id": "c2pa.public_trust_cert", "detail": c2pa_acc})

    raw_open = _get(data, "retro.open_items")
    if not isinstance(raw_open, list):
        open_gates.append({"id": "retro.open_items.schema", "detail": "retro.open_items must be a list"})
    else:
        for idx, item in enumerate(raw_open):
            open_gates.append({"id": f"retro.open_items[{idx}]", "detail": str(item)})

    for key in ("qa_thresholds.matte_flicker.status", "qa_thresholds.edge_halo.status", "camera.status"):
        val = _get(data, key)
        if val is None or not isinstance(val, str):
            open_gates.append({"id": f"{key}.schema", "detail": f"missing status string at {key}"})
        elif "interim" in val.lower():
            open_gates.append({"id": key, "detail": val})

    for key in (
        "ingest.provisional",
        "publish_gate.provisional",
        "ambient.provisional",
        "ambient.qa_motion.provisional",
        "launch_video.provisional",
    ):
        val = _get(data, key)
        if val is True:
            open_gates.append({"id": key, "detail": "provisional=true pending 2 real production uses"})
        elif val is False:
            continue
        elif isinstance(val, list):
            if len(val) > 0:
                open_gates.append({"id": key, "detail": f"{len(val)} provisional key(s): {val}"})
        elif isinstance(val, str):
            if val.strip():
                open_gates.append({"id": key, "detail": val})
        else:
            open_gates.append({"id": f"{key}.schema", "detail": f"missing or unexpected provisional marker at {key}: {val!r}"})

    return {
        "schema": "chaos-cut/owner-gates-report/v1",
        "production_ready": len(open_gates) == 0,
        "open_count": len(open_gates),
        "open_gates": open_gates,
    }


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Inspect open ChaosCut owner gates (#5).")
    ap.add_argument("--house-json", type=Path, default=HOUSE_JSON)
    ap.add_argument("--strict-production-ready", action="store_true", help="Exit 1 if any owner gate remains open")
    args = ap.parse_args(argv)
    rep = inspect_owner_gates(args.house_json)
    print(json.dumps(rep, indent=2))
    if args.strict_production_ready and not rep["production_ready"]:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
