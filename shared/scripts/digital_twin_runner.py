#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""workstation 6 GB VRAM Commercial-Safe Digital Twin, Lip-Sync, Cinema Studio Optics & Active-Pill Runner."""

from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
import json
import math
import os
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
import re
import shlex
import sys as _sys
_sys.path.insert(0, str(Path(__file__).resolve().parent))
import house_standards  # noqa: E402  (encode and sharpen numbers come from the house file)
import subprocess
import sys
from typing import Any, Sequence


def _pkg_version() -> str:
    src_dir = REPO_ROOT / "src"
    try:
        from chaos_cut.version_resolver import resolve_package_version
    except ImportError:
        if src_dir.is_dir() and str(src_dir) not in sys.path:
            sys.path.insert(0, str(src_dir))
        from chaos_cut.version_resolver import resolve_package_version
    return resolve_package_version()["version"]

HARD_PEAK_VRAM_CEILING_GB: float = float(house_standards.vram_limits()["peak_ceiling_gb"])  # house workstation.vram, derived once
DEFAULT_WORKSTATION_VRAM_GB: float = 6.0
RTL_UNICODE_RE = re.compile(r"[\u0591-\u07FF\u08A0-\u08FF\uFB1D-\uFDFD\uFE70-\uFEFC]")
HEX_COLOR_RE = re.compile(r"^#?([0-9A-Fa-f]{6})$")

STANDARD_BASE_PLATES: tuple[str, ...] = (
    "neutral-front",
    "explain-left",
    "explain-right",
    "emphasis-nod",
    "myth-bust-pause",
    "listening-loop",
    "warm-smile-idle",
    "closing-cta",
)


@dataclass(frozen=True)
class LicenseEntry:
    model_id: str
    spdx: str
    commercial_safe: bool
    category: str
    notes: str
    remediation: str = ""


APPROVED_MODELS: dict[str, LicenseEntry] = {
    "musetalk-1.5": LicenseEntry("musetalk-1.5", "MIT", True, "lip-sync", "MuseTalk 1.5 latent lip-sync (not live: off until the owner decides)."),
    "ditto-talkinghead-mediapipe": LicenseEntry("ditto-talkinghead-mediapipe", "Apache-2.0", True, "digital-twin", "Ditto + MediaPipe CPU cropper. Not for anime characters (owner 2026-12-12)."),
    "liveportrait-mediapipe": LicenseEntry("liveportrait-mediapipe", "MIT AND Apache-2.0", True, "portrait-reenactment", "LivePortrait + MediaPipe CPU swap. Not for anime characters (owner 2026-12-12)."),
    "chatterbox-tts": LicenseEntry("chatterbox-tts", "MIT", True, "tts", "Chatterbox Nano CPU TTS (Turbo rejected by ear 2026-12-11, owner-override only)."),
    "qwen3-tts": LicenseEntry("qwen3-tts", "Apache-2.0", True, "tts", "Qwen3-TTS voice cloning."),
    "faster-whisper": LicenseEntry("faster-whisper", "MIT", True, "asr-alignment", "Faster-Whisper word timestamps."),
    "stable-diffusion-cpp": LicenseEntry("stable-diffusion-cpp", "MIT", True, "cinema-optics-image", "GGUF sd-cli 6 GB inference."),
    "wan2.1-1.3b": LicenseEntry("wan2.1-1.3b", "Apache-2.0", True, "cinema-optics-video", "Wan 2.1 1.3B 6 GB video model."),
    "ben2-base": LicenseEntry("ben2-base", "MIT", True, "formula-v8-matting", "BEN2-Base hair & glasses matting."),
    "birefnet": LicenseEntry("birefnet", "MIT", True, "formula-v8-matting", "BiRefNet dichotomous segmentation."),
    "modnet": LicenseEntry("modnet", "Apache-2.0", True, "formula-v8-matting", "MODNet portrait matting."),
    "vitmatte-small": LicenseEntry("vitmatte-small", "Apache-2.0", True, "formula-v8-matting", "ViTMatte-Small hair-strand refinement."),
    "sam2.1-tiny": LicenseEntry("sam2.1-tiny", "Apache-2.0", True, "formula-v8-segmentation", "SAM 2.1 Tiny temporal mask tracking."),
    "marigold-normals-lcm": LicenseEntry("marigold-normals-lcm", "Apache-2.0", True, "formula-v8-normals", "Marigold LCM surface normals."),
    "mediapipe-face-landmarker": LicenseEntry("mediapipe-face-landmarker", "Apache-2.0", True, "face-detector", "MediaPipe 478 CPU mesh (0 MB VRAM)."),
    "ic-light-sd15-fbc": LicenseEntry("ic-light-sd15-fbc", "Apache-2.0 AND CreativeML-OpenRAIL-M", True, "formula-v8-relighting", "IC-Light SD1.5 (UNUSED: relight is the locked A0 BT.709 fix; no relight model runs)."),
    "light-a-video": LicenseEntry("light-a-video", "Apache-2.0", True, "formula-v8-relighting", "Light-A-Video (UNUSED: relight is the locked A0 BT.709 fix; no relight model runs)."),
    "oidn": LicenseEntry("oidn", "Apache-2.0", True, "formula-v8-denoise", "Intel Open Image Denoise."),
    "libplacebo-cas": LicenseEntry("libplacebo-cas", "LGPL-2.1-or-later AND MIT", True, "optical-polish", "libplacebo Vulkan CAS, ewa_lanczos4sharpest & 16-bit deband (0 training data)."),
    "opencolorio-v2": LicenseEntry("opencolorio-v2", "BSD-3-Clause", True, "color-management", "OpenColorIO v2 Rec.2020 / ACES 2.0."),
    "deepfilternet3": LicenseEntry("deepfilternet3", "MIT OR Apache-2.0", True, "audio-mastering", "DeepFilterNet3 --pf with the house attenuation limit (denoise.deepfilternet_atten_lim_db, REVAMP)."),
    "nara-wpe": LicenseEntry("nara-wpe", "MIT", True, "audio-dereverb", "NARA-WPE CPU multi-tap late-reverb cancellation."),
    "mossformer2-se-48k": LicenseEntry("mossformer2-se-48k", "Apache-2.0", True, "audio-enhancement", "ClearerVoice MossFormer2_SE_48K speech enhancer."),
    "rhubarb-lip-sync": LicenseEntry("rhubarb-lip-sync", "MIT", True, "anime-viseme", "Rhubarb Lip Sync 2D puppet visemes."),
}

