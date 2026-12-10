#!/usr/bin/env python3
"""Run libFuzzer jobs on cores 8-12 only, one job per core, and keep the CPU-hour ledger.

Usage:
  python scripts/run_queue.py scripts/jobs/<file>.yaml      run every job in the file (up to 5 at once)
  python scripts/run_queue.py --ledger                      print the ledger total
  python scripts/run_queue.py --add-manual JOB ARM CPU_S NOTE   account for CPU used outside the queue

A job file is a YAML list of mappings:
  name: unique job name (log/corpus/artifact names derive from it)
  harness: fuzz_nsf ...        (a binary in data/build/<rev>/fuzz/bin)
  rev: head                    (default) or 0.6.5 ...; build dir is data/build/<rev>/<flavour>
  flavour: fuzz                (default) or fuzz-nocmp (library without trace-cmp, throughput experiment)
  arm / rep: labels for the analysis; rep is also the libFuzzer -seed
  cpu_s: CPU budget (user+sys of the whole job, all fork-mode children). The runner sends SIGINT when it is reached, so
         every arm of an experiment gets the same CPU even when another user's process shares the core.
  budget_s: wall-clock limit (libFuzzer -max_total_time). Without cpu_s it is the budget; with cpu_s it is only a safety limit.
         The job is killed at budget_s + 60.
  seeds / dict / max_len: default from scripts/jobs/harnesses.yaml
  corpus: output corpus dir (default data/corpora/<arm>/<rep>/<harness>)
  extra: list of extra libFuzzer flags

CPU-hours are (user+sys) from /usr/bin/time around the pinned job, not wall-clock (SPEC 5.5). A job is refused if the
ledger sum plus its budget would exceed CPU_HARD_CAP_H. For a pinned fork-mode job (user+sys)/wall must be in
0.8..1.05; anything else is flagged in the ledger because it means the accounting (or the pinning) is wrong.
"""
import csv
import os
import re
import shutil
import signal
import subprocess
import sys
import time

import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LEDGER = os.path.join(ROOT, "logs", "cpu_ledger.csv")
FIELDS = ["job", "harness", "arm", "rep", "start", "wall_s", "user_s", "sys_s", "cpu_h", "execs", "load1", "exit", "ratio", "note"]
CORES = [8, 9, 10, 11, 12]           # the project's own cores; nothing else may be used
if os.environ.get("OSSF_CORES"):     # a subset of them, for a second queue that fills cores the first queue no longer uses (never a core outside 8-12)
    CORES = [c for c in map(int, os.environ["OSSF_CORES"].split(",")) if c in CORES]
CAP_H = 38.0                          # versions.env CPU_HARD_CAP_H (the planned limit is 40)
RATIO_OK = (0.8, 1.05)

# symbolize=0: fork mode restarts a child after every finding; symbolizing each report costs more than the run itself on a harness
# that crashes a lot (measured: 8 of 20 CPU-s were sys time on fuzz_gym at 0.6.5). triage.py replays each artifact with symbolize=1.
ENV = {
    "ASAN_OPTIONS": "detect_leaks=0:allocator_may_return_null=1:malloc_context_size=30:detect_stack_use_after_return=1:symbolize=0",
    "UBSAN_OPTIONS": "print_stacktrace=1:halt_on_error=1",
    "CUDA_VISIBLE_DEVICES": "",
}


def load_versions():
    d = {}
    for line in open(os.path.join(ROOT, "versions.env")):
        m = re.match(r"^([A-Z0-9_]+)=(\S+)", line)
        if m:
            d[m.group(1)] = m.group(2)
    return d


