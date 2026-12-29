#!/usr/bin/env python3
"""Provenance stamp for delivered renders: applied once, at delivery, on the first and last few seconds only.

Owner decision 2026-12-15 09:52 (pt167u): keep the hidden provenance mark, but stop re-encoding the whole video for it,
and remove the rule and its enforcement. So nothing here gates a merge, a delivery or an upload, and there are no
quality thresholds. 'report' prints what it finds and exits 0 unless --require-trusted-c2pa (or CHAOSCUT_REQUIRE_TRUSTED_C2PA=1) is set.

What 'stamp' writes (one call, from the shared delivery step of every template):
  1. Invisible frame watermark (invisible-watermark dwtDctSvd on the U channel) on the head and tail only. The cuts snap
     to keyframes, so only those GOPs are re-encoded (same codec settings as the master) and the middle is stream-copied
     bit for bit. Audio is copied.
  2. Container comment and description tags.
  3. C2PA manifest (trainedAlgorithmicMedia, generator JPEG as ingredient) when --ingredient and keys are given. Signing
     rewrites the container only; it never re-encodes.
Settings live in shared/house-standards.json under publish_gate.hidden_markers.
Run with the provenance venv python (docs/setup/dependencies.json, venv "provenance"; PROV_PYTHON points at it):
  hidden_markers.py stamp --in MASTER.mp4 --out FINAL.mp4 [--ingredient J.jpg --keys DIR] [--head-s 2 --tail-s 2]
  hidden_markers.py sign-c2pa --in A --out B --ingredient J.jpg --keys DIR
  hidden_markers.py report --video FINAL.mp4 [--json] [--require-trusted-c2pa]"""
from __future__ import annotations

import argparse
import concurrent.futures
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import types
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / "shared/scripts"))
import house_standards  # noqa: E402


def cfg(key: str):
    return house_standards.get("publish_gate.hidden_markers." + key)


def _imwatermark():
    try:
        import imwatermark
        return imwatermark
    except ModuleNotFoundError as e:
        if e.name != "torch":
            raise
        # invisible-watermark 0.2.0 imports rivaGan (torch) eagerly although dwtDctSvd never uses it.
        stub = types.ModuleType("imwatermark.rivaGan")

        class _NoRiva:
            def __init__(self, *a, **k):
                raise RuntimeError("rivaGan needs torch; only dwtDct and dwtDctSvd are used here")

            @classmethod
            def loadModel(cls):
                raise RuntimeError("rivaGan needs torch")

        stub.RivaWatermark = _NoRiva
        sys.modules["imwatermark.rivaGan"] = stub
        import imwatermark
        return imwatermark


def _scales(scale: int | None = None) -> list[int]:
    return [0, int(cfg("watermark.scale") if scale is None else scale), 0]   # channel order Y, U, V: the mark lives in U


def _run(cmd: list[str], **kw) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, check=True, timeout=kw.pop("timeout", 900), **kw)


def _probe(path: str) -> dict:
    j = json.loads(_run(["ffprobe", "-v", "error", "-show_entries",
                         "stream=index,codec_type,codec_name,profile,level,width,height,r_frame_rate,color_space,pix_fmt"
                         ":format=duration", "-of", "json", path]).stdout)
    v = [s for s in j.get("streams", []) if s.get("codec_type") == "video"]
    if not v:
        raise SystemExit(f"no video stream found in {path}")
    st = dict(v[0])
    st["duration"] = float(j.get("format", {}).get("duration") or 0)
    num, den = (st.get("r_frame_rate") or "30/1").split("/")
    st["fps"] = float(num) / float(den or 1)
    st["has_audio"] = any(s.get("codec_type") == "audio" for s in j.get("streams", []))
    return st


def _decode_vf(color_space: str | None) -> list[str]:
    if (color_space or "").lower() == "bt709":
        return ["-vf", "scale=in_color_matrix=bt709:in_range=tv:flags=bicubic+accurate_rnd"]
    return []


def keyframes(path: str) -> list[float]:
    out = _run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-skip_frame", "nokey",
                "-show_entries", "frame=pts_time", "-of", "csv=p=0", path]).stdout
    return sorted(float(x.strip().strip(",")) for x in out.split() if x.strip().strip(","))