BLOCKED_MODELS: dict[str, LicenseEntry] = {
    "wav2lip": LicenseEntry("wav2lip", "Non-Commercial (LRS2)", False, "lip-sync", "BBC LRS2 NC dataset.", "Use ditto-talkinghead-mediapipe (or anime-portrait-talking-rig for anime)."),
    "sadtalker": LicenseEntry("sadtalker", "Apache-2.0-Code AND Non-Commercial-Weights", False, "lip-sync", "Rejected neural lip-sync + NC/mixed research weights.", "Use anime-portrait-talking-rig or ditto-talkinghead-mediapipe."),
    "v-express": LicenseEntry("v-express", "Non-Commercial-Weights", False, "digital-twin", "NC weights + InsightFace.", "Use ditto-talkinghead-mediapipe."),
    "insightface-buffalo_l": LicenseEntry("insightface-buffalo_l", "Non-Commercial-Academic", False, "face-detector", "InsightFace buffalo_l is NC.", "Use --detector mediapipe."),
    "ditto-stock-insightface": LicenseEntry("ditto-stock-insightface", "Non-Commercial-Academic", False, "digital-twin", "Bundles InsightFace buffalo_l.", "Run patch_ditto_liveportrait_mediapipe.sh."),
    "liveportrait-stock-insightface": LicenseEntry("liveportrait-stock-insightface", "Non-Commercial-Academic", False, "portrait-reenactment", "Bundles InsightFace buffalo_l.", "Run patch_ditto_liveportrait_mediapipe.sh."),
    "codeformer": LicenseEntry("codeformer", "NTU-S-Lab-1.0-NC", False, "face-restoration", "Non-commercial only.", "Use Lanczos + character_video_denoise.py coherent pore-coring (never Real-ESRGAN on real faces)."),
    "gfpgan": LicenseEntry("gfpgan", "NVIDIA-NC", False, "face-restoration", "StyleGAN2-FFHQ NC prior.", "Omit --face_enhance."),
    "rmbg-1.4": LicenseEntry("rmbg-1.4", "BRIA-NC", False, "matting", "Non-commercial weights.", "Use ben2-base or birefnet."),
    "rmbg-2.0": LicenseEntry("rmbg-2.0", "CC-BY-NC-4.0", False, "matting", "Non-commercial weights.", "Use ben2-base or birefnet."),
    "lbm-relighting": LicenseEntry("lbm-relighting", "CC-BY-NC-4.0", False, "relighting", "Non-commercial only.", "Use a neutral ffmpeg gain only (no relight rig)."),
    "relightvid": LicenseEntry("relightvid", "CC-BY-NC-SA-4.0", False, "relighting", "Non-commercial only.", "Use a neutral ffmpeg A0 gain only (no relight rig)."),
    "unirelight": LicenseEntry("unirelight", "NVIDIA-OneWay-NC", False, "relighting", "Non-commercial only.", "Use a neutral ffmpeg gain only (no relight rig)."),
    "rvm": LicenseEntry("rvm", "GPL-3.0-only AND NC", False, "matting", "GPL-3.0 + VideoMatte240K NC.", "Use ben2-base + vitmatte-small."),
    "robustvideomatting": LicenseEntry("robustvideomatting", "GPL-3.0-only AND NC", False, "matting", "GPL-3.0 + VideoMatte240K NC.", "Use ben2-base + vitmatte-small."),
    "ic-light-flux-dev": LicenseEntry("ic-light-flux-dev", "FLUX.1-dev-NC", False, "relighting", "FLUX.1-dev NC.", "Use a neutral ffmpeg A0 gain only (no relight rig)."),
    "ultralytics-yolo": LicenseEntry("ultralytics-yolo", "AGPL-3.0-only", False, "face-detector", "Viral AGPL-3.0.", "Use mediapipe-face-landmarker."),
    "uvr-deecho-dereverb": LicenseEntry("uvr-deecho-dereverb", "Unverified-Model-Zoo", False, "audio-dereverb", "Unlicensed / non-commercial weights.", "Use nara-wpe + mossformer2-se-48k."),
    "mdx-net": LicenseEntry("mdx-net", "Unverified-Model-Zoo", False, "audio-dereverb", "Unlicensed / non-commercial weights.", "Use mossformer2-se-48k."),
    "voicefixer": LicenseEntry("voicefixer", "CC-BY-4.0-Vocoder-Drift", False, "audio-restoration", "44.1 kHz vocoder alters Arabic timbre.", "Use podcast_voice_isolator.py."),
    "facebook-denoiser": LicenseEntry("facebook-denoiser", "CC-BY-NC-4.0", False, "audio-denoise", "Non-commercial license.", "Use deepfilternet3."),
    "realesrgan-x4v3": LicenseEntry("realesrgan-x4v3", "BSD-3-Clause-Code AND Academic-Dataset-Taint", False, "detail-recovery", "Stock pretrained weights trained on DIV2K (academic-only)/Flickr2K/OST (#176; issues #1015/#1016/#1018).", "Use Lanczos + character_video_denoise.py (real faces) or libplacebo-cas / ewa_lanczos4sharpest (0 training data)."),
    "realesrgan-x4plus-anime-6b": LicenseEntry("realesrgan-x4plus-anime-6b", "BSD-3-Clause-Code AND Academic-Dataset-Taint", False, "anime-upscale", "Stock pretrained weights trained on DIV2K (academic-only)/Flickr2K/OST (#176; issues #1015/#1016/#1018).", "Use libplacebo Vulkan ewa_lanczos4sharpest (upscale_x4.py default, A/B anime-upscale-x4-spdx-2026-12-20)."),
    "kokoro-82m": LicenseEntry("kokoro-82m", "Apache-2.0-Code AND GPL-3.0-espeak-ng", False, "tts", "Disabled: transitive GPL-3.0 espeak-ng G2P dependency and no Arabic support.", "Use chatterbox-tts (Chatterbox Nano) or qwen3-tts."),
    "fish-speech": LicenseEntry("fish-speech", "Fish-Audio-Research-Cap", False, "tts", "v1.0 <$500k revenue cap + hosted service ban.", "Use chatterbox-tts or qwen3-tts."),
    "fish-speech-s2-pro": LicenseEntry("fish-speech-s2-pro", "Research-Only", False, "tts", "S2-Pro research weights prohibited commercially.", "Use chatterbox-tts or qwen3-tts."),
    "s2-pro": LicenseEntry("s2-pro", "Research-Only", False, "tts", "Fish Speech S2-Pro research weights prohibited commercially.", "Use chatterbox-tts or qwen3-tts."),
    "espeak-ng": LicenseEntry("espeak-ng", "GPL-3.0", False, "tts-g2p", "Transitive GPL-3.0 G2P dependency.", "Use chatterbox-tts or qwen3-tts."),
    "audiocraft": LicenseEntry("audiocraft", "CC-BY-NC-4.0", False, "audio-gen", "Non-commercial MusicGen/AudioCraft weights.", "Use earshot MIT synth or CC0 stems."),
    "musicgen": LicenseEntry("musicgen", "CC-BY-NC-4.0", False, "audio-gen", "Non-commercial MusicGen weights.", "Use earshot MIT synth or CC0 stems."),
    "f5-tts": LicenseEntry("f5-tts", "MIT-Code AND CC-BY-NC-Emilia-Weights", False, "tts", "Pretrained Emilia weights are CC-BY-NC.", "Use chatterbox-tts or qwen3-tts."),
}

