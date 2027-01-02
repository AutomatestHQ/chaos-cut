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
        # Single-letter tokens wrapped and HTML tags/entities preserved intact
        mixed_html = '\u0644\u063a\u0629 <span class="x">C</span> &amp; \u062c\u0627\u0647\u0632\u0629'
        wrapped_html = comp.wrap_mixed_arz_en(mixed_html)
        self.assertIn('<span class="x"><bdi dir="ltr">C</bdi></span>', wrapped_html)
        self.assertIn("&amp;", wrapped_html)
        self.assertNotIn("<bdi dir=\"ltr\">amp</bdi>", wrapped_html)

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
        with self.assertRaises(ValueError):
            comp.compile_remotion_theme({"color": {"fg": "#F8FAFC"}})

    def test_ffmpeg_remux_args_safe(self) -> None:
        args = comp.build_ffmpeg_remux_args("in.mp4", "in.wav", "out.mp4")
        # Both inputs must be preceded immediately by -protocol_whitelist file,pipe
        self.assertEqual(args.count("-protocol_whitelist"), 2)
        i_indices = [idx for idx, tok in enumerate(args) if tok == "-i"]
        self.assertEqual(len(i_indices), 2)
        for idx in i_indices:
            self.assertEqual(args[idx - 2 : idx], ["-protocol_whitelist", "file,pipe"])
        self.assertIn(comp.AUDIO_BITRATE, args)
        self.assertTrue(any("alimiter=limit=0.84:level=0" in a for a in args))
        for bad in (
            "-evil.mp4",
            "http://127.0.0.1/x.mp4",
            "pipe:0",
            "file:/etc/passwd",
            "concat:a|b",
            "file,,:/etc/passwd",
            "pipe,,:0",
            "foo::bar",
            "android_content://local.provider/video/1",
            "\u200bhttp://127.0.0.1/meta",
            "\u200b-f",
            "\u202ehttp://127.0.0.1/x.mp4",
            "\ufeffconcat:a|b",
            "\x1b/tmp/in.mp4",
            "/tmp/in.mp4\x7f",
            "/tmp/in.mp4\t",
        ):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    comp._guard_ffmpeg_operand(bad, "input_video")
                with self.assertRaises(ValueError):
                    comp.build_ffmpeg_remux_args(bad, "in.wav", "out.mp4")
                with self.assertRaises(ValueError):
                    comp.build_ffmpeg_remux_args("in.mp4", bad, "out.mp4")
                with self.assertRaises(ValueError):
                    comp.build_ffmpeg_remux_args("in.mp4", "in.wav", bad)
        self.assertEqual(comp._guard_ffmpeg_operand("clip_01.mp4", "input_video"), "clip_01.mp4")
        # Reject output clobbering either input
        with self.assertRaises(ValueError):
            comp.build_ffmpeg_remux_args("clip.mp4", "clip.wav", "clip.mp4")
        with self.assertRaises(ValueError):
            comp.build_ffmpeg_remux_args("clip.mp4", "clip.wav", "clip.wav")


if __name__ == "__main__":
    unittest.main()
