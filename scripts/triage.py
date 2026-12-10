#!/usr/bin/env python3
"""Crash triage (SPEC 5.7): parse sanitizer reports, dedupe by crash state, classify, and keep unfixed-bug material private.

  python scripts/triage.py scan RUN JOBPREFIX...   replay every artifact of the jobs whose name starts with a prefix,
                                                   write private/triage/RUN/{artifacts,keys}.csv and results/triage_RUN.csv
  python scripts/triage.py known RUN               replay one input per key on the 0.6.6 build, then on head: "still crashes" decides
                                                   whether a key is an already fixed bug (may be named) or still open (private only)
  python scripts/triage.py minimize RUN            -minimize_crash on one input per crash state (not the already-fixed ones), key checked afterwards
  python scripts/triage.py slow RUN                SPEC 5.7 step 7: replay the timeout and out-of-memory states of RUN on the plain build (native speed, 120 s) and the OOM ones
                                                   with a 4 GB rss limit, write private/triage/RUN/slow.csv (finishes = slow input, does not = hang)
  python scripts/triage.py probe HARNESS FILE KEY REV   exit 0 if FILE crashes the build of REV with crash key KEY (used by bisect_fix.sh)
  python scripts/triage.py keyof HARNESS FILE REV       print the crash key of FILE on the build of REV

What goes where. private/triage/ has stack frames, file names and function names (it is gitignored). results/triage_RUN.csv has
only counts by bug class and by arm. Fixed-upstream bugs (the 0.6.5 to 0.6.6 fix commits) are public and may be named in
results/known_bugs.csv; anything that still crashes 0.6.6 or head never leaves private/.

Method, in the order of the steps in SPEC 5.7:
 1. Collect crash-*, oom-*, timeout-* files under private/crashes/<job>/.
 2. Replay each once on the build that produced it. Stage 1 key = report type + access kind + the first raw return addresses (module
    offsets, no symbolizer, so thousands of artifacts replay in seconds). UBSan reports carry file:line themselves.
 3. Replay one artifact per stage-1 group with the symbolizer and take the ClusterFuzz crash state: type + READ/WRITE + the first 3
    frames after dropping sanitizer runtime, libFuzzer, libc, allocator and harness frames, function name only (MAX_CRASH_STATE_FRAMES = 3).
    Groups with the same final key are one crash state. Timeouts and OOMs are keyed by harness (no stack), as ClusterFuzz does.
 4. That representative is replayed 3 times: the key must be identical each time or the group is counted as flaky.
 5. Classify with the table in SPEC 5.7 (class, counts toward K yes/no/review).
Deviation from the spec text, recorded in PROGRESS.md: every artifact is replayed once and one per group three times, not every
artifact three times (an AY run saves 100 artifacts a minute; 3 symbolized replays of each would cost more CPU than the fuzzing).
"""
import argparse
import csv
import glob
import hashlib
import os
import queue
import re
import resource
import shutil
import subprocess
import sys
import threading
import time

import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
E = os.path.expanduser(os.environ.get("E", "~/miniconda3/envs/swecy"))
CORES = [8, 9, 10, 11, 12]
MAX_CRASH_STATE_FRAMES = 3

# ---------------------------------------------------------------- parsing
FRAME_RE = re.compile(r"^\s*#(\d+) 0x[0-9a-f]+ in (.*)$")
RAWFRAME_RE = re.compile(r"^\s*#(\d+) 0x[0-9a-f]+ +\((.+)\+0x([0-9a-f]+)\)")
LOC_RE = re.compile(r"^(.*?)\s+(/\S+?)(?::(\d+))?(?::(\d+))?$")
# Frames that say nothing about the library: sanitizer runtime, libFuzzer, libc, the allocator, the harness. Prefix patterns for
# runtime namespaces, exact names for libc/allocator functions (so a library function called free_cache would be kept).
RUNTIME_PREFIX = ("__asan", "__sanitizer", "__ubsan", "__interceptor", "asan_", "__libc", "__GI_", "fuzzer::", "std::", "__gnu_cxx",
                  "LLVMFuzzer", "operator new", "operator delete", "ExactBuf")
