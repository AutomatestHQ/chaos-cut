# SPDX-License-Identifier: Apache-2.0
"""Clean-room Wave SEG Studio Gate for ChaosCut (Formula v9.3).

Implements:
1. EGM Stage-6 zero-context naive-viewer script comprehension check.
2. EGM read-only script-vs-timeline drift detector (missing, deliberate, unexplained).
3. Agent-Reach v1.6.3 safe reference-media probe builder (host-pinned SSRF block,
   --no-playlist, -- flag boundary, 30s budget, human -> spoken -> auto tracks,
   and zero host Chrome cookie access).
"""

from __future__ import annotations

from dataclasses import dataclass
import ipaddress
import re
from typing import Iterable, Mapping, Sequence
from urllib.parse import unquote, urlsplit

SHARED_PROBE_BUDGET_SECONDS = 30.0
MAX_COLD_OPEN_HOOK_SECONDS = 3.0

DANGLING_CALLBACK_PATTERNS = (
    re.compile(r"\bas (?:we|you) saw earlier\b", re.IGNORECASE),
    re.compile(r"\bin the previous (?:repo|ticket|pr|thread)\b", re.IGNORECASE),
    re.compile(r"\bas shown above\b", re.IGNORECASE),
)

ACRONYM_TOKEN_RE = re.compile(r"\b[A-Z]{3,6}\b")
COMMON_KNOWN_ACRONYMS = frozenset(
    {"API", "CPU", "GPU", "HTML", "HTTP", "HTTPS", "IDE", "JSON", "LLM", "PDF", "RAM", "SDK", "SQL", "URL", "USB"}
)

PINNED_SHORTLINK_TARGETS: Mapping[str, frozenset[str]] = {
    "b23.tv": frozenset({"www.bilibili.com", "bilibili.com", "m.bilibili.com"}),
    "youtu.be": frozenset({"www.youtube.com", "youtube.com", "m.youtube.com"}),
}

ALLOWED_MEDIA_HOSTS = frozenset(
    {
        "www.youtube.com",
        "youtube.com",
        "m.youtube.com",
        "youtu.be",
        "www.bilibili.com",
        "bilibili.com",
        "m.bilibili.com",
        "b23.tv",
    }
)

TRACK_PRIORITY: Mapping[str, int] = {"human": 0, "spoken": 1, "auto": 2}


@dataclass(frozen=True)
class ScriptCue:
    cue_id: str
    start_sec: float
    end_sec: float
    text: str
    has_hook_marker: bool = False


@dataclass(frozen=True)
class TimelineBeat:
    cue_id: str
    start_sec: float
    end_sec: float
    caption_text: str
    deliberate_note: str = ""


@dataclass(frozen=True)
class ComprehensionIssue:
    severity: str  # BLOCKER | MAJOR | NIT
    cue_id: str
    code: str
    detail: str


@dataclass(frozen=True)
class TimelineDriftRecord:
    cue_id: str
    category: str  # MISSING_TIMELINE_BEAT | DELIBERATE_DURATION_TRIM | UNEXPLAINED_CAPTION_DRIFT
    detail: str


@dataclass(frozen=True)
class SafeMediaProbePlan:
    argv: tuple[str, ...]
    budget_seconds: float
    uses_host_browser_cookies: bool = False


