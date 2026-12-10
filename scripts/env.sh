# Shared environment for every script. Source it: `. scripts/env.sh`.
# Why: the host has a broken ~/.local python and a system clang that cannot see the conda sysroot,
# so every tool is taken from the shared conda env by path.
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
. "$ROOT/versions.env"
E="${E:-$HOME/miniconda3/envs/swecy}"
# CC/CXX can be overridden (the Dockerfile uses the distro clang); the default is the shared conda toolchain.
CC="${CC:-$E/bin/clang}"; CXX="${CXX:-$E/bin/clang++}"
PY="${PY:-$E/bin/python}"
export PYTHONNOUSERSITE=1
export CUDA_VISIBLE_DEVICES=""           # no GPU anywhere in this project
export LLVM_SYMBOLIZER="${LLVM_SYMBOLIZER:-$E/bin/llvm-symbolizer}"
export ASAN_SYMBOLIZER_PATH="$LLVM_SYMBOLIZER"
export PATH="$E/bin:$PATH"
DATA="$ROOT/data"
# Only cores 8-12 belong to this project (see PROGRESS.md decision 3).
CORE_LIST="8 9 10 11 12"; CORE_RANGE="8-12"
