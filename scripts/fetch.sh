#!/usr/bin/env bash
# Fetch and pin every external input. Idempotent: re-running changes nothing if the pins hold.
#   data/gme-src    game-music-emu at GME_COMMIT (fuzz target)
#   data/gme-0.6.5  tag GME_BASE_TAG   (rediscovery benchmark, step 2)
#   data/gme-0.6.6  tag GME_FIXED_TAG  (novelty check, step 3)
#   data/zlib-src   zlib ZLIB_VERSION, sha256 verified
set -euo pipefail
. "$(dirname "$0")/env.sh"
mkdir -p "$DATA"

if [ ! -d "$DATA/gme-src/.git" ]; then
  git clone --quiet "$GME_URL" "$DATA/gme-src"
fi
git -C "$DATA/gme-src" cat-file -e "$GME_COMMIT^{commit}" 2>/dev/null || git -C "$DATA/gme-src" fetch --quiet --tags origin
git -C "$DATA/gme-src" checkout --quiet --detach "$GME_COMMIT"
[ "$(git -C "$DATA/gme-src" rev-parse HEAD)" = "$GME_COMMIT" ] || { echo "pin mismatch for gme-src" >&2; exit 1; }

# Extra revisions are git worktrees of the same clone (no second download, 1 MB each).
for pair in "$GME_BASE_TAG:$GME_BASE_COMMIT" "$GME_FIXED_TAG:$GME_FIXED_COMMIT"; do
  tag="${pair%%:*}"; commit="${pair##*:}"; dir="$DATA/gme-$tag"
  [ -e "$dir" ] || git -C "$DATA/gme-src" worktree add --quiet --detach "$dir" "$commit"
  [ "$(git -C "$dir" rev-parse HEAD)" = "$commit" ] || { echo "pin mismatch for $tag (tag moved?)" >&2; exit 1; }
done

if [ ! -f "$DATA/zlib-$ZLIB_VERSION.tar.gz" ]; then
  curl -fsSL -o "$DATA/zlib-$ZLIB_VERSION.tar.gz" "$ZLIB_URL"
fi
echo "$ZLIB_SHA256  $DATA/zlib-$ZLIB_VERSION.tar.gz" | sha256sum -c --quiet -
if [ ! -d "$DATA/zlib-src" ]; then
  mkdir -p "$DATA/zlib-src" && tar -xzf "$DATA/zlib-$ZLIB_VERSION.tar.gz" -C "$DATA/zlib-src" --strip-components=1
fi
echo "fetch ok: gme $(git -C "$DATA/gme-src" rev-parse --short HEAD), zlib $ZLIB_VERSION"