BANNED_AUDIO_CHECKPOINTS: frozenset[str] = frozenset({
    "fish-speech",
    "fish-speech-s2-pro",
    "s2-pro",
    "audiocraft",
    "musicgen",
    "kokoro-82m",
    "espeak-ng",
    "f5-tts",
})

MODEL_ALIASES: dict[str, str] = {
    "insightface": "insightface-buffalo_l",
    "buffalo_l": "insightface-buffalo_l",
    "musetalk": "musetalk-1.5",
    "realesr-general-x4v3": "realesrgan-x4v3",
    "libplacebo-ewa-lanczos": "libplacebo-cas",
    "ewa_lanczos4sharpest": "libplacebo-cas",
    "realesrgan_x4plus_anime_6b": "realesrgan-x4plus-anime-6b",
    "kokoro": "kokoro-82m",
    "realesrgan-x4plus": "realesrgan-x4plus-anime-6b",
    "realesrgan": "realesrgan-x4v3",
    "real-esrgan": "realesrgan-x4v3",
    "sd-cpp": "stable-diffusion-cpp",
    "stable-diffusion.cpp": "stable-diffusion-cpp",
    "mediapipe": "mediapipe-face-landmarker",
    "deepfilternet": "deepfilternet3",
    "yolo": "ultralytics-yolo",
    "nara_wpe": "nara-wpe",
    "mossformer2": "mossformer2-se-48k",
    "rhubarb": "rhubarb-lip-sync",
    "anime_6b": "realesrgan-x4plus-anime-6b",
}

CINEMA_CAMERAS: dict[str, dict[str, str]] = {
    "full_frame_cine_digital": {"label": "Full-Frame Digital Cinema (36x24mm)", "prompt_tokens": "shot on full-frame digital cinema camera, 36x24mm sensor, 15.5-stop dynamic range, creamy highlight roll-off"},
    "grand_format_70mm_film": {"label": "Grand Format 65mm/70mm 5-Perf Film", "prompt_tokens": "shot on grand format 65mm 70mm 5-perf cinema film stock, ultra-fine organic silver-halide grain, rich filmic latitude"},
    "studio_digital_s35": {"label": "Super35 Reference Studio Digital", "prompt_tokens": "shot on Super35 studio reference digital cinema camera, dual-gain 16-stop latitude, 180-degree shutter cadence"},
    "classic_16mm_film": {"label": "Classic Super16 Motion Picture Celluloid", "prompt_tokens": "shot on classic Super16 16mm motion picture film stock, tactile organic celluloid grain, subtle warm halation"},
    "modular_8k_digital": {"label": "Modular 8K Full-Frame Digital Cinema", "prompt_tokens": "shot on modular 8K digital cinema camera, ultra-clean micro-contrast resolving power, crisp shadow separation"},
    "large_format_vista": {"label": "Large-Format VistaVision 8-Perf", "prompt_tokens": "shot on large-format VistaVision 8-perf cinema format, expansive spatial depth, velvety highlight shoulder"},
}

