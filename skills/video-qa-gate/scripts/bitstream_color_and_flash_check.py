#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Bitstream color-integrity and temporal forensics gate (pure CPU, 0 MiB VRAM).

Modes:
  --color-only  Compare MP4 container colr (nclx/nclc) + ffprobe stream tags
                against elementary H.264/HEVC SPS VUI colour fields parsed via
                ffmpeg -bsf:v trace_headers. Fails closed on (2, 2, 1)
                unspecified, full-range mismatch, or container-vs-VUI drift.
  (default)     Color check plus:
                  - 96x54 area-grayscale 4x4-block local_flash detector
                    (|before-mid| > 15, |mid-after| > 15, |before-after| < 9)
                  - binary delta periodicity pulldown matcher (24/25/30 -> 60 fps)
                  - packet pts_time jitter (> 0.15 / fps)
                  - AV start_time skew (> 0.55 / fps)

Constraints: pure CPU, cross-platform nice -n 10, -nostdin, sequential ffmpeg
calls with -threads <= 2 (sum <= 7), explicit subprocess timeouts, zero GPL
contrast filters.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import select
import shutil
import struct
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import numpy as np

PRIMARIES_MAP: dict[int, str] = {
    1: "bt709",
    2: "unknown",
    4: "bt470m",
    5: "bt470bg",
    6: "smpte170m",
    7: "smpte240m",
    8: "film",
    9: "bt2020",
    12: "smpte432",
}

TRANSFER_MAP: dict[int, str] = {
    1: "bt709",
    2: "unknown",
    4: "gamma22",
    5: "gamma28",
    6: "smpte170m",
    7: "smpte240m",
    8: "linear",
    13: "iec61966-2-1",
    14: "bt2020-10",
    15: "bt2020-12",
    16: "smpte2084",
    18: "arib-std-b67",
}

MATRIX_MAP: dict[int, str] = {
    0: "rgb",
    1: "bt709",
    2: "unknown",
    4: "fcc",
    5: "bt470bg",
    6: "smpte170m",
    7: "smpte240m",
    9: "bt2020nc",
    10: "bt2020c",
}

RANGE_MAP: dict[int, str] = {0: "tv", 1: "pc"}

TARGET_COLOR: dict[str, str] = {
    "color_primaries": "bt709",
    "color_transfer": "bt709",
    "color_space": "bt709",
    "color_range": "tv",
}

FLASH_WIDTH = 96
FLASH_HEIGHT = 54
FLASH_BLOCK = 4
FLASH_EDGE_DIFF_MIN = 15.0
FLASH_ENDPOINT_DIFF_MAX = 9.0

PULLDOWN_PATTERNS: dict[str, tuple[int, ...]] = {
    "24->60": (1, 0, 0, 1, 0),
    "25->60": (1, 0, 0, 1, 0, 1, 0, 1, 0, 0, 1, 0),
    "30->60": (1, 0),
}
PULLDOWN_MIN_FPS = 45.0
PULLDOWN_MIN_DIFFS = 12
PULLDOWN_DUP_DIFF_MAX = 0.5
PULLDOWN_MATCH_MIN = 0.90

PTS_JITTER_FRAMES_MAX = 0.15
AV_SKEW_FRAMES_MAX = 0.55

DEFAULT_THREADS = 2
SUBPROCESS_TIMEOUT_S = 30
FLASH_TIMEOUT_S = 300
PACKET_PROBE_FRAMES = 600

_TRACE_FIELD_RE = re.compile(
    r"\b("
    r"vui_parameters_present_flag|"
    r"video_signal_type_present_flag|"
    r"video_full_range_flag|"
    r"colour_description_present_flag|"
    r"colour_primaries|"
    r"transfer_characteristics|"
    r"matrix_coefficients|"
    r"matrix_coeffs"
    r")\s+[01]+\s*=\s*(\d+)"
)
_SPS_START_RE = re.compile(r"\bSequence Parameter Set\b", re.IGNORECASE)
_SPS_END_RE = re.compile(
    r"\b(Picture Parameter Set|Slice Header|Supplemental Enhancement|Access Unit Delimiter|End of|Packet:)\b",
    re.IGNORECASE,
)

