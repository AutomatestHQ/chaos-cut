#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""ChaosCut by Automatest - Unified 3-Mode Studio Controller (v4.0.0).

Subcommands:
- list-modes
- compose-music-prompt
- plan-beats
- plan-training
- audit-logos
- validate-bidi
- compile-sprite-spec
- route-beat
"""

from __future__ import annotations

import argparse
import html
import json
from pathlib import Path
import re
import sys
from typing import Any, Mapping, Sequence

sys.path.insert(0, str(Path(__file__).resolve().parent))
import house_standards  # noqa: E402

EPISODE_NUMBER_RE = re.compile(r"(?:^|\s)#\d{1,3}(?:\b|$)|\bep(?:isode)?\s*#?\d{1,3}\b", re.IGNORECASE)
ARABIC_CHAR_RE = re.compile(r"[\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF\uFB50-\uFDFF\uFE70-\uFEFF]")
ARABIC_TASHKEEL_RE = re.compile(r"[\u064B-\u065F\u0670]")
HEX_COLOR_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")
LATIN_RUN_RE = re.compile(
    r"[A-Za-z@][A-Za-z0-9_./:+\-]*(?:\([A-Za-z0-9_,.\s]*\)|#+)?"
    r"(?:\s+[A-Za-z@][A-Za-z0-9_./:+\-]*(?:\([A-Za-z0-9_,.\s]*\)|#+)?)*"
)


def _pkg_version() -> str:
    src_dir = Path(__file__).resolve().parents[2] / "src"
    try:
        from chaos_cut.version_resolver import resolve_package_version
    except ImportError:
        if src_dir.is_dir() and str(src_dir) not in sys.path:
            sys.path.insert(0, str(src_dir))
        from chaos_cut.version_resolver import resolve_package_version
    return resolve_package_version()["version"]


def _norm_arabic(text: str) -> str:
    cleaned = ARABIC_TASHKEEL_RE.sub("", text.lower())
    return cleaned.translate(str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ى": "ي", "ة": "ه"}))
CODE_TOKEN_RE = re.compile(
    r"^(?:@[A-Za-z][A-Za-z0-9_]*|[A-Z][a-z0-9]+[A-Z][A-Za-z0-9_]*|[a-z_][A-Za-z0-9_]*\.[A-Za-z0-9_.()]+|"
    r"[A-Za-z0-9_-]+\.(?:xml|json|yaml|yml|java|ts|tsx|py|sh|properties)|mvn(?:\s+test)?|docker(?:\s+compose)?)$"
)

MODES_REGISTRY: dict[str, dict[str, Any]] = {
    "retro-shorts": {
        "modeId": "retro-shorts",
        "aspectRatio": "9:16",
        "width": 1080,
        "height": 1920,
        "fps": 30,
        "skills": ["skills/shorts-producer", "skills/brand-overlay-loader/SKILL.md"],
        "musicStyle": "ost-adaptive-game-score",
        "companionSprite": "pixel_companion",
        "framingModes": ["full_bleed_studio", "crt_arcade_window", "asymmetric_split_60_40_or_52_48", "fullscreen_gameplay_and_era_montage"],
    },
    "automatest-shorts": {
        "modeId": "automatest-shorts",
        "aspectRatio": "9:16",
        "width": 1080,
        "height": 1920,
        "fps": 30,
        "skills": ["skills/shorts-producer", "skills/brand-overlay-loader/SKILL.md"],
        "musicStyle": "futuristic-zen-automation-meditation",
        "companionSprite": "pixel-companion",
        "framingModes": ["full_speaker_100", "half_and_half_50_50"],
        "remotionComposition": "shared/remotion/AutomatestShortComposition.tsx",
    },
    "automatest-training": {
        "modeId": "automatest-training",
        "aspectRatio": "16:9",
        "width": 1920,
        "height": 1080,
        "fps": 30,
        "skills": ["skills/brand-overlay-loader/SKILL.md"],
        "musicStyle": "chapter-transition-zen-stinger-only",
        "companionSprite": None,
        "framingModes": ["studio_keynote", "guided_scope_stage", "fullscreen_live_code_run", "split_compare_clinic"],
        "remotionComposition": "shared/remotion/AutomatestTrainingComposition.tsx",
    },
}

ZEN_MUSIC_ARCHETYPES: dict[str, dict[str, Any]] = {
    "crystalline-pipeline": {
        "archetype": "crystalline-pipeline",
        "bpm": 72,
        "key": "D Dorian",
        "keywords": ("pipeline", "ci/cd", "architecture", "clean", "grid", "docker", "parallel", "build", "معمارية"),
        "prompt": (
            "Futuristic Zen-Automation meditation instrumental, 72 BPM in D Dorian, pure Tibetan singing-bowl shimmer "
            "melting into warm analog poly-synth pads, subtle glass-marimba 16th-note clockwork precision pulses, deep calm sub-bass anchor, "
            "no vocals, no harsh EDM drums, studio broadcast clarity"
        ),
    },
    "neural-breath": {
        "archetype": "neural-breath",
        "bpm": 68,
        "key": "F Lydian",
        "keywords": ("agent", "ai", "llm", "neural", "model", "autonomous", "ذكاء", "وكيل"),
        "prompt": (
            "Cybernetic Zen meditation instrumental, 68 BPM in F Lydian, intimate felt-piano droplets suspended inside "
            "shimmering granular sci-fi synth halos and airy koto harmonics, weightless breathing cadence, "
            "no vocals, no percussion clutter"
        ),
    },
    "zero-flake-sanctuary": {
        "archetype": "zero-flake-sanctuary",
        "bpm": 70,
        "key": "C Minor to Eb Major",
        "keywords": ("flaky", "flake", "bug", "sleep", "wait", "debug", "anti-pattern", "mistake", "غلطة", "مشكلة"),
        "prompt": (
            "Precision Flow meditation instrumental, 70 BPM pivoting from restrained C Minor Rhodes micro-pulse into "
            "weightless Eb Major zen chimes and warm cello-pad sanctuary clarity at midpoint, "
            "no vocals, no aggressive drums"
        ),
    },
    "architects-horizon": {
        "archetype": "architects-horizon",
        "bpm": 74,
        "key": "G Mixolydian",
        "keywords": ("sdet", "career", "architect", "senior", "strategy", "mindset", "review", "مهندس", "مستقبل"),
        "prompt": (
            "Expansive Zen-Engineering meditation instrumental, 74 BPM in G Mixolydian, warm handpan resonance woven "
            "with modular-synth arpeggio shimmer and floating chamber strings, calm authoritative momentum, no vocals"
        ),
    },
}

STRESS_TRIGGERS: tuple[str, ...] = (
    "السر",
    "أكبر غلطة",
    "اكبر غلطة",
    "الحقيقة",
    "خلي بالك",
    "افتكر دايما",
    "افتكر دايمًا",
    "أهلا بيكم",
    "أهلًا بيكم",
    "هل سألت نفسك",
    "مستحيل",
    "خطير",
    "secret",
    "biggest mistake",
    "myth",
    "truth",
    "remember",
    "warning",
    "never",
)

TECHNICAL_TRIGGERS: tuple[str, ...] = (
    "automation",
    "locator",
    "xpath",
    "css",
    "pipeline",
    "ci/cd",
    "parallel",
    "architecture",
    "refactor",
    "agent",
    "webdriver",
    "selenium",
    "playwright",
    "cypress",
    "docker",
    "grid",
    "junit",
    "threadlocal",
    "pom.xml",
    "mvn",
    "code",
    "test",
    "api",
    "flaky",
)

KNOWN_VENDOR_LOGOS: dict[str, tuple[str, ...]] = {
    "selenium": ("selenium", "سيلينيوم"),
    "playwright": ("playwright", "بلايرايت"),
    "cypress": ("cypress", "سايبرس"),
    "docker": ("docker", "دوكر"),
    "github": ("github", "جيت هب", "جيتهاب"),
    "gitlab": ("gitlab", "جيت لاب"),
    "jenkins": ("jenkins", "جينكينز"),
    "intellij": ("intellij", "انتليجي"),
    "vscode": ("vs code", "vscode"),
    "junit": ("junit", "جيه يونت"),
    "maven": ("maven", "مافن", "mvn"),
    "kubernetes": ("kubernetes", "كوبرنيتس", "k8s"),
    "playstation": ("playstation", "ps5", "ps4", "ps1", "ps2", "ps3", "بلايستيشن"),
    "xbox": ("xbox", "إكس بوكس", "اكس بوكس"),
    "nintendo switch": ("nintendo switch", "switch", "نينتندو سويتش", "سويتش"),
    "nintendo": ("nintendo", "nes", "snes", "n64", "نينتندو"),
    "steam": ("steam", "ستيم"),
    "esrb": ("esrb",),
    "pegi": ("pegi",),
    "remedy": ("remedy", "remedy entertainment", "ريميدي"),
    "505 games": ("505 games",),
    "epic games": ("epic games", "epic", "إيبك", "ايبك"),
    "nvidia": ("nvidia", "geforce", "rtx", "إنفيديا", "انفيديا"),
    "unreal": ("unreal", "unreal engine", "أنريل"),
    "unity": ("unity", "يونيتي"),
    "pytest": ("pytest", "بايتست"),
    "testng": ("testng",),
    "appium": ("appium", "أبيوم", "ابيوم"),
    "openai": ("openai", "أوبن إيه آي"),
    "anthropic": ("anthropic", "claude", "أنثروبيك"),
}

_VENDOR_ALIAS_TO_CANONICAL: dict[str, str] = {
    _norm_arabic(alias): canonical
    for canonical, aliases in KNOWN_VENDOR_LOGOS.items()
    for alias in aliases
}

SCOPE_STEPS_5: tuple[str, ...] = (
    "1. Why",
    "2. Architecture",
    "3. Code",
    "4. Live Run",
    "5. Verify",
)


MODE_ALIASES: dict[str, str] = {
    "tech-shorts": "automatest-shorts",
    "studio-training": "automatest-training",
}


def resolve_mode(mode: str) -> str:
    """Resolve brand-neutral mode aliases (tech-shorts, studio-training) to canonical mode IDs."""
    return MODE_ALIASES.get(mode, mode)


def list_modes() -> dict[str, Any]:
    return {
        "version": _pkg_version(),
        "modeCount": len(MODES_REGISTRY),
        "modes": list(MODES_REGISTRY.values()),
        "aliases": dict(MODE_ALIASES),
    }


def compose_music_prompt(
    mode: str,
    script_text: str = "",
    archetype: str | None = None,
    game_title: str | None = None,
    ost_style: str | None = None,
) -> dict[str, Any]:
    mode = resolve_mode(mode)
    if mode not in MODES_REGISTRY:
        raise ValueError(f"Unknown mode {mode!r}")

    audio_bus = {
        "exportFlags": f"-vn -ar {int(house_standards.get('qa_thresholds.audio_sample_rate_hz'))} -ac 2",
        "speechTargetLufs": float(house_standards.get("loudness.integrated_lufs")),
        "truePeakMaxDbtp": float(house_standards.get("loudness.true_peak_max_dbtp")),
        "bgmDuckedLufs": float(house_standards.get("bgm.under_voice_lufs")) if mode != "automatest-training" else -32.0,
        "vocalPocketNotch": {"freqHz": 2400, "gainDb": -4.5, "q": 1.4},
    }

    if mode == "automatest-shorts":
        chosen_key = archetype
        lowered = script_text.lower()
        if not chosen_key:
            best_key = "crystalline-pipeline"
            best_hits = -1
            for key, meta in ZEN_MUSIC_ARCHETYPES.items():
                hits = sum(1 for kw in meta["keywords"] if kw in lowered)
                if hits > best_hits:
                    best_hits = hits
                    best_key = key
            chosen_key = best_key
        if chosen_key not in ZEN_MUSIC_ARCHETYPES:
            raise ValueError(f"Unknown Zen-Automation music archetype {chosen_key!r}")
        spec = ZEN_MUSIC_ARCHETYPES[chosen_key]
        return {
            "mode": mode,
            "archetype": spec["archetype"],
            "bpm": spec["bpm"],
            "musicalKey": spec["key"],
            "prompt": spec["prompt"],
            "audioBus": audio_bus,
        }

    if mode == "retro-shorts":
        game = (game_title or "Classic 16-Bit Adventure").strip()
        style = (ost_style or "16-bit SNES/Genesis chiptune-orchestral hybrid score, memorable melodic hook, crisp retro pulse").strip()
        return {
            "mode": mode,
            "gameTitle": game,
            "archetype": "ost-adaptive-game-score",
            "bpm": 112,
            "prompt": f"Original instrumental game-story score inspired by {game} ({style}), dynamic narrative build, zero vocals, clean 48 kHz stereo mix",
            "audioBus": audio_bus,
        }

    return {
        "mode": mode,
        "archetype": "chapter-transition-zen-stinger",
        "bpm": 70,
        "codingFloorDbfs": -60.0,
        "prompt": (
            "3.5-second executive broadcast Zen-Automation harmonic chapter stinger, warm glass chime and subtle Deep-Blue analog pad swell, "
            "clean decay into -60 dBFS studio silence during live coding explanations, no vocals"
        ),
        "audioBus": audio_bus,
    }


def audit_logos(
    transcript: str,
    candidate_logos: Sequence[str],
    title_or_badge: str = "",
) -> tuple[int, dict[str, Any]]:
    norm_text = _norm_arabic(transcript)
    allowed: list[str] = []
    blocked: list[dict[str, str]] = []
    for raw_logo in candidate_logos:
        clean = raw_logo.strip()
        if not clean:
            continue
        key = _norm_arabic(clean)
        canonical = _VENDOR_ALIAS_TO_CANONICAL.get(key, key)
        aliases = KNOWN_VENDOR_LOGOS.get(canonical, (key,))
        mentioned = any(
            re.search(
                rf"(?<![\w\u0600-\u06FF]){re.escape(_norm_arabic(alias))}(?![\w\u0600-\u06FF])",
                norm_text,
            ) is not None
            for alias in aliases
        )
        if mentioned:
            allowed.append(clean)
        else:
            blocked.append({
                "logo": clean,
                "reason": f"Third-party tool/platform logo {clean!r} is NOT explicitly spoken aloud in this beat.",
            })

    numbering_violation = bool(title_or_badge and EPISODE_NUMBER_RE.search(title_or_badge))
    ok = len(blocked) == 0 and not numbering_violation
    return (0 if ok else 2), {
        "ok": ok,
        "allowedLogos": allowed,
        "blockedLogos": blocked,
        "episodeNumberingViolation": numbering_violation,
    }


def format_single_span_bdi(text: str, mode: str = "automatest-shorts") -> str:
    """Wrap mixed Arabic + Latin text in a Brand v1.1 compliant single <span> with <bdi> isolation."""
    mode = resolve_mode(mode)
    raw = text.strip()

    def _replace_latin(match: re.Match[str]) -> str:
        token = match.group(0)
        is_code = mode == "automatest-training" and (
            CODE_TOKEN_RE.match(token) is not None
            or any(CODE_TOKEN_RE.match(part) for part in token.split())
        )
        if is_code:
            return (
                f'<bdi dir="ltr" style="direction:ltr;unicode-bidi:isolate;'
                f'font-family:&apos;JetBrains Mono&apos;,monospace;color:#8CC8FF;">{html.escape(token)}</bdi>'
            )
        return (
            f'<bdi dir="ltr" style="direction:ltr;unicode-bidi:isolate;color:#FFD08A;">'
            f"{html.escape(token)}</bdi>"
        )

    parts: list[str] = []
    last = 0
    for m in LATIN_RUN_RE.finditer(raw):
        before = raw[last : m.start()]
        if before and not before.endswith(" ") and ARABIC_CHAR_RE.search(before[-1]):
            before += " "
        parts.append(html.escape(before))
        parts.append(_replace_latin(m))
        last = m.end()
        if last < len(raw) and raw[last] != " " and ARABIC_CHAR_RE.search(raw[last]):
            parts.append(" ")
    parts.append(html.escape(raw[last:]))
    return f'<span class="at-single-span-caption" style="display:inline-block;">{"".join(parts)}</span>'


def validate_bidi(caption_html: str) -> tuple[int, dict[str, Any]]:
    issues: list[str] = []
    stripped = caption_html.strip()

    if re.search(r"display\s*:\s*inline-flex|display\s*:\s*flex", stripped, re.IGNORECASE):
        if "<span" not in stripped or (stripped.count("<span") > 1 and "<bdi" not in stripped):
            issues.append("Mixed-script flex container without single outer <span> causes >1px baseline jump.")

    if not (stripped.startswith("<span") and stripped.endswith("</span>")):
        issues.append("Caption must be wrapped inside a single outer <span>...</span> element (<=1px baseline rule).")
    else:
        span_depth = 0
        closed_root = False
        for m in re.finditer(r"<(/?)span\b[^>]*>", stripped, re.IGNORECASE):
            if m.group(1) == "/":
                span_depth -= 1
                if span_depth == 0 and m.end() < len(stripped):
                    closed_root = True
                    break
            else:
                span_depth += 1
        if closed_root or span_depth != 0:
            issues.append("Multiple top-level <span> siblings detected; keep one single outer <span>.")

    bdi_opens = len(re.findall(r"<bdi\b", stripped, re.IGNORECASE))
    bdi_closes = len(re.findall(r"</bdi\s*>", stripped, re.IGNORECASE))
    if bdi_opens != bdi_closes:
        issues.append(f"Unbalanced <bdi> tags ({bdi_opens} opens vs {bdi_closes} closes).")

    plain_visible = html.unescape(re.sub(r"<[^>]+>", "", stripped)).strip()
    if not plain_visible:
        issues.append("Caption contains empty visible text.")

    has_arabic = ARABIC_CHAR_RE.search(re.sub(r"<[^>]+>", "", stripped)) is not None
    without_bdi = re.sub(r"<bdi\b[^>]*>.*?</bdi>", " __BDI__ ", stripped, flags=re.IGNORECASE | re.DOTALL)
    plain_without_bdi = re.sub(r"<[^>]+>", "", without_bdi)

    if has_arabic and re.search(r"[A-Za-z]{2,}", plain_without_bdi.replace("__BDI__", "")):
        issues.append("Unisolated Latin run detected inside Arabic caption; wrap every inline Latin term in <bdi>.")

    if has_arabic:
        if re.search(r"[\u0600-\u06FF]<bdi\b", stripped, re.IGNORECASE) or re.search(r"</bdi>[\u0600-\u06FF]", stripped, re.IGNORECASE):
            issues.append("Missing real U+0020 space between Arabic character and <bdi> tag boundary.")

        plain_lines = [ln.strip() for ln in re.sub(r"<br\s*/?>", "\n", stripped, flags=re.IGNORECASE).splitlines() if ln.strip()]
        for idx, line in enumerate(plain_lines):
            visible = html.unescape(re.sub(r"<[^>]+>", "", line)).strip()
            first_alpha = next((ch for ch in visible if ch.isalpha()), "")
            if first_alpha and not ARABIC_CHAR_RE.match(first_alpha):
                issues.append(f"Arabic line {idx + 1} must start with an Arabic word, found leading {first_alpha!r}.")

    ok = len(issues) == 0
    return (0 if ok else 2), {
        "ok": ok,
        "maxBaselineDeltaPx": 0 if ok else 10,
        "hasArabic": has_arabic,
        "issues": issues,
    }


def plan_beats(
    beats: Sequence[dict[str, Any]],
    mode: str = "automatest-shorts",
    fps: int = 30,
) -> tuple[int, dict[str, Any]]:
    mode = resolve_mode(mode)
    if mode not in ("automatest-shorts", "retro-shorts"):
        raise ValueError("plan-beats supports 9:16 modes: 'automatest-shorts' ('tech-shorts') and 'retro-shorts'")

    planned: list[dict[str, Any]] = []
    cursor_sec = 0.0
    logo_violations: list[dict[str, Any]] = []

    for idx, beat in enumerate(beats):
        text = str(beat.get("text", "")).strip()
        lowered = text.lower()
        dur = max(float(beat.get("durationSec", 2.8)), 0.5)
        callout = beat.get("callout")
        if callout and dur < 2.5:
            dur = 2.5

        logos = list(beat.get("logos", []))
        logo_code, logo_rep = audit_logos(text, logos, str(beat.get("badge", "")))
        if logo_code != 0:
            logo_violations.append({"beatIndex": idx, **logo_rep})

        has_stress = any(tok in lowered for tok in STRESS_TRIGGERS) or idx == 0 or idx == len(beats) - 1
        has_tech = any(tok in lowered for tok in TECHNICAL_TRIGGERS) or bool(beat.get("codeCard"))

        if mode == "automatest-shorts":
            if has_tech and not bool(beat.get("forceFullSpeaker", False)) and not (idx == 0 and has_stress and not beat.get("codeCard")):
                framing = "half_and_half_50_50"
                geometry = {
                    "topSpeakerY": [0, 956],
                    "dividerBarY": [956, 964],
                    "dividerGradient": ["#0060A8", "#FFB547"],
                    "bottomProofY": [964, 1920],
                    "faceExclusionY": [110, 760],
                }
            else:
                framing = "full_speaker_100"
                geometry = {
                    "fullSpeakerY": [0, 1920],
                    "faceExclusionY": [210, 860],
                }
            caption_html = format_single_span_bdi(text, mode="automatest-shorts")
        else:
            omg_cycle = ("full_bleed_studio", "crt_arcade_window", "asymmetric_split_60_40", "fullscreen_gameplay")
            framing = str(beat.get("omgLayout") or ("full_bleed_studio" if has_stress else omg_cycle[idx % len(omg_cycle)]))
            geometry = {"canvas": [1080, 1920], "faceExclusionY": [210, 890]}
            caption_html = format_single_span_bdi(text, mode="retro-shorts")

        start_frame = int(round(cursor_sec * fps))
        end_sec = cursor_sec + dur
        end_frame = int(round(end_sec * fps))

        planned.append({
            "beatIndex": idx,
            "startSec": round(cursor_sec, 3),
            "endSec": round(end_sec, 3),
            "startFrame": start_frame,
            "endFrame": end_frame,
            "durationFrames": end_frame - start_frame,
            "framing": framing,
            "geometry": geometry,
            "approvedLogos": logo_rep["allowedLogos"],
            "blockedLogos": logo_rep["blockedLogos"],
            "captionSingleSpanHtml": caption_html,
        })
        cursor_sec = end_sec

    ok = len(logo_violations) == 0
    return (0 if ok else 2), {
        "ok": ok,
        "mode": mode,
        "width": 1080,
        "height": 1920,
        "fps": fps,
        "totalDurationSec": round(cursor_sec, 3),
        "beatCount": len(planned),
        "beats": planned,
        "logoViolations": logo_violations,
    }


def plan_training(
    chapter: int,
    topic: str,
    segments: Sequence[dict[str, Any]],
    fps: int = 30,
) -> tuple[int, dict[str, Any]]:
    """4-State 16:9 (1920x1080) Broadcast Studio Director for Automatest Training."""
    directed: list[dict[str, Any]] = []
    cursor_sec = 0.0
    logo_violations: list[dict[str, Any]] = []

    kind_to_state = {
        "intro": ("studio_keynote", 1),
        "keynote": ("studio_keynote", 1),
        "outro": ("studio_keynote", 5),
        "architecture": ("guided_scope_stage", 2),
        "concept": ("guided_scope_stage", 2),
        "code_walkthrough": ("fullscreen_live_code_run", 3),
        "live_code": ("fullscreen_live_code_run", 4),
        "live_run": ("fullscreen_live_code_run", 4),
        "compare": ("split_compare_clinic", 5),
        "clinic": ("split_compare_clinic", 5),
        "verify": ("guided_scope_stage", 5),
    }

    for idx, seg in enumerate(segments):
        kind = str(seg.get("kind", "concept")).strip().lower()
        explicit_state = seg.get("state")
        default_state, default_step = kind_to_state.get(kind, ("guided_scope_stage", 2))
        state = str(explicit_state or default_state)
        if state not in ("studio_keynote", "guided_scope_stage", "fullscreen_live_code_run", "split_compare_clinic"):
            raise ValueError(f"Unsupported 16:9 training director state: {state!r}")

        scope_step = int(seg.get("scopeStep", default_step))
        scope_step = min(max(scope_step, 1), 5)
        text = str(seg.get("text", "")).strip()
        dur = max(float(seg.get("durationSec", 6.0)), 1.0)
        bottom_right_busy = bool(seg.get("bottomRightBusy", False))

        logos = list(seg.get("logos", []))
        logo_code, logo_rep = audit_logos(text, logos)
        if logo_code != 0:
            logo_violations.append({"segmentIndex": idx, **logo_rep})

        if state == "studio_keynote":
            pip_mode = "keynote_main_720x940"
            pip_box = {"x": [64, 784], "y": [108, 1048], "width": 720, "height": 940}
        elif state == "fullscreen_live_code_run":
            if bottom_right_busy:
                pip_mode = "hidden"
                pip_box = None
            else:
                pip_mode = "compact_320x200"
                pip_box = {"x": [1552, 1872], "y": [832, 1032], "width": 320, "height": 200}
        else:
            pip_mode = "standard_396x248"
            pip_box = {"x": [1476, 1872], "y": [784, 1032], "width": 396, "height": 248}

        subtitle_box = {"x": [64, 1432], "y": [940, 1032], "bgHex": "#00263F", "progressHairlineHex": "#FFB547"}
        pip_overlap_px = 0
        if pip_box and pip_mode != "keynote_main_720x940":
            pip_overlap_px = max(0, subtitle_box["x"][1] - pip_box["x"][0])
            assert pip_overlap_px == 0, "Subtitle lane must have 0% overlap with Mini-Presenter PiP dock"

        code_tokens: list[str] = []
        concept_terms: list[str] = []
        for m in LATIN_RUN_RE.finditer(text):
            tok = m.group(0)
            if CODE_TOKEN_RE.match(tok) or any(CODE_TOKEN_RE.match(p) for p in tok.split()):
                code_tokens.append(tok)
            else:
                concept_terms.append(tok)

        focus_box = seg.get("focusBox") or (
            {"x": 120, "y": 180, "width": 1320, "height": 420, "strokeHex": "#FFB547"}
            if state == "fullscreen_live_code_run"
            else None
        )

        start_frame = int(round(cursor_sec * fps))
        end_sec = cursor_sec + dur
        end_frame = int(round(end_sec * fps))
        directed.append({
            "segmentIndex": idx,
            "state": state,
            "activeScopeStep": scope_step,
            "activeScopeLabel": SCOPE_STEPS_5[scope_step - 1],
            "startSec": round(cursor_sec, 3),
            "endSec": round(end_sec, 3),
            "startFrame": start_frame,
            "endFrame": end_frame,
            "miniPresenterMode": pip_mode,
            "miniPresenterBox": pip_box,
            "subtitleBox": subtitle_box,
            "subtitlePipOverlapPx": pip_overlap_px,
            "focusBox": focus_box,
            "compareClinicColors": (
                {"antiPatternBg": "#F7E6E6", "antiPatternAccent": "#AF0505", "cleanPatternBg": "#00335C", "cleanPatternAccent": "#7FD8C4"}
                if state == "split_compare_clinic"
                else None
            ),
            "conceptTermsGold": concept_terms,
            "codeTokensMonoBlue": code_tokens,
            "subtitleSingleSpanHtml": format_single_span_bdi(text, mode="automatest-training"),
            "approvedLogos": logo_rep["allowedLogos"],
        })
        cursor_sec = end_sec

    ok = len(logo_violations) == 0
    return (0 if ok else 2), {
        "ok": ok,
        "mode": "automatest-training",
        "width": 1920,
        "height": 1080,
        "fps": fps,
        "pixelSpritesAllowed": False,
        "topLiveScopeHud": {
            "box": {"x": [0, 1920], "y": [0, 76]},
            "bgHex": "#00335C",
            "activeStepHex": "#FFB547",
            "chapterLabel": f"CHAPTER {chapter:02d}",
            "topicTitle": topic,
            "steps": list(SCOPE_STEPS_5),
        },
        "totalDurationSec": round(cursor_sec, 3),
        "segmentCount": len(directed),
        "segments": directed,
        "logoViolations": logo_violations,
    }


def compile_sprite_spec(
    mode: str,
    outfit: str = "dark-navy crewneck tee",
    glasses: str = "rectangular dark-rimmed glasses",
    beard: str = "trimmed beard",
    theme_prop: str = "diagnostic gear",
) -> dict[str, Any]:
    mode = resolve_mode(mode)
    if mode == "automatest-training":
        raise ValueError("Mode 'automatest-training' (16:9 Broadcast Studio) strictly forbids pixel sprites.")
    if mode not in ("automatest-shorts", "retro-shorts"):
        raise ValueError(f"Unsupported sprite mode {mode!r}")

    shared_contract = {
        "chromaBackgroundHex": "#FF00FF",
        "violetSafePredicate": "R > 202 and B > 202 and G < 75 and abs(R - B) < 44 and min(R, B) - G > 135",
        "boundaryDespillDilationPx": 2,
        "canvasSizePx": [420, 420],
        "displayDockSizePx": [220, 220],
        "playbackFps": 6,
        "oneShotFrameCountRange": [8, 12],
        "idleBreathingHz": 0.5,
        "idleBreathingAmplitudePx": 2,
        "blinkIntervalSec": 3.2,
        "blinkDurationFrames": 4,
    }

    if mode == "automatest-shorts":
        return {
            "mode": mode,
            "characterId": "pixel-companion",
            "displayName": "pixel companion",
            "speciesStyle": "16-bit brushed-titanium and Automatest-Blue (#0060A8) cybernetic android twin",
            "visorHex": "#FFB547",
            "chassisPrimaryHex": "#0060A8",
            "presenterMatch": {"outfit": outfit, "glasses": f"{glasses} upgraded with #FFB547 Signal Amber LED visor glow", "beard": f"sculpted titanium-dark {beard} silhouette"},
            "states": [
                {"stateId": "idle_scan", "frames": 8, "action": "Calm chest gear-core pulse and diagonal #FFB547 visor glint"},
                {"stateId": "talking_explain", "frames": 10, "action": "Articulated titanium hand gesture explaining architecture"},
                {"stateId": "curious_probe", "frames": 10, "action": f"Tilts head inspecting floating {theme_prop} hologram"},
                {"stateId": "easter_egg_1", "frames": 12, "action": "Projects green passing CI shield pulse"},
                {"stateId": "easter_egg_2", "frames": 12, "action": "Deflects red flaky-test spark with calm zen palm"},
                {"stateId": "point_signature", "frames": 10, "action": "Confident closing nod and pointer gesture beside Automatest gear emblem"},
            ],
            **shared_contract,
        }

    return {
        "mode": mode,
        "characterId": "pixel_companion",
        "displayName": "pixel companion",
        "speciesStyle": "16-bit retro human pixel-art companion twin",
        "presenterMatch": {"outfit": outfit, "glasses": glasses, "beard": beard},
        "states": [
            {"stateId": "idle_bounce", "frames": 8, "action": "Warm deadpan smile with glasses glint"},
            {"stateId": "talking_explain", "frames": 10, "action": "Expressive storytelling hand gesture"},
            {"stateId": "curious_item", "frames": 10, "action": f"Curious tilt beside floating 16-bit {theme_prop}"},
            {"stateId": "easter_egg_1", "frames": 12, "action": "First game-themed prop transformation"},
            {"stateId": "easter_egg_2", "frames": 12, "action": "Peak comedic game-themed transformation"},
            {"stateId": "point_signature", "frames": 10, "action": "Confident wink + finger point beside spinning gold coin"},
        ],
        **shared_contract,
    }


def validate_production_config(
    cfg: Mapping[str, Any],
    repo_root: Path | None = None,
) -> tuple[int, dict[str, Any]]:
    """Validate episode/production config JSON against schema, path, VRAM, glare, and logo/numbering invariants."""
    errors: list[str] = []
    root = repo_root if repo_root is not None else Path(__file__).resolve().parents[2]

    slug_val = str(cfg.get("episodeSlug") or cfg.get("slug") or "").strip()
    if not slug_val or not re.match(r"^[a-z][a-z0-9-]*$", slug_val):
        errors.append(f"Invalid or missing slug/episodeSlug: {slug_val!r}")
    if EPISODE_NUMBER_RE.search(slug_val):
        errors.append(f"Episode numbering banned in slug: {slug_val!r}")

    for badge_key in ("seriesBadge", "outputVideoFilename"):
        val = str(cfg.get(badge_key) or "")
        if val and EPISODE_NUMBER_RE.search(val):
            errors.append(f"Episode numbering (#NN) banned in {badge_key}: {val!r}")

    for hex_key in ("episodeAccentHex", "secondaryAccentHex"):
        if cfg.get(hex_key) is not None and not HEX_COLOR_RE.match(str(cfg[hex_key])):
            errors.append(f"Invalid hex color for {hex_key}: {cfg[hex_key]!r}")

    peak_vram = cfg.get("peakVramCeilingGb")
    ceiling_gb = float(house_standards.vram_limits()["peak_ceiling_gb"])
    if peak_vram is not None and float(peak_vram) > ceiling_gb:
        errors.append(f"peakVramCeilingGb {peak_vram} exceeds {ceiling_gb} GB ceiling.")

    relight = cfg.get("relightConfig") or {}
    if not isinstance(relight, Mapping):
        errors.append("relightConfig must be a JSON object.")
    else:
        knee = relight.get("glassesSpecularKneeLuma")
        if knee is None or float(knee) > 0.78:
            errors.append(f"glassesSpecularKneeLuma {knee!r} must be <= 0.78.")
        rim_hex = relight.get("rimColorHex")
        if rim_hex is not None and not HEX_COLOR_RE.match(str(rim_hex)):
            errors.append(f"Invalid relightConfig.rimColorHex: {rim_hex!r}")

    exec_arch = cfg.get("executionArchitecture") or {}
    if isinstance(exec_arch, Mapping):
        drv = exec_arch.get("driverScript")
        if drv and not (root / str(drv)).is_file():
            errors.append(f"Missing executionArchitecture.driverScript path: {drv!r}")

    podcast_cfg = cfg.get("podcastAudioConfig") or {}
    if isinstance(podcast_cfg, Mapping):
        pscr = podcast_cfg.get("script")
        if pscr and not (root / str(pscr)).is_file():
            errors.append(f"Missing podcastAudioConfig.script path: {pscr!r}")

    logo_policy = cfg.get("logoPolicy") or {}
    script_lines = cfg.get("verbatimScriptAr")
    if isinstance(logo_policy, Mapping) and isinstance(script_lines, list):
        transcript = " ".join(str(x) for x in script_lines)
        allowed_raw = logo_policy.get("allowedLogos") or []
        cand_logos = [re.split(r"\s*\(", str(item), maxsplit=1)[0].replace("Wordmark Logo", "").replace("Logo", "").strip() for item in allowed_raw]
        cand_logos = [c for c in cand_logos if c]
        if cand_logos:
            l_code, l_rep = audit_logos(transcript, cand_logos)
            if l_code != 0:
                errors.append(f"logoPolicy.allowedLogos not spoken in verbatimScriptAr: {l_rep['blockedLogos']}")

    ok = len(errors) == 0
    return (0 if ok else 2), {"ok": ok, "slug": slug_val, "errorCount": len(errors), "errors": errors}


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="ChaosCut by Automatest - Unified 3-Mode Studio Controller (v4.0.0).")
    parser.add_argument("--version", action="version", version=f"%(prog)s {_pkg_version()}")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("list-modes")

    all_mode_choices = sorted(set(MODES_REGISTRY) | set(MODE_ALIASES))
    pm = sub.add_parser("compose-music-prompt")
    pm.add_argument("--mode", choices=all_mode_choices, required=True)
    pm.add_argument("--script", default="")
    pm.add_argument("--archetype", default=None)
    pm.add_argument("--game-title", default=None)
    pm.add_argument("--ost-style", default=None)

    pb = sub.add_parser("plan-beats")
    pb.add_argument("--mode", choices=["automatest-shorts", "tech-shorts", "retro-shorts"], default="automatest-shorts")
    pb.add_argument("--beats-json", required=True)
    pb.add_argument("--fps", type=int, default=30)

    pt = sub.add_parser("plan-training")
    pt.add_argument("--chapter", type=int, default=1)
    pt.add_argument("--topic", required=True)
    pt.add_argument("--segments-json", required=True)
    pt.add_argument("--fps", type=int, default=30)

    pl = sub.add_parser("audit-logos")
    pl.add_argument("--transcript", required=True)
    pl.add_argument("--logos", nargs="*", default=[])
    pl.add_argument("--badge", default="")

    pv = sub.add_parser("validate-bidi")
    pv.add_argument("--html", default=None)
    pv.add_argument("--format-text", default=None)
    pv.add_argument("--mode", choices=["automatest-shorts", "tech-shorts", "automatest-training", "studio-training"], default="automatest-shorts")

    ps = sub.add_parser("compile-sprite-spec")
    ps.add_argument("--mode", choices=all_mode_choices, required=True)
    ps.add_argument("--outfit", default="dark-navy crewneck tee")
    ps.add_argument("--glasses", default="rectangular dark-rimmed glasses")
    ps.add_argument("--beard", default="trimmed beard")
    ps.add_argument("--prop", default="diagnostic gear")

    pvc = sub.add_parser("validate-config")
    pvc.add_argument("config_path", type=Path)
    pvc.add_argument("--repo-root", type=Path, default=None)

    prb = sub.add_parser("route-beat")
    prb.add_argument("--beat-json", required=True)

    p_demo = sub.add_parser("demo")
    p_demo.add_argument("--out", type=Path, required=True)
    p_demo.add_argument("--duration-sec", type=float, default=5.0)
    p_demo.add_argument("--dry-run", action="store_true")

    p_ib = sub.add_parser("init-brand")
    p_ib.add_argument("--out", type=Path, required=True)
    p_ib.add_argument("--id", required=True)
    p_ib.add_argument("--name", required=True)

    args = parser.parse_args(argv)
    try:
        if args.cmd == "list-modes":
            print(json.dumps(list_modes(), indent=2, ensure_ascii=False))
            return 0
        if args.cmd == "compose-music-prompt":
            print(json.dumps(compose_music_prompt(args.mode, args.script, args.archetype, args.game_title, args.ost_style), indent=2, ensure_ascii=False))
            return 0
        if args.cmd == "plan-beats":
            p = Path(args.beats_json)
            beats = json.loads(p.read_text(encoding="utf-8")) if p.is_file() else json.loads(args.beats_json)
            code, rep = plan_beats(beats, args.mode, args.fps)
            print(json.dumps(rep, indent=2, ensure_ascii=False))
            return code
        if args.cmd == "plan-training":
            p = Path(args.segments_json)
            segs = json.loads(p.read_text(encoding="utf-8")) if p.is_file() else json.loads(args.segments_json)
            code, rep = plan_training(args.chapter, args.topic, segs, args.fps)
            print(json.dumps(rep, indent=2, ensure_ascii=False))
            return code
        if args.cmd == "audit-logos":
            code, rep = audit_logos(args.transcript, args.logos, args.badge)
            print(json.dumps(rep, indent=2, ensure_ascii=False))
            return code
        if args.cmd == "validate-bidi":
            target_html = args.html if args.html is not None else format_single_span_bdi(args.format_text or "", args.mode)
            code, rep = validate_bidi(target_html)
            rep["html"] = target_html
            print(json.dumps(rep, indent=2, ensure_ascii=False))
            return code
        if args.cmd == "compile-sprite-spec":
            rep = compile_sprite_spec(args.mode, args.outfit, args.glasses, args.beard, args.prop)
            print(json.dumps(rep, indent=2, ensure_ascii=False))
            return 0
        if args.cmd == "validate-config":
            cfg = json.loads(args.config_path.read_text(encoding="utf-8"))
            code, rep = validate_production_config(cfg, repo_root=args.repo_root)
            print(json.dumps(rep, indent=2, ensure_ascii=False))
            return code
        if args.cmd == "route-beat":
            import shot_router

            beat = shot_router._load_beat_arg(args.beat_json)
            rep = shot_router.route_beat(beat)
            print(json.dumps(rep, indent=2, ensure_ascii=False))
            return 0 if rep["ok"] else 2
        if args.cmd == "demo":
            import oss_onboarding

            rep = oss_onboarding.run_demo(args.out, duration_sec=args.duration_sec, dry_run=args.dry_run)
            print(json.dumps(rep, indent=2, ensure_ascii=False))
            return 0 if rep["ok"] else 1
        if args.cmd == "init-brand":
            import oss_onboarding

            rep = oss_onboarding.init_brand(args.out, args.id, args.name)
            print(json.dumps(rep, indent=2, ensure_ascii=False))
            return 0
    except (ValueError, FileNotFoundError, KeyError, RuntimeError, json.JSONDecodeError) as exc:
        print(json.dumps({"ok": False, "error": str(exc), "errorType": type(exc).__name__}), file=sys.stderr)
        return 2
    return 1


if __name__ == "__main__":
    sys.exit(main())
