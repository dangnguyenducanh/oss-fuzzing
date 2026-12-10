#!/usr/bin/env python3
"""Tables from the job logs and the CPU ledger. Every number in the README comes from a CSV written here (or by coverage.py).

  python scripts/analyze.py cpu                    results/cpu_ledger.csv + totals by arm
  python scripts/analyze.py speed                  results/harness_speed.csv (latest 60 s pinned run per harness + valid-seed replay time) and harness_speed_all_runs.csv
  python scripts/analyze.py lever [--prefix cmp-]  results/lever_nocmp.csv (fuzz vs fuzz-nocmp throughput experiment)

Timing numbers are printed with the load average at job start: the host runs at load 30-50 on 24 cores and another user's
process shares cores 8-12 at times, so wall-clock exec/s understates; exec per CPU-second (user+sys) is the robust figure.
"""
import argparse
import csv
import os
import re
import statistics
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LEDGER = os.path.join(ROOT, "logs", "cpu_ledger.csv")
E = os.path.expanduser(os.environ.get("E", "~/miniconda3/envs/swecy"))


def read_ledger():
    return list(csv.DictReader(open(LEDGER)))


def last_row_per_job(rows):
    d = {}
    for r in rows:
        d[r["job"]] = r          # a re-run replaces the earlier row of the same name
    return d


def job_lines(job):
    """Fork-mode progress lines of a job: (execs, cov, exec/s, crashes, time)."""
    text = open(os.path.join(ROOT, "logs", "jobs", job + ".log"), errors="replace").read()
    out = []
    for m in re.finditer(r"^#(\d+):\s+cov: (\d+) ft: (\d+) corp: (\d+) exec/s: (\d+) oom/timeout/crash: (\d+)/(\d+)/(\d+) time: (\d+)s", text, re.M):
        n, cov, ft, corp, eps, oom, to, cr, t = map(int, m.groups())
        out.append(dict(execs=n, cov=cov, ft=ft, corp=corp, eps=eps, oom=oom, timeout=to, crash=cr, t=t))
    return out


def n_artifacts(job):
    d = os.path.join(ROOT, "private", "crashes", job)
    return len(os.listdir(d)) if os.path.isdir(d) else 0