def ensure_ledger():
    """The first row is the 0.4 CPU-h feasibility probe from the spec (SPEC 4.5): it counts against the budget."""
    os.makedirs(os.path.dirname(LEDGER), exist_ok=True)
    if not os.path.exists(LEDGER):
        with open(LEDGER, "w", newline="") as f:
            w = csv.DictWriter(f, FIELDS)
            w.writeheader()
            w.writerow(dict(job="spec-probe", harness="probe", arm="probe", rep=0, start="2026-12-10", wall_s="",
                            user_s=1440.0, sys_s=0.0, cpu_h=0.4, execs="", load1="", exit="", ratio="",
                            note="feasibility probe while writing SPEC.md; about 0.4 CPU-h, estimate"))


def ledger_total(path=LEDGER):
    if not os.path.exists(path):
        return 0.0
    return sum(float(r["cpu_h"] or 0) for r in csv.DictReader(open(path)))


def can_start(total_h, reserved_h, budget_s, cap_h=CAP_H):
    """True if starting a job with this budget keeps the ledger under the hard cap."""
    return total_h + reserved_h + budget_s / 3600.0 <= cap_h


def ratio_ok(user_s, sys_s, wall_s):
    r = (user_s + sys_s) / wall_s if wall_s > 0 else 0.0
    return RATIO_OK[0] <= r <= RATIO_OK[1], r


def parse_time_line(text):
    """/usr/bin/time -f 'TIME %e %U %S' -> (wall, user, sys), or None."""
    m = re.search(r"^TIME ([\d.]+) ([\d.]+) ([\d.]+)\s*$", text, re.M)
    return tuple(float(x) for x in m.groups()) if m else None


def parse_execs(text):
    """Fork mode prints cumulative '#N:' progress lines; the last one is the executed-unit count."""
    n = re.findall(r"^#(\d+):", text, re.M)
    return int(n[-1]) if n else 0


def parse_stat(text):
    """/proc/<pid>/stat -> (pgrp, own CPU ticks, ticks of waited-for children). The command name may contain spaces and
    brackets, so split after the last ')'."""
    rest = text[text.rindex(")") + 2:].split()
    pgrp, ut, st, cut, cst = int(rest[2]), int(rest[11]), int(rest[12]), int(rest[13]), int(rest[14])
    return pgrp, ut + st, cut + cst


def group_cpu_s(pgid):
    """CPU seconds (user+sys) used so far by every process of a process group, including children they already waited for.
    In fork mode the driver waits for each child, so finished children are in the driver's cutime; the live child counts itself.
    A live process never double counts a live child (cutime only holds children that were waited for)."""
    tck = os.sysconf("SC_CLK_TCK")
    total = 0
    for d in os.listdir("/proc"):
        if not d.isdigit():
            continue
        try:
            pg, own, kids = parse_stat(open(f"/proc/{d}/stat").read())
        except (OSError, ValueError, IndexError):
            continue                      # the process ended while we looked
        if pg == pgid:
            total += own + kids
    return total / tck


def job_cpu_budget_h(job):
    """What a job reserves against the cap: its CPU budget if it has one, else its wall budget (one pinned core)."""
    return float(job.get("cpu_s", job["budget_s"])) / 3600.0


def build_cmd(job, core, harnesses):
    h = harnesses[job["harness"]]
    rev = job.get("rev", "head")
    binpath = os.path.join(ROOT, "data", "build", rev, job.get("flavour", "fuzz"), "bin", job["harness"])
    art = os.path.join(ROOT, "private", "crashes", job["name"]) + "/"
    corpus = job.get("corpus") or os.path.join(ROOT, "data", "corpora", str(job.get("arm", "x")), str(job.get("rep", 1)), job["harness"])
    seeds = [s for s in job.get("seeds", h["seeds"])]
    # libFuzzer wants directories; a single file entry (arm U uses two upstream files) is copied into a one-job dir.
    stage = []
    for sd in seeds:
        if os.path.isfile(os.path.join(ROOT, sd)):
            d = os.path.join(ROOT, "data", "seedtmp", job["name"])
            os.makedirs(d, exist_ok=True)
            shutil.copy(os.path.join(ROOT, sd), os.path.join(d, os.path.basename(sd)))
            sd = os.path.relpath(d, ROOT)
        if sd not in stage:
            stage.append(sd)
    seeds = stage
    dct = job.get("dict", h.get("dict"))
    cmd = ["taskset", "-c", str(core), "/usr/bin/time", "-f", "TIME %e %U %S", binpath,
           "-fork=1", "-ignore_crashes=1", "-ignore_timeouts=1", "-ignore_ooms=1",
           f"-artifact_prefix={art}", f"-max_total_time={int(job['budget_s'])}", "-timeout=10",
           "-rss_limit_mb=2048", "-malloc_limit_mb=1024", f"-max_len={job.get('max_len', h['max_len'])}",
           "-print_final_stats=1", f"-seed={job.get('rep', 1)}"]
    if dct:
        cmd.append(f"-dict={os.path.join(ROOT, dct)}")
    cmd += job.get("extra", [])
    cmd.append(corpus)
    cmd += [os.path.join(ROOT, s) for s in seeds]
    return cmd, art, corpus