CINEMA_LENSES: dict[str, dict[str, str]] = {
    "compact_anamorphic": {"label": "2x Compact Anamorphic Prime", "prompt_tokens": "paired with 2x compact anamorphic cinema lens, oval bokeh, subtle horizontal cyan optical flare"},
    "70s_cinema_prime": {"label": "1970s Vintage Multi-Coated Prime", "prompt_tokens": "paired with 1970s vintage cinema prime lens, warm amber multi-coating bloom, painterly focus roll-off"},
    "extreme_macro": {"label": "1:1 Apochromatic Cinema Macro Prime", "prompt_tokens": "paired with 1:1 apochromatic extreme macro cinema prime, microscopic surface detail, paper-thin critical focus"},
    "creative_tilt": {"label": "Scheimpflug Creative Tilt-Shift Prime", "prompt_tokens": "paired with Scheimpflug creative tilt cinema lens, selective oblique focal plane, directional defocus"},
    "cooke_warm_prime": {"label": "Warm Portrait Spherical Cinema Prime", "prompt_tokens": "paired with warm portrait cinema prime lens, three-dimensional optical pop, velvety circular bokeh"},
    "clinical_aspherical": {"label": "Modern Ultra-Fast Aspherical Master Prime", "prompt_tokens": "paired with modern clinical aspherical master prime lens, corner-to-corner MTF sharpness, zero distortion"},
}


def audit_model_list(models: Sequence[str] | None = None) -> tuple[int, dict[str, Any]]:
    targets = list(models) if models else sorted(APPROVED_MODELS.keys())
    approved, blocked = [], []
    for raw in targets:
        canonical = MODEL_ALIASES.get(raw.strip().lower(), raw.strip().lower())
        if canonical in APPROVED_MODELS:
            approved.append({**asdict(APPROVED_MODELS[canonical]), "requested": raw, "status": "APPROVED"})
        elif canonical in BLOCKED_MODELS:
            blocked.append({**asdict(BLOCKED_MODELS[canonical]), "requested": raw, "status": "BLOCKED"})
        else:
            blocked.append({"requested": raw, "model_id": canonical, "spdx": "UNVERIFIED", "commercial_safe": False, "status": "UNVERIFIED"})
    ok = len(blocked) == 0
    return (0 if ok else 2), {
        "commercialSafe": ok,
        "approvedCount": len(approved),
        "blockedCount": len(blocked),
        "catalogApprovedTotal": len(APPROVED_MODELS),
        "catalogBlockedTotal": len(BLOCKED_MODELS),
        "approved": approved,
        "blocked": blocked,
    }


def _fps_of(path: Path) -> float:
    try:
        proc = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=r_frame_rate", "-of", "csv=p=0", str(path)],
            capture_output=True, text=True, timeout=10,
        )
        if proc.returncode != 0:
            return 30.0
        first_line = (proc.stdout.strip().splitlines() or [""])[0].strip().rstrip(",")
        n, _, d = first_line.partition("/")
        den = float(d or 1)
        num = float(n)
        if not (math.isfinite(num) and math.isfinite(den)) or den <= 0.0 or num <= 0.0:
            return 30.0
        return num / den
    except (ValueError, ZeroDivisionError, OSError, subprocess.TimeoutExpired):
        return 30.0


def _audio_args() -> list[str]:
    """house encode.final.audio, e.g. 'aac <bitrate> <rate> kHz' -> ffmpeg args."""
    m = re.match(r"(\w+)\s+(\d+k)\s+(\d+)\s*kHz", str(house_standards.get("encode.final.audio")))
    if not m:
        raise ValueError("house encode.final.audio must read '<codec> <bitrate>k <rate> kHz'")
    return ["-c:a", m.group(1), "-b:a", m.group(2), "-ar", str(int(m.group(3)) * 1000)]