_CONTAINER_BOX_TYPES = {b"moov", b"trak", b"mdia", b"minf", b"stbl"}
_VISUAL_ENTRY_TYPES = {
    b"avc1", b"avc3", b"hvc1", b"hev1", b"av01", b"vp09",
    b"mp4v", b"dvh1", b"dvhe", b"apch", b"apcn", b"apcs",
    b"apco", b"ap4h", b"ap4x",
}
_MP4_EXTS = {".mp4", ".mov", ".m4v", ".3gp", ".3g2"}


def _nice_prefix() -> list[str]:
    """Return cross-platform `nice -n 10` prefix when available."""
    nice = shutil.which("nice")
    return [nice, "-n", "10"] if nice else []


def _norm_tag(val: Any) -> str:
    if val is None:
        return "unknown"
    s = str(val).strip().lower()
    if s in ("", "n/a", "none", "unspecified", "reserved", "unknown"):
        return "unknown"
    if s == "bt2020_ncl":
        return "bt2020nc"
    if s == "bt2020_cl":
        return "bt2020c"
    if s == "iec61966_2_1":
        return "iec61966-2-1"
    return s


def _frac(s: Any) -> float:
    text = str(s or "0/1").strip()
    if "/" in text:
        n_s, _, d_s = text.partition("/")
        try:
            d = float(d_s)
            return float(n_s) / d if d else 0.0
        except ValueError:
            return 0.0
    try:
        return float(text)
    except ValueError:
        return 0.0


def _code_name(mapping: dict[int, str], code: int | None) -> str:
    if code is None:
        return "unknown"
    return mapping.get(code, f"code_{code}")


def _fmt_val(name: str, code: int | None) -> str:
    return f"{name}({code})" if code is not None else name


def _iter_bmff_boxes(fp, start: int, end: int, budget: list[int]):
    """Yield (box_type, payload_start, box_end) safely within [start, end)."""
    pos = start
    while pos + 8 <= end and budget[0] > 0:
        budget[0] -= 1
        fp.seek(pos)
        hdr = fp.read(8)
        if len(hdr) < 8:
            return
        size32, btype = struct.unpack(">I4s", hdr)
        hdr_len = 8
        if size32 == 1:
            ext = fp.read(8)
            if len(ext) < 8:
                return
            size = struct.unpack(">Q", ext)[0]
            hdr_len = 16
        elif size32 == 0:
            size = end - pos
        else:
            size = size32
        if size < hdr_len or pos + size > end:
            return
        yield btype, pos + hdr_len, pos + size
        pos += size


