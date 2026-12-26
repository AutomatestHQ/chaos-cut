#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Clean-room 20-Archetype Rehook Retention Engine & QA Gate for ChaosCut (`rehook-plan/v1`).

Schedules, renders to Remotion storyboard tracks, and fail-closed validates mid-video
viewer-retention rehooks across `omg-shorts` (9:16), `automatest-shorts` (9:16),
`automatest-training` (16:9), and `automatest-launch` (16:9) without touching L1 skill
budgets (`+0 B`), while enforcing:
  - All 20 clean-room rehook archetypes (`RHK-01`..`RHK-20`) across 5 cognitive families
  - Open-loop payoff resolution before `speech_end_frame` (`EndCard` keep-out)
  - Symmetric `(540.0, 960.0)` 9:16 & `(960.0, 540.0)` 16:9 stage geometry
  - Tracked `face_keepout` (`0 px` overlap) & pixel companion alcove (`[792, 1159, 984, 1366]`)
  - HB1..HB6 hard bans (`HB1_NO_RED_STOPWATCH_CHROME` on `RHK-11`, zero episode numbers,
    zero `U+2014` em-dashes, `<= 5` on-screen badge words, `0 px` active caption word shift)
  - Mentioned-only word-boundary + Arabic clitic third-party logo firewall (`HB_LOGO_UNMENTIONED`)
  - Caliber Design System v2.0 (`caliber-v1`) palette tokens & `O_NOFOLLOW` regular-file I/O