def build_bake_plates_plan(
    raw_dir: Path,
    out_dir: Path,
    aspect: str = "9:16",
    accent_hex: str = "#0060A8",
    plates: Sequence[str] | None = None,
    dry_run: bool = True,
    include_musetalk_latents: bool = False,
    owner_override: bool = False,
) -> tuple[int, dict[str, Any]]:
    if include_musetalk_latents and not owner_override:
        return 2, {"ok": False, "error": "not live: MuseTalk off until owner decides. Pass --owner-override with --include-musetalk-latents only with the owner's explicit yes."}
    models = [
        "ben2-base", "vitmatte-small", "marigold-normals-lcm",
        "mediapipe-face-landmarker",
    ]
    if include_musetalk_latents:
        models.append("musetalk-1.5")
    code, audit = audit_model_list(models)
    if code != 0:
        return code, {"ok": False, "licenseAudit": audit}
    width, height = (1080, 1920) if aspect == "9:16" else (1920, 1080)
    selected = list(plates) if plates else list(STANDARD_BASE_PLATES)
    relight_script = Path(__file__).resolve().with_name("restore_and_relight_presenter.py")
    est_peak = 4.45 if include_musetalk_latents else 4.35
    items = []
    for plate_name in selected:
        src = raw_dir / f"{plate_name}.mp4"
        relit = out_dir / f"{plate_name}_studio_relit.mp4"
        plan_json = out_dir / f"{plate_name}_12stage_plan.json"
        argvs = [
            [
                sys.executable, str(relight_script), "plan-12stage",
                "--input", str(src), "--output", str(relit),
                "--accent", accent_hex, "--width", str(width), "--height", str(height),
            ]
        ]
        cmds = [
            f"python3 restore_and_relight_presenter.py plan-12stage --input {shlex.quote(str(src))} --output {shlex.quote(str(relit))} --accent {shlex.quote(accent_hex)} --width {width} --height {height}",
        ]
        entry: dict[str, Any] = {
            "plateId": plate_name,
            "sourceVideo": str(src),
            "relitPlateVideo": str(relit),
            "plan12StagePath": str(plan_json),
            "estPeakVramGb": est_peak,
            "argvCommands": argvs,
            "commands": cmds,
        }
        if include_musetalk_latents:
            latents = out_dir / "latents" / plate_name
            entry["musetalkLatentCache"] = str(latents)
            mt_argv = [
                sys.executable, "-m", "musetalk.scripts.realtime_inference",
                "--preparation", "True", "--video_path", str(relit),
                "--bbox_shift", "0", "--use_float16", "--result_dir", str(latents),
            ]
            argvs.append(mt_argv)
            cmds.append(shlex.join(mt_argv))
        items.append(entry)
    if not dry_run:
        out_dir.mkdir(parents=True, exist_ok=True)
        for item in items:
            res = subprocess.run(
                item["argvCommands"][0],
                check=True,
                capture_output=True,
                text=True,
                timeout=900,
            )
            Path(item["plan12StagePath"]).write_text(res.stdout, encoding="utf-8")
            if include_musetalk_latents:
                subprocess.run(item["argvCommands"][1], shell=False, check=True, timeout=1800)
    return 0, {
        "ok": True,
        "aspect": aspect,
        "width": width,
        "height": height,
        "accentHex": accent_hex,
        "plateCount": len(items),
        "estimatedPeakStageVramGb": est_peak,
        "hardPeakVramCeilingGb": HARD_PEAK_VRAM_CEILING_GB,
        "musetalkLatentsIncluded": include_musetalk_latents,
        "musetalkStatus": "owner-override-enabled" if include_musetalk_latents else "excluded-by-owner-quality-verdict",
        "plates": items,
        "dryRun": dry_run,
    }


