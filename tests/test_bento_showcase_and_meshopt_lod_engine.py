# SPDX-License-Identifier: Apache-2.0
"""Unit tests for bento_showcase_and_meshopt_lod_engine."""
import hashlib
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "shared" / "scripts"))
import bento_showcase_and_meshopt_lod_engine as eng


def _make_card(i: int, dup: bool = False) -> dict:
    seed = "dup" if dup else f"clip-{i}"
    col = i % 5
    row = i // 5
    return {
        "clip_sha256": hashlib.sha256(seed.encode("utf-8")).hexdigest(),
        "perceptual_frame_delta": 0.18,
        "is_bidi_mixed": i % 2 == 0,
        "caption_html": "<bdi>JoltPhysics</bdi> محرك فيزياء",
        "bounds": {"x": 40 + col * 200, "y": 420 + row * 320, "w": 180, "h": 280},
    }


def _valid_reel() -> dict:
    return {
        "width": 1080,
        "height": 1920,
        "palette_hex": ["#0f172a", "#38bdf8", "#f8fafc"],
        "cards": [_make_card(i) for i in range(10)],
    }


def _valid_asset() -> dict:
    return {
        "source_tool": "gltf2ozz",
        "simplify_result_error": 0.0007,
        "fifo_acmr": 1.18,
        "fifo_atvr": 1.45,
        "meshopt_compression_version": 0,
        "two_bone_ik_weight": 0.85,
        "soa_lane_width": 4,
    }


