# retro REVAMP: presenter image-quality findings (Shorts Director, 2026-12-11, Africa/Cairo)

> Level 3 evidence for the REVAMP EPIC decisions. Copied from the research run (retro-studio/research/revamp, 2026-12-11). Paths like `exp/`, `metrics/`, `gpu/` refer to that research folder, not this repo. House numbers derived from it live in `shared/house-standards.json`.


Scope: the newest done Short, **Control v2 (native + artcraft)** from Drive folder "(Done) Control", against its raw phone source `controlbui_021347_2.mp4`.
Reproduction clip: raw 6-14 s, CFR 30, 1080x1920, lossless FFV1 (`clips/src8.mkv`). Metrics tool: `tools/vqmetrics.py`; variant runner: `tools/runvar.sh`.
Metric legend (luma 8-bit units, ROI face 380x480, shirt 360x200, static wall 240x480):
`sig` = Immerkaer noise sigma; `spk` = % pixels deviating >10 from 5x5 median (speckle / impulse noise, the "dirty skin" look);
`thp` = temporal change of the high-pass residual (grain boil / flicker of fine detail); `flk` = std of ROI mean-luma change (brightness flicker); `shp` = mean |Laplacian| (detail).

## 1. Root causes (with evidence)

The source is a soft, phone-processed low-light selfie (face mean luma 71/255; phone already did spatial NR, so it is smeared but clean: speckle 1.06 %).
The repo chain ADDS the noise. Stage-by-stage reproduction of `shared/scripts/enhance_and_matte_presenter.py::restore_hd_grade`:

| Stage (cumulative) | face sig | face spk % | face thp | wall thp | face Y |
|---|---|---|---|---|---|
| source | 0.68 | 1.06 | 2.23 | 0.28 | 71 |
| + hqdn3d 0.9:1.6:1.8:2.2 | 0.70 | 1.07 | 2.20 | 0.26 | 71 |
| + omg_studio_hd_haldclut | 0.78 | 1.08 | 2.32 | 0.33 | **59** |
| + cas 0.40 | **1.43** | **1.96** | 2.97 | 0.49 | 58 |
| + deband + noise alls=2 allf=t (full repo chain) | **1.86** | 2.01 | **3.22** | **1.15** | 58 |
| shipped v2 native, face, 3.5-7.5 s | 0.79* | 1.43 | 2.56 | - | 68 |
(*after ~1.25x presenter scale-up, which enlarges noise grain and lowers the sigma estimate; speckle is the comparable number.)

1. **CAS 0.40 sharpening on an un-denoised low-light source** is the single biggest stage: face noise x1.8, speckle x1.8 (`metrics/A2_hq_lut.json` -> `A3_hq_lut_cas.json`). The "hqdn3d" before it is too weak to matter (sig 0.68 -> 0.70). Sharpening before real denoising = sharpening the noise.
2. **`noise=alls=2:allf=t` temporal grain + "1.5% post-composite sensor grain"** literally injects per-frame random noise: static-wall temporal boil x2.3 (0.49 -> 1.15), face boil +8 %. This is the "flicker in some areas" (flat areas and the dark shirt boil frame to frame).
3. **HaldCLUT crushes the face**: face luma 71 -> 59, shirt 35 -> 23. A darker face under a contrasty LUT pushes skin into the shadow toe where the phone's 8-bit noise lives; the later "3.8 IRE shadow-toe" and delighting steps then lift it back = banding + mottling.
4. **Real-ESRGAN "38 % pore residual" (restore_and_relight_presenter.py stage 3) is hallucinated texture**, not recovery. GPU test (below): ESRGAN x4v3 SSIM 0.935 vs Lanczos 0.966 on the same 2x face task, and the crop is visibly painterly (`gpu/out/esrgan_vs_lanczos_face.png`, right panel). The dark speckles on beard/cheeks in the shipped frame (`diag/native_t4_face.png` vs `diag/raw_t4_face.png`) match this + CAS.
5. **Per-frame matting without temporal smoothing**: BiRefNet edge shimmer 6.8 (alpha units /255 on static edge pixels), ViTMatte 4.2. The repo text claims "0.82/0.18 optical-flow EMA" but no script in `shared/scripts` implements it.
6. **Generation loss**: raw H.264 -> CRF16 graded MP4 -> ProRes4444 -> Remotion CRF19 -> conform encode = 3-4 lossy generations plus a 1.25x upscale. Simulated repo path PSNR-Y 30.5 dB vs 31.4 dB for one-generation winner at similar size (`exp/A4_g3_conform.mp4` vs `exp/C2_g1_final.mp4`).
7. **Source is VFR** (`avg_frame_rate 47700000/1589851` = 30.003, rotation 90 side data). Must be conformed to CFR 30 once at ingest (`fps=30`) or audio drifts/duplicate frames stutter.
8. Low-light phone capture (slow shutter: motion-blurred hands, `diag/raw_t4.png`). No filter fixes this; fix at capture (see checklist).
9. Pipeline bloat: ~45 min per 38 s Short (`inputs/control/ab_metrics_v2_comparison.json`: decontam+ProRes 1061 s, BiRefNet 452 s, ViTMatte 407 s, Remotion 503 s). The skills describe 12-stage "Formula v8.1" chains (OIDN, IC-Light, Fresnel rim, Rembrandt key) that are mostly prose; several stages hurt measurable quality.

## 2. Experiment table (box CPU = 8 vCPU; 8 s clip, 240 frames, 1080x1920)

