"""Unit tests for design_md_remotion_and_overlay_compiler."""
from __future__ import annotations

import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "shared" / "scripts"))
import design_md_remotion_and_overlay_compiler as comp  # noqa: E402


class TestRemotionCompiler(unittest.TestCase):
    def test_916_symmetric_compile(self) -> None:
        out = comp.compile_remotion_theme(
            {"color": {"fg": {"$value": "#F8FAFC"}, "bg": {"$value": "#0F172A"}}},
            aspect="9:16",
        )
        self.assertEqual(out["safe_frame"]["center_x"], 540.0)
        self.assertEqual(out["safe_frame"]["center_y"], 960.0)
        self.assertEqual(out["safe_frame"]["x_min"], 72)
        self.assertEqual(out["safe_frame"]["y_max"], 1581)
        self.assertGreaterEqual(out["contrast_ratio"], 4.5)
        self.assertEqual(out["lufs_target"], comp.LUFS_TARGET)
        self.assertEqual(out["true_peak_dbtp"], comp.TP_MAX)

    def test_169_and_bdi_wrap(self) -> None:
        out = comp.compile_remotion_theme(
            {"color": {"fg": {"$value": "#F8FAFC"}, "bg": {"$value": "#0F172A"}}},
            aspect="16:9",
            caption_text="\u0627\u0644\u0644\u0639\u0628\u0629 Minecraft \u062c\u0627\u0647\u0632\u0629",
        )
        self.assertEqual(out["safe_frame"]["width"], 1920)
        self.assertIn('<bdi dir="ltr">Minecraft</bdi>', out["wrapped_caption"])
        # Idempotent wrapping does not double-wrap existing <bdi> tags
        self.assertEqual(comp.wrap_mixed_arz_en(out["wrapped_caption"]), out["wrapped_caption"])

    def test_reject_gpu_vram_nonzero_and_bool(self) -> None:
        with self.assertRaises(ValueError):
            comp.compile_remotion_theme({}, gpu_vram_mib=256)
        with self.assertRaises(ValueError):
            comp.compile_remotion_theme({}, gpu_vram_mib=False)

    def test_reject_low_contrast_invalid_hex_and_legacy_blue(self) -> None:
        with self.assertRaises(ValueError):
            comp.compile_remotion_theme({"color": {"fg": {"$value": "#1E293B"}, "bg": {"$value": "#0F172A"}}})
        legacy = "#" + bytes((0x00, 0x55, 0x96)).hex()
        with self.assertRaises(ValueError):
            comp.compile_remotion_theme({"color": {"accent": {"$value": legacy}}})
        with self.assertRaises(ValueError):
            comp.compile_remotion_theme({"color": {"accent": {"$value": '"; alert(1); //'}}})

    def test_ffmpeg_remux_args_safe(self) -> None:
        args = comp.build_ffmpeg_remux_args("in.mp4", "in.wav", "out.mp4")
        self.assertIn("-protocol_whitelist", args)
        self.assertIn("file,pipe", args)
        self.assertIn(comp.AUDIO_BITRATE, args)
        self.assertTrue(any("alimiter=limit=0.84:level=0" in a for a in args))
        with self.assertRaises(ValueError):
            comp.build_ffmpeg_remux_args("-evil.mp4", "in.wav", "out.mp4")


if __name__ == "__main__":
    unittest.main()
