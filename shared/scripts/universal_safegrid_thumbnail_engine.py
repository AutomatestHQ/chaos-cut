"""Brand-neutral Universal Multi-Platform Safe-Grid (v5.0) & Dynamic-Pose
Protagonist Likeness Thumbnail Engine for ChaosCut.

Zero extra dependencies (Python stdlib only). Works out of the box in neutral
public mode using ``shared/brand/brand.json`` (``Example Studio``) and
resolves private brand kits, logos, and presenter likeness manifests through
``brand_overlay.py`` when ``CHAOSCUT_BRAND_OVERLAY``,
``CHAOSCUT_BRAND_OVERLAY_PATH``, or ``AUTOMATEST_BRAIN_DIR`` is configured.

Enforces:
- Multi-aspect safe-grid geometry for 9:16 Vertical Universal Master
  (1080x1920: Reels/Shorts/TikTok 9:16, IG Profile Grid 3:4, Social Feed 4:5,
  Square Search/Embed 1:1) and 16:9 Landscape Master (1920x1080: YouTube
  Long-Form / Courses & Launch Videos).
- Locked safe anchors and exclusion zones (IG Pin/Reel badge, IG Eye+Views
  counter, YouTube timestamp, mobile edge crop margins).
- Pure top-band seamless headroom extension planner (preserving full-bleed
  1080px left/right edges with zero upside-down hair reflection).
- Mentioned-Only 3P Logo Firewall with ``strip_tm_r=True`` normalization and
  fallback to the active brand topic badge on general episodes.
- Zero-dependency TrueType ``cmap`` font-coverage checker against
  ``IBMPlexSansArabic-Bold.ttf`` and ``CaliberDisplay-Bold.ttf`` to catch
  ``.notdef`` tofu boxes statically.
- Dynamic-pose protagonist likeness contract requiring
  ``pose_lock == "FORBIDDEN"``, SHA-256 reference portraits, and context-driven
  per-episode pose prompts without hardcoding any real person's name, Drive ID,
  or private asset in public ``chaos-cut``.
"""

from __future__ import annotations

import argparse
import copy
import json
import os
import re
import stat
import struct
import sys
import unicodedata
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

_SCRIPT_DIR = Path(__file__).resolve().parent
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

import brand_overlay  # noqa: E402
import brand_overlay_paths  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[2]
SCHEMA_VERSION = "5.0.0"
MAX_FONT_BYTES = 32 * 1024 * 1024
MAX_CMAP_ITERATIONS = 500_000
MAX_CMAP_RECORDS = 100_000
_VALID_SFNT_MAGICS = frozenset({b"\x00\x01\x00\x00", b"OTTO", b"true", b"typ1"})
_CANONICAL_9X16_CROPS = frozenset({
    "reels_shorts_tiktok_9x16",
    "ig_profile_grid_3x4",
    "social_feed_4x5",
    "square_search_embed_1x1",
})
_CANONICAL_9X16_EXCLUSIONS = frozenset({"ig_pin_reel_badge", "ig_eye_views_counter"})
_CANONICAL_16X9_CROPS = frozenset({"mobile_safe_16x9"})
_CANONICAL_16X9_EXCLUSIONS = frozenset({"youtube_timestamp"})

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_TRADEMARK_RE = re.compile(r"(?:[™®℠]|\((?:TM|R|SM|tm|r|sm)\)|\b(?:TM|SM)\b)")
_DRIVE_KEY_RE = re.compile(r"(?:drive_?folder_?id|drive_?file_?id|gdrive_?id|drive_?id)", flags=re.IGNORECASE)

PRIMARY_FONT_REL = "shared/fonts/IBMPlexSansArabic-Bold.ttf"
DISPLAY_FALLBACK_FONT_REL = "shared/fonts/caliber-duo/CaliberDisplay-Bold.ttf"


@dataclass(frozen=True)
class Rect:
    """Axis-aligned pixel rectangle [x0, x1) x [y0, y1)."""

    x0: int
    y0: int
    x1: int
    y1: int

    def __post_init__(self) -> None:
        import math

        vals: dict[str, float] = {}
        for _name, _val in (("x0", self.x0), ("y0", self.y0), ("x1", self.x1), ("y1", self.y1)):
            if isinstance(_val, bool) or not isinstance(_val, (int, float)):
                raise ValueError(f"Rect.{_name} must be a real finite number, got {_val!r}")
            try:
                _f = float(_val)
            except OverflowError:
                raise ValueError(f"Rect.{_name} overflow: {_val!r}") from None
            if not math.isfinite(_f):
                raise ValueError(f"Rect.{_name} must be finite, got {_val!r}")
            vals[_name] = _f
        if vals["x1"] < vals["x0"] or vals["y1"] < vals["y0"]:
            raise ValueError(f"Invalid Rect coordinates: {self!r}")
        if not (math.isfinite(vals["x1"] - vals["x0"]) and math.isfinite(vals["y1"] - vals["y0"])):
            raise ValueError(f"Rect span overflow: {self!r}")

    @property
    def width(self) -> int:
        return self.x1 - self.x0

    @property
    def height(self) -> int:
        return self.y1 - self.y0

    def intersects(self, other: "Rect") -> bool:
        """Return True when two rectangles have positive-area overlap."""
        if self.width <= 0 or self.height <= 0 or other.width <= 0 or other.height <= 0:
            return False
        return (
            self.x0 < other.x1
            and other.x0 < self.x1
            and self.y0 < other.y1
            and other.y0 < self.y1
        )

    def contains(self, inner: "Rect") -> bool:
        """Return True when ``inner`` lies completely inside ``self``."""
        return (
            self.x0 <= inner.x0
            and self.y0 <= inner.y0
            and inner.x1 <= self.x1
            and inner.y1 <= self.y1
        )

    def to_dict(self) -> dict[str, int]:
        return {"x0": self.x0, "y0": self.y0, "x1": self.x1, "y1": self.y1}


def rect_intersects(a: Rect, b: Rect) -> bool:
    """Convenience wrapper checking positive-area overlap between two Rects."""
    return a.intersects(b)


def rect_contains(outer: Rect, inner: Rect) -> bool:
    """Convenience wrapper checking whether outer fully contains inner."""
    return outer.contains(inner)


@dataclass(frozen=True)
class HeadroomExtensionPlan:
    """Plan for extending top sky/ceiling band without side-crop or flip."""

    required: bool
    canvas_width: int
    original_crown_y: int
    min_crown_y: int
    extension_px: int
    mode: str
    preserve_full_bleed_edges: bool
    full_bleed_width_px: int
    forbid_vertical_flip_hair_reflection: bool

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class LogoFirewallDecision:
    """Result of applying the Mentioned-Only 3P Logo Firewall + TM/R strip."""

    requested_logo_id: str | None
    normalized_logo_id: str | None
    display_label: str
    allowed_3p: bool
    used_fallback: bool
    strip_tm_r: bool
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class GateCheck:
    """Single pass/fail check in the Safe-Grid v5.0 gate suite."""

    gate_id: str
    passed: bool
    detail: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class SafeGridEvaluation:
    """Aggregated gate outcome for a thumbnail specification."""

    schema_version: str
    aspect: str
    passed: bool
    checks: list[GateCheck] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schemaVersion": self.schema_version,
            "aspect": self.aspect,
            "passed": self.passed,
            "checks": [c.to_dict() for c in self.checks],
            "errors": list(self.errors),
        }


