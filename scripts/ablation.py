#!/usr/bin/env python3
"""Reads the ablation runs (arms U, P, PS, PSD on tag 0.6.5; SPEC 9.1) and writes results/ablation.csv and results/known_bugs.csv.

  python scripts/ablation.py coverage      replay snapshots of every arm/rep at 25/50/75/100 % of its CPU budget on the cov build
                                           -> results/ablation.csv (line, function, region coverage, libFuzzer edges, artifacts) and
                                           rows abl-<arm>-r<rep>-p<pct> in results/coverage_stages.csv
  python scripts/ablation.py rediscovery   crash states of the ablation that are fixed in 0.6.6: bisect each to its fix commit and
                                           write results/known_bugs.csv (per fix commit: which arm/rep saw it, after how many CPU-s)

Why snapshots by CPU fraction: a job ends when it has used its CPU budget (scripts/run_queue.py), but the wall time it took depends on
how much of the core other users took. The runner writes (wall, cpu) every 10 s to logs/jobs/<job>.cpu; the snapshot at fraction f of
the budget is the set of corpus files whose mtime is not later than the wall time at which the job had used f of its CPU budget.
Fork mode copies new corpus files into the corpus directory after each child job (a few seconds), so the snapshot is exact to that.
"""
import argparse
import bisect
import csv
import multiprocessing as mp
import os
import re
import resource
import shutil
import statistics
import subprocess
import sys
import time

import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import coverage as cov          # noqa: E402  (scripts/coverage.py, not the PyPI package)
import triage                   # noqa: E402
import run_queue                # noqa: E402

REV = "0.6.5"
ARMS = ["U", "P", "PS", "PSD"]
PCTS = [25, 50, 75, 100]
LEDGER = os.path.join(ROOT, "logs", "cpu_ledger.csv")


def ablation_jobs():
    return [j for j in yaml.safe_load(open(os.path.join(ROOT, "scripts", "jobs", "ablation.yaml")))]


def ledger_rows():
    d = {}
    for r in csv.DictReader(open(LEDGER)):
        d[r["job"]] = r
    return d


def read_timeline(job):
    """[(wall_s, cpu_s)] from logs/jobs/<job>.cpu, starting at (0, 0)."""
    pts = [(0.0, 0.0)]
    p = os.path.join(ROOT, "logs", "jobs", job + ".cpu")
    for ln in open(p):
        f = ln.split()
        pts.append((float(f[0]), float(f[1])))
    return pts


def wall_at_cpu(tl, c):
    """Wall seconds since job start at which the job had used c CPU-seconds (linear interpolation between samples)."""
    for (w0, c0), (w1, c1) in zip(tl, tl[1:]):
        if c0 <= c <= c1 and c1 > c0:
            return w0 + (w1 - w0) * (c - c0) / (c1 - c0)
    return tl[-1][0]


def cpu_at_wall(tl, w):
    ws = [x[0] for x in tl]
    i = bisect.bisect_right(ws, w)
    if i >= len(tl):
        return tl[-1][1]
    (w0, c0), (w1, c1) = tl[i - 1], tl[i]
    return c0 + (c1 - c0) * (w - w0) / (w1 - w0) if w1 > w0 else c0


def start_epoch(row):
    return time.mktime(time.strptime(row["start"], "%Y-%m-%dT%H:%M:%S"))


def edges_at(job, wall_s):
    """libFuzzer edge count (cov:) of the last fork-mode progress line at or before wall_s of the job log."""
    best = 0
    for m in re.finditer(r"^#\d+:\s+cov: (\d+) ft: \d+ corp: \d+ exec/s: \d+ oom/timeout/crash: \d+/\d+/\d+ time: (\d+)s",
                         open(os.path.join(ROOT, "logs", "jobs", job + ".log"), errors="replace").read(), re.M):
        if int(m.group(2)) <= wall_s + 2:
            best = int(m.group(1))
    return best


def snapshot(j, pct, rows, snaproot):
    """Hard-link seeds (arms with seeds) and the corpus files of job j that existed at pct of its CPU budget into snaproot/<harness>/."""
    r = rows[j["name"]]
    tl = read_timeline(j["name"])
    cutoff = start_epoch(r) + wall_at_cpu(tl, j["cpu_s"] * pct / 100.0)
    dest = os.path.join(snaproot, j["harness"])
    os.makedirs(dest, exist_ok=True)
    n = 0
    corpus = os.path.join(ROOT, "data", "corpora", j["arm"], str(j["rep"]), j["harness"])
    for f in os.listdir(corpus):
        p = os.path.join(corpus, f)
        if os.path.getmtime(p) <= cutoff + 1:
            os.link(p, os.path.join(dest, f)); n += 1
    seeds = j.get("seeds", None)
    if seeds is None:
        seeds = yaml.safe_load(open(os.path.join(ROOT, "scripts", "jobs", "harnesses.yaml")))[j["harness"]]["seeds"]
    for sd in seeds:
        sp = os.path.join(ROOT, sd)
        files = [os.path.join(sp, x) for x in os.listdir(sp)] if os.path.isdir(sp) else [sp]
        for fp in files:
            tgt = os.path.join(dest, "seed_" + os.path.basename(fp))
            if not os.path.exists(tgt):
                os.link(fp, tgt); n += 1
    return n, wall_at_cpu(tl, j["cpu_s"] * pct / 100.0)


