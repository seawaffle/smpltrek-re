#!/bin/sh
# Build the call-trace replay natively (g++, clang) and as WebAssembly (em++), to compare hosts on
# one recorded workload. See README.md.
#
#   SMPLTREK_CALL_TRACE=work/wasm/run.trace python3 -B emulator/performance.py --samples 1
#   emulator/wasm/build.sh work/wasm/run.trace
#   work/wasm/replay-gcc work/wasm/run.trace 3; node work/wasm/replay.js work/wasm/run.trace 3
#
# Needs emsdk (EMSDK, default ~/emsdk); clang and lld are taken from it too.
set -eu
here=$(cd "$(dirname "$0")" && pwd)
root=$(cd "$here/../.." && pwd)
out=$root/work/wasm
emsdk=${EMSDK:-$HOME/emsdk}
mkdir -p "$out/bin"
python3 "$here/gen_dispatch.py" "$1" > "$here/dispatch.inc"
sources=""
for name in core board edma spi uart mmcsd sdcard nor i2c codec mcasp usb pru; do sources="$sources $here/../core/$name.cpp"; done
flags="-std=c++20 -O3 -flto -ffp-contract=off -I$here/../core -I$here"
g++ $flags $sources "$here/replay.cpp" -o "$out/replay-gcc"
ln -sf "$emsdk/upstream/bin/lld" "$out/bin/ld.lld"
"$emsdk/upstream/bin/clang++" $flags --ld-path="$out/bin/ld.lld" $sources "$here/replay.cpp" -o "$out/replay-clang"
# The core catches exceptions; Emscripten compiles them away unless asked. The default 64 KiB stack is too small.
"$emsdk/upstream/emscripten/em++" $flags -fwasm-exceptions $sources "$here/replay.cpp" -sALLOW_MEMORY_GROWTH -sMAXIMUM_MEMORY=4GB -sSTACK_SIZE=8MB \
    -sNODERAWFS -sEXIT_RUNTIME -o "$out/replay.js"
