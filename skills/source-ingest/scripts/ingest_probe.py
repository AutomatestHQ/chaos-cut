#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""ingest_probe.py: cheap early check of raw source takes (shift-left stage "ingest", gates source-probe and source-level).

Usage:
  ingest_probe.py INPUT [INPUT ...] [--out-dir DIR] [--role presenter|broll] [--kind auto|video|audio]
                  [--listing LSF.txt] [--drive-local DIR] [--brand-kit KIT.json] [--log FILE] [--strict]

INPUT is a media file or a folder (a local mirror of one Drive job folder, or a folder of takes). Every threshold is a
house key under "ingest" in shared/house-standards.json; the script stops if a key is missing.
Originals are only read: sha256, size and mtime are taken before and after and compared.
Writes DIR/intake_report.json and DIR/intake_report.md (default DIR: ./intake).
Exit: 0 pass or warn, 1 any fail (or any warn with --strict), 2 usage or tool error.
"""
from __future__ import annotations

import argparse
import array
import datetime as dt
import hashlib
import json
import math
import os
import re
import shutil
import statistics
import struct
import subprocess
import sys
import unicodedata
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
HOUSE = REPO / "shared" / "house-standards.json"
SOURCE_FEASIBILITY_SCRIPT = REPO / "skills" / "video-qa-gate" / "scripts" / "source_feasibility.py"
SOURCE_FEASIBILITY_SCHEMA = "retro.source_feasibility.v1"
VIDEO_EXT = {".mp4", ".mov", ".m4v", ".mkv", ".webm", ".3gp", ".avi"}
AUDIO_EXT = {".wav", ".m4a", ".aac", ".mp3", ".opus", ".ogg", ".oga", ".flac", ".wma", ".amr"}
DOC_EXT = {".docx", ".doc", ".gdoc", ".txt", ".md", ".odt", ".pdf"}
WA_NAME = re.compile(r"^(VID|AUD|PTT|IMG|DOC)-?\d{8}-WA\d+", re.I)
CAM_NAME = re.compile(r"^.+_\d{6}_\d+\.(mp4|mov)$", re.I)
DONE_PREFIX = re.compile(r"^\(\s*done\s*\)\s*", re.I)
ORIGINAL_HINT = "Ask the presenter for the original camera file (shared Drive folder, or send it as a Document), not a chat video."


def house() -> dict:
    data = json.loads(HOUSE.read_text(encoding="utf-8"))
    if "ingest" not in data:
        sys.exit("house key ingest missing from shared/house-standards.json")
    return data["ingest"]


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def frac(s) -> float:
    if not s:
        return 0.0
    n, _, d = str(s).partition("/")
    try:
        return float(n) / float(d or 1) if float(d or 1) else 0.0
    except ValueError:
        return 0.0


def top_boxes(path: Path) -> list:
    out: list = []
    try:
        with open(path, "rb") as f:
            while len(out) < 6:
                hdr = f.read(8)
                if len(hdr) < 8:
                    break
                size, typ = struct.unpack(">I4s", hdr)
                out.append(typ.decode("latin1"))
                if size == 1:
                    size = struct.unpack(">Q", f.read(8))[0]
                    f.seek(size - 16, 1)
                elif size == 0:
                    break
                else:
                    f.seek(size - 8, 1)
    except (OSError, struct.error):
        pass
    return out


def probe(path: Path) -> dict:
    p = subprocess.run(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)], capture_output=True, text=True, timeout=30)
    if p.returncode != 0:
        return {"error": (p.stderr or "ffprobe failed").strip()[:300]}
    return json.loads(p.stdout or "{}")


def rotation_of(v: dict) -> int:
    for sd in v.get("side_data_list") or []:
        if "rotation" in sd:
            return int(round(float(sd["rotation"]))) % 360
    tag = (v.get("tags") or {}).get("rotate")
    return int(round(float(tag))) % 360 if tag else 0


def frame_timing(path: Path, max_frames: int = 3000) -> dict:
    p = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-read_intervals", "%+#" + str(max_frames),
                        "-show_entries", "frame=pts_time", "-of", "csv=p=0", str(path)], capture_output=True, text=True, timeout=60)
    ts = []
    for x in p.stdout.split():
        x = x.split(",")[0]
        if x not in ("N/A", ""):
            ts.append(float(x))
    ts.sort()
    if len(ts) < 3:
        return {"frames_checked": len(ts), "jitter_frames": None, "odd_steps": None}
    steps = [b - a for a, b in zip(ts, ts[1:])]
    med = statistics.median(steps)
    jitter = max(abs(s - med) for s in steps) / med if med else 99.0
    odd = sum(1 for s in steps if med and abs(s - med) / med > 0.25)
    return {"frames_checked": len(ts), "median_step_s": round(med, 5), "jitter_frames": round(jitter, 4), "odd_steps": odd}


def db(v: float):
    return round(20 * math.log10(v), 2) if v > 0 else None


def audio_stats(path: Path, channels: int, clip_dbfs: float) -> dict:
    """Peak, RMS, clipped-sample count and longest run of consecutive clipped samples within one channel."""
    p = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-i", str(path), "-map", "0:a:0", "-f", "f32le", "-acodec", "pcm_f32le", "-"],
                       capture_output=True, timeout=180)
    a = array.array("f")
    a.frombytes(p.stdout[: (len(p.stdout) // 4) * 4])
    n = len(a)
    if n == 0:
        return {"decoded_samples": 0}
    ch = max(channels, 1)
    thr = 10 ** (clip_dbfs / 20)
    peak = 0.0
    sq = 0.0
    clipped = 0
    longest = 0
    run = [0] * ch
    for i, x in enumerate(a):
        ax = abs(x)
        peak = max(peak, ax)
        sq += x * x
        k = i % ch
        if ax >= thr:
            clipped += 1
            run[k] += 1
            longest = max(longest, run[k])
        else:
            run[k] = 0
    return {"decoded_samples": n, "peak_dbfs": db(peak), "rms_dbfs": db(math.sqrt(sq / n)),
            "clipped_samples": clipped, "longest_clipped_run": longest}


class Checks:
    def __init__(self) -> None:
        self.items: list = []

    def add(self, cid: str, verdict: str, measured, reason: str, hint: str = "") -> None:
        item = {"id": cid, "verdict": verdict, "measured": measured, "reason": reason}
        if hint:
            item["fix_hint"] = hint
        self.items.append(item)

    @property
    def verdict(self) -> str:
        v = [i["verdict"] for i in self.items]
        return "fail" if "fail" in v else "warn" if "warn" in v else "pass"


def check_file(path: Path, H: dict, role: str, kind: str) -> dict:
    st0 = path.stat()
    digest0 = sha256(path)
    c = Checks()
    info: dict = {"file": path.name, "bytes": st0.st_size, "sha256": digest0}
    pr = probe(path)
    if "error" in pr:
        c.add("readable", "fail", None, "ffprobe cannot read the file: " + pr["error"], "The file is damaged or incomplete; download or send it again.")
        return finish(path, info, c, st0, digest0)
    streams = pr.get("streams") or []
    vids = [s for s in streams if s.get("codec_type") == "video" and not (s.get("disposition") or {}).get("attached_pic")]
    auds = [s for s in streams if s.get("codec_type") == "audio"]
    ftype = "video" if vids else "audio" if auds else "none"
    info["type"] = ftype
    if kind != "auto" and ftype != kind:
        c.add("kind", "fail", ftype, "expected " + kind + " but the file is " + ftype, "Check that the right file was sent.")
    fmt = pr.get("format") or {}
    dur = float(fmt.get("duration") or 0)
    info["duration_s"] = round(dur, 3)
    info["container"] = fmt.get("format_name")
    if ftype == "none":
        c.add("streams", "fail", None, "no audio or video stream", "Send the media file again.")
        return finish(path, info, c, st0, digest0)
    if dur < H["duration_min_s"]:
        c.add("duration", "fail", round(dur, 3), "clip is shorter than the minimum", "Send the full take.")
    else:
        c.add("duration", "pass", round(dur, 3), "duration ok")

    boxes = top_boxes(path) if path.suffix.lower() in {".mp4", ".mov", ".m4v", ".m4a"} else []
    sig = []
    if WA_NAME.match(path.name):
        sig.append("WhatsApp file name (VID/AUD/PTT-date-WAnnnn)")
    if "beam" in boxes:
        sig.append("'beam' box after ftyp (seen only in the WhatsApp copies on the box)")
    info["top_boxes"] = boxes
    info["messenger_signatures"] = sig

    V = H["video"]
    fps_for_scale = 30.0
    if ftype == "video":
        v = vids[0]
        rot = rotation_of(v)
        w, h = int(v.get("width") or 0), int(v.get("height") or 0)
        dw, dh = (h, w) if rot in (90, 270) else (w, h)
        short, long_ = min(dw, dh), max(dw, dh)
        r_fps, a_fps = frac(v.get("r_frame_rate")), frac(v.get("avg_frame_rate"))
        fps = a_fps or r_fps
        fps_for_scale = fps
        timing = frame_timing(path)
        vbr = v.get("bit_rate")
        if not vbr and fmt.get("bit_rate") and not auds:
            vbr = fmt.get("bit_rate")
        if vbr:
            vbr = int(vbr)
        elif dur:
            abr = int((auds[0].get("bit_rate") if auds else 0) or 0)
            vbr = max(int(int(fmt.get("size", 0)) * 8 / dur) - abr, 0)
        else:
            vbr = 0
        info["video"] = {"codec": v.get("codec_name"), "profile": v.get("profile"), "stored_size": str(w) + "x" + str(h),
                         "display_size": str(dw) + "x" + str(dh), "rotation_deg": rot, "r_frame_rate": v.get("r_frame_rate"),
                         "avg_frame_rate": v.get("avg_frame_rate"), "fps": round(fps, 3), "timing": timing, "bitrate_bps": vbr,
                         "pix_fmt": v.get("pix_fmt"), "color_range": v.get("color_range"), "color_space": v.get("color_space"),
                         "color_transfer": v.get("color_transfer"), "color_primaries": v.get("color_primaries")}
        size = str(dw) + "x" + str(dh)
        if role == "presenter":
            if short < V["min_short_side_px"] or long_ < V["min_long_side_px"]:
                up = max(V["min_short_side_px"] / max(short, 1), V["min_long_side_px"] / max(long_, 1))
                c.add("resolution", "fail", size, "below the delivery size; filling the frame needs about %.2fx upscaling, which cannot add detail" % up, ORIGINAL_HINT)
            else:
                c.add("resolution", "pass", size, "at least the delivery size")
            if dw > dh:
                c.add("orientation", "warn", size, "landscape picture for a vertical delivery; cropping loses most of the width", "Shoot vertical (portrait) next time.")
        else:
            c.add("resolution", "pass" if short >= 720 else "warn", size, "B-roll role: resolution recorded")
        if rot:
            c.add("rotation", "pass", rot, "rotation metadata present; display size %sx%s is used, and the conform step must apply the rotation" % (dw, dh))
        if fps < V["fps_fail_below"]:
            c.add("fps", "fail", round(fps, 3), "frame rate too low for smooth motion", "Record at 30 or 60 fps.")
        elif any(abs(fps - f) <= V["fps_tolerance"] or abs(fps - f * 1000 / 1001) <= V["fps_tolerance"] for f in V["fps_allowed"]):
            c.add("fps", "pass", round(fps, 3), "30 or 60 fps")
        else:
            c.add("fps", "warn", round(fps, 3), "frame rate is not 30 or 60; it will be conformed", "Lock the camera at 30 or 60 fps.")
        jit = timing.get("jitter_frames")
        vfr = (jit is not None and jit > V["vfr_jitter_frames_max"]) or abs(r_fps - a_fps) > 0.01 * max(r_fps, 1.0)
        info["video"]["frame_rate_mode"] = "VFR" if vfr else "CFR"
        if vfr:
            c.add("frame_rate_mode", "warn", "VFR (jitter %s frames, odd steps %s)" % (jit, timing.get("odd_steps")), "variable frame rate; conform to CFR before cutting", "Conform once with picture.conform_vf; no resend needed.")
        else:
            c.add("frame_rate_mode", "pass", "CFR", "constant frame rate")
        if role == "presenter":
            scale = (short * long_) / float(V["min_short_side_px"] * V["min_long_side_px"]) * (max(fps_for_scale, 1.0) / 30.0)
            fail_bps = V["bitrate_fail_bps_1080x1920_30"] * scale
            warn_bps = V["bitrate_warn_bps_1080x1920_30"] * scale
            mbps = round(vbr / 1e6, 2)
            if vbr < fail_bps:
                c.add("video_bitrate", "fail", str(mbps) + " Mbps", "far below the %.1f Mbps expected for this size and fps; heavy compression" % (fail_bps / 1e6), ORIGINAL_HINT)
            elif vbr < warn_bps:
                c.add("video_bitrate", "warn", str(mbps) + " Mbps", "below the %.1f Mbps expected for this size and fps; possible recompression" % (warn_bps / 1e6), "Check how the file was sent; ask for the original if it went through a messenger.")
            else:
                c.add("video_bitrate", "pass", str(mbps) + " Mbps", "bitrate ok for this size and fps")
        tr = v.get("color_transfer")
        col = "range=%s space=%s transfer=%s" % (v.get("color_range"), v.get("color_space"), tr)
        if tr in V["hdr_transfers"]:
            c.add("colour", "warn", tr, "HDR transfer; tonemap once at conform", "Tonemap with picture.hdr_tonemap_vf.")
        elif not v.get("color_space") or not tr:
            c.add("colour", "warn", col, "colour tags missing; players may shift colours", "Tag bt709 at conform.")
        else:
            c.add("colour", "pass", col, "colour tagged")

    A = H["audio"]
    if not auds:
        if role == "presenter":
            c.add("audio_stream", "fail", 0, "no audio stream", "Send the take with its sound.")
    else:
        a = auds[0]
        sr, chn = int(a.get("sample_rate") or 0), int(a.get("channels") or 0)
        abr = int(a.get("bit_rate") or 0)
        codec = a.get("codec_name") or ""
        lossless = codec.startswith("pcm_") or codec in ("flac", "alac")
        st = audio_stats(path, chn, A["clip_level_dbfs"])
        info["audio"] = {"codec": codec, "sample_rate_hz": sr, "channels": chn, "bitrate_bps": abr or None, "lossless": lossless, **st}
        if sr == A["sample_rate_hz"]:
            c.add("audio_sample_rate", "pass", sr, "house sample rate")
        elif sr < A["sample_rate_fail_below_hz"]:
            c.add("audio_sample_rate", "fail", sr, "sample rate too low; muffled voice, typical of voice notes", "Send the original recording, not a voice note.")
        else:
            c.add("audio_sample_rate", "warn", sr, "not the house sample rate; will be resampled", "Record at 48 kHz if the app allows.")
        if chn > 2:
            c.add("audio_channels", "warn", chn, "more than 2 channels", "Downmix to mono or stereo.")
        else:
            c.add("audio_channels", "pass", chn, "mono or stereo")
        if not lossless and abr and abr < A["lossy_bitrate_warn_bps"] * max(chn, 1):
            c.add("audio_bitrate", "warn", abr, "low audio bitrate", "Send the original recording.")
        pk, rms = st.get("peak_dbfs"), st.get("rms_dbfs")
        if st.get("decoded_samples", 0) == 0:
            c.add("audio_level", "fail", None, "audio stream cannot be decoded", "Send the file again.")
        elif pk is None or pk < A["silent_peak_dbfs"]:
            c.add("audio_level", "fail", pk, "audio is silent or nearly silent", "Check the microphone was on; re-record.")
        else:
            if st["longest_clipped_run"] >= A["clip_run_samples_fail"]:
                c.add("audio_clipping", "fail", "peak %s dBFS, longest clipped run %s samples" % (pk, st["longest_clipped_run"]), "flat-topped clipping; distortion cannot be fully repaired", "Lower the input gain and re-record if possible.")
            elif pk > A["peak_warn_dbfs"]:
                c.add("audio_clipping", "warn", "peak %s dBFS" % pk, "peaks very close to full scale; clipping risk", "Leave more headroom when recording.")
            else:
                c.add("audio_clipping", "pass", "peak %s dBFS" % pk, "headroom ok")
            if rms is not None and rms < A["low_rms_warn_dbfs"]:
                c.add("audio_level", "warn", "RMS %s dBFS" % rms, "very quiet recording; boosting raises noise", "Move the mic closer (20-30 cm).")
            else:
                c.add("audio_level", "pass", "RMS %s dBFS" % rms, "level ok")
    if sig:
        low = any(i["id"] in ("resolution", "video_bitrate") and i["verdict"] in ("fail", "warn") for i in c.items)
        c.add("messenger_signature", "fail" if low else "warn", "; ".join(sig),
              "file looks like a messenger copy" + (" and is below delivery quality" if low else ", but its quality is acceptable"), ORIGINAL_HINT)
    elif ftype == "video" and CAM_NAME.match(path.name):
        info["name_pattern"] = "camera-app name <topic>_<HHMMSS>_<n>, as in the Drive job folders"
    return finish(path, info, c, st0, digest0)


def finish(path: Path, info: dict, c: Checks, st0, digest0: str) -> dict:
    st1 = path.stat()
    same = sha256(path) == digest0 and st1.st_size == st0.st_size and st1.st_mtime_ns == st0.st_mtime_ns
    c.add("original_unchanged", "pass" if same else "fail", same, "original untouched" if same else "the original changed during the check")
    info["checks"] = c.items
    info["verdict"] = c.verdict
    return info


# ---------- Drive job folder convention (generic, brand-agnostic) ----------

def norm_title(name: str) -> str:
    s = unicodedata.normalize("NFC", name).strip().rstrip("/").strip()
    s = DONE_PREFIX.sub("", s)
    return re.sub(r"\s+", " ", s).strip().casefold()


def is_done(name: str) -> bool:
    return bool(DONE_PREFIX.match(unicodedata.normalize("NFC", name).strip()))


def drive_jobs_from_listing(text: str) -> dict:
    """Parse the output of: rclone lsf -R --format pitsi (path;id;time;size;id) of a Drive root folder.

    rclone paths carry no parent id, so when two folders share a name their files cannot be told apart: the files are
    listed once under 'shared_files' on each of them and the duplicate is flagged (never merged)."""
    folders: list = []
    files: dict = {}
    for line in text.splitlines():
        if not line.strip():
            continue
        parts = line.split(";")
        path = parts[0]
        fid = parts[1] if len(parts) > 1 else ""
        size = int(parts[3]) if len(parts) > 3 and parts[3].lstrip("-").isdigit() else None
        segs = path.split("/")
        if len(segs) == 2 and segs[1] == "":
            folders.append({"folder": segs[0], "id": fid, "files": []})
        elif len(segs) >= 2 and segs[-1] != "":
            files.setdefault(segs[0], []).append({"name": "/".join(segs[1:]), "id": fid, "bytes": size})
        elif len(segs) == 1 and segs[0]:
            files.setdefault("", []).append({"name": segs[0], "id": fid, "bytes": size})
    names = [f["folder"] for f in folders]
    for f in folders:
        f["files"] = list(files.get(f["folder"], []))
        if names.count(f["folder"]) > 1:
            f["files_shared_between_duplicates"] = True
    return classify_jobs(folders)


def drive_jobs_from_local(root: Path) -> dict:
    jobs = []
    for d in sorted(p for p in root.iterdir() if p.is_dir()):
        files = [{"name": str(f.relative_to(d)), "id": None, "bytes": f.stat().st_size} for f in sorted(d.rglob("*")) if f.is_file()]
        jobs.append({"folder": d.name, "id": None, "files": files})
    return classify_jobs(jobs)


def classify_jobs(jobs: list) -> dict:
    groups: dict = {}
    for j in jobs:
        j["done"] = is_done(j["folder"])
        j["title"] = norm_title(j["folder"])
        j["status"] = "done" if j["done"] else "pending"
        takes = [f for f in j["files"] if Path(f["name"]).suffix.lower() in VIDEO_EXT | AUDIO_EXT]
        docs = [f for f in j["files"] if Path(f["name"]).suffix.lower() in DOC_EXT]
        j["takes"] = [f["name"] for f in takes]
        j["script_docs"] = [f["name"] for f in docs]
        j["flags"] = []
        if not j["done"]:
            if not takes:
                j["flags"].append("no take in folder")
            if len(takes) > 1:
                j["flags"].append("%d takes: pick the approved one" % len(takes))
            if not docs:
                j["flags"].append("no script document")
        groups.setdefault(j["title"], []).append(j["folder"])
    dups = []
    for title, names in groups.items():
        if len(names) > 1:
            dups.append({"title": title, "folders": names})
            for j in jobs:
                if j["title"] == title:
                    j["flags"].append("duplicate folder title: flag, do not merge")
    return {"jobs": jobs, "pending": [j["folder"] for j in jobs if not j["done"]], "done": [j["folder"] for j in jobs if j["done"]], "duplicates": dups}


def _recompute_verdict(items: list) -> str:
    vs = [i["verdict"] for i in items]
    return "fail" if "fail" in vs else "warn" if "warn" in vs else "pass"


def _add_file_check(frep: dict, cid: str, verdict: str, measured, reason: str, hint: str = "") -> None:
    item = {"id": cid, "verdict": verdict, "measured": measured, "reason": reason}
    if hint:
        item["fix_hint"] = hint
    frep["checks"].append(item)
    frep["verdict"] = _recompute_verdict(frep["checks"])


def run_source_feasibility(files: list[Path], rep: dict, out: Path, a, inputs_resolved: set[Path]) -> dict:
    """Invoke skills/video-qa-gate/scripts/source_feasibility.py on presenter plate video and record explicit status."""
    sf_out = Path(a.feasibility_out) if a.feasibility_out else (out / "data" / "source_feasibility.json")
    presenter_videos = [
        (p, frep) for p, frep in zip(files, rep["files"])
        if a.role == "presenter"
        and frep.get("type") == "video"
        and not any(c["id"] == "readable" and c["verdict"] == "fail" for c in frep["checks"])
    ]
    if a.skip_feasibility:
        return {"status": "skipped", "reason": "explicit --skip-feasibility"}
    if not presenter_videos:
        reason = "no readable presenter video in input" if a.role == "presenter" else f"role={a.role} (not presenter)"
        if a.alpha:
            return {"status": "fail", "error": f"--alpha passed but {reason}"}
        return {"status": "skipped", "reason": reason}
    if not a.alpha:
        for p, frep in presenter_videos:
            _add_file_check(
                frep,
                "source_feasibility",
                "warn",
                "deferred",
                "alpha matte not provided; pass --alpha ALPHA.mkv to run source_feasibility.py during ingest",
                f"Run skills/video-qa-gate/scripts/source_feasibility.py scan --plate {p.name} --alpha <ALPHA.mkv> --window-s <S> --out {sf_out} (or pass --skip-feasibility to opt out).",
            )
        return {
            "status": "deferred",
            "reason": "no --alpha matte provided yet",
            "expected_out": str(sf_out),
            "script": str(SOURCE_FEASIBILITY_SCRIPT),
        }
    alpha_path = Path(a.alpha)
    if len(presenter_videos) != 1:
        msg = f"--alpha applies to exactly 1 presenter video, found {len(presenter_videos)}"
        for _, frep in presenter_videos:
            _add_file_check(frep, "source_feasibility", "fail", len(presenter_videos), msg, "Run ingest_probe.py on one presenter plate when passing --alpha.")
        return {"status": "fail", "error": msg, "out": str(sf_out)}
    plate, frep = presenter_videos[0]
    if not alpha_path.is_file():
        msg = f"alpha matte not found: {alpha_path}"
        _add_file_check(frep, "source_feasibility", "fail", str(alpha_path), msg, "Pass a valid presenter alpha matte path to --alpha.")
        return {"status": "fail", "error": msg, "out": str(sf_out)}
    if not SOURCE_FEASIBILITY_SCRIPT.is_file():
        msg = f"source_feasibility.py not found: {SOURCE_FEASIBILITY_SCRIPT}"
        _add_file_check(frep, "source_feasibility", "fail", str(SOURCE_FEASIBILITY_SCRIPT), msg)
        return {"status": "fail", "error": msg, "out": str(sf_out)}
    if sf_out.resolve() in inputs_resolved or sf_out.resolve() == alpha_path.resolve():
        msg = f"refusing to overwrite an input file with {sf_out}"
        _add_file_check(frep, "source_feasibility", "fail", str(sf_out), msg)
        return {"status": "fail", "error": msg, "out": str(sf_out)}
    dur = float(frep.get("duration_s") or 0.0)
    if a.feasibility_window_s is not None:
        win_s = float(a.feasibility_window_s)
    elif dur > 0.6:
        win_s = round(min(6.0, dur - 0.1), 2)
    else:
        win_s = max(0.1, round(dur * 0.8, 2))
    sf_out.parent.mkdir(parents=True, exist_ok=True)
    py_bin = os.environ.get("VP_PYTHON") or sys.executable
    cmd = [
        py_bin, str(SOURCE_FEASIBILITY_SCRIPT), "scan",
        "--plate", str(plate),
        "--alpha", str(alpha_path),
        "--window-s", str(win_s),
        "--out", str(sf_out),
        "--source", plate.name,
        "--panel-h", str(a.feasibility_panel_h),
    ]
    if a.feasibility_fps is not None:
        cmd += ["--sample-fps", str(a.feasibility_fps)]
    if a.feasibility_pin:
        cmd += ["--pin", str(a.feasibility_pin)]
    proc = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=600)
    if proc.returncode != 0:
        detail = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()[:300]
        msg = f"source_feasibility.py exited {proc.returncode}: {detail}"
        _add_file_check(frep, "source_feasibility", "fail", proc.returncode, msg, "Verify plate/alpha dimensions, frame count, and YuNet model.")
        return {"status": "fail", "rc": proc.returncode, "out": str(sf_out), "error": detail}
    if not sf_out.is_file():
        msg = f"source_feasibility.py exited 0 but did not write {sf_out}"
        _add_file_check(frep, "source_feasibility", "fail", str(sf_out), msg)
        return {"status": "fail", "rc": 0, "out": str(sf_out), "error": msg}
    try:
        sf_data = json.loads(sf_out.read_text(encoding="utf-8"))
        if not isinstance(sf_data, dict) or sf_data.get("schema") != SOURCE_FEASIBILITY_SCHEMA or not isinstance(sf_data.get("checks"), dict):
            raise ValueError(f"expected schema {SOURCE_FEASIBILITY_SCHEMA} with checks dict")
    except (OSError, ValueError) as exc:
        msg = f"invalid source_feasibility.json at {sf_out}: {exc}"
        _add_file_check(frep, "source_feasibility", "fail", str(sf_out), msg)
        return {"status": "fail", "rc": 0, "out": str(sf_out), "error": msg}
    summary = {k: bool(v.get("feasible")) for k, v in sf_data["checks"].items() if isinstance(v, dict)}
    _add_file_check(frep, "source_feasibility", "pass", str(sf_out), "source_feasibility.json written")
    return {"status": "ok", "rc": 0, "out": str(sf_out), "window_s": win_s, "checks": summary}


def md_report(rep: dict) -> str:
    L = ["# Intake report: " + rep["verdict"].upper(), "", "Generated " + rep["generated"] + " | role " + rep["role"] + " | thresholds: house keys ingest.*", ""]
    sf = rep.get("source_feasibility")
    if sf:
        detail = sf.get("out") or sf.get("expected_out") or sf.get("reason") or sf.get("error") or ""
        L += ["## Source feasibility", "", f"Status: {sf.get('status')} | {detail}", ""]
    dj = rep.get("drive_jobs")
    if dj:
        L += ["## Drive job folders", "", "Pending: %d | done: %d | duplicate titles: %d" % (len(dj["pending"]), len(dj["done"]), len(dj["duplicates"])), ""]
        for j in dj["jobs"]:
            L.append("- " + j["status"] + ": " + j["folder"].strip() + " | takes %d | docs %d" % (len(j["takes"]), len(j["script_docs"])) + (" | flags: " + "; ".join(j["flags"]) if j["flags"] else ""))
        L.append("")
    for f in rep["files"]:
        L += ["## " + f["file"] + ": " + f["verdict"].upper(), "", "sha256 " + f["sha256"] + " | " + str(f["bytes"]) + " bytes | type " + str(f.get("type")) + " | " + str(f.get("duration_s")) + " s", ""]
        v = f.get("video")
        if v:
            L.append("Video: %s %s (rotation %s deg), %s fps %s, %.2f Mbps, %s, range %s, space %s, transfer %s" % (
                v["codec"], v["display_size"], v["rotation_deg"], v["fps"], v["frame_rate_mode"], v["bitrate_bps"] / 1e6, v.get("pix_fmt"),
                v.get("color_range"), v.get("color_space"), v.get("color_transfer")))
        a = f.get("audio")
        if a:
            L.append("Audio: %s %s Hz, %s ch, peak %s dBFS, RMS %s dBFS, longest clipped run %s" % (
                a["codec"], a["sample_rate_hz"], a["channels"], a.get("peak_dbfs"), a.get("rms_dbfs"), a.get("longest_clipped_run")))
        L += ["", "| Check | Verdict | Measured | Reason | Fix hint |", "| --- | --- | --- | --- | --- |"]
        for c in f["checks"]:
            L.append("| %s | %s | %s | %s | %s |" % (c["id"], c["verdict"], c["measured"], c["reason"], c.get("fix_hint", "")))
        L.append("")
    return "\n".join(L) + "\n"


def collect(inputs: list) -> list:
    out: list = []
    for s in inputs:
        p = Path(s)
        if p.is_dir():
            out += sorted(q for q in p.rglob("*") if q.is_file() and q.suffix.lower() in VIDEO_EXT | AUDIO_EXT)
        elif p.is_file():
            out.append(p)
        else:
            raise FileNotFoundError(s)
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("inputs", nargs="*")
    ap.add_argument("--out-dir", default="intake")
    ap.add_argument("--role", choices=["presenter", "broll"], default="presenter")
    ap.add_argument("--kind", choices=["auto", "video", "audio"], default="auto")
    ap.add_argument("--listing", help="saved output of: rclone lsf -R --format pitsi DRIVE_ROOT")
    ap.add_argument("--drive-local", help="local mirror of a Drive root folder (one subfolder per job)")
    ap.add_argument("--brand-kit", help="brand kit JSON; reads sources.drive_folder_id into the report")
    ap.add_argument("--strict", action="store_true", help="exit 1 on warn too")
    ap.add_argument("--log", help="append a one-line summary to this log")
    ap.add_argument("--alpha", help="real presenter matte ALPHA.mkv to run skills/video-qa-gate/scripts/source_feasibility.py scan")
    ap.add_argument("--feasibility-out", help="output path for source_feasibility.json (default: <out-dir>/data/source_feasibility.json)")
    ap.add_argument("--feasibility-window-s", type=float, help="window seconds for source_feasibility.py scan")
    ap.add_argument("--feasibility-fps", type=float, help="optional --sample-fps for source_feasibility.py scan")
    ap.add_argument("--feasibility-panel-h", type=float, default=1060.0, help="panel height for source_feasibility.py scan")
    ap.add_argument("--feasibility-pin", help="optional retro.source_window_pin.v1 JSON passed to source_feasibility.py --pin")
    ap.add_argument("--skip-feasibility", action="store_true", help="explicitly opt out of source_feasibility.py during ingest")
    a = ap.parse_args(argv)
    for tool in ("ffprobe", "ffmpeg"):
        if not shutil.which(tool):
            print(tool + " not found", file=sys.stderr)
            return 2
    H = house()
    try:
        files = collect(a.inputs)
    except FileNotFoundError as e:
        print("not found: " + str(e), file=sys.stderr)
        return 2
    rep: dict = {"schema": "video-producer/intake-report/v1", "generated": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
                 "role": a.role, "thresholds": H, "files": []}
    if a.brand_kit:
        kit = json.loads(Path(a.brand_kit).read_text(encoding="utf-8"))
        rep["drive_folder_id"] = (kit.get("sources") or {}).get("drive_folder_id") or (os.environ.get("VP_DRIVE_FOLDER_ID") or "").strip() or None
    if a.listing:
        rep["drive_jobs"] = drive_jobs_from_listing(Path(a.listing).read_text(encoding="utf-8"))
    elif a.drive_local:
        rep["drive_jobs"] = drive_jobs_from_local(Path(a.drive_local))
    if not files and not rep.get("drive_jobs"):
        print("no media files found", file=sys.stderr)
        return 2
    inputs_resolved = {p.resolve() for p in files}
    for p in files:
        rep["files"].append(check_file(p, H, a.role, a.kind))
    out = Path(a.out_dir)
    for name in ("intake_report.json", "intake_report.md"):
        if (out / name).resolve() in inputs_resolved:
            print("refusing to overwrite an input", file=sys.stderr)
            return 2
    rep["source_feasibility"] = run_source_feasibility(files, rep, out, a, inputs_resolved)
    verdicts = [f["verdict"] for f in rep["files"]]
    if rep["source_feasibility"].get("status") == "fail":
        verdicts.append("fail")
    rep["verdict"] = "fail" if "fail" in verdicts else "warn" if "warn" in verdicts else "pass"
    out.mkdir(parents=True, exist_ok=True)
    (out / "intake_report.json").write_text(json.dumps(rep, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (out / "intake_report.md").write_text(md_report(rep), encoding="utf-8")
    for f in rep["files"]:
        bad = " ".join(c["id"] + "=" + c["verdict"] for c in f["checks"] if c["verdict"] != "pass")
        print(f["verdict"].upper().ljust(4) + " " + f["file"] + "  " + bad)
    sf = rep["source_feasibility"]
    sf_note = sf.get("out") or sf.get("expected_out") or sf.get("reason") or sf.get("error") or ""
    print("SOURCE_FEASIBILITY " + str(sf.get("status", "unknown")).upper() + "  " + sf_note)
    if rep.get("drive_jobs"):
        dj = rep["drive_jobs"]
        print("DRIVE jobs=%d pending=%d done=%d duplicates=%d" % (len(dj["jobs"]), len(dj["pending"]), len(dj["done"]), len(dj["duplicates"])))
    print("OVERALL " + rep["verdict"].upper() + "  report: " + str(out / "intake_report.md"))
    if a.log:
        with open(a.log, "a", encoding="utf-8") as lf:
            lf.write(rep["generated"] + " ingest_probe verdict=" + rep["verdict"] + " files=" + str(len(rep["files"])) + "\n")
    if rep["verdict"] == "fail" or (a.strict and rep["verdict"] == "warn"):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
