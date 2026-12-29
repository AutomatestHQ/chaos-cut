#!/usr/bin/env python3
"""verify_models.py NAME FILE [NAME FILE ...] | --list | --audit-manifest: check downloaded model files against shared/models-manifest.json (SHA256).
Exit non-zero on any mismatch or policy failure; never run a model whose hash or license fails verification."""
from __future__ import annotations

import argparse
import hashlib
import hmac
import ipaddress
import json
import os
import re
import stat
import sys
import unicodedata
from pathlib import Path
from typing import Any, Iterable
from urllib.parse import urlsplit

MANIFEST = Path(__file__).resolve().parents[1] / "models-manifest.json"
DEFAULT_ALLOWLIST = Path(__file__).resolve().parents[1] / "model-weights-allowlist.json"
HEX_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
HEX_COMMIT_RE = re.compile(r"^[0-9a-f]{40}$")
PICKLE_EXTENSIONS = frozenset({".bin", ".pth", ".ckpt", ".pkl", ".pt"})
DEFAULT_ALLOWED_SPDX = frozenset({"MIT", "Apache-2.0", "BSD-2-Clause", "BSD-3-Clause", "ISC"})

_CONFUSABLES = str.maketrans({
    # Cyrillic uppercase
    "\u0410": "A", "\u0412": "B", "\u0421": "C", "\u0415": "E", "\u041d": "H",
    "\u0406": "I", "\u0408": "J", "\u041a": "K", "\u041c": "M", "\u041e": "O",
    "\u0420": "P", "\u0405": "S", "\u0422": "T", "\u0425": "X", "\u04ae": "Y",
    # Cyrillic lowercase
    "\u0430": "a", "\u0432": "b", "\u0441": "c", "\u0435": "e", "\u043d": "h",
    "\u0456": "i", "\u0458": "j", "\u043a": "k", "\u043c": "m", "\u043e": "o",
    "\u0440": "p", "\u0455": "s", "\u0442": "t", "\u0445": "x", "\u0443": "y",
    # Greek uppercase/lowercase
    "\u0391": "A", "\u0392": "B", "\u0395": "E", "\u0396": "Z", "\u0397": "H",
    "\u0399": "I", "\u039a": "K", "\u039c": "M", "\u039d": "N", "\u039f": "O",
    "\u03a1": "P", "\u03a4": "T", "\u03a5": "Y", "\u03a7": "X",
    "\u03b1": "a", "\u03b5": "e", "\u03b9": "i", "\u03ba": "k", "\u03bc": "m",
    "\u03bd": "n", "\u03bf": "o", "\u03c1": "p", "\u03c4": "t", "\u03c5": "y",
    "\u03c7": "x",
    # Dash variants
    "\u2010": "-", "\u2011": "-", "\u2012": "-", "\u2013": "-", "\u2014": "-",
    "\u2015": "-", "\u2212": "-", "\ufe58": "-", "\ufe63": "-", "\uff0d": "-",
})
_FORBIDDEN_SPDX_RE = re.compile(
    r"(?i)(?:"
    r"cc[\s_-]*by[\s_-]*nc|cc[\s_-]*by[\s_-]*nd|"
    r"\b(?:nc|nd)\b|"
    r"\b(?:a?gpl|lgpl)(?:v?\d+(?:\.\d+)*)?(?:[-_a-z0-9.]*)?\b|"
    r"non[- ]?commercial|noncommercial|"
    r"proprietary|community|unverified|"
    r"all[- ]?rights[- ]?reserved|research[- ]?only|"
    r"dinov3|dino\s+license|prosperity|fish[- ]?audio"
    r")"
)
_SPDX_TOKEN_RE = re.compile(r"\(|\)|[^\s()]+")
_SAFE_URL_BLOCKED_HOSTS = frozenset({"localhost", "metadata.google.internal", "metadata"})
_NON_CANON_IPV4_RE = re.compile(r"^(?:0x[0-9a-f]+|\d+)(?:\.(?:0x[0-9a-f]+|\d+)){0,3}$", re.IGNORECASE)
_ASCII_LABEL_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")