def cmd_cpu(_):
    rows = read_ledger()
    os.makedirs(os.path.join(ROOT, "results"), exist_ok=True)
    with open(os.path.join(ROOT, "results", "cpu_ledger.csv"), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(rows[0].keys())
        for r in rows:
            w.writerow(r.values())
    by = {}
    for r in rows:
        by[r["arm"]] = by.get(r["arm"], 0.0) + float(r["cpu_h"] or 0)
    for k, v in sorted(by.items()):
        print(f"{k:14s} {v:8.3f} CPU-h")
    print(f"{'TOTAL':14s} {sum(by.values()):8.3f} CPU-h")


def seed_replay_ms(harness, flavour="fuzz", repeats=5):
    """Time (ms, libFuzzer's own 'Executed ... in N ms') for each valid seed of a harness, median over repeats.
    Valid inputs are the cost of the common good path; they are crash-free, unlike mutated inputs."""
    import yaml
    h = yaml.safe_load(open(os.path.join(ROOT, "scripts", "jobs", "harnesses.yaml")))[harness]
    files = []
    for s in h["seeds"]:
        p = os.path.join(ROOT, s)
        files += [os.path.join(p, f) for f in sorted(os.listdir(p))] if os.path.isdir(p) else [p]
    binp = os.path.join(ROOT, "data", "build", "head", flavour, "bin", harness)
    env = dict(os.environ, ASAN_OPTIONS="detect_leaks=0:allocator_may_return_null=1:detect_stack_use_after_return=1",
               UBSAN_OPTIONS="halt_on_error=1", CUDA_VISIBLE_DEVICES="")
    ms = []
    for _ in range(repeats):
        for f in files:
            out = subprocess.run(["taskset", "-c", "8", binp, f], capture_output=True, text=True, env=env).stderr
            m = re.search(r"Executed .* in (\d+) ms", out)
            if m:
                ms.append(int(m.group(1)))
    return (statistics.median(ms), max(ms), len(files)) if ms else (None, None, len(files))


RUN_NOTES = {
    "speed-": "run 1: before the Kss_Cpu ignorelist entry; fuzz_open_any failed to start (seed files, not a directory)",
    "speed2-": "run 2: all 13 harnesses, final build except fuzz_vgm",
    "speed3-": "run 3: fuzz_vgm with the FM clock clamp (fuzz/fuzz_format.cc)",
}


def speed_row(job, r):
    lines = job_lines(job)
    cpu = float(r["user_s"]) + float(r["sys_s"])
    execs = int(r["execs"] or 0)
    eps = [x["eps"] for x in lines]
    return dict(job=job, harness=r["harness"], wall_s=r["wall_s"], cpu_s=f"{cpu:.1f}", cpu_over_wall=r["ratio"], execs=execs,
                exec_per_cpu_s=round(execs / cpu, 1) if cpu else "", median_job_exec_per_s=statistics.median(eps) if eps else "",
                edges_final=lines[-1]["cov"] if lines else "", artifacts_saved=n_artifacts(job), load1_at_start=r["load1"], note=r["note"])


def cmd_speed(a):
    """results/harness_speed_all_runs.csv: every 60 s run. results/harness_speed.csv: the latest run per harness
    (later prefix wins), plus the replay time of its valid seeds."""
    ledger = last_row_per_job(read_ledger())
    prefixes = a.prefixes
    allrows, final = [], {}
    for pre in prefixes:
        for job, r in sorted(ledger.items()):
            if job.startswith(pre):
                row = speed_row(job, r)
                row["run"] = RUN_NOTES.get(pre, pre)
                allrows.append(row)
                if int(row["execs"]) > 0:
                    final[row["harness"]] = row
    def write(path, rows):
        with open(path, "w", newline="") as f:
            w = csv.DictWriter(f, list(rows[0].keys()))
            w.writeheader()
            w.writerows(rows)
    os.makedirs(os.path.join(ROOT, "results"), exist_ok=True)
    write(os.path.join(ROOT, "results", "harness_speed_all_runs.csv"), allrows)
    rows = []
    for h, row in sorted(final.items()):
        med_ms, max_ms, nseeds = seed_replay_ms(h)
        row = dict(row, seed_replay_median_ms=med_ms, seed_replay_max_ms=max_ms, seeds_timed=nseeds)
        rows.append(row)
    write(os.path.join(ROOT, "results", "harness_speed.csv"), rows)
    for r in rows:
        print(f"{r['harness']:15s} execs {r['execs']:>6} cpu {r['cpu_s']:>6}s  {r['exec_per_cpu_s']:>7} exec/cpu-s  artifacts {r['artifacts_saved']:>4}  seed med {r['seed_replay_median_ms']} ms  load {r['load1_at_start']}")


def cmd_lever(a):
    ledger = last_row_per_job(read_ledger())
    rows = []
    for job, r in sorted(ledger.items()):
        if not job.startswith(a.prefix):
            continue
        lines = job_lines(job)
        cpu = float(r["user_s"]) + float(r["sys_s"])
        rows.append(dict(job=job, harness=r["harness"], build="fuzz-nocmp" if "nocmp" in job else "fuzz", cpu_s=f"{cpu:.1f}",
                         execs=r["execs"], exec_per_cpu_s=round(int(r["execs"] or 0) / cpu, 1) if cpu else "",
                         edges_final=lines[-1]["cov"] if lines else "", artifacts_saved=n_artifacts(job), load1_at_start=r["load1"]))
    with open(os.path.join(ROOT, "results", "lever_nocmp.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    for r in rows:
        print(r)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("cpu")
    s = sub.add_parser("speed"); s.add_argument("--prefixes", nargs="+", default=["speed-", "speed2-", "speed3-"])
    l = sub.add_parser("lever"); l.add_argument("--prefix", default="cmp-")
    a = ap.parse_args()
    {"cpu": cmd_cpu, "speed": cmd_speed, "lever": cmd_lever}[a.cmd](a)