def plan_cuts(kf: list[float], duration: float, head_s: float, tail_s: float) -> tuple[float, float] | None:
    """(head_cut, tail_cut) on keyframes: the first keyframe at or after head_s and the last one at or before
    duration - tail_s. None means the clip is too short to split, so the whole clip is stamped."""
    eps = 1e-3
    head = next((t for t in kf if t >= head_s - eps and t > eps), None)
    tail = next((t for t in reversed(kf) if t <= duration - tail_s + eps), None)
    if head is None or tail is None or tail <= head + eps:
        return None
    return head, tail


def _x264_params(path: str) -> list[str]:
    """Copy the settings that shape the SPS/PPS from the master's x264 SEI, so stamped GOPs and copied GOPs agree."""
    with open(path, "rb") as f:
        blob = f.read(8 * 1024 * 1024)
    m = re.search(rb"x264 - core .*? options: ([^\x00]*)", blob)
    if not m:
        return []
    opts = dict(o.split("=", 1) for o in m.group(1).decode("latin-1").split() if "=" in o)
    keep = {"cabac": "cabac", "ref": "ref", "bframes": "bframes", "b_pyramid": "b-pyramid", "weightp": "weightp",
            "8x8dct": "8x8dct", "keyint": "keyint", "keyint_min": "min-keyint", "open_gop": "open-gop",
            "chroma_qp_offset": "chroma-qp-offset", "deblock": "deblock", "direct": "direct", "weightb": "weightb"}
    parts = []
    for k, name in keep.items():
        if k in opts:
            val = opts[k]
            if k == "deblock":
                d = val.split(":")
                if d[0] == "0":
                    parts.append("no-deblock=1")
                    continue
                val = ":".join(d[1:3]) if len(d) >= 3 else "0:0"
            if k == "b_pyramid":
                val = {"0": "none", "1": "strict", "2": "normal"}.get(val, val)
            if k == "direct":
                val = {"0": "none", "1": "spatial", "2": "temporal", "3": "auto"}.get(val, val)
            if k == "cabac" and val == "0":
                parts.append("no-cabac=1")
                continue
            parts.append(f"{name}={val}")
    return ["-x264-params", ":".join(parts)] if parts else []


_WM = None


def _wm_init(payload: bytes, method: str, scales: list[int], h: int, w: int) -> None:
    global _WM
    enc = _imwatermark().WatermarkEncoder()
    enc.set_watermark("bytes", payload)
    _WM = (enc, method, scales, h, w)


def _wm_frame(buf: bytes) -> bytes:
    import numpy as np
    enc, method, scales, h, w = _WM
    fr = np.frombuffer(buf, np.uint8).reshape(h, w, 3).copy()
    return enc.encode(fr, method, scales=scales).tobytes()


