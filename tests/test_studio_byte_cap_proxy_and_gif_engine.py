# SPDX-License-Identifier: Apache-2.0
from __future__ import annotations

import importlib.util
import os
import pathlib
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "shared" / "scripts"))
import _cut3_hardening as h  # noqa: E402

_MOD_PATH = pathlib.Path(__file__).resolve().parents[1] / "shared" / "scripts" / "studio_byte_cap_proxy_and_gif_engine.py"
_SPEC = importlib.util.spec_from_file_location("studio_byte_cap_proxy_and_gif_engine", _MOD_PATH)
assert _SPEC and _SPEC.loader
eng = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(eng)


class TestStudioByteCapProxyAndGifEngine(unittest.TestCase):
    def test_refuses_in_place_overwrite_and_wrong_suffix(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            src = os.path.join(td, "master.mp4")
            pathlib.Path(src).write_bytes(b"mp4")
            with self.assertRaises(ValueError):
                eng.validate_non_destructive_paths(src, src, 10)
            with self.assertRaises(ValueError):
                eng.validate_non_destructive_paths(src, os.path.join(td, "out.mp4"), 10)

    def test_rejects_symlink_cwe59(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            real = os.path.join(td, "master.mp4")
            link = os.path.join(td, "link.mp4")
            dst = os.path.join(td, "master.shrunk.10mb.mp4")
            pathlib.Path(real).write_bytes(b"mp4")
            os.symlink(real, link)
            with self.assertRaises(ValueError):
                eng.validate_non_destructive_paths(link, dst, 10)

    def test_rog_cuda_proxy_argv_locks_audio_copy_and_bt709(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            src = os.path.join(td, "master.mp4")
            dst = os.path.join(td, "master.shrunk.10mb.mp4")
            pathlib.Path(src).write_bytes(b"mp4")
            res = eng.build_proxy_ffmpeg_argv(
                src, dst, cap_mb=10, video_bps=2_200_000, width=1080, height=1920, fps=30, backend="rog_cuda"
            )
            argv = res["argv"]
            self.assertFalse(res["shell"])
            self.assertEqual(res["vram_budget_mib"], 4740)
            self.assertIn("-hwaccel", argv)
            self.assertIn("cuda", argv)
            self.assertIn("-c:a", argv)
            self.assertEqual(argv[argv.index("-c:a") + 1], "copy")
            self.assertIn("-colorspace", argv)
            self.assertEqual(argv[argv.index("-colorspace") + 1], "bt709")
            self.assertIn("-map_metadata", argv)
            self.assertEqual(argv[argv.index("-map_metadata") + 1], "-1")
            self.assertFalse(res["auto_crop"])

    def test_rog_cuda_rejects_vram_over_limit(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            src = os.path.join(td, "master.mp4")
            dst = os.path.join(td, "master.shrunk.10mb.mp4")
            pathlib.Path(src).write_bytes(b"mp4")
            with self.assertRaises(ValueError):
                eng.build_proxy_ffmpeg_argv(
                    src, dst, cap_mb=10, video_bps=2_200_000, width=1080, height=1920, fps=30, vram_budget_mib=5000
                )

    def test_cloud_cpu_two_pass_argv(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            src = os.path.join(td, "master.mp4")
            dst = os.path.join(td, "master.shrunk.16mb.mp4")
            pathlib.Path(src).write_bytes(b"mp4")
            p1 = eng.build_proxy_ffmpeg_argv(
                src, dst, cap_mb=16, video_bps=2_000_000, width=1080, height=1920, fps=30,
                backend="cloud_cpu", pass_num=1, pass_log_prefix=os.path.join(td, "passlog")
            )
            self.assertIn("-an", p1["argv"])
            self.assertFalse(p1["audio_stream_copy"])
            p2 = eng.build_proxy_ffmpeg_argv(
                src, dst, cap_mb=16, video_bps=2_000_000, width=1080, height=1920, fps=30,
                backend="cloud_cpu", pass_num=2, pass_log_prefix=os.path.join(td, "passlog"),
                protect_pixel_sprite=True
            )
            self.assertIn("neighbor", " ".join(p2["argv"]))
            self.assertTrue(p2["audio_stream_copy"])

    def test_gif_engine_two_stage_palette_pixel_art(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            src = os.path.join(td, "master.mp4")
            dst = os.path.join(td, "master.teaser.gif")
            pal = os.path.join(td, "pal.png")
            pathlib.Path(src).write_bytes(b"mp4")
            res = eng.build_gif_ffmpeg_argv(src, dst, pal, cap_mb=8, duration_s=4.0, pixel_art=True)
            self.assertFalse(res["plan"]["uses_external_gifski"])
            self.assertEqual(res["plan"]["scale_flags"], "neighbor")
            self.assertEqual(res["plan"]["dither"], "none")
            self.assertIn("palettegen=stats_mode=diff", " ".join(res["pass1_argv"]))
            self.assertIn("paletteuse=dither=none", " ".join(res["pass2_argv"]))
            self.assertEqual(h.validate_ffmpeg_protocol_whitelist(res["pass1_argv"]), res["pass1_argv"])
            self.assertEqual(h.validate_ffmpeg_protocol_whitelist(res["pass2_argv"]), res["pass2_argv"])
            self.assertEqual(res["pass2_argv"].count("-protocol_whitelist"), 2)

    def test_house_standards_loaded_dynamically(self) -> None:
        self.assertEqual(eng.ROG_VRAM_LIMIT_MIB, 4740)
        self.assertEqual(eng.DEFAULT_AUDIO_TARGET_LUFS, -14.0)
        self.assertEqual(eng.DEFAULT_AUDIO_TRUE_PEAK_DBTP, -1.5)
        self.assertEqual(eng.CAPTION_SAFE_CENTER_XY, (540, 960))
        self.assertEqual(eng.CAPTION_SAFE_X_RANGE, (144, 936))

    def test_should_promote_sharper_guards_bool_nan_inf(self) -> None:
        self.assertTrue(eng.should_promote_sharper(50, 100))
        self.assertFalse(eng.should_promote_sharper(65, 100))
        self.assertFalse(eng.should_promote_sharper(False, True))
        self.assertFalse(eng.should_promote_sharper(True, 100))
        self.assertFalse(eng.should_promote_sharper(0, float("inf")))
        self.assertFalse(eng.should_promote_sharper(float("nan"), 100))
        self.assertFalse(eng.should_promote_sharper(float("inf"), 100))
        self.assertFalse(eng.should_promote_sharper(-1, 100))
        self.assertFalse(eng.should_promote_sharper(10, 0))

    def test_rejects_ffmpeg_uri_protocol_schemes(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            src = os.path.join(td, "master.mp4")
            dst = os.path.join(td, "master.shrunk.10mb.mp4")
            gif_dst = os.path.join(td, "master.teaser.gif")
            pathlib.Path(src).write_bytes(b"mp4")
            for bad_uri in (
                "file:///etc/passwd",
                "pipe:0",
                "http://example.com/a.mp4",
                "concat:a.mp4|b.mp4",
                " file:///tmp/x.mp4",
                "\u200b-i",
                "\u200bhttp://example.invalid/a.mp4",
            ):
                with self.assertRaises(ValueError, msg=f"src={bad_uri!r}"):
                    eng.validate_non_destructive_paths(bad_uri, dst, 10)
                with self.assertRaises(ValueError, msg=f"dst={bad_uri!r}"):
                    eng.validate_non_destructive_paths(src, f"{bad_uri}.shrunk.10mb.mp4", 10)
                with self.assertRaises(ValueError, msg=f"pal={bad_uri!r}"):
                    eng.build_gif_ffmpeg_argv(src, gif_dst, f"{bad_uri}.png", cap_mb=8, duration_s=4.0)
                with self.assertRaises(ValueError, msg=f"pass_log={bad_uri!r}"):
                    eng.build_proxy_ffmpeg_argv(
                        src, dst, cap_mb=10, video_bps=2_000_000, width=1080, height=1920, fps=30,
                        backend="cloud_cpu", pass_num=1, pass_log_prefix=bad_uri,
                    )

    def test_rejects_parent_symlink_and_hardlink_overwrite(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            real_dir = os.path.join(td, "real_dir")
            os.makedirs(real_dir)
            sym_dir = os.path.join(td, "sym_dir")
            os.symlink(real_dir, sym_dir)
            src_real = os.path.join(real_dir, "master.mp4")
            pathlib.Path(src_real).write_bytes(b"mp4")
            dst_via_sym = os.path.join(sym_dir, "master.shrunk.10mb.mp4")
            with self.assertRaises(ValueError):
                eng.validate_non_destructive_paths(src_real, dst_via_sym, 10)
            src_via_sym = os.path.join(sym_dir, "master.mp4")
            dst_real = os.path.join(real_dir, "master.shrunk.10mb.mp4")
            with self.assertRaises(ValueError):
                eng.validate_non_destructive_paths(src_via_sym, dst_real, 10)
            # Parent symlink disguised with '..' traversal
            dotdot_src = os.path.join(sym_dir, "..", "real_dir", "master.mp4")
            with self.assertRaises(ValueError):
                eng.validate_non_destructive_paths(dotdot_src, dst_real, 10)
            # Hardlink in-place overwrite
            hardlink_dst = os.path.join(real_dir, "master.shrunk.10mb.mp4")
            os.link(src_real, hardlink_dst)
            with self.assertRaises(ValueError):
                eng.validate_non_destructive_paths(src_real, hardlink_dst, 10)

    def test_rejects_flag_injection_and_control_chars(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            src = os.path.join(td, "master.mp4")
            dst = os.path.join(td, "master.shrunk.10mb.mp4")
            gif_dst = os.path.join(td, "master.teaser.gif")
            pal = os.path.join(td, "pal.png")
            pathlib.Path(src).write_bytes(b"mp4")
            with self.assertRaises(ValueError):
                eng.validate_non_destructive_paths("-i", dst, 10)
            with self.assertRaises(ValueError):
                eng.validate_non_destructive_paths(src, os.path.join(td, "bad\x00.shrunk.10mb.mp4"), 10)
            with self.assertRaises(ValueError):
                eng.validate_non_destructive_paths(src, os.path.join(td, "bad\n.shrunk.10mb.mp4"), 10)
            with self.assertRaises(ValueError):
                eng.build_gif_ffmpeg_argv(src, gif_dst, "-pal.png", cap_mb=8, duration_s=4.0)
            with self.assertRaises(ValueError):
                eng.build_gif_ffmpeg_argv(src, gif_dst, os.path.join(td, "pal\x00.png"), cap_mb=8, duration_s=4.0)
            # pass_log_prefix leading '-' and '-' basename
            with self.assertRaises(ValueError):
                eng.build_proxy_ffmpeg_argv(
                    src, dst, cap_mb=10, video_bps=2_000_000, width=1080, height=1920, fps=30,
                    backend="cloud_cpu", pass_num=1, pass_log_prefix="-passlog",
                )
            with self.assertRaises(ValueError):
                eng.build_proxy_ffmpeg_argv(
                    src, dst, cap_mb=10, video_bps=2_000_000, width=1080, height=1920, fps=30,
                    backend="cloud_cpu", pass_num=1, pass_log_prefix=os.path.join(td, "-passlog"),
                )
            # pass_log_prefix parent symlink and collision with src/dst
            sym_dir = os.path.join(td, "sym_log")
            os.symlink(td, sym_dir)
            with self.assertRaises(ValueError):
                eng.build_proxy_ffmpeg_argv(
                    src, dst, cap_mb=10, video_bps=2_000_000, width=1080, height=1920, fps=30,
                    backend="cloud_cpu", pass_num=1, pass_log_prefix=os.path.join(sym_dir, "log"),
                )
            with self.assertRaises(ValueError):
                eng.build_proxy_ffmpeg_argv(
                    src, dst, cap_mb=10, video_bps=2_000_000, width=1080, height=1920, fps=30,
                    backend="cloud_cpu", pass_num=1, pass_log_prefix=src,
                )
            # Valid palette sanity check with non-png / symlink / collision rejections
            with self.assertRaises(ValueError):
                eng.build_gif_ffmpeg_argv(src, gif_dst, os.path.join(td, "pal.jpg"), cap_mb=8, duration_s=4.0)
            os.link(src, pal)
            with self.assertRaises(ValueError):
                eng.build_gif_ffmpeg_argv(src, gif_dst, pal, cap_mb=8, duration_s=4.0)
            os.unlink(pal)
            real_pal = os.path.join(td, "real_pal.png")
            pathlib.Path(real_pal).write_bytes(b"png")
            os.symlink(real_pal, pal)
            with self.assertRaises(ValueError):
                eng.build_gif_ffmpeg_argv(src, gif_dst, pal, cap_mb=8, duration_s=4.0)
            os.unlink(pal)
            # palette inside symlinked parent dir
            with self.assertRaises(ValueError):
                eng.build_gif_ffmpeg_argv(
                    src, gif_dst, os.path.join(sym_dir, "pal.png"), cap_mb=8, duration_s=4.0
                )

    def test_numeric_enum_validation_and_libx264_pix_fmt(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            src = os.path.join(td, "master.mp4")
            dst = os.path.join(td, "master.shrunk.10mb.mp4")
            pathlib.Path(src).write_bytes(b"mp4")
            # Invalid kind
            with self.assertRaises(ValueError):
                eng.validate_non_destructive_paths(src, dst, 10, kind="bogus")
            # Invalid cap_mb (bool/NaN/Inf/<=0)
            for bad in (True, False, 0, -5, float("nan"), float("inf")):
                with self.assertRaises(ValueError):
                    eng.validate_non_destructive_paths(src, dst, bad)
            # Invalid numeric args for build_proxy_ffmpeg_argv
            base_kw = dict(cap_mb=10, video_bps=2_000_000, width=1080, height=1920, fps=30)
            for bad_bps in (True, 0, -1, 1.5):
                with self.assertRaises(ValueError):
                    eng.build_proxy_ffmpeg_argv(src, dst, **{**base_kw, "video_bps": bad_bps})
            for bad_dim in (True, 0, 1, -10):
                with self.assertRaises(ValueError):
                    eng.build_proxy_ffmpeg_argv(src, dst, **{**base_kw, "width": bad_dim})
                with self.assertRaises(ValueError):
                    eng.build_proxy_ffmpeg_argv(src, dst, **{**base_kw, "height": bad_dim})
            for bad_fps in (True, 0, -30, float("nan"), float("inf")):
                with self.assertRaises(ValueError):
                    eng.build_proxy_ffmpeg_argv(src, dst, **{**base_kw, "fps": bad_fps})
            for bad_vram in (True, 0, -100, eng.ROG_VRAM_LIMIT_MIB + 1):
                with self.assertRaises(ValueError):
                    eng.build_proxy_ffmpeg_argv(src, dst, **{**base_kw, "vram_budget_mib": bad_vram})
            # Invalid codec for backend
            with self.assertRaises(ValueError):
                eng.build_proxy_ffmpeg_argv(src, dst, **base_kw, backend="rog_cuda", codec="av1")
            with self.assertRaises(ValueError):
                eng.build_proxy_ffmpeg_argv(src, dst, **base_kw, backend="cloud_cpu", codec="hevc")
            # Invalid pass_num
            with self.assertRaises(ValueError):
                eng.build_proxy_ffmpeg_argv(src, dst, **base_kw, backend="cloud_cpu", pass_num=True)
            with self.assertRaises(ValueError):
                eng.build_proxy_ffmpeg_argv(src, dst, **base_kw, backend="cloud_cpu", pass_num=3)
            with self.assertRaises(ValueError):
                eng.build_proxy_ffmpeg_argv(
                    src, dst, **base_kw, backend="rog_cuda", pass_num=1, pass_log_prefix=os.path.join(td, "p")
                )
            with self.assertRaises(ValueError):
                eng.build_proxy_ffmpeg_argv(
                    src, dst, **base_kw, backend="cloud_cpu", codec="av1", pass_num=1, pass_log_prefix=os.path.join(td, "p")
                )
            # cloud_cpu libx264 includes -pix_fmt yuv420p
            cpu_res = eng.build_proxy_ffmpeg_argv(src, dst, **base_kw, backend="cloud_cpu", codec="h264")
            argv = cpu_res["argv"]
            self.assertIn("-pix_fmt", argv)
            self.assertEqual(argv[argv.index("-pix_fmt") + 1], "yuv420p")
            # plan_size_capped_gif_stages validation
            for bad_bytes in (True, 0, -100):
                with self.assertRaises(ValueError):
                    eng.plan_size_capped_gif_stages(bad_bytes, 4.0)
            for bad_dur in (True, 0, -1.0, float("nan"), float("inf")):
                with self.assertRaises(ValueError):
                    eng.plan_size_capped_gif_stages(1024 * 1024, bad_dur)
            for bad_margin in (True, 0, -0.5, 1.01, float("nan"), float("inf")):
                with self.assertRaises(ValueError):
                    eng.plan_size_capped_gif_stages(1024 * 1024, 4.0, safety_margin=bad_margin)


if __name__ == "__main__":
    unittest.main()
