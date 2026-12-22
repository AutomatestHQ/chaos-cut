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
    for var in ("CHAOSCUT_BRAND_OVERLAY", "AUTOMATEST_BRAIN_DIR", "OMG_BRAIN_DIR"):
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
    for var in ("CHAOSCUT_BRAND_OVERLAY", "AUTOMATEST_BRAIN_DIR", "OMG_BRAIN_DIR"):
        monkeypatch.delenv(var, raising=False)

    omg_root = tmp_path / "omg-brain"
    omg_brand = omg_root / "brand" / "omg"
    omg_brand.mkdir(parents=True)
    (omg_brand / "brand.json").write_text(
        json.dumps({"brandName": "Private OMG Test", "shortName": "OMG"}),
        encoding="utf-8",
    )
    monkeypatch.setenv("OMG_BRAIN_DIR", str(omg_root))

    kit = brand_overlay.load_brand_kit("omg")
    assert kit["shortName"] == "OMG"
    assert brand_overlay.is_overlay_active("omg")
    assert not brand_overlay.is_overlay_active("automatest")
