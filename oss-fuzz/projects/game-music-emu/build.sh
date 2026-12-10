#!/bin/bash -eu
# OSS-Fuzz build for game-music-emu. Runs inside the base-builder image (CC, CXX, CFLAGS, CXXFLAGS, LIB_FUZZING_ENGINE, SANITIZER,
# OUT, WORK, SRC are set by `compile`). Produces 18 fuzz targets in $OUT; their design is in docs/HARNESSES.md of the repository.
H=$SRC/harness
GME=$SRC/game-music-emu

# Same choices as scripts/build.sh of the repository, so the numbers in the README describe this build too:
#  * -DNDEBUG: CMake's own Release builds define it. With asserts on, libgme aborts at the first broken invariant and the
#    memory error behind the assert is never reached.
#  * the public UBSan ignorelist (two Z80 files, a pointer-before-array idiom that stays inside the array) is a no-op for the
#    other sanitizers.
#  * -fno-sanitize=vptr: libgme's CMake compiles with -fno-rtti, and clang refuses UBSan's vptr check without RTTI. The check
#    needs polymorphic type information, which this build does not carry; every other UBSan check stays on.
LIBFLAGS="$CFLAGS -DNDEBUG -fsanitize-ignorelist=$H/ubsan.ignorelist"
LIBXXFLAGS="$CXXFLAGS -DNDEBUG -fsanitize-ignorelist=$H/ubsan.ignorelist -fno-sanitize=vptr"

# ---- zlib (static; the shared library zlib also builds would win in CMake's FindZLIB)
cmake -S "$SRC/zlib" -B "$WORK/zlib-build" -DCMAKE_BUILD_TYPE=None -DCMAKE_C_COMPILER="$CC" -DCMAKE_C_FLAGS="$CFLAGS" \
  -DCMAKE_INSTALL_PREFIX="$WORK/zlib" -DZLIB_BUILD_EXAMPLES=OFF >/dev/null
cmake --build "$WORK/zlib-build" -j"$(nproc)" >/dev/null
cmake --install "$WORK/zlib-build" >/dev/null
rm -f "$WORK"/zlib/lib/libz.so*

# ---- libgme, static, default options (default YM2612 core)
cmake -S "$GME" -B "$WORK/gme" -DCMAKE_BUILD_TYPE=None -DCMAKE_EXPORT_COMPILE_COMMANDS=ON \
  -DCMAKE_C_COMPILER="$CC" -DCMAKE_CXX_COMPILER="$CXX" -DCMAKE_C_FLAGS="$LIBFLAGS" -DCMAKE_CXX_FLAGS="$LIBXXFLAGS" \
  -DGME_BUILD_SHARED=OFF -DGME_BUILD_STATIC=ON -DGME_ZLIB=ON -DGME_BUILD_EXAMPLES=OFF -DGME_BUILD_TESTING=OFF \
  -DCMAKE_PREFIX_PATH="$WORK/zlib" >/dev/null
cmake --build "$WORK/gme" -j"$(nproc)" --target gme_static >/dev/null
# Without zlib the library silently drops VGZ support: fail the build instead.
python3 - "$WORK/gme/compile_commands.json" <<'PY'
import json, sys
cmds = [c["command"] for c in json.load(open(sys.argv[1])) if c["file"].endswith("Data_Reader.cpp")]
sys.exit(0 if cmds and all("HAVE_ZLIB_H" in c for c in cmds) else "HAVE_ZLIB_H missing from the Data_Reader.cpp compile command")
PY
LIBS="$WORK/gme/gme/libgme.a $WORK/zlib/lib/libz.a"

# ---- seeds that fuzz_m3u and fuzz_control compile in
python3 "$H/gen_seed_embed.py" "$H" > "$WORK/seed_embed.h"

# ---- one target per line of targets.csv: name;source;flags;max_len;dictionary;seed paths
while IFS=';' read -r name src defs max_len dict seeds; do
  # shellcheck disable=SC2086
  $CXX $CXXFLAGS -std=c++17 -DNDEBUG $defs -I"$GME" -I"$H/fuzz" -I"$WORK" "$H/fuzz/$src" $LIB_FUZZING_ENGINE $LIBS -o "$OUT/$name"
  # detect_leaks=0: the library leaks a fixed amount when it is run on an empty input (one allocation site, 14 of the 18 targets
  # reach it, README "What didn't work"). libFuzzer always tries the empty input first, so with leak detection every one of those
  # targets stops there before it fuzzes anything. Remove the line once the leak is fixed.
  printf '[libfuzzer]\nmax_len = %s\n[asan]\ndetect_leaks = 0\n' "$max_len" > "$OUT/$name.options"
  [ "$dict" = - ] || cp "$H/$dict" "$OUT/$name.dict"
  # Seed corpus: every file of every listed path, flattened (directory name in front, so two files called test.bin do not collide).
  python3 - "$OUT/${name}_seed_corpus.zip" "$H" "$seeds" <<'PY'
import os, sys, zipfile
out, root, paths = sys.argv[1], sys.argv[2], sys.argv[3].split(":")
with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
    for p in paths:
        full = os.path.join(root, p)
        files = [os.path.join(full, f) for f in sorted(os.listdir(full))] if os.path.isdir(full) else [full]
        for f in files:
            z.write(f, os.path.relpath(f, root).replace("/", "_"))
PY
done < "$H/targets.csv"
