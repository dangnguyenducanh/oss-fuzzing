#!/usr/bin/env bash
# bisect_fix.sh HARNESS FILE [BAD_REV=0.6.5] [GOOD_REV=0.6.6]
# Finds the first commit between two revisions where FILE stops crashing HARNESS with the crash key it has on the old revision
# (SPEC 5.8). Used for the known-bug rediscovery experiment: the commits between 0.6.5 and 0.6.6 are public fixes.
# Every step builds the library and ONE harness with the fuzz flavour (about 10 s), then asks triage.py whether the crash state is
# still the same. A commit that does not build is skipped (exit 125). Output: one line "fix_commit=<sha> <subject>" or "no_fix_found".
set -uo pipefail
. "$(dirname "$0")/env.sh"
HARNESS="$1"; FILE="$(readlink -f "$2")"; OLD="${3:-$GME_BASE_TAG}"; NEW="${4:-$GME_FIXED_TAG}"
WT="$DATA/gme-bisect"
[ -d "$WT/.git" ] || [ -f "$WT/.git" ] || git -C "$DATA/gme-src" worktree add --detach "$WT" "$NEW" >/dev/null 2>&1
git -C "$WT" bisect reset >/dev/null 2>&1; git -C "$WT" checkout -q --detach "$NEW"
KEY=$($PY "$ROOT/scripts/triage.py" keyof "$HARNESS" "$FILE" "$OLD")
[ "$KEY" != none ] || { echo "no_crash_on_$OLD"; exit 3; }
STEP="$(mktemp -p "$DATA/tmp" bisect-step.XXXXXX)"
cat > "$STEP" <<STEPEOF
#!/usr/bin/env bash
# exit 0 = still broken (same crash key), 1 = fixed, 125 = cannot build here
cd "$ROOT"
bash scripts/build.sh fuzz --rev bisect --only "$HARNESS" >/dev/null 2>&1 || exit 125
[ -x "$DATA/build/bisect/fuzz/bin/$HARNESS" ] || exit 125
$PY scripts/triage.py probe "$HARNESS" "$FILE" "$KEY" bisect && exit 0 || exit 1
STEPEOF
chmod +x "$STEP"
OUT=$(cd "$WT" && git bisect start --term-new=fixed --term-old=broken "$NEW" "$OLD" >/dev/null && git bisect run "$STEP" 2>&1)
SHA=$(grep -oE '^[0-9a-f]{40} is the first fixed commit' <<<"$OUT" | cut -d' ' -f1)
(cd "$WT" && git bisect reset >/dev/null 2>&1); rm -f "$STEP"
if [ -n "$SHA" ]; then echo "fix_commit=${SHA:0:7} $(git -C "$WT" log -1 --format=%s "$SHA") key=$KEY"; else echo "no_fix_found key=$KEY"; fi