"""
from __future__ import annotations

import argparse
import colorsys
from dataclasses import dataclass
import html
import json
import math
import os
from pathlib import Path
import re
import stat
import sys
from typing import Any, Mapping, Sequence

_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)
import house_standards  # noqa: E402

SCHEMA_VERSION = "rehook-plan/v1"
MAX_FILE_BYTES = 2 * 1024 * 1024

# Caliber Design System v2.0 (`caliber-v1`) approved surface & accent tokens
CALIBER_DARK_CANVAS = "#0F172A"
CALIBER_DARK_CARD = "#162033"
CALIBER_DARK_BORDER = "#526378"
CALIBER_CRIMSON = "#C4162A"
CALIBER_DEEP_NAVY = "#00335C"
CALIBER_ACTIVE_GOLD = "#FFD08A"
CALIBER_LIGHT_CANVAS = "#FFFFFF"
CALIBER_LIGHT_WASH = "#F2F7FC"
CALIBER_LIGHT_ELEVATED = "#F8FAFC"
CALIBER_LIGHT_KEYLINE = "#CBD5E1"
CALIBER_INK = "#181D27"

FORBIDDEN_BRAND_HEXES: frozenset[str] = frozenset({
    "#" + "005596",  # Krypton Sapphire reserved outside Chaos* products
    "#" + "111827",  # Legacy Tailwind gray-900
    "#" + "0B1220",  # Legacy midnight navy
    "#" + "0A6FBF",  # Legacy blue
    "#" + "0060A8",  # Legacy blue
    "#" + "06B6D4",  # Legacy cyan
    "#" + "0891B2",  # Legacy dark cyan
    "#" + "00E5FF",  # Legacy neon cyan
})

SAFE_BOX_9X16 = (64, 180, 936, 1500)
# Canonical symmetric stage bounds from framing.screen_center_1080x1920.stage_x_bounds_px (safe_zones_1080x1920.right=144, cx=540.0).
_STAGE_X_BOUNDS = house_standards.get("framing.screen_center_1080x1920.stage_x_bounds_px")
STAGE_X_9X16 = (int(_STAGE_X_BOUNDS[0]), int(_STAGE_X_BOUNDS[1]))
COMPANION_ALCOVE_9X16 = (792, 1159, 984, 1366)
COMPANION_LEFT_MAX_X_9X16 = 772
SAFE_BOX_16X9_YOUTUBE = (64, 48, 1856, 984)

ALLOWED_COMPANIONS: tuple[str, ...] = (
    "pixel-companion-hd-v1",
    "pixel-companion-chibi-v1",
)
TOMBSTONED_COMPANIONS: frozenset[str] = frozenset({"legacy_companion_v0"})

AR_WORD_CHARS = r"\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF\uFB50-\uFDFF\uFE70-\uFEFC"
ARABIC_LETTER_RE = re.compile(
    r"[\u0621-\u064A\u066E-\u06D3\u0750-\u077F\u08A0-\u08FF\uFB50-\uFDFF\uFE70-\uFEFC]"
)
NON_WORD_SPLIT_RE = re.compile(rf"[^\w{AR_WORD_CHARS}+#]+", re.UNICODE)
AR_CLITIC_PREFIX_RE = re.compile(r"^(?:وال|بال|فال|كال|لل|ال|و|ب|ف|ك|ل)\u0640?(?=[A-Za-z])")
EPISODE_NUM_RE = re.compile(
    r"(?:^|\s)#\d{1,3}(?:\b|$)|\b(?:ep(?:isode)?|part|s\d+e)\s*#?\d{1,3}\b|\bE\d{2,}\b",
    re.IGNORECASE,
)
HEX_COLOR_RE = re.compile(r"(?<![0-9A-Za-z])#([0-9A-Fa-f]{8}|[0-9A-Fa-f]{6}|[0-9A-Fa-f]{3})(?![0-9A-Za-z])")
_RGB_FUNC_RE = re.compile(r"rgba?\(\s*(\d+(?:\.\d+)?%?)(?:\s*,\s*|\s+)(\d+(?:\.\d+)?%?)(?:\s*,\s*|\s+)(\d+(?:\.\d+)?%?)(?:[^)]*)\)", re.I)
_HSL_FUNC_RE = re.compile(r"hsla?\(\s*(\d+(?:\.\d+)?)(?:deg)?(?:\s*,\s*|\s+)(\d+(?:\.\d+)?)%(?:\s*,\s*|\s+)(\d+(?:\.\d+)?)%(?:[^)]*)\)", re.I)
EM_DASH_ENT_RE = re.compile(r"(?:\u2014|&mdash;|&#8212;|&#x2014;)", re.IGNORECASE)
STOPWATCH_TOKEN_RE = re.compile(r"\b(?:red[-_\s]*stopwatch|stopwatch[-_\s]*chrome)\b", re.IGNORECASE)


def _is_exact_int(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool)


def _is_finite_num(val: Any) -> bool:
    return not isinstance(val, bool) and isinstance(val, (int, float)) and math.isfinite(float(val))


def _extract_forbidden_colors(blob: str) -> set[str]:
    found: set[str] = set()
    for m in HEX_COLOR_RE.finditer(blob):
        hx = m.group(1).upper()
        if len(hx) == 3:
            hx = "".join(c * 2 for c in hx)
        elif len(hx) == 8:
            hx = hx[:6]
        found.add(f"#{hx}")
    for m in _RGB_FUNC_RE.finditer(blob):
        chans: list[int] = []
        ok_rgb = True
        for i in (1, 2, 3):
            tok = m.group(i)
            try:
                val = float(tok[:-1]) * 2.55 if tok.endswith("%") else float(tok)
            except (ValueError, OverflowError):
                ok_rgb = False
                break
            if not math.isfinite(val):
                ok_rgb = False
                break
            chans.append(max(0, min(255, int(round(val)))))
        if ok_rgb and len(chans) == 3:
            found.add(f"#{chans[0]:02X}{chans[1]:02X}{chans[2]:02X}")
    for m in _HSL_FUNC_RE.finditer(blob):
        try:
            h_raw, s_raw, l_raw = (float(m.group(i)) for i in (1, 2, 3))
        except (ValueError, OverflowError):
            continue
        if not (math.isfinite(h_raw) and math.isfinite(s_raw) and math.isfinite(l_raw)):
            continue
        hue = (h_raw % 360.0) / 360.0
        sat = max(0.0, min(1.0, s_raw / 100.0))
        lit = max(0.0, min(1.0, l_raw / 100.0))
        r, g, b = colorsys.hls_to_rgb(hue, lit, sat)
        found.add(f"#{int(round(r * 255)):02X}{int(round(g * 255)):02X}{int(round(b * 255)):02X}")
    return found & FORBIDDEN_BRAND_HEXES


@dataclass(frozen=True)
class RehookArchetype:
    id: str
    order: int
    slug: str
    family: str
    display_name: str
    visual_cue: str
    sfx_role: str
    bgm_duck_s: float
    requires_payoff: bool
    max_duration_s: float
    default_badge_en: str
    default_badge_ar: str


REHOOK_CATALOG: tuple[RehookArchetype, ...] = (
    RehookArchetype(
        "RHK-01", 1, "answer_then_reask", "curiosity_loop",
        "Answer a question, then ask a new one",
        "question_pivot_chip", "ui", 0.0, True, 4.0,
        "Solved. Next catch?", "حلينا دي.. طب واللي جاي؟",
    ),
    RehookArchetype(
        "RHK-02", 2, "unexpected_visual_twist", "pattern_interrupt",
        "Show something they didn't expect",
        "angle_cut_reveal", "impact", 0.20, False, 3.5,
        "Watch this twist", "شوف المفاجأة دي",
    ),
    RehookArchetype(
        "RHK-03", 3, "stakes_reason_to_care", "stakes_escalation",
        "Give them a reason to care",
        "stakes_impact_card", "whoosh", 0.0, False, 4.0,
        "Why this matters", "ليه ده يفرق معاك",
    ),
    RehookArchetype(
        "RHK-04", 4, "escalating_step_difficulty", "stakes_escalation",
        "Make each step harder",
        "difficulty_tier_ladder", "ui", 0.0, False, 4.0,
        "Level 2: Harder", "المستوى الأصعب",
    ),
    RehookArchetype(
        "RHK-05", 5, "midpoint_complication", "stakes_escalation",
        "Add a new problem halfway",
        "midpoint_fault_banner", "impact", 0.25, True, 4.0,
        "New blocker halfway", "عقبة جديدة في النص",
    ),
    RehookArchetype(
        "RHK-06", 6, "audience_guess_next", "curiosity_loop",
        "Ask them to guess what's next",
        "prediction_choice_pill", "ui", 0.0, True, 3.5,
        "Guess what happens", "تفتكر إيه اللي هيحصل؟",
    ),
    RehookArchetype(
        "RHK-07", 7, "goal_proximity_meter", "stakes_escalation",
        "Show how close you are to the goal",
        "caliber_progress_rail", "ui", 0.0, False, 3.5,
        "80% to target", "فاضل خطوة واحدة",
    ),
    RehookArchetype(
        "RHK-08", 8, "tease_payoff_ahead", "curiosity_loop",
        "Tease what's coming",
        "foreshadow_pre_cue_pill", "whoosh", 0.0, True, 3.5,
        "Wait for the payoff", "استنى النتيجة في الآخر",
    ),
    RehookArchetype(
        "RHK-09", 9, "bust_common_belief", "pattern_interrupt",
        "Prove a common belief wrong",
        "myth_bust_strikethrough", "impact", 0.25, False, 4.0,
        "Common myth: wrong", "الاعتقاد ده غلط",
    ),
    RehookArchetype(
        "RHK-10", 10, "dual_ending_fork", "convergence_reveal",
        "Give two possible endings",
        "dual_outcome_fork", "whoosh", 0.15, True, 4.5,
        "Two possible endings", "نهايتين محتملتين",
    ),
    RehookArchetype(
        "RHK-11", 11, "tabular_countdown", "convergence_reveal",
        "Add a countdown",
        "tabular_step_countdown", "ui", 0.0, True, 4.5,
        "3 steps left", "عد تنازلي ٣..٢..١",
    ),
    RehookArchetype(
        "RHK-12", 12, "spotlight_missed_detail", "curiosity_loop",
        "Point out what they missed",
        "closing_brackets_reticle", "ui", 0.0, False, 3.5,
        "Notice what hid here", "ركز في التفصيلة دي",
    ),
    RehookArchetype(
        "RHK-13", 13, "five_second_micro_story", "empirical_contrast",
        "Tell a 5-second story",
        "micro_incident_split", "whoosh", 0.0, False, 5.0,
        "5-second real case", "قصة في ٥ ثواني",
    ),
    RehookArchetype(
        "RHK-14", 14, "surprising_result_first", "pattern_interrupt",
        "Show a result that surprises",
        "metric_delta_slam", "impact", 0.20, False, 3.5,
        "Unexpected benchmark", "نتيجة غير متوقعة",
    ),
    RehookArchetype(
        "RHK-15", 15, "live_test_over_lecture", "empirical_contrast",
        "Test it instead of explaining",
        "broll_live_probe_split", "ui", 0.0, False, 4.5,
        "Live test right now", "تعالى نجربها عملي",
    ),
    RehookArchetype(
        "RHK-16", 16, "side_by_side_compare", "empirical_contrast",
        "Compare two things",
        "symmetric_ab_columns", "whoosh", 0.0, False, 4.5,
        "Option A vs Option B", "مقارنة مباشرة",
    ),
    RehookArchetype(
        "RHK-17", 17, "popular_tip_failing", "pattern_interrupt",
        "Show a popular tip failing",
        "failed_tip_evidence_split", "impact", 0.20, False, 4.0,
        "Popular tip fails", "النصيحة المشهورة فشلت",
    ),
    RehookArchetype(
        "RHK-18", 18, "small_wins_first", "empirical_contrast",
        "Show small wins first",
        "quick_win_check_pill", "ui", 0.0, False, 3.5,
        "Quick win unlocked", "أول مكسب سريع",
    ),
    RehookArchetype(
        "RHK-19", 19, "piecewise_reveal", "convergence_reveal",
        "Reveal the answer piece by piece",
        "progressive_slot_unlock", "ui", 0.0, True, 4.5,
        "Piece 1 of 3 locked", "الحل خطوة بخطوة",
    ),
    RehookArchetype(
        "RHK-20", 20, "process_of_elimination", "convergence_reveal",
        "Remove options until one is left",
        "elimination_survivor_grid", "whoosh", 0.15, True, 4.5,
        "1 option survives", "استبعاد لحد آخر اختيار",
    ),
)

CATALOG_BY_ID: dict[str, RehookArchetype] = {a.id: a for a in REHOOK_CATALOG}
CATALOG_BY_SLUG: dict[str, RehookArchetype] = {a.slug: a for a in REHOOK_CATALOG}

MODE_DEFAULT_ROTATIONS: dict[str, tuple[str, ...]] = {
    "omg-shorts": ("RHK-09", "RHK-13", "RHK-12", "RHK-05", "RHK-14", "RHK-10"),
    "retro-shorts": ("RHK-09", "RHK-13", "RHK-12", "RHK-05", "RHK-14", "RHK-10"),
    "automatest-shorts": ("RHK-17", "RHK-15", "RHK-01", "RHK-16", "RHK-19", "RHK-07"),
    "automatest-training": ("RHK-03", "RHK-18", "RHK-04", "RHK-15", "RHK-12", "RHK-07"),
    "automatest-launch": ("RHK-14", "RHK-16", "RHK-01", "RHK-07", "RHK-11", "RHK-15"),
}


def safe_read_regular_json(path: str | Path) -> Any:
    """Read a UTF-8 JSON regular file without following symlinks or blocking on FIFOs."""
    p = Path(path)
    if os.path.islink(str(p)):
        raise ValueError(f"Refusing symlink path: {path}")
    flags = os.O_RDONLY
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    if hasattr(os, "O_NONBLOCK"):
        flags |= os.O_NONBLOCK
    fd = os.open(str(p), flags)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise ValueError(f"Refusing non-regular file: {path}")
        if st.st_size > MAX_FILE_BYTES:
            raise ValueError(f"File exceeds {MAX_FILE_BYTES} B safety cap: {path}")
        chunks: list[bytes] = []
        total = 0
        limit = MAX_FILE_BYTES + 1
        while total < limit:
            buf = os.read(fd, min(65_536, limit - total))
            if not buf:
                break
            chunks.append(buf)
            total += len(buf)
        if total > MAX_FILE_BYTES:
            raise ValueError(f"File exceeds {MAX_FILE_BYTES} B safety cap: {path}")
        return json.loads(b"".join(chunks).decode("utf-8"))
    finally:
        os.close(fd)


def floor_frame(t_sec: float, fps: int) -> int:
    """Quantize seconds to integer frames using ChaosCut's floor rule (never round up)."""
    return math.floor(float(t_sec) * float(fps) + 1e-9)


