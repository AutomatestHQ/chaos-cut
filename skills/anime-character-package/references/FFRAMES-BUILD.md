# fframes build for the anime character renderer

Decision (owner, 2026-12-12): **fframes is the standard renderer for anime character animation**: the rig, layer compositing and acting at 60 fps. It never renders subtitles or any text. Captions and text cards stay on Remotion (or cairo) and are composited on top of the fframes video (house key anime.renderer.text_rule). Shorts, captions, overlays, the alpha pass and the QA exporters stay on Remotion.

Evidence: `research/fframe/EVALUATION.md` (retro-studio workspace): fframes 1.4.4 is MIT, headless on Linux with a CPU backend (tiny-skia), renders normal H.264 MP4s, but lays out mixed Arabic and English in the wrong order. That makes it unfit for captions and fine for a text-free character rig. Anime prototype comparison (`research/anime-acting/REPORT.md` section 6): the same 315 frame, 1080x1920, 60 fps rig rendered in 3.0 s including encode against 6.7 s for the cairo path, SSIM 0.995 and PSNR 42.1 dB between the two outputs, alpha PNG layers composited pixel-identically at 4 test points.

Measured again with this package flow on a placeholder character (270x480, 240 frames): codegen plus warm cargo build about 10 s, render 0.3 s, Pillow preview versus fframes output PSNR 40.9 dB (encode loss).

## Where the build lives
- **Toolchain home (default):** `retro-studio/research/fframe/` on the shared box, overridable with `FFRAMES_HOME`. It is self-contained; nothing is installed system-wide.
  | Folder | What | Size seen |
  | --- | --- | --- |
  | `.rustup/` | Rust 1.100.1 stable (the system Rust 1.85 is too old for fframes) | 600 MB |
  | `.cargo-home/` | cargo, registry cache | 200 MB |
  | `.venv-clang/` | pip `libclang` 18.1.1 (bindgen needs libclang; the system has none) | 74 MB |
  | `.x264src/` and `.locallib/` | x264 built from source at libx264 build 163, plus nasm 3.02 built from source | 81 MB |
  | `target/` | shared cargo target dir: fframes engine, dependencies and every crate built so far | 4.2 GB |
- **Do not delete `target/` or the toolchain folders** to save space without the owner's yes: the first build of fframes from scratch took many minutes and gigabytes. Per-line crate artefacts can be dropped with `cargo clean -p anime_pkg`.
- **Durability:** `research/` is not a protected folder name, but it is a research area and can be cleaned by mistake. Moving the toolchain to a stable folder needs only `FFRAMES_HOME` pointing at the new place and the `.locallib/libx264.so` symlink retargeted. Owner decision pending (SPEC section 15).
- **Per-line crates** are generated into `<repo>/.chaos-engine-state/anime-render/<name>/crate` (git-ignored state, rebuilt on demand).

## Environment
`source skills/anime-character-package/scripts/fframes_env.sh` sets `RUSTUP_HOME`, `CARGO_HOME`, `CARGO_TARGET_DIR`, `LIBCLANG_PATH`, `BINDGEN_EXTRA_CLANG_ARGS` (gcc's include dir; without it bindgen cannot find stddef.h), `LIBRARY_PATH` and `LD_LIBRARY_PATH` (x264 build 163), and `RAYON_NUM_THREADS=7` (the shared workstation keeps one core free, house key workstation.job_rules).
Why x264 163: the fframes libav links libx264 build 163; the OS ships build 164, so the matching library is built locally and found through `LD_LIBRARY_PATH`.

## The template and the per-line codegen
- `skills/anime-character-package/fframes-template/` is the unchanged project skeleton: `Cargo.toml` (crate `anime_pkg`, fframes pinned to =1.4.4, features h264, libav-agree-gpl, compile-time-svgtree, cli, dynamic-linking), `build.rs` (copy of the fframes 1.4.4 project template script), `src/main.rs` (CLI; x264 CRF 16, preset slow, tune animation, which is generation 1 of the lossy count).
- `scripts/codegen_fframes_package.py` writes `src/lib.rs` for ONE line: per-frame arrays (body, head and hair piece transforms, blush opacity, the chosen mouth, eye, brow and arm drawing index) and the `svgr!` markup with one `<image>` per layer, plus `media/` with the used layers box-filtered to delivery size. `include_media_dir!` embeds `media/` into the binary, so adding or changing a layer needs a rebuild. Timeline values are baked in; there is no runtime JSON.
- Guard: the generator refuses markup containing text elements (`text`, `tspan`, `textPath`, `foreignObject`). There is no font in the crate on purpose.
- The generated file is never edited by hand. Regenerate per line.

## Steps for one line
```
S=skills/anime-character-package/scripts
python3 $S/build_anime_timeline.py --package <pkg> --audio voice.wav --words words.json --cues mouth.json --out timeline.json
python3 $S/check_anime_timeline.py --timeline timeline.json --package <pkg>
bash $S/render_fframes_package.sh <pkg> timeline.json voice.wav out.mp4 --bg plate.png
```
The wrapper sources the env, runs the codegen, `cargo build --release` (about 10 s warm, minutes cold), renders `<work>/video.mp4`, muxes the voice (video stream copied, audio AAC 192k at 48 kHz) into `out.part.mp4`, checks it with ffprobe and renames it with a `.done` marker (`shared/scripts/stage_done.sh`). Then composite captions with the Remotion path.

## Rebuild from scratch (new box)
1. Rust: download rustup-init into `$FFRAMES_HOME`, then `RUSTUP_HOME=$FFRAMES_HOME/.rustup CARGO_HOME=$FFRAMES_HOME/.cargo-home sh rustup-init.sh -y --no-modify-path --profile minimal` (stable, 1.100 or newer; edition 2024 is required).
2. libclang: `python3 -m venv $FFRAMES_HOME/.venv-clang && $FFRAMES_HOME/.venv-clang/bin/pip install libclang==18.1.1`. The env script finds `clang/native/libclang.so` inside it.
3. x264 build 163: get the x264 git history, check out the commit whose `x264.h` says `#define X264_BUILD 163` (find it with `git log -S'#define X264_BUILD 163' -- x264.h`; the exact commit used on the box was not recorded), then `./configure --enable-shared --disable-cli && make -j4` (assembly needs nasm 2.13 or newer; the box has none, so nasm 3.02 was built from source into the same folder). Put `libx264.so.163` in `.x264src/x163b/` and symlink `.locallib/libx264.so` to it.
4. gcc and make must exist (the system has them). Everything else comes from crates.io on the first `cargo build` (network needed; the first build compiles fframes itself and takes the longest).
5. Smoke test: `python3 scripts/make_placeholder_package.py <dir> --delivery 270x480`, build a timeline from any short WAV, run the wrapper, and open the MP4.

## Known limits (verified or not)
- Verified: CPU backend, PNG layers with alpha, per-frame swaps and transforms, 60 fps MP4 output, same pixels as the Pillow preview (encode loss only).
- Not verified: the Skia GPU backend; the audio path of fframes (the voice is muxed by ffmpeg instead); alpha-channel output for a transparent character (the MP4 has no alpha, so a character over a plate is rendered with the plate as background, or a later ProRes 4444 or qtrle export would have to be tested); Arabic text (deliberately never used).
- fframes' own agent skill says "do not write tests" and "do not use external ffmpeg or Python scripts". Those rules do not apply here: the repo's tests, QA gate and FFmpeg mastering stay.
- fframes is not used for Shorts, captions, text cards or overlays. Replacing Remotion there was evaluated and rejected (EVALUATION.md); that verdict stands.