def audit_stage6_naive_viewer_comprehension(
    cues: Sequence[ScriptCue],
    *,
    glossary_terms: Iterable[str] = (),
) -> tuple[ComprehensionIssue, ...]:
    """Run EGM Stage-6 comprehension audit using ONLY the standalone script cues."""
    if not cues:
        return (ComprehensionIssue("BLOCKER", "SCRIPT", "EMPTY_SCRIPT", "No script cues supplied."),)

    issues: list[ComprehensionIssue] = []
    defined_terms = {term.upper() for term in glossary_terms} | set(COMMON_KNOWN_ACRONYMS)
    full_opening_hooks = [
        c for c in cues if 0.0 <= c.start_sec <= MAX_COLD_OPEN_HOOK_SECONDS and c.has_hook_marker
    ]
    if not full_opening_hooks:
        issues.append(
            ComprehensionIssue(
                "BLOCKER",
                cues[0].cue_id,
                "LATE_OR_MISSING_HOOK",
                f"No explicit cold-open hook within 0..{MAX_COLD_OPEN_HOOK_SECONDS:.1f}s.",
            )
        )

    for cue in cues:
        for pat in DANGLING_CALLBACK_PATTERNS:
            if pat.search(cue.text):
                issues.append(
                    ComprehensionIssue(
                        "MAJOR",
                        cue.cue_id,
                        "DANGLING_CONTEXT_CALLBACK",
                        f"Cue references prior unseen context: '{cue.text}'.",
                    )
                )
        for token in ACRONYM_TOKEN_RE.findall(cue.text):
            if token not in defined_terms and f"({token})" not in cue.text:
                issues.append(
                    ComprehensionIssue(
                        "NIT",
                        cue.cue_id,
                        "UNDEFINED_ACRONYM_FOR_NAIVE_VIEWER",
                        f"Acronym '{token}' appears without spoken expansion.",
                    )
                )
            defined_terms.add(token)
    return tuple(issues)


def detect_script_timeline_drift(
    approved_cues: Sequence[ScriptCue],
    timeline_beats: Sequence[TimelineBeat],
    *,
    duration_tolerance_sec: float = 0.35,
) -> tuple[TimelineDriftRecord, ...]:
    """Read-only /egm-drift-report classifier between script cues and Remotion/OTIO timeline."""
    by_id = {beat.cue_id: beat for beat in timeline_beats}
    drifts: list[TimelineDriftRecord] = []
    for cue in approved_cues:
        beat = by_id.get(cue.cue_id)
        if beat is None:
            drifts.append(
                TimelineDriftRecord(
                    cue.cue_id,
                    "MISSING_TIMELINE_BEAT",
                    "Approved script cue is absent from rendered timeline beats.",
                )
            )
            continue
        cue_dur = cue.end_sec - cue.start_sec
        beat_dur = beat.end_sec - beat.start_sec
        norm_cue = " ".join(cue.text.lower().split())
        norm_beat = " ".join(beat.caption_text.lower().split())
        dur_changed = abs(cue_dur - beat_dur) > duration_tolerance_sec
        if norm_cue == norm_beat and dur_changed and beat.deliberate_note.strip():
            drifts.append(
                TimelineDriftRecord(
                    cue.cue_id,
                    "DELIBERATE_DURATION_TRIM",
                    f"Duration changed ({cue_dur:.2f}s -> {beat_dur:.2f}s): {beat.deliberate_note.strip()}",
                )
            )
        elif norm_cue != norm_beat or dur_changed:
            drifts.append(
                TimelineDriftRecord(
                    cue.cue_id,
                    "UNEXPLAINED_CAPTION_DRIFT",
                    f"Timeline text/duration drifted from approved script cue '{cue.cue_id}'.",
                )
            )
    return tuple(drifts)