class TestBentoShowcaseAndMeshoptLodEngine(unittest.TestCase):
    def test_valid_2x5_bento_reel(self) -> None:
        res = eng.audit_bento_showcase_reel(_valid_reel())
        self.assertTrue(res["ok"], res["errors"])
        self.assertEqual(res["cards"], 10)
        self.assertEqual(len(res["reel_digest"]), 64)

    def test_rejects_legacy_hex_and_duplicate_clips(self) -> None:
        spec = {
            "width": 1080,
            "height": 1920,
            "palette_hex": ["#005596"],
            "cards": [_make_card(i, dup=(i in (1, 2))) for i in range(10)],
        }
        res = eng.audit_bento_showcase_reel(spec)
        self.assertFalse(res["ok"])
        self.assertIn("legacy_forbidden_hex:#005596", res["errors"])
        self.assertIn("card_2_duplicate_clip_sha256", res["errors"])

    def test_meshopt_and_ozz_lod_oracle(self) -> None:
        self.assertTrue(eng.audit_meshopt_and_ozz_lod(_valid_asset())["ok"])
        bad = dict(_valid_asset(), source_tool="fbx2ozz", meshopt_compression_version=1, two_bone_ik_weight=1e-9)
        res = eng.audit_meshopt_and_ozz_lod(bad)
        self.assertFalse(res["ok"])
        self.assertIn("firewalled_proprietary_fbx2ozz", res["errors"])
        self.assertIn("ext_meshopt_compression_must_be_v0", res["errors"])
        self.assertIn("ozz_two_bone_ik_weight_unsafe", res["errors"])

    def test_bento_adversarial_types_and_palette(self) -> None:
        self.assertEqual(eng.audit_bento_showcase_reel("nope")["errors"], ["invalid_spec"])  # type: ignore[arg-type]
        bad_spec = _valid_reel()
        bad_spec["width"] = True
        bad_spec["palette_hex"] = "#005596"
        res = eng.audit_bento_showcase_reel(bad_spec)
        self.assertFalse(res["ok"])
        self.assertIn("invalid_canvas:Truex1920", res["errors"])
        self.assertIn("invalid_palette_hex", res["errors"])

        for hx, expected in (
            ("#005596FF", "legacy_forbidden_hex:#005596"),
            (" #004478 ", "legacy_forbidden_hex:#004478"),
            ("rgb(0, 85, 150)", "legacy_forbidden_hex:#005596"),
            ("red", "invalid_palette_hex_entry"),
            ("#0f172a\n", "invalid_palette_hex_entry"),
        ):
            s = _valid_reel()
            s["palette_hex"] = [hx]
            self.assertIn(expected, eng.audit_bento_showcase_reel(s)["errors"], hx)

        s = _valid_reel()
        s["cards"][0]["accent_hex"] = "#00559680"
        s["cards"][1]["caption_html"] = '<span style="color:rgb(0,68,120)"><bdi>Jolt</bdi></span> محرك'
        errs = eng.audit_bento_showcase_reel(s)["errors"]
        self.assertIn("legacy_forbidden_hex:#005596", errs)
        self.assertIn("legacy_forbidden_hex:#004478", errs)

        s2 = _valid_reel()
        s2["cards"] = "not-a-list"
        self.assertIn("invalid_cards", eng.audit_bento_showcase_reel(s2)["errors"])

        s3 = _valid_reel()
        s3["cards"][0] = "bad"
        s3["cards"][1]["perceptual_frame_delta"] = float("nan")
        s3["cards"][2]["perceptual_frame_delta"] = float("inf")
        s3["cards"][3]["perceptual_frame_delta"] = True
        s3["cards"][4]["bounds"] = {"x": 40.5, "y": 420, "w": 180, "h": 280}
        s3["cards"][5]["bounds"] = None
        s3["cards"][6]["clip_sha256"] = _make_card(6)["clip_sha256"] + "\n"
        s3["cards"][7]["perceptual_frame_delta"] = 10**400
        errs3 = eng.audit_bento_showcase_reel(s3)["errors"]
        for code in (
            "card_0_invalid",
            "card_1_static_or_frozen_clip",
            "card_2_static_or_frozen_clip",
            "card_3_static_or_frozen_clip",
            "card_4_out_of_safe_bounds",
            "card_5_out_of_safe_bounds",
            "card_6_invalid_sha256",
            "card_7_static_or_frozen_clip",
        ):
            self.assertIn(code, errs3)

    def test_bento_bidi_html_parser_hardening(self) -> None:
        for html in (
            "<!-- <bdi> -->JoltPhysics محرك فيزياء",
            "<bdi>JoltPhysics محرك فيزياء",
            "<bdi/>JoltPhysics محرك فيزياء",
            "<bdi></bdi> محرك فيزياء",
            "<bdi>x</bdi> JoltPhysics محرك فيزياء",
            "<script><bdi>JoltPhysics</bdi></script>محرك",
            '<bdi dir="bogus">JoltPhysics</bdi> محرك فيزياء',
            None,
        ):
            s = _valid_reel()
            s["cards"][0]["caption_html"] = html
            s["cards"][0]["is_bidi_mixed"] = True
            self.assertIn("card_0_missing_bdi_isolation", eng.audit_bento_showcase_reel(s)["errors"], repr(html))

        s_flag_off = _valid_reel()
        s_flag_off["cards"][1]["is_bidi_mixed"] = False
        s_flag_off["cards"][1]["caption_html"] = "JoltPhysics محرك فيزياء"
        self.assertIn("card_1_missing_bdi_isolation", eng.audit_bento_showcase_reel(s_flag_off)["errors"])

        s_ok = _valid_reel()
        s_ok["cards"][0]["caption_html"] = '<bdi dir="ltr">JoltPhysics</bdi> محرك فيزياء'
        s_ok["cards"][1]["is_bidi_mixed"] = False
        s_ok["cards"][1]["caption_html"] = "Pure English Card"
        self.assertTrue(eng.audit_bento_showcase_reel(s_ok)["ok"])

        s_bool = _valid_reel()
        s_bool["cards"][0]["is_bidi_mixed"] = "yes"
        self.assertIn("card_0_missing_bdi_isolation", eng.audit_bento_showcase_reel(s_bool)["errors"])

    def test_meshopt_and_ozz_adversarial_vectors(self) -> None:
        self.assertEqual(eng.audit_meshopt_and_ozz_lod([])["errors"], ["invalid_asset"])  # type: ignore[arg-type]

        for tool in (" FBX2OZZ ", "/opt/bin/fbx2ozz.exe", "fbx\u20102ozz", "custom_fbx_2_ozz_wrap"):
            res = eng.audit_meshopt_and_ozz_lod(dict(_valid_asset(), source_tool=tool))
            self.assertIn("firewalled_proprietary_fbx2ozz", res["errors"], repr(tool))

        self.assertIn("invalid_source_tool", eng.audit_meshopt_and_ozz_lod(dict(_valid_asset(), source_tool="gltf2ozz\x00"))["errors"])
        self.assertIn("invalid_source_tool", eng.audit_meshopt_and_ozz_lod(dict(_valid_asset(), source_tool=None))["errors"])
        self.assertIn("source_tool_must_be_gltf2ozz", eng.audit_meshopt_and_ozz_lod(dict(_valid_asset(), source_tool="assimp2ozz"))["errors"])

        bad = dict(
            _valid_asset(),
            simplify_result_error=float("nan"),
            fifo_acmr=float("nan"),
            fifo_atvr=float("inf"),
            meshopt_compression_version=False,
            two_bone_ik_weight=True,
            soa_lane_width=4.0,
        )
        errs = eng.audit_meshopt_and_ozz_lod(bad)["errors"]
        self.assertTrue(any(e.startswith("simplify_error_exceeds_budget:") for e in errs))
        self.assertTrue(any(e.startswith("fifo_acmr_exceeds_1_25:") for e in errs))
        self.assertTrue(any(e.startswith("fifo_atvr_exceeds_2_0:") for e in errs))
        self.assertIn("ext_meshopt_compression_must_be_v0", errs)
        self.assertIn("ozz_two_bone_ik_weight_unsafe", errs)
        self.assertIn("ozz_soa_lane_width_must_be_4", errs)

        bad_range = dict(
            _valid_asset(),
            simplify_result_error=-0.0001,
            fifo_acmr=0.2,
            fifo_atvr=0.9,
            meshopt_compression_version="0",
            two_bone_ik_weight=1.1,
            soa_lane_width="4",
        )
        errs2 = eng.audit_meshopt_and_ozz_lod(bad_range)["errors"]
        self.assertTrue(any(e.startswith("simplify_error_exceeds_budget:") for e in errs2))
        self.assertTrue(any(e.startswith("fifo_acmr_exceeds_1_25:") for e in errs2))
        self.assertTrue(any(e.startswith("fifo_atvr_exceeds_2_0:") for e in errs2))
        self.assertIn("ext_meshopt_compression_must_be_v0", errs2)
        self.assertIn("ozz_two_bone_ik_weight_unsafe", errs2)
        self.assertIn("ozz_soa_lane_width_must_be_4", errs2)

        edge_ok = dict(
            _valid_asset(),
            simplify_result_error=0.001,
            fifo_acmr=1.25,
            fifo_atvr=2.0,
            two_bone_ik_weight=1.0,
        )
        self.assertTrue(eng.audit_meshopt_and_ozz_lod(edge_ok)["ok"])

    def test_r1_adversarial_regressions(self) -> None:
        # P1-1: <style> text, raw-tag color attrs, SVG attrs, CSS Color 4 / escapes / comments / ctrl / HSL
        svg_style = "<style>.a{fill:#005596}</style>"
        for html in (
            "<style>body{color:#005596}</style><bdi>JoltPhysics</bdi> محرك فيزياء",
            f"<svg>{svg_style}</svg><bdi>Jolt</bdi> محرك",
            '<style style="color:#005596"></style><bdi>JoltPhysics</bdi> محرك فيزياء',
            '<script style="color:#005596"></script><bdi>JoltPhysics</bdi> محرك فيزياء',
            '<svg><stop stop-color="#005596"/></svg><bdi>Jolt</bdi> محرك',
            '<table bordercolor="#005596"></table><bdi>Jolt</bdi> محرك',
            '<span style="color:rgb(0, 85, 150 )"><bdi>Jolt</bdi></span> محرك',
            '<span style="color:rgb(0 85 150)"><bdi>Jolt</bdi></span> محرك',
            '<span style="color:rgba(0 85 150 / 0.8)"><bdi>Jolt</bdi></span> محرك',
            '<span style="color:rgb(0%, 33.33%, 58.82%)"><bdi>Jolt</bdi></span> محرك',
            '<span style="color:rgb(0,/*c*/85,150)"><bdi>Jolt</bdi></span> محرك',
            '<span style="color:rgb(0000,85,150)"><bdi>Jolt</bdi></span> محرك',
            r'<span style="color:#\30 05596"><bdi>Jolt</bdi></span> محرك',
            '<span style="color:#00\u200b5596"><bdi>Jolt</bdi></span> محرك',
            '<span style="color:hsl(206, 100%, 29%)"><bdi>Jolt</bdi></span> محرك',
        ):
            s = _valid_reel()
            s["cards"][0]["caption_html"] = html
            self.assertFalse(eng.audit_bento_showcase_reel(s)["ok"], repr(html))

        for bad_pal in ("rgba(15, 23, 42, notanumber)", "rgb(15,23,42,1,2,3)", "hsl(206, 100%, 29%)"):
            s = _valid_reel()
            s["palette_hex"] = [bad_pal]
            self.assertFalse(eng.audit_bento_showcase_reel(s)["ok"], repr(bad_pal))

        # P1-2: >4300 digit int ValueError DoS & huge error string injection
        s_huge = _valid_reel()
        s_huge["width"] = 10**5000
        self.assertIn("invalid_canvas:overflowx1920", eng.audit_bento_showcase_reel(s_huge)["errors"])
        r_huge = eng.audit_meshopt_and_ozz_lod(dict(_valid_asset(), simplify_result_error=10**5000, fifo_acmr="A" * 5000, fifo_atvr="x\n" * 5000))
        self.assertIn("simplify_error_exceeds_budget:overflow", r_huge["errors"])
        self.assertTrue(all(len(e) < 80 and "\n" not in e for e in r_huge["errors"]))

        # P1-3: raw/inert tags, Cf/BiDi ctrl, empty <bdi> latch, invalid/bare dir, NFKC & single-char Latin
        for html in (
            "<noscript><bdi>JoltPhysics</bdi></noscript> محرك فيزياء",
            "<script/><bdi>JoltPhysics</bdi></script> محرك",
            "<bdi>\u200b</bdi> محرك فيزياء",
            "<bdi>&#8203;</bdi> محرك فيزياء",
            "<bdi>\ufeff</bdi> محرك فيزياء",
            "<bdi>Jolt</bdi> \u202eمحرك\u202c",
            '<bdi dir="">JoltPhysics</bdi> محرك فيزياء',
            "<bdi dir>JoltPhysics</bdi> محرك فيزياء",
            "<bdi></bdi><bdi>JoltPhysics</bdi> محرك فيزياء",
        ):
            s = _valid_reel()
            s["cards"][0]["caption_html"] = html
            s["cards"][0]["is_bidi_mixed"] = True
            self.assertIn("card_0_missing_bdi_isolation", eng.audit_bento_showcase_reel(s)["errors"], repr(html))

        for mixed in (
            "ＪｏｌｔＰｈｙｓｉｃｓ محرك فيزياء",
            "محرك C++ فيزياء",
            "محرك X فيزياء",
            "محرك 3D فيزياء",
            "دقة 1080p ممتازة",
        ):
            s = _valid_reel()
            s["cards"][1]["is_bidi_mixed"] = False
            s["cards"][1]["caption_html"] = mixed
            self.assertIn("card_1_missing_bdi_isolation", eng.audit_bento_showcase_reel(s)["errors"], repr(mixed))

        # P1-4 & P2: source_tool homoglyph/NFKC/path/wrapper spoofing, card palette_hex=None, single bidi error
        for bad_gltf in ("gltf²ozz", "ｇｌｔｆ２ｏｚｚ", "../evil/gltf2ozz", "/tmp/evil/gltf2ozz.bat", "http://evil/gltf2ozz"):
            self.assertFalse(eng.audit_meshopt_and_ozz_lod(dict(_valid_asset(), source_tool=bad_gltf))["ok"], repr(bad_gltf))
        for bad_fbx in ("fbx'2'ozz", 'fbx"2"ozz', "fbx/2/ozz", "fbx\\2\\ozz", "fbx%32ozz", "f\u0432x2ozz", "fbx\u2171ozz", "fbx_to_ozz/gltf2ozz"):
            self.assertIn("firewalled_proprietary_fbx2ozz", eng.audit_meshopt_and_ozz_lod(dict(_valid_asset(), source_tool=bad_fbx))["errors"], repr(bad_fbx))

        s_p2 = _valid_reel()
        s_p2["cards"][0]["palette_hex"] = None
        s_p2["cards"][1]["is_bidi_mixed"] = "yes"
        s_p2["cards"][1]["caption_html"] = "bad"
        errs_p2 = eng.audit_bento_showcase_reel(s_p2)["errors"]
        self.assertIn("card_0_invalid_palette_hex", errs_p2)
        self.assertEqual(errs_p2.count("card_1_missing_bdi_isolation"), 1)

    def test_r2_adversarial_regressions(self) -> None:
        # P1-1: CSS comment stripper preserves strings and unquoted url(...)
        svg_style_quoted = '<style>.a::before{content:"/*"}.b{color:#005596}.c::after{content:"*/"}</style>'
        svg_style_url = "<style>.a{background:url(http://x/*);color:#005596}</style>"
        svg_style_charref = "<style>.a{fill:&#x23;005596}</style>"
        anim_to = '<rect><animate attributeName="fill" to="#005596"/></rect>'
        anim_vals = '<rect><animate attributeName="fill" values="#005596;#ffffff"/></rect>'
        srcdoc_span = "<span style=&quot;color:#005596&quot;></span>"
        for html in (
            "<span style=\"--x:'/*'; color:#005596\"><bdi>Jolt</bdi></span> محرك",
            "<span style=\"content:'/*'; color:#005596; content:'*/'\"><bdi>Jolt</bdi></span> محرك",
            f"{svg_style_quoted}<bdi>Jolt</bdi> محرك",
            f"{svg_style_url}<bdi>Jolt</bdi> محرك",
            # P1-2: inf hue in style
            f'<span style="color:hsl({"9" * 400},100%,29%)"><bdi>Jolt</bdi></span> محرك',
            # P1-3: CSS Color 4 bypasses in style
            '<span style="color:rgb(0.4, 85.2, 149.8)"><bdi>Jolt</bdi></span> محرك',
            '<span style="color:rgb(0, 85.001, 150)"><bdi>Jolt</bdi></span> محرك',
            '<span style="color:rgb(-1, 85, 150)"><bdi>Jolt</bdi></span> محرك',
            '<span style="color:rgb(+0, +85, +150)"><bdi>Jolt</bdi></span> محرك',
            '<span style="color:rgb(0, 8.5e1, 1.5e2)"><bdi>Jolt</bdi></span> محرك',
            '<span style="color:rgba(0, 85, 150, 2)"><bdi>Jolt</bdi></span> محرك',
            '<span style="color:rgba(0, 85, 150, 150%)"><bdi>Jolt</bdi></span> محرك',
            '<span style="color:rgba(0, 85, 150, 001)"><bdi>Jolt</bdi></span> محرك',
            '<span style="color:hsl(+206, 100%, 29.4%)"><bdi>Jolt</bdi></span> محرك',
            '<span style="color:hsla(206, 100%, 29.4%, 2)"><bdi>Jolt</bdi></span> محرك',
            '<span style="color:hsl(206, 120%, 29.4%)"><bdi>Jolt</bdi></span> محرك',
            '<span style="color:hsl(0.5722turn, 100%, 29.4%)"><bdi>Jolt</bdi></span> محرك',
            '<span style="color:hsl(3.595rad, 100%, 29.4%)"><bdi>Jolt</bdi></span> محرك',
            '<span style="color:hsl(228.9grad, 100%, 29.4%)"><bdi>Jolt</bdi></span> محرك',
            '<span style="color:hsl(206 100 29.4)"><bdi>Jolt</bdi></span> محرك',
            '<span style="color:hwb(206 0% 41%)"><bdi>Jolt</bdi></span> محرك',
            '<span style="color:oklch(0.435 0.123 250.5)"><bdi>Jolt</bdi></span> محرك',
            '<span style="color:color(srgb 0 0.3333 0.5882)"><bdi>Jolt</bdi></span> محرك',
            # P1-4: foreign <svg><style> charrefs, SVG/HTML color attrs, data-URI SVG, srcdoc
            f"<svg>{svg_style_charref}</svg><bdi>Jolt</bdi> محرك",
            f"<svg>{anim_to}</svg><bdi>Jolt</bdi> محرك",
            f"<svg>{anim_vals}</svg><bdi>Jolt</bdi> محرك",
            '<svg><solidColor solid-color="#005596"/></svg><bdi>Jolt</bdi> محرك',
            '<body text="#005596"><bdi>Jolt</bdi> محرك</body>',
            "<img src=\"data:image/svg+xml,%3Csvg%3E%3Crect%20fill='%23005596'/%3E%3C/svg%3E\"><bdi>Jolt</bdi> محرك",
            "<span style=\"background:url(data:image/svg+xml,%3Csvg%20fill='%23005596'/%3E)\"><bdi>Jolt</bdi></span> محرك",
            f'<iframe srcdoc="{srcdoc_span}"></iframe><bdi>Jolt</bdi> محرك',
            # P1-5 & P2: <template>, invisible fillers, dir whitespace
            "<template><bdi>JoltPhysics</bdi></template> محرك",
            "<bdi>\u2800</bdi> محرك",
            "<bdi>\u3164</bdi> محرك",
            "<bdi>\u034f</bdi> محرك",
            '<bdi dir="\u00a0ltr">JoltPhysics</bdi> محرك',
            '<bdi dir="ltr\n">JoltPhysics</bdi> محرك',
        ):
            s = _valid_reel()
            s["cards"][0]["caption_html"] = html
            self.assertFalse(eng.audit_bento_showcase_reel(s)["ok"], repr(html))

        # P1-2: inf hue in palette_hex
        for hue_bad in (f"hsl({'9' * 400}, 100%, 29%)", f"hsl({'9' * 400}, 100%, 80%)"):
            s = _valid_reel()
            s["palette_hex"] = [hue_bad]
            self.assertFalse(eng.audit_bento_showcase_reel(s)["ok"], repr(hue_bad))

        # P2 valid edge cases: nested <bdi>, trademark symbol, CSS form feed
        s_ok = _valid_reel()
        s_ok["cards"][0]["caption_html"] = "<bdi><bdi>JoltPhysics</bdi></bdi> محرك ™"
        s_ok["cards"][1]["caption_html"] = '<span style="color:\f#0f172a"><bdi>Jolt</bdi></span> محرك'
        self.assertTrue(eng.audit_bento_showcase_reel(s_ok)["ok"], eng.audit_bento_showcase_reel(s_ok)["errors"])

        # P1-6 & P2: source_tool 4x encoding, arbitrary separators, encoded traversal, trailing slash, uppercase Cyrillic
        for bad_fbx in (
            "fbx%25252532ozz/gltf2ozz",
            "fbx+2+ozz/gltf2ozz",
            "fbx:2:ozz/gltf2ozz",
            "fbx|2|ozz/gltf2ozz",
            "fbx(2)ozz/gltf2ozz",
            "fbx~2~ozz/gltf2ozz",
            "fbx;2;ozz/gltf2ozz",
            "F\u0412X2\u041eZZ",
        ):
            self.assertIn("firewalled_proprietary_fbx2ozz", eng.audit_meshopt_and_ozz_lod(dict(_valid_asset(), source_tool=bad_fbx))["errors"], repr(bad_fbx))
        for bad_tool in ("a/%2e%2e/gltf2ozz", "gltf2ozz/", "gltf2ozz\\"):
            self.assertFalse(eng.audit_meshopt_and_ozz_lod(dict(_valid_asset(), source_tool=bad_tool))["ok"], repr(bad_tool))


if __name__ == "__main__":
    unittest.main()