def has_arabic_letters(text: str) -> bool:
    return bool(ARABIC_LETTER_RE.search(text or ""))


def format_bidi_callout_html(text: str, *, rtl_card: bool = True) -> str:
    """Wrap pure-Latin callout strings inside `<bdi dir="ltr">` when rendered in RTL cards."""
    clean = html.escape(str(text or "").strip(), quote=True)
    if not clean:
        return "<span></span>"
    if rtl_card and not has_arabic_letters(clean):
        return f'<span><bdi dir="ltr">{clean}</bdi></span>'
    return f"<span>{clean}</span>"


def _tokenize_transcript(text: str) -> set[str]:
    low = (text or "").lower().strip()
    tokens: set[str] = set()
    for tok in NON_WORD_SPLIT_RE.split(low):
        if not tok:
            continue
        tokens.add(tok)
        stripped = AR_CLITIC_PREFIX_RE.sub("", tok)
        if stripped != tok and stripped:
            tokens.add(stripped)
    return tokens


def logo_is_mentioned(logo: str, transcript: str) -> bool:
    """Enforce Mentioned-Only word-boundary + Arabic clitic logo firewall."""
    norm = re.sub(r"\s+", " ", (logo or "").strip().lower())
    if not norm:
        return False
    parts = [p for p in NON_WORD_SPLIT_RE.split(norm) if p]
    if not parts:
        return False
    tokens = _tokenize_transcript(transcript)
    if len(parts) == 1:
        return parts[0] in tokens
    sep = rf"[^\w{AR_WORD_CHARS}+#]+"
    clitic = r"(?:وال|بال|فال|كال|لل|ال|و|ب|ف|ك|ل)\u0640?"
    pat = (
        rf"(?<![\w{AR_WORD_CHARS}+#])(?:{clitic})?"
        + sep.join(re.escape(p) for p in parts)
        + rf"(?![\w{AR_WORD_CHARS}+#])"
    )
    return bool(re.search(pat, (transcript or "").lower(), re.UNICODE))


def boxes_overlap_strict(a: Sequence[float], b: Sequence[float]) -> bool:
    return not (a[2] <= b[0] or a[0] >= b[2] or a[3] <= b[1] or a[1] >= b[3])


def get_rehook_catalog() -> list[dict[str, Any]]:
    return [
        {
            "id": a.id,
            "order": a.order,
            "slug": a.slug,
            "family": a.family,
            "displayName": a.display_name,
            "visualCue": a.visual_cue,
            "sfxRole": a.sfx_role,
            "bgmDuckSec": a.bgm_duck_s,
            "requiresPayoff": a.requires_payoff,
            "maxDurationSec": a.max_duration_s,
            "defaultBadgeEn": a.default_badge_en,
            "defaultBadgeAr": a.default_badge_ar,
        }
        for a in REHOOK_CATALOG
    ]


