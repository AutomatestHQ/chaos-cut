#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Regression tests for symmetric (540, 960) 1080x1920 Shorts centering, mindmap clamping, alcove clearance, and F00/F01 picks."""
from __future__ import annotations

import json
import sys
from pathlib import Path

from PIL import Image

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT / "shared/scripts") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "shared/scripts"))

import shorts_screen_center_gate as gate  # noqa: E402


def test_house_standards_has_symmetric_screen_center_contract() -> None:
    hs = json.loads((REPO_ROOT / "shared/house-standards.json").read_text(encoding="utf-8"))
    sc = hs["framing"]["screen_center_1080x1920"]
    assert sc["target_cx_px"] == 540.0
    assert sc["target_cy_px"] == 960.0
    assert sc["stage_x_bounds_px"] == [72, 1008]
    assert sc["stage_width_px"] == 936
    assert sc["body_y_bounds_px"] == [339, 1581]
    assert sc["spoken_outro_y_bounds_px"] == [430, 1491]
    assert sc["mindmap_inner_margin_min_px"] == 36
    assert sc["local_crosshair_preview_required"] is True


def test_verify_symmetric_screen_center_accepts_centered_and_rejects_lopsided() -> None:
    body = gate.verify_symmetric_screen_center((72, 339, 1008, 1581))
    assert body["ok"] is True
    assert body["left_margin_px"] == 72 and body["right_margin_px"] == 72
    assert body["top_margin_px"] == 339 and body["bottom_margin_px"] == 339
    assert body["center_x_px"] == 540.0 and body["center_y_px"] == 960.0

    outro = gate.verify_symmetric_screen_center((72, 430, 1008, 1491))
    assert outro["ok"] is True
    assert outro["center_x_px"] == 540.0
    assert abs(outro["delta_cy_px"]) <= 0.5

    # Episode 2 Draft v1 regression: [36 .. 920] x [193 .. 1438] was shifted left & up (cx=478, cy=815.5)
    lopsided = gate.verify_symmetric_screen_center((36, 193, 920, 1438))
    assert lopsided["ok"] is False
    assert lopsided["delta_cx_px"] == -62.0


def test_clamp_symmetric_mindmap_nodes_prevents_overshoot_and_bottom_collision() -> None:
    good_pentagon = [
        {"label": "Top", "dx": 0.0, "dy": -228.0, "half_w": 115.0, "progress": 1.08},
        {"label": "UpperR", "dx": 280.0, "dy": -104.0, "half_w": 140.0, "progress": 1.12},
        {"label": "LowerR", "dx": 222.0, "dy": 182.0, "half_w": 125.0, "progress": 1.0},
        {"label": "LowerL", "dx": -222.0, "dy": 182.0, "half_w": 125.0, "progress": 1.0},
        {"label": "UpperL", "dx": -280.0, "dy": -104.0, "half_w": 140.0, "progress": 1.12},
    ]
    res = gate.clamp_symmetric_mindmap_nodes(good_pentagon)
    assert res["ok"] is True
    assert res["clamped_count"] >= 2
    for p in res["placed"]:
        assert p["pill_x0"] >= 72 + 36 - 0.5
        assert p["pill_x1"] <= 1008 - 36 + 0.5

    # Polar 54/126 deg regression: dx = +-131.5 -> 263 px center-to-center < 380 px min_same_row_sep_px
    narrow_polar = [
        {"label": "BotR", "dx": 131.5, "dy": 181.0, "half_w": 135.0, "progress": 1.0},
        {"label": "BotL", "dx": -131.5, "dy": 181.0, "half_w": 135.0, "progress": 1.0},
    ]
    bad = gate.clamp_symmetric_mindmap_nodes(narrow_polar)
    assert bad["ok"] is False
    assert any("narrow_pair_sep" in v for v in bad["violations"])


def test_companion_alcove_clearance_enforces_zero_overlap() -> None:
    safe_cards = [
        (116, 545, 964, 907),   # upper full-width diagram above y=1143
        (116, 955, 772, 1331),  # lower-left card kept <= x=772 beside Robo-the owner (792..984)
    ]
    ok_res = gate.verify_companion_alcove_clearance(safe_cards)
    assert ok_res["ok"] is True

    overlapping_cards = [
        (116, 955, 964, 1331),  # full-width lower card collides with Robo-the owner alcove!
    ]
    bad_res = gate.verify_companion_alcove_clearance(overlapping_cards)
    assert bad_res["ok"] is False
    assert bad_res["colliding_box_indices"] == [0]


def test_select_best_narration_picks_uses_exact_f00_f01_chunk_keys() -> None:
    picks = {
        "F00": {"file": "F00_s9999.wav", "flagged": True},
        "F01": {"file": "F01_s9999.wav", "flagged": True},
    }
    rounds = [
        {
            "F00_s9999.wav": {"chunk": "F00", "wer": 0.14},
            "F01_s9999.wav": {"chunk": "F01", "wer": 0.22},
        },
        {
            "F00_s1234.wav": {"chunk": "F00", "wer": 0.00},
            "F01_s2024.wav": {"chunk": "F01", "wer": 0.04},
        },
    ]
    out = gate.select_best_narration_picks(picks, rounds)
    assert out["F00"]["flagged"] is False
    assert out["F00"]["file"] == "F00_s1234.wav"
    assert out["F01"]["flagged"] is False
    assert out["F01"]["file"] == "F01_s2024.wav"


def test_draw_crosshair_preview_overlay_marks_center_axes() -> None:
    im = Image.new("RGB", (1080, 1920), (6, 8, 13))
    ov = gate.draw_crosshair_preview_overlay(im, (72, 339, 1008, 1581))
    assert ov.getpixel((540, 100)) == (255, 184, 0)
    assert ov.getpixel((100, 960)) == (255, 184, 0)