RUNTIME_EXACT = {"_start", "start_thread", "clone", "main", "malloc", "calloc", "realloc", "free", "memcpy", "memmove", "memset", "strlen",
                 "strcmp", "strncmp", "strcpy", "run_type", "play_pass", "info_pass"}
RUNTIME_FILE_RE = re.compile(r"(compiler-rt|/oss-fuzzing/fuzz/|/zlib-src/)")


def strip_args(func):
    """Function name without arguments or template tail: 'A::b(int, short*) const' -> 'A::b'."""
    depth, out = 0, []
    for ch in func:
        if ch == "(" and depth == 0:
            break
        out.append(ch)
    return "".join(out).strip()


def parse_frame(line):
    """('func', 'file or ""', line number or 0) from a symbolized frame line, or None."""
    m = FRAME_RE.match(line)
    if not m:
        return None
    rest = m.group(2).strip()
    mm = LOC_RE.match(rest)
    if mm:
        return strip_args(mm.group(1)), mm.group(2), int(mm.group(3) or 0)
    return strip_args(re.sub(r"\s*\(.*\)$", "", rest)), "", 0


def first_stack(text):
    """Frame lines of the first stack block that follows the ERROR/runtime error line (the crashing stack, not the alloc/free stacks)."""
    lines = text.splitlines()
    start = None
    for i, ln in enumerate(lines):
        if "ERROR: AddressSanitizer" in ln or "runtime error:" in ln:
            start = i + 1
            break
    if start is None:
        return []
    out, seen = [], False
    for ln in lines[start:]:
        if FRAME_RE.match(ln) or RAWFRAME_RE.match(ln):
            out.append(ln)
            seen = True
        elif seen and not ln.strip():
            break
        elif seen and not (ln.startswith("    ") or ln.startswith("  ")):
            break
    return out


def parse_report(text):
    """Returns dict(kind, type, access, size, frames, rawframes, ub_loc, ub_msg) for one replay's stderr.
    kind: 'asan' | 'ubsan' | 'timeout' | 'oom' | 'leak' | 'none'."""
    r = dict(kind="none", type="", access="", size=0, frames=[], rawframes=[], ub_loc="", ub_msg="")
    if re.search(r"ERROR: libFuzzer: timeout", text):
        r.update(kind="timeout", type="timeout")
        return r
    if re.search(r"ERROR: libFuzzer: out-of-memory|out-of-memory \(|ERROR: AddressSanitizer: (allocation-size-too-big|requested allocation size|allocator is out of memory|out of memory)", text):
        r.update(kind="oom", type="out-of-memory")
        return r
    m = re.search(r"ERROR: AddressSanitizer: (\S+)", text)
    if m:
        r.update(kind="asan", type=m.group(1))
        a = re.search(r"^(READ|WRITE) of size (\d+)", text, re.M)
        if a:
            r.update(access=a.group(1), size=int(a.group(2)))
        stack = first_stack(text)
        r["frames"] = [f for f in map(parse_frame, stack) if f]
        r["rawframes"] = [f"{os.path.basename(m2.group(2))}+{m2.group(3)}" for m2 in map(RAWFRAME_RE.match, stack) if m2]
        return r
    m = re.search(r"^(.*?):(\d+):(\d+): runtime error: (.*)$", text, re.M)
    if m:
        msg = m.group(4)
        r.update(kind="ubsan", type=ub_type(msg), ub_loc=f"{os.path.basename(m.group(1))}:{m.group(2)}", ub_msg=re.sub(r"-?\d+(\.\d+)?", "N", msg))
        r["frames"] = [f for f in map(parse_frame, first_stack(text)) if f]
        return r
    if re.search(r"ERROR: LeakSanitizer", text):
        r.update(kind="leak", type="leak")
    return r