# ---------------------------------------------------------------------------
# Neutral Built-In Safe-Grid v5.0 Geometry Constants
# ---------------------------------------------------------------------------

VERTICAL_9X16_DEFAULTS: dict[str, Any] = {
    "width": 1080,
    "height": 1920,
    "cropWindowsY": {
        "reels_shorts_tiktok_9x16": [0, 1920],
        "ig_profile_grid_3x4": [240, 1680],
        "social_feed_4x5": [285, 1635],
        "square_search_embed_1x1": [420, 1500],
    },
    "exclusions": {
        "ig_pin_reel_badge": {"x0": 885, "y0": 240, "x1": 1080, "y1": 395},
        "ig_eye_views_counter": {"x0": 24, "y0": 1568, "x1": 495, "y1": 1680},
    },
    "anchors": {
        "brandCornerBug": {"x": 76, "y": 312, "maxW": 220, "maxH": 72},
        "subjectCrownMinY": 345,
        "topicLogo": {"centerX": 540, "baselineBottomY": 1396, "maxW": 560, "maxH": 160},
        "hookPill": {"topY": 1416, "height": 80, "bottomY": 1496, "maxW": 920},
    },
}

LANDSCAPE_16X9_DEFAULTS: dict[str, Any] = {
    "width": 1920,
    "height": 1080,
    "safeMargin": {"x0": 96, "y0": 72, "x1": 1824, "y1": 1008},
    "exclusions": {
        "youtube_timestamp": {"x0": 1660, "y0": 940, "x1": 1920, "y1": 1080},
    },
    "anchors": {
        "brandCornerBug": {"x": 96, "y": 72, "maxW": 280, "maxH": 90},
        "subjectCrownMinY": 96,
        "topicLogo": {"centerX": 1420, "baselineBottomY": 740, "maxW": 560, "maxH": 180},
        "hookPill": {"topY": 780, "height": 110, "bottomY": 890, "maxW": 840},
    },
}