def _stamp_segment(src: str, dst: str, st: dict, *, start: float | None, frames: int | None, crf: str, preset: str,
                   x264: list[str], payload: bytes, method: str, scales: list[int]) -> int:
    """Decode a span of the master, watermark every frame, re-encode it as a video-only file."""
    w, h = int(st["width"]), int(st["height"])
    din = ["ffmpeg", "-nostdin", "-v", "error"] + (["-ss", f"{start:.6f}"] if start else []) + ["-i", src]
    din += (["-frames:v", str(frames)] if frames else []) + [*_decode_vf(st.get("color_space")), "-f", "rawvideo", "-pix_fmt", "bgr24", "-"]
    profile = (st.get("profile") or "high").lower().replace(" ", "")
    level = st.get("level")
    enc_cmd = ["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{w}x{h}",
               "-r", st["r_frame_rate"], "-i", "-",
               "-vf", "scale=out_color_matrix=bt709:out_range=tv:flags=bicubic+accurate_rnd",
               "-c:v", "libx264", "-preset", preset, "-crf", crf, "-profile:v", profile]
    if level and int(level) > 0:
        enc_cmd += ["-level:v", f"{int(level) / 10:.1f}"]
    enc_cmd += [*x264, "-pix_fmt", "yuv420p", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
                "-an", "-bsf:v", "h264_mp4toannexb", "-f", "mpegts", dst]
    dec = subprocess.Popen(din, stdout=subprocess.PIPE, stdin=subprocess.DEVNULL)
    enc = subprocess.Popen(enc_cmd, stdin=subprocess.PIPE)
    n, fb = 0, w * h * 3
    workers = max(1, min(8, (os.cpu_count() or 2) // 2))
    try:
        with concurrent.futures.ProcessPoolExecutor(workers, initializer=_wm_init, initargs=(payload, method, scales, h, w)) as ex:
            while True:
                batch = []
                while len(batch) < workers * 2:
                    buf = dec.stdout.read(fb)
                    if len(buf) < fb:
                        break
                    batch.append(buf)
                if not batch:
                    break
                for out in ex.map(_wm_frame, batch):
                    enc.stdin.write(out)
                    n += 1
                if len(batch) < workers * 2:
                    break
    finally:
        if enc.stdin:
            enc.stdin.close()
        if dec.stdout:
            dec.stdout.close()
        erc, drc = enc.wait(), dec.wait()
    if erc or drc or n == 0:
        raise SystemExit(f"stamp segment failed (decoder {drc}, encoder {erc}, frames {n})")
    return n


_EP_MOD = None


def _ep():
    global _EP_MOD
    if _EP_MOD is None:
        import importlib.util
        spec = importlib.util.spec_from_file_location("_hm_embed_provenance", HERE / "embed_provenance.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        _EP_MOD = mod
    return _EP_MOD


def _extract_xmp_uuid_boxes(path: str) -> list[bytes]:
    """Return raw top-level MP4 XMP uuid box bytes from path (explicit size header, preserving order)."""
    ep = _ep()
    want = ep.xmp_uuid()
    boxes: list[bytes] = []
    with open(path, "rb") as f:
        for pos, typ, head, size in ep.top_level_boxes(Path(path)):
            if typ == b"uuid" and size >= head + 16:
                f.seek(pos + head)
                if f.read(16) == want:
                    payload = f.read(size - head - 16)
                    body = want + payload
                    hdr = struct.pack(">I4s", 8 + len(body), b"uuid") if 8 + len(body) <= 0xFFFFFFFF else struct.pack(">I4sQ", 1, b"uuid", 16 + len(body))
                    boxes.append(hdr + body)
    return boxes


def stamp(inp: str, out: str, *, head_s: float | None = None, tail_s: float | None = None,
          ingredient: str | None = None, keys: str | None = None, scratch: str | None = None) -> dict:
    try:
        already_c2pa = _ep().has_c2pa(Path(inp))
    except (OSError, ValueError, struct.error) as e:
        raise SystemExit(f"cannot read MP4 boxes: {e}")
    if already_c2pa and not (ingredient and keys):
        raise SystemExit("input already carries a C2PA manifest; pass --ingredient and --keys to re-sign, or stamp before C2PA signing")
    st = _probe(inp)
    if (st.get("codec_name") or "") != "h264":
        raise SystemExit("stamp expects an H.264 master (got %s)" % st.get("codec_name"))
    head_s = float(cfg("stamp.head_s") if head_s is None else head_s)
    tail_s = float(cfg("stamp.tail_s") if tail_s is None else tail_s)
    crf, preset = str(cfg("stamp.crf")), str(cfg("stamp.preset"))
    payload = str(cfg("watermark.payload")).encode()
    method, scales = str(cfg("watermark.method")), _scales()
    meta = cfg("container_metadata")
    x264 = _x264_params(inp)
    fps, dur = st["fps"], st["duration"]
    cuts = plan_cuts(keyframes(inp), dur, head_s, tail_s)
    outp = os.path.abspath(out)
    os.makedirs(os.path.dirname(outp), exist_ok=True)
    rep: dict = {"input": inp, "output": outp, "duration_s": dur}
    with tempfile.TemporaryDirectory(prefix="stamp-", dir=scratch or os.path.dirname(outp)) as td:
        kw = dict(crf=crf, preset=preset, x264=x264, payload=payload, method=method, scales=scales)
        parts = []
        if cuts is None:
            whole = os.path.join(td, "whole.ts")
            rep["stamped_frames"] = _stamp_segment(inp, whole, st, start=None, frames=None, **kw)
            rep["mode"] = "whole clip (too short to split on keyframes)"
            parts = [whole]
        else:
            hc, tc = cuts
            head, mid, tail = (os.path.join(td, n) for n in ("head.ts", "mid.ts", "tail.ts"))
            nh = _stamp_segment(inp, head, st, start=None, frames=round(hc * fps), **kw)
            # input seek lands on the keyframe at hc; -frames:v counts packets, so the copy stops right before the keyframe
            # at tc (a time-based -to also takes packets of the next GOP because dts runs ahead of pts with B-frames)
            _run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-ss", f"{hc:.6f}", "-i", inp, "-map", "0:v:0", "-c:v", "copy",
                  "-frames:v", str(round((tc - hc) * fps)), "-an", "-bsf:v", "h264_mp4toannexb", "-f", "mpegts", mid])
            nt = _stamp_segment(inp, tail, st, start=tc, frames=None, **kw)
            rep.update(mode="head and tail", head_cut_s=round(hc, 3), tail_cut_s=round(tc, 3),
                       stamped_frames=nh + nt, stamped_seconds=round(hc + dur - tc, 2))
            parts = [head, mid, tail]
        lst = os.path.join(td, "parts.txt")
        with open(lst, "w") as f:
            f.writelines(f"file '{p}'\n" for p in parts)
        video = os.path.join(td, "video.mp4")
        _run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", lst, "-map", "0:v",
              "-c", "copy", "-video_track_timescale", "15360", video])
        muxed = os.path.join(td, "muxed.mp4")
        cmd = ["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", video, "-i", inp, "-map", "0:v"]
        if st["has_audio"]:
            cmd += ["-map", "1:a"]
        cmd += ["-c", "copy", "-map_metadata", "1", "-metadata", "comment=" + meta["comment"],
                "-metadata", "description=" + meta["description"], "-movflags", "+faststart+use_metadata_tags", muxed]
        _run(cmd)
        # Preserve top-level XMP/IPTC uuid boxes (dropped by ffmpeg remux) BEFORE C2PA signing so BMFF hash covers them.
        xmp_boxes = _extract_xmp_uuid_boxes(inp)
        if xmp_boxes:
            with open(muxed, "ab") as f:
                for box in xmp_boxes:
                    f.write(box)
        rep["xmp_preserved"] = bool(xmp_boxes)
        rep["xmp_boxes_preserved"] = len(xmp_boxes)
        if ingredient and keys:
            sign_c2pa(muxed, outp, ingredient, keys)
            rep["c2pa"] = "signed"
        else:
            shutil.move(muxed, outp)
            rep["c2pa"] = "not signed (no --ingredient/--keys)"
    return rep