def ub_type(msg):
    """UBSan message to a short type name."""
    table = [("shift exponent", "shift-exponent"), ("left shift of", "shift-base"), ("out of bounds for type", "index-out-of-bounds"),
             ("not a valid value for type 'bool'", "invalid-bool"), ("not a valid value for type", "invalid-enum"),
             ("signed integer overflow", "signed-integer-overflow"), ("outside the range of representable", "float-cast-overflow"),
             ("pointer index expression with base", "pointer-overflow"), ("applying non-zero offset", "pointer-overflow"),
             ("applying zero offset to null", "pointer-overflow"), ("null pointer passed as argument", "nonnull-argument"),
             ("load of null pointer", "null-load"), ("store to null pointer", "null-store"), ("member access within null", "null-load"),
             ("member call on null", "null-load"), ("misaligned address", "misaligned"), ("division by zero", "division-by-zero"),
             ("object-size", "object-size"), ("call to function", "function-type"), ("negation of", "signed-integer-overflow"),
             ("implicit conversion", "implicit-conversion")]
    for needle, name in table:
        if needle in msg:
            return name
    return "ubsan-other"


def interesting_frames(frames):
    """Frames that belong to the library: drop sanitizer runtime, libFuzzer, libc, allocator and harness frames."""
    return [f for f in frames if not f[0].startswith(RUNTIME_PREFIX) and f[0] not in RUNTIME_EXACT and not RUNTIME_FILE_RE.search(f[1])]


def crash_key(rep, harness):
    """ClusterFuzz-style crash state: sha1(type|access|f1|f2|f3)[:12]. Timeouts and OOMs use the harness instead of the stack.
    Returns (key, fine_key); fine_key adds file:line of the first frame, to show where two keys with equal names differ."""
    if rep["kind"] in ("timeout", "oom"):
        k = hashlib.sha1(f"{rep['type']}|{harness}".encode()).hexdigest()[:12]
        return k, k
    fr = interesting_frames(rep["frames"])[:MAX_CRASH_STATE_FRAMES]
    names = "|".join(f[0] for f in fr)
    key = hashlib.sha1(f"{rep['type']}|{rep['access']}|{names}".encode()).hexdigest()[:12]
    fine = hashlib.sha1((f"{rep['type']}|{rep['access']}|" + "|".join(f"{f[0]}@{os.path.basename(f[1])}:{f[2]}" for f in fr)).encode()).hexdigest()[:12]
    if rep["kind"] == "ubsan":    # the report line itself names the location; keep it when the stack is empty
        key = hashlib.sha1(f"{rep['type']}|{rep['ub_loc']}|{names}".encode()).hexdigest()[:12]
    return key, fine


def stage1_key(rep, harness):
    """Cheap grouping from an unsymbolized replay: type, access and the first raw frame offsets (or the UB location)."""
    if rep["kind"] in ("timeout", "oom"):
        return f"{rep['type']}|{harness}"
    if rep["kind"] == "ubsan":
        return f"ubsan|{rep['type']}|{rep['ub_loc']}"
    return f"{rep['type']}|{rep['access']}|" + ",".join(rep["rawframes"][:6])


