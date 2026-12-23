#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Keyless-by-default B-roll fetch adapters (#58):
  1. own_cards  (local deterministic brand motion card via Pillow + ffmpeg; zero network/keys)
  2. wikimedia  (Wikimedia Commons API, PD/CC0/CC-BY/CC-BY-SA only, no NC/ND)
  3. nasa       (NASA Images API, Public Domain)
  4. pexels     (optional, requires PEXELS_API_KEY env var)
  5. pixabay    (optional, requires PIXABAY_API_KEY env var)
"""
from __future__ import annotations

import csv
import dataclasses
import datetime as dt
import hashlib
import json
import os
import re
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable, Iterable

from PIL import Image, ImageDraw, ImageFont

try:
    from .broll_conform import MAX_CLIP_S, conform_broll_clip
    from .broll_frame_check import (
        IMAGE_EXTS,
        _broll_defaults,
        candidate_key,
        check_frame_clean,
        check_window_length,
        load_rejected_keys,
        precheck_broll_candidate,
        record_rejected_candidate,
    )
except ImportError:
    from broll_conform import MAX_CLIP_S, conform_broll_clip  # type: ignore[no-redef]
    from broll_frame_check import (  # type: ignore[no-redef]
        IMAGE_EXTS,
        _broll_defaults,
        candidate_key,
        check_frame_clean,
        check_window_length,
        load_rejected_keys,
        precheck_broll_candidate,
        record_rejected_candidate,
    )

DEFAULT_LICENCE_FILTER = ("Public Domain", "PD", "CC0", "CC BY", "CC BY-SA")
_REFUSED_LICENCE_RE = re.compile(r"(^|[\s-])(nc|nd)([\s-]|$)", re.I)
_ALLOWED_LICENCE_RE = re.compile(r"^(public domain|pd[- ]?|pdm|cc0|cc[ -]by([ -]\d(\.\d)?)?|cc[ -]by[ -]sa([ -]\d(\.\d)?)?|own[- ]work)", re.I)
_USER_AGENT = "video-producer-broll-fetch/1.0 (Automatest; commercial-safe)"


@dataclasses.dataclass
class FetchResult:
    file: Path
    adapter: str
    licence_row: dict[str, Any]
    frame_check: dict[str, Any]


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _slug(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return s[:48] or "clip"


def _licence_allowed(licence: str, licence_filter: Iterable[str] | None) -> bool:
    lic = licence.strip()
    if not lic or _REFUSED_LICENCE_RE.search(lic):
        return False
    if not _ALLOWED_LICENCE_RE.match(lic):
        return False
    if licence_filter is None:
        return True
    fl = [f.lower() for f in licence_filter]
    low = lic.lower()
    return any(low.startswith(f) or f in low for f in fl)


def _http_get_json(url: str, headers: dict[str, str] | None = None, timeout: float = 10.0) -> dict[str, Any]:
    req = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT, **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _http_download(url: str, dest: Path, headers: dict[str, str] | None = None, timeout: float = 20.0) -> Path:
    req = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT, **(headers or {})})
    dest.parent.mkdir(parents=True, exist_ok=True)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        dest.write_bytes(resp.read())
    return dest


def _render_own_motion_card(query: str, dest_png: Path) -> Path:
    """Deterministic brand motion-card still (Automatest Night Navy + clean typography; no external assets)."""
    dest_png.parent.mkdir(parents=True, exist_ok=True)
    w, h = 1920, 1080
    im = Image.new("RGB", (w, h), (0, 38, 63))
    draw = ImageDraw.Draw(im)
    # Subtle full-frame gradient & clean geometric bands (no corner marks)
    for y in range(0, h, 4):
        shade = int(38 + (y / h) * 26)
        draw.rectangle([(0, y), (w, y + 4)], fill=(0, shade, min(255, shade + 28)))
    for x in range(160, w, 160):
        draw.line([(x, 0), (x, h)], fill=(10, 68, 104), width=1)
    for y in range(160, h, 160):
        draw.line([(0, y), (w, y)], fill=(10, 68, 104), width=1)
    # Central accent rule and title
    draw.rectangle([(360, 470), (1560, 474)], fill=(0, 148, 224))
    font = ImageFont.load_default(size=56)
    label = query.strip()[:48] or "Automatest Motion Card"
    bbox = font.getbbox(label)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    draw.text(((w - tw) // 2, (h - th) // 2 + 24), label, fill=(235, 244, 252), font=font)
    im.save(dest_png)
    return dest_png


def adapter_own_cards(
    query: str,
    licence_filter: Iterable[str] | None,
    work_dir: Path,
    **_kw: Any,
) -> dict[str, Any] | None:
    if not _licence_allowed("CC0 1.0", licence_filter):
        return None
    raw = work_dir / f"raw_own_{_slug(query)}.png"
    _render_own_motion_card(query, raw)
    return {
        "raw_path": raw,
        "source_url": "https://automatest.local/own-motion-card",
        "author": "Automatest (own motion card)",
        "licence": "CC0 1.0",
        "licence_url": "https://creativecommons.org/publicdomain/zero/1.0/",
        "owner_supplied": True,
        "note": f"Self-generated brand motion card for {query!r}",
        "title": query,
    }


def _metadata_reject_reason(
    width: Any,
    height: Any,
    *,
    is_video: bool = True,
    duration_s: float | None = None,
    src_duration: Any = None,
) -> tuple[list[str], list[str]]:
    """Pre-download check of candidate metadata against uncropped aspect, 720p floor, and requested window."""
    defs = _broll_defaults()
    codes: list[str] = []
    reasons: list[str] = []
    try:
        w = int(width) if width not in (None, "", 0) else 0
        h = int(height) if height not in (None, "", 0) else 0
    except (TypeError, ValueError):
        w, h = 0, 0
    if w > 0 and h > 0:
        ar = w / float(h)
        if not defs["allow_cropping"] and ar < 1.28:
            codes.append("cropped_or_nonstandard_aspect")
            reasons.append(f"cropped_or_nonstandard_aspect: metadata {w}x{h} (aspect {ar:.2f} < 4:3)")
        if is_video and h < defs["min_height_px"]:
            codes.append("below_min_resolution")
            reasons.append(f"below_min_resolution: metadata {w}x{h} height < {defs['min_height_px']}px")
    if is_video and src_duration not in (None, ""):
        try:
            sd = float(src_duration)
        except (TypeError, ValueError):
            sd = 0.0
        if sd <= 0.0:
            codes.append("window_invalid")
            reasons.append(f"window_invalid: metadata duration {src_duration!r}s <= 0")
        elif duration_s is not None and sd + 1e-6 < float(duration_s):
            codes.append("window_shorter_than_beat")
            reasons.append(f"window_shorter_than_beat: source duration {sd:.2f}s < requested {float(duration_s):.2f}s")
    return codes, reasons


def adapter_wikimedia(
    query: str,
    licence_filter: Iterable[str] | None,
    work_dir: Path,
    *,
    http_get_json: Callable[..., dict[str, Any]] = _http_get_json,
    http_download: Callable[..., Path] = _http_download,
    rejected_keys: set[str] | None = None,
    rejected_log_path: Path | None = None,
    src_in: float = 0.0,
    duration_s: float = MAX_CLIP_S,
    **_kw: Any,
) -> dict[str, Any] | None:
    params = urllib.parse.urlencode({
        "action": "query",
        "format": "json",
        "generator": "search",
        "gsrnamespace": "6",
        "gsrlimit": "5",
        "gsrsearch": query,
        "prop": "imageinfo",
        "iiprop": "url|size|extmetadata",
    })
    data = http_get_json(f"https://commons.wikimedia.org/w/api.php?{params}")
    pages = (data.get("query") or {}).get("pages") or {}
    for page in pages.values():
        infos = page.get("imageinfo") or []
        if not infos:
            continue
        info = infos[0]
        meta = info.get("extmetadata") or {}
        lic = (meta.get("LicenseShortName") or {}).get("value", "")
        if not _licence_allowed(lic, licence_filter):
            continue
        url = info.get("url", "")
        if not url.startswith("https://"):
            continue
        src_url = info.get("descriptionurl") or url
        ckey = candidate_key(source_url=src_url, src_in=src_in, duration_s=duration_s)
        if rejected_keys and ckey in rejected_keys:
            continue
        ext = Path(urllib.parse.urlparse(url).path).suffix.lower() or ".jpg"
        codes, reasons = _metadata_reject_reason(
            info.get("width"), info.get("height"), is_video=(ext not in IMAGE_EXTS), duration_s=duration_s,
        )
        if reasons:
            if rejected_log_path is not None:
                record_rejected_candidate(rejected_log_path, {
                    "candidate_key": ckey, "source_url": src_url, "adapter": "wikimedia",
                    "src_in": src_in, "duration_s": duration_s, "codes": codes, "reasons": reasons,
                })
            if rejected_keys is not None:
                rejected_keys.add(ckey)
            continue
        raw = work_dir / f"raw_wikimedia_{_slug(query)}{ext}"
        http_download(url, raw)
        author_raw = (meta.get("Artist") or {}).get("value", "Wikimedia Commons contributor")
        author = re.sub(r"<[^>]+>", "", author_raw).strip() or "Wikimedia Commons contributor"
        lic_url = (meta.get("LicenseUrl") or {}).get("value", "https://commons.wikimedia.org/")
        return {
            "raw_path": raw,
            "source_url": src_url,
            "author": author,
            "licence": lic,
            "licence_url": lic_url,
            "title": page.get("title", query),
        }
    return None


def adapter_nasa(
    query: str,
    licence_filter: Iterable[str] | None,
    work_dir: Path,
    *,
    http_get_json: Callable[..., dict[str, Any]] = _http_get_json,
    http_download: Callable[..., Path] = _http_download,
    rejected_keys: set[str] | None = None,
    src_in: float = 0.0,
    duration_s: float = MAX_CLIP_S,
    **_kw: Any,
) -> dict[str, Any] | None:
    if not _licence_allowed("Public Domain", licence_filter):
        return None
    params = urllib.parse.urlencode({"q": query, "media_type": "image"})
    data = http_get_json(f"https://images-api.nasa.gov/search?{params}")
    items = (data.get("collection") or {}).get("items") or []
    for item in items[:5]:
        links = item.get("links") or []
        meta = (item.get("data") or [{}])[0]
        img_url = next((l.get("href", "") for l in links if l.get("render") == "image" and str(l.get("href", "")).startswith("https://")), "")
        if not img_url:
            continue
        nasa_id = meta.get("nasa_id", _slug(query))
        src_url = f"https://images.nasa.gov/details/{nasa_id}"
        ckey = candidate_key(source_url=src_url, src_in=src_in, duration_s=duration_s)
        if rejected_keys and ckey in rejected_keys:
            continue
        ext = Path(urllib.parse.urlparse(img_url).path).suffix.lower() or ".jpg"
        raw = work_dir / f"raw_nasa_{_slug(query)}{ext}"
        http_download(img_url, raw)
        return {
            "raw_path": raw,
            "source_url": src_url,
            "author": meta.get("center", "NASA"),
            "licence": "Public Domain (NASA)",
            "licence_url": "https://www.nasa.gov/nasa-brand-center/images-and-media/",
            "title": meta.get("title", query),
        }
    return None


def adapter_pexels(
    query: str,
    licence_filter: Iterable[str] | None,
    work_dir: Path,
    *,
    http_get_json: Callable[..., dict[str, Any]] = _http_get_json,
    http_download: Callable[..., Path] = _http_download,
    rejected_keys: set[str] | None = None,
    rejected_log_path: Path | None = None,
    src_in: float = 0.0,
    duration_s: float = MAX_CLIP_S,
    **_kw: Any,
) -> dict[str, Any] | None:
    if not _licence_allowed("CC0 / Pexels Licence", licence_filter):
        return None
    key = os.environ.get("PEXELS_API_KEY", "").strip()
    if not key:
        return None
    params = urllib.parse.urlencode({"query": query, "per_page": "5", "orientation": "landscape"})
    data = http_get_json(f"https://api.pexels.com/videos/search?{params}", headers={"Authorization": key})
    for vid in data.get("videos") or []:
        files = sorted(vid.get("video_files") or [], key=lambda x: abs(int(x.get("width", 0)) - 1920))
        if not files:
            continue
        chosen = files[0]
        url = chosen.get("link", "")
        if not url.startswith("https://"):
            continue
        src_url = vid.get("url") or url
        ckey = candidate_key(source_url=src_url, src_in=src_in, duration_s=duration_s)
        if rejected_keys and ckey in rejected_keys:
            continue
        codes, reasons = _metadata_reject_reason(
            chosen.get("width") or vid.get("width"),
            chosen.get("height") or vid.get("height"),
            is_video=True,
            duration_s=duration_s,
            src_duration=vid.get("duration"),
        )
        if reasons:
            if rejected_log_path is not None:
                record_rejected_candidate(rejected_log_path, {
                    "candidate_key": ckey, "source_url": src_url, "adapter": "pexels",
                    "src_in": src_in, "duration_s": duration_s, "codes": codes, "reasons": reasons,
                })
            if rejected_keys is not None:
                rejected_keys.add(ckey)
            continue
        raw = work_dir / f"raw_pexels_{_slug(query)}.mp4"
        http_download(url, raw)
        return {
            "raw_path": raw,
            "source_url": src_url,
            "author": (vid.get("user") or {}).get("name", "Pexels contributor"),
            "licence": "CC0 / Pexels Licence",
            "licence_url": "https://www.pexels.com/license/",
            "title": query,
        }
    return None


def adapter_pixabay(
    query: str,
    licence_filter: Iterable[str] | None,
    work_dir: Path,
    *,
    http_get_json: Callable[..., dict[str, Any]] = _http_get_json,
    http_download: Callable[..., Path] = _http_download,
    rejected_keys: set[str] | None = None,
    rejected_log_path: Path | None = None,
    src_in: float = 0.0,
    duration_s: float = MAX_CLIP_S,
    **_kw: Any,
) -> dict[str, Any] | None:
    if not _licence_allowed("CC0 / Pixabay Content Licence", licence_filter):
        return None
    key = os.environ.get("PIXABAY_API_KEY", "").strip()
    if not key:
        return None
    params = urllib.parse.urlencode({"key": key, "q": query, "per_page": "5"})
    data = http_get_json(f"https://pixabay.com/api/videos/?{params}")
    for hit in data.get("hits") or []:
        vids = hit.get("videos") or {}
        choice = vids.get("large") or vids.get("medium") or {}
        url = choice.get("url", "")
        if not url.startswith("https://"):
            continue
        src_url = hit.get("pageURL") or url
        ckey = candidate_key(source_url=src_url, src_in=src_in, duration_s=duration_s)
        if rejected_keys and ckey in rejected_keys:
            continue
        codes, reasons = _metadata_reject_reason(
            choice.get("width"), choice.get("height"),
            is_video=True, duration_s=duration_s, src_duration=hit.get("duration"),
        )
        if reasons:
            if rejected_log_path is not None:
                record_rejected_candidate(rejected_log_path, {
                    "candidate_key": ckey, "source_url": src_url, "adapter": "pixabay",
                    "src_in": src_in, "duration_s": duration_s, "codes": codes, "reasons": reasons,
                })
            if rejected_keys is not None:
                rejected_keys.add(ckey)
            continue
        raw = work_dir / f"raw_pixabay_{_slug(query)}.mp4"
        http_download(url, raw)
        return {
            "raw_path": raw,
            "source_url": src_url,
            "author": hit.get("user", "Pixabay contributor"),
            "licence": "CC0 / Pixabay Content Licence",
            "licence_url": "https://pixabay.com/service/license-summary/",
            "title": query,
        }
    return None


ADAPTER_REGISTRY: dict[str, Callable[..., dict[str, Any] | None]] = {
    "own_cards": adapter_own_cards,
    "wikimedia": adapter_wikimedia,
    "nasa": adapter_nasa,
    "pexels": adapter_pexels,
    "pixabay": adapter_pixabay,
}


def broll_fetch_chain(allow_network: bool = True) -> list[str]:
    """Default keyless chain: wikimedia -> nasa -> (optional env-keyed pexels/pixabay) -> own_cards fallback.
    When allow_network=False, uses local own_cards only."""
    if not allow_network:
        return ["own_cards"]
    chain = ["wikimedia", "nasa"]
    if os.environ.get("PEXELS_API_KEY", "").strip():
        chain.append("pexels")
    if os.environ.get("PIXABAY_API_KEY", "").strip():
        chain.append("pixabay")
    chain.append("own_cards")
    return chain


def fetch(
    query: str,
    licence_filter: Iterable[str] | None = DEFAULT_LICENCE_FILTER,
    *,
    out_dir: str | Path,
    words_illustrated: str = "",
    span_used: str | None = None,
    src_in: float = 0.0,
    duration_s: float = MAX_CLIP_S,
    beat_duration_s: float | None = None,
    adapters: list[str] | None = None,
    allow_network: bool = True,
    http_get_json: Callable[..., dict[str, Any]] = _http_get_json,
    http_download: Callable[..., Path] = _http_download,
    retro_upscale: str = "off",
    save_ffv1_master: str | Path | None = None,
    allow_game_character_faces: bool = False,
    allow_cpu_fallback: bool = False,
    rejected_log_path: str | Path | None = None,
) -> FetchResult:
    """Unified B-roll fetch -> sourcing pre-check -> 1920x1080@60 CFR conform -> licence row."""
    out_root = Path(out_dir)
    out_root.mkdir(parents=True, exist_ok=True)
    raw_dir = out_root / "_raw"
    raw_dir.mkdir(parents=True, exist_ok=True)
    rej_log = Path(rejected_log_path) if rejected_log_path is not None else (out_root / "rejected_candidates.json")

    win_chk = check_window_length(duration_s, beat_duration_s=beat_duration_s)
    if not win_chk["ok"]:
        record_rejected_candidate(rej_log, {
            "source_url": "", "path": query, "adapter": "precheck",
            "src_in": src_in, "duration_s": duration_s,
            "codes": win_chk["codes"], "reasons": win_chk["reasons"],
        })
        raise ValueError(f"broll_fetch rejected window for {query!r}: " + "; ".join(win_chk["reasons"]))

    eff_span = span_used if span_used is not None else f"{max(0.0, float(src_in)):.1f}-{max(0.0, float(src_in)) + float(duration_s):.1f}s"
    rejected_keys = load_rejected_keys(rej_log)
    chain = adapters if adapters is not None else broll_fetch_chain(allow_network=allow_network)
    errors: list[str] = []

    for name in chain:
        fn = ADAPTER_REGISTRY.get(name)
        if fn is None:
            errors.append(f"unknown adapter {name!r}")
            continue
        try:
            cand = fn(
                query,
                licence_filter,
                raw_dir,
                http_get_json=http_get_json,
                http_download=http_download,
                rejected_keys=rejected_keys,
                rejected_log_path=rej_log,
                src_in=src_in,
                duration_s=duration_s,
            )
        except Exception as e:
            errors.append(f"{name}: {e}")
            continue
        if not cand:
            errors.append(f"{name}: no eligible match")
            continue

        raw_p = Path(cand["raw_path"])
        ckey = candidate_key(source_url=cand.get("source_url", ""), path=raw_p, src_in=src_in, duration_s=duration_s)
        if ckey in rejected_keys:
            errors.append(f"{name}: skipped previously rejected candidate {ckey}")
            continue

        if cand.get("owner_supplied"):
            fc = check_frame_clean(raw_p, src_in=src_in, duration_s=duration_s)
            if not fc["ok"]:
                record_rejected_candidate(rej_log, {
                    "candidate_key": ckey, "source_url": cand.get("source_url", ""), "path": str(raw_p),
                    "adapter": name, "src_in": src_in, "duration_s": duration_s,
                    "codes": fc.get("codes", []), "reasons": fc.get("reasons", []),
                })
                rejected_keys.add(ckey)
        else:
            is_img = raw_p.suffix.lower() in IMAGE_EXTS
            fc = precheck_broll_candidate(
                raw_p,
                src_in=src_in,
                duration_s=duration_s,
                beat_duration_s=beat_duration_s,
                source_url=cand.get("source_url", ""),
                adapter=name,
                require_motion=not is_img,
                enforce_resolution=not is_img,
                rejected_log_path=rej_log,
            )
        if not fc["ok"]:
            rejected_keys.add(ckey)
            errors.append(f"{name}: rejected by precheck: {fc['reasons']}")
            continue

        clip_name = f"{_slug(query)}_{name}.mp4"
        clip_path = out_root / clip_name
        conform_broll_clip(
            raw_p,
            clip_path,
            duration_s=duration_s,
            src_in=src_in,
            allow_cpu_fallback=allow_cpu_fallback,
            retro_upscale=retro_upscale,
            save_ffv1_master=save_ffv1_master,
            allow_game_character_faces=allow_game_character_faces,
        )
        sha = _sha256(clip_path)
        today = dt.date.today().isoformat()
        credit_line = (
            f"{cand.get('title', query)} by {cand['author']}, {cand['licence']} "
            f"({cand['licence_url']}), via {cand['source_url']}"
        )
        row: dict[str, Any] = {
            "id": _slug(query),
            "file": clip_name,
            "adapter": name,
            "source": "wikimedia-commons" if name == "wikimedia" else "other-free",
            "source_url": cand["source_url"],
            "author": cand["author"],
            "licence": cand["licence"],
            "licence_url": cand["licence_url"],
            "credit": credit_line,
            "retrieved": today,
            "retrieval_date": today,
            "sha256": sha,
            "span_used": eff_span,
            "words_illustrated": words_illustrated or query,
            "title": cand.get("title", query),
        }
        if cand.get("owner_supplied"):
            row["owner_supplied"] = True
            row["note"] = cand.get("note", "Automatest own motion card")
        if retro_upscale != "off":
            row["retro_upscale"] = retro_upscale
            row["face_firewall_bypassed"] = bool(allow_game_character_faces)
            if save_ffv1_master:
                row["ffv1_master"] = str(save_ffv1_master)
        return FetchResult(file=clip_path, adapter=name, licence_row=row, frame_check=fc)

    raise RuntimeError(f"broll_fetch failed for {query!r}: " + "; ".join(errors))


def write_licence_outputs(project_dir: str | Path, rows: list[dict[str, Any]]) -> dict[str, Path]:
    """Write photos.json (compatible with licence_log_check.py), licences.csv, and credits.md."""
    root = Path(project_dir)
    root.mkdir(parents=True, exist_ok=True)

    photos_json = root / "photos.json"
    photos_json.write_text(json.dumps(rows, indent=2) + "\n", encoding="utf-8")

    csv_path = root / "licences.csv"
    fields = [
        "id", "file", "adapter", "source_url", "author", "licence", "licence_url",
        "retrieval_date", "sha256", "span_used", "words_illustrated",
    ]
    with open(csv_path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow(r)

    credits_lines = ["# B-roll credits", ""]
    for r in rows:
        if r.get("owner_supplied"):
            credits_lines.append(f"- {r['id']}: {r.get('note', 'Automatest own motion card')} (`{r['file']}`)")
        else:
            credits_lines.append(f"- {r['id']}: {r['credit']} (`{r['file']}`)")
    credits_md = root / "credits.md"
    credits_md.write_text("\n".join(credits_lines) + "\n", encoding="utf-8")

    return {"photos_json": photos_json, "licences_csv": csv_path, "credits_md": credits_md}


HUD_SAFE_GAMEPLAY_CROP = "crop=iw/1.30:ih/1.30:(iw-iw/1.30)/2:(ih-ih/1.30)*0.42"
_FORBIDDEN_STILL_SYNTH_ADAPTERS = frozenset({"_synthesize_plate_broll", "still_pan", "plate_broll"})


def enforce_real_broll_diversity(
    clips: list[dict[str, Any]],
    *,
    qa_profile: str | None = None,
    min_distinct: int = 2,
) -> dict[str, Any]:
    """Fail closed in QA_PROFILE=short on synthesized still-pan B-roll or insufficient distinct moving hashes (#27 RC-10)."""
    profile = (qa_profile if qa_profile is not None else os.environ.get("QA_PROFILE", "")).strip().lower()
    errors: list[str] = []
    if profile == "short":
        for idx, c in enumerate(clips):
            adapter = str(c.get("adapter") or "").strip().lower()
            if c.get("synthesized_still_pan") or adapter in _FORBIDDEN_STILL_SYNTH_ADAPTERS:
                errors.append(f"clip[{idx}] ({c.get('file') or adapter}): single-still pan B-roll forbidden in QA_PROFILE=short")
    shas = {str(c.get("sha256") or "").strip() for c in clips if str(c.get("sha256") or "").strip()}
    if len(shas) < min_distinct:
        errors.append(f"insufficient distinct gameplay video hashes: {len(shas)} < {min_distinct}")
    phashes = [str(c.get("frame_phash") or "").strip() for c in clips if str(c.get("frame_phash") or "").strip()]
    if len(phashes) >= 2 and len(set(phashes)) < min(len(phashes), min_distinct):
        errors.append(f"insufficient perceptual frame-hash divergence across split beats: {len(set(phashes))} unique")
    if errors:
        raise ValueError("; ".join(errors))
    return {"ok": True, "qa_profile": profile, "distinct_sha256": len(shas), "distinct_phashes": len(set(phashes))}


def parse_mp4_top_boxes(buf: bytes) -> list[dict[str, Any]]:
    """Parse top-level ISO-BMFF MP4 box headers (ftyp, moov, mdat, free) from a byte prefix (#27 RC-10)."""
    import struct

    boxes: list[dict[str, Any]] = []
    off = 0
    n = len(buf)
    while off + 8 <= n:
        size32, btype_b = struct.unpack(">I4s", buf[off : off + 8])
        hdr = 8
        size = size32
        if size32 == 1:
            if off + 16 > n:
                break
            size = struct.unpack(">Q", buf[off + 8 : off + 16])[0]
            hdr = 16
        elif size32 == 0:
            size = n - off
        if size < hdr:
            break
        boxes.append({
            "type": btype_b.decode("ascii", errors="replace"),
            "offset": off,
            "size": size,
            "header_size": hdr,
        })
        off += size
    return boxes


def resolve_internet_archive_mp4(
    item_id: str,
    *,
    metadata_fetcher: Callable[[str], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Query archive.org/metadata/<id> and select a downloadable MP4 asset URL (#27 RC-10)."""
    slug = item_id.strip().strip("/")
    if not slug or not re.fullmatch(r"[A-Za-z0-9._-]+", slug):
        raise ValueError(f"Invalid Internet Archive identifier: {item_id!r}")
    meta_url = f"https://archive.org/metadata/{slug}"
    meta = (metadata_fetcher or _http_get_json)(meta_url)
    files = meta.get("files") or []
    mp4s = [
        f for f in files
        if isinstance(f, dict) and str(f.get("name") or "").lower().endswith(".mp4")
    ]
    if not mp4s:
        raise RuntimeError(f"No MP4 files found in Internet Archive item {slug!r}")
    mp4s.sort(key=lambda f: int(f.get("size") or 0), reverse=True)
    chosen = mp4s[0]
    fname = str(chosen["name"])
    return {
        "item_id": slug,
        "filename": fname,
        "url": f"https://archive.org/download/{slug}/{urllib.parse.quote(fname)}",
        "size": int(chosen.get("size") or 0),
        "licence": str((meta.get("metadata") or {}).get("licenseurl") or "fair-use-commentary"),
    }


def build_internet_archive_slice_cmd(
    media_url: str,
    start_s: float,
    duration_s: float,
    out_path: str | Path,
) -> list[str]:
    """Build a keyframe-aligned HTTP-Range ffmpeg slice command with 1.30x HUD-safe center-upper crop (#27 RC-10)."""
    dur = min(float(duration_s), float(MAX_CLIP_S))
    if start_s < 0 or dur <= 0:
        raise ValueError(f"Invalid slice window start_s={start_s}, duration_s={duration_s}")
    return [
        "ffmpeg", "-nostdin", "-v", "error", "-y",
        "-ss", f"{float(start_s):.3f}",
        "-i", str(media_url),
        "-t", f"{dur:.3f}",
        "-an",
        "-vf", f"{HUD_SAFE_GAMEPLAY_CROP},format=yuv420p",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
        "-movflags", "+faststart",
        str(out_path),
    ]
