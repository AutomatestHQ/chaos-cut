#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Provenance stamp (owner decision 2026-12-15 09:52, pt167u): keep the hidden mark, apply it once on the first and last few
seconds only, and never gate on it.

The cut-planning and config tests always run. The end-to-end stamp test needs ffmpeg with libx264 and the provenance venv
(PROV_PYTHON with invisible-watermark); it skips otherwise. It proves the middle of the video is stream-copied bit for bit."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HM = ROOT / "skills" / "publish-gate" / "scripts" / "hidden_markers.py"
sys.path.insert(0, str(HM.parent))
import hidden_markers as hm  # noqa: E402

PROV = os.environ.get("PROV_PYTHON", "")
HAVE_FF = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))


def _prov_ok() -> bool:
    if not PROV or not Path(PROV).is_file():
        return False
    return subprocess.run([PROV, "-c", "import numpy, imwatermark"], capture_output=True).returncode == 0


class PlanCuts(unittest.TestCase):
    def test_cuts_snap_to_keyframes(self) -> None:
        self.assertEqual(hm.plan_cuts([0.0, 1.0, 2.0, 3.0, 4.0, 5.0], 6.0, 1.5, 1.5), (2.0, 4.0))

    def test_exact_keyframe_is_used(self) -> None:
        self.assertEqual(hm.plan_cuts([0.0, 2.0, 4.0, 6.0], 8.0, 2.0, 2.0), (2.0, 6.0))

    def test_launch_video_keyframes(self) -> None:
        kf = [0.0, 4.166667, 4.7, 7.433333, 195.916667, 200.083333, 204.25]
        self.assertEqual(hm.plan_cuts(kf, 205.0, 2.0, 2.0), (4.166667, 200.083333))

    def test_too_short_to_split_stamps_whole_clip(self) -> None:
        self.assertIsNone(hm.plan_cuts([0.0], 3.0, 2.0, 2.0))
        self.assertIsNone(hm.plan_cuts([0.0, 2.0], 3.0, 2.0, 2.0))


class NoEnforcement(unittest.TestCase):
    def test_house_keys_have_no_thresholds(self) -> None:
        for gone in ("invisibility", "visible_credit", "provisional", "sample_every_frames",
                     "watermark.min_decode_ratio", "watermark.survive_crf"):
            with self.assertRaises(Exception, msg=gone):
                v = hm.cfg(gone)
                if v is None:
                    raise KeyError(gone)
        self.assertGreater(float(hm.cfg("stamp.head_s")), 0)
        self.assertGreater(float(hm.cfg("stamp.tail_s")), 0)

    def test_no_qa_row_or_ci_step_requires_the_mark(self) -> None:
        qa = (ROOT / "skills/publish-gate/qa.yaml").read_text(encoding="utf-8")
        self.assertNotIn("ai_hidden_markers", qa)
        ci = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
        self.assertNotIn("invisible-watermark", ci)