def build_run_twin_plan(
    mode: str,
    source: Path,
    script_text_or_wav: str,
    voice_ref: Path,
    out_mp4: Path,
    tts_engine: str = "chatterbox-nano",
    detector: str = "mediapipe",
    dry_run: bool = True,
    owner_override: bool = False,
    allow_cpu_fallback: bool = False,
) -> tuple[int, dict[str, Any]]:
    if detector.strip().lower() != "mediapipe":
        return 2, {"ok": False, "error": f"Blocked non-commercial detector {detector!r}; pass --detector mediapipe."}
    if (mode == "musetalk" or tts_engine == "chatterbox-turbo") and not owner_override:
        return 2, {"ok": False, "error": "not live: MuseTalk off until owner decides; Turbo rejected by ear 2026-12-11. Pass --owner-override only with the owner's explicit yes."}
    req = [
        "mediapipe-face-landmarker",
        "deepfilternet3",
        "libplacebo-cas",
        "musetalk-1.5" if mode == "musetalk" else "ditto-talkinghead-mediapipe",
    ]
    if tts_engine in ("chatterbox-nano", "chatterbox-turbo"):
        req.append("chatterbox-tts")
    elif tts_engine == "qwen3-tts":
        req.append("qwen3-tts")
    code, audit = audit_model_list(req)
    if code != 0:
        return code, {"ok": False, "licenseAudit": audit}

    work_dir = out_mp4.parent / f".work_{out_mp4.stem}"
    raw_wav = work_dir / "01_tts.wav"
    dfn_dir = work_dir / "02_dfn"
    dfn_wav = dfn_dir / raw_wav.name
    dry_wav = work_dir / "01_viseme_16k.wav"
    master_wav = work_dir / "01_master_48k.wav"
    sync_mp4 = work_dir / "02_sync.mp4"
    detail_mkv = work_dir / "03_detail.mkv"

    tts_vram = {
        "chatterbox-nano": 0.0,
        "precomputed-wav": 0.0,
        "chatterbox-turbo": 2.6,
        "qwen3-tts": 3.5,
    }[tts_engine]
    sync_vram = 4.45 if mode == "musetalk" else 4.60

    pass1_argvs = [
        # DFN3 writes a NEW file (deep-filter keeps the input name, so it gets its own dir); 01_tts.wav is never overwritten
        ["deep-filter", str(raw_wav), "--pf", "--atten-lim-db", str(int(house_standards.get("denoise.deepfilternet_atten_lim_db"))), "-o", str(dfn_dir)],  # house DFN3 --pf with denoise.deepfilternet_atten_lim_db (Shorts/presenter chain)
        ["nice", "-n", "10", "ffmpeg", "-nostdin", "-y", "-threads", "7", "-i", str(dfn_wav), "-threads", "7", "-ac", "1", "-ar", "16000", str(dry_wav)],
        ["bash", str(REPO_ROOT / "skills/loudness-mastering/scripts/master_linear.sh"), str(dfn_wav), str(master_wav), str(work_dir / "master_report.txt")],  # master only after DFN3  # REVAMP (marked, owners Course Producer/Orchestrator): linear master, no single-pass loudnorm
    ]
    pass2_argv = (
        [sys.executable, "-m", "musetalk.scripts.inference", "--video_path", str(source), "--audio_path", str(dry_wav), "--use_float16", "--batch_size", "1", "--output_path", str(sync_mp4)]
        if mode == "musetalk"
        else [sys.executable, "inference.py", "--audio_path", str(dry_wav), "--source_path", str(source), "--output_path", str(sync_mp4)]
    )
    pass2_env = {} if mode == "musetalk" else {"MEDIAPIPE_SWAP_ACTIVE": "1"}
    pass3_argvs = [["nice", "-n", "10", "ffmpeg", "-nostdin", "-y", "-threads", "7", "-filter_threads", "7", "-i", str(sync_mp4), "-threads", "7", "-vf", "scale=iw:ih:flags=lanczos", "-c:v", "ffv1", "-level", "3", "-c:a", "copy", str(detail_mkv)]]  # REVAMP (marked): Real-ESRGAN is not used on real faces (SSIM 0.935 vs Lanczos 0.966); lossless FFV1 pass-through
    pass4_fps = _fps_of(detail_mkv) if detail_mkv.is_file() else _fps_of(source)
    if dry_run and not allow_cpu_fallback:
        # Dry-run plans keep the canonical production NVENC command regardless of host CPU-test mode or missing NVENC.
        pass4_enc = [*shlex.split(str(house_standards.get("encode.final.ffmpeg_args"))), *house_standards.encode_rate_cap(pass4_fps)]
        pass4_nvenc_probed = house_standards.nvenc_available()
    else:
        pass4_enc = house_standards.resolve_final_encode_args(pass4_fps, allow_cpu_fallback=allow_cpu_fallback)
        pass4_nvenc_probed = house_standards.is_codec_selected(pass4_enc, str(house_standards.get("encode.final.codec")))
    pass4_argvs = [[
        "nice", "-n", "10", "ffmpeg", "-nostdin", "-y", "-filter_threads", "7",
        "-threads", "7", "-i", str(detail_mkv),
        "-threads", "7", "-i", str(master_wav),
        "-map", "0:v:0", "-map", "1:a:0", "-threads", "7",
        "-vf", str(house_standards.get("picture.sharpen_last_vf")),  # sharpen once, last (house picture.sharpen_last_vf)
        *pass4_enc,  # the single lossy pass (house encode.final; NVENC default, explicit CPU opt-in only)
        *_audio_args(), str(out_mp4),
    ]]

    passes = [
        {
            "passId": 1,
            "name": "Voice Clone, DFN3 (new file), Dry 16kHz Viseme, Linear Master",
            "estPeakVramGb": tts_vram,
            "vramUnloadOnExit": True,
            "argvCommands": pass1_argvs,
            "commands": [shlex.join(a) for a in pass1_argvs],
        },
        {
            "passId": 2,
            "name": f"Latent Lip-Sync ({mode}, FP16, MediaPipe CPU)",
            "estPeakVramGb": sync_vram,
            "vramUnloadOnExit": True,
            "env": pass2_env,
            "argvCommands": [pass2_argv],
            "commands": [
                (
                    f"python3 -m musetalk.scripts.inference --video_path {shlex.quote(str(source))} "
                    + f"--audio_path {shlex.quote(str(dry_wav))} --use_float16 --batch_size 1 --output_path {shlex.quote(str(sync_mp4))}"
                    if mode == "musetalk"
                    else f"MEDIAPIPE_SWAP_ACTIVE=1 python3 inference.py --audio_path {shlex.quote(str(dry_wav))} "
                    + f"--source_path {shlex.quote(str(source))} --output_path {shlex.quote(str(sync_mp4))}"
                )
            ],
        },
        {
            "passId": 3,
            "name": "Lossless Lanczos Pass-Through (Real-ESRGAN not used on real faces)",
            "estPeakVramGb": 2.20,
            "vramUnloadOnExit": True,
            "faceEnhanceUsed": False,
            "argvCommands": pass3_argvs,
            "commands": [shlex.join(a) for a in pass3_argvs],
        },
        {
            "passId": 4,
            "name": "CAS Sharpen Last (house picture.sharpen_last_vf) + Single BT.709 Encode Pass (house encode.final)",
            "estPeakVramGb": 0.40,
            "vramUnloadOnExit": True,
            "argvCommands": pass4_argvs,
            "commands": [shlex.join(a) for a in pass4_argvs],
        },
    ]
    peak = max(float(p["estPeakVramGb"]) for p in passes)
    assert peak <= HARD_PEAK_VRAM_CEILING_GB, f"Peak VRAM {peak} exceeds {HARD_PEAK_VRAM_CEILING_GB} GB"

    if not dry_run:
        work_dir.mkdir(parents=True, exist_ok=True)
        for st in passes:
            st_env = {**os.environ, **st.get("env", {})}
            for cmd_argv in st["argvCommands"]:
                subprocess.run(cmd_argv, shell=False, env=st_env, check=True, timeout=1800)

    out_rep: dict[str, Any] = {
        "ok": True,
        "mode": mode,
        "scriptOrAudioInput": script_text_or_wav,
        "voiceRef": str(voice_ref),
        "detector": "mediapipe-face-landmarker",
        "estimatedPeakStageVramGb": peak,
        "hardPeakVramCeilingGb": HARD_PEAK_VRAM_CEILING_GB,
        "passes": passes,
        "pass4NvencProbed": pass4_nvenc_probed,
        "dryRun": dry_run,
    }
    if mode == "musetalk":
        out_rep["ownerQualityStatus"] = "REJECTED_DEFAULT_USE_ANIME_OR_DITTO"
        out_rep["ownerQualityNotice"] = (
            "MuseTalk mouth-repaint on realistic footage was rejected by the owner (2026-12-07); "
            "see skills/avatar-realistic-musetalk-rejected/SKILL.md."
        )
    return 0, out_rep


