#!/usr/bin/env bash
# build.sh {fuzz|fuzz-nocmp|cov|plain|asan|upstream-cov} [--rev REV] [--patches DIR] [--only "name ..."]
#
# Builds zlib and libgme in one flavour, then every harness in fuzz/ against it.
#   fuzz          ASan+UBSan+libFuzzer. UBSan reports stop the run (-fno-sanitize-recover) so they are
#                 saved as artifacts like any other finding.
#   cov           llvm-cov instrumentation only, no sanitizers. Harness links the library with
#                 --whole-archive, so a file nothing calls still counts as 0% in the report.
#   plain         no instrumentation; harnesses use fuzz/replay_main.cc (read files, call the target).
#   asan          AddressSanitizer only (no UBSan, no libFuzzer), replay driver like plain: tells a memory error from a UB report.
#   upstream-cov  the upstream CMake project with its demos and ctest, built with the cov flags.
#                 This is the "before" baseline: no fuzzing at all.
# REV is "head" (data/gme-src, the pinned commit, default) or a tag worktree made by fetch.sh (0.6.5, 0.6.6).
# --patches DIR applies DIR/*.patch to a copy of the source (private diagnostic patches; round 2).
# Output: data/build/<rev>[-patched]/<flavour>/{lib,bin}
set -euo pipefail
. "$(dirname "$0")/env.sh"

[ $# -ge 1 ] || { echo "usage: build.sh fuzz|cov|plain|upstream-cov [--rev REV] [--patches DIR] [--only \"names\"]" >&2; exit 2; }
FLAVOUR="$1"; shift
REV=head; PATCHES=""; ONLY=""
while [ $# -gt 0 ]; do
  case "$1" in
    --rev) REV="$2"; shift 2;;
    --patches) PATCHES="$2"; shift 2;;
    --only) ONLY="$2"; shift 2;;
    *) echo "unknown argument $1" >&2; exit 2;;
  esac
done