@unittest.skipUnless(HAVE_FF and _prov_ok(), "needs ffmpeg + libx264 and PROV_PYTHON with invisible-watermark")
class StampEndToEnd(unittest.TestCase):
    def setUp(self) -> None:
        self.td = tempfile.mkdtemp(prefix="stamp-test-", dir=os.environ.get("TMPDIR") or None)
        self.src = os.path.join(self.td, "master.mp4")
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=640x360:r=30:d=6",
                        "-f", "lavfi", "-i", "sine=f=440:d=6", "-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
                        "-g", "30", "-keyint_min", "30", "-sc_threshold", "0", "-pix_fmt", "yuv420p",
                        "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
                        "-c:a", "aac", "-shortest", self.src], check=True)

    def tearDown(self) -> None:
        shutil.rmtree(self.td, ignore_errors=True)

    @staticmethod
    def _frames(path: str) -> list[str]:
        """md5 of every decoded frame, in display order."""
        out = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-i", path, "-map", "0:v", "-f", "framemd5", "-"],
                             capture_output=True, text=True, check=True).stdout
        return [ln.split(",")[-1].strip() for ln in out.splitlines() if ln and not ln.startswith("#")]

    def test_only_head_and_tail_are_reencoded(self) -> None:
        out = os.path.join(self.td, "final.mp4")
        done = subprocess.run([PROV, str(HM), "stamp", "--in", self.src, "--out", out, "--head-s", "1.5", "--tail-s", "1.5",
                               "--scratch", self.td], capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        rep = json.loads(done.stdout)
        self.assertEqual(rep["mode"], "head and tail")
        self.assertAlmostEqual(rep["head_cut_s"], 2.0, places=2)
        self.assertAlmostEqual(rep["tail_cut_s"], 4.0, places=2)
        a, b = self._frames(self.src), self._frames(out)
        self.assertEqual(len(a), len(b))
        self.assertEqual(a[60:120], b[60:120], "the middle frames must decode bit-identical (stream-copied, not re-encoded)")
        self.assertNotEqual(a[:60], b[:60], "the head must carry the stamp")
        rpt = subprocess.run([PROV, str(HM), "report", "--video", out, "--json"], capture_output=True, text=True)
        self.assertEqual(rpt.returncode, 0)

    def test_report_never_fails_on_an_unstamped_file(self) -> None:
        rpt = subprocess.run([PROV, str(HM), "report", "--video", self.src, "--json"], capture_output=True, text=True)
        self.assertEqual(rpt.returncode, 0, rpt.stderr)

    def test_embed_then_stamp_preserves_xmp_mdta_c2pa_and_watermark(self) -> None:
        ep_path = HM.parent / "embed_provenance.py"
        wm_src = os.path.join(self.td, "grad.mp4")
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "lavfi", "-i", "gradients=s=640x360:r=30:d=6:speed=0.05",
                        "-f", "lavfi", "-i", "sine=f=440:d=6", "-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
                        "-g", "30", "-keyint_min", "30", "-sc_threshold", "0", "-pix_fmt", "yuv420p",
                        "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
                        "-c:a", "aac", "-shortest", wm_src], check=True)
        emb = os.path.join(self.td, "emb.mp4")
        out = os.path.join(self.td, "final.mp4")
        r_emb = subprocess.run([PROV, str(ep_path), "embed", wm_src, emb, "--source-type", "compositeWithTrainedAlgorithmicMedia"],
                               capture_output=True, text=True)
        self.assertEqual(r_emb.returncode, 0, r_emb.stderr)
        extra_args: list[str] = []
        has_c2pa = subprocess.run([PROV, "-c", "import c2pa"], capture_output=True).returncode == 0
        if has_c2pa and shutil.which("openssl"):
            jpg = os.path.join(self.td, "ing.jpg")
            keys = os.path.join(self.td, "keys")
            os.makedirs(keys, exist_ok=True)
            subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=red:s=64x64:d=1", "-frames:v", "1", jpg], check=True)
            ca_ext, leaf_ext = os.path.join(self.td, "ca.ext"), os.path.join(self.td, "leaf.ext")
            Path(ca_ext).write_text("basicConstraints=critical,CA:TRUE\nkeyUsage=critical,keyCertSign,cRLSign\n", encoding="utf-8")
            Path(leaf_ext).write_text("basicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature\nextendedKeyUsage=emailProtection\n", encoding="utf-8")
            subprocess.run(["openssl", "ecparam", "-name", "prime256v1", "-genkey", "-noout", "-out", f"{keys}/ca.key"], check=True)
            subprocess.run(["openssl", "req", "-new", "-key", f"{keys}/ca.key", "-out", f"{keys}/ca.csr", "-subj", "/CN=test-ca"], check=True)
            subprocess.run(["openssl", "x509", "-req", "-in", f"{keys}/ca.csr", "-signkey", f"{keys}/ca.key", "-out", f"{keys}/ca.pem", "-days", "2", "-extfile", ca_ext], check=True, capture_output=True)
            subprocess.run(["openssl", "ecparam", "-name", "prime256v1", "-genkey", "-noout", "-out", f"{keys}/leaf.key"], check=True)
            subprocess.run(["openssl", "pkcs8", "-topk8", "-nocrypt", "-in", f"{keys}/leaf.key", "-out", f"{keys}/leaf.pk8.key"], check=True)
            subprocess.run(["openssl", "req", "-new", "-key", f"{keys}/leaf.key", "-out", f"{keys}/leaf.csr", "-subj", "/CN=test-leaf"], check=True)
            subprocess.run(["openssl", "x509", "-req", "-in", f"{keys}/leaf.csr", "-CA", f"{keys}/ca.pem", "-CAkey", f"{keys}/ca.key", "-CAcreateserial", "-out", f"{keys}/leaf.pem", "-days", "2", "-extfile", leaf_ext], check=True, capture_output=True)
            Path(f"{keys}/leaf_chain.pem").write_text(Path(f"{keys}/leaf.pem").read_text() + Path(f"{keys}/ca.pem").read_text(), encoding="utf-8")
            extra_args = ["--ingredient", jpg, "--keys", keys]
        done = subprocess.run([PROV, str(HM), "stamp", "--in", emb, "--out", out, "--head-s", "1.5", "--tail-s", "1.5",
                               "--scratch", self.td, *extra_args], capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        srep = json.loads(done.stdout)
        self.assertTrue(srep["xmp_preserved"])
        ver = subprocess.run([PROV, str(ep_path), "verify", out, "--json"], capture_output=True, text=True)
        self.assertEqual(ver.returncode, 0, ver.stdout + ver.stderr)
        vj = json.loads(ver.stdout)
        self.assertTrue(vj["ok"])
        self.assertTrue(vj["xmp_found"])
        self.assertEqual(vj["mdta_tag"], "http://cv.iptc.org/newscodes/digitalsourcetype/compositeWithTrainedAlgorithmicMedia")
        rpt = json.loads(subprocess.run([PROV, str(HM), "report", "--video", out, "--json"], capture_output=True, text=True, check=True).stdout)
        self.assertTrue(rpt["watermark_head"])
        self.assertTrue(rpt["watermark_tail"])
        self.assertTrue(rpt.get("container_comment"))
        if extra_args:
            self.assertTrue(rpt.get("c2pa_ingredients"))
            self.assertNotIn("assertion.bmffHash.mismatch", rpt.get("c2pa_failures", []))
            # Reverse order must fail loudly instead of silently stripping C2PA
            rev = subprocess.run([PROV, str(ep_path), "embed", out, os.path.join(self.td, "rev.mp4")], capture_output=True, text=True)
            self.assertNotEqual(rev.returncode, 0)
            self.assertIn("C2PA", rev.stderr + rev.stdout)
            # Re-stamping a C2PA-signed file without --ingredient/--keys must also fail loudly
            restamp = subprocess.run([PROV, str(HM), "stamp", "--in", out, "--out", os.path.join(self.td, "restamp.mp4"), "--scratch", self.td], capture_output=True, text=True)
            self.assertNotEqual(restamp.returncode, 0)
            self.assertIn("C2PA", restamp.stderr + restamp.stdout)


class BoxPreservationUnit(unittest.TestCase):
    def test_extract_xmp_uuid_and_detect_c2pa(self) -> None:
        import struct
        sys.path.insert(0, str(HM.parent))
        import embed_provenance as ep
        xmp_payload_1 = ep.xmp_uuid() + b"<xmp1/>"
        xmp_box_1 = struct.pack(">I4s", 8 + len(xmp_payload_1), b"uuid") + xmp_payload_1
        xmp_payload_2 = ep.xmp_uuid() + b"<xmp2/>"
        xmp_box_2 = struct.pack(">I4sQ", 1, b"uuid", 16 + len(xmp_payload_2)) + xmp_payload_2  # extended size==1
        short_uuid = struct.pack(">I4s", 12, b"uuid") + b"1234"
        c2pa_payload = ep.C2PA_UUID + b"jumbf"
        c2pa_box = struct.pack(">I4s", 0, b"uuid") + c2pa_payload  # size==0 to EOF
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "syn.mp4"
            p.write_bytes(struct.pack(">I4s", 12, b"ftyp") + b"isom" + short_uuid + xmp_box_1 + xmp_box_2 + c2pa_box)
            xmp_box_2_norm = struct.pack(">I4s", 8 + len(xmp_payload_2), b"uuid") + xmp_payload_2
            self.assertEqual(hm._extract_xmp_uuid_boxes(str(p)), [xmp_box_1, xmp_box_2_norm])
            self.assertTrue(ep.has_c2pa(p))
            with self.assertRaises(SystemExit) as ctx:
                ep.embed(p, Path(td) / "out.mp4", ep.resolve_type("compositeWithTrainedAlgorithmicMedia"))
            self.assertIn("C2PA", str(ctx.exception))
            with self.assertRaises(SystemExit) as ctx2:
                hm.stamp(str(p), str(Path(td) / "out2.mp4"))
            self.assertIn("C2PA", str(ctx2.exception))
            trunc = Path(td) / "trunc.mp4"
            trunc.write_bytes(struct.pack(">I4s", 1, b"uuid") + b"\x00\x00")
            with self.assertRaises(ValueError):
                list(ep.top_level_boxes(trunc))
            with self.assertRaises(SystemExit):
                ep.embed(trunc, Path(td) / "out3.mp4", ep.resolve_type("compositeWithTrainedAlgorithmicMedia"))
            with self.assertRaises(SystemExit):
                hm.stamp(str(trunc), str(Path(td) / "out4.mp4"))
            with self.assertRaises(SystemExit):
                hm.stamp(str(Path(td) / "missing.mp4"), str(Path(td) / "out5.mp4"))
            # Short uuid box must not over-read in find_xmp() or raise ValueError
            short_only = Path(td) / "short_only.mp4"
            evil = ep.xmp_uuid() + b'DigitalSourceType="evil"'
            short_only.write_bytes(struct.pack(">I4s", 12, b"ftyp") + b"isom" + short_uuid + struct.pack(">I4s", 8 + len(evil), b"free") + evil)
            self.assertIsNone(ep.find_xmp(short_only))
            # size==0 XMP box extracted with explicit 4-byte length header
            xmp_eof = Path(td) / "xmp_eof.mp4"
            xmp_eof.write_bytes(struct.pack(">I4s", 12, b"ftyp") + b"isom" + struct.pack(">I4s", 0, b"uuid") + xmp_payload_1)
            extracted = hm._extract_xmp_uuid_boxes(str(xmp_eof))
            self.assertEqual(extracted, [xmp_box_1])


if __name__ == "__main__":
    unittest.main()