def compile_cinema_prompt(
    subject: str,
    camera_id: str = "full_frame_cine_digital",
    lens_id: str = "compact_anamorphic",
    focal_mm: int = 35,
    aperture: str = "f/2.0",
    engine: str = "sd-cpp",
    aspect: str = "9:16",
) -> dict[str, Any]:
    if aspect not in ("9:16", "16:9"):
        raise ValueError(f"Unsupported aspect {aspect!r}; expected '9:16' or '16:9'.")
    if focal_mm <= 0:
        raise ValueError(f"focal_mm must be > 0, got {focal_mm}.")
    if camera_id not in CINEMA_CAMERAS:
        raise ValueError(f"Unknown camera_id: {camera_id!r}")
    if lens_id not in CINEMA_LENSES:
        raise ValueError(f"Unknown lens_id: {lens_id!r}")
    cam, lens = CINEMA_CAMERAS[camera_id], CINEMA_LENSES[lens_id]
    w, h = (1080, 1920) if aspect == "9:16" else (1920, 1080)
    wan_size = "480*832" if aspect == "9:16" else "832*480"
    prompt = (
        f"{subject.strip().rstrip('.')}, {cam['prompt_tokens']}, {lens['prompt_tokens']}, "
        f"{focal_mm}mm focal length at {aperture}, cinematic directional lighting, clean composition, text-free, no watermarks"
    )
    neg = "plastic skin, CGI waxiness, watermark, text overlay, third-party tool logo, third-party console logo, deformed hands"
    cli = (
        f"sd-cli --diffusion-model models/flux1-schnell-q4_k.gguf --vae models/ae.safetensors "
        + f"--vae-on-cpu --clip-on-cpu -W {w} -H {h} --steps 4 -p {shlex.quote(prompt)} -n {shlex.quote(neg)} -o broll.png"
        if engine == "sd-cpp"
        else f"python3 generate.py --task t2v-1.3B --size {wan_size} --ckpt_dir ./Wan2.1-T2V-1.3B "
        + f"--offload_model True --t5_cpu --prompt {shlex.quote(prompt)}"
    )
    return {
        "cameraId": camera_id,
        "lensId": lens_id,
        "matrixDimensions": f"{len(CINEMA_CAMERAS)}x{len(CINEMA_LENSES)}",
        "aspect": aspect,
        "compiledPrompt": prompt,
        "negativePrompt": neg,
        "engine": engine,
        "estPeakVramGb": 4.30 if engine == "sd-cpp" else 4.75,
        "localCliCommand": cli,
    }


def emit_active_pill_captions(
    words: Sequence[dict[str, Any]],
    fps: int = 30,
    words_per_pill: int = 3,
    highlight_hex: str = "#FFD54F",
) -> dict[str, Any]:
    if not HEX_COLOR_RE.match(highlight_hex):
        raise ValueError(f"Invalid highlight_hex: {highlight_hex!r}")
    if words_per_pill < 1 or words_per_pill > 6:
        raise ValueError("words_per_pill must be between 1 and 6")
    if fps <= 0:
        raise ValueError(f"fps must be > 0, got {fps}")

    norm_words: list[dict[str, Any]] = []
    prev_start = -1.0
    for idx_w, raw_w in enumerate(words):
        txt = str(raw_w.get("word", "")).strip()
        if not txt:
            raise ValueError(f"Word at index {idx_w} is empty.")
        st_s = float(raw_w["start"])
        en_s = float(raw_w["end"])
        if not (math.isfinite(st_s) and math.isfinite(en_s)) or st_s < 0.0 or en_s < st_s:
            raise ValueError(f"Invalid timing on word {txt!r}: start={st_s}, end={en_s}")
        if st_s < prev_start - 1e-6:
            raise ValueError(f"Non-monotonic word start at {txt!r}: {st_s} < {prev_start}")
        prev_start = st_s
        norm_words.append({"word": txt, "start": st_s, "end": en_s})

    norm_hex = highlight_hex if highlight_hex.startswith("#") else f"#{highlight_hex}"
    pills: list[dict[str, Any]] = []
    vtt_lines = ["WEBVTT", ""]

    def _fmt_vtt_ts(sec: float) -> str:
        ms_total = max(0, int(round(sec * 1000)))
        hh = ms_total // 3_600_000
        mm = (ms_total % 3_600_000) // 60_000
        ss = (ms_total % 60_000) // 1000
        ms = ms_total % 1000
        return f"{hh:02d}:{mm:02d}:{ss:02d}.{ms:03d}"

    for idx in range(0, len(norm_words), words_per_pill):
        chunk = list(norm_words[idx : idx + words_per_pill])
        if not chunk:
            continue
        start_sec = chunk[0]["start"]
        end_sec = chunk[-1]["end"]
        joined = " ".join(w["word"] for w in chunk)
        direction = "rtl" if RTL_UNICODE_RE.search(joined) else "ltr"
        pill_idx = len(pills)
        s_frame = int(round(start_sec * fps))
        if pills and s_frame < pills[-1]["endFrame"]:
            pills[-1]["endFrame"] = s_frame
        e_frame = max(s_frame + 1, int(round(end_sec * fps)))
        pills.append({
            "pillIndex": pill_idx,
            "startSec": round(start_sec, 3),
            "endSec": round(end_sec, 3),
            "startFrame": s_frame,
            "endFrame": e_frame,
            "direction": direction,
            "highlightHex": norm_hex,
            "words": [
                {"word": w["word"], "start": round(w["start"], 3), "end": round(w["end"], 3)}
                for w in chunk
            ],
        })
        vtt_lines.append(f"{_fmt_vtt_ts(start_sec)} --> {_fmt_vtt_ts(end_sec)}")
        vtt_lines.append(joined)
        vtt_lines.append("")

    return {
        "fps": fps,
        "wordsPerPill": words_per_pill,
        "highlightHex": norm_hex,
        "pillCount": len(pills),
        "pills": pills,
        "webvtt": "\n".join(vtt_lines),
    }