def _resolve_archetype(key: str) -> RehookArchetype:
    norm = str(key or "").strip()
    upper = norm.upper()
    if upper in CATALOG_BY_ID:
        return CATALOG_BY_ID[upper]
    low = norm.lower().replace("-", "_")
    if low in CATALOG_BY_SLUG:
        return CATALOG_BY_SLUG[low]
    raise ValueError(f"Unknown rehook archetype: {key!r}")


def _mode_defaults(mode: str, fps: int | None) -> tuple[str, int, float, float]:
    m = str(mode or "automatest-shorts").strip().lower()
    if fps is not None and (not _is_exact_int(fps) or fps <= 0):
        raise ValueError(f"fps must be a positive integer, got {fps!r}")
    if m in ("automatest-training", "training"):
        return ("16:9", 30 if fps is None else fps, 28.0, 45.0)
    if m in ("automatest-launch", "launch"):
        return ("16:9", 60 if fps is None else fps, 7.5, 10.0)
    return ("9:16", 30 if fps is None else fps, 7.0, 9.5)


def _compute_overlay_box(
    aspect: str,
    visual_cue: str,
    companion_active: bool,
) -> list[int]:
    if aspect == "16:9":
        # Symmetric on cx = 960.0 inside YouTube-safe 1920x1080 (bottom <= 984, clearing 96px bar)
        return [560, 108, 1360, 204]
    if visual_cue in ("symmetric_ab_columns", "elimination_survivor_grid", "caliber_progress_rail"):
        # Full-width symmetric around cx = 540.0 inside safe_zones_1080x1920 right=144 (144..936) above alcove y=1159
        return [STAGE_X_9X16[0], 980, STAGE_X_9X16[1], 1120]
    if companion_active:
        # Docked left of companion alcove [792, 1159, 984, 1366] (x1 <= 772) and above captions (y >= 1397)
        return [108, 1168, 768, 1264]
    # Symmetric around cx = 540.0 when companion alcove is inactive on that beat
    return [180, 1168, 900, 1264]


def plan_episode_rehooks(
    *,
    mode: str = "automatest-shorts",
    speech_duration_s: float,
    cold_open_end_s: float = 3.2,
    fps: int | None = None,
    language: str = "en",
    archetypes: Sequence[str] | None = None,
    spoken_transcript: str = "",
    requested_logos: Sequence[str] = (),
    companion_package: str | None = "pixel-companion-hd-v1",
    theme_mode: str = "dark",
) -> dict[str, Any]:
    """Deterministically schedule mid-video rehooks across an episode's retention valleys."""
    aspect, eff_fps, target_cadence_s, max_gap_s = _mode_defaults(mode, fps)
    if (
        (fps is not None and not _is_exact_int(fps))
        or eff_fps <= 0
        or not _is_finite_num(speech_duration_s)
        or not _is_finite_num(cold_open_end_s)
        or float(cold_open_end_s) < 0.0
    ):
        raise ValueError("speech_duration_s, cold_open_end_s (>= 0), and integer fps must be finite and positive")
    effective_cold_s = 0.0 if mode.strip().lower() in ("automatest-training", "training") else float(cold_open_end_s)
    if speech_duration_s <= effective_cold_s + 4.5:
        raise ValueError(
            f"speech_duration_s ({speech_duration_s}) too short for mid-video rehooks after cold_open ({effective_cold_s})"
        )

    speech_end_f = floor_frame(speech_duration_s, eff_fps)
    cold_end_f = floor_frame(effective_cold_s, eff_fps)
    usable_start_s = effective_cold_s + min(target_cadence_s, max(3.5, (speech_duration_s - effective_cold_s) * 0.22))
    usable_end_s = speech_duration_s - 3.0

    anchors_s: list[float] = []
    cur_s = usable_start_s
    while cur_s <= usable_end_s + 1e-9:
        anchors_s.append(round(cur_s, 4))
        cur_s += target_cadence_s
    if not anchors_s:
        anchors_s.append(round((effective_cold_s + speech_duration_s) * 0.5, 4))
    # Guarantee trailing gap to speech_duration_s never exceeds max_gap_s
    while (speech_duration_s - anchors_s[-1]) > max_gap_s and (anchors_s[-1] + target_cadence_s * 0.75) < (speech_duration_s - 2.6):
        anchors_s.append(round(anchors_s[-1] + target_cadence_s * 0.75, 4))

    if archetypes:
        chosen_pool = [_resolve_archetype(k) for k in archetypes]
    else:
        rot_ids = MODE_DEFAULT_ROTATIONS.get(mode.strip().lower(), MODE_DEFAULT_ROTATIONS["automatest-shorts"])
        chosen_pool = [CATALOG_BY_ID[rid] for rid in rot_ids]

    selected: list[RehookArchetype] = []
    for idx in range(len(anchors_s)):
        cand = chosen_pool[idx % len(chosen_pool)]
        if selected and (cand.id == selected[-1].id or cand.family == selected[-1].family):
            for alt in REHOOK_CATALOG:
                if alt.id != selected[-1].id and alt.family != selected[-1].family:
                    if len(anchors_s) >= 2 and idx == len(anchors_s) // 2 and alt.id == "RHK-05":
                        cand = alt
                        break
                    if alt not in selected:
                        cand = alt
                        break
        selected.append(cand)

    is_dark = str(theme_mode or "dark").strip().lower() != "light"
    bg_hex = CALIBER_DARK_CARD if is_dark else CALIBER_LIGHT_CANVAS
    fg_hex = CALIBER_LIGHT_CANVAS if is_dark else CALIBER_INK
    accent_hex = CALIBER_ACTIVE_GOLD if is_dark else CALIBER_DEEP_NAVY
    border_hex = CALIBER_DARK_BORDER if is_dark else CALIBER_LIGHT_KEYLINE

    comp_norm = str(companion_package or "").strip().lower() if aspect == "9:16" else ""
    companion_active = bool(comp_norm) and aspect == "9:16"
    rtl_card = str(language or "en").strip().lower().startswith("ar")
    logos_clean = [str(x).strip() for x in requested_logos if str(x).strip()]

    events: list[dict[str, Any]] = []
    for idx, (t_s, arch) in enumerate(zip(anchors_s, selected)):
        start_f = max(cold_end_f + 1, floor_frame(t_s, eff_fps))
        next_limit_f = (
            floor_frame(anchors_s[idx + 1] - 0.35, eff_fps)
            if idx + 1 < len(anchors_s)
            else speech_end_f - floor_frame(0.5, eff_fps)
        )
        target_dur_s = min(arch.max_duration_s, 2.8 if aspect == "9:16" else 3.4)
        min_dwell_f = floor_frame(2.5, eff_fps)
        raw_end_f = start_f + max(min_dwell_f, floor_frame(target_dur_s, eff_fps))
        end_f = min(raw_end_f, max(start_f + floor_frame(1.5, eff_fps), next_limit_f))
        end_f = min(end_f, speech_end_f - 1)

        badge_text = arch.default_badge_ar if rtl_card else arch.default_badge_en
        words = [w for w in badge_text.split() if w]
        if len(words) > 5:
            badge_text = " ".join(words[:5])

        payoff_f: int | None = None
        if arch.requires_payoff:
            if idx + 1 < len(anchors_s):
                payoff_f = min(speech_end_f - 2, max(end_f + 1, floor_frame(anchors_s[idx + 1] - 0.2, eff_fps)))
            else:
                payoff_f = max(end_f + 1, speech_end_f - floor_frame(0.4, eff_fps))

        box = _compute_overlay_box(aspect, arch.visual_cue, companion_active)
        lead_f = max(1, round(0.18 * eff_fps))
        ev: dict[str, Any] = {
            "index": idx + 1,
            "archetypeId": arch.id,
            "slug": arch.slug,
            "family": arch.family,
            "displayName": arch.display_name,
            "visualCue": arch.visual_cue,
            "startFrame": start_f,
            "endFrame": end_f,
            "durationFrames": end_f - start_f,
            "startSec": round(start_f / float(eff_fps), 4),
            "endSec": round(end_f / float(eff_fps), 4),
            "preCueFrame": max(cold_end_f, start_f - lead_f),
            "sfxFrame": start_f + 1,
            "sfxRole": arch.sfx_role,
            "sfxSampleId": f"sfx_{arch.sfx_role}_{(idx % 3) + 1:02d}",
            "bgmDuckSec": arch.bgm_duck_s,
            "requiresPayoff": arch.requires_payoff,
            "payoffFrame": payoff_f,
            "badgeText": badge_text,
            "badgeHtml": format_bidi_callout_html(badge_text, rtl_card=rtl_card),
            "activeWordShiftPx": 0,
            "redStopwatchChrome": False,
            "tabularNumerals": arch.id in ("RHK-07", "RHK-11", "RHK-14", "RHK-19"),
            "box": box,
            "tokens": {
                "bgHex": bg_hex,
                "fgHex": fg_hex,
                "accentHex": accent_hex,
                "borderHex": border_hex,
            },
            "requestedLogos": logos_clean if idx == 0 else [],
        }
        events.append(ev)

    return {
        "schema": SCHEMA_VERSION,
        "mode": mode.strip().lower(),
        "aspect": aspect,
        "fps": eff_fps,
        "language": language,
        "themeMode": "dark" if is_dark else "light",
        "coldOpenEndSec": effective_cold_s,
        "coldOpenEndFrame": cold_end_f,
        "speechDurationSec": float(speech_duration_s),
        "speechEndFrame": speech_end_f,
        "maxRehookGapSec": max_gap_s,
        "companionPackage": comp_norm or None,
        "companionAlcoveBox": list(COMPANION_ALCOVE_9X16) if aspect == "9:16" else None,
        "spokenTranscript": spoken_transcript,
        "pixelDissolveFrames": [],
        "faceKeepoutBoxes": [],
        "rehooks": events,
    }


