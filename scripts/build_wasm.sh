#!/usr/bin/env bash
# Compile the C++ order book to WebAssembly for the showcase site.
#
#   scripts/build_wasm.sh            # writes site/assets/wasm/orderbook.{mjs,wasm}
#
# Uses em++ when it is on PATH, otherwise the pinned emscripten Docker image,
# so local builds and CI use the same compiler version.
set -euo pipefail

EMSDK_VERSION="4.0.10"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
OUT="site/assets/wasm"

FLAGS=(
  -std=c++17 -O3 -Wall -Wextra -Wpedantic -Werror
  -Icpp/include -Icpp/bench -Icpp/wasm
  cpp/src/order_book.cpp cpp/src/map_order_book.cpp cpp/wasm/bindings.cpp
  -lembind
  -sMODULARIZE=1 -sEXPORT_ES6=1 -sEXPORT_NAME=createOrderBook
  -sENVIRONMENT=web,node
  -sALLOW_MEMORY_GROWTH=1
  -sFILESYSTEM=0
  -o "$OUT/orderbook.mjs"
)

mkdir -p "$ROOT/$OUT"
cd "$ROOT"
if command -v em++ >/dev/null 2>&1; then
  em++ "${FLAGS[@]}"
else
  docker run --rm -u "$(id -u):$(id -g)" -v "$ROOT:/src" -w /src \
    "emscripten/emsdk:$EMSDK_VERSION" em++ "${FLAGS[@]}"
fi
ls -l "$OUT"
