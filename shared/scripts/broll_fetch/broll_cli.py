#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""CLI entrypoint for shared/scripts/broll_fetch (#58)."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

try:
    from .broll_adapters import DEFAULT_LICENCE_FILTER, fetch, write_licence_outputs
    from .broll_conform import _allowed_retro_modes
except ImportError:
    from broll_adapters import DEFAULT_LICENCE_FILTER, fetch, write_licence_outputs  # type: ignore[no-redef]
    from broll_conform import _allowed_retro_modes  # type: ignore[no-redef]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--query", action="append", required=True, help="B-roll search query (repeatable)")
    ap.add_argument("--out-dir", required=True, help="Output folder for conformed clips, photos.json, licences.csv, credits.md")
    ap.add_argument("--words", default="", help="Spoken words illustrated by the clip")
    ap.add_argument("--src-in", type=float, default=0.0, help="Candidate source start offset in seconds")
    ap.add_argument("--duration", type=float, default=3.0, help="Conformed clip duration in seconds (<= 3.0)")
    ap.add_argument("--beat-duration", type=float, default=None, help="Target beat duration in seconds (<= 3.0)")
    ap.add_argument("--rejected-log", default=None, help="JSON log path persisting rejected candidates across rounds")
    ap.add_argument("--adapters", default="", help="Comma-separated adapter chain (default: keyless chain)")
    ap.add_argument("--offline", action="store_true", help="Use local own_cards adapter only (zero network)")
    ap.add_argument("--upscale-retro", type=str.lower, default="off", choices=list(_allowed_retro_modes()),
                    help="Opt-in commercial-safe retro 4:3 B-roll upscale mode (default: off)")
    ap.add_argument("--save-ffv1-master", default=None, help="Optional lossless FFV1 MKV archival master path (single --query only)")
    ap.add_argument("--allow-game-character-faces", action="store_true",
                    help="Allow stylized 3D game cutscene characters after manual human check")
    ap.add_argument("--allow-cpu-fallback", action="store_true",
                    help="Explicitly allow CPU fallback if Vulkan libplacebo is unavailable")
    a = ap.parse_args(argv)
    if a.save_ffv1_master and len(a.query) > 1:
        ap.error("--save-ffv1-master supports a single --query only (otherwise subsequent clips would overwrite it)")

    adapters = [x.strip() for x in a.adapters.split(",") if x.strip()] if a.adapters else None
    rows = []
    for q in a.query:
        res = fetch(
            q,
            DEFAULT_LICENCE_FILTER,
            out_dir=a.out_dir,
            words_illustrated=a.words or q,
            src_in=a.src_in,
            duration_s=a.duration,
            beat_duration_s=a.beat_duration,
            adapters=adapters,
            allow_network=not a.offline,
            retro_upscale=a.upscale_retro,
            save_ffv1_master=a.save_ffv1_master,
            allow_game_character_faces=a.allow_game_character_faces,
            allow_cpu_fallback=a.allow_cpu_fallback,
            rejected_log_path=a.rejected_log,
        )
        rows.append(res.licence_row)
    paths = write_licence_outputs(a.out_dir, rows)
    out_payload = {
        "clips": [r["file"] for r in rows],
        "photos_json": str(paths["photos_json"]),
        "licences_csv": str(paths["licences_csv"]),
        "credits_md": str(paths["credits_md"]),
    }
    rej_path = Path(a.rejected_log) if a.rejected_log else (Path(a.out_dir) / "rejected_candidates.json")
    if rej_path.is_file():
        out_payload["rejected_log"] = str(rej_path)
    print(json.dumps(out_payload, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
