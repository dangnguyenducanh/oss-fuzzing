# OSS-Fuzz image for game-music-emu (libgme). Built from the OSS-Fuzz base image; clones the library at the commit all my
# numbers refer to, plus zlib (VGZ support), and copies the harnesses, seeds and dictionaries of this repository.
#   docker build -t oss-fuzzing-gme oss-fuzz/projects/game-music-emu
# scripts/ossfuzz_check.sh builds it, runs `compile` and replays every target.
FROM gcr.io/oss-fuzz-base/base-builder:ubuntu-24-04
RUN git clone https://github.com/libgme/game-music-emu.git $SRC/game-music-emu \
 && git -C $SRC/game-music-emu checkout 579fc3b64ae20fe3c1adbd4561c44c9f222136b9
# zlib 1.3.1 (tag v1.3.1 = this commit), built from source in build.sh with the sanitizer flags so a bug in how libgme uses it is visible.
RUN git clone https://github.com/madler/zlib.git $SRC/zlib \
 && git -C $SRC/zlib checkout 51b7f2abdade71cd9bb0e7a373ef2610ec6f9daf
WORKDIR $SRC/game-music-emu
COPY build.sh $SRC/build.sh
COPY targets.csv gen_seed_embed.py ubsan.ignorelist $SRC/harness/
COPY fuzz $SRC/harness/fuzz
COPY seeds $SRC/harness/seeds
COPY dict $SRC/harness/dict