# ---------------------------------------------------------------- classification (SPEC 5.7 step 6)
def classify(rep):
    """(class, counts toward K): 'yes' | 'no' | 'review' (null/wild dereference: a plain missing-NULL-check DoS is listed separately)."""
    t, acc = rep["type"], rep["access"]
    if rep["kind"] == "asan":
        if t in ("heap-buffer-overflow", "stack-buffer-overflow", "global-buffer-overflow", "dynamic-stack-buffer-overflow", "container-overflow"):
            return ("oob-write" if acc == "WRITE" else "oob-read"), "yes"
        if t in ("heap-use-after-free", "stack-use-after-return", "stack-use-after-scope", "double-free", "attempting", "bad-free",
                 "alloc-dealloc-mismatch", "use-after-poison", "invalid-free"):
            return "lifetime", "yes"
        if t in ("negative-size-param", "memcpy-param-overlap", "strcpy-param-overlap"):
            return "invalid-size-or-overlap", "yes"
        if t == "SEGV":
            return "null-or-wild-deref", "review"
        if t in ("allocation-size-too-big", "requested", "out-of-memory"):
            return "unbounded-allocation", "no"
        if t == "stack-overflow":
            return "stack-exhaustion", "no"
        return "asan-other", "review"
    if rep["kind"] == "ubsan":
        if t in ("index-out-of-bounds", "pointer-overflow", "object-size", "null-load", "null-store"):
            return "ub-with-memory-effect", "yes"
        return "ub-non-memory", "no"
    if rep["kind"] == "oom":
        return "unbounded-allocation", "no"
    if rep["kind"] == "timeout":
        return "slow-or-hang", "no"
    if rep["kind"] == "leak":
        return "leak", "no"
    return "no-report", "no"


# ---------------------------------------------------------------- replay
def sanitizer_env(symbolize):
    return dict(os.environ, CUDA_VISIBLE_DEVICES="", FUZZ_NO_CLAMP=os.environ.get("FUZZ_NO_CLAMP", ""),
                ASAN_OPTIONS=f"detect_leaks=0:allocator_may_return_null=1:malloc_context_size=30:detect_stack_use_after_return=1:symbolize={int(symbolize)}",
                UBSAN_OPTIONS="print_stacktrace=1:halt_on_error=1", ASAN_SYMBOLIZER_PATH=os.path.join(E, "bin", "llvm-symbolizer"))


def binary(rev, harness, flavour="fuzz"):
    return os.path.join(ROOT, "data", "build", rev, flavour, "bin", harness)


def replay(rev, harness, path, core, symbolize=False, timeout_s=20, flavour="fuzz"):
    """Run one file through the harness once; returns (parsed report, exit code)."""
    cmd = ["taskset", "-c", str(core), binary(rev, harness, flavour), "-runs=1", f"-timeout={timeout_s}", "-rss_limit_mb=2048",
           "-malloc_limit_mb=1024", path]
    p = subprocess.run(cmd, capture_output=True, text=True, errors="replace", env=sanitizer_env(symbolize), timeout=timeout_s * 4 + 60)
    return parse_report(p.stderr), p.returncode


def load_jobs():
    jobs = {}
    for f in glob.glob(os.path.join(ROOT, "scripts", "jobs", "*.yaml")):
        data = yaml.safe_load(open(f))
        if not isinstance(data, list):      # harnesses.yaml is a mapping of per-harness settings, not a job list
            continue
        for j in data:
            jobs[j["name"]] = j
    return jobs


def sha1_file(p):
    return hashlib.sha1(open(p, "rb").read()).hexdigest()


def seed_hashes():
    return {sha1_file(p) for p in glob.glob(os.path.join(ROOT, "seeds", "*", "*"))}


def run_parallel(items, fn):
    """Apply fn(item, core) over items on the project's five cores, one worker per core."""
    q = queue.Queue()
    for it in items:
        q.put(it)
    out, lock = [], threading.Lock()

    def worker(core):
        while True:
            try:
                it = q.get_nowait()
            except queue.Empty:
                return
            res = fn(it, core)
            with lock:
                out.append(res)
    ts = [threading.Thread(target=worker, args=(c,)) for c in CORES]
    [t.start() for t in ts]
    [t.join() for t in ts]
    return out