def sign_c2pa(inp: str, out: str, ingredient: str, keys: str) -> None:
    import c2pa
    with open(os.path.join(keys, "leaf_chain.pem"), "rb") as cf, open(os.path.join(keys, "leaf.pk8.key"), "rb") as kf:
        signer = c2pa.Signer.from_info(c2pa.C2paSignerInfo(b"es256", cf.read(), kf.read(), None))
    cv = "http://cv.iptc.org/newscodes/digitalsourcetype/"
    ing_id = "presenter-source-portrait"
    man = {"claim_generator_info": [{"name": "video-producer publish-gate", "version": "1.0"}], "title": os.path.basename(out),
           "assertions": [{"label": "c2pa.actions.v2", "data": {"actions": [
               {"action": "c2pa.created", "digitalSourceType": cv + "compositeWithTrainedAlgorithmicMedia", "description": "Composite containing an AI-generated presenter"},
               {"action": "c2pa.placed", "digitalSourceType": cv + "trainedAlgorithmicMedia", "description": "AI-generated presenter portrait",
                "parameters": {"ingredientIds": [ing_id]}}]}}]}
    b = c2pa.Builder.from_json(man)
    with open(ingredient, "rb") as f:
        b.add_ingredient({"title": str(cfg("c2pa.ingredient_title_contains")) + " presenter portrait (original JPEG)", "relationship": "componentOf", "instance_id": ing_id}, "image/jpeg", f)
    tmp = out + "." + str(os.getpid()) + ".signed"
    try:
        with open(inp, "rb") as src, open(tmp, "wb") as dst:
            b.sign(signer, "video/mp4", src, dst)
        os.replace(tmp, out)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def _frame_at(path: str, st: dict, t: float):
    import numpy as np
    w, h = int(st["width"]), int(st["height"])
    raw = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-ss", f"{max(t, 0):.3f}", "-i", path, "-frames:v", "1",
                          *_decode_vf(st.get("color_space")), "-f", "rawvideo", "-pix_fmt", "bgr24", "-"],
                         stdin=subprocess.DEVNULL, capture_output=True, timeout=180).stdout
    return np.frombuffer(raw, np.uint8).reshape(h, w, 3).copy() if len(raw) >= w * h * 3 else None


