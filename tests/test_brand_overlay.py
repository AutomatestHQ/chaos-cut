"""Unit tests for ChaosCut optional private brand overlay resolution."""

from __future__ import annotations

import json
from pathlib import Path

import sys
_SCRIPTS = str(Path(__file__).resolve().parents[1] / 'shared' / 'scripts')
if _SCRIPTS not in sys.path:
    sys.path.insert(0, _SCRIPTS)
import brand_overlay  # noqa: E402


def test_neutral_default_loads_without_overlay(monkeypatch):
    for var in ("CHAOSCUT_BRAND_OVERLAY", "AUTOMATEST_BRAIN_DIR", "CHAOSCUT_BRAND_OVERLAY_PATH"):
        monkeypatch.delenv(var, raising=False)

    assert brand_overlay.resolve_overlay_dir("automatest") is None
    assert brand_overlay.resolve_overlay_dir("omg") is None
    assert not brand_overlay.is_overlay_active()

    kit = brand_overlay.load_brand_kit()
    assert kit["_overlay_source"] == "neutral-default"
    assert kit["brandName"] == "Example Studio"
    assert "drive_folder_id" not in json.dumps(kit)


def test_explicit_overlay_env_takes_precedence(monkeypatch, tmp_path: Path):
    overlay_dir = tmp_path / "custom-brand"
    overlay_dir.mkdir()
    (overlay_dir / "brand-kit.json").write_text(
        json.dumps({"brand": {"id": "custom", "name": "Custom Brand"}}),
        encoding="utf-8",
    )
    monkeypatch.setenv("CHAOSCUT_BRAND_OVERLAY", str(overlay_dir))

    assert brand_overlay.is_overlay_active()
    kit = brand_overlay.load_brand_kit()
    assert kit["brand"]["id"] == "custom"
    assert kit["_overlay_source"].endswith("brand-kit.json")


def test_brain_dir_env_resolution(monkeypatch, tmp_path: Path):
    for var in ("CHAOSCUT_BRAND_OVERLAY", "AUTOMATEST_BRAIN_DIR", "CHAOSCUT_BRAND_OVERLAY_PATH"):
        monkeypatch.delenv(var, raising=False)

    retro_root = tmp_path / "retro-brain"
    omg_brand = retro_root / "brand" / "retro"
    omg_brand.mkdir(parents=True)
    (omg_brand / "brand.json").write_text(
        json.dumps({"brandName": "Private OMG Test", "shortName": "OMG"}),
        encoding="utf-8",
    )
    monkeypatch.setenv("CHAOSCUT_BRAND_OVERLAY_PATH", str(omg_brand))

    kit = brand_overlay.load_brand_kit("omg")
    assert kit["shortName"] == "OMG"
    assert brand_overlay.is_overlay_active("omg")
    assert not brand_overlay.is_overlay_active("automatest")


def test_overlay_path_list_picks_matching_brand(monkeypatch, tmp_path: Path):
    import os
    for var in ("CHAOSCUT_BRAND_OVERLAY", "AUTOMATEST_BRAIN_DIR", "CHAOSCUT_BRAND_OVERLAY_PATH"):
        monkeypatch.delenv(var, raising=False)
    first = tmp_path / "overlays" / "school"
    second = tmp_path / "overlays" / "retro"
    first.mkdir(parents=True)
    second.mkdir(parents=True)
    (first / "brand.json").write_text(json.dumps({"brandName": "School"}), encoding="utf-8")
    (second / "brand.json").write_text(json.dumps({"brandName": "Retro", "shortName": "Retro"}), encoding="utf-8")
    monkeypatch.setenv("CHAOSCUT_BRAND_OVERLAY_PATH", os.pathsep.join([str(first), str(second)]))

    assert brand_overlay.overlay_path_entries() == [first.resolve(), second.resolve()]
    assert brand_overlay.resolve_overlay_dir("retro") == second.resolve()
    assert brand_overlay.resolve_overlay_dir("school") == first.resolve()
    assert brand_overlay.resolve_overlay_dir("automatest") is None
    assert brand_overlay.resolve_overlay_dir() == first.resolve()
