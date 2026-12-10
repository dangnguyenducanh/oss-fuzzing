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
taskset -c "$first" data/build/head/fuzz/bin/fuzz_nsf -max_total_time=30 -timeout=10 -rss_limit_mb=2048 \
  -dict=dict/nsf.dict -artifact_prefix=/tmp/art/ -print_final_stats=1 /tmp/corp seeds/nsf 2>&1 | tail -12
if ls /tmp/art | grep -q .; then echo "smoke: crash artifact produced"; exit 1; fi
echo "smoke ok: 30 s of fuzz_nsf, no finding"
