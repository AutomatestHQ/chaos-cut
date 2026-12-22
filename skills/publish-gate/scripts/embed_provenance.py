#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Invisible AI provenance for a final MP4: IPTC digitalSourceType in an XMP packet (top-level uuid box) plus an mdta tag, and a verifier.

Owner rule (the owner, 2026-12-12): AI disclosure is machine-readable only. Nothing on screen, nothing spoken, nothing in title or description.
This tool writes metadata only; it never changes picture or sound and never uploads. Pure stdlib plus ffmpeg for the stream copy.

  embed_provenance.py embed IN.mp4 OUT.mp4 --source-type trainedAlgorithmicMedia|compositeWithTrainedAlgorithmicMedia|compositeSynthetic|URI
  embed_provenance.py verify FINAL.mp4 [--json]        exit 0 when an allowed digitalSourceType is present, 1 when not, 2 unreadable

Run embed LAST, after the final mux and loudness master: any later ffmpeg remux without -map_metadata and the XMP box copy drops the box, and the
gate (publish_gate.py, group ai.provenance) re-reads it on the delivered file. C2PA content credentials are separate (see SKILL.md): this tool does
not sign anything. How much of this survives YouTube's re-encode is unknown; the gate proves it only on the file we deliver.
"""
from __future__ import annotations

import argparse
import json
import re
import struct
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / "shared/scripts"))
import house_standards  # noqa: E402

CV = "http://cv.iptc.org/newscodes/digitalsourcetype/"
C2PA_UUID = bytes.fromhex("d8fec3d61b0e483c92975828877ec481")


def hs(key: str):
    return house_standards.get("publish_gate.ai_disclosure." + key)


def xmp_uuid() -> bytes:
    return bytes.fromhex(hs("xmp_mp4_uuid"))


def top_level_boxes(path: Path):
    """Yield (offset, type, header_len, size) of the top-level boxes without reading payloads."""
    total = path.stat().st_size
    with open(path, "rb") as f:
        pos = 0
        while pos + 8 <= total:
            f.seek(pos)
            size, typ = struct.unpack(">I4s", f.read(8))
            head = 8
            if size == 1:
                if pos + 16 > total:
                    raise ValueError(f"truncated extended size for box {typ!r} at {pos}")
                size = struct.unpack(">Q", f.read(8))[0]
                head = 16
            elif size == 0:
                size = total - pos
            if size < head or pos + size > total:
                raise ValueError(f"bad box {typ!r} at {pos}")
            yield pos, typ, head, size
            pos += size


def find_xmp(path: Path) -> str | None:
    want = xmp_uuid()
    with open(path, "rb") as f:
        for pos, typ, head, size in top_level_boxes(path):
            if typ == b"uuid" and size >= head + 16:
                f.seek(pos + head)
                if f.read(16) == want:
                    return f.read(size - head - 16).decode("utf-8", "replace")
    return None


def packet(uri: str) -> bytes:
    xml = ('<?xpacket begin="\ufeff" id="W5M0MpCehiHzreSzNTczkc9d"?>\n'
           '<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
           '<rdf:Description rdf:about="" xmlns:Iptc4xmpExt="http://iptc.org/std/Iptc4xmpExt/2008-02-29/" '
           f'Iptc4xmpExt:DigitalSourceType="{uri}"/></rdf:RDF></x:xmpmeta>\n<?xpacket end="w"?>')
    return xml.encode("utf-8")


def resolve_type(s: str) -> str:
    uri = s if s.startswith("http") else CV + s
    if uri not in hs("allowed_digital_source_types"):
        raise SystemExit(f"digitalSourceType {uri} is not in the allowed list (house key publish_gate.ai_disclosure.allowed_digital_source_types)")
    return uri


def has_c2pa(path: Path) -> bool:
    """Return True if the file contains a top-level C2PA JUMBF uuid box."""
    with open(path, "rb") as f:
        for pos, typ, head, size in top_level_boxes(path):
            if typ == b"uuid" and size >= head + 16:
                f.seek(pos + head)
                if f.read(16) == C2PA_UUID:
                    return True
    return False


def embed(src: Path, dst: Path, uri: str) -> None:
    if src.resolve() == dst.resolve():
        raise SystemExit("OUT must differ from IN")
    try:
        already_c2pa = has_c2pa(src)
    except (OSError, ValueError, struct.error) as e:
        raise SystemExit(f"cannot read MP4 boxes: {e}")
    if already_c2pa:
        raise SystemExit(
            "input already carries a C2PA JUMBF manifest; run embed_provenance.py embed BEFORE "
            "hidden_markers.py stamp / sign-c2pa so C2PA signing covers XMP and mdta without breaking the BMFF hash"
        )
    key = hs("mdta_key")
    cmd = ["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", str(src), "-map", "0", "-c", "copy", "-map_metadata", "0",
           "-movflags", "use_metadata_tags+faststart", "-metadata", f"{key}={uri}", str(dst)]
    subprocess.run(cmd, check=True, timeout=900)
    if find_xmp(dst) is None:
        body = xmp_uuid() + packet(uri)
        with open(dst, "ab") as f:
            f.write(struct.pack(">I4s", 8 + len(body), b"uuid") + body)


def verify(path: Path) -> dict:
    allowed = list(hs("allowed_digital_source_types"))
    rep: dict = {"file": str(path), "xmp_found": False, "xmp_digital_source_type": None, "mdta_tag": None, "ok": False, "problems": []}
    try:
        xmp = find_xmp(path)
    except (OSError, ValueError, struct.error) as e:
        rep["problems"].append(f"cannot read MP4 boxes: {e}")
        return rep
    if xmp is None:
        rep["problems"].append("no XMP uuid box in the file (a later remux dropped it, or embed was not run)")
    else:
        rep["xmp_found"] = True
        m = re.search(r'DigitalSourceType\s*=\s*"([^"]+)"', xmp) or re.search(r"<[^>]*DigitalSourceType[^>]*>\s*([^<\s]+)\s*<", xmp)
        rep["xmp_digital_source_type"] = m.group(1) if m else None
        if not m:
            rep["problems"].append("XMP packet has no Iptc4xmpExt:DigitalSourceType")
        elif m.group(1) not in allowed:
            rep["problems"].append(f"digitalSourceType {m.group(1)} is not in the allowed list")
    try:
        probe = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format_tags", "-of", "json", str(path)], capture_output=True, text=True, timeout=30)
    except subprocess.TimeoutExpired:
        probe = subprocess.CompletedProcess([], 1, "", "ffprobe timed out")
    if probe.returncode == 0:
        tags = (json.loads(probe.stdout or "{}").get("format") or {}).get("tags") or {}
        rep["mdta_tag"] = next((v for k, v in tags.items() if k.lower() == hs("mdta_key").lower()), None)
    else:
        rep["mdta_probe_error"] = (probe.stderr or "").strip() or f"ffprobe exit {probe.returncode}"
    rep["ok"] = rep["xmp_found"] and not rep["problems"]
    return rep


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("embed")
    e.add_argument("src", type=Path, nargs="?", default=None)
    e.add_argument("dst", type=Path, nargs="?", default=None)
    e.add_argument("--in", dest="in_flag", type=Path, default=None, help="Input MP4 path (alternative to positional IN.mp4)")
    e.add_argument("--out", dest="out_flag", type=Path, default=None, help="Output MP4 path (alternative to positional OUT.mp4)")
    e.add_argument("--source-type", default="compositeWithTrainedAlgorithmicMedia")
    v = sub.add_parser("verify")
    v.add_argument("file", type=Path, nargs="?", default=None)
    v.add_argument("--file", dest="file_flag", type=Path, default=None, help="MP4 path to verify (alternative to positional FINAL.mp4)")
    v.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    if a.cmd == "embed":
        src_p = a.in_flag or a.src
        dst_p = a.out_flag or a.dst
        if src_p is None or dst_p is None:
            ap.error("embed requires IN.mp4 OUT.mp4 (positional or --in/--out)")
        embed(src_p, dst_p, resolve_type(a.source_type))
        r = verify(dst_p)
        print(json.dumps(r, indent=1))
        return 0 if r["ok"] else 1
    file_p = a.file_flag or a.file
    if file_p is None:
        ap.error("verify requires FINAL.mp4 (positional or --file)")
    r = verify(file_p)
    print(json.dumps(r, indent=1) if a.json else ("PASS " if r["ok"] else "FAIL ") + "; ".join(r["problems"] or [str(r["xmp_digital_source_type"])]))
    return 0 if r["ok"] else (2 if r["problems"] and r["problems"][0].startswith("cannot read") else 1)


if __name__ == "__main__":
    raise SystemExit(main())