def parse_mp4_colr_box(path: Path) -> dict[str, Any] | None:
    """Parse container colr (nclx/nclc) box from ISO-BMFF moov/stsd safely."""
    if path.suffix.lower() not in _MP4_EXTS:
        return None
    file_size = path.stat().st_size
    budget = [10000]
    found: list[dict[str, Any]] = []

    def walk(fp, start: int, end: int, depth: int) -> None:
        if depth > 10 or budget[0] <= 0:
            return
        for btype, pstart, bend in _iter_bmff_boxes(fp, start, end, budget):
            if btype in _CONTAINER_BOX_TYPES:
                walk(fp, pstart, bend, depth + 1)
            elif btype == b"stsd":
                if pstart + 8 > bend:
                    continue
                fp.seek(pstart + 4)
                entry_count = struct.unpack(">I", fp.read(4))[0]
                epos = pstart + 8
                for _ in range(min(entry_count, 32)):
                    if epos + 8 > bend or budget[0] <= 0:
                        break
                    budget[0] -= 1
                    fp.seek(epos)
                    ehdr = fp.read(8)
                    if len(ehdr) < 8:
                        break
                    esize, etype = struct.unpack(">I4s", ehdr)
                    if esize < 8 or epos + esize > bend:
                        break
                    eend = epos + esize
                    if etype in _VISUAL_ENTRY_TYPES and epos + 86 <= eend:
                        walk(fp, epos + 86, eend, depth + 1)
                    epos = eend
            elif btype == b"colr":
                if pstart + 4 > bend:
                    continue
                fp.seek(pstart)
                raw = fp.read(min(bend - pstart, 16))
                ctype = raw[:4]
                if ctype == b"nclx" and len(raw) >= 11:
                    pri, trc, mat, flags = struct.unpack(">HHHB", raw[4:11])
                    rng = 1 if (flags & 0x80) else 0
                    found.append({
                        "type": "nclx",
                        "color_primaries": _code_name(PRIMARIES_MAP, pri),
                        "color_transfer": _code_name(TRANSFER_MAP, trc),
                        "color_space": _code_name(MATRIX_MAP, mat),
                        "color_range": _code_name(RANGE_MAP, rng),
                        "codes": [pri, trc, mat, rng],
                    })
                elif ctype == b"nclc" and len(raw) >= 10:
                    pri, trc, mat = struct.unpack(">HHH", raw[4:10])
                    found.append({
                        "type": "nclc",
                        "color_primaries": _code_name(PRIMARIES_MAP, pri),
                        "color_transfer": _code_name(TRANSFER_MAP, trc),
                        "color_space": _code_name(MATRIX_MAP, mat),
                        "color_range": None,
                        "codes": [pri, trc, mat, None],
                    })

    with path.open("rb") as fp:
        walk(fp, 0, file_size, 0)
    return found[0] if found else None


