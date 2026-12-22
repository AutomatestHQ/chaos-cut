# SPDX-License-Identifier: Apache-2.0
"""Provider-neutral, keyless-by-default B-roll fetch + conform + licence logging package (#58).

Public interface:
  fetch(query, licence_filter=None, *, out_dir, words_illustrated="", duration_s=3.0, adapters=None) -> FetchResult
Default keyless chain (allow_network=True): Wikimedia Commons -> NASA -> (optional env-keyed Pexels/Pixabay) -> own motion cards fallback.
Offline mode (allow_network=False): own motion cards only.
"""
try:
    from .broll_adapters import (
        DEFAULT_LICENCE_FILTER,
        FetchResult,
        broll_fetch_chain,
        fetch,
        write_licence_outputs,
    )
    from .broll_conform import conform_broll_clip
    from .broll_frame_check import (
        check_frame_clean,
        check_scene_cuts,
        check_window_length,
        load_rejected_candidates,
        precheck_broll_candidate,
        record_rejected_candidate,
    )
except ImportError:
    from broll_adapters import (  # type: ignore[no-redef]
        DEFAULT_LICENCE_FILTER,
        FetchResult,
        broll_fetch_chain,
        fetch,
        write_licence_outputs,
    )
    from broll_conform import conform_broll_clip  # type: ignore[no-redef]
    from broll_frame_check import (  # type: ignore[no-redef]
        check_frame_clean,
        check_scene_cuts,
        check_window_length,
        load_rejected_candidates,
        precheck_broll_candidate,
        record_rejected_candidate,
    )

__all__ = [
    "DEFAULT_LICENCE_FILTER",
    "FetchResult",
    "broll_fetch_chain",
    "check_frame_clean",
    "check_scene_cuts",
    "check_window_length",
    "conform_broll_clip",
    "fetch",
    "load_rejected_candidates",
    "precheck_broll_candidate",
    "record_rejected_candidate",
    "write_licence_outputs",
]