| Variant | Settings | face sig | face spk | face thp | wall thp | shirt spk | face shp | face Y | CPU time | Verdict |
|---|---|---|---|---|---|---|---|---|---|---|
| src8 | raw, CFR | 0.68 | 1.06 | 2.23 | 0.28 | 0.79 | 3.93 | 71 | - | reference |
| A4 repo chain | hqdn3d+LUT+cas0.40+deband+noise t | 1.86 | 2.01 | 3.22 | 1.15 | 0.46 | 7.87 | 58 | ~35 s | **reject** |
| B0 grade only | eq gamma1.10 c1.03 s1.06 + colorbalance | 0.78 | 1.29 | 2.42 | 0.32 | 1.19 | 4.38 | 76 | 15 s | baseline grade |
| B1 hqdn3d temporal | hqdn3d=1.2:1.0:6:4.5 + grade | 0.82 | 1.20 | 2.09 | 0.22 | 0.96 | 4.31 | 76 | 19 s | weak |
| B2 nlmeans | s=2 p=7 r=11 + grade | 0.51 | 0.93 | 1.66 | 0.22 | 0.41 | 2.80 | 76 | 101 s | good, slow, spatial only |
| B3 fftdnoiz s4 | sigma=4 prev=1 next=1 + grade | 0.41 | 0.31 | 1.46 | 0.23 | 0.01 | 2.41 | 76 | 35 s | cleanest, slightly soft |
| B4 atadenoise | 0a/b .02/.04 s=9 | 0.97 | 1.31 | 2.42 | 0.25 | 1.24 | 4.86 | 76 | 17 s | reject |
| B5 hqdn3d+unsharp | unsharp 5:5:0.30 | 1.12 | 1.94 | 2.53 | 0.28 | 1.67 | 5.66 | 76 | 11 s | reject (sharpens noise) |
| C1 fftdnoiz s3 | sigma=3 prev=1 next=1 + grade | 0.43 | 0.36 | 1.55 | 0.24 | 0.03 | 2.55 | 76 | 45 s | good |
| **C2 WINNER** | fftdnoiz s3 p1 n1 -> grade -> **cas 0.15 last** | 0.79 | **0.48** | **1.88** | 0.38 | **0.05** | **3.98** | 76 | 51 s | **detail = source, speckle -76 % vs repo, boil -42 %** |
| C3 | fftdnoiz s4 -> grade -> cas 0.20 -> deband 0.01 | 0.78 | 0.42 | 1.79 | 0.41 | 0.03 | 3.86 | 76 | 56 s | equal alt |

Encode stage (after the composite 1.25x Lanczos scale): repo 3-gen path PSNR-Y 30.53 dB, 17.9 MB / 8 s; winner one-gen `libx264 -crf 18 -preset slow -tune film aq-mode=3:aq-strength=0.8 deblock=-1,-1` 31.36 dB, 16.1 MB. Final face speckle 0.78 % (repo) vs 0.18 % (winner).

GPU experiments on the GPU workstation (RTX 3060 6 GB; llama-coder was already inactive and left OFF per the owner 21:35; thermal log `gpu/logs/thermal.log`):

| GPU job | Result | Peak VRAM (torch) / card | Runtime | Temps |
|---|---|---|---|---|
| Real-ESRGAN realesr-general-x4v3 fp16 vs Lanczos, face 2x down/up, 10 frames | SSIM **0.935 ESRGAN vs 0.966 Lanczos**; ESRGAN painterly | <0.3 GB | 1.6 s | GPU 37 C |
| BiRefNet (ZhengPeng7, MIT) fp16 1024^2, 150 frames | edge shimmer **6.82** | 1.65 GB / 2.76 GB card | 51.9 s (2.9 fps) | GPU 56 C |
| ViTMatte-small (Apache-2.0) fp16 at 540x960, 10 px trimap | shimmer **4.20** | 0.40 GB | 16.3 s (9.2 fps) | GPU 55 C |
| + motion-gated EMA k=0.6 (CPU post) | 3.52 | - | - | - |
| + 3-frame temporal median | 2.54 | - | - | - |
| **+ motion-gated EMA k=0.75 (winner)** | **2.45 (-64 % vs BiRefNet, -42 % vs ViTMatte)** | - | - | CPU peaked 89.4 C during numpy post (keep nice + 7 threads) |
Shimmer = mean |alpha_t - alpha_t-1| x255 on edge-band pixels whose image luma did not move (9x9 mean |dI| < 6), i.e. alpha change with no image change. Caveat: EMA is evaluated on the pixels it gates; the tmedian3 result (ungated) confirms the direction. Sheets: `gpu/out/alpha_edge_birefnet_vitmatte_ema.png`, `gpu/out/alpha_tstd_vit.png` vs `alpha_tstd_ema.png`.
Note: BiRefNet+ViTMatte here = 68 s for 150 frames (~0.45 s/frame) vs 858 s in the Control v2 log for ~1150 frames (~0.75 s/frame): half-res ViTMatte + fp16 is ~1.7x faster with no visible loss.

## 3. Recommended pipeline order (exact settings)