def report(video: str) -> dict:
    """Informational read-back of the stamp. Never fails: every field is a finding, not a verdict."""
    rep: dict = {"video": video}
    try:
        st = _probe(video)
        pay = str(cfg("watermark.payload")).encode()
        d = _imwatermark().WatermarkDecoder("bytes", len(pay) * 8)
        for name, t in (("head", 0.0), ("tail", st["duration"] - 0.5)):
            fr = _frame_at(video, st, t)
            rep["watermark_" + name] = (fr is not None) and d.decode(fr, str(cfg("watermark.method")), scales=_scales()) == pay
    except Exception as e:
        rep["watermark_error"] = (type(e).__name__ + ": " + str(e))[:300]
    try:
        out = _run(["ffprobe", "-v", "error", "-show_entries", "format_tags", "-of", "json", video]).stdout
        tags = {k.lower(): v for k, v in json.loads(out).get("format", {}).get("tags", {}).items()}
        rep["container_comment"] = tags.get("comment", "")
    except Exception as e:
        rep["container_error"] = (type(e).__name__ + ": " + str(e))[:300]
    try:
        import c2pa
        with c2pa.Reader(video) as r:
            j = json.loads(r.json())
        if not isinstance(j, dict) or not isinstance(j.get("active_manifest"), str) or not j["active_manifest"].strip():
            raise ValueError("missing active_manifest")
        manifests = j.get("manifests")
        if not isinstance(manifests, dict) or j["active_manifest"] not in manifests:
            raise ValueError("active_manifest not in manifests")
        m = manifests[j["active_manifest"]]
        if not isinstance(m, dict):
            raise ValueError("active manifest is not an object")
        vr = j.get("validation_results")
        if not isinstance(vr, dict):
            raise ValueError("missing object validation_results")
        am = vr.get("activeManifest")
        if not isinstance(am, dict) or not isinstance(am.get("failure"), list):
            raise ValueError("missing validation_results.activeManifest.failure list")
        failures = list(am["failure"])
        deltas = vr.get("ingredientDeltas")
        if deltas is not None and not isinstance(deltas, list):
            raise ValueError("validation_results.ingredientDeltas must be a list")
        for delta in deltas or []:
            if not isinstance(delta, dict) or (delta.get("failure") is not None and not isinstance(delta.get("failure"), list)):
                raise ValueError("ingredientDeltas entry malformed")
            failures.extend(delta.get("failure") or [])
        rep["c2pa_ingredients"] = [i.get("title") or "" for i in m.get("ingredients", []) if isinstance(i, dict)]
        rep["c2pa_failures"] = [f["code"] if isinstance(f, dict) and "code" in f else str(f) for f in failures]
    except Exception as e:
        rep["c2pa"] = "none found (" + (type(e).__name__ + ": " + str(e))[:200] + ")"
    return rep


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("stamp")
    s.add_argument("--in", dest="inp", required=True)
    s.add_argument("--out", required=True)
    s.add_argument("--head-s", type=float)
    s.add_argument("--tail-s", type=float)
    s.add_argument("--ingredient")
    s.add_argument("--keys", default=os.environ.get("PROVENANCE_KEYS", ""))
    s.add_argument("--scratch")
    g = sub.add_parser("sign-c2pa")
    g.add_argument("--in", dest="inp", required=True)
    g.add_argument("--out", required=True)
    g.add_argument("--ingredient", required=True)
    g.add_argument("--keys", default=os.environ.get("PROVENANCE_KEYS", ""))
    r = sub.add_parser("report")
    r.add_argument("--video", required=True)
    r.add_argument("--json", action="store_true")
    r.add_argument("--require-trusted-c2pa", action="store_true", help="Exit 1 if C2PA is missing or reports signingCredential.untrusted")
    a = ap.parse_args()
    if a.cmd == "stamp":
        print(json.dumps(stamp(a.inp, a.out, head_s=a.head_s, tail_s=a.tail_s, ingredient=a.ingredient,
                               keys=a.keys or None, scratch=a.scratch), indent=1))
        return 0
    if a.cmd == "sign-c2pa":
        if not a.keys:
            raise SystemExit("--keys DIR or PROVENANCE_KEYS is required (private folder, never in the repo)")
        sign_c2pa(a.inp, a.out, a.ingredient, a.keys)
        print("signed ->", a.out)
        return 0
    rep = report(a.video)
    req_trusted = bool(a.require_trusted_c2pa or os.environ.get("CHAOSCUT_REQUIRE_TRUSTED_C2PA", "").strip() == "1")
    trusted_ok = True
    if req_trusted:
        failures = rep.get("c2pa_failures")
        has_manifest = "c2pa" not in rep and "c2pa_ingredients" in rep
        if not has_manifest or not isinstance(failures, list) or len(failures) > 0:
            trusted_ok = False
        rep["require_trusted_c2pa"] = True
        rep["trusted_c2pa_ok"] = trusted_ok
    print(json.dumps(rep, indent=1) if a.json else rep)
    return 0 if trusted_ok else 1


if __name__ == "__main__":
    sys.exit(main())