def account_cpu(label, ru0):
    """Ledger row for CPU used by the replays (RUSAGE_CHILDREN delta, user+sys). Every replay counts against the cap."""
    ru1 = resource.getrusage(resource.RUSAGE_CHILDREN)
    cpu = (ru1.ru_utime - ru0.ru_utime) + (ru1.ru_stime - ru0.ru_stime)
    import run_queue
    run_queue.add_manual(label, "triage", f"{cpu:.1f}", "triage replays, measured with getrusage(RUSAGE_CHILDREN)")
    print(f"triage CPU: {cpu:.1f} s ({cpu / 3600:.4f} CPU-h) added to the ledger")


# ---------------------------------------------------------------- scan
def scan(run, prefixes, cap_slow=3):
    ru0 = resource.getrusage(resource.RUSAGE_CHILDREN)
    jobs = load_jobs()
    seeds = seed_hashes()
    items = []
    for jobname in sorted(os.listdir(os.path.join(ROOT, "private", "crashes"))):
        if not any(jobname.startswith(p) for p in prefixes) or jobname not in jobs:
            continue
        j = jobs[jobname]
        per_kind = {}
        for f in sorted(os.listdir(os.path.join(ROOT, "private", "crashes", jobname))):
            kind = f.split("-")[0]
            if kind not in ("crash", "timeout", "oom", "slow", "leak"):
                continue
            per_kind[kind] = per_kind.get(kind, 0) + 1
            items.append(dict(job=jobname, harness=j["harness"], rev=j.get("rev", "head"), flavour=j.get("flavour", "fuzz"), arm=j.get("arm", ""),
                              repn=j.get("rep", 1), file=f, kindname=kind, path=os.path.join(ROOT, "private", "crashes", jobname, f),
                              replay=(kind == "crash" or per_kind[kind] <= cap_slow)))
    print(f"{len(items)} artifacts in {len(set(i['job'] for i in items))} jobs")

    def stage1(it, core):
        it = dict(it, is_seed=sha1_file(it["path"]) in seeds, size=os.path.getsize(it["path"]))
        if not it["replay"]:                       # timeouts/OOMs beyond the cap: counted, not replayed (each costs up to the timeout)
            return dict(it, rep=None, s1="unreplayed|" + it["kindname"] + "|" + it["harness"], exit=-1)
        rep, rc = replay(it["rev"], it["harness"], it["path"], core, symbolize=False, flavour=it["flavour"])
        return dict(it, rep=rep, s1=stage1_key(rep, it["harness"]), exit=rc)
    res = run_parallel(items, stage1)
    # group, then one symbolized replay x3 per group
    groups = {}
    for r in res:
        groups.setdefault((r["rev"], r["harness"], r["s1"]), []).append(r)
    print(f"{len(groups)} stage-1 groups")

    def stage2(gk, core):
        rev, harness, s1 = gk
        rep0 = sorted(groups[gk], key=lambda x: (x["size"], x["file"]))[0]
        if rep0["rep"] is None:
            kind = rep0["kindname"]
            t = "timeout" if kind == "timeout" else "out-of-memory" if kind == "oom" else kind
            return gk, dict(kind="unreplayed", type=t, access="", frames=[], key="-", stable=False, cls="unreplayed", ms="no",
                            replays=0, rep=rep0)
        keys, reps = [], []
        for _ in range(3):
            rp, _rc = replay(rev, harness, rep0["path"], core, symbolize=True, flavour=rep0["flavour"])
            reps.append(rp)
            keys.append(crash_key(rp, harness)[0] if rp["kind"] != "none" else "none")
        rp = reps[0]
        cls, ms = classify(rp)
        key, fine = crash_key(rp, harness)
        return gk, dict(kind=rp["kind"], type=rp["type"], access=rp["access"], frames=interesting_frames(rp["frames"])[:5],
                        key=key, fine=fine, stable=len(set(keys)) == 1 and keys[0] != "none", cls=cls, ms=ms, replays=3, rep=rep0)
    g2 = dict(run_parallel(list(groups), stage2))
    outdir = os.path.join(ROOT, "private", "triage", run)
    os.makedirs(outdir, exist_ok=True)
    with open(os.path.join(outdir, "artifacts.csv"), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["job", "arm", "rep", "harness", "rev", "file", "size", "is_seed", "stage1", "key", "class", "memory_safety", "stable"])
        for r in sorted(res, key=lambda x: (x["job"], x["file"])):
            g = g2[(r["rev"], r["harness"], r["s1"])]
            w.writerow([r["job"], r["arm"], r["repn"], r["harness"], r["rev"], r["file"], r["size"], int(r["is_seed"]), r["s1"], g["key"],
                        g["cls"], g["ms"], int(g["stable"])])
    # per crash state (key), merged across harnesses and jobs
    states = {}
    for gk, g in g2.items():
        k = (g["key"] if g["key"] != "-" else gk[2])
        s = states.setdefault(k, dict(key=g["key"], cls=g["cls"], ms=g["ms"], type=g["type"], access=g["access"], frames=g["frames"],
                                      n=0, jobs=set(), harnesses=set(), arms=set(), seeds=0, rep_path=g["rep"]["path"], rev=g["rep"]["rev"],
                                      harness=g["rep"]["harness"], stable=g["stable"], flavour=g["rep"]["flavour"]))
        for r in groups[gk]:
            s["n"] += 1
            s["jobs"].add(r["job"]); s["harnesses"].add(r["harness"]); s["arms"].add(r["arm"]); s["seeds"] += int(r["is_seed"])
    with open(os.path.join(outdir, "keys.csv"), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["key", "class", "memory_safety", "type", "access", "top_frames", "artifacts", "seed_files", "harnesses", "arms", "stable",
                    "rev", "harness", "representative"])
        for s in sorted(states.values(), key=lambda x: -x["n"]):
            w.writerow([s["key"], s["cls"], s["ms"], s["type"], s["access"], " > ".join(f"{a}@{os.path.basename(b)}:{c}" for a, b, c in s["frames"]), s["n"], s["seeds"],
                        ";".join(sorted(s["harnesses"])), ";".join(sorted(s["arms"])), int(s["stable"]), s["rev"], s["harness"], s["rep_path"]])
    # public counts: class and arm only
    with open(os.path.join(ROOT, "results", f"triage_{run}.csv"), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["arm", "class", "counts_toward_K", "artifacts", "crash_states", "of_which_unmodified_seed_files"])
        rows = {}
        for r in res:
            g = g2[(r["rev"], r["harness"], r["s1"])]
            d = rows.setdefault((r["arm"], g["cls"], g["ms"]), dict(a=0, k=set(), s=0))
            d["a"] += 1; d["k"].add(g["key"] if g["key"] != "-" else r["s1"]); d["s"] += int(r["is_seed"])
        for (arm, cls, ms), d in sorted(rows.items()):
            w.writerow([arm, cls, ms, d["a"], len(d["k"]), d["s"]])
    print(f"{len(states)} crash states -> {outdir}/keys.csv, results/triage_{run}.csv")
    account_cpu(f"triage-{run}", ru0)


