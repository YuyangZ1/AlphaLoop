#!/usr/bin/env bash
# Build the C++ backtest kernel as a Python module: backtest/_kernel*.so.
#
#   scripts/build_kernel.sh            # uses `python` on PATH
#   PYTHON=/path/to/python scripts/build_kernel.sh
#
# Needs CMake, a C++17 compiler and pybind11 (in requirements-dev.txt).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PYTHON="${PYTHON:-python}"
BUILD="$ROOT/cpp/build-py"

cmake -S "$ROOT/cpp" -B "$BUILD" \
  -DCMAKE_BUILD_TYPE=Release \
  -DALPHALOOP_BUILD_PYTHON=ON \
  -DALPHALOOP_BUILD_TESTS=OFF \
  -DALPHALOOP_BUILD_BENCH=OFF \
  -DALPHALOOP_WERROR=ON \
  -DPython_EXECUTABLE="$(command -v "$PYTHON")" \
  -Dpybind11_DIR="$("$PYTHON" -m pybind11 --cmakedir)"
cmake --build "$BUILD" -j
ls "$ROOT"/backtest/_kernel*.so
