# SPDX-License-Identifier: Apache-2.0
"""Clean-room Wave SEG Studio Gate for ChaosCut (Formula v9.3).

Implements:
1. EGM Stage-6 zero-context naive-viewer script comprehension check.
2. EGM read-only script-vs-timeline drift detector (missing, deliberate, unexplained, duplicate, unscripted).
3. Agent-Reach v1.6.3 safe reference-media probe builder (host-pinned SSRF block,
   --ignore-config, --no-cookies-from-browser, --no-playlist, -- flag boundary,
   30s caller-enforced wall-clock budget, human -> spoken -> auto tracks).
"""

from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
import ipaddress
import json
import math
from pathlib import Path
import re
import sys
from typing import Iterable, Mapping, Sequence
from urllib.parse import unquote, urlsplit

_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)
import house_standards  # noqa: E402
from icm_episode_bundle_gate import _read_utf8_nofollow  # noqa: E402

SHARED_PROBE_BUDGET_SECONDS = 30.0
MAX_COLD_OPEN_HOOK_SECONDS = float(house_standards.get("cold_open.min_s"))

DANGLING_CALLBACK_PATTERNS = (
    re.compile(r"\bas (?:we|you) saw earlier\b", re.IGNORECASE),
    re.compile(r"\bas I mentioned\b", re.IGNORECASE),
    re.compile(r"\bin the (?:previous|last) (?:repo|ticket|pr|thread|video)\b", re.IGNORECASE),
    re.compile(r"\bas shown above\b", re.IGNORECASE),
    re.compile(r"زي ما شوفنا|في الفيديو اللي فات|كما ذكرنا"),
)

ACRONYM_TOKEN_RE = re.compile(r"\b[A-Z]{3,6}\b")
COMMON_KNOWN_ACRONYMS = frozenset(
    {
        "API", "CPU", "GPU", "HTML", "HTTP", "HTTPS", "IDE", "JSON", "LLM", "PDF", "RAM", "SDK", "SQL", "URL", "USB",
        "STOP", "FREE", "TEST", "BEST", "FAST", "WAIT", "ZERO", "DONE", "PASS", "FAIL", "WARN", "INFO", "NOTE",
        "SAVE", "OPEN", "NEXT", "BACK", "THIS", "THAT", "WITH", "FROM", "YOUR", "ONLY", "JUST", "REAL", "LIVE",
    }
)

_YOUTUBE_HOSTS = frozenset({"www.youtube.com", "youtube.com", "m.youtube.com", "youtu.be"})
_BILIBILI_HOSTS = frozenset({"www.bilibili.com", "bilibili.com", "m.bilibili.com", "b23.tv"})

PINNED_SHORTLINK_TARGETS: Mapping[str, frozenset[str]] = {
    "b23.tv": frozenset({"www.bilibili.com", "bilibili.com", "m.bilibili.com"}),
    "youtu.be": frozenset({"www.youtube.com", "youtube.com", "m.youtube.com"}),
}

ALLOWED_MEDIA_HOSTS = _YOUTUBE_HOSTS | _BILIBILI_HOSTS

_NAT64_NET = ipaddress.ip_network("64:ff9b::/96")
_SIXTOFOUR_NET = ipaddress.ip_network("2002::/16")
_TEREDO_NET = ipaddress.ip_network("2001::/32")
_INT_OR_OCT_IPV4_RE = re.compile(r"^(?:0x[0-9a-f]+|0[0-7]+|[0-9]+)(?:\.(?:0x[0-9a-f]+|0[0-7]+|[0-9]+)){0,3}$")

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
    category: str  # MISSING_TIMELINE_BEAT | DELIBERATE_DURATION_TRIM | UNEXPLAINED_CAPTION_DRIFT | DUPLICATE_TIMELINE_BEAT | UNSCRIPTED_TIMELINE_BEAT
    detail: str


@dataclass(frozen=True)
class SafeMediaProbePlan:
    argv: tuple[str, ...]
    budget_seconds: float
    uses_host_browser_cookies: bool = False
    requires_hop_by_hop_redirect_validation: bool = True


def _is_valid_time(val: object) -> bool:
    if not isinstance(val, (int, float)) or isinstance(val, bool):
        return False
    try:
        return math.isfinite(val)
    except OverflowError:
        return False


def _validate_range(label: str, start_sec: float, end_sec: float) -> None:
    if not (_is_valid_time(start_sec) and _is_valid_time(end_sec)) or start_sec < 0.0 or end_sec < start_sec:
        raise ValueError(f"BAD_INPUT:Invalid timestamp range for '{label}': {start_sec}..{end_sec}")