NEUTRAL_THUMBNAIL_CONFIG_DEFAULTS: dict[str, Any] = {
    "schemaVersion": SCHEMA_VERSION,
    "poseLock": "FORBIDDEN",
    "likenessManifest": "likeness/presenter_likeness_manifest_v1.json",
    "fallbackTopicBadge": "DEMO // TOPIC",
    "stripTrademarkSymbols": True,
    "mentionedOnly3pLogoFirewall": True,
    "fonts": {
        "primary": PRIMARY_FONT_REL,
        "displayFallback": DISPLAY_FALLBACK_FONT_REL,
    },
    "vertical9x16": VERTICAL_9X16_DEFAULTS,
    "landscape16x9": LANDSCAPE_16X9_DEFAULTS,
}


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    merged = copy.deepcopy(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(merged.get(k), dict):
            merged[k] = _deep_merge(merged[k], v)
        else:
            merged[k] = copy.deepcopy(v)
    return merged


def _as_int(value: Any, name: str = "value") -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer, got {value!r}")
    return value


def _is_safe_relative_path(rel: str) -> bool:
    if not isinstance(rel, str) or not rel.strip():
        return False
    if "\\" in rel or "\x00" in rel or any(ord(ch) < 32 for ch in rel):
        return False
    p = Path(rel)
    return not p.is_absolute() and ".." not in p.parts and not rel.startswith("~")


def _has_symlink_relative_to(root: Path, target: Path) -> bool:
    """Return True if target or any parent strictly under root is a symlink."""
    cur = target
    root_norm = root.resolve()
    while True:
        if cur.is_symlink():
            return True
        try:
            if cur.resolve() == root_norm:
                return False
        except OSError:
            return True
        parent = cur.parent
        if parent == cur:
            return False
        cur = parent


def _dict_to_rect(d: dict[str, Any]) -> Rect:
    if not isinstance(d, dict):
        raise ValueError(f"Rect must be an object, got {d!r}")
    return Rect(
        _as_int(d["x0"], "x0"),
        _as_int(d["y0"], "y0"),
        _as_int(d["x1"], "x1"),
        _as_int(d["y1"], "y1"),
    )


# ---------------------------------------------------------------------------
# Brand Overlay & Likeness Manifest Contract
# ---------------------------------------------------------------------------

def load_thumbnail_config(brand_id: str | None = None) -> dict[str, Any]:
    """Load merged ``thumbnail_system_v5`` config from active overlay or neutral default."""
    kit = brand_overlay.load_brand_kit(brand_id)
    overlay_cfg = kit.get("thumbnail_system_v5")
    cfg = copy.deepcopy(NEUTRAL_THUMBNAIL_CONFIG_DEFAULTS)
    if isinstance(overlay_cfg, dict):
        cfg = _deep_merge(cfg, overlay_cfg)
    cfg["_overlay_source"] = kit.get("_overlay_source", "neutral-default")
    cfg["_brand_name"] = (
        kit.get("brandName")
        or (kit.get("brand", {}).get("name") if isinstance(kit.get("brand"), dict) else None)
        or "Example Studio"
    )
    return cfg


def resolve_likeness_manifest(
    presenter_slug: str | None = None,
    brand_id: str | None = None,
) -> tuple[Path | None, dict[str, Any] | None]:
    """Resolve ``likeness/<presenter>_likeness_manifest_v1.json`` via ``brand_overlay``.

    Returns ``(resolved_path, parsed_dict)`` or ``(None, None)`` when running in
    neutral mode or when no manifest file is present in the active overlay.
    """
    cfg = load_thumbnail_config(brand_id)
    if presenter_slug:
        slug = presenter_slug.strip().lower()
        if not _SLUG_RE.fullmatch(slug):
            raise ValueError(f"Invalid presenter slug: {presenter_slug!r}")
        rel_path = f"likeness/{slug}_likeness_manifest_v1.json"
    else:
        rel_path = str(cfg.get("likenessManifest") or "likeness/presenter_likeness_manifest_v1.json").strip()
        if not _is_safe_relative_path(rel_path) or not rel_path.startswith("likeness/"):
            raise ValueError(f"Invalid likenessManifest relative path: {rel_path!r}")

    hit = brand_overlay.resolve_asset(rel_path, brand_id)
    if hit is None:
        return None, None
    roots_to_check = [*brand_overlay_paths._overlay_roots(), REPO_ROOT.resolve()]
    containing = next((r for r in roots_to_check if hit.resolve().is_relative_to(r.resolve())), None)
    if hit.is_symlink() or not hit.is_file() or (containing is not None and _has_symlink_relative_to(containing, hit)):
        raise ValueError(f"Refusing symlinked likeness manifest path: {hit}")
    data = brand_overlay._safe_read_json_file(hit)
    if not isinstance(data, dict):
        raise ValueError(f"Likeness manifest must be a JSON object: {hit}")
    return hit, data


def _find_drive_keys(obj: Any, prefix: str = "") -> list[str]:
    """Iteratively detect any private Drive ID keys without risking RecursionError."""
    hits: list[str] = []
    stack: list[tuple[Any, str]] = [(obj, prefix)]
    while stack:
        cur, pref = stack.pop()
        if isinstance(cur, dict):
            for k, v in cur.items():
                full = f"{pref}.{k}" if pref else str(k)
                if _DRIVE_KEY_RE.search(str(k)):
                    hits.append(full)
                stack.append((v, full))
        elif isinstance(cur, list):
            for idx, item in enumerate(cur):
                stack.append((item, f"{pref}[{idx}]"))
    return hits


def validate_likeness_manifest(
    manifest: dict[str, Any],
    *,
    episode_pose_prompt: str | None = None,
    episode_pose_id: str | None = None,
    prior_pose_id: str | None = None,
    require_no_drive_ids: bool = False,
) -> list[GateCheck]:
    """Validate dynamic-pose protagonist likeness manifest contract."""
    checks: list[GateCheck] = []

    pose_lock = manifest.get("pose_lock")
    checks.append(
        GateCheck(
            gate_id="likeness.pose_lock_forbidden",
            passed=(pose_lock == "FORBIDDEN"),
            detail=f"pose_lock={pose_lock!r} (required: 'FORBIDDEN')",
        )
    )

    refs = manifest.get("reference_portraits")
    valid_refs = isinstance(refs, list) and len(refs) > 0
    bad_sha: list[str] = []
    if valid_refs:
        for idx, item in enumerate(refs):
            if not isinstance(item, dict):
                bad_sha.append(f"index {idx}: not an object")
                continue
            ref_file = str(item.get("file") or "").strip()
            if not _is_safe_relative_path(ref_file):
                bad_sha.append(f"index {idx}: unsafe or missing file path {ref_file!r}")
            sha = str(item.get("sha256") or "").strip()
            if not _SHA256_RE.fullmatch(sha):
                bad_sha.append(f"index {idx}: invalid sha256 {sha!r}")
    else:
        bad_sha.append("reference_portraits must be a non-empty list")

    checks.append(
        GateCheck(
            gate_id="likeness.reference_portraits_sha256",
            passed=(valid_refs and len(bad_sha) == 0),
            detail="all reference portraits have valid 64-hex SHA-256" if not bad_sha else "; ".join(bad_sha),
        )
    )

    if episode_pose_prompt is not None:
        prompt_ok = len(episode_pose_prompt.strip()) >= 12
        checks.append(
            GateCheck(
                gate_id="likeness.dynamic_pose_prompt",
                passed=prompt_ok,
                detail=f"pose prompt length={len(episode_pose_prompt.strip())} (min 12 chars)",
            )
        )

    if prior_pose_id is not None and episode_pose_id is not None:
        not_repeated = episode_pose_id.strip().lower() != prior_pose_id.strip().lower()
        checks.append(
            GateCheck(
                gate_id="likeness.pose_not_repeated",
                passed=not_repeated,
                detail=(
                    f"episode_pose_id={episode_pose_id!r} differs from prior_pose_id={prior_pose_id!r}"
                    if not_repeated
                    else f"static cutout/pose reused: {episode_pose_id!r} == {prior_pose_id!r}"
                ),
            )
        )

    if require_no_drive_ids:
        drive_keys = _find_drive_keys(manifest)
        checks.append(
            GateCheck(
                gate_id="likeness.no_private_drive_ids",
                passed=(len(drive_keys) == 0),
                detail="no private Drive ID keys present" if not drive_keys else f"found keys: {drive_keys}",
            )
        )

    return checks


# ---------------------------------------------------------------------------
# Logo Firewall & Trademark Normalization
# ---------------------------------------------------------------------------

def strip_trademark_markers(label: str) -> str:
    """Remove ™, ®, ℠, (TM), (R), (SM) markers and collapse whitespace."""
    cleaned = _TRADEMARK_RE.sub("", label)
    cleaned = re.sub(r"\s{2,}", " ", cleaned).strip(" -_/")
    return cleaned


def evaluate_logo_firewall(
    requested_logo_id: str | None,
    mentioned_entities: list[str] | tuple[str, ...] | set[str],
    fallback_topic_badge: str = "DEMO // TOPIC",
    *,
    strip_tm_r: bool = True,
) -> LogoFirewallDecision:
    """Enforce Mentioned-Only 3P Logo Firewall with brand topic fallback.

    A third-party tool/framework/game logo is permitted ONLY if its normalized
    identifier (or stripped display token) appears in ``mentioned_entities``.
    Otherwise, general episodes fall back cleanly to ``fallback_topic_badge``.
    """
    if isinstance(mentioned_entities, (str, bytes, bytearray)):
        raise TypeError("mentioned_entities must be a sequence/set of strings, not a bare string")
    fallback_label = strip_trademark_markers(fallback_topic_badge) if strip_tm_r else fallback_topic_badge.strip()

    if not requested_logo_id or not requested_logo_id.strip():
        return LogoFirewallDecision(
            requested_logo_id=requested_logo_id,
            normalized_logo_id=None,
            display_label=fallback_label,
            allowed_3p=False,
            used_fallback=True,
            strip_tm_r=strip_tm_r,
            reason="no_3p_logo_requested",
        )

    raw_id = requested_logo_id.strip()
    display = strip_trademark_markers(raw_id) if strip_tm_r else raw_id
    def _norm_token(val: str) -> str:
        return "".join(ch for ch in unicodedata.normalize("NFKC", val).casefold() if ch.isalnum())

    norm_req = _norm_token(display)
    norm_mentioned = {
        _norm_token(strip_trademark_markers(m) if strip_tm_r else m)
        for m in mentioned_entities
        if isinstance(m, str) and m.strip()
    }

    if norm_req and norm_req in norm_mentioned:
        return LogoFirewallDecision(
            requested_logo_id=raw_id,
            normalized_logo_id=norm_req,
            display_label=display,
            allowed_3p=True,
            used_fallback=False,
            strip_tm_r=strip_tm_r,
            reason="explicitly_mentioned_in_episode",
        )

    return LogoFirewallDecision(
        requested_logo_id=raw_id,
        normalized_logo_id=norm_req or None,
        display_label=fallback_label,
        allowed_3p=False,
        used_fallback=True,
        strip_tm_r=strip_tm_r,
        reason="blocked_unmentioned_3p_logo_fallback_to_topic_badge",
    )


# ---------------------------------------------------------------------------
# Pure Top-Band Headroom Extension Planner
# ---------------------------------------------------------------------------

def plan_top_band_headroom_extension(
    crown_y: int,
    *,
    canvas_width: int = 1080,
    min_crown_y: int = 345,
) -> HeadroomExtensionPlan:
    """Compute a seamless top-band sky/ceiling extension plan.

    Preserves 100% crisp full-bleed left/right edges (``canvas_width``) and
    explicitly forbids vertical-flip mirroring that causes upside-down hair
    reflections.
    """
    crown_val = _as_int(crown_y, "crown_y")
    width_val = _as_int(canvas_width, "canvas_width")
    min_crown_val = _as_int(min_crown_y, "min_crown_y")
    if crown_val < 0 or width_val <= 0 or min_crown_val <= 0:
        raise ValueError(f"Invalid headroom arguments: crown_y={crown_val}, canvas_width={width_val}, min_crown_y={min_crown_val}")
    deficit = max(0, min_crown_val - crown_val)
    return HeadroomExtensionPlan(
        required=(deficit > 0),
        canvas_width=width_val,
        original_crown_y=crown_val,
        min_crown_y=min_crown_val,
        extension_px=deficit,
        mode="pure_top_band_seamless_inpaint" if deficit > 0 else "none_needed",
        preserve_full_bleed_edges=True,
        full_bleed_width_px=width_val,
        forbid_vertical_flip_hair_reflection=True,
    )


# ---------------------------------------------------------------------------
# Zero-Dependency TrueType cmap Coverage Checker (Anti-.notdef Tofu Gate)
# ---------------------------------------------------------------------------

def _safe_read_font_bytes(ttf_path: Path, max_bytes: int = MAX_FONT_BYTES) -> bytes:
    """Read a regular non-symlink font file atomically with O_NOFOLLOW and size cap."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    fd = os.open(str(ttf_path), flags)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise ValueError(f"Font path is not a regular file: {ttf_path}")
        if st.st_size > max_bytes:
            raise ValueError(f"Font file exceeds {max_bytes} byte limit: {ttf_path}")
        with os.fdopen(fd, "rb") as fh:
            fd = -1
            data = fh.read(max_bytes + 1)
        if len(data) > max_bytes:
            raise ValueError(f"Font file exceeds {max_bytes} byte limit: {ttf_path}")
        return data
    finally:
        if fd != -1:
            os.close(fd)


def _parse_ttf_cmap_codepoints(ttf_path: Path) -> set[int]:
    """Extract supported Unicode codepoints (excluding .notdef glyph 0) from a TrueType/OpenType cmap table."""
    data = _safe_read_font_bytes(ttf_path)
    if len(data) < 12 or data[:4] not in _VALID_SFNT_MAGICS:
        raise ValueError(f"Invalid or too-small SFNT font file: {ttf_path}")
    num_tables = struct.unpack_from(">H", data, 4)[0]
    cmap_offset = None
    cmap_length = 0
    for i in range(num_tables):
        rec_off = 12 + i * 16
        if rec_off + 16 > len(data):
            break
        tag = data[rec_off : rec_off + 4]
        if tag == b"cmap":
            cmap_offset = struct.unpack_from(">I", data, rec_off + 8)[0]
            cmap_length = struct.unpack_from(">I", data, rec_off + 12)[0]
            break
    if cmap_offset is None or cmap_length < 4 or cmap_offset + cmap_length > len(data):
        return set()

    cmap_end = cmap_offset + cmap_length
    cmap_version, num_subtables = struct.unpack_from(">HH", data, cmap_offset)
    if cmap_version != 0:
        return set()

    codepoints: set[int] = set()
    seen_subtables: set[int] = set()
    budget = MAX_CMAP_ITERATIONS
    rec_budget = MAX_CMAP_RECORDS
    for i in range(num_subtables):
        if budget <= 0 or rec_budget <= 0:
            break
        rec_budget -= 1
        sub_rec = cmap_offset + 4 + i * 8
        if sub_rec + 8 > cmap_end:
            break
        platform_id, encoding_id, rel_off = struct.unpack_from(">HHI", data, sub_rec)
        # Accept Unicode (0) or Windows BMP/Full (3, 1 or 3, 10)
        if not (platform_id == 0 or (platform_id == 3 and encoding_id in (1, 10))):
            continue
        sub_off = cmap_offset + rel_off
        if sub_off in seen_subtables or sub_off + 4 > cmap_end:
            continue
        seen_subtables.add(sub_off)
        fmt = struct.unpack_from(">H", data, sub_off)[0]
        if fmt == 4:
            if sub_off + 14 > cmap_end:
                continue
            sub_len = struct.unpack_from(">H", data, sub_off + 2)[0]
            if sub_len < 14 or sub_off + sub_len > cmap_end:
                continue
            sub_end = sub_off + sub_len
            seg_count_x2 = struct.unpack_from(">H", data, sub_off + 6)[0]
            if seg_count_x2 == 0 or (seg_count_x2 % 2) != 0:
                continue
            seg_count = seg_count_x2 // 2
            end_codes_off = sub_off + 14
            start_codes_off = end_codes_off + seg_count_x2 + 2
            id_delta_off = start_codes_off + seg_count_x2
            id_range_off = id_delta_off + seg_count_x2
            if id_range_off + seg_count_x2 > sub_end:
                continue
            for s in range(seg_count):
                if budget <= 0 or rec_budget <= 0:
                    break
                rec_budget -= 1
                end_code = struct.unpack_from(">H", data, end_codes_off + s * 2)[0]
                start_code = struct.unpack_from(">H", data, start_codes_off + s * 2)[0]
                id_delta = struct.unpack_from(">h", data, id_delta_off + s * 2)[0]
                range_offset_pos = id_range_off + s * 2
                id_range_val = struct.unpack_from(">H", data, range_offset_pos)[0]
                if start_code == 0xFFFF and end_code == 0xFFFF:
                    continue
                if end_code < start_code:
                    continue
                seg_span = min(end_code, 0xFFFF) - start_code + 1
                if seg_span > budget:
                    seg_span = budget
                budget -= seg_span
                for cp in range(start_code, start_code + seg_span):
                    if id_range_val == 0:
                        glyph_id = (cp + id_delta) & 0xFFFF
                    else:
                        glyph_addr = range_offset_pos + id_range_val + (cp - start_code) * 2
                        if glyph_addr + 2 > sub_end:
                            glyph_id = 0
                        else:
                            raw_gid = struct.unpack_from(">H", data, glyph_addr)[0]
                            glyph_id = ((raw_gid + id_delta) & 0xFFFF) if raw_gid != 0 else 0
                    if glyph_id != 0:
                        codepoints.add(cp)
        elif fmt == 12:
            if sub_off + 16 > cmap_end:
                continue
            sub_len = struct.unpack_from(">I", data, sub_off + 4)[0]
            if sub_len < 16 or sub_off + sub_len > cmap_end:
                continue
            sub_end = sub_off + sub_len
            num_groups = struct.unpack_from(">I", data, sub_off + 12)[0]
            groups_off = sub_off + 16
            max_groups = (sub_end - groups_off) // 12
            for g in range(min(num_groups, max_groups)):
                if budget <= 0 or rec_budget <= 0:
                    break
                rec_budget -= 1
                g_off = groups_off + g * 12
                start_cp, end_cp, start_glyph_id = struct.unpack_from(">III", data, g_off)
                if start_cp > 0x10FFFF or end_cp < start_cp:
                    continue
                capped_end = min(end_cp, 0x10FFFF)
                if (capped_end - start_cp) >= 65536:
                    continue
                span = capped_end - start_cp + 1
                if span > budget:
                    span = budget
                budget -= span
                for offset in range(span):
                    if ((start_glyph_id + offset) & 0xFFFFFFFF) != 0:
                        codepoints.add(start_cp + offset)
    return codepoints


def check_font_coverage(
    text: str,
    font_paths: list[Path],
) -> dict[str, Any]:
    """Verify every printable non-whitespace glyph in ``text`` exists in ``font_paths`` (fail-closed on missing fonts)."""
    union_cps: set[int] = set()
    loaded_fonts: list[str] = []
    missing_fonts: list[str] = []

    for fp in font_paths:
        try:
            if fp.is_symlink() or not fp.is_file():
                missing_fonts.append(str(fp))
                continue
            union_cps.update(_parse_ttf_cmap_codepoints(fp))
            loaded_fonts.append(str(fp))
        except (OSError, ValueError, struct.error):
            missing_fonts.append(str(fp))

    missing_chars: list[dict[str, str]] = []
    seen: set[int] = set()
    for ch in text:
        cp = ord(ch)
        if cp in seen or ch.isspace() or unicodedata.category(ch) in ("Cf", "Cc"):
            continue
        seen.add(cp)
        if cp not in union_cps:
            missing_chars.append({"char": ch, "codepoint": f"U+{cp:04X}"})

    return {
        "passed": (len(loaded_fonts) > 0 and len(missing_fonts) == 0 and len(missing_chars) == 0),
        "loaded_fonts": loaded_fonts,
        "missing_fonts": missing_fonts,
        "missing_glyphs": missing_chars,
    }


def resolve_font_paths(
    cfg: dict[str, Any] | None = None,
    repo_root: Path | None = None,
    brand_id: str | None = None,
) -> list[Path]:
    """Resolve primary Arabic/bilingual font and Caliber Display fallback font with root-relative symlink checks."""
    explicit_root = repo_root is not None
    root = (Path(repo_root) if explicit_root else REPO_ROOT).resolve()
    fonts_cfg = (cfg or {}).get("fonts") or {}
    rels = [
        str(fonts_cfg.get("primary") or PRIMARY_FONT_REL).strip(),
        str(fonts_cfg.get("displayFallback") or DISPLAY_FALLBACK_FONT_REL).strip(),
    ]
    allowed_roots = [root] if explicit_root else [*brand_overlay_paths._overlay_roots(), root]
    out: list[Path] = []
    for rel in rels:
        if not _is_safe_relative_path(rel):
            raise ValueError(f"Unsafe font path outside repository/overlay containment: {rel!r}")
        if not explicit_root:
            hit = brand_overlay.resolve_asset(rel, brand_id)
            if hit is not None:
                containing = next(
                    (r for r in allowed_roots if hit.resolve().is_relative_to(r.resolve())),
                    None,
                )
                if hit.is_symlink() or containing is None or _has_symlink_relative_to(containing, hit):
                    raise ValueError(f"Refusing symlinked or uncontained font path: {rel!r}")
                out.append(hit)
                continue
        cand = root / Path(rel)
        if _has_symlink_relative_to(root, cand):
            raise ValueError(f"Refusing symlink font path: {rel!r}")
        resolved = cand.resolve()
        if not resolved.is_relative_to(root):
            raise ValueError(f"Font path escapes repository root: {rel!r}")
        out.append(resolved)
    return out


# ---------------------------------------------------------------------------
# Multi-Aspect Geometry Solvers (9:16 Universal Master & 16:9 Landscape Master)
# ---------------------------------------------------------------------------

def solve_universal_9x16_geometry(
    *,
    brand_bug_w: int = 220,
    brand_bug_h: int = 72,
    topic_logo_w: int = 440,
    topic_logo_h: int = 120,
    hook_pill_w: int = 860,
    crown_y: int = 360,
    cfg: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Solve locked Safe-Grid v5.0 coordinates for 9:16 (1080x1920) master."""
    v = (cfg or {}).get("vertical9x16") or VERTICAL_9X16_DEFAULTS
    width = int(v["width"])
    height = int(v["height"])
    anchors = v["anchors"]

    bug_cfg = anchors["brandCornerBug"]
    bw = min(int(brand_bug_w), int(bug_cfg["maxW"]))
    bh = min(int(brand_bug_h), int(bug_cfg["maxH"]))
    bug_rect = Rect(int(bug_cfg["x"]), int(bug_cfg["y"]), int(bug_cfg["x"]) + bw, int(bug_cfg["y"]) + bh)

    logo_cfg = anchors["topicLogo"]
    lw = min(int(topic_logo_w), int(logo_cfg["maxW"]))
    lh = min(int(topic_logo_h), int(logo_cfg["maxH"]))
    cx = int(logo_cfg["centerX"])
    base_y = int(logo_cfg["baselineBottomY"])
    logo_rect = Rect(cx - lw // 2, base_y - lh, cx + (lw - lw // 2), base_y)

    pill_cfg = anchors["hookPill"]
    pw = min(int(hook_pill_w), int(pill_cfg["maxW"]))
    top_y = int(pill_cfg["topY"])
    bottom_y = int(pill_cfg["bottomY"])
    pill_rect = Rect(width // 2 - pw // 2, top_y, width // 2 + (pw - pw // 2), bottom_y)

    min_crown_y = int(anchors["subjectCrownMinY"])
    headroom = plan_top_band_headroom_extension(crown_y, canvas_width=width, min_crown_y=min_crown_y)

    crop_windows = {
        name: Rect(0, int(rng[0]), width, int(rng[1]))
        for name, rng in v["cropWindowsY"].items()
    }
    exclusions = {
        name: _dict_to_rect(r)
        for name, r in v["exclusions"].items()
    }

    return {
        "aspect": "9:16",
        "width": width,
        "height": height,
        "cropWindows": {k: r.to_dict() for k, r in crop_windows.items()},
        "exclusions": {k: r.to_dict() for k, r in exclusions.items()},
        "rects": {
            "brandCornerBug": bug_rect.to_dict(),
            "topicLogo": logo_rect.to_dict(),
            "hookPill": pill_rect.to_dict(),
        },
        "subjectCrownMinY": min_crown_y,
        "subjectCrownY": int(crown_y),
        "headroomExtension": headroom.to_dict(),
    }


def solve_landscape_16x9_geometry(
    *,
    brand_bug_w: int = 240,
    brand_bug_h: int = 80,
    topic_logo_w: int = 460,
    topic_logo_h: int = 140,
    hook_pill_w: int = 760,
    crown_y: int = 120,
    cfg: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Solve locked Safe-Grid v5.0 coordinates for 16:9 (1920x1080) master."""
    l = (cfg or {}).get("landscape16x9") or LANDSCAPE_16X9_DEFAULTS
    width = int(l["width"])
    height = int(l["height"])
    safe_margin = _dict_to_rect(l["safeMargin"])
    anchors = l["anchors"]

    bug_cfg = anchors["brandCornerBug"]
    bw = min(int(brand_bug_w), int(bug_cfg["maxW"]))
    bh = min(int(brand_bug_h), int(bug_cfg["maxH"]))
    bug_rect = Rect(int(bug_cfg["x"]), int(bug_cfg["y"]), int(bug_cfg["x"]) + bw, int(bug_cfg["y"]) + bh)

    logo_cfg = anchors["topicLogo"]
    lw = min(int(topic_logo_w), int(logo_cfg["maxW"]))
    lh = min(int(topic_logo_h), int(logo_cfg["maxH"]))
    cx = int(logo_cfg["centerX"])
    base_y = int(logo_cfg["baselineBottomY"])
    logo_rect = Rect(cx - lw // 2, base_y - lh, cx + (lw - lw // 2), base_y)

    pill_cfg = anchors["hookPill"]
    pw = min(int(hook_pill_w), int(pill_cfg["maxW"]))
    top_y = int(pill_cfg["topY"])
    bottom_y = int(pill_cfg["bottomY"])
    pill_cx = min(max(cx, safe_margin.x0 + pw // 2), safe_margin.x1 - (pw - pw // 2))
    pill_rect = Rect(pill_cx - pw // 2, top_y, pill_cx + (pw - pw // 2), bottom_y)

    min_crown_y = int(anchors["subjectCrownMinY"])
    headroom = plan_top_band_headroom_extension(crown_y, canvas_width=width, min_crown_y=min_crown_y)

    exclusions = {
        name: _dict_to_rect(r)
        for name, r in l["exclusions"].items()
    }

    return {
        "aspect": "16:9",
        "width": width,
        "height": height,
        "safeMargin": safe_margin.to_dict(),
        "cropWindows": {"mobile_safe_16x9": safe_margin.to_dict()},
        "exclusions": {k: r.to_dict() for k, r in exclusions.items()},
        "rects": {
            "brandCornerBug": bug_rect.to_dict(),
            "topicLogo": logo_rect.to_dict(),
            "hookPill": pill_rect.to_dict(),
        },
        "subjectCrownMinY": min_crown_y,
        "subjectCrownY": int(crown_y),
        "headroomExtension": headroom.to_dict(),
    }


# ---------------------------------------------------------------------------
# Spec Builder & Fail-Closed Safe-Grid Gate Evaluator
# ---------------------------------------------------------------------------

def build_thumbnail_spec(
    *,
    aspect: str = "9:16",
    brand_id: str | None = None,
    presenter_slug: str | None = None,
    episode_pose_prompt: str | None = None,
    episode_pose_id: str | None = None,
    prior_pose_id: str | None = None,
    hook_text: str = "DEMO HOOK // اختبار",
    requested_logo_id: str | None = None,
    mentioned_entities: list[str] | tuple[str, ...] | None = None,
    crown_y: int | None = None,
    brand_bug_w: int | None = None,
    brand_bug_h: int | None = None,
    topic_logo_w: int | None = None,
    topic_logo_h: int | None = None,
    hook_pill_w: int | None = None,
) -> dict[str, Any]:
    """Assemble a complete brand-neutral Safe-Grid v5.0 thumbnail spec."""
    cfg = load_thumbnail_config(brand_id)
    fallback_badge = str(cfg.get("fallbackTopicBadge") or "DEMO // TOPIC")
    strip_tm_r = bool(cfg.get("stripTrademarkSymbols", True))

    if aspect == "9:16":
        geom = solve_universal_9x16_geometry(
            brand_bug_w=brand_bug_w if brand_bug_w is not None else 220,
            brand_bug_h=brand_bug_h if brand_bug_h is not None else 72,
            topic_logo_w=topic_logo_w if topic_logo_w is not None else 440,
            topic_logo_h=topic_logo_h if topic_logo_h is not None else 120,
            hook_pill_w=hook_pill_w if hook_pill_w is not None else 860,
            crown_y=crown_y if crown_y is not None else 360,
            cfg=cfg,
        )
    elif aspect == "16:9":
        geom = solve_landscape_16x9_geometry(
            brand_bug_w=brand_bug_w if brand_bug_w is not None else 240,
            brand_bug_h=brand_bug_h if brand_bug_h is not None else 80,
            topic_logo_w=topic_logo_w if topic_logo_w is not None else 460,
            topic_logo_h=topic_logo_h if topic_logo_h is not None else 140,
            hook_pill_w=hook_pill_w if hook_pill_w is not None else 760,
            crown_y=crown_y if crown_y is not None else 120,
            cfg=cfg,
        )
    else:
        raise ValueError(f"Unsupported aspect ratio {aspect!r}; expected '9:16' or '16:9'")

    logo_decision = evaluate_logo_firewall(
        requested_logo_id=requested_logo_id,
        mentioned_entities=list(mentioned_entities or []),
        fallback_topic_badge=fallback_badge,
        strip_tm_r=strip_tm_r,
    )

    manifest_path, manifest_data = resolve_likeness_manifest(presenter_slug=presenter_slug, brand_id=brand_id)
    fonts = resolve_font_paths(cfg, brand_id=brand_id)
    font_cov = check_font_coverage(f"{hook_text} {logo_decision.display_label}", fonts)

    return {
        "schemaVersion": SCHEMA_VERSION,
        "brandName": cfg["_brand_name"],
        "overlaySource": cfg["_overlay_source"],
        "aspect": aspect,
        "poseLock": str(cfg.get("poseLock", "FORBIDDEN")),
        "geometry": geom,
        "hookText": hook_text,
        "fonts": {
            "primary": str(fonts[0]) if len(fonts) > 0 else PRIMARY_FONT_REL,
            "displayFallback": str(fonts[1]) if len(fonts) > 1 else DISPLAY_FALLBACK_FONT_REL,
            "coverage": font_cov,
        },
        "logoFirewall": logo_decision.to_dict(),
        "likeness": {
            "manifestPath": str(manifest_path) if manifest_path is not None else None,
            "manifest": manifest_data,
            "episodePosePrompt": episode_pose_prompt,
            "episodePoseId": episode_pose_id,
            "priorPoseId": prior_pose_id,
        },
    }


def evaluate_thumbnail_safegrid(spec: dict[str, Any]) -> SafeGridEvaluation:
    """Run all Safe-Grid v5.0 fail-closed checks on a thumbnail specification."""
    if not isinstance(spec, dict):
        return SafeGridEvaluation(
            schema_version=SCHEMA_VERSION,
            aspect="",
            passed=False,
            checks=[GateCheck("spec.type", False, f"spec must be a dict, got {type(spec).__name__}")],
            errors=["spec.type: spec must be a dict"],
        )
    aspect = str(spec.get("aspect") or "")
    geom = spec.get("geometry")
    checks: list[GateCheck] = []
    errors: list[str] = []

    def _add(gate_id: str, passed: bool, detail: str) -> None:
        checks.append(GateCheck(gate_id=gate_id, passed=passed, detail=detail))
        if not passed:
            errors.append(f"{gate_id}: {detail}")

    if not isinstance(geom, dict):
        _add("geom.type", False, "geometry must be an object")
        return SafeGridEvaluation(SCHEMA_VERSION, aspect, False, checks, errors)

    # 1. Dimensions check
    try:
        w = _as_int(geom.get("width"), "width")
        h = _as_int(geom.get("height"), "height")
    except ValueError as exc:
        w, h = 0, 0
        _add("geom.dimensions", False, str(exc))
    else:
        if aspect == "9:16":
            _add("geom.dimensions", (w == 1080 and h == 1920), f"{w}x{h} (expected 1080x1920)")
        elif aspect == "16:9":
            _add("geom.dimensions", (w == 1920 and h == 1080), f"{w}x{h} (expected 1920x1080)")
        else:
            _add("geom.dimensions", False, f"unsupported aspect {aspect!r}")

    canvas_rect = Rect(0, 0, max(w, 0), max(h, 0))

    def _parse_rect_map(raw_obj: Any, map_name: str) -> dict[str, Rect]:
        parsed: dict[str, Rect] = {}
        if not isinstance(raw_obj, dict):
            _add(f"geom.{map_name}.type", False, f"{map_name} must be an object")
            return parsed
        for k, v in raw_obj.items():
            try:
                r = _dict_to_rect(v)
            except (KeyError, ValueError, TypeError) as exc:
                _add(f"geom.{map_name}.{k}.valid", False, f"malformed rect: {exc}")
                continue
            if r.width <= 0 or r.height <= 0:
                _add(f"geom.{map_name}.{k}.positive_area", False, f"degenerate rect {r.to_dict()}")
                continue
            parsed[str(k)] = r
        return parsed

    rects = _parse_rect_map(geom.get("rects"), "rects")
    exclusions = _parse_rect_map(geom.get("exclusions"), "exclusions")
    crop_windows = _parse_rect_map(geom.get("cropWindows"), "cropWindows")

    expected_crops = _CANONICAL_9X16_CROPS if aspect == "9:16" else (_CANONICAL_16X9_CROPS if aspect == "16:9" else frozenset())
    expected_excls = _CANONICAL_9X16_EXCLUSIONS if aspect == "9:16" else (_CANONICAL_16X9_EXCLUSIONS if aspect == "16:9" else frozenset())
    _add(
        "geom.crop_windows_present",
        len(crop_windows) > 0 and expected_crops.issubset(crop_windows.keys()),
        f"crop_windows={sorted(crop_windows.keys())} required={sorted(expected_crops)}",
    )
    _add(
        "geom.exclusions_present",
        len(exclusions) > 0 and expected_excls.issubset(exclusions.keys()),
        f"exclusions={sorted(exclusions.keys())} required={sorted(expected_excls)}",
    )
    for win_name, win_rect in crop_windows.items():
        _add(
            f"geom.cropWindow.{win_name}.in_canvas",
            w > 0 and h > 0 and rect_contains(canvas_rect, win_rect),
            f"{win_name}={win_rect.to_dict()} canvas={canvas_rect.to_dict()}",
        )
    for req_elem in ("brandCornerBug", "topicLogo", "hookPill"):
        r = rects.get(req_elem)
        _add(
            f"geom.rect.{req_elem}.valid",
            r is not None and r.width > 0 and r.height > 0,
            f"rect={r.to_dict() if r is not None else None}",
        )

    # 2. Exclusion collision checks (all elements vs all exclusions)
    for elem_name, elem_rect in rects.items():
        for ex_name, ex_rect in exclusions.items():
            collides = rect_intersects(elem_rect, ex_rect)
            _add(
                f"exclusion.{elem_name}.vs.{ex_name}",
                not collides,
                f"collision={collides} elem={elem_rect.to_dict()} excl={ex_rect.to_dict()}",
            )

    # 3. Crop window containment checks
    if aspect == "9:16":
        bug = rects.get("brandCornerBug")
        ig_3x4 = crop_windows.get("ig_profile_grid_3x4")
        _add(
            "crop.brandCornerBug.in_3x4",
            bug is not None and ig_3x4 is not None and rect_contains(ig_3x4, bug),
            f"bug={bug.to_dict() if bug else None} crop_3x4={ig_3x4.to_dict() if ig_3x4 else None}",
        )
        for elem_name in ("topicLogo", "hookPill"):
            elem_rect = rects.get(elem_name)
            if elem_rect is None:
                _add(f"crop.{elem_name}.present", False, f"missing rect {elem_name}")
                continue
            for win_name, win_rect in crop_windows.items():
                _add(
                    f"crop.{elem_name}.in_{win_name}",
                    rect_contains(win_rect, elem_rect),
                    f"{elem_name}={elem_rect.to_dict()} {win_name}={win_rect.to_dict()}",
                )
    elif aspect == "16:9":
        safe_m = crop_windows.get("mobile_safe_16x9")
        _add("crop.mobile_safe_16x9.present", safe_m is not None, f"safe_margin={safe_m.to_dict() if safe_m else None}")
        if safe_m is not None:
            for elem_name in ("brandCornerBug", "topicLogo", "hookPill"):
                elem_rect = rects.get(elem_name)
                _add(
                    f"crop.{elem_name}.in_mobile_safe_16x9",
                    elem_rect is not None and rect_contains(safe_m, elem_rect),
                    f"{elem_name}={elem_rect.to_dict() if elem_rect else None} safe_margin={safe_m.to_dict()}",
                )

    # Pairwise non-overlap: topicLogo above hookPill, and brandCornerBug clear of both
    bug_r = rects.get("brandCornerBug")
    logo_r = rects.get("topicLogo")
    pill_r = rects.get("hookPill")
    _add(
        "anchor.topicLogo_above_hookPill",
        logo_r is not None and pill_r is not None and logo_r.y1 < pill_r.y0,
        f"logo_bottom={logo_r.y1 if logo_r else None} < pill_top={pill_r.y0 if pill_r else None}",
    )
    if bug_r is not None and logo_r is not None:
        _add(
            "anchor.brandCornerBug_clear_of_topicLogo",
            not rect_intersects(bug_r, logo_r),
            f"bug={bug_r.to_dict()} logo={logo_r.to_dict()}",
        )
    if bug_r is not None and pill_r is not None:
        _add(
            "anchor.brandCornerBug_clear_of_hookPill",
            not rect_intersects(bug_r, pill_r),
            f"bug={bug_r.to_dict()} pill={pill_r.to_dict()}",
        )

    # 4. Subject crown headroom & top-band extension safety
    hr = geom.get("headroomExtension")
    try:
        min_crown_y = _as_int(geom.get("subjectCrownMinY"), "subjectCrownMinY")
        crown_y = _as_int(geom.get("subjectCrownY"), "subjectCrownY")
        if not isinstance(hr, dict):
            raise ValueError("headroomExtension must be an object")
        ext_px = _as_int(hr.get("extension_px"), "extension_px")
        fb_width = _as_int(hr.get("full_bleed_width_px"), "full_bleed_width_px")
    except ValueError as exc:
        _add("headroom.crown_bounds", False, str(exc))
    else:
        expected_ext = max(0, min_crown_y - crown_y)
        effective_crown_y = crown_y + ext_px
        expected_mode = "pure_top_band_seamless_inpaint" if expected_ext > 0 else "none_needed"
        _add(
            "headroom.crown_bounds",
            (0 <= crown_y < h)
            and (ext_px == expected_ext)
            and (effective_crown_y < h)
            and (hr.get("required") is (expected_ext > 0))
            and (hr.get("mode") == expected_mode),
            f"crown_y={crown_y} ext_px={ext_px} expected_ext={expected_ext} mode={hr.get('mode')!r} canvas_h={h}",
        )
        _add(
            "headroom.crown_min_y",
            effective_crown_y >= min_crown_y,
            f"crown_y={crown_y} + ext={ext_px} = {effective_crown_y} >= min={min_crown_y}",
        )
        _add(
            "headroom.full_bleed_no_flip",
            (hr.get("preserve_full_bleed_edges") is True)
            and (hr.get("forbid_vertical_flip_hair_reflection") is True)
            and (fb_width == w),
            f"preserve_full_bleed={hr.get('preserve_full_bleed_edges')} forbid_flip={hr.get('forbid_vertical_flip_hair_reflection')} full_bleed_width_px={fb_width} canvas_w={w}",
        )

    # 5. Trademark stripping on topic logo label (fail-closed default True)
    lf = spec.get("logoFirewall") or {}
    label = str(lf.get("display_label") or "")
    strip_tm = bool(lf.get("strip_tm_r", True))
    has_tm = bool(_TRADEMARK_RE.search(label))
    _add(
        "logo.strip_tm_r",
        (not strip_tm) or (not has_tm),
        f"strip_tm_r={strip_tm} display_label={label!r}",
    )

    # 6. Font coverage (zero .notdef tofu)
    fonts_cov = (spec.get("fonts") or {}).get("coverage") or {}
    _add(
        "typography.zero_notdef_tofu",
        bool(fonts_cov.get("passed", False)),
        f"missing_glyphs={fonts_cov.get('missing_glyphs', [])}",
    )

    # 7. Dynamic-pose policy (pose_lock == FORBIDDEN)
    pose_lock = spec.get("poseLock")
    _add(
        "likeness.spec_pose_lock_forbidden",
        pose_lock == "FORBIDDEN",
        f"poseLock={pose_lock!r} (required: 'FORBIDDEN')",
    )

    # 8. Likeness manifest & per-episode dynamic-pose checks (enforced even in neutral mode)
    likeness = spec.get("likeness") or {}
    manifest = likeness.get("manifest")
    pose_prompt = likeness.get("episodePosePrompt")
    ep_pose_id = likeness.get("episodePoseId")
    prior_pose_id = likeness.get("priorPoseId")
    if manifest is not None and not isinstance(manifest, dict):
        _add("likeness.manifest_type", False, f"manifest must be dict or None, got {type(manifest).__name__}")
    elif isinstance(manifest, dict):
        for chk in validate_likeness_manifest(
            manifest,
            episode_pose_prompt=pose_prompt,
            episode_pose_id=ep_pose_id,
            prior_pose_id=prior_pose_id,
        ):
            _add(chk.gate_id, chk.passed, chk.detail)
    else:
        if pose_prompt is not None:
            ok_p = isinstance(pose_prompt, str) and len(pose_prompt.strip()) >= 12
            _add("likeness.dynamic_pose_prompt", ok_p, f"pose prompt length={len(pose_prompt.strip()) if isinstance(pose_prompt, str) else 0} (min 12 chars)")
        if prior_pose_id is not None:
            ep_clean = ep_pose_id.strip().lower() if isinstance(ep_pose_id, str) else ""
            pr_clean = prior_pose_id.strip().lower() if isinstance(prior_pose_id, str) else ""
            _add(
                "likeness.pose_not_repeated",
                bool(ep_clean) and bool(pr_clean) and ep_clean != pr_clean,
                f"episode_pose_id={ep_pose_id!r} prior_pose_id={prior_pose_id!r}",
            )

    return SafeGridEvaluation(
        schema_version=SCHEMA_VERSION,
        aspect=aspect,
        passed=(len(errors) == 0),
        checks=checks,
        errors=errors,
    )


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="Universal Multi-Platform Safe-Grid (v5.0) & Dynamic-Pose Thumbnail Engine"
    )
    ap.add_argument("--aspect", choices=("9:16", "16:9"), default="9:16", help="Target master aspect ratio")
    ap.add_argument("--brand", type=str, default=None, help="Optional brand id (e.g. automatest, retro)")
    ap.add_argument("--presenter", type=str, default=None, help="Optional presenter slug for likeness manifest lookup")
    ap.add_argument("--pose-prompt", type=str, default=None, help="Per-episode dynamic pose prompt")
    ap.add_argument("--pose-id", type=str, default=None, help="Per-episode unique pose identifier")
    ap.add_argument("--prior-pose-id", type=str, default=None, help="Previous episode pose id to forbid repeats")
    ap.add_argument("--hook-text", type=str, default="DEMO HOOK // اختبار", help="Bilingual hook pill text")
    ap.add_argument("--logo-id", type=str, default=None, help="Requested 3P topic logo id")
    ap.add_argument("--mentioned", type=str, default="", help="Comma-separated mentioned entities for 3P logo firewall")
    ap.add_argument("--crown-y", type=int, default=None, help="Measured subject hair/head crown Y pixel")
    ap.add_argument("--validate-manifest", type=str, default=None, help="Validate a standalone likeness manifest JSON")
    ap.add_argument("--require-no-drive-ids", action="store_true", help="Fail if private Drive ID keys appear in manifest")
    ap.add_argument("--status", action="store_true", help="Print spec + Safe-Grid gate evaluation JSON")
    args = ap.parse_args(argv)

    if args.validate_manifest:
        try:
            mpath = Path(args.validate_manifest)
            data = brand_overlay._safe_read_json_file(mpath)
            if not isinstance(data, dict):
                raise ValueError(f"Likeness manifest must be a JSON object: {mpath}")
            checks = validate_likeness_manifest(
                data,
                episode_pose_prompt=args.pose_prompt,
                episode_pose_id=args.pose_id,
                prior_pose_id=args.prior_pose_id,
                require_no_drive_ids=args.require_no_drive_ids,
            )
        except (OSError, ValueError, RecursionError, KeyError, TypeError, IndexError, AttributeError, json.JSONDecodeError) as exc:
            print(json.dumps({"passed": False, "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
            return 1
        ok = all(c.passed for c in checks)
        print(json.dumps({"passed": ok, "checks": [c.to_dict() for c in checks]}, indent=2, ensure_ascii=False))
        return 0 if ok else 1

    mentioned_list = [m.strip() for m in args.mentioned.split(",") if m.strip()]
    try:
        spec = build_thumbnail_spec(
            aspect=args.aspect,
            brand_id=args.brand,
            presenter_slug=args.presenter,
            episode_pose_prompt=args.pose_prompt,
            episode_pose_id=args.pose_id,
            prior_pose_id=args.prior_pose_id,
            hook_text=args.hook_text,
            requested_logo_id=args.logo_id,
            mentioned_entities=mentioned_list,
            crown_y=args.crown_y,
        )
        evaluation = evaluate_thumbnail_safegrid(spec)
    except (OSError, ValueError, RecursionError, KeyError, TypeError, IndexError, AttributeError, json.JSONDecodeError) as exc:
        print(json.dumps({"passed": False, "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1
    payload = {"spec": spec, "evaluation": evaluation.to_dict()}
    if args.status:
        payload["mode"] = "status"
    print(json.dumps(payload, indent=2, ensure_ascii=False))
    return 0 if evaluation.passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