if [ "$REV" = head ]; then SRC="$DATA/gme-src"; else SRC="$DATA/gme-$REV"; fi
[ -d "$SRC/gme" ] || { echo "missing $SRC; run scripts/fetch.sh" >&2; exit 1; }
TAG="$REV"
if [ -n "$PATCHES" ]; then
  # Patch a private copy so the pinned clone is never modified.
  TAG="${BUILD_TAG:-$REV-patched}"; PSRC="$DATA/build/$TAG/src"   # BUILD_TAG: build next to a running campaign without replacing its binaries
  rm -rf "$PSRC"; mkdir -p "$PSRC"; cp -r "$SRC/gme" "$SRC/CMakeLists.txt" "$SRC/cmake" "$PSRC/"
  for p in $(ls "$PATCHES"/*.patch 2>/dev/null | sort); do patch -s -p1 -d "$PSRC" < "$p"; done
  SRC="$PSRC"
fi
OUT="$DATA/build/$TAG/$FLAVOUR"
mkdir -p "$OUT"

# Every flavour is built with -DNDEBUG, like the CMake Release and RelWithDebInfo builds users get. With asserts on, libgme aborts on
# the first violated invariant (a SIGABRT, a denial of service in debug builds only) and the memory error the assert was guarding
# is never reached; the 0.6.6 fixes turned such asserts into real checks ("Even at release builds!"). The CMake RelWithDebInfo
# flags are replaced below, so NDEBUG has to be given explicitly (SPEC 4.3 did not say so; PROGRESS decision 29).
case "$FLAVOUR" in
  fuzz-nocmp)   # experiment (docs/GAPS.md): same as fuzz but the library has no trace-cmp instrumentation, which is slow in
                # arithmetic-heavy emulator loops; edge coverage is kept, compare-operand feedback is lost for the library.
                LIBFLAGS="-O2 -g -DNDEBUG -fno-omit-frame-pointer -fsanitize=address,undefined -fsanitize-coverage=inline-8bit-counters,indirect-calls,pc-table -fno-sanitize-recover=undefined -fsanitize-ignorelist=$ROOT/scripts/ubsan.ignorelist";;
  fuzz)         LIBFLAGS="-O2 -g -DNDEBUG -fno-omit-frame-pointer -fsanitize=address,undefined,fuzzer-no-link -fno-sanitize-recover=undefined -fsanitize-ignorelist=$ROOT/scripts/ubsan.ignorelist";;
  cov|upstream-cov) LIBFLAGS="-O1 -g -DNDEBUG -fprofile-instr-generate -fcoverage-mapping";;
  plain)        LIBFLAGS="-O2 -g -DNDEBUG";;
  asan)         LIBFLAGS="-O2 -g -DNDEBUG -fno-omit-frame-pointer -fsanitize=address";;   # AddressSanitizer only, no UBSan, no libFuzzer: separates a real memory error from an undefined-behaviour report (step 3 triage)
  *) echo "bad flavour $FLAVOUR" >&2; exit 2;;
esac
# Optional private ignorelist: UB-only classes that stall a harness and are not memory-safety bugs. It lives in private/
# (gitignored) because it names unfixed locations; the public one (scripts/ubsan.ignorelist) only has benign code idioms.
case "$FLAVOUR" in fuzz|fuzz-nocmp) [ -f "$ROOT/private/ubsan.ignorelist" ] && LIBFLAGS="$LIBFLAGS -fsanitize-ignorelist=$ROOT/private/ubsan.ignorelist";; esac
# Fuzz-forward builds (--patches) may add a second private ignorelist for UB-only classes found in round 2. It is not applied to the
# unpatched builds, so replaying a finding on the unpatched head still shows those reports.
case "$FLAVOUR" in fuzz|fuzz-nocmp) [ -n "$PATCHES" ] && [ -f "$ROOT/private/ubsan.ignorelist.fwd" ] && LIBFLAGS="$LIBFLAGS -fsanitize-ignorelist=$ROOT/private/ubsan.ignorelist.fwd";; esac
# zlib: sanitized only in the fuzz flavour (conda clang cannot see /usr/include/zlib.h, so a source build is the
# only way to get VGZ support; without it the library silently drops the format).
case "$FLAVOUR" in fuzz|fuzz-nocmp|asan) ZFLAGS="$LIBFLAGS";; *) ZFLAGS="-O2 -g";; esac

JOBS=$(echo $CORE_LIST | wc -w)
PIN="taskset -c $CORE_RANGE"
log() { echo "[build $TAG/$FLAVOUR] $*"; }

# ---- zlib
ZP="$DATA/zlib-$FLAVOUR"
if [ ! -f "$ZP/lib/libz.a" ]; then
  log "zlib $ZLIB_VERSION"
  $PIN cmake -S "$DATA/zlib-src" -B "$DATA/zlib-build-$FLAVOUR" -G Ninja -DCMAKE_BUILD_TYPE=None \
    -DCMAKE_C_COMPILER="$CC" -DCMAKE_C_FLAGS="$ZFLAGS" -DCMAKE_INSTALL_PREFIX="$ZP" \
    -DZLIB_BUILD_EXAMPLES=OFF >/dev/null
  $PIN cmake --build "$DATA/zlib-build-$FLAVOUR" -j"$JOBS" >/dev/null
  cmake --install "$DATA/zlib-build-$FLAVOUR" >/dev/null
  rm -f "$ZP"/lib/libz.so*   # zlib 1.3.1 always builds a shared lib; FindZLIB would prefer it over libz.a
  rm -rf "$DATA/zlib-build-$FLAVOUR"
fi

# ---- libgme
if [ "$FLAVOUR" = upstream-cov ]; then CM_EXTRA="-DGME_BUILD_EXAMPLES=ON -DGME_BUILD_TESTING=ON"; else CM_EXTRA="-DGME_BUILD_EXAMPLES=OFF -DGME_BUILD_TESTING=OFF"; fi
BD="$OUT/cmake"
rm -rf "$BD"
log "configure libgme (pinned flags, default YM2612 core Nuked)"
cmake -S "$SRC" -B "$BD" -G Ninja -DCMAKE_BUILD_TYPE=RelWithDebInfo \
  -DCMAKE_C_COMPILER="$CC" -DCMAKE_CXX_COMPILER="$CXX" \
  -DCMAKE_C_FLAGS_RELWITHDEBINFO="$LIBFLAGS" -DCMAKE_CXX_FLAGS_RELWITHDEBINFO="$LIBFLAGS" \
  -DGME_BUILD_SHARED=OFF -DGME_BUILD_STATIC=ON -DGME_ZLIB=ON $CM_EXTRA \
  -DCMAKE_PREFIX_PATH="$ZP" ${CMAKE_EXTRA:-} >"$OUT/configure.log" 2>&1
T0=$(date +%s.%N)
if [ "$FLAVOUR" = upstream-cov ]; then
  $PIN ninja -C "$BD" -j"$JOBS" gme_static demo demo_mem demo_multi >"$OUT/build.log" 2>&1
else
  $PIN ninja -C "$BD" -j"$JOBS" gme_static >"$OUT/build.log" 2>&1
fi
T1=$(date +%s.%N)
BT=$(awk "BEGIN{printf \"%.1f\", $T1-$T0}")
# Guard from the spec: the library must really have zlib support.
if ! ninja -C "$BD" -t commands gme_static | grep 'Data_Reader.cpp' | grep -q HAVE_ZLIB_H; then
  echo "ERROR: HAVE_ZLIB_H missing from Data_Reader.cpp compile flags: VGZ support would be silently off" >&2; exit 1
fi
log "libgme built in ${BT}s on cores $CORE_RANGE (load $(cut -d' ' -f1 /proc/loadavg)); HAVE_ZLIB_H ok"
mkdir -p "$ROOT/logs"
echo "$(date -Is),$TAG,$FLAVOUR,$BT,$(cut -d' ' -f1 /proc/loadavg)" >> "$ROOT/logs/build_times.csv"
mkdir -p "$OUT/lib" "$OUT/bin"
cp "$BD/gme/libgme.a" "$OUT/lib/"; cp "$ZP/lib/libz.a" "$OUT/lib/"
[ "$FLAVOUR" = upstream-cov ] && exit 0

# ---- harnesses
FORMATS="ay gbs gym hes kss nsf nsfe sap sp2 spc vgm vgz"
declare -a JOBLIST=()
for f in $FORMATS; do
  # Older revisions lack some formats (tag 0.6.5 has no SNES sp2 loader: gme_sp2_type was added before 0.6.6); skip those harnesses.
  grep -q "gme_${f}_type" "$SRC/gme/gme.h" || { echo "[build] $REV has no gme_${f}_type: harness fuzz_$f skipped"; continue; }
  JOBLIST+=("fuzz_$f:fuzz_format.cc:-DFMT=$(echo $f | tr a-z A-Z)")
done
for src in "$ROOT"/fuzz/fuzz_*.cc; do
  b=$(basename "$src" .cc); [ "$b" = fuzz_format ] && continue
  JOBLIST+=("$b:$b.cc:")
done
case "$FLAVOUR" in
  fuzz|fuzz-nocmp)  HFLAGS="-O2 -g -DNDEBUG -fno-omit-frame-pointer -fsanitize=address,undefined,fuzzer -fno-sanitize-recover=undefined"; LINK="$OUT/lib/libgme.a $OUT/lib/libz.a";;
  cov)   HFLAGS="-O1 -g -DNDEBUG -fsanitize=fuzzer -fprofile-instr-generate"; LINK="-Wl,--whole-archive $OUT/lib/libgme.a -Wl,--no-whole-archive $OUT/lib/libz.a";;
  plain) HFLAGS="-O2 -g -DNDEBUG"; LINK="$ROOT/fuzz/replay_main.cc $OUT/lib/libgme.a $OUT/lib/libz.a";;
  asan)  HFLAGS="-O2 -g -DNDEBUG -fno-omit-frame-pointer -fsanitize=address"; LINK="$ROOT/fuzz/replay_main.cc $OUT/lib/libgme.a $OUT/lib/libz.a";;
esac
# Valid seed files compiled into the harnesses that need a loaded music file next to their input (fuzz_m3u, fuzz_control). Generated
# header: for every entry `seed_<name>[]` and `seed_<name>_len`. fuzz_m3u uses nsf_tracks3; fuzz_control picks one per file type.
"$PY" - "$ROOT" > "$OUT/seed_embed.h" <<'PYEOF'
import os, sys
root = sys.argv[1]
SEEDS = [("nsf_tracks3", "nsf/tracks3.bin"), ("nsf", "nsf/allchips.bin"), ("nsfe", "nsfe/chips.bin"), ("gbs", "gbs/basic.bin"),
         ("ay", "ay/tracks2.bin"), ("hes", "hes/basic.bin"), ("kss", "kss/msx.bin"), ("sap", "sap/stereo.bin"),
         ("gym", "gym/basic.bin"), ("spc", "spc/basic.bin"), ("vgm", "vgm/genesis.bin")]
print("// generated by scripts/build.sh from seeds/")
for name, rel in SEEDS:
    d = open(os.path.join(root, "seeds", rel), "rb").read()
    print(f"static const unsigned char seed_{name}[] = {{" + ",".join(str(b) for b in d) + "};")
    print(f"static const unsigned long seed_{name}_len = {len(d)};")
PYEOF
compile_one() {
  IFS=: read -r name file defs <<<"$1"
  if [ -n "$ONLY" ] && ! grep -qw "$name" <<<"$ONLY"; then return 0; fi
  # shellcheck disable=SC2086
  "$CXX" -std=c++17 $HFLAGS $defs -I"$SRC" -I"$ROOT/fuzz" -I"$OUT" "$ROOT/fuzz/$file" $LINK -o "$OUT/bin/$name" 2>"$OUT/bin/$name.err" \
    && rm -f "$OUT/bin/$name.err" || { echo "FAILED: $name (see $OUT/bin/$name.err)" >&2; return 1; }
}
export -f compile_one; export CXX HFLAGS LINK OUT SRC ROOT ONLY
log "harnesses: $(printf '%s\n' "${JOBLIST[@]}" | cut -d: -f1 | tr '\n' ' ')"
printf '%s\n' "${JOBLIST[@]}" | $PIN xargs -P "$JOBS" -I{} bash -c 'compile_one "$@"' _ {}
if [ "$FLAVOUR" = fuzz ]; then   # long-play replay (fuzz/longplay.cc): same sanitizers, no libFuzzer
  "$CXX" -std=c++17 -O1 -g -fsanitize=address,undefined -fno-sanitize-recover=undefined -I"$SRC" -I"$ROOT/fuzz" \
    "$ROOT/fuzz/longplay.cc" $LINK -o "$OUT/bin/longplay"
fi
if [ "$FLAVOUR" = plain ]; then  # long-play replay at native speed: tells a slow input (finishes) from a hang when the sanitizer build hits its time limit (SPEC 5.7 step 7)
  "$CXX" -std=c++17 -O2 -g -DNDEBUG -I"$SRC" -I"$ROOT/fuzz" "$ROOT/fuzz/longplay.cc" "$OUT/lib/libgme.a" "$OUT/lib/libz.a" -o "$OUT/bin/longplay"
fi
if [ "$FLAVOUR" = fuzz ]; then   # seed validator (ASan+UBSan, no libFuzzer): used by tests/test_seeds.py
  "$CXX" -std=c++17 -O1 -g -fsanitize=address,undefined -fno-sanitize-recover=undefined -I"$SRC" \
    "$ROOT/fuzz/seed_check.cc" $LINK -o "$OUT/bin/seed_check"
fi
log "done -> $OUT/bin"