def audit_stage6_naive_viewer_comprehension(
    cues: Sequence[ScriptCue],
    *,
    glossary_terms: Iterable[str] = (),
) -> tuple[ComprehensionIssue, ...]:
    """Run EGM Stage-6 comprehension audit using ONLY the standalone script cues."""
    if not cues:
        return (ComprehensionIssue("BLOCKER", "SCRIPT", "EMPTY_SCRIPT", "No script cues supplied."),)

    for cue in cues:
        _validate_range(cue.cue_id, cue.start_sec, cue.end_sec)
    ordered_cues = tuple(sorted(cues, key=lambda c: (c.start_sec, c.end_sec, c.cue_id)))

    issues: list[ComprehensionIssue] = []
    defined_terms = {t for term in glossary_terms if (t := term.strip().upper())} | set(COMMON_KNOWN_ACRONYMS)
    full_opening_hooks = [
        c for c in ordered_cues if 0.0 <= c.start_sec <= MAX_COLD_OPEN_HOOK_SECONDS and c.has_hook_marker
    ]
    if not full_opening_hooks:
        issues.append(
            ComprehensionIssue(
                "BLOCKER",
                ordered_cues[0].cue_id,
                "LATE_OR_MISSING_HOOK",
                f"No explicit cold-open hook within 0..{MAX_COLD_OPEN_HOOK_SECONDS:.1f}s.",
            )
        )

    for cue in ordered_cues:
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
            expanded_inline = bool(re.search(rf"\b(?:[A-Z][A-Za-z0-9-]*\s+){{2,}}\({re.escape(token)}\)", cue.text))
            if token not in defined_terms and not expanded_inline:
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
    if not _is_valid_time(duration_tolerance_sec) or duration_tolerance_sec < 0.0:
        raise ValueError(f"BAD_INPUT:Invalid duration_tolerance_sec: {duration_tolerance_sec}")
    seen_approved_ids: set[str] = set()
    for cue in approved_cues:
        _validate_range(cue.cue_id, cue.start_sec, cue.end_sec)
        if cue.cue_id in seen_approved_ids:
            raise ValueError(f"BAD_INPUT:Duplicate approved cue_id '{cue.cue_id}'.")
        seen_approved_ids.add(cue.cue_id)

    by_id: dict[str, TimelineBeat] = {}
    drifts: list[TimelineDriftRecord] = []
    for beat in timeline_beats:
        _validate_range(beat.cue_id, beat.start_sec, beat.end_sec)
        if beat.cue_id in by_id:
            drifts.append(
                TimelineDriftRecord(
                    beat.cue_id,
                    "DUPLICATE_TIMELINE_BEAT",
                    f"Duplicate timeline beat cue_id '{beat.cue_id}'.",
                )
            )
            continue
        by_id[beat.cue_id] = beat

    approved_ids = {cue.cue_id for cue in approved_cues}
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
        start_shifted = abs(cue.start_sec - beat.start_sec) > duration_tolerance_sec
        if norm_cue == norm_beat and dur_changed and not start_shifted and beat.deliberate_note.strip():
            drifts.append(
                TimelineDriftRecord(
                    cue.cue_id,
                    "DELIBERATE_DURATION_TRIM",
                    f"Duration changed ({cue_dur:.2f}s -> {beat_dur:.2f}s): {beat.deliberate_note.strip()}",
                )
            )
        elif norm_cue != norm_beat or dur_changed or start_shifted:
            drifts.append(
                TimelineDriftRecord(
                    cue.cue_id,
                    "UNEXPLAINED_CAPTION_DRIFT",
                    f"Timeline text/timing drifted from approved script cue '{cue.cue_id}'.",
                )
            )

    for beat_id in by_id:
        if beat_id not in approved_ids:
            drifts.append(
                TimelineDriftRecord(
                    beat_id,
                    "UNSCRIPTED_TIMELINE_BEAT",
                    f"Timeline beat '{beat_id}' is absent from approved script cues.",
                )
            )
    return tuple(drifts)


def _strip_single_trailing_dot(host: str) -> str:
    if host.endswith(".."):
        return ""
    return host[:-1] if host.endswith(".") else host


