#!/usr/bin/env bash
# Runs inside the Docker image (see Dockerfile): fetch the pinned sources, build the fuzz flavour, fuzz fuzz_nsf for 30 s.
# build.sh pins to CORE_RANGE from env.sh (host: 8-12). Inside a container the cores are whatever --cpuset-cpus allows,
# so this script rewrites that one line in the container's copy of env.sh to the allowed list.
set -euo pipefail
cd /work
mkdir -p logs
allowed=$(grep Cpus_allowed_list /proc/self/status | cut -f2)
list=$(python3 - "$allowed" <<'PY'
import sys
r = []
for p in sys.argv[1].split(","):
    a, _, b = p.partition("-")
    r += list(range(int(a), int(b or a) + 1))
print(" ".join(map(str, r)))
PY
)
sed -i "s/^CORE_LIST=.*/CORE_LIST=\"$list\"; CORE_RANGE=\"$allowed\"/" scripts/env.sh
bash scripts/fetch.sh
bash scripts/build.sh fuzz
export ASAN_OPTIONS=detect_leaks=0:allocator_may_return_null=1:symbolize=1 UBSAN_OPTIONS=halt_on_error=1:print_stacktrace=1
mkdir -p /tmp/corp /tmp/art
first=${list%% *}
# The library has known crashes (README, findings), so a 30 s run may end with a saved crash input. The smoke test is about the
# environment: the build ran, the fuzzer started, executed inputs and exited either cleanly or with libFuzzer's crash status.
set +e
taskset -c "$first" data/build/head/fuzz/bin/fuzz_nsf -max_total_time=30 -timeout=10 -rss_limit_mb=2048 -seed=1 \
  -dict=dict/nsf.dict -artifact_prefix=/tmp/art/ -print_final_stats=1 /tmp/corp seeds/nsf > /tmp/smoke.log 2>&1
rc=$?
set -e
tail -12 /tmp/smoke.log
units=$(grep -oE "stat::number_of_executed_units: *[0-9]+" /tmp/smoke.log | grep -oE "[0-9]+$" || true)
if [ "$rc" -eq 0 ] && [ -n "$units" ]; then echo "smoke ok: 30 s of fuzz_nsf, $units inputs, no finding"; exit 0; fi
if [ "$rc" -ne 0 ] && ls /tmp/art | grep -q . && [ -n "$units" ]; then echo "smoke ok: fuzz_nsf ran, $units inputs, and saved a crash input (exit $rc), as the known library crashes allow"; exit 0; fi
echo "smoke FAILED (exit $rc)"; exit 1
