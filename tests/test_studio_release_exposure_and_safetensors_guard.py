# SPDX-License-Identifier: Apache-2.0
"""Unit tests for studio release exposure and safetensors header guard."""

from __future__ import annotations

import json
from pathlib import Path
import struct
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "shared" / "scripts"))
import studio_release_exposure_and_safetensors_guard as guard


def _pack_header(payload: bytes) -> bytes:
    return struct.pack("<Q", len(payload)) + payload


class TestStudioReleaseExposureAndSafetensorsGuard(unittest.TestCase):
    def test_valid_header_passes(self) -> None:
        raw = _pack_header(json.dumps({"a": 1, "dtype": "F16"}).encode("utf-8"))
        res = guard.validate_safetensors_release_header(raw)
        self.assertTrue(res["ok"])
        self.assertEqual(res["leaks"], [])
        self.assertEqual(res["n"], len(raw) - 8)

    def test_truncated_header_fails_closed(self) -> None:
        res = guard.validate_safetensors_release_header(b"\x01\x02\x03")
        self.assertEqual(res, {"ok": False, "r": "trunc"})

    def test_invalid_length_fails_closed(self) -> None:
        too_small = struct.pack("<Q", 1) + b"{"
        self.assertEqual(guard.validate_safetensors_release_header(too_small), {"ok": False, "r": "len"})
        short_body = struct.pack("<Q", 50) + b"{}"
        self.assertEqual(guard.validate_safetensors_release_header(short_body), {"ok": False, "r": "len"})
        too_large = struct.pack("<Q", guard.MAX_HEADER_BYTES + 1) + b"{}"
        self.assertEqual(guard.validate_safetensors_release_header(too_large), {"ok": False, "r": "len"})

    def test_bad_json_non_dict_and_utf8_fail_closed(self) -> None:
        self.assertEqual(guard.validate_safetensors_release_header(_pack_header(b"{bad")), {"ok": False, "r": "json"})
        self.assertEqual(guard.validate_safetensors_release_header(_pack_header(b"\xff\xfe")), {"ok": False, "r": "json"})
        self.assertEqual(guard.validate_safetensors_release_header(_pack_header(b"[]")), {"ok": False, "r": "json"})
        self.assertEqual(guard.validate_safetensors_release_header(_pack_header(b"null")), {"ok": False, "r": "json"})

    def test_depth_exceeded_fails_closed_without_recursion_error(self) -> None:
        at_limit = '{"a":' * 32 + "1" + "}" * 32
        self.assertTrue(guard.validate_safetensors_release_header(_pack_header(at_limit.encode("utf-8")), max_depth=32)["ok"])

        over_limit = '{"a":' * 33 + "1" + "}" * 33
        res = guard.validate_safetensors_release_header(_pack_header(over_limit.encode("utf-8")), max_depth=32)
        self.assertEqual(res, {"ok": False, "r": "depth"})

        extreme = '{"a":' + "[" * 1500 + "1" + "]" * 1500 + "}"
        res_extreme = guard.validate_safetensors_release_header(_pack_header(extreme.encode("utf-8")), max_depth=32)
        self.assertEqual(res_extreme, {"ok": False, "r": "depth"})

    def test_secret_and_home_prefix_leaks_rejected(self) -> None:
        bad_secret = json.dumps({"x": "rclone/.env"}).encode("utf-8")
        res = guard.validate_safetensors_release_header(_pack_header(bad_secret))
        self.assertFalse(res["ok"])
        self.assertEqual(res["leaks"], ["rclone", ".env"])

        home_leak = json.dumps({"path": guard.HOME_PREFIX + "user/weights"}).encode("utf-8")
        res_home = guard.validate_safetensors_release_header(_pack_header(home_leak))
        self.assertFalse(res_home["ok"])
        self.assertEqual(res_home["leaks"], [guard.HOME_PREFIX])

    def test_audit_bundle_contract_and_rejections(self) -> None:
        clean = guard.audit_studio_render_bundle(["out.mp4"], 0)
        self.assertTrue(clean["ok"])
        self.assertEqual(clean["rejected"], [])
        contract = clean["contract"]
        self.assertEqual(contract["ffmpeg"], "-protocol_whitelist file,pipe -map_metadata -1")
        self.assertEqual(contract["audio_filter"], "alimiter=limit=0.84:level=0")
        self.assertEqual(contract["bidi"], '<bdi dir="ltr">')
        self.assertEqual(contract["safe_zone"], "[72..1008]x[339..1581]")

        rejected = guard.audit_studio_render_bundle(["app.JS.MAP", "weights.pkl", "model.pt", "ok.mp4"], 0)
        self.assertFalse(rejected["ok"])
        self.assertEqual(rejected["rejected"], ["app.JS.MAP", "weights.pkl", "model.pt"])

        gpu_used = guard.audit_studio_render_bundle(["out.mp4"], 64)
        self.assertFalse(gpu_used["ok"])


if __name__ == "__main__":
    unittest.main()