1. **Ingest / conform once**: `ffmpeg -i raw.mp4 -vf "fps=30,setsar=1" -c:v ffv1 -pix_fmt yuv420p -color_primaries bt709 -color_trc bt709 -colorspace bt709 a_roll_cfr.mkv` (autorotate is on by default; check `color_transfer`: if `arib-std-b67`/`smpte2084` (HLG/PQ phone HDR) tonemap first with `zscale=t=linear:npl=203,tonemap=hable:desat=0,zscale=p=bt709:t=bt709:m=bt709:r=tv,format=yuv420p`).
2. **Temporal denoise FIRST, on the full frame** (before matting, before any sharpening): `fftdnoiz=sigma=3:prev=1:next=1` (sigma 4 for darker takes; measure `face spk` and keep it < 0.6 %).
3. **Grade (gentle, face-first)**: `eq=gamma=1.10:contrast=1.03:saturation=1.06,colorbalance=rs=0.02:bs=-0.02` - target face mean Y 75-95 (8-bit), never darken the face. Drop `omg_studio_hd_haldclut.png` for presenter plates (keep LUTs for B-roll/backgrounds only, and only after a face-luma check).
4. **Matte on the denoised plate**: BiRefNet fp16 1024^2 coarse -> ViTMatte-small fp16 at half-res with 10 px trimap -> bilinear upsample -> **motion-gated EMA** (`w = 0.75 where box9(|I_t - I_t-1|) < 6 else 0; a_t = w*a_t-1 + (1-w)*a_raw_t`) -> 1 px feather (Gaussian sigma 0.6). Keep foreground decontam as is (edge-band only).
5. **Composite**: light wrap 2-3 px at 0.10-0.15 from the background blur; match background grain to the plate (none added to the plate).
6. **Sharpen LAST, once**: `cas=strength=0.15` on the presenter plate (never > 0.20; no unsharp). No Real-ESRGAN, no GFPGAN/CodeFormer on the presenter.
7. **Scale**: Lanczos only; max presenter scale 1.15x from a 1080-wide plate (beyond that, frame wider instead).
8. **Grain**: none by default. If banding shows in dark gradients, use `deband=1thr=0.01:2thr=0.01:3thr=0.01:blur=0` or static-pattern grain `noise=alls=1:allf=u` (never `allf=t`).
9. **One lossy generation**: intermediates lossless (FFV1 / PNG / ProRes 4444 for alpha only), Remotion render with `--codec=h264 --crf=16` or ProRes, final encode once: `-c:v libx264 -preset slow -tune film -crf 18 -x264-params aq-mode=3:aq-strength=0.8:deblock=-1,-1 -profile:v high -pix_fmt yuv420p -g 15 -bf 2 -flags +cgop -color_primaries bt709 -color_trc bt709 -colorspace bt709 -movflags +faststart` (~16 Mbps for 1080x1920 30p; YouTube's 1080p SDR recommendation is 8 Mbps, VBR, closed GOP of half the frame rate, 2 B-frames [1]). Do not re-encode the Remotion output a second time.
10. Audio unchanged: -14 LUFS, TP <= -1.5 dBTP, limiter -2.0.

## 4. Pro-practices checklist

- **Colour**: tag and verify BT.709 4-tuple at every stage [1]; detect phone HDR (HLG/PQ) and tonemap once; white-balance on skin first (neutralise the 3000 K bulb by -0.02 blue/+0.02 red, not a LUT); skin line on the vectorscope; looks/LUTs on backgrounds and B-roll, not the face.
- **Lighting/shading at capture** (biggest win per minute): key light 45 deg off-axis at eye level (a cheap LED panel or a window), the presenter 1-1.5 m from the wall, phone locked to 30 fps / 1/60 s shutter / ISO <= 400 (Blackmagic Camera or the phone's Pro mode), exposure locked on the face. Relight in post only as low-frequency gain (<= 6 %); no fake Fresnel rims on a noisy plate.
- **Denoise**: temporal first, before matting and sharpening; fftdnoiz s3-4 (CPU) as default; nlmeans s2 only for spatial cleanup; check waxy skin, trails behind hands, banding in gradients [2][3]. Full-reference metrics penalise good denoising, so also judge by eye [3].
- **Matte**: denoised input; BiRefNet + ViTMatte; temporal stabilisation mandatory (gated EMA 0.75 or 3-frame median); gate = edge shimmer <= 3.0 on static edges.
- **Upscale**: never AI-upscale or face-restore the presenter; GAN restorers invent texture and can drift identity [4][5]; Lanczos only, max 1.15x.
- **Sharpen/grain**: sharpen once, last, CAS <= 0.20; no temporal grain; static grain or deband only for banding.
- **Encode**: one lossy generation; x264 slow, CRF 18, tune film, aq-mode 3; closed GOP 15; faststart.
- **Framing**: eyes on the upper-third line (y ~ 640 of 1920), headroom 130 px under the 180 px top safe zone, face never under captions; safe zones top 180 / bottom 420 / right 144.
- **Editing/montage**: a visual change every 2-3 s (cut, punch-in, text beat, cutaway) placed on topic shifts, not on a timer; leave the payoff clean; cut on word boundaries; J/L cuts into B-roll [6][7].
- **Motion graphics**: spring-eased punch-ins (1.00 -> 1.08 over 6 frames, Remotion `spring({damping: 200})`), kinetic word pops on stressed words, 8-bit pixel-dissolve or scanline wipe on topic shifts, parallax on the background plate (bg 0.6x of fg motion). One effect per beat, never on the face.
- **Sound design**: whoosh on every punch-in, 8-bit blip on text beats, low hit on reveals, all ducked under voice; self-synthesised (retro-sfx-synth).
- **Retention**: frame 1 = moving image + one big text line (the owner's 3 s cold open stays, but it must move and promise the payoff); first cut by ~1.5 s inside the cold open; loopable ending (last frame echoes the first) after the outro rule (outro after the voice ends) [6][8].

## 5. GPU experiments still worth running (workstation approved by the owner 21:35)
- BasicVSR++ / RVRT / VRT / Shift-Net temporal AI denoise (mmagic needs torchvision + mmcv; not installed in this session): expected -30-50 % more noise than fftdnoiz at equal detail; ~3-6 GB VRAM at 540x960 tiles; risk: identity-safe but slow (~1-2 fps).
- Full 38 s Control re-render with the winner chain to measure total wall time (expected ~15 min vs 45 min).
- faster-whisper large-v3 int8_float16 on CUDA for Arabic word timings (2.3 GB VRAM): expected 4-6x faster than CPU medium; not run this session (no time); model `Systran/faster-whisper-medium` is already cached on the GPU workstation.

## 6. Concrete skill changes for the upstream repository
- **presenter-matting**: replace the "Formula v8.1" prose with the 4-step order in section 3 (denoise -> BiRefNet -> ViTMatte half-res fp16 -> motion-gated EMA 0.75 -> 1 px feather); add `alpha_temporal_ema.py` (code in `/workspace/retro-studio/research/revamp/gpu/shimmer.py::ema_gated`) and a shimmer gate <= 3.0.
- **ai-video-restore-relight**: delete stage 3 (Real-ESRGAN pore residual), Fresnel rim, Rembrandt synthetic key and the CAS 0.40; keep only low-frequency delight (<= 6 %). Rename the skill "presenter-plate-cleanup".
- **shared/scripts/enhance_and_matte_presenter.py::restore_hd_grade**: new filter graph `fps=30,fftdnoiz=sigma=3:prev=1:next=1,eq=gamma=1.10:contrast=1.03:saturation=1.06,colorbalance=rs=0.02:bs=-0.02` (no LUT, no CAS, no noise); output FFV1 not CRF16 H.264.
- **video-qa-gate**: add `tools/vqmetrics.py` as a gate: face speckle <= 0.6 %, static-region thp <= 0.5, face mean Y 75-95, alpha shimmer <= 3.0; plus VFR, HDR-transfer and generation-count checks.
- **shorts-producer / retro-shorts / artcraft-suite / presenter-matting / ai-video-restore-relight**: the same "10-stage voice" and "Calibrated Visual Parity" paragraphs are pasted in all five; move to one reference and link it. Remove "1.5 % shared post-composite sensor grain" and "noise=alls=2:allf=t" everywhere.
- **remotion-vertical-short**: render once at CRF 16 (or ProRes) and make the final encode the ONLY lossy x264 pass with the settings in section 3 step 9.
- **New skill `capture-brief-phone-presenter`**: the lighting/phone-settings checklist above, sent to the presenter before each shoot.
- **voice-cleanup-loudness / podcast_voice_isolator.py**: DFN3 `--pf -a 24` (not uncapped/42); drop NARA-WPE (no measurable dereverb on phone audio) and afftdn; keep HPF 80 Hz, 200-400 Hz cut, 3:1 comp, 3-5 kHz presence, 5-8 kHz de-ess; room tone under J/L cuts.
  - Superseded 2026-12-12 (Course Producer re-review P2): the podcast chain (podcast_voice_isolator.py) runs DeepFilterNet3 at 42 dB (house key denoise.podcast_atten_lim_db), not 24; 24 dB is the Shorts/presenter chain only.
- **Every skill and script that mentions grain** (`noise=alls=2:allf=t`, "1.5 % sensor grain"): delete; add "no grain on presenter plates; deband backgrounds only after the YT-sim check".
- **remotion-vertical-short / loudness-mastering / video-delivery**: final encode = x264 slow, `-tune film -crf 18`, aq-mode 3, deblock -1,-1, closed GOP 15; reject PR #17's CRF 6 yuv444p -> CRF 13 path; add `tools/enc_test.sh`-style YT-sim (VP9 3 Mbps) to the QA gate.
- **Any ffmpeg `vignette` use**: always `dither=0` (default dither doubled background boil).
- **workstation-gpu-session / gpu-job-on-shared-workstation**: stay on power-saver; balanced hit 94.6 C CPU; profile switches only inside an EXIT trap.
- **New skill `colour-grade-node-order`**: the 8.5 ffmpeg chain, skin hue target ~118-123 deg (atan2 Cr,Cb) checked by `tools/skinhue.py`.
- **New skill `shorts-motion-beats`**: punch-in / kinetic word / pixel-dissolve / SFX hit recipes with timing rules.


## 8. Addendum (22:00-22:30): extra measured experiments requested by the owner

### 8.1 Final encode (decision: CRF 18 `-tune film` single pass; reject PR #17's CRF 6 yuv444p -> CRF 13)
Source = lossless winner presenter plate after the composite scale (`exp/C2_scaled.mkv`, 8 s, 1080x1920). Each upload candidate was then re-encoded the way YouTube serves Shorts (simulated: `libvpx-vp9 -b:v 3M -maxrate 4M -bufsize 6M -deadline good -cpu-used 4`) and scored against the lossless plate. VMAF is not built into either ffmpeg (box or workstation), so SSIM/PSNR are reported. Script: `tools/enc_test.sh`; raw output `enc/results_clean.txt`.

| Upload variant | Upload size (8 s) | Encode time (box CPU, 2 jobs parallel) | SSIM after YT sim | PSNR after YT sim | Verdict |
|---|---|---|---|---|---|
| E1 x264 slow CRF 19 | 14.2 MB | 39.9 s | 0.97474 | 43.76 dB | ok, smallest |
| E2 PR #17: CRF 6 yuv444p intermediate -> CRF 13 | 32.8 MB (2.3x) | 70.9 s (1.8x) | 0.97527 | 43.92 dB | +0.0005 SSIM / +0.16 dB for 2.3x size and 2 encodes: **reject** |
| E3 CRF 17 tune film aq3 deblock -1 | 20.1 MB | 42.4 s | 0.97498 | 43.83 dB | fine |
| **E4 CRF 18 tune film aq3 deblock -1** | **17.5 MB** | 41.0 s | **0.97490** | **43.81 dB** | **winner: within 0.0004 SSIM of PR #17 at half the size** |
Conclusion: after YouTube's own re-encode, every sane upload setting lands within 0.0005 SSIM. The upload CRF is not where quality is won; the plate (denoise, no added grain, one generation) is. Keep one lossless intermediate (FFV1 or ProRes 4444 for alpha), never an x264 yuv444p CRF 6 intermediate (it is still lossy and doubles encode time). Note: upload-side SSIM vs reference was not comparable (MP4 edit-list frame offset in ffmpeg's comparison), so only after-YT numbers are used.

### 8.2 Grain (decision: NO added grain; delete the "1.5 % sensor grain" rule)
| Variant (CRF 17 film) | Upload size | SSIM after YT | PSNR after YT | face boil after YT (thp) | wall boil after YT |
|---|---|---|---|---|---|
| no grain (E3) | 20.1 MB | 0.97498 | 43.83 dB | 1.172 | 0.373 |
| temporal grain `noise=alls=4:allf=t` (~1.5 %) | **75.2 MB (3.7x)** | 0.97406 | 43.64 dB | 1.253 (+7 %) | 0.391 |
| static grain `noise=alls=4:allf=u` | 26.0 MB | 0.97457 | 43.42 dB | 1.205 | 0.360 |
Temporal grain costs 3.7x upload bitrate, YouTube's VP9 strips most of it, and what survives reads as extra boil (+7 % on the face). Banding is better fixed with `deband` (or a 10-bit pipeline up to the final encode) than with grain. Rule: no grain on presenter plates; if a flat dark gradient bands after the YT sim, add `deband=1thr=0.01:2thr=0.01:3thr=0.01:blur=0` on that background only.

### 8.3 workstation power profile (decision: keep the original power-saver for GPU jobs; do NOT auto-switch to balanced)
Same job (BiRefNet + ViTMatte, 90 frames), `power_test.sh` switches with `powerprofilesctl` and restores the original in an EXIT trap (verified: restored to power-saver; asusctl is not installed).
| Profile | Total | BiRefNet | ViTMatte | GPU peak | GPU power max | **CPU peak** | Throttle reasons seen |
|---|---|---|---|---|---|---|---|
| power-saver (current default) | 71.2 s | 33.1 s | 18.0 s | 57 C | 59.4 W | **87.8 C** | none / SW power cap (0x4) |
| balanced | 57.1 s (-20 %) | 31.4 s | 13.3 s | 58 C | 60.2 W | **94.6 C** | same |
The GPU is not the bottleneck (same 1800 MHz SM clock and ~60 W in both); balanced only speeds up the CPU side (ffmpeg decode, numpy, trimaps) and takes the CPU to 94.6 C, 1 C under the 95-96 C reboot point. Caveat: a 12 s DeepFilterNet CPU run may have overlapped the start of the balanced run. Rule: GPU sessions run under power-saver, `nice -n 10`, CPU threads capped at 7, thermal guard pauses at 90 C; never switch to balanced/performance automatically.

### 8.4 DeepFilterNet3 strength (decision: `deep-filter --pf -a 24`)
the presenter's Control voice, raw 2-22 s, 48 kHz mono, workstation `~/.local/bin/deep-filter` (CPU, ~3 s per 20 s). Metrics `tools/voiceqa.py`, `tools/reverbtail.py`; spectrograms `sheets/voice_dfn_spectrograms.png`. DNSMOS/SRMR not installed, so these are proxies: noise floor = energy of the quietest 15 % of frames; HF ratio = 4-8 kHz vs 0.1-1 kHz energy in speech frames (a drop means dulled consonants); tail = level 20-90 ms after each speech offset relative to the offset (lower = drier = less room echo).
| Variant | Noise floor | SNR proxy | HF 4-8k / LF | Reverb tail | Verdict |
|---|---|---|---|---|---|
| raw (phone already applied its own NR) | -49.2 dB | 27.4 dB | -31.9 dB | -7.6 dB | roomy |
| DFN3 -a 14 | -56.7 | 31.9 | -29.8 | -10.9 | leaves room |
| **DFN3 -a 24** | **-59.4** | **34.1** | **-29.5** | **-12.1** | **winner** |
| DFN3 -a 42 | -60.2 | 34.7 | -29.4 | -12.6 | +0.6 dB only; more risk of pumping on noisier takes |
| DFN3 -a 100 (uncapped, current repo "uncapped 42 dB" wording) | -60.2 | 34.7 | -29.4 | - | identical to 42 here |
| ffmpeg afftdn nr=12 | -46.8 | 24.7 | -33.0 | -7.3 | reject (dulls HF, no dereverb) |
| NARA-WPE taps=10 delay=3 | - | - | - | -7.5 | no measurable dereverb on this phone audio: drop it from the chain |
DFN3 is both the denoiser and the effective de-reverberator here (tail -7.6 -> -12.1 dB); HF ratio rises slightly (no dulling). 24 dB gets 95 % of the 42 dB benefit with a safety margin. Speech level drops ~3.5 dB (room energy removed), which the -14 LUFS master restores.

### 8.5 Colour grading node order (tested in ffmpeg on the same clip)
Order (pro practice: input transform -> balance -> match -> secondaries -> look -> finishing [13][14][15]): `fftdnoiz` (NR) -> balance `eq=gamma=1.10:contrast=1.03:saturation=1.06,colorbalance=rs=0.02:bs=-0.02` -> look contrast `curves=master='0/0.02 0.25/0.24 0.5/0.52 0.75/0.80 1/0.97'` + split tone `colorbalance=rs=-0.02:bs=0.03:rh=0.02:bh=-0.02` -> skin secondary `selectivecolor=reds='0 0.02 0.03 0':yellows='0 -0.03 0 0'` -> finishing `vignette=angle=PI/6:dither=0,cas=strength=0.15`.
| Variant | Face Y | Skin hue (atan2 Cr,Cb; skin line ~123 deg) | Face speckle | Wall boil |
|---|---|---|---|---|
| source | 85.7 | 111.1 | 1.06 | 0.28 |
| repo chain A4 | 75.0 | 112.1 | 2.01 | 1.15 |
| winner C2 | 91.0 | 114.9 | 0.48 | 0.38 |
| D1 nodes, `vignette` default | 78.3 | 118.3 | 0.40 | **0.80** |
| **D2 nodes, `vignette dither=0`** | 84.3 | **118.4** | 0.45 | 0.36 |
Findings: the skin secondary moves skin 3.5 deg toward the skin-tone line; ffmpeg `vignette` DITHERS BY DEFAULT and doubled background boil (0.36 -> 0.80): always `dither=0`. Sheet: `sheets/grade_repo_vs_winner_vs_nodes.png` (repo | winner | D2). OpenColorIO is not needed for an SDR phone pipeline; use it only if log/ACES camera footage arrives (`ociodisplay`/`ocio` filter is not in either ffmpeg build).

### 8.6 Remotion motion-beats prototype (built and rendered)
`proto/revamp_beats_proto.mp4` (6 s, 1080x1920, rendered in 33 s on the box with `--concurrency=4`), source `/workspace/retro-studio/remotion/src/revamp-proto/{Beats.tsx,index.ts}` (new files; `Root.tsx` untouched; entry `npx remotion render src/revamp-proto/index.ts RevampBeats`). Sheet `proto/proto_sheet.png`.
- Beat 1: speech-synced spring punch-in (scale 1.00 -> 1.12, `spring({damping:14, stiffness:180, mass:0.6})`, origin at the eyes) + kinetic Arabic word pop with overshoot and accent glow flash + whoosh.
- Beat 2: 8-bit pixel dissolve (12x22 grid, seeded random order, 10 frames) into a typed Press-Start title card with scanlines and an Arabic sub-line, then dissolve back + pixel-shatter SFX.
- Beat 3: impact hit: 10-frame exponentially decaying camera shake (18 px, seeded) + per-word staggered Arabic reveal (8 frames apart, last word in accent red) + a blip per word.
Arabic renders connected (Handjet). QA notes for the real build: kinetic words overlap the chest logo at y ~1180-1300; dock them on a caption plate or above the shoulders; the prototype also has an invisible duplicate word layer in beat 3 to remove.

### 8.7 Research digest: rules to bake into the skills
**Sound (no echo)**: chain order clean -> shape -> control [16][17]: DFN3 `--pf -a 24` (denoise + effective dereverb, measured) -> HPF 80 Hz -> cut 200-400 Hz -2 to -4 dB Q 1.0-1.4 (boxy room) -> compressor 3:1, attack 10 ms, release 100 ms, 3-6 dB GR (or two in series at 2-3 dB) -> presence +1 to +3 dB at 3-5 kHz -> de-esser 5-8 kHz, 3-6 dB max on sibilants only (Arabic س/ش/ص) -> optional light saturation -> -14 LUFS, limiter -2.0, TP <= -1.5. Room-tone: keep 0.5 s of DFN-processed room tone under J/L cuts so silence never drops to digital zero. Heavier generative restorers (Resemble Enhance, VoiceFixer) score higher on badly degraded speech [18] but can change the voice timbre; only try them on takes DFN3 can't save, and A/B blind.
**Lighting (shoot)** [19][20][21]: one soft key (LED panel + diffusion or softbox) 45 deg off-axis, slightly above eye level, angled down; glasses -> raise the key and angle it more to avoid lens reflections; bounce fill (white foam board) on the shadow side; the presenter >= 1.5 m from the wall; a warm practical lamp in the background for depth; overhead ceiling light OFF (mixed colour temperature can't be graded out cleanly); ring light only as a low fill, never as the key (flat face, ring reflections in glasses). Phone: 30 fps locked, shutter 1/60, ISO <= 400, exposure/focus lock on the face, HDR video off.
**Lighting (post)**: relight only as low-frequency gain (<= 6 %); IC-Light is Apache-2.0 but per-frame (flicker) [22]; temporal relighters (TC-Light) are CC BY-NC-SA, so not commercial-safe [23]; NormalCrafter (MIT) gives temporally consistent normals for a normal-map relight experiment [24]. Rim/light-wrap only on the matted plate, 2-3 px, 0.10-0.15, sampled from the background.
**Denoise/upscale SOTA**: transformer/recurrent video denoisers (VRT, Shift-Net, BasicVSR++, RVRT) lead synthetic benchmarks [25]; a CVPR 2025 study shows tuned classic denoisers stay competitive and more controllable on real noise [26]; our measurement agrees (fftdnoiz beats every other CPU option; AI video denoise is the open GPU experiment). Never GAN-upscale or face-restore a real presenter [4][5].
**Retention / YouTube** (YouTube's own metric is "Stayed to watch" vs "Swiped away", decided in the initial seconds [27][28]): frame 1 = motion + one big specific text line; first cut by ~1.5 s [8]; a visual change every 2-3 s placed on topic shifts, payoff left clean [6][7]; word-by-word captions with 1-2 highlighted words per sentence [6]; loopable last beat. Shorts can be up to 3 minutes [29]; title <= 100 chars [30]. Test & Compare (A/B up to 3 titles/thumbnails, winner by watch time) works on long-form only, NOT on Shorts [31] -> for Shorts, iterate the first frame and hook across uploads and read Stayed-to-watch per Short. Upload: H.264 High, closed GOP of half the frame rate, 2 B-frames, BT.709, 30 fps as recorded [1].

### 8.8 Decisions (one per requested test)
1. Final encode: x264 `-preset slow -tune film -crf 18 -x264-params aq-mode=3:aq-strength=0.8:deblock=-1,-1`, one lossy generation from a lossless intermediate. Reject PR #17's CRF 6 yuv444p -> CRF 13 (no measurable gain after YouTube's re-encode, 2.3x size, 1.8x time).
2. Power profile: stay on power-saver (original) for GPU jobs; balanced is 20 % faster but hit 94.6 C CPU. If a profile is ever switched, wrap it in `trap 'powerprofilesctl set "$ORIG"' EXIT` (as `~/ai/retro-revamp/power_test.sh` does).
3. Grain: delete the 1.5 % temporal grain rule; no grain on presenter plates; deband backgrounds only where needed.
4. DeepFilterNet3: `--pf -a 24` default; NARA-WPE and afftdn out of the voice chain.
   - Superseded 2026-12-12 (Course Producer re-review P2): the podcast chain (podcast_voice_isolator.py) runs DeepFilterNet3 at 42 dB (house key denoise.podcast_atten_lim_db), not 24; 24 dB is the Shorts/presenter chain only.

### 8.9 Still not done
- AI video denoise (BasicVSR++/RVRT/VRT) and faster-whisper CUDA on the GPU workstation.
- DNSMOS/SRMR objective voice scores (not installed); VMAF (no libvmaf in either ffmpeg build).
- A full 38 s Control re-render with the full winning chain, light wrap and the motion beats.

## Sources
[1] YouTube Help, Recommended upload encoding settings: https://support.google.com/youtube/answer/1722171
[2] FFmpeg filters documentation (fftdnoiz, hqdn3d, nlmeans): https://ffmpeg.org/ffmpeg-filters.html ; ffmpeg-user denoiser overview: https://ffmpeg.org/pipermail/ffmpeg-user/2021-April/052781.html
[3] Encode Wiki, Denoise: https://encode.wiki/tools/filtering/denoise
[4] GFPGAN vs CodeFormer, identity drift and fidelity weight: https://aireiter.com/blog/gfpgan-codeformer-face-restoration
[5] GDELT, AI face restoration hallucination and inter-frame jitter: https://blog.gdeltproject.org/ai-face-restoration-in-blurry-grainy-poor-quality-imagery-video/
[6] Irys, Shorts editing for retention 1 s/3 s/10 s: https://irysagency.com/en/ressources/montage-shorts-retention
[7] Hookspring, Pattern interrupts for Shorts: https://hookspring.com/blog/pattern-interrupts-for-shorts
[8] ContHunt, How to edit YouTube Shorts (first cut ~1.5 s): https://conthunt.app/blog/how-to-edit-youtube-shorts

## Artefacts
- Side-by-side QA clip (source | repo chain | winner), 8 s: `qa_sbs_source_repo_winner.mp4`
- 2x face sheet (source | repo | fftdnoiz | winner): `sheets/face2x_src_repo_fft_winner.png`
- Shipped vs raw 1:1 face: `diag/native_t4_face.png`, `diag/artcraft_t4_face.png`, `diag/raw_t4_face.png`
- ESRGAN vs Lanczos: `gpu/out/esrgan_vs_lanczos_face.png` (original | Lanczos | ESRGAN)
- Remotion beats prototype: `proto/revamp_beats_proto.mp4`, `proto/proto_sheet.png`
- Grade comparison: `sheets/grade_repo_vs_winner_vs_nodes.png`; voice spectrograms: `sheets/voice_dfn_spectrograms.png`
- Alpha sheets: `gpu/out/alpha_edge_birefnet_vitmatte_ema.png`, `gpu/out/alpha_tstd_*.png`
- Metrics JSON: `metrics/*.json`; variant clips: `exp/`; GPU scripts/logs: `gpu/` (workstation copy in `~/ai/retro-revamp/`, rollback in its ROLLBACK.md)
## Sources (continued)
[13] colorgrade.video, Colour grading workflow order: https://colorgrade.video/color-grading-tutorial/workflow
[14] Blackmagic Design, DaVinci Resolve 20 Colorist Guide (balancing, secondaries, skin-tone indicator): https://documents.blackmagicdesign.com/UserManuals/DaVinci-Resolve-20-Colorist-Guide.pdf
[15] Cinapex, Shot matching and the skin-tone line: https://cinapex.pro/shot-matching-davinci-resolve/
[16] Cloud Atelier, Podcast broadcast voice chain: https://www.cloudatelier.live/guide/podcast-broadcast
[17] Pristine Podcasts, EQ and compression settings: https://pristinepodcasts.com/blog/podcast-eq-compression-settings
[18] Universal speech enhancement demo (VoiceFixer vs Resemble Enhance): https://nanless.github.io/universal-speech-enhancement-demo/
[19] Vanpelt Studio, Talking-head setup by budget: https://vanpelt.studio/blog/youtube-talking-head-setup/
[20] YT Lighting, Ring light vs softbox vs LED panel: https://yt-lighting.com/blog/ring-light-vs-softbox-vs-led-panel
[21] Alan Spicer, Budget key lights and glasses placement: https://alanspicer.com/best-youtube-lighting-under-100-uk/
[22] IC-Light (Apache-2.0): https://github.com/lllyasviel/IC-Light
[23] TC-Light, temporally consistent relighting (CC BY-NC-SA 4.0): https://arxiv.org/html/2506.18904v1
[24] NormalCrafter (MIT, ICCV 2025): https://github.com/Binyr/NormalCrafter
[25] Video denoising leaderboard (VRT, Shift-Net): https://www.sota2.com/research/sota/video-denoising-on-davis-480p-val
[26] Jin et al., Classic Video Denoising in a Machine Learning World, CVPR 2025: https://openaccess.thecvf.com/content/CVPR2025/papers/Jin_Classic_Video_Denoising_in_a_Machine_Learning_World_Robust_Fast_CVPR_2025_paper.pdf
[27] YouTube Help, Shorts content insights ("How many chose to view"): https://support.google.com/youtube/answer/12942217
[28] YouTube Help, Understand content performance ("Stayed to watch"): https://support.google.com/youtube/answer/12220281
[29] YouTube Help, Three-minute Shorts: https://support.google.com/youtube/answer/15424877
[30] YouTube Help, Get started creating Shorts: https://support.google.com/youtube/answer/10059070
[31] YouTube Help, A/B test titles & thumbnails (not available for Shorts): https://support.google.com/youtube/answer/16391400

## 8.10 Open items closed on 2026-12-11 (evening, Cairo time)

**AI video denoise (workstation GPU): FastDVDnet (MIT) sigma 10, fp16.** It used 1153 MiB VRAM and ran at 2.4 fps.
- On the raw face it beats fftdnoiz on boil (1.10 vs 1.40) and speckle (0.28 vs 0.31).
- It loses on detail: 1.87 vs 2.19 overall, shirt 0.74 vs 1.52.
- It also loses on SSIM against the source (0.957 vs 0.981), and the skin looks waxy on the 2x sheet `sheets/face2x_src_fft_vs_fastdvdnet.png`.
- **Not adopted.** fftdnoiz sigma 3 stays.
- BasicVSR++ and RVRT were not tried because they need mmcv/mmagic.

**faster-whisper on CUDA, Arabic, scored as WER against the approved transcripts:**
- CPU medium fp32 scored 0.407 / 0.227 (ep01 / ep02) in 78 / 115 s.
- **The winner is large-v3 int8_float16: 0.39 / 0.148 in 3.3 / 5.7 s, using 2743 MiB.**
- large-v3 fp16 scores about the same but needs 4439 MiB, which is too close to the gate.
- The raw results are in `rerender/asr/` and on the GPU workstation at `~/ai/retro-revamp/asr/results.jsonl`.
- For the re-render captions, medium int8 was used, because the matte job held the GPU. The words are aligned to the approved script with difflib, so the displayed text is always the script text.

**Full re-render of Control:** `rerender/render/control_v3_revamp.mp4` (38.6 s, 1080x1920, 30 fps CFR).
- **Picture chain:** VFR→CFR fps=30 → fftdnoiz s3 → grade + node grade D2 → cas 0.15 last.
- **Matte:** BiRefNet + ViTMatte with motion-gated EMA 0.75. It ran over 1060 frames on the GPU workstation in 417 s at a peak of 1755 MiB.
- **Composite:** the presenter goes over the brutalist studio background (background at 0.85) with a light wrap: a 45 % blurred background bleeds into the inner edge band (`rerender/tools/composite.py`).
- **Motion graphics:** Remotion `src/revamp-proto/Rerender.tsx`.
  - A 3.2 s cold open with no voice: CONTROL, then the Arabic hook, then floating props.
  - A pixel wipe into the A-roll.
  - Spring punch-ins with a micro-shake on 7 stressed lines.
  - 5 typed EN chips in the top safe band (y 196).
  - Two B-roll inserts of 2.4 s and 2.2 s with pixel wipes in and out.
  - Arabic 3-word captions docked at y 1372–1492, below the chest logo band (y 1100–1350) and clear of the face (y 300–780).
  - SFX on every event.
  - A 2 s outro after the voice, with a fade to the cold-open ink colour so the loop seam is clean.
- **Presenter cut:** raw 0.70–34.10 s. The voice ends at 33.9 s, and the plate fades out over 8 frames before the reach for the camera.
- **Audio:** DFN3 -a 24 → HPF 80 / −3 dB at 250 Hz / 3:1 comp / +2.5 dB at 3.5 kHz / de-ess. Voice stem at −16 LUFS. Music (the bgm with a −5 dB vocal pocket at 2.5 kHz) runs about 13 dB under the voice. Linear gain to −14, then a limiter at −2.6 dB.
- **Result:** **−14.1 LUFS, true peak −2.0 dBFS, LRA 1.9.**
- **Encode:** x264 slow, tune film, CRF 18, aq-mode 3, closed GOP 15, BT.709, AAC 256k.

**QA pack** (`rerender/qa/`): `contact_safezones.png` (1.5 s grid, with the cyan unsafe zones and the red logo band), `caption_crops_2x.png`, `sbs_old_v2_vs_new.mp4` and `metrics_table.json`.

| | old Control v2 | ep02 v4 | new v3 revamp |
|---|---|---|---|
| Duration | 38.4 s | 45.0 s | 38.6 s |
| Video bitrate | 14.9 Mbps | 7.8 Mbps | 14.1 Mbps |
| Integrated loudness | −13.9 LUFS | −13.9 LUFS | −14.1 LUFS |
| True peak | −2.3 dBFS | −1.9 dBFS | −2.0 dBFS |
| Face speckle % (fixed ROI) | n/a* | n/a* | 0.29 |
| Face boil (hp) (fixed ROI) | n/a* | n/a* | 1.63 |

*The fixed ROI landed on B-roll or HUD in the old v2 and ep02 frames, so those face numbers are not comparable. Face-level proof comes from the clip-level experiments in sections 2 and 8: face speckle 0.31 → winner, boil −36 %, and no CAS halo.

**Remaining weaknesses:**
1. Captions are phrase chunks, not per-word karaoke.
2. The ASR used for timing was medium int8, not the large-v3 winner.
3. B-roll is a single still with a Ken Burns move. The real fair-use gameplay clips are not on the box.
4. The light wrap is static-background only, with no colour match of the key to the background.
5. The face metrics against old v2 and ep02 need face-tracked ROIs.
6. There's no independent adversarial review yet. Course Producer, Orchestrator and agy are due to review.