def _ip_is_forbidden(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None and _ip_is_forbidden(ip.ipv4_mapped):
            return True
        if ip.sixtofour is not None and _ip_is_forbidden(ip.sixtofour):
            return True
        if ip.teredo is not None:
            server, client = ip.teredo
            if _ip_is_forbidden(server) or _ip_is_forbidden(client):
                return True
    return bool(
        (not ip.is_global)
        or ip.is_loopback
        or ip.is_private
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def validate_safe_remote_url(url: str) -> str:
    """Validate that a remote asset/model URL uses https:// and cannot reach local/private/metadata targets."""
    if not isinstance(url, str):
        raise ValueError("URL_MUST_BE_STR")
    s = url.strip()
    if not s or "\\" in s or any(ch.isspace() or ord(ch) < 0x20 or ord(ch) == 0x7F for ch in s):
        raise ValueError(f"URL_INVALID_CHARS: {url!r}")
    try:
        parsed = urlsplit(s)
        _ = parsed.port
    except ValueError as exc:
        raise ValueError(f"URL_MALFORMED: {url!r}: {exc}") from exc
    if parsed.scheme.lower() != "https":
        raise ValueError(f"URL_SCHEME_FORBIDDEN: {parsed.scheme!r} (https required)")
    if parsed.username is not None or parsed.password is not None or "@" in parsed.netloc:
        raise ValueError("URL_CREDENTIALS_FORBIDDEN")
    raw_host = parsed.hostname or ""
    if "%" in raw_host or "%" in parsed.netloc.split("/", 1)[0]:
        raise ValueError(f"URL_HOST_PERCENT_FORBIDDEN: {raw_host!r}")
    host = raw_host.strip().lower().rstrip(".")
    if not host:
        raise ValueError("URL_HOST_MISSING")
    if (
        host in _SAFE_URL_BLOCKED_HOSTS
        or host.endswith(".localhost")
        or host.endswith(".internal")
        or host.endswith(".local")
    ):
        raise ValueError(f"URL_HOST_FORBIDDEN: {host!r}")
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        if _NON_CANON_IPV4_RE.match(host):
            raise ValueError(f"URL_NON_CANONICAL_IP_FORBIDDEN: {host!r}")
        if "." not in host or len(host) > 253:
            raise ValueError(f"URL_HOST_INVALID: {host!r}")
        labels = host.split(".")
        if any(not _ASCII_LABEL_RE.match(lbl) for lbl in labels):
            raise ValueError(f"URL_HOST_LABEL_INVALID: {host!r}")
    else:
        if _ip_is_forbidden(ip):
            raise ValueError(f"URL_IP_FORBIDDEN: {host!r}")
    return s


def open_regular_nofollow(path: Path | str) -> tuple[Any, os.stat_result]:
    """Open a regular file without following a trailing symlink (O_NOFOLLOW + fstat S_ISREG)."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(os.fspath(path), flags)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise OSError(f"not a regular file: {path}")
        return os.fdopen(fd, "rb"), st
    except BaseException:
        os.close(fd)
        raise


def sha256_regular_nofollow(path: Path | str) -> tuple[str, os.stat_result]:
    fh, st = open_regular_nofollow(path)
    h = hashlib.sha256()
    with fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest(), st


def normalize_spdx(expr: str) -> str:
    """NFKC-normalize SPDX string, strip invisible/control chars, and fold confusable homoglyphs."""
    nfkc = unicodedata.normalize("NFKC", expr)
    cleaned = "".join(
        ch for ch in nfkc
        if unicodedata.category(ch) not in ("Cf", "Cc")
    )
    folded = cleaned.translate(_CONFUSABLES)
    return re.sub(r"\s+", " ", folded).strip()


def is_valid_sha256(digest: Any) -> bool:
    """Return True iff digest is a 64-character hexadecimal SHA-256 string."""
    return isinstance(digest, str) and bool(HEX_SHA256_RE.match(digest.strip().lower()))


def is_valid_commit_sha(rev: Any) -> bool:
    """Return True iff rev is a 40-character hexadecimal git commit SHA."""
    return isinstance(rev, str) and bool(HEX_COMMIT_RE.match(rev.strip().lower()))


def has_forbidden_spdx_token(expr: Any) -> bool:
    """Return True if normalized SPDX/license text carries any forbidden non-commercial/copyleft marker."""
    if not isinstance(expr, str):
        return True
    norm = normalize_spdx(expr)
    return not norm or bool(_FORBIDDEN_SPDX_RE.search(norm))


def is_commercial_safe_spdx(expr: Any, allowed_spdx: Iterable[str] = DEFAULT_ALLOWED_SPDX) -> bool:
    """Parse simple/compound SPDX OR/AND expressions fail-closed against commercial-safe allowlist."""
    if not isinstance(expr, str):
        return False
    norm = normalize_spdx(expr)
    if not norm or _FORBIDDEN_SPDX_RE.search(norm):
        return False
    allowed_lc = {normalize_spdx(x).lower() for x in allowed_spdx if isinstance(x, str) and x.strip()}
    if not allowed_lc:
        return False
    tokens = _SPDX_TOKEN_RE.findall(norm)
    if not tokens:
        return False
    # Shunting-style grammar check: operand ( (OR|AND) operand )* with balanced parens
    expect_operand = True
    depth = 0
    saw_id = False
    for tok in tokens:
        if tok == "(":
            if not expect_operand:
                return False
            depth += 1
            continue
        if tok == ")":
            if expect_operand or depth == 0:
                return False
            depth -= 1
            continue
        up = tok.upper()
        if up in ("OR", "AND"):
            if expect_operand:
                return False
            expect_operand = True
            continue
        if not expect_operand:
            return False
        if tok.lower() not in allowed_lc:
            return False
        saw_id = True
        expect_operand = False
    return saw_id and not expect_operand and depth == 0


def sha256(path: Path) -> str:
    digest, _ = sha256_regular_nofollow(path)
    return digest


def _load_manifest(manifest_path: Path) -> tuple[dict[str, Any] | None, str]:
    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return None, f"manifest unreadable ({manifest_path}): {exc}"
    if not isinstance(data, dict) or not isinstance(data.get("models"), dict):
        return None, f"manifest malformed ({manifest_path}): missing 'models' object"
    return data, ""


def _is_pickle_path(name_or_path: str) -> bool:
    low = name_or_path.strip().lower()
    return any(low.endswith(ext) for ext in PICKLE_EXTENSIONS)


_LICENSE_FIELDS = (
    "license", "licence", "weights_license", "weights_licence",
    "code_license", "code_licence", "tokenizer_license", "tokenizer_licence", "spdx",
)


def _check_entry_licenses(name: str, entry: dict[str, Any]) -> list[str]:
    present = [(k, entry[k]) for k in _LICENSE_FIELDS if k in entry and entry[k] is not None]
    if not present:
        return [f"{name}: missing license declaration"]
    errs: list[str] = []
    for key, val in present:
        if not is_commercial_safe_spdx(val):
            errs.append(f"{name}: disallowed or invalid {key}={val!r}")
    return errs


def _load_allowlist_maps(allowlist_path: Path) -> tuple[dict[str, str], dict[str, dict[str, Any]], str]:
    try:
        al = json.loads(allowlist_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return {}, {}, f"allowlist unreadable ({allowlist_path}): {exc}"
    if not isinstance(al, dict):
        return {}, {}, f"allowlist malformed ({allowlist_path}): root must be an object"
    blocked_lc: dict[str, str] = {}
    allowed_lc: dict[str, dict[str, Any]] = {}
    for k, v in (al.get("blocked") or {}).items():
        blocked_lc[str(k).strip().lower()] = str(v)
    for k, v in (al.get("allowed") or {}).items():
        if isinstance(v, dict):
            allowed_lc[str(k).strip().lower()] = v
    return blocked_lc, allowed_lc, ""


def _entry_blocked_reason(name: str, entry: dict[str, Any], blocked_lc: dict[str, str]) -> str | None:
    if not blocked_lc:
        return None
    candidates: list[str] = [name.strip().lower()]
    repo = entry.get("repo")
    if isinstance(repo, str) and repo.strip():
        candidates.append(repo.strip().lower())
    url = entry.get("url")
    if isinstance(url, str) and url.strip():
        try:
            segs = [s.strip().lower() for s in urlsplit(url.strip()).path.split("/") if s.strip()]
        except ValueError:
            segs = []
        candidates.extend(segs)
        for i in range(len(segs) - 1):
            candidates.append(f"{segs[i]}/{segs[i + 1]}")
    for cand in candidates:
        if cand in blocked_lc:
            return f"matched blocked entry {cand!r}: {blocked_lc[cand]}"
    return None


def verify_file(
    name: str,
    file_path: Path | str,
    *,
    manifest_path: Path = MANIFEST,
    allowlist_path: Path | None = DEFAULT_ALLOWLIST,
    allow_legacy_pickle: bool = False,
) -> tuple[bool, str]:
    """Verify a local model file against models-manifest.json fail-closed."""
    data, err = _load_manifest(manifest_path)
    if data is None:
        return False, err
    entry = data["models"].get(name)
    if not isinstance(entry, dict):
        return False, f"unknown model {name!r}"

    if allowlist_path is not None and (allowlist_path != DEFAULT_ALLOWLIST or allowlist_path.is_file()):
        blocked_lc, _allowed_lc, al_err = _load_allowlist_maps(allowlist_path)
        if al_err:
            return False, al_err
        breason = _entry_blocked_reason(name, entry, blocked_lc)
        if breason:
            return False, f"model {name!r} is hard-blocked by allowlist ({breason})"

    if entry.get("commercial_outputs_ok") is False:
        return False, f"model {name!r} marked commercial_outputs_ok=false"
    lic_errs = _check_entry_licenses(name, entry)
    if lic_errs:
        return False, "; ".join(lic_errs)

    want_sha = entry.get("sha256")
    if not is_valid_sha256(want_sha):
        return False, f"model {name!r} has missing or invalid sha256 {want_sha!r}"

    p = Path(file_path)
    declared_file = str(entry.get("file") or "")
    is_pickle = bool(entry.get("pickle_format")) or _is_pickle_path(p.name) or _is_pickle_path(declared_file)
    if is_pickle and not allow_legacy_pickle:
        return False, f"refusing legacy pickle weight format for {name!r} ({p.name})"

    want_bytes = entry.get("bytes")
    if want_bytes is not None:
        if isinstance(want_bytes, bool) or not isinstance(want_bytes, int) or want_bytes < 0:
            return False, f"model {name!r} has invalid bytes field {want_bytes!r}"

    try:
        got_sha, st = sha256_regular_nofollow(p)
    except OSError as exc:
        if p.is_symlink():
            return False, f"refusing symlink weight file: {p}"
        return False, f"weight file unavailable ({p}): {exc}"

    if want_bytes is not None and st.st_size != want_bytes:
        return False, f"size mismatch for {name!r}: got {st.st_size}, expected {want_bytes}"
    if not hmac.compare_digest(got_sha.lower(), str(want_sha).strip().lower()):
        return False, f"sha256 mismatch for {name!r}: got {got_sha}, expected {want_sha}"
    return True, f"OK   {name} {p}"


def audit_manifest(
    manifest_path: Path = MANIFEST,
    allowlist_path: Path | None = None,
    *,
    strict_pins: bool = False,
) -> list[str]:
    """Audit models-manifest.json (and optionally cross-check allowlist)."""
    data, err = _load_manifest(manifest_path)
    if data is None:
        return [err]
    models = data["models"]
    if not models:
        return ["manifest 'models' object is empty"]

    blocked_lc: dict[str, str] = {}
    allowed_lc: dict[str, dict[str, Any]] = {}
    if allowlist_path is not None:
        blocked_lc, allowed_lc, al_err = _load_allowlist_maps(allowlist_path)
        if al_err:
            return [al_err]

    errors: list[str] = []
    for name, entry in models.items():
        if not isinstance(entry, dict):
            errors.append(f"{name}: entry must be an object")
            continue
        if not is_valid_sha256(entry.get("sha256")):
            errors.append(f"{name}: missing or invalid 64-hex sha256 ({entry.get('sha256')!r})")
        bval = entry.get("bytes")
        if bval is not None and (isinstance(bval, bool) or not isinstance(bval, int) or bval < 0):
            errors.append(f"{name}: invalid bytes value {bval!r}")
        if entry.get("commercial_outputs_ok") is False:
            errors.append(f"{name}: commercial_outputs_ok is false")
        errors.extend(_check_entry_licenses(name, entry))
        url = entry.get("url")
        if url is not None:
            try:
                validate_safe_remote_url(url)
            except ValueError as exc:
                errors.append(f"{name}: unsafe URL ({url!r}): {exc}")
        breason = _entry_blocked_reason(name, entry, blocked_lc)
        if breason:
            errors.append(f"{name}: hard-blocked by allowlist ({breason})")
        repo = entry.get("repo")
        rev = entry.get("revision")
        if rev is not None and not is_valid_commit_sha(rev):
            errors.append(f"{name}: invalid 40-hex commit revision {rev!r}")
        if strict_pins and repo is not None and not is_valid_commit_sha(rev):
            errors.append(f"{name}: strict pin requires 40-hex commit revision for repo {repo!r}")
        if isinstance(repo, str) and repo.strip():
            rkey = repo.strip().lower()
            if strict_pins and rkey in allowed_lc:
                pin = allowed_lc[rkey].get("pinned_revision")
                if not is_valid_commit_sha(pin):
                    errors.append(f"{name}: allowlist entry for {repo!r} lacks 40-hex pinned_revision ({pin!r})")
    return errors


def main(argv: list[str] | None = None) -> int:
    raw = list(sys.argv[1:] if argv is None else argv)
    if not raw or raw[0] == "--list":
        manifest_path = MANIFEST
        if len(raw) >= 3 and raw[1] == "--manifest":
            manifest_path = Path(raw[2])
        data, err = _load_manifest(manifest_path)
        if data is None:
            print(f"FAIL {err}", file=sys.stderr)
            return 1
        for k, v in data["models"].items():
            if isinstance(v, dict):
                print(k, v.get("sha256", ""), v.get("license", ""))
        return 0

    if "--audit-manifest" in raw:
        ap = argparse.ArgumentParser(description=__doc__)
        ap.add_argument("--audit-manifest", action="store_true")
        ap.add_argument("--manifest", type=Path, default=MANIFEST)
        ap.add_argument("--allowlist", type=Path, default=None)
        ap.add_argument("--strict-pins", action="store_true")
        args = ap.parse_args(raw)
        errs = audit_manifest(args.manifest, args.allowlist, strict_pins=args.strict_pins)
        if errs:
            for e in errs:
                print(f"FAIL {e}", file=sys.stderr)
            return 1
        print(f"OK   manifest audit passed ({args.manifest})")
        return 0

    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--manifest", type=Path, default=MANIFEST)
    ap.add_argument("--allow-legacy-pickle", action="store_true")
    ap.add_argument("pairs", nargs="*", help="NAME FILE [NAME FILE ...]")
    args = ap.parse_args(raw)
    if not args.pairs or len(args.pairs) % 2:
        print(__doc__, file=sys.stderr)
        return 2
    bad = 0
    for name, file in zip(args.pairs[::2], args.pairs[1::2]):
        ok, msg = verify_file(name, Path(file), manifest_path=args.manifest, allow_legacy_pickle=args.allow_legacy_pickle)
        print(msg if ok else f"FAIL {msg}", file=sys.stdout if ok else sys.stderr)
        if not ok:
            bad = 1
    return bad


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
