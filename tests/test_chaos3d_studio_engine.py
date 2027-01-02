#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Unit tests for Chaos Cut Chaos3D Studio Engine: WT/NM, SVG/VOX->3D, GLB 2.0, and 5 px halo-free RGBA."""
from __future__ import annotations

import json
from pathlib import Path
import struct
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT_DIR = str(ROOT / "shared" / "scripts")
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import chaos3d_studio_engine as eng  # noqa: E402


class Chaos3dStudioEngineTests(unittest.TestCase):
    def test_watertight_primitives_placement_and_rollback(self) -> None:
        base = eng.make_bevel_prism(4.0, 4.0, 0.5, 0.4, name="base")
        pillar = eng.make_cyl(0.8, 2.0, segs=16, name="pillar").on(base).align("x", "center", 0.0)
        self.assertEqual(base.audit_manifold(), {"WT": "ok", "NM": 0, "euler": 2})
        self.assertEqual(pillar.audit_manifold(), {"WT": "ok", "NM": 0, "euler": 2})
        self.assertAlmostEqual(pillar.aabb()[0][2], base.aabb()[1][2], places=6)
        top_cap = eng.make_box(1.0, 1.0, 1.0).on(pillar, gap=0.35)
        self.assertAlmostEqual(top_cap.clearance_to(pillar), 0.35, places=6)

        tainted = eng.Mesh3D("bad", base.vertices, base.faces, boolean_approximate=True)
        with self.assertRaises(eng.StudioRollbackError) as ctx:
            tainted.assert_strict()
        self.assertEqual(ctx.exception.exit_code, 3)

        bad_idx = eng.Mesh3D("oob", base.vertices, ((0, 1, 999),))
        self.assertEqual(bad_idx.audit_manifold()["WT"], "fail")

        # Inverted winding, orphan vertex, 4-tuple face, and huge int overflow all fail closed
        inv = eng.Mesh3D("inv", base.vertices, tuple((a, c, b) for a, b, c in base.faces))
        self.assertEqual(inv.audit_manifold()["WT"], "fail")
        orphan = eng.Mesh3D("orphan", base.vertices + ((99.0, 99.0, 99.0),), base.faces)
        self.assertEqual(orphan.audit_manifold()["WT"], "fail")
        quad = eng.Mesh3D("quad", base.vertices, ((0, 1, 2, 3),))  # type: ignore[arg-type]
        self.assertEqual(quad.audit_manifold()["WT"], "fail")
        with self.assertRaises(eng.StudioRollbackError):
            eng.make_box(10**400, 1.0, 1.0)
        # Uniform micro-scale cube and concave L-ring remain valid under scale-relative tolerances
        self.assertEqual(eng.make_box(1e-5, 1e-5, 1e-5).audit_manifold()["WT"], "ok")
        micro_l = eng._extrude_closed_2d_ring(
            "micro_l",
            [(0.0, 0.0), (1e-6, 0.0), (1e-6, 0.4e-6), (0.4e-6, 0.4e-6), (0.4e-6, 1e-6), (0.0, 1e-6)],
            1e-6,
        )
        self.assertEqual(micro_l.audit_manifold()["WT"], "ok")
        # Separate linear/area eps prevents false collinear intersection on large spans (gap=1e3 > lin_eps=1e2, << area_eps=1e16)
        self.assertFalse(eng._segments_intersect_2d((0.0, 0.0), (1e14, 0.0), (1e14 + 1e3, 0.0), (2e14, 0.0), 1e2, 1e16))

    def test_svg_plate_extruder_concave_self_intersect_and_xxe_block(self) -> None:
        svg = '<svg xmlns="http://www.w3.org/2000/svg"><polygon points="0,0 120,0 120,80 0,80"/></svg>'
        plate = eng.extrude_svg_plate(svg, 0.3)
        self.assertEqual(plate.audit_manifold()["WT"], "ok")

        # Concave L-shape verifies ear-clipping produces watertight solid
        concave = (
            '<svg xmlns="http://www.w3.org/2000/svg">'
            '<polygon points="0,0 100,0 100,40 40,40 40,100 0,100"/></svg>'
        )
        l_plate = eng.extrude_svg_plate(concave, 0.25)
        self.assertEqual(l_plate.audit_manifold(), {"WT": "ok", "NM": 0, "euler": 2})

        # Self-intersecting bowtie must fail closed
        bowtie = '<svg xmlns="http://www.w3.org/2000/svg"><polygon points="0,0 10,8 10,0 0,10"/></svg>'
        with self.assertRaises(eng.StudioRollbackError):
            eng.extrude_svg_plate(bowtie, 1.0, scale=1.0)

        # Malformed first polygon must fail closed instead of falling through
        bad_first = (
            '<svg xmlns="http://www.w3.org/2000/svg">'
            '<polygon points="0,0 1"/>'
            '<polygon points="0,0 10,0 10,10 0,10"/></svg>'
        )
        with self.assertRaises(eng.StudioRollbackError):
            eng.extrude_svg_plate(bad_first, 1.0)

        xxe_svg = '<!DOCTYPE svg [<!ENTITY xxe SYSTEM "file:///etc/passwd">]><svg><polygon points="0,0 1,0 1,1"/></svg>'
        with self.assertRaises(eng.StudioRollbackError) as ctx:
            eng.extrude_svg_plate(xxe_svg, 0.3)
        self.assertEqual(ctx.exception.code, "SVG_XXE_FORBIDDEN")

    def test_vox_v150_mesher_pinch_truncation_and_glb_v2_container(self) -> None:
        vox_blob = eng.encode_vox_v150([(0, 0, 0, 1), (1, 0, 0, 1), (0, 1, 0, 2)], (2, 2, 1))
        vmesh = eng.mesh_from_vox_v150(vox_blob, pitch=0.5)
        self.assertEqual(vmesh.audit_manifold()["WT"], "ok")
        self.assertEqual(vmesh.audit_manifold()["NM"], 0)

        with self.assertRaises(eng.StudioRollbackError):
            eng.mesh_from_vox_v150(vox_blob[:-2])
        with self.assertRaises(eng.StudioRollbackError):
            eng.mesh_from_vox_v150(vox_blob + b"EXTRA")
        with self.assertRaises(eng.StudioRollbackError):
            eng.encode_vox_v150([(0, 0, 0, 1), (0, 0, 0, 2)], (2, 2, 2))
        # Diagonal corner-touching voxels share a non-manifold pinch vertex -> fail closed
        pinch_blob = eng.encode_vox_v150([(0, 0, 0, 1), (1, 1, 1, 1)], (2, 2, 2))
        with self.assertRaises(eng.StudioRollbackError):
            eng.mesh_from_vox_v150(pinch_blob)

        # strict=False must still reject NaN vertices, negative indices, and empty faces
        with self.assertRaises(eng.StudioRollbackError):
            eng.export_glb_v2([eng.Mesh3D("nan", ((float("nan"), 0.0, 0.0),), ((0, 0, 0),))], strict=False)
        with self.assertRaises(eng.StudioRollbackError):
            eng.export_glb_v2([eng.Mesh3D("neg", vmesh.vertices, ((-1, 0, 1),))], strict=False)
        with self.assertRaises(eng.StudioRollbackError):
            eng.export_glb_v2([eng.Mesh3D("empty", vmesh.vertices, ())], strict=False)
        with self.assertRaises(eng.StudioRollbackError):
            eng.export_glb_v2([eng.make_box(1e40, 1e40, 1e40)])
        dup_xyzi = (
            b"VOX "
            + struct.pack("<i", 150)
            + b"MAIN"
            + struct.pack("<2i", 0, 24 + 24)
            + b"SIZE"
            + struct.pack("<5i", 12, 0, 2, 2, 2)
            + b"XYZI"
            + struct.pack("<3i4B4B", 12, 0, 2, 0, 0, 0, 1, 0, 0, 0, 2)
        )
        with self.assertRaises(eng.StudioRollbackError):
            eng.mesh_from_vox_v150(dup_xyzi)

        glb = eng.export_glb_v2([vmesh], spdx="MIT")
        magic, ver, total_len = struct.unpack_from("<3I", glb, 0)
        self.assertEqual(magic, 0x46546C67)
        self.assertEqual(ver, 2)
        self.assertEqual(total_len, len(glb))
        json_len, json_type = struct.unpack_from("<2I", glb, 12)
        self.assertEqual(json_type, 0x4E4F534A)
        doc = json.loads(glb[20 : 20 + json_len].decode("utf-8").strip())
        self.assertFalse(doc["asset"]["extras"]["boolean_approximate"])
        self.assertEqual(doc["asset"]["extras"]["spdx"], "MIT")
        bin_len, bin_type = struct.unpack_from("<2I", glb, 20 + json_len)
        self.assertEqual(bin_type, 0x004E4942)
        self.assertEqual(doc["buffers"][0]["byteLength"], bin_len)

    def test_zero_gpu_turntable_5px_halo_free_rgba_and_svg(self) -> None:
        cube = eng.make_box(2.0, 2.0, 2.0, color_rgb=(196, 22, 42))
        with self.assertRaises(eng.StudioRollbackError):
            eng.render_turntable_frame_rgba_png([cube], width=32, height=32, halo_dilation_px=-1)
        with self.assertRaises(eng.StudioRollbackError):
            eng.render_turntable_frame_rgba_png([cube], width=32, height=32, halo_dilation_px=False)  # type: ignore[arg-type]
        # Micro-scale mesh must render opaque pixels; invalid/OOB mesh must raise StudioRollbackError
        _, micro_rgba = eng.render_turntable_frame_rgba_png([eng.make_box(1e-5, 1e-5, 1e-5)], width=64, height=64)
        self.assertGreater(sum(1 for i in range(64 * 64) if micro_rgba[i * 4 + 3] > 0), 50)
        with self.assertRaises(eng.StudioRollbackError):
            eng.render_turntable_frame_rgba_png(
                [eng.Mesh3D("oob", ((0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0)), ((0, 1, 9),))]
            )
        png_bytes, rgba = eng.render_turntable_frame_rgba_png([cube], width=96, height=96, halo_dilation_px=5)
        self.assertTrue(png_bytes.startswith(b"\x89PNG\r\n\x1a\n"))

        border_transparent_checked = 0
        for y in range(1, 95):
            for x in range(1, 95):
                idx = y * 96 + x
                if rgba[idx * 4 + 3] == 0:
                    adj_opaque = any(
                        rgba[(ny * 96 + nx) * 4 + 3] > 0
                        for nx, ny in ((x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1))
                    )
                    if adj_opaque:
                        border_transparent_checked += 1
                        rgb_sum = rgba[idx * 4] + rgba[idx * 4 + 1] + rgba[idx * 4 + 2]
                        self.assertGreater(rgb_sum, 0, "Transparent silhouette neighbor left with 0,0,0 black halo")
        self.assertGreater(border_transparent_checked, 20)

        svg = eng.render_wireframe_svg([cube])
        self.assertIn('width="1200" height="900"', svg)

    def test_house_standards_symmetric_stage_alcove_and_spdx_gates(self) -> None:
        self.assertEqual(eng.STAGE_CENTER, (540.0, 960.0))
        self.assertEqual(eng.STAGE_SAFE_BOUNDS, (144, 339, 936, 1581))
        self.assertEqual(eng.COMPANION_ALCOVE_MAX_X, 772)

        for bad_spdx in (
            "GPL-3.0-or-later",
            "AGPL-3.0",
            "GPLv3",
            "CC-BY-NC-4.0",
            "CC BY-NC 4.0",
            "CC-BY-SA-NC-4.0",
            "CC-BY-4.0-NC",
            "CC-BY-ND-NC-4.0",
            "NON.COMMERCIAL",
            "NON/COMMERCIAL",
            "XAGPL-3.0",
            "UNLICENSED",
            "ALL-RIGHTS-RESERVED",
            "LicenseRef-NonCommercial",
            "SSPL-1.0",
            "BUSL-1.1",
            "Proprietary",
            "NONE",
            "TBD",
            "UNVERIFIED",
            "NOASSERTION",
            "G\u200bPL-3.0-only",
            "NO\u200dASSERTION",
            "G\u0420L-3.0-only",
            "MIT AND GPL-3.0-only",
            "MIT OR GPL-3.0-only",
            "LGPL-2.1-only AND GPL-3.0-only",
            "Apache-2.0 WITH Commons Clause",
            "",
        ):
            with self.assertRaises(eng.StudioRollbackError, msg=bad_spdx):
                eng.assert_commercial_spdx_clean(bad_spdx)
        for ok_spdx in ("Apache-2.0", "MIT", "LGPL-2.1-only"):
            eng.assert_commercial_spdx_clean(ok_spdx)

        ok = eng.assert_stage_and_alcove_layout((160, 420, 740, 1280), companion_alcove_active=True)
        self.assertTrue(ok["ok"])
        below = eng.assert_stage_and_alcove_layout((160, 1400, 900, 1520), companion_alcove_active=True)
        self.assertTrue(below["ok"])
        with self.assertRaises(eng.StudioRollbackError):
            eng.assert_stage_and_alcove_layout(None)  # type: ignore[arg-type]
        with self.assertRaises(eng.StudioRollbackError):
            eng.assert_stage_and_alcove_layout(
                (160, 420, 600, 900), mentioned_logos="sega", rendered_logos="se"  # type: ignore[arg-type]
            )
        with self.assertRaises(eng.StudioRollbackError):
            eng.assert_stage_and_alcove_layout((143, 420, 740, 900), companion_alcove_active=True)
        with self.assertRaises(eng.StudioRollbackError):
            eng.assert_stage_and_alcove_layout((200, 900, 937, 1100), companion_alcove_active=False)
        with self.assertRaises(eng.StudioRollbackError):
            eng.assert_stage_and_alcove_layout((200, 900, 860, 1300), companion_alcove_active=True)
        with self.assertRaises(eng.StudioRollbackError):
            eng.assert_stage_and_alcove_layout(
                (160, 420, 600, 900), mentioned_logos=["sega"], rendered_logos=["sega", "nintendo"]
            )


if __name__ == "__main__":
    unittest.main()