def _init_worker(q):
    core = q.get()
    os.sched_setaffinity(0, {core})


def _replay(task):
    name, root, rev = task
    ru0 = resource.getrusage(resource.RUSAGE_CHILDREN)
    summ, n = cov.replay_stage(name, root, rev)
    ru1 = resource.getrusage(resource.RUSAGE_CHILDREN)
    return name, summ, n, (ru1.ru_utime - ru0.ru_utime) + (ru1.ru_stime - ru0.ru_stime)


def cmd_coverage(_):
    jobs = ablation_jobs()
    rows = ledger_rows()
    missing = [j["name"] for j in jobs if j["name"] not in rows]
    if missing:
        raise SystemExit(f"{len(missing)} ablation jobs have no ledger row yet (still running?): {missing[:3]} ...")
    snaps = os.path.join(ROOT, "data", "snap")
    shutil.rmtree(snaps, ignore_errors=True)
    tasks, meta = [], {}
    for arm in ARMS:
        for rep in (1, 2):
            js = [j for j in jobs if j["arm"] == f"abl-{arm}" and j["rep"] == rep]
            for pct in PCTS:
                name = f"abl-{arm}-r{rep}-p{pct}"
                root = os.path.join(snaps, name)
                for j in js:
                    snapshot(j, pct, rows, root)
                tasks.append((name, root, REV))
                meta[name] = (arm, rep, pct, js)
    q = mp.Queue()
    for c in triage.CORES:
        q.put(c)
    with mp.Pool(len(triage.CORES), initializer=_init_worker, initargs=(q,)) as pool:
        results = pool.map(_replay, tasks, chunksize=1)
    out, total_cpu = [], 0.0
    for name, summ, n, cpu in results:
        total_cpu += cpu
        arm, rep, pct, js = meta[name]
        cov.write_rows(name, REV, f"data/snap/{name}", n, f"{pct / 100 * sum(j['cpu_s'] for j in js) / 3600:.3f}", summ)
        c = summ["core"]
        tl_edges = 0
        crashes = 0
        for j in js:
            tl = read_timeline(j["name"])
            w = wall_at_cpu(tl, j["cpu_s"] * pct / 100.0)
            tl_edges += edges_at(j["name"], w)
            crashes += sum(1 for f in os.listdir(os.path.join(ROOT, "private", "crashes", j["name"]))
                           if os.path.getmtime(os.path.join(ROOT, "private", "crashes", j["name"], f)) <= start_epoch(rows[j["name"]]) + w + 1)
        out.append(dict(arm=arm, rep=rep, pct_of_budget=pct, cpu_h=round(pct / 100 * sum(j["cpu_s"] for j in js) / 3600, 3), harnesses=n,
                        core_lines_cov=c["lines_cov"], core_lines_total=c["lines_total"], core_line_pct=cov.pct(c["lines_cov"], c["lines_total"]),
                        core_func_pct=cov.pct(c["funcs_cov"], c["funcs_total"]), core_region_pct=cov.pct(c["regions_cov"], c["regions_total"]),
                        edges_sum_of_harnesses=tl_edges, artifacts_saved=crashes, excluded_inputs=summ["excluded_inputs"]))
    out.sort(key=lambda r: (ARMS.index(r["arm"]), r["rep"], r["pct_of_budget"]))
    with open(os.path.join(ROOT, "results", "ablation.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, list(out[0].keys()))
        w.writeheader(); w.writerows(out)
    run_queue.add_manual("ablation-snapshot-replays", "ablation-analysis", f"{total_cpu:.1f}",
                         "32 snapshot replays on the cov build (getrusage of the worker children)")
    for r in out:
        print(r)


def per_job_first_seen(keys_by_commit):
    """For each (commit, arm, rep): min over jobs of the CPU-seconds (inside the job) at which the first artifact of a key of that commit
    was written, and whether that artifact was an unmodified seed file."""
    jobs = {j["name"]: j for j in ablation_jobs()}
    rows = ledger_rows()
    arts = list(csv.DictReader(open(os.path.join(ROOT, "private", "triage", "abl", "artifacts.csv"))))
    seen = {}
    for a in arts:
        for commit, keys in keys_by_commit.items():
            if a["key"] in keys:
                j = jobs[a["job"]]
                mt = os.path.getmtime(os.path.join(ROOT, "private", "crashes", a["job"], a["file"]))
                cpu = cpu_at_wall(read_timeline(a["job"]), mt - start_epoch(rows[a["job"]]))
                k = (commit, j["arm"].replace("abl-", ""), j["rep"])
                if k not in seen or cpu < seen[k][0]:
                    seen[k] = (cpu, bool(int(a["is_seed"])), a["harness"], min(1.0, cpu / j["cpu_s"]))   # the last artifacts can land a few CPU-s after the SIGINT
    return seen


def cmd_rediscovery(_):
    kn = os.path.join(ROOT, "private", "triage", "abl", "known.csv")
    if not os.path.exists(kn):
        raise SystemExit("run: triage.py scan abl abl-  and  triage.py known abl   first")
    cands = {r["fix_commit"]: r for r in csv.DictReader(open(os.path.join(ROOT, "results", "known_bug_candidates.csv")))}
    cache_p = os.path.join(ROOT, "private", "triage", "abl", "bisect.csv")
    cache = {r["key"]: r for r in csv.DictReader(open(cache_p))} if os.path.exists(cache_p) else {}
    fixed = [r for r in csv.DictReader(open(kn)) if r["crash_0.6.6"] == "no"]
    for r in fixed:
        if r["key"] in cache:
            continue
        ru0 = resource.getrusage(resource.RUSAGE_CHILDREN)
        out = subprocess.run(["taskset", "-c", "8-12", "bash", os.path.join(ROOT, "scripts", "bisect_fix.sh"), r["harness"], r["representative"]],
                             capture_output=True, text=True).stdout.strip().splitlines()[-1]
        m = re.match(r"fix_commit=(\w+) (.*) key=", out)
        cache[r["key"]] = dict(key=r["key"], harness=r["harness"], fix_commit=m.group(1) if m else "none", subject=m.group(2) if m else out)
        ru1 = resource.getrusage(resource.RUSAGE_CHILDREN)
        run_queue.add_manual(f"bisect-{r['key']}", "ablation-analysis", f"{(ru1.ru_utime - ru0.ru_utime) + (ru1.ru_stime - ru0.ru_stime):.1f}",
                             "git bisect run over 0.6.5..0.6.6 (builds + probes)")
        with open(cache_p, "w", newline="") as f:
            w = csv.DictWriter(f, ["key", "harness", "fix_commit", "subject"])
            w.writeheader(); w.writerows(cache.values())
    by_commit = {}
    for k, v in cache.items():
        by_commit.setdefault(v["fix_commit"], set()).add(k)
    seen = per_job_first_seen(by_commit)
    out = []
    for commit, keys in sorted(by_commit.items()):
        subj = next(v["subject"] for v in cache.values() if v["fix_commit"] == commit)
        row = dict(fix_commit=commit, subject=subj, in_candidate_list="yes" if commit in cands else "no", crash_states=len(keys))
        for arm in ARMS:
            for rep in (1, 2):
                s = seen.get((commit, arm, rep))
                row[f"{arm}_r{rep}_cpu_s"] = "" if not s else f"{s[0]:.0f}" + ("*" if s[1] else "")
        out.append(row)
    # step curve for the key plot: fix commits (and candidates among them) seen by a fraction of each job's CPU budget
    tl = []
    for arm in ARMS:
        for rep in (1, 2):
            for pct in range(0, 101, 5):
                got = {c for (c, a, r), v in seen.items() if a == arm and r == rep and v[3] <= pct / 100.0}
                tl.append(dict(arm=arm, rep=rep, pct_of_budget=pct, fix_commits=len(got), candidates=len(got & set(cands)),
                               by_seed_replay_only=len({c for c in got if seen[(c, arm, rep)][1]})))
    with open(os.path.join(ROOT, "results", "known_bugs_timeline.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, list(tl[0].keys()))
        w.writeheader(); w.writerows(tl)
    with open(os.path.join(ROOT, "results", "known_bugs.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, list(out[0].keys()))
        w.writeheader(); w.writerows(out)
    print(f"{len(out)} fix commits rediscovered; * = the artifact was an unmodified seed file (found by seed replay, not by mutation)")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["coverage", "rediscovery"])
    a = ap.parse_args()
    {"coverage": cmd_coverage, "rediscovery": cmd_rediscovery}[a.cmd](a)