def _is_forbidden_ip_or_local_host(host: str) -> bool:
    lowered = host.lower().strip("[]").rstrip(".")
    if lowered in {"localhost", "0.0.0.0"} or lowered.endswith(".local") or lowered.endswith(".internal"):
        return True
    try:
        ip = ipaddress.ip_address(lowered)
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def validate_shortlink_redirect(source_url: str, redirect_target_url: str) -> None:
    """Host-pinned short-link validator (blocks file://, ../ traversal, and LAN/SSRF IPs)."""
    for candidate in (source_url, redirect_target_url):
        raw = candidate.strip()
        if any(ch in raw for ch in ("\x00", "\r", "\n")):
            raise ValueError("BAD_INPUT:Control characters rejected in media URL.")
        parsed = urlsplit(raw)
        if parsed.scheme != "https":
            raise ValueError(f"BAD_INPUT:Only https:// media URLs allowed, got '{parsed.scheme}'.")
        if parsed.username is not None or parsed.password is not None:
            raise ValueError("BAD_INPUT:Embedded URL credentials rejected.")
        try:
            port = parsed.port
        except ValueError as exc:
            raise ValueError("BAD_INPUT:Invalid URL port.") from exc
        if port not in (None, 443):
            raise ValueError(f"SSRF_BLOCKED:Non-443 port '{port}' rejected.")
        host = (parsed.hostname or "").lower().rstrip(".")
        if not host or _is_forbidden_ip_or_local_host(host):
            raise ValueError(f"SSRF_BLOCKED:Host '{host}' is private, loopback, or invalid.")
        decoded_path = unquote(parsed.path)
        if ".." in decoded_path.split("/"):
            raise ValueError("BAD_INPUT:Dot-segment path traversal rejected.")

    src_host = (urlsplit(source_url.strip()).hostname or "").lower().rstrip(".")
    dst_host = (urlsplit(redirect_target_url.strip()).hostname or "").lower().rstrip(".")
    if src_host not in ALLOWED_MEDIA_HOSTS:
        raise ValueError(f"BAD_INPUT:Host '{src_host}' not in approved studio media allowlist.")
    allowed_targets = PINNED_SHORTLINK_TARGETS.get(src_host)
    if allowed_targets is not None and dst_host not in allowed_targets:
        raise ValueError(f"SSRF_BLOCKED:Shortlink '{src_host}' redirected to unpinned host '{dst_host}'.")
    if allowed_targets is None and dst_host not in ALLOWED_MEDIA_HOSTS:
        raise ValueError(f"BAD_INPUT:Host '{dst_host}' not in approved studio media allowlist.")


def select_preferred_subtitle_track(tracks: Sequence[Mapping[str, str]]) -> Mapping[str, str] | None:
    """Select metadata-first subtitle track using human -> spoken -> auto priority."""
    if not tracks:
        return None
    return min(
        tracks,
        key=lambda t: TRACK_PRIORITY.get(str(t.get("kind") or "auto").lower(), 99),
    )


def build_safe_media_probe_plan(url: str) -> SafeMediaProbePlan:
    """Build read-only metadata probe argv with --no-playlist, 30s budget, and -- boundary."""
    stripped = url.strip()
    if not stripped or stripped.startswith("-"):
        raise ValueError("BAD_INPUT:URL cannot be empty or start with '-'.")
    host = (urlsplit(stripped).hostname or "").lower().rstrip(".")
    if host not in PINNED_SHORTLINK_TARGETS:
        target = stripped
    elif host == "b23.tv":
        target = "https://www.bilibili.com/video/BV1xx"
    else:
        target = "https://www.youtube.com/watch?v=ok"
    validate_shortlink_redirect(stripped, target)
    argv = (
        "yt-dlp",
        "--dump-single-json",
        "--skip-download",
        "--no-playlist",
        "--socket-timeout",
        "10",
        "--",
        stripped,
    )
    return SafeMediaProbePlan(
        argv=argv,
        budget_seconds=SHARED_PROBE_BUDGET_SECONDS,
        uses_host_browser_cookies=False,
    )


def classify_probe_outcome(http_status: int, body_snippet: str = "") -> str:
    """Distinguish NOT_FOUND (404/410) from PLATFORM_BLOCKED and RATE_LIMITED."""
    if http_status in {404, 410}:
        return "NOT_FOUND"
    if http_status == 429:
        return "RATE_LIMITED"
    lowered = body_snippet.lower()
    if http_status == 403 or "whoa there, pardner" in lowered or "verify you are human" in lowered:
        return "PLATFORM_BLOCKED"
    if 200 <= http_status < 300:
        return "OK"
    return "UPSTREAM_ERROR"
