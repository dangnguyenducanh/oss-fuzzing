#!/usr/bin/env bash
# Build the OSS-Fuzz project in its own image and replay every target. Acceptance check of the integration (never submits anything).
#   scripts/ossfuzz_check.sh [SANITIZER ...]       default: address undefined
# For each sanitizer: `compile` in the project image (what OSS-Fuzz runs), then `run_fuzzer <target>` in the OSS-Fuzz
# runner image (-runs=0 over the target's seed zip, dictionary and .options. Writes results/ossfuzz_check.csv (one row per target and
# sanitizer: seed files, exit code of the seed replay, runs), results/ossfuzz_summary.csv (counts of the mutated runs by outcome) and
# the CPU of the containers into the ledger. Containers, images and the
# output directory are named oss-fuzzing-*; the script removes the containers, `scripts/ossfuzz_check.sh --clean` the images.
# Docker: legacy builder because BuildKit ignores --cpuset-cpus (PROGRESS decision 27); cores 8-12 and 4 GB.
set -uo pipefail
. "$(dirname "$0")/env.sh"
BUILDER=gcr.io/oss-fuzz-base/base-builder:ubuntu-24-04
RUNNER=gcr.io/oss-fuzz-base/base-runner:ubuntu-24-04
IMG=oss-fuzzing-gme
if [ "${1:-}" = --clean ]; then docker rm -f oss-fuzzing-compile oss-fuzzing-replay >/dev/null 2>&1; docker rmi "$IMG" "$BUILDER" "$RUNNER" 2>&1 | tail -3; exit 0; fi
SANS="${*:-address undefined}"
PROJ="$ROOT/oss-fuzz/projects/game-music-emu"
"$PY" "$ROOT/scripts/ossfuzz_sync.py" --check || { echo "project copy is stale: run scripts/ossfuzz_sync.py" >&2; exit 1; }
mkdir -p "$ROOT/logs" "$DATA/ossfuzz" "$ROOT/results"
CSV="$ROOT/results/ossfuzz_check.csv"; echo "sanitizer,target,seed_files,seed_replay_exit,seed_replay_runs" > "$CSV"
SUM="$ROOT/results/ossfuzz_summary.csv"; echo "sanitizer,targets,mutated_runs_clean,mutated_runs_library_crash,mutated_runs_other_failure" > "$SUM"
DOCKER_BUILDKIT=0 docker build -q --cpuset-cpus "$CORE_RANGE" --memory 4g -t "$IMG" "$PROJ" >/dev/null || exit 1
rc_all=0
for san in $SANS; do
  OUTD="$DATA/ossfuzz/out-$san"; rm -rf "$OUTD"; mkdir -p "$OUTD"
  docker rm -f oss-fuzzing-compile >/dev/null 2>&1
  # `compile` runs as root and needs the OSS-Fuzz environment variables the helper script would set. The container's own cgroup
  # file gives the CPU it used (read before it exits).
  docker run --name oss-fuzzing-compile --cpuset-cpus "$CORE_RANGE" --memory 4g \
    -e FUZZING_ENGINE=libfuzzer -e SANITIZER="$san" -e ARCHITECTURE=x86_64 -e FUZZING_LANGUAGE=c++ -e HELPER=True \
    --entrypoint bash "$IMG" -c 'compile; rc=$?; grep -E "^(user|system)_usec" /sys/fs/cgroup/cpu.stat > /tmp/cpu.txt; exit $rc' \
    > "$ROOT/logs/ossfuzz-compile-$san.log" 2>&1
  rc=$?
  docker cp oss-fuzzing-compile:/tmp/cpu.txt "$OUTD/cpu.txt" 2>/dev/null
  if [ $rc -ne 0 ]; then echo "compile failed for $san (exit $rc); see logs/ossfuzz-compile-$san.log" >&2; rc_all=1; docker rm -f oss-fuzzing-compile >/dev/null; continue; fi
  docker cp oss-fuzzing-compile:/out/. "$OUTD" && docker rm -f oss-fuzzing-compile >/dev/null
  # Replay in the runner image: run_fuzzer unpacks <target>_seed_corpus.zip, picks <target>.dict and <target>.options itself.
  # Phase 1, -runs=0: every seed file once. The seeds are valid files, so a target that fails here is a build or harness fault.
  # Phase 2, -runs=100 -seed=1: 100 mutated runs. A crash here is a library bug the campaign already knows (the fuzz-forward builds
  # of the campaign existed to get past them), so it is classified, not hidden: DETAIL says whether the top stack frame is inside
  # libgme (a library bug) or in a harness or elsewhere (a harness fault).
  docker rm -f oss-fuzzing-replay >/dev/null 2>&1
  docker run --name oss-fuzzing-replay --cpuset-cpus "$CORE_RANGE" --memory 4g -v "$OUTD:/out:ro" -e RUN_FUZZER_MODE=batch \
    -e FUZZING_ENGINE=libfuzzer -e SANITIZER="$san" -e ARCHITECTURE=x86_64 -e FUZZING_LANGUAGE=c++ -e HELPER=True \
    --entrypoint bash "$RUNNER" -c '
      for t in $(ls /out | grep -E "^fuzz_[a-z0-9_]+$" | sort); do
        n=$(unzip -l /out/${t}_seed_corpus.zip | tail -1 | awk "{print \$2}")
        timeout 600 run_fuzzer $t -runs=0 > /tmp/$t.0.log 2>&1; r0=$?
        d0=$(grep -oE "Done [0-9]+ runs" /tmp/$t.0.log | tail -1 | grep -oE "[0-9]+")
        echo "SEED,$t,$n,$r0,${d0:-0}"
        timeout 600 run_fuzzer $t -runs=100 -seed=1 > /tmp/$t.1.log 2>&1; r1=$?
        d1=$(grep -oE "Done [0-9]+ runs" /tmp/$t.1.log | tail -1 | grep -oE "[0-9]+")
        kind=$(grep -oE "(ERROR: Address""Sanitizer: [a-z-]+|runtime erro[r]: [a-z ]+|ERROR: libFuzzer: [a-z-]+)" /tmp/$t.1.log | head -1 | tr "," ";")
        top=$(grep -m1 -E "^ +#[0-9]+ " /tmp/$t.1.log | grep -oE "/src/[^ :]+" | head -1)
        case "$top" in */game-music-emu/gme/*|*/zlib/*) where=library;; */harness/*) where=harness;; *) where=${top:+other};; esac
        echo "MUT,$t,$r1,${d1:-0},${kind:--},${where:--}"
      done
      grep -E "^(user|system)_usec" /sys/fs/cgroup/cpu.stat | sed "s/^/CPU,/"' \
    > "$DATA/ossfuzz/replay-$san.txt" 2> "$ROOT/logs/ossfuzz-replay-$san.err"
  docker rm -f oss-fuzzing-replay >/dev/null
  # public: per-target seed replay (valid inputs only); the mutated runs go to private/ (per-target crash facts are private, decision 37)
  grep '^SEED' "$DATA/ossfuzz/replay-$san.txt" | sed "s/^SEED,/$san,/" >> "$CSV"
  mkdir -p "$ROOT/private/ossfuzz"; { echo "target,exit_code,runs_done,kind,where"; grep '^MUT' "$DATA/ossfuzz/replay-$san.txt" | cut -d, -f2-; } > "$ROOT/private/ossfuzz/mutated-$san.csv"
  awk -F, -v san="$san" 'NR>1 {n++; if ($2==0) ok++; else if ($5=="library") lib++; else oth++} END {print san "," n "," ok+0 "," lib+0 "," oth+0}' "$ROOT/private/ossfuzz/mutated-$san.csv" >> "$SUM"
  cpu=$(cat "$OUTD/cpu.txt" "$DATA/ossfuzz/replay-$san.txt" 2>/dev/null | grep -E "^(CPU,)?(user|system)_usec" | sed 's/^CPU,//' | awk '{s+=$2} END{printf "%.1f", s/1e6}')
  "$PY" "$ROOT/scripts/run_queue.py" --add-manual "ossfuzz-$san" ossfuzz "$cpu" "docker: compile of 18 targets and run_fuzzer -runs=100 on each (cgroup cpu.stat of both containers)"
done
bad=$(awk -F, 'NR>1 && $4!=0' "$CSV" | wc -l); rows=$(($(wc -l < "$CSV")-1))
echo "ossfuzz check: $rows targets replayed, $bad with a failing seed replay"; cat "$SUM"
[ "$bad" -eq 0 ] && [ $rc_all -eq 0 ] && ! awk -F, 'NR>1 && $5>0 {f=1} END{exit !f}' "$SUM"