def validate_rehook_plan(plan: Mapping[str, Any]) -> dict[str, Any]:
    """Fail-closed shift-left & shift-right validator for `rehook-plan/v1` specs."""
    violations: list[dict[str, str]] = []

    def _fail(code: str, detail: str) -> None:
        violations.append({"code": code, "detail": detail})

    if not isinstance(plan, Mapping) or plan.get("schema") != SCHEMA_VERSION:
        return {
            "ok": False,
            "rehookCount": 0,
            "distinctFamilies": 0,
            "maxObservedGapSec": None,
            "violations": [{"code": "RHK_SCHEMA_INVALID", "detail": f"Expected schema {SCHEMA_VERSION!r}"}],
        }

    raw_fps = plan.get("fps", 30)
    if not _is_exact_int(raw_fps) or raw_fps <= 0:
        return {
            "ok": False,
            "rehookCount": 0,
            "distinctFamilies": 0,
            "maxObservedGapSec": None,
            "violations": [{"code": "RHK_SCHEMA_INVALID", "detail": f"Invalid fps: {raw_fps!r}"}],
        }
    fps = raw_fps
    aspect = str(plan.get("aspect") or "9:16").strip()
    if aspect not in ("9:16", "16:9"):
        _fail("RHK_SCHEMA_INVALID", f"Invalid aspect: {aspect!r} (expected '9:16' or '16:9')")
    mode = str(plan.get("mode") or "automatest-shorts").strip().lower()
    rtl_card = str(plan.get("language") or "en").strip().lower().startswith("ar")
    _, _, _, default_max_gap = _mode_defaults(mode, fps)
    raw_gap = plan.get("maxRehookGapSec")
    if raw_gap is None:
        max_gap_s = default_max_gap
    elif not _is_finite_num(raw_gap) or float(raw_gap) <= 0.0:
        _fail("RHK_SCHEMA_INVALID", f"Invalid maxRehookGapSec: {raw_gap!r}")
        max_gap_s = default_max_gap
    else:
        max_gap_s = float(raw_gap)

    raw_cold = plan.get("coldOpenEndFrame", 0)
    raw_speech = plan.get("speechEndFrame", 0)
    if not _is_exact_int(raw_cold) or not _is_exact_int(raw_speech) or raw_cold < 0 or raw_speech <= raw_cold:
        _fail("RHK_SCHEMA_INVALID", f"Invalid coldOpenEndFrame/speechEndFrame: {raw_cold!r}/{raw_speech!r}")
        cold_end_f, speech_end_f = 0, 0
    else:
        cold_end_f, speech_end_f = raw_cold, raw_speech

    comp_pkg = plan.get("companionPackage")
    if comp_pkg is not None:
        cn = str(comp_pkg).strip().lower()
        if cn in TOMBSTONED_COMPANIONS or (cn and cn not in ALLOWED_COMPANIONS):
            _fail("HB4_NO_EPISODE_NUMBERING_OR_LEGACY_V0", f"Disallowed companionPackage: {comp_pkg!r}")

    transcript = str(plan.get("spokenTranscript") or "")
    dissolve_ranges: list[tuple[int, int]] = []
    raw_dissolves = plan.get("pixelDissolveFrames")
    if raw_dissolves is not None and (not isinstance(raw_dissolves, Sequence) or isinstance(raw_dissolves, (str, bytes))):
        _fail("RHK_SCHEMA_INVALID", "pixelDissolveFrames must be a list of [start, end] frame pairs")
    else:
        for dr in raw_dissolves or []:
            if not (isinstance(dr, Sequence) and not isinstance(dr, (str, bytes)) and len(dr) == 2 and _is_exact_int(dr[0]) and _is_exact_int(dr[1]) and dr[0] <= dr[1]):
                _fail("RHK_SCHEMA_INVALID", f"Malformed pixelDissolveFrames entry: {dr!r}")
            else:
                dissolve_ranges.append((dr[0], dr[1]))

    face_boxes: list[list[float]] = []
    raw_faces = plan.get("faceKeepoutBoxes")
    if raw_faces is not None and (not isinstance(raw_faces, Sequence) or isinstance(raw_faces, (str, bytes))):
        _fail("RHK_SCHEMA_INVALID", "faceKeepoutBoxes must be a list of [x0, y0, x1, y1] boxes")
    else:
        for fb in raw_faces or []:
            if not (isinstance(fb, Sequence) and not isinstance(fb, (str, bytes)) and len(fb) == 4 and all(_is_finite_num(v) for v in fb) and float(fb[2]) > float(fb[0]) and float(fb[3]) > float(fb[1])):
                _fail("RHK_SCHEMA_INVALID", f"Malformed faceKeepoutBoxes entry: {fb!r}")
            else:
                face_boxes.append([float(v) for v in fb])

    raw_text_blob = json.dumps(plan, ensure_ascii=False)
    for hx in sorted(_extract_forbidden_colors(raw_text_blob)):
        _fail("RHK_CALIBER_BRAND_HEX_FORBIDDEN", f"Forbidden non-Caliber hex token found: {hx}")

    rehooks = plan.get("rehooks")
    if not isinstance(rehooks, list) or not rehooks:
        _fail("RHK_EMPTY_PLAN", "Plan must include at least one mid-video rehook")
        return {
            "ok": False,
            "rehookCount": 0,
            "distinctFamilies": 0,
            "maxObservedGapSec": None,
            "violations": violations,
        }

    families_seen: set[str] = set()
    prev_start_f = cold_end_f
    prev_end_f = cold_end_f
    prev_id = ""
    prev_family = ""
    max_obs_gap_s = 0.0
    sfx_frames: list[int] = []
    sample_last_sec: dict[str, float] = {}

    for idx, item in enumerate(rehooks):
        if not isinstance(item, Mapping):
            _fail("RHK_SCHEMA_INVALID", f"rehooks[{idx}] is not an object")
            continue

        aid = str(item.get("archetypeId") or "").strip().upper()
        arch = CATALOG_BY_ID.get(aid)
        if arch is None:
            _fail("RHK_UNKNOWN_ARCHETYPE", f"rehooks[{idx}] unknown archetypeId: {aid!r}")
            continue

        if item.get("family") is not None and str(item.get("family")) != arch.family:
            _fail("RHK_FAMILY_MISMATCH", f"{aid} family {item.get('family')!r} != catalog {arch.family!r}")
        fam = arch.family
        families_seen.add(fam)

        raw_sf = item.get("startFrame")
        raw_ef = item.get("endFrame")
        if not _is_exact_int(raw_sf) or not _is_exact_int(raw_ef):
            _fail("RHK_BEAT_TIMING_INVALID", f"{aid} startFrame/endFrame must be integers")
            continue
        start_f, end_f = raw_sf, raw_ef
        if start_f < cold_end_f:
            _fail("RHK_COLD_OPEN_COLLISION", f"{aid} startFrame {start_f} overlaps cold open (< {cold_end_f})")
        if end_f <= start_f:
            _fail("RHK_BEAT_TIMING_INVALID", f"{aid} invalid frame span [{start_f}, {end_f}]")
        if end_f >= speech_end_f:
            _fail("RHK_END_CARD_COLLISION", f"{aid} endFrame {end_f} encroaches on EndCard (>= {speech_end_f})")
        if start_f < prev_start_f:
            _fail("RHK_BEAT_TIMING_INVALID", f"{aid} out-of-order startFrame {start_f} < {prev_start_f}")
        elif idx > 0 and start_f < prev_end_f:
            _fail("RHK_OVERLAPPING_REHOOK", f"{aid} startFrame {start_f} overlaps previous endFrame {prev_end_f}")

        gap_s = (start_f - prev_start_f) / float(fps)
        max_obs_gap_s = max(max_obs_gap_s, gap_s)
        if gap_s > max_gap_s + 1e-6:
            _fail("RHK_RETENTION_GAP_EXCEEDED", f"Gap before {aid} is {gap_s:.2f}s (> {max_gap_s:.2f}s)")

        if prev_id and aid == prev_id:
            _fail("RHK_CONSECUTIVE_ARCHETYPE_REPEAT", f"Adjacent rehooks repeat {aid}")
        if prev_family and fam == prev_family:
            _fail("RHK_CONSECUTIVE_FAMILY_REPEAT", f"Adjacent rehooks repeat family {fam!r}")

        dur_s = (end_f - start_f) / float(fps)
        if dur_s > arch.max_duration_s + 1e-6:
            code = "RHK_FIVE_SECOND_STORY_OVERFLOW" if aid == "RHK-13" else "RHK_DURATION_CAP_EXCEEDED"
            _fail(code, f"{aid} duration {dur_s:.2f}s exceeds {arch.max_duration_s:.1f}s cap")

        if bool(item.get("redStopwatchChrome")) or STOPWATCH_TOKEN_RE.search(str(item.get("visualCue") or "")):
            _fail("HB1_NO_RED_STOPWATCH_CHROME", f"{aid} uses banned red stopwatch chrome")
        if aid == "RHK-11" and not bool(item.get("tabularNumerals", False)):
            _fail("RHK_COUNTDOWN_NON_TABULAR", "RHK-11 countdown requires tabularNumerals=True")

        badge = str(item.get("badgeText") or "").strip()
        badge_html = item.get("badgeHtml")
        expected_html = format_bidi_callout_html(badge, rtl_card=rtl_card)
        if EM_DASH_ENT_RE.search(badge) or (badge_html is not None and EM_DASH_ENT_RE.search(str(badge_html))):
            _fail("HB5_NO_U2014_EM_DASH", f"{aid} contains forbidden U+2014 em-dash or HTML entity")
        if badge_html is not None and str(badge_html) != expected_html:
            _fail("RHK_BADGE_HTML_MISMATCH", f"{aid} badgeHtml does not match sanitized badgeText output")
        if EPISODE_NUM_RE.search(badge):
            _fail("HB4_NO_EPISODE_NUMBERING_OR_LEGACY_V0", f"{aid} badge stamps episode numbering: {badge!r}")
        if len([w for w in badge.split() if w]) > 5:
            _fail("HB3_ONSCREEN_WORDS_OR_CAPTION_SHIFT", f"{aid} badge exceeds 5 on-screen words: {badge!r}")
        raw_shift = item.get("activeWordShiftPx", 0)
        if not _is_exact_int(raw_shift) or raw_shift != 0:
            _fail("HB3_ONSCREEN_WORDS_OR_CAPTION_SHIFT", f"{aid} activeWordShiftPx must be integer 0")

        if arch.requires_payoff:
            pf = item.get("payoffFrame")
            if not _is_exact_int(pf) or not (start_f < pf <= speech_end_f):
                _fail("RHK_UNRESOLVED_OPEN_LOOP", f"{aid} open loop missing valid payoffFrame <= {speech_end_f}")
            else:
                for d0, d1 in dissolve_ranges:
                    if not (d1 < pf - 10 or d0 > pf + 15):
                        _fail("RHK_DISSOLVE_OVER_PAYOFF", f"{aid} pixel dissolve [{d0}, {d1}] masks payoffFrame {pf}")

        raw_logos = item.get("requestedLogos")
        if raw_logos is not None and (not isinstance(raw_logos, Sequence) or isinstance(raw_logos, (str, bytes))):
            _fail("HB_LOGO_UNMENTIONED", f"{aid} requestedLogos must be a sequence of strings")
        else:
            for logo in raw_logos or []:
                if not logo_is_mentioned(str(logo), transcript):
                    _fail("HB_LOGO_UNMENTIONED", f"{aid} displays unmentioned third-party logo: {logo!r}")

        box = item.get("box")
        if not isinstance(box, Sequence) or isinstance(box, (str, bytes)) or len(box) != 4 or not all(_is_finite_num(v) for v in box):
            _fail("RHK_ALCOVE_OR_SAFEZONE_VIOLATION", f"{aid} missing finite 4-coord overlay box")
        else:
            bx = [float(v) for v in box]
            if aspect == "9:16":
                sx0, sy0, sx1, sy1 = SAFE_BOX_9X16
                # Full-width symmetric stages span STAGE_X_9X16 (144..936), symmetric on 540.0 within right=144 safe bound
                full_stage_cues = {"symmetric_ab_columns", "elimination_survivor_grid", "caliber_progress_rail"}
                min_x = STAGE_X_9X16[0] if item.get("visualCue") in full_stage_cues else sx0
                max_x = STAGE_X_9X16[1] if item.get("visualCue") in full_stage_cues else sx1
                if not (min_x <= bx[0] < bx[2] <= max_x and sy0 <= bx[1] < bx[3] <= sy1):
                    _fail("RHK_ALCOVE_OR_SAFEZONE_VIOLATION", f"{aid} box {bx} exits 9:16 safe bounds")
                if item.get("visualCue") in full_stage_cues:
                    cx = (bx[0] + bx[2]) * 0.5
                    if abs(cx - 540.0) > 1.0:
                        _fail("RHK_ASYMMETRIC_STAGE_CENTER", f"{aid} full-stage cx={cx:.2f} != 540.0 +- 1.0")
                if comp_pkg and (
                    boxes_overlap_strict(bx, COMPANION_ALCOVE_9X16)
                    or (bx[1] < COMPANION_ALCOVE_9X16[3] and bx[3] > COMPANION_ALCOVE_9X16[1] and bx[2] > COMPANION_LEFT_MAX_X_9X16)
                ):
                    _fail("RHK_ALCOVE_OR_SAFEZONE_VIOLATION", f"{aid} box {bx} overlaps pixel companion alcove or 20px gutter")
            else:
                ux0, uy0, ux1, uy1 = SAFE_BOX_16X9_YOUTUBE
                if not (ux0 <= bx[0] < bx[2] <= ux1 and uy0 <= bx[1] < bx[3] <= uy1):
                    _fail("RHK_ALCOVE_OR_SAFEZONE_VIOLATION", f"{aid} box {bx} exits 16:9 YouTube-safe bounds")

            for fb in face_boxes:
                if boxes_overlap_strict(bx, fb):
                    _fail("RHK_FACE_KEEPOUT_OVERLAP", f"{aid} box {bx} overlaps tracked face_keepout {fb}")

        raw_sfx_f = item.get("sfxFrame")
        if not _is_exact_int(raw_sfx_f) or raw_sfx_f != start_f + 1:
            _fail("RHK_SFX_BUDGET_OR_TRANSIENT_DRIFT", f"{aid} sfxFrame {raw_sfx_f!r} != startFrame + 1 ({start_f + 1})")
        else:
            sfx_frames.append(raw_sfx_f)
            sample_id = str(item.get("sfxSampleId") or arch.sfx_role)
            t_sfx = raw_sfx_f / float(fps)
            if sample_id in sample_last_sec and (t_sfx - sample_last_sec[sample_id]) < 1.5 - 1e-6:
                _fail("RHK_SFX_BUDGET_OR_TRANSIENT_DRIFT", f"{aid} reuses SFX {sample_id!r} within < 1.5s")
            sample_last_sec[sample_id] = t_sfx

        prev_start_f = start_f
        prev_end_f = max(prev_end_f, end_f)
        prev_id = aid
        prev_family = fam

    tail_gap_s = (speech_end_f - prev_start_f) / float(fps)
    max_obs_gap_s = max(max_obs_gap_s, tail_gap_s)
    if tail_gap_s > max_gap_s + 1e-6:
        _fail("RHK_RETENTION_GAP_EXCEEDED", f"Trailing speech gap {tail_gap_s:.2f}s exceeds {max_gap_s:.2f}s")

    if len(rehooks) >= 3 and len(families_seen) < 2:
        _fail("RHK_LOW_FAMILY_DIVERSITY", "Plans with >= 3 rehooks must span at least 2 cognitive families")

    # Enforce house sfx_mix density caps (<= 18 hits/min, <= 5 hits per 10s rolling window)
    speech_dur_min = max(1e-6, (speech_end_f / float(fps)) / 60.0)
    if len(sfx_frames) > 1 and (len(sfx_frames) / speech_dur_min) > 18.0 + 1e-6:
        _fail("RHK_SFX_BUDGET_OR_TRANSIENT_DRIFT", f"Rehook SFX rate exceeds 18 hits/min ({len(sfx_frames)} hits)")
    window_frames = floor_frame(10.0, fps)
    for i, sf in enumerate(sfx_frames):
        in_win = sum(1 for other in sfx_frames[i:] if other - sf <= window_frames)
        if in_win > 5:
            _fail("RHK_SFX_BUDGET_OR_TRANSIENT_DRIFT", f"{in_win} rehook SFX hits inside 10s window (> 5)")
            break

    return {
        "ok": len(violations) == 0,
        "rehookCount": len(rehooks),
        "distinctFamilies": len(families_seen),
        "maxObservedGapSec": round(max_obs_gap_s, 3),
        "violations": violations,
    }