def _is_forbidden_ip_or_local_host(host: str) -> bool:
    lowered = _strip_single_trailing_dot(host.lower().strip("[]"))
    if "%" in lowered:
        return True
    if (
        not lowered
        or lowered in {"localhost", "0.0.0.0"}
        or lowered.endswith(".local")
        or lowered.endswith(".localdomain")
        or lowered.endswith(".internal")
    ):
        return True
    try:
        ip = ipaddress.ip_address(lowered)
    except ValueError:
        return bool(_INT_OR_OCT_IPV4_RE.match(lowered))
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None:
            ip = ip.ipv4_mapped
        elif ip in _NAT64_NET or ip in _SIXTOFOUR_NET or ip in _TEREDO_NET:
            return True
    return (
        not ip.is_global
        or ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def _decode_path_bounded(path: str) -> str:
    cur = path
    for _ in range(5):
        nxt = unquote(cur)
        if nxt == cur:
            return cur
        cur = nxt
    if unquote(cur) != cur:
        raise ValueError("BAD_INPUT:Excessive percent-encoding in URL path.")
    return cur


def _is_open_redirect_path(decoded_path: str) -> bool:
    segments = [seg.split(";", 1)[0].lower() for seg in decoded_path.split("/")]
    normalized = [seg for seg in segments if seg and seg != "."]
    return bool(normalized) and normalized[0] == "redirect"


def _same_media_family(src_host: str, dst_host: str) -> bool:
    if src_host in _YOUTUBE_HOSTS:
        return dst_host in _YOUTUBE_HOSTS
    if src_host in _BILIBILI_HOSTS:
        return dst_host in _BILIBILI_HOSTS
    return False


def validate_shortlink_redirect(source_url: str, redirect_target_url: str) -> None:
    """Host-pinned short-link validator (blocks file://, traversal, open redirects, and SSRF IPs)."""
    hosts: list[str] = []
    for candidate in (source_url, redirect_target_url):
        raw = candidate.strip()
        if not raw or any(ord(ch) < 0x20 or 0x7F <= ord(ch) <= 0x9F or ch.isspace() for ch in raw):
            raise ValueError("BAD_INPUT:Control characters or internal whitespace rejected in media URL.")
        try:
            parsed = urlsplit(raw)
            host_raw = parsed.hostname
        except ValueError as exc:
            raise ValueError("BAD_INPUT:Malformed media URL.") from exc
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
        host = _strip_single_trailing_dot((host_raw or "").lower())
        if not host or _is_forbidden_ip_or_local_host(host):
            raise ValueError(f"SSRF_BLOCKED:Host '{host}' is private, loopback, or invalid.")
        decoded_path = _decode_path_bounded(parsed.path)
        if any(ord(ch) < 0x20 or 0x7F <= ord(ch) <= 0x9F for ch in decoded_path):
            raise ValueError("BAD_INPUT:Encoded control characters rejected in URL path.")
        if "\\" in decoded_path or ".." in decoded_path.split("/"):
            raise ValueError("BAD_INPUT:Dot-segment or backslash path traversal rejected.")
        if _is_open_redirect_path(decoded_path):
            raise ValueError("SSRF_BLOCKED:Open-redirect endpoint rejected.")
        hosts.append(host)

    src_host, dst_host = hosts
    if src_host not in ALLOWED_MEDIA_HOSTS:
        raise ValueError(f"BAD_INPUT:Host '{src_host}' not in approved studio media allowlist.")
    allowed_targets = PINNED_SHORTLINK_TARGETS.get(src_host)
    if allowed_targets is not None and dst_host not in allowed_targets:
        raise ValueError(f"SSRF_BLOCKED:Shortlink '{src_host}' redirected to unpinned host '{dst_host}'.")
    if allowed_targets is None and (dst_host not in ALLOWED_MEDIA_HOSTS or not _same_media_family(src_host, dst_host)):
        raise ValueError(f"SSRF_BLOCKED:Redirect target '{dst_host}' outside source host family '{src_host}'.")


def select_preferred_subtitle_track(
    tracks: Sequence[Mapping[str, str]],
    *,
    preferred_lang: str | None = None,
) -> Mapping[str, str] | None:
    """Select metadata-first subtitle track using language match then human -> spoken -> auto priority."""
    if not tracks:
        return None
    want = preferred_lang.strip().lower().replace("_", "-") if preferred_lang else None
    want_base = want.split("-", 1)[0] if want else None

    def _key(track: Mapping[str, str]) -> tuple[int, int]:
        lang = str(track.get("lang") or "").strip().lower().replace("_", "-")
        lang_base = lang.split("-", 1)[0] if lang else ""
        if want is None:
            lang_rank = 0
        elif lang == want:
            lang_rank = 0
        elif want_base and lang_base == want_base:
            lang_rank = 1
        else:
            lang_rank = 2
        raw_kind = track.get("kind")
        kind = str(raw_kind).strip().lower() if raw_kind is not None and str(raw_kind).strip() else "auto"
        return (lang_rank, TRACK_PRIORITY.get(kind, 99))

    return min(tracks, key=_key)


def build_safe_media_probe_plan(url: str) -> SafeMediaProbePlan:
    """Build hardened read-only metadata probe argv.

    Callers MUST enforce `timeout=plan.budget_seconds` in subprocess execution and validate
    real short-link HTTP redirect hops through `validate_shortlink_redirect` before invoking yt-dlp.
    """
    stripped = url.strip()
    if not stripped or stripped.startswith("-"):
        raise ValueError("BAD_INPUT:URL cannot be empty or start with '-'.")
    try:
        host = _strip_single_trailing_dot((urlsplit(stripped).hostname or "").lower())
    except ValueError as exc:
        raise ValueError("BAD_INPUT:Malformed media URL.") from exc
    if host not in PINNED_SHORTLINK_TARGETS:
        target = stripped
    elif host == "b23.tv":
        target = "https://www.bilibili.com/video/BV1xx"
    else:
        target = "https://www.youtube.com/watch?v=ok"
    validate_shortlink_redirect(stripped, target)
    argv = (
        "yt-dlp",
        "--ignore-config",
        "--no-cookies-from-browser",
        "--no-cache-dir",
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
        requires_hop_by_hop_redirect_validation=True,
    )


def classify_probe_outcome(http_status: int, body_snippet: str = "") -> str:
    """Distinguish NOT_FOUND (404/410) from PLATFORM_BLOCKED and RATE_LIMITED."""
    if http_status in {404, 410}:
        return "NOT_FOUND"
    if http_status == 429:
        return "RATE_LIMITED"
    lowered = body_snippet.lower()
    stripped = body_snippet.lstrip()
    looks_json = stripped.startswith("{") or stripped.startswith("[")
    if http_status == 403:
        return "PLATFORM_BLOCKED"
    if ("whoa there, pardner" in lowered or "verify you are human" in lowered) and (
        http_status == 503 or not looks_json
    ):
        return "PLATFORM_BLOCKED"
    if 200 <= http_status < 300:
        return "OK"
    return "UPSTREAM_ERROR"


EXIT_PASS = 0
EXIT_FAIL = 1
EXIT_USAGE = 2


class _TargetReadError(ValueError):
    """Fail-closed target read error (symlink, missing, non-regular, oversized, invalid UTF-8)."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(f"{code}: {message}")


def _reject_json_constant(token: str) -> None:
    raise ValueError(f"BAD_INPUT:Non-standard JSON constant rejected: {token}")


def _no_duplicate_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    out: dict[str, object] = {}
    for key, val in pairs:
        if key in out:
            raise ValueError(f"BAD_INPUT:Duplicate JSON key rejected: {key!r}")
        out[key] = val
    return out


def _read_json_list(path: Path, label: str) -> list[object]:
    text, err = _read_utf8_nofollow(path)
    if err is not None:
        raise _TargetReadError(err, f"Cannot safely read {label} JSON file: {path}")
    assert text is not None
    data = json.loads(text, parse_constant=_reject_json_constant, object_pairs_hook=_no_duplicate_keys)
    if not isinstance(data, list):
        raise ValueError(f"BAD_INPUT:{label} JSON must be a list.")
    return data


def _require_str(item: dict[str, object], key: str, label: str) -> str:
    val = item.get(key)
    if not isinstance(val, str):
        raise ValueError(f"BAD_INPUT:{label}.{key} must be a string.")
    return val


def _require_num(item: dict[str, object], key: str, label: str) -> float:
    val = item.get(key)
    if not _is_valid_time(val):
        raise ValueError(f"BAD_INPUT:{label}.{key} must be a finite number.")
    return float(val)


def _parse_cues(raw: list[object]) -> list[ScriptCue]:
    cues: list[ScriptCue] = []
    for idx, entry in enumerate(raw):
        if not isinstance(entry, dict):
            raise ValueError(f"BAD_INPUT:cues[{idx}] must be an object.")
        hook = entry.get("has_hook_marker", False)
        if not isinstance(hook, bool):
            raise ValueError(f"BAD_INPUT:cues[{idx}].has_hook_marker must be a boolean.")
        cues.append(
            ScriptCue(
                cue_id=_require_str(entry, "cue_id", f"cues[{idx}]"),
                start_sec=_require_num(entry, "start_sec", f"cues[{idx}]"),
                end_sec=_require_num(entry, "end_sec", f"cues[{idx}]"),
                text=_require_str(entry, "text", f"cues[{idx}]"),
                has_hook_marker=hook,
            )
        )
    return cues


def _parse_beats(raw: list[object]) -> list[TimelineBeat]:
    beats: list[TimelineBeat] = []
    for idx, entry in enumerate(raw):
        if not isinstance(entry, dict):
            raise ValueError(f"BAD_INPUT:beats[{idx}] must be an object.")
        note = entry.get("deliberate_note", "")
        if not isinstance(note, str):
            raise ValueError(f"BAD_INPUT:beats[{idx}].deliberate_note must be a string.")
        beats.append(
            TimelineBeat(
                cue_id=_require_str(entry, "cue_id", f"beats[{idx}]"),
                start_sec=_require_num(entry, "start_sec", f"beats[{idx}]"),
                end_sec=_require_num(entry, "end_sec", f"beats[{idx}]"),
                caption_text=_require_str(entry, "caption_text", f"beats[{idx}]"),
                deliberate_note=note,
            )
        )
    return beats


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="ChaosCut Wave SEG Studio Comprehension & Safe Probe CLI.")
    sub = parser.add_subparsers(dest="command", required=True)

    p_audit = sub.add_parser("audit-comprehension", help="Audit standalone script cues for naive-viewer comprehension.")
    p_audit.add_argument("--cues", required=True)
    p_audit.add_argument("--glossary-term", action="append", default=[])

    p_drift = sub.add_parser("drift-report", help="Compare approved script cues against timeline beats.")
    p_drift.add_argument("--cues", required=True)
    p_drift.add_argument("--beats", required=True)
    p_drift.add_argument("--duration-tolerance-sec", type=float, default=0.35)

    p_probe = sub.add_parser("probe-plan", help="Build a hardened read-only yt-dlp metadata probe plan.")
    p_probe.add_argument("--url", required=True)

    p_redir = sub.add_parser("validate-redirect", help="Validate a short-link redirect against host pins and SSRF rules.")
    p_redir.add_argument("--source-url", required=True)
    p_redir.add_argument("--target-url", required=True)

    args = parser.parse_args(argv)
    try:
        if args.command == "audit-comprehension":
            cues = _parse_cues(_read_json_list(Path(args.cues), "cues"))
            issues = audit_stage6_naive_viewer_comprehension(cues, glossary_terms=args.glossary_term)
            ok = not any(issue.severity in ("BLOCKER", "MAJOR") for issue in issues)
            print(json.dumps({"ok": ok, "issues": [asdict(i) for i in issues]}))
            return EXIT_PASS if ok else EXIT_FAIL

        if args.command == "drift-report":
            cues = _parse_cues(_read_json_list(Path(args.cues), "cues"))
            beats = _parse_beats(_read_json_list(Path(args.beats), "beats"))
            drifts = detect_script_timeline_drift(
                cues,
                beats,
                duration_tolerance_sec=args.duration_tolerance_sec,
            )
            ok = all(d.category == "DELIBERATE_DURATION_TRIM" for d in drifts)
            print(json.dumps({"ok": ok, "drifts": [asdict(d) for d in drifts]}))
            return EXIT_PASS if ok else EXIT_FAIL

        if args.command == "probe-plan":
            plan = build_safe_media_probe_plan(args.url)
            print(json.dumps({"ok": True, **asdict(plan)}))
            return EXIT_PASS

        validate_shortlink_redirect(args.source_url, args.target_url)
        print(json.dumps({"ok": True}))
        return EXIT_PASS
    except _TargetReadError as exc:
        print(json.dumps({"ok": False, "code": exc.code, "error": str(exc)}))
        return EXIT_FAIL
    except OSError as exc:
        print(json.dumps({"ok": False, "code": "IO_ERROR", "error": str(exc)}), file=sys.stderr)
        return EXIT_FAIL
    except ValueError as exc:
        msg = str(exc)
        if msg.startswith(("SSRF_BLOCKED:", "BAD_INPUT:")) and args.command in ("probe-plan", "validate-redirect"):
            print(json.dumps({"ok": False, "error": msg}))
            return EXIT_FAIL
        print(f"ERROR: {msg}", file=sys.stderr)
        return EXIT_USAGE
    except (TypeError, RecursionError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return EXIT_USAGE


if __name__ == "__main__":
    raise SystemExit(main())
