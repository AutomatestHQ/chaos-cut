# 6 GB VRAM Digital Twin Lip-Sync, MediaPipe Swap, Cinema Optics & Production Presets

> **REVAMP 2026-12-11 (Level 3, history):** where this page differs from `shared/house-standards.json` or `references/house/revamp-quality-findings.md`, the house file wins: temporal denoise before sharpening, CAS 0.15 last, no LUT darkening the face, no added grain, Lanczos (not Real-ESRGAN) on real faces, DeepFilterNet3 `deep-filter --pf -a 24` (house key denoise.deepfilternet_cmd), final x264 slow/film/CRF 18 (house key encode.final.crf).

## 1. Production Profiles

| Profile ID | Aspect / FPS | Target Use Case | Audio & Caption Standard |
| :--- | :--- | :--- | :--- |
| `course-lecture-16x9` | `1920x1080`, `30 fps` | Udemy / YouTube technical courses (native or AI-dubbed lip-sync PiP / intro) | `-16.0` to -14 LUFS` (house key loudness.integrated_lufs), `TP <= -1.5 dBTP (house key loudness.true_peak_max_dbtp), clean `.srt`/`.vtt` + optional PiP presenter |
| `presenter-reel-9x16` | `1080x1920`, `30 fps` | Tech / business Reels, TikToks & Shorts with Digital Twin presenter + Cinema B-roll | -14 LUFS (house key loudness.integrated_lufs), `LRA 3.0-4.5 LU`, `ActivePillCaption.tsx` frosted `#FFD54F` active-word pill |
| `retro-short-9x16` | `1080x1920`, `30 fps` | Stylized 8-bit/16-bit studio Shorts (pair with `retro-shorts` for retro channel rules) | `-13.9 LUFS`, -25 LUFS (house key bgm.under_voice_lufs) `2.4 kHz`-notched BGM bus, stepped pixel captions |

## 2. Four-Pass `<= 4.8 GB` Digital Twin & Lip-Sync Pipeline (`rog_digital_twin_runner.py`)

1. **Pre-Bake Studio Base Plates Once (`bake-plates`):** Record 8 to 12 clean `10-15s` loops (`neutral-front`, `explain-left`, `emphasis-nod`, `listening-loop`, `closing-cta`), run the ffmpeg presenter chain once (no relight rig); no MuseTalk latents (MuseTalk off until owner decides).
2. **Pass 1 - Voice & Dry Visemes (`0-3.5 GB` VRAM):** `Chatterbox Nano` (CPU `0 GB`; Turbo rejected by ear 2026-12-11) or `Qwen3-TTS` (`Apache-2.0`) -> process exit -> DeepFilterNet3 `deep-filter --pf -a 24` (house key denoise.deepfilternet_cmd) into a new file outputs dry `16 kHz` mono viseme WAV + `85/15` `48 kHz` broadcast stem.
3. **Pass 2 - Motion (not lip-sync):** no neural mouth repaint is a deliverable. Owner rule (2026-12-11): anime/cartoon avatars get real 60 fps animated frames, twins get no "dumb looking lipsync"; MuseTalk off until owner decides, and Ditto/LivePortrait mouth-repaint was rejected by the owner. Head and body motion only, from the approved avatar cards. Ditto/LivePortrait: not for anime characters (owner 2026-12-12).
4. **Pass 3 & 4 - Lanczos Upscale & Polish (`0.00 GB` -> `0.40 GB` VRAM):** Identity-locked `Lanczos` (`cards/aspects/upscaling-resize.md`, never `Real-ESRGAN` on real faces: SSIM 0.935 vs Lanczos 0.966) + `libplacebo` cas=strength=0.15 (house key picture.sharpen_last_vf) last, after `fftdnoiz` (REVAMP) (no added grain: REVAMP decision). **(REVAMP: use Lanczos + `character_video_denoise.py` coherent pore-coring on real faces.)**

## 3. Cinema Studio 6x6 Camera & Lens Compiler (`compile-cinema-prompt`)

- **Cameras:** `full_frame_cine_digital`, `grand_format_70mm_film`, `studio_digital_s35`, `classic_16mm_film`, `modular_8k_digital`, `large_format_vista`.
- **Lenses:** `compact_anamorphic`, `70s_cinema_prime`, `extreme_macro`, `creative_tilt`, `cooke_warm_prime`, `clinical_aspherical`.
- **6 GB Local Engines:** `sd-cli` (`stable-diffusion.cpp` GGUF with `--vae-on-cpu --clip-on-cpu`) and `Wan 2.1 1.3B` (`--offload_model True --t5_cpu`).

## 4. Remotion Frosted Active-Pill Subtitle Template (`ActivePillCaption.tsx`)

Mount directly in Remotion compositions fed by `rog_digital_twin_runner.py emit-active-pill-captions`:

```tsx
import React from "react";
import { spring, useCurrentFrame, useVideoConfig } from "remotion";

export interface PillWord { word: string; start: number; end: number; }
export interface ActivePillChunk {
  pillIndex: number; startSec: number; endSec: number;
  startFrame: number; endFrame: number; direction?: "ltr" | "rtl"; words: PillWord[];
}

const RTL_RE = /[\u0591-\u07FF\u08A0-\u08FF\uFB1D-\uFDFD\uFE70-\uFEFC]/;

export const ActivePillCaption: React.FC<{
  pills: ActivePillChunk[]; highlightHex?: string; pillBackground?: string;
  direction?: "ltr" | "rtl"; bottomOffsetPx?: number; fontSizePx?: number;
}> = ({
  pills, highlightHex = "#FFD54F", pillBackground = "rgba(16, 20, 28, 0.84)",
  direction, bottomOffsetPx = 425, fontSizePx = 62,
}) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const sec = frame / fps;
  const pill = pills.find((p) => frame >= p.startFrame && frame < p.endFrame);
  if (!pill) return null;
  const dir = pill.direction ?? direction ?? (RTL_RE.test(pill.words.map((w) => w.word).join(" ")) ? "rtl" : "ltr");
  const pop = spring({ frame: frame - pill.startFrame, fps, config: { damping: 16, stiffness: 220, mass: 0.7 } });
  const activeIdx = pill.words.findIndex((w) => sec >= w.start && sec <= w.end);

  return (
    <div style={{ position: "absolute", left: 80, right: 80, bottom: bottomOffsetPx, display: "flex", justifyContent: "center", pointerEvents: "none" }}>
      <div dir={dir} style={{
        display: "inline-flex", flexWrap: "wrap", gap: 14, padding: "16px 32px", borderRadius: 24,
        backgroundColor: pillBackground, backdropFilter: "blur(12px)", border: "3px solid rgba(255,255,255,0.14)",
        unicodeBidi: "plaintext", transform: `translateY(${(1 - pop) * 10}px) scale(${0.96 + 0.04 * pop})`,
      }}>
        {pill.words.map((w, i) => {
          const on = i === activeIdx;
          return (
            <span key={i} style={{
              fontFamily: dir === "rtl" ? "'Handjet', sans-serif" : "'Inter', sans-serif",
              fontSize: fontSizePx, fontWeight: 800, padding: on ? "2px 12px" : "2px 4px", borderRadius: 12,
              color: on ? "#10141C" : "#FFFFFF", backgroundColor: on ? highlightHex : "transparent",
              transform: `scale(${on ? 1.08 : 1})`,
            }}>{w.word}</span>
          );
        })}
      </div>
    </div>
  );
};
```