def export_remotion_rehook_tracks(plan: Mapping[str, Any]) -> dict[str, Any]:
    """Export a validated `rehook-plan/v1` dict into Remotion `storyboard.json` overlay/audio tracks."""
    verdict = validate_rehook_plan(plan)
    if not verdict["ok"]:
        raise ValueError(f"Refusing Remotion export on invalid rehook plan: {verdict['violations']}")

    fps = int(plan["fps"])
    overlays: list[dict[str, Any]] = []
    sfx_events: list[dict[str, Any]] = []
    duck_windows: list[dict[str, Any]] = []

    for ev in plan["rehooks"]:
        badge_text = ev.get("badgeText", "")
        rtl_card = str(plan.get("language") or "en").strip().lower().startswith("ar")
        overlays.append({
            "kind": "rehook_callout",
            "archetypeId": ev["archetypeId"],
            "visualCue": ev.get("visualCue", ""),
            "fromFrame": ev["startFrame"],
            "toFrame": ev["endFrame"],
            "preCueFrame": ev.get("preCueFrame", ev["startFrame"]),
            "payoffFrame": ev.get("payoffFrame"),
            "badgeText": badge_text,
            "badgeHtml": ev.get("badgeHtml") or format_bidi_callout_html(badge_text, rtl_card=rtl_card),
            "tabularNumerals": bool(ev.get("tabularNumerals", False)),
            "box": ev["box"],
            "tokens": ev.get("tokens") or {},
            "motion": {
                "driver": "useCurrentFrame",
                "springDampingRatio": 0.78,
                "exitToEntranceRatio": 0.55,
                "noSpringOn": ["opacity", "colour"],
                "cssTransitionsAllowed": False,
            },
        })
        arch_meta = CATALOG_BY_ID.get(str(ev["archetypeId"]).upper())
        sfx_role = ev.get("sfxRole") or (arch_meta.sfx_role if arch_meta else "ui")
        sfx_events.append({
            "frame": ev["sfxFrame"],
            "role": sfx_role,
            "sampleId": ev.get("sfxSampleId") or sfx_role,
        })
        duck_s = float(ev.get("bgmDuckSec") or 0.0)
        if duck_s > 0.0:
            duck_f = max(1, floor_frame(duck_s, fps))
            duck_windows.append({
                "fromFrame": ev["startFrame"],
                "toFrame": min(int(plan["speechEndFrame"]), ev["startFrame"] + duck_f),
                "reason": ev["archetypeId"],
            })

    return {
        "schema": "remotion-rehook-tracks/v1",
        "fps": fps,
        "aspect": plan["aspect"],
        "rehookOverlays": overlays,
        "sfxEvents": sfx_events,
        "bgmDuckWindows": duck_windows,
    }


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="ChaosCut 20-Archetype Rehook Retention Engine & QA Gate.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("list-catalog", help="Print all 20 clean-room rehook archetypes as JSON.")

    p_plan = sub.add_parser("plan", help="Generate a deterministic mid-video rehook plan.")
    p_plan.add_argument("--mode", default="automatest-shorts")
    p_plan.add_argument("--speech-s", type=float, required=True)
    p_plan.add_argument("--cold-open-s", type=float, default=3.2)
    p_plan.add_argument("--fps", type=int, default=None)
    p_plan.add_argument("--lang", default="en")
    p_plan.add_argument("--archetypes", nargs="*", default=None)
    p_plan.add_argument("--transcript", default="")
    p_plan.add_argument("--logos", nargs="*", default=())
    p_plan.add_argument("--theme", choices=("dark", "light"), default="dark")
    p_plan.add_argument("--export-remotion", action="store_true")

    p_val = sub.add_parser("validate", help="Validate a rehook-plan/v1 JSON file fail-closed.")
    p_val.add_argument("--plan-json", type=Path, required=True)

    args = ap.parse_args(argv)
    if args.cmd == "list-catalog":
        print(json.dumps({"schema": SCHEMA_VERSION, "count": len(REHOOK_CATALOG), "catalog": get_rehook_catalog()}, indent=2, ensure_ascii=False))
        return 0
    if args.cmd == "plan":
        plan = plan_episode_rehooks(
            mode=args.mode,
            speech_duration_s=args.speech_s,
            cold_open_end_s=args.cold_open_s,
            fps=args.fps,
            language=args.lang,
            archetypes=args.archetypes,
            spoken_transcript=args.transcript,
            requested_logos=args.logos,
            theme_mode=args.theme,
        )
        out = export_remotion_rehook_tracks(plan) if args.export_remotion else plan
        print(json.dumps(out, indent=2, ensure_ascii=False))
        return 0
    if args.cmd == "validate":
        try:
            loaded = safe_read_regular_json(args.plan_json)
            verdict = validate_rehook_plan(loaded)
        except (OSError, ValueError, TypeError, OverflowError, RecursionError) as exc:
            print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
            return 2
        print(json.dumps(verdict, indent=2, ensure_ascii=False))
        return 0 if verdict["ok"] else 1
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