def run(jobs_file):
    ensure_ledger()
    harnesses = yaml.safe_load(open(os.path.join(ROOT, "scripts", "jobs", "harnesses.yaml")))
    jobs = yaml.safe_load(open(jobs_file))
    versions = load_versions()
    cap = float(versions.get("CPU_HARD_CAP_H", CAP_H))
    pending = list(jobs)
    running = {}     # core -> state of the job on that core (process, job, start time, reserved CPU-h, ...)
    os.makedirs(os.path.join(ROOT, "logs", "jobs"), exist_ok=True)
    os.makedirs(os.path.join(ROOT, "data", "tmp"), exist_ok=True)
    while pending or running:
        for core in CORES:
            if core in running or not pending:
                continue
            job = pending[0]
            reserved = sum(r["res"] for r in running.values())
            if not can_start(ledger_total(), reserved, job_cpu_budget_h(job) * 3600, cap):
                print(f"REFUSED {job['name']}: ledger {ledger_total():.2f} h + reserved {reserved:.2f} h + budget would pass the {cap} h cap", flush=True)
                pending.pop(0)
                continue
            pending.pop(0)
            cmd, art, corpus = build_cmd(job, core, harnesses)
            os.makedirs(art, exist_ok=True)
            os.makedirs(corpus, exist_ok=True)
            logf = os.path.join(ROOT, "logs", "jobs", job["name"] + ".log")
            env = dict(os.environ, **ENV, TMPDIR=os.path.join(ROOT, "data", "tmp"),
                       ASAN_SYMBOLIZER_PATH=os.environ.get("LLVM_SYMBOLIZER") or os.path.expanduser(os.environ.get("E", "~/miniconda3/envs/swecy") + "/bin/llvm-symbolizer"))
            env.update({k: str(v) for k, v in job.get("env", {}).items()})
            load1 = open("/proc/loadavg").read().split()[0]
            f = open(logf, "w")
            p = subprocess.Popen(cmd, stdout=f, stderr=subprocess.STDOUT, env=env, cwd=ROOT, start_new_session=True)
            running[core] = dict(p=p, job=job, t0=time.time(), res=job_cpu_budget_h(job), logf=logf, load1=load1,
                                 start=time.strftime("%Y-%m-%dT%H:%M:%S"), stopped=False, last_tl=0.0,
                                 timeline=os.path.join(ROOT, "logs", "jobs", job["name"] + ".cpu"))
            print(f"START {job['name']} on core {core} (load {load1})", flush=True)
        time.sleep(1)
        for core, st in list(running.items()):
            p, job, t0, logf, load1, start = st["p"], st["job"], st["t0"], st["logf"], st["load1"], st["start"]
            if p.poll() is None and "cpu_s" in job:
                cpu = group_cpu_s(p.pid)
                st["last_cpu"] = cpu
                if time.time() - st["last_tl"] >= 10:      # timeline (wall, cpu) for snapshots at fractions of the CPU budget
                    st["last_tl"] = time.time()
                    with open(st["timeline"], "a") as tl:
                        tl.write(f"{time.time() - t0:.1f} {cpu:.2f}\n")
                if cpu >= job["cpu_s"] and not st["stopped"]:
                    st["stopped"], st["stop_t"] = True, time.time()   # libFuzzer fork mode exits cleanly on SIGINT (exit 72); GNU time ignores it
                    os.killpg(p.pid, signal.SIGINT)
                    with open(st["timeline"], "a") as tl:
                        tl.write(f"{time.time() - t0:.1f} {cpu:.2f} stop\n")
            over = time.time() - t0 > job["budget_s"] + 60 or (st["stopped"] and time.time() - st["stop_t"] > 90)
            if p.poll() is None and over:
                os.killpg(p.pid, signal.SIGKILL)
                p.wait()
            if p.poll() is None:
                continue
            text = open(logf, errors="replace").read()
            t = parse_time_line(text)
            # A job killed after the SIGINT grace period leaves no TIME line (GNU time is killed with it). Its CPU is then the last value
            # the runner read from /proc (at most 10 s old), counted as user time; the note says so. Seen once: abl-PS-r1-fuzz_vgz.
            wall, user, sys_ = t if t else (time.time() - t0, st.get("last_cpu", 0.0), 0.0)
            ok, r = ratio_ok(user, sys_, wall)
            # ratio < 0.8: another process shared the core (the host load is 30-50 on 24 cores), so wall-clock figures are
            # inflated while (user+sys) is still the CPU actually consumed. ratio > 1.05 would mean the accounting is wrong.
            note = "" if ok else (f"core shared with other load (cpu/wall {r:.2f})" if r < RATIO_OK[0] else f"ACCOUNTING SUSPECT cpu/wall {r:.2f}")
            if not t:
                note += " no TIME line: CPU taken from /proc"
            if over:
                note += " killed (wall limit, or 90 s after the CPU-budget SIGINT)"
            row = dict(job=job["name"], harness=job["harness"], arm=job.get("arm", ""), rep=job.get("rep", 1), start=start,
                       wall_s=f"{wall:.2f}", user_s=f"{user:.2f}", sys_s=f"{sys_:.2f}", cpu_h=f"{(user + sys_) / 3600:.5f}",
                       execs=parse_execs(text), load1=load1, exit=p.returncode, ratio=f"{r:.2f}", note=note.strip())
            with open(LEDGER, "a", newline="") as lf:
                csv.DictWriter(lf, FIELDS).writerow(row)
            print(f"DONE  {job['name']} wall {wall:.1f}s cpu {(user + sys_):.1f}s ratio {r:.2f} execs {row['execs']} {note}", flush=True)
            del running[core]
    print(f"ledger total {ledger_total():.3f} CPU-h (cap {cap})")


def add_manual(job, arm, cpu_s, note):
    """Account for CPU spent outside the queue (hand-run smoke tests, builds, container run). cpu_s is user+sys in seconds;
    an estimate must say so in the note. These rows count against the cap like any other."""
    ensure_ledger()
    with open(LEDGER, "a", newline="") as lf:
        csv.DictWriter(lf, FIELDS).writerow(dict(job=job, harness="", arm=arm, rep=0, start=time.strftime("%Y-%m-%dT%H:%M:%S"),
                                                 wall_s="", user_s=cpu_s, sys_s=0, cpu_h=f"{float(cpu_s) / 3600:.5f}", execs="",
                                                 load1="", exit="", ratio="", note=note))


if __name__ == "__main__":
    if len(sys.argv) == 6 and sys.argv[1] == "--add-manual":
        add_manual(sys.argv[2], sys.argv[3], sys.argv[4], sys.argv[5])
    elif len(sys.argv) == 2 and sys.argv[1] == "--ledger":
        ensure_ledger()
        print(f"{ledger_total():.3f} CPU-h")
    elif len(sys.argv) == 2:
        run(sys.argv[1])
    else:
        print(__doc__)
        sys.exit(2)