# ---------------------------------------------------------------- known bugs (E2) and the bisect probe
def known(run):
    """One representative per crash state replayed on the 0.6.6 build and on head. Output (private): states that no longer crash 0.6.6."""
    ru0 = resource.getrusage(resource.RUSAGE_CHILDREN)
    path = os.path.join(ROOT, "private", "triage", run, "keys.csv")
    rows = [r for r in csv.DictReader(open(path)) if r["class"] not in ("unreplayed", "no-report")]
    def one(r, core):
        out = dict(r)
        for rev in ("0.6.6", "head"):
            h = r["harness"]
            if not os.path.exists(binary(rev, h)):
                out[f"crash_{rev}"] = "no-build"
                continue
            rp, _ = replay(rev, h, r["representative"], core, symbolize=True)
            out[f"crash_{rev}"] = (crash_key(rp, h)[0] + ":" + rp["type"]) if rp["kind"] != "none" else "no"
        return out
    res = run_parallel(rows, one)
    with open(os.path.join(ROOT, "private", "triage", run, "known.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, list(res[0].keys()))
        w.writeheader()
        w.writerows(sorted(res, key=lambda x: x["key"]))
    fixed = [r for r in res if r["crash_0.6.6"] == "no"]
    print(f"{len(res)} crash states; {len(fixed)} no longer crash 0.6.6; {sum(1 for r in res if r['crash_head'] != 'no')} still crash head")
    account_cpu(f"known-{run}", ru0)


def minimize(run, max_total_time=120):
    """SPEC 5.7 step 5. For every crash state that still crashes the unpatched head (private/triage/RUN/known.csv), shrink the representative
    with libFuzzer's -minimize_crash=1 (at most 20,000 runs or max_total_time seconds, whichever is first), then replay the result with
    the symbolizer and keep it as the representative only if its crash key is unchanged (else the original stays and the smaller file is saved beside it). Output: private/triage/RUN/min/<key>.bin and minimized.csv.
    Timeouts and OOMs are not minimized here (step 3 handles them with the plain build)."""
    ru0 = resource.getrusage(resource.RUSAGE_CHILDREN)
    base = os.path.join(ROOT, "private", "triage", run)
    os.makedirs(os.path.join(base, "min"), exist_ok=True)
    hy = yaml.safe_load(open(os.path.join(ROOT, "scripts", "jobs", "harnesses.yaml")))
    rows = [r for r in csv.DictReader(open(os.path.join(base, "known.csv")))
            if r["crash_head"] not in ("no", "no-build") and r["class"] not in ("slow-or-hang", "unbounded-allocation", "unreplayed", "no-report", "leak")]

    def one(r, core):
        out = os.path.join(base, "min", r["key"] + ".bin")
        cmd = ["taskset", "-c", str(core), binary(r["rev"], r["harness"]), "-minimize_crash=1", "-runs=20000", f"-max_total_time={max_total_time}",
               f"-max_len={hy[r['harness']]['max_len']}", f"-exact_artifact_path={out}", "-timeout=10", "-rss_limit_mb=2048", "-malloc_limit_mb=1024",
               r["representative"]]
        subprocess.run(cmd, capture_output=True, env=sanitizer_env(False), timeout=max_total_time * 3 + 120)
        if not os.path.exists(out):               # nothing smaller found: keep the original
            shutil.copy(r["representative"], out)
        rp, _ = replay(r["rev"], r["harness"], out, core, symbolize=True)
        k = crash_key(rp, r["harness"])[0] if rp["kind"] != "none" else "none"
        if k != r["key"]:
            # The smaller input crashes in a different place: that is a different crash state, not a minimization of this one. Keep the
            # original as the representative of this key and the smaller file next to it, named by the key it produced.
            os.replace(out, os.path.join(base, "min", f"{r['key']}.other-{k}.bin"))
            shutil.copy(r["representative"], out)
        return dict(key=r["key"], cls=r["class"], harness=r["harness"], size_before=os.path.getsize(r["representative"]),
                    size_after=os.path.getsize(out), key_unchanged=int(k == r["key"]), key_of_smaller_input=k)
    res = run_parallel(rows, one)
    with open(os.path.join(base, "minimized.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, ["key", "cls", "harness", "size_before", "size_after", "key_unchanged", "key_of_smaller_input"])
        w.writeheader()
        w.writerows(sorted(res, key=lambda x: x["key"]))
    print(f"{len(res)} states minimized, {sum(r['key_unchanged'] for r in res)} kept their crash key")
    account_cpu(f"minimize-{run}", ru0)


def slow(run, limit_s=120):
    """SPEC 5.7 step 7. A timeout under ASan+libFuzzer (10 s) is not a hang by itself: ASan makes this emulator about 20x slower. Replay each state's
    representative on the plain build (no instrumentation) with a 120 s limit: finishing = a slow input, with its native running time; not finishing = a hang.
    An out-of-memory state is replayed on the fuzz build with -rss_limit_mb=4096 (and no malloc limit): if it then passes the allocation was the ASan/libFuzzer
    limit, if it still fails the input asks for more than 4 GB. Output (private): private/triage/RUN/slow.csv."""
    ru0 = resource.getrusage(resource.RUSAGE_CHILDREN)
    base = os.path.join(ROOT, "private", "triage", run)
    rows = [r for r in csv.DictReader(open(os.path.join(base, "known.csv"))) if r["class"] in ("slow-or-hang", "unbounded-allocation")]

    def one(r, core):
        h, f = r["harness"], r["representative"]
        out = dict(key=r["key"], cls=r["class"], harness=h, size=os.path.getsize(f))
        t0 = time.time()
        if r["class"] == "slow-or-hang":
            p = None
            try:
                p = subprocess.run(["taskset", "-c", str(core), binary("head", h, "plain"), f], capture_output=True, timeout=limit_s,
                                   env=dict(os.environ, FUZZ_NO_CLAMP=os.environ.get("FUZZ_NO_CLAMP", "")))
                out.update(plain_finished=1, plain_rc=p.returncode)
            except subprocess.TimeoutExpired:
                out.update(plain_finished=0, plain_rc="")
            out["plain_seconds"] = round(time.time() - t0, 2)
        else:
            cmd = ["taskset", "-c", str(core), binary("head", h), "-runs=1", "-timeout=60", "-rss_limit_mb=4096", "-malloc_limit_mb=4096", f]
            p = subprocess.run(cmd, capture_output=True, text=True, errors="replace", env=sanitizer_env(False), timeout=300)
            out.update(rss4g_rc=p.returncode, rss4g_kind=parse_report(p.stderr)["kind"], rss4g_seconds=round(time.time() - t0, 2))
        return out
    res = run_parallel(rows, one)
    keys = ["key", "cls", "harness", "size", "plain_finished", "plain_rc", "plain_seconds", "rss4g_rc", "rss4g_kind", "rss4g_seconds"]
    with open(os.path.join(base, "slow.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, keys)
        w.writeheader()
        w.writerows(sorted(res, key=lambda x: x["key"]))
    print(f"{len(res)} slow or oom states replayed -> {base}/slow.csv")
    account_cpu(f"slow-{run}", ru0)


def keyof(harness, fpath, rev):
    """Print the crash key (or 'none') of one file on the build of REV. bisect_fix.sh takes the key from here."""
    rp, _ = replay(rev, harness, fpath, CORES[0], symbolize=True)
    print(crash_key(rp, harness)[0] if rp["kind"] != "none" else "none")


def probe(harness, fpath, key, rev):
    rp, _ = replay(rev, harness, fpath, CORES[0], symbolize=True)
    sys.exit(0 if rp["kind"] != "none" and crash_key(rp, harness)[0] == key else 1)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("scan"); s.add_argument("run"); s.add_argument("prefixes", nargs="+")
    k = sub.add_parser("known"); k.add_argument("run")
    p = sub.add_parser("probe"); [p.add_argument(x) for x in ("harness", "file", "key", "rev")]
    mn = sub.add_parser("minimize"); mn.add_argument("run")
    sl = sub.add_parser("slow"); sl.add_argument("run")
    kk = sub.add_parser("keyof"); [kk.add_argument(x) for x in ("harness", "file", "rev")]
    a = ap.parse_args()
    if a.cmd == "scan":
        scan(a.run, a.prefixes)
    elif a.cmd == "known":
        known(a.run)
    elif a.cmd == "minimize":
        minimize(a.run)
    elif a.cmd == "slow":
        slow(a.run)
    elif a.cmd == "keyof":
        keyof(a.harness, a.file, a.rev)
    else:
        probe(a.harness, a.file, a.key, a.rev)