def main(argv: Sequence[str] | None = None) -> int:
    raw = list(sys.argv[1:] if argv is None else argv)
    if any(a.startswith("--allow-noncommercial") for a in raw):
        return 2
    parser = argparse.ArgumentParser(description="workstation 6 GB VRAM Commercial-Safe Digital Twin & Cinema Runner.")
    parser.add_argument("--version", action="version", version=f"%(prog)s {_pkg_version()}")
    sub = parser.add_subparsers(dest="cmd", required=True)

    pa = sub.add_parser("audit-licenses")
    pa.add_argument("models", nargs="*")

    pb = sub.add_parser("bake-plates")
    pb.add_argument("--raw-dir", type=Path, required=True)
    pb.add_argument("--out-dir", type=Path, required=True)
    pb.add_argument("--aspect", choices=["9:16", "16:9"], default="9:16")
    pb.add_argument("--accent", default="#0060A8")
    pb.add_argument("--plates", nargs="*")
    pb.add_argument("--dry-run", action="store_true")
    pb.add_argument(
        "--include-musetalk-latents",
        action="store_true",
        help="Opt-in MuseTalk latent prep (off by default per skills/avatar-realistic-musetalk-rejected); needs --owner-override.",
    )
    pb.add_argument("--owner-override", action="store_true", help="Required for --include-musetalk-latents (not live; owner yes only).")

    pr = sub.add_parser("run-twin")
    pr.add_argument("--mode", choices=["musetalk", "ditto"], required=True)
    pr.add_argument("--source", type=Path, required=True)
    pr.add_argument("--script-text", required=True)
    pr.add_argument("--voice-ref", type=Path, required=True)
    pr.add_argument("--out", type=Path, required=True)
    pr.add_argument("--tts", choices=["chatterbox-nano", "chatterbox-turbo", "qwen3-tts", "precomputed-wav"], default="chatterbox-nano")
    pr.add_argument("--detector", default="mediapipe")
    pr.add_argument("--owner-override", action="store_true", help="Required for --mode musetalk or --tts chatterbox-turbo (not live; owner yes only).")
    pr.add_argument("--allow-cpu-fallback", action="store_true", help="Allow CPU libx264 fallback for pass 4 when NVENC is unavailable.")
    pr.add_argument("--dry-run", action="store_true")

    pc = sub.add_parser("compile-cinema-prompt")
    pc.add_argument("--subject", required=True)
    pc.add_argument("--camera", choices=sorted(CINEMA_CAMERAS), default="full_frame_cine_digital")
    pc.add_argument("--lens", choices=sorted(CINEMA_LENSES), default="compact_anamorphic")
    pc.add_argument("--focal-mm", type=int, default=35)
    pc.add_argument("--aperture", default="f/2.0")
    pc.add_argument("--engine", choices=["sd-cpp", "wan2.1-1.3b"], default="sd-cpp")
    pc.add_argument("--aspect", choices=["9:16", "16:9"], default="9:16")

    pp = sub.add_parser("emit-active-pill-captions")
    pp.add_argument("--words-json", required=True, help="JSON array of {word, start, end} objects or path to JSON file.")
    pp.add_argument("--fps", type=int, default=30)
    pp.add_argument("--words-per-pill", type=int, default=3)
    pp.add_argument("--highlight-hex", default="#FFD54F")
    pp.add_argument("-o", "--out", type=Path)

    args = parser.parse_args(raw)
    try:
        if args.cmd == "audit-licenses":
            code, rep = audit_model_list(args.models)
            print(json.dumps(rep, indent=2, ensure_ascii=False))
            return code
        if args.cmd == "bake-plates":
            code, rep = build_bake_plates_plan(
                args.raw_dir,
                args.out_dir,
                args.aspect,
                args.accent,
                args.plates,
                dry_run=args.dry_run,
                include_musetalk_latents=args.include_musetalk_latents,
                owner_override=args.owner_override,
            )
            print(json.dumps(rep, indent=2, ensure_ascii=False))
            return code
        if args.cmd == "run-twin":
            code, rep = build_run_twin_plan(
                args.mode,
                args.source,
                args.script_text,
                args.voice_ref,
                args.out,
                args.tts,
                args.detector,
                args.dry_run,
                owner_override=args.owner_override,
                allow_cpu_fallback=args.allow_cpu_fallback,
            )
            print(json.dumps(rep, indent=2, ensure_ascii=False))
            return code
        if args.cmd == "compile-cinema-prompt":
            print(json.dumps(compile_cinema_prompt(args.subject, args.camera, args.lens, args.focal_mm, args.aperture, args.engine, args.aspect), indent=2, ensure_ascii=False))
            return 0
        if args.cmd == "emit-active-pill-captions":
            raw_words = args.words_json
            candidate = Path(raw_words)
            words_data = json.loads(candidate.read_text(encoding="utf-8")) if candidate.is_file() else json.loads(raw_words)
            rep = emit_active_pill_captions(words_data, args.fps, args.words_per_pill, args.highlight_hex)
            text = json.dumps(rep, indent=2, ensure_ascii=False)
            if args.out:
                args.out.parent.mkdir(parents=True, exist_ok=True)
                args.out.write_text(text + "\n", encoding="utf-8")
            print(text)
            return 0
    except (ValueError, RuntimeError, FileNotFoundError, KeyError, TypeError, json.JSONDecodeError) as exc:
        print(json.dumps({"ok": False, "error": str(exc), "errorType": type(exc).__name__}), file=sys.stderr)
        return 2
    return 1


if __name__ == "__main__":
    sys.exit(main())
