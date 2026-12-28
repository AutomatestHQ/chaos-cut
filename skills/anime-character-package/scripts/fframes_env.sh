#!/usr/bin/env bash
# Source this before building or running an fframes crate:  source skills/anime-character-package/scripts/fframes_env.sh
# FFRAMES_HOME is the folder that holds the self-contained toolchain (see references/FFRAMES-BUILD.md for what must be in it and how to
# rebuild it). Nothing is installed system-wide.
FFRAMES_HOME=${FFRAMES_HOME:-/workspace/retro-studio/research/fframe}
export FFRAMES_HOME
export RUSTUP_HOME=$FFRAMES_HOME/.rustup CARGO_HOME=$FFRAMES_HOME/.cargo-home CARGO_TARGET_DIR=$FFRAMES_HOME/target
export LIBCLANG_PATH=$(echo "$FFRAMES_HOME"/.venv-clang/lib/python3*/site-packages/clang/native)
export PATH=$CARGO_HOME/bin:$PATH
export LIBRARY_PATH=$FFRAMES_HOME/.locallib${LIBRARY_PATH:+:$LIBRARY_PATH}
export BINDGEN_EXTRA_CLANG_ARGS="-I$(gcc -print-file-name=include)"
# fframes links x264 build 163 (the system has 164): its shared library lives next to the sources it was built from
export LD_LIBRARY_PATH=$FFRAMES_HOME/.x264src/x163b:$FFRAMES_HOME/.locallib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}
# shared box: leave one core free (house key workstation.job_rules)
export RAYON_NUM_THREADS=${RAYON_NUM_THREADS:-7}