def probe_container_color(path: Path) -> dict[str, Any]:
    """Read ffprobe video stream metadata plus MP4 colr box if present."""
    cmd = [
        *_nice_prefix(),
        "ffprobe",
        "-v", "error",
        "-select_streams", "v:0",
        "-show_streams",
        "-of", "json",
        str(path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=SUBPROCESS_TIMEOUT_S)
    if proc.returncode != 0:
        raise RuntimeError(f"ffprobe failed (exit {proc.returncode}): {proc.stderr.strip()}")
    payload = json.loads(proc.stdout or "{}")
    streams = payload.get("streams") or []
    if not streams:
        raise RuntimeError("no video stream found")
    st = streams[0]
    fps = _frac(st.get("r_frame_rate")) or _frac(st.get("avg_frame_rate"))
    return {
        "codec_name": str(st.get("codec_name") or "unknown").lower(),
        "width": int(st.get("width") or 0),
        "height": int(st.get("height") or 0),
        "pix_fmt": str(st.get("pix_fmt") or "unknown"),
        "r_frame_rate": str(st.get("r_frame_rate") or "0/1"),
        "avg_frame_rate": str(st.get("avg_frame_rate") or "0/1"),
        "fps": fps,
        "ffprobe": {
            "color_primaries": _norm_tag(st.get("color_primaries")),
            "color_transfer": _norm_tag(st.get("color_transfer")),
            "color_space": _norm_tag(st.get("color_space")),
            "color_range": _norm_tag(st.get("color_range")),
        },
        "colr_box": parse_mp4_colr_box(path),
    }


def parse_trace_headers_vui(trace_text: str) -> list[dict[str, Any]]:
    """Parse SPS VUI colour fields from ffmpeg trace_headers output."""
    blocks: list[dict[str, int]] = []
    cur: dict[str, int] | None = None

    for line in trace_text.splitlines():
        if _SPS_START_RE.search(line):
            if cur is not None:
                blocks.append(cur)
            cur = {}
            continue
        if cur is None:
            continue
        if _SPS_END_RE.search(line):
            blocks.append(cur)
            cur = None
            continue
        m = _TRACE_FIELD_RE.search(line)
        if m:
            key = m.group(1)
            if key == "matrix_coeffs":
                key = "matrix_coefficients"
            cur[key] = int(m.group(2))
    if cur is not None:
        blocks.append(cur)

    parsed: list[dict[str, Any]] = []
    for raw in blocks:
        vui_ok = raw.get("vui_parameters_present_flag", 0) == 1
        sig_ok = raw.get("video_signal_type_present_flag", 0) == 1
        col_ok = raw.get("colour_description_present_flag", 0) == 1
        pri = raw.get("colour_primaries", 2) if (vui_ok and sig_ok and col_ok) else 2
        trc = raw.get("transfer_characteristics", 2) if (vui_ok and sig_ok and col_ok) else 2
        mat = raw.get("matrix_coefficients", 2) if (vui_ok and sig_ok and col_ok) else 2
        rng = raw.get("video_full_range_flag", 0) if (vui_ok and sig_ok) else None
        parsed.append({
            "vui_parameters_present_flag": raw.get("vui_parameters_present_flag"),
            "video_signal_type_present_flag": raw.get("video_signal_type_present_flag"),
            "colour_description_present_flag": raw.get("colour_description_present_flag"),
            "video_full_range_flag": rng,
            "color_primaries": _code_name(PRIMARIES_MAP, pri),
            "color_transfer": _code_name(TRANSFER_MAP, trc),
            "color_space": _code_name(MATRIX_MAP, mat),
            "color_range": _code_name(RANGE_MAP, rng) if rng is not None else "unknown",
            "codes": [pri, trc, mat, rng],
        })
    return parsed


def probe_bitstream_vui(path: Path) -> dict[str, Any]:
    """Run ffmpeg -bsf:v trace_headers on 1 frame copy and return SPS VUI."""
    cmd = [
        *_nice_prefix(),
        "ffmpeg",
        "-nostdin",
        "-v", "verbose",
        "-threads", str(DEFAULT_THREADS),
        "-i", str(path),
        "-frames:v", "1",
        "-c:v", "copy",
        "-bsf:v", "trace_headers",
        "-f", "null",
        "-",
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=SUBPROCESS_TIMEOUT_S)
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg trace_headers failed (exit {proc.returncode}): {proc.stderr.strip()[-400:]}")
    sps_list = parse_trace_headers_vui(proc.stdout + "\n" + proc.stderr)
    if not sps_list:
        raise RuntimeError("no SPS header found in trace_headers output")
    unique = {tuple(s["codes"]) for s in sps_list}
    primary = sps_list[0]
    primary["sps_count"] = len(sps_list)
    primary["sps_conflict"] = len(unique) > 1
    primary["all_codes"] = [s["codes"] for s in sps_list]
    return primary


def check_color(path: Path) -> dict[str, Any]:
    """Compare container tags (colr + ffprobe) against elementary SPS VUI."""
    diffs: list[str] = []
    try:
        container = probe_container_color(path)
    except Exception as exc:
        return {"ok": False, "diffs": [f"container probe error: {exc}"]}
    try:
        vui = probe_bitstream_vui(path)
    except Exception as exc:
        return {
            "ok": False,
            "container": container,
            "diffs": [f"bitstream VUI probe error: {exc}"],
        }

    ffp = container["ffprobe"]
    colr = container["colr_box"]
    vpri, vtrc, vmat, vrng = vui["codes"]
    vui_codes_map = {
        "color_primaries": vpri,
        "color_transfer": vtrc,
        "color_space": vmat,
        "color_range": vrng,
    }

    if vui["vui_parameters_present_flag"] != 1:
        diffs.append("bitstream VUI missing: vui_parameters_present_flag != 1")
    if vui["video_signal_type_present_flag"] != 1:
        diffs.append("bitstream VUI missing: video_signal_type_present_flag != 1")
    if vui["colour_description_present_flag"] != 1:
        diffs.append("bitstream VUI missing: colour_description_present_flag != 1")
    if vui.get("sps_conflict"):
        diffs.append(f"SPS conflict across headers: {vui['all_codes']}")

    for field, want in TARGET_COLOR.items():
        if ffp[field] != want:
            diffs.append(f"ffprobe.{field}: got {ffp[field]}, want {want}")
        if vui[field] != want:
            diffs.append(
                f"bitstream_vui.{field}: got {_fmt_val(vui[field], vui_codes_map[field])}, want {want}"
            )
        if ffp[field] != vui[field]:
            diffs.append(
                f"container(ffprobe) vs bitstream_vui mismatch on {field}: "
                f"container={ffp[field]} vs vui={_fmt_val(vui[field], vui_codes_map[field])}"
            )

    if colr is not None:
        cpri, ctrc, cmat, crng = colr["codes"]
        colr_codes_map = {
            "color_primaries": cpri,
            "color_transfer": ctrc,
            "color_space": cmat,
            "color_range": crng,
        }
        for field, want in TARGET_COLOR.items():
            cval = colr[field]
            if cval is None:
                continue
            if cval != want:
                diffs.append(
                    f"colr({colr['type']}).{field}: got {_fmt_val(cval, colr_codes_map[field])}, want {want}"
                )
            if cval != vui[field]:
                diffs.append(
                    f"container colr({colr['type']}) vs bitstream_vui mismatch on {field}: "
                    f"container={_fmt_val(cval, colr_codes_map[field])} vs "
                    f"vui={_fmt_val(vui[field], vui_codes_map[field])}"
                )
    elif path.suffix.lower() in _MP4_EXTS:
        diffs.append("container colr box missing in MP4/MOV container")

    return {
        "ok": len(diffs) == 0,
        "target": TARGET_COLOR,
        "container": container,
        "bitstream_vui": vui,
        "diffs": diffs,
    }


def _block_means(frame_u8: np.ndarray, block: int = FLASH_BLOCK) -> np.ndarray:
    """Compute non-overlapping 4x4 block means plus bottom strip if height % block != 0."""
    h, w = frame_u8.shape
    rows = h // block
    cols = w // block
    trimmed = frame_u8[: rows * block, : cols * block].astype(np.float32)
    grid = trimmed.reshape(rows, block, cols, block).mean(axis=(1, 3))
    if h % block != 0:
        bottom = frame_u8[h - block : h, : cols * block].astype(np.float32)
        b_row = bottom.reshape(1, block, cols, block).mean(axis=(1, 3))
        grid = np.concatenate([grid, b_row], axis=0)
    return grid


def detect_local_flash_triplet(
    before: np.ndarray,
    mid: np.ndarray,
    after: np.ndarray,
    block: int = FLASH_BLOCK,
    edge_min: float = FLASH_EDGE_DIFF_MIN,
    endpoint_max: float = FLASH_ENDPOINT_DIFF_MAX,
) -> dict[str, Any] | None:
    """Check one (t-1, t, t+1) 96x54 grayscale frame triplet for a local 4x4 flash."""
    bm = _block_means(before, block)
    mm = _block_means(mid, block)
    am = _block_means(after, block)
    d_bm = np.abs(bm - mm)
    d_ma = np.abs(mm - am)
    d_ba = np.abs(bm - am)
    mask = (d_bm > edge_min) & (d_ma > edge_min) & (d_ba < endpoint_max)
    count = int(np.count_nonzero(mask))
    if count == 0:
        return None
    strength = np.minimum(d_bm, d_ma) * mask
    flat_idx = int(np.argmax(strength))
    row, col = divmod(flat_idx, mask.shape[1])
    return {
        "blocks": count,
        "max_delta": round(float(strength[row, col]), 3),
        "worst_block": [int(col), int(row)],
    }


def detect_pulldown(frame_diffs: list[float], fps: float) -> dict[str, Any]:
    """Match binary consecutive-frame motion deltas against 24/25/30->60 cadences."""
    if fps < PULLDOWN_MIN_FPS:
        return {"ok": True, "status": "not_applicable_fps", "fps": round(fps, 3), "detected_cadence": None}
    if len(frame_diffs) < PULLDOWN_MIN_DIFFS:
        return {"ok": True, "status": "too_short", "diffs": len(frame_diffs), "detected_cadence": None}
    if max(frame_diffs) <= PULLDOWN_DUP_DIFF_MAX:
        return {"ok": True, "status": "indeterminate_static", "detected_cadence": None}

    bits = [1 if d > PULLDOWN_DUP_DIFF_MAX else 0 for d in frame_diffs]
    moves = sum(bits)
    if moves < 2 or moves >= len(bits):
        return {"ok": True, "status": "no_pulldown", "moves": moves, "total": len(bits), "detected_cadence": None}

    best_name: str | None = None
    best_ratio = 0.0
    best_phase = 0
    n = len(bits)
    for name, pat in PULLDOWN_PATTERNS.items():
        plen = len(pat)
        for phase in range(plen):
            matches = sum(1 for i, b in enumerate(bits) if b == pat[(i + phase) % plen])
            ratio = matches / n
            if ratio > best_ratio:
                best_ratio = ratio
                best_name = name
                best_phase = phase

    detected = best_ratio >= PULLDOWN_MATCH_MIN
    return {
        "ok": not detected,
        "status": "pulldown_detected" if detected else "no_pulldown",
        "detected_cadence": best_name if detected else None,
        "best_candidate": best_name,
        "match_ratio": round(best_ratio, 4),
        "phase": best_phase,
        "moves": moves,
        "total": n,
    }


def _read_exact_deadline(stream, nbytes: int, deadline: float) -> bytes:
    """Read up to nbytes respecting a monotonic deadline."""
    chunks: list[bytes] = []
    remaining = nbytes
    while remaining > 0:
        left = deadline - time.monotonic()
        if left <= 0:
            raise TimeoutError(f"rawvideo decode exceeded timeout ({FLASH_TIMEOUT_S}s)")
        if os.name == "posix":
            ready, _, _ = select.select([stream], [], [], min(left, 1.0))
            if not ready:
                continue
        data = stream.read(remaining)
        if not data:
            break
        chunks.append(data)
        remaining -= len(data)
    return b"".join(chunks)


def check_local_flash_and_pulldown(path: Path, fps: float, max_frames: int = 0) -> dict[str, Any]:
    """Single-pass 96x54 area-grayscale decode for local_flash and pulldown checks."""
    cmd = [
        *_nice_prefix(),
        "ffmpeg",
        "-nostdin",
        "-v", "error",
        "-threads", str(DEFAULT_THREADS),
        "-filter_threads", str(DEFAULT_THREADS),
        "-i", str(path),
        "-vf", f"scale={FLASH_WIDTH}:{FLASH_HEIGHT}:flags=area,format=gray",
        "-f", "rawvideo",
        "-pix_fmt", "gray",
        "-",
    ]
    frame_bytes = FLASH_WIDTH * FLASH_HEIGHT
    deadline = time.monotonic() + FLASH_TIMEOUT_S
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    flashes: list[dict[str, Any]] = []
    frame_diffs: list[float] = []
    prev_f: np.ndarray | None = None
    mid_f: np.ndarray | None = None
    frame_count = 0
    truncated = False

    try:
        assert proc.stdout is not None
        while max_frames <= 0 or frame_count < max_frames:
            raw = _read_exact_deadline(proc.stdout, frame_bytes, deadline)
            if not raw:
                break
            if len(raw) < frame_bytes:
                truncated = True
                break
            curr = np.frombuffer(raw, dtype=np.uint8).reshape((FLASH_HEIGHT, FLASH_WIDTH))
            if mid_f is not None:
                diff = float(np.mean(np.abs(curr.astype(np.float32) - mid_f.astype(np.float32))))
                frame_diffs.append(diff)
            if prev_f is not None and mid_f is not None:
                hit = detect_local_flash_triplet(prev_f, mid_f, curr)
                if hit is not None:
                    flashes.append({"frame": frame_count - 1, **hit})
            prev_f = mid_f
            mid_f = curr
            frame_count += 1

        if max_frames > 0 and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
            rc = 0
            err_text = ""
        else:
            rem = max(1.0, deadline - time.monotonic())
            rc = proc.wait(timeout=rem)
            err_text = (proc.stderr.read() if proc.stderr else b"").decode("utf-8", errors="replace").strip()
    except Exception:
        proc.kill()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass
        raise
    finally:
        if proc.stdout:
            proc.stdout.close()
        if proc.stderr:
            proc.stderr.close()

    if rc != 0 or truncated:
        return {
            "local_flash": {"ok": False, "error": f"decode failed (exit {rc}, truncated={truncated}): {err_text}"},
            "pulldown": {"ok": False, "error": "skipped due to decode failure"},
        }

    pulldown = detect_pulldown(frame_diffs, fps)
    return {
        "local_flash": {
            "ok": len(flashes) == 0,
            "frames_scanned": frame_count,
            "flash_count": len(flashes),
            "flashes": flashes,
        },
        "pulldown": pulldown,
    }


def check_packet_jitter(path: Path, fps: float, max_frames: int = PACKET_PROBE_FRAMES) -> dict[str, Any]:
    """Fail if consecutive video packet pts_time deviates > 0.15 / fps."""
    cmd = [
        *_nice_prefix(),
        "ffprobe",
        "-v", "error",
        "-select_streams", "v:0",
        "-read_intervals", f"%+#{max_frames + 16}",
        "-show_entries", "packet=pts_time",
        "-of", "csv=p=0",
        str(path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    if proc.returncode != 0:
        return {"ok": False, "error": f"ffprobe packets failed (exit {proc.returncode}): {proc.stderr.strip()}"}
    vals: list[float] = []
    for tok in proc.stdout.split():
        cleaned = tok.strip().strip(",")
        if not cleaned or cleaned == "N/A":
            continue
        try:
            v = float(cleaned)
            if math.isfinite(v):
                vals.append(v)
        except ValueError:
            continue
    vals = sorted(vals)[:max_frames]
    if len(vals) < 3:
        return {"ok": False, "error": f"too few packet timestamps ({len(vals)})"}
    if fps <= 0:
        return {"ok": False, "error": f"invalid fps ({fps})"}

    period = 1.0 / fps
    limit_s = PTS_JITTER_FRAMES_MAX / fps
    steps = [b - a for a, b in zip(vals, vals[1:])]
    non_positive = sum(1 for s in steps if s <= 0.0)
    max_jitter_s = max(abs(s - period) for s in steps)
    max_jitter_frames = max_jitter_s * fps
    ok = non_positive == 0 and max_jitter_s <= limit_s
    return {
        "ok": ok,
        "fps": round(fps, 4),
        "packets_checked": len(vals),
        "max_jitter_s": round(max_jitter_s, 6),
        "limit_s": round(limit_s, 6),
        "max_jitter_frames": round(max_jitter_frames, 4),
        "limit_frames": PTS_JITTER_FRAMES_MAX,
        "non_positive_steps": non_positive,
    }


def check_av_start_skew(path: Path, fps: float) -> dict[str, Any]:
    """Fail if |video.start_time - audio.start_time| > 0.55 / fps."""
    cmd = [
        *_nice_prefix(),
        "ffprobe",
        "-v", "error",
        "-show_entries", "stream=codec_type,start_time",
        "-of", "json",
        str(path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=SUBPROCESS_TIMEOUT_S)
    if proc.returncode != 0:
        return {"ok": False, "error": f"ffprobe start_time failed (exit {proc.returncode}): {proc.stderr.strip()}"}
    streams = (json.loads(proc.stdout or "{}")).get("streams") or []
    v = next((s for s in streams if s.get("codec_type") == "video"), None)
    a = next((s for s in streams if s.get("codec_type") == "audio"), None)
    if v is None:
        return {"ok": False, "error": "no video stream"}
    if a is None:
        return {"ok": True, "status": "no_audio", "skew_s": 0.0}
    if fps <= 0:
        return {"ok": False, "error": f"invalid fps ({fps})"}

    try:
        vt = float(v["start_time"])
        at = float(a["start_time"])
    except (KeyError, TypeError, ValueError):
        return {"ok": False, "error": "missing_start_time"}
    if not (math.isfinite(vt) and math.isfinite(at)):
        return {"ok": False, "error": "non_finite_start_time"}

    skew_s = abs(vt - at)
    limit_s = AV_SKEW_FRAMES_MAX / fps
    return {
        "ok": skew_s <= limit_s,
        "status": "ok" if skew_s <= limit_s else "av_start_skew_exceeded",
        "video_start_time": vt,
        "audio_start_time": at,
        "skew_s": round(skew_s, 6),
        "limit_s": round(limit_s, 6),
        "skew_frames": round(skew_s * fps, 4),
        "limit_frames": AV_SKEW_FRAMES_MAX,
    }


def _print_summary(report: dict[str, Any]) -> None:
    color = report["color"]
    print(f"color: {'OK' if color['ok'] else 'FAIL'}")
    for d in color.get("diffs") or []:
        print(f"  DIFF: {d}")
    if "local_flash" in report:
        lf = report["local_flash"]
        if "error" in lf:
            print(f"local_flash: FAIL ({lf['error']})")
        else:
            print(f"local_flash: {'OK' if lf['ok'] else 'FAIL'} flashes={lf['flash_count']} frames={lf['frames_scanned']}")
            for hit in lf["flashes"][:10]:
                print(f"  FLASH frame={hit['frame']} blocks={hit['blocks']} max_delta={hit['max_delta']} block={hit['worst_block']}")
    if "pulldown" in report:
        pd = report["pulldown"]
        print(f"pulldown: {'OK' if pd['ok'] else 'FAIL'} status={pd.get('status')} cadence={pd.get('detected_cadence')}")
    if "pts_jitter" in report:
        pj = report["pts_jitter"]
        if "error" in pj:
            print(f"pts_jitter: FAIL ({pj['error']})")
        else:
            print(f"pts_jitter: {'OK' if pj['ok'] else 'FAIL'} max_jitter={pj['max_jitter_frames']} frames (limit {pj['limit_frames']})")
    if "av_start_skew" in report:
        av = report["av_start_skew"]
        if "error" in av:
            print(f"av_start_skew: FAIL ({av['error']})")
        else:
            print(f"av_start_skew: {'OK' if av['ok'] else 'FAIL'} skew={av.get('skew_frames', 0.0)} frames (limit {av.get('limit_frames', AV_SKEW_FRAMES_MAX)})")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Bitstream BT.709 color and temporal forensics gate.")
    ap.add_argument("file", help="Input video path (MP4/MOV/MKV)")
    ap.add_argument("--color-only", action="store_true", help="Run only container-vs-VUI BT.709 color check")
    ap.add_argument("--json", action="store_true", help="Emit JSON report")
    ap.add_argument("--max-frames", type=int, default=0, help="Optional cap on scanned frames (0 = all)")
    args = ap.parse_args(argv)

    path = Path(args.file)
    if not path.is_file():
        print(f"error: file not found: {path}", file=sys.stderr)
        return 2

    color = check_color(path)
    report: dict[str, Any] = {"file": str(path), "color": color}
    ok = bool(color["ok"])

    if not args.color_only:
        fps = float(((color.get("container") or {}).get("fps")) or 0.0)
        if fps <= 0.0:
            try:
                fps = float(probe_container_color(path).get("fps") or 0.0)
            except Exception:
                fps = 0.0
        temporal = check_local_flash_and_pulldown(path, fps, max_frames=max(0, args.max_frames))
        pts_jitter = check_packet_jitter(path, fps)
        av_skew = check_av_start_skew(path, fps)
        report["local_flash"] = temporal["local_flash"]
        report["pulldown"] = temporal["pulldown"]
        report["pts_jitter"] = pts_jitter
        report["av_start_skew"] = av_skew
        ok = ok and temporal["local_flash"]["ok"] and temporal["pulldown"]["ok"] and pts_jitter["ok"] and av_skew["ok"]

    report["ok"] = ok
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        _print_summary(report)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
