#!/usr/bin/env python3
"""Tables from the job logs and the CPU ledger. Every number in the README comes from a CSV written here (or by coverage.py).

  python scripts/analyze.py cpu                    results/cpu_ledger.csv + totals by arm
  python scripts/analyze.py speed                  results/harness_speed.csv (latest 60 s pinned run per harness + valid-seed replay time) and harness_speed_all_runs.csv
  python scripts/analyze.py lever [--prefix cmp-]  results/lever_nocmp.csv (fuzz vs fuzz-nocmp throughput experiment)
  python scripts/analyze.py ablation               results/ablation_summary.csv (SPEC table 3) from results/ablation.csv and known_bugs.csv
  python scripts/analyze.py ablation_harness       results/ablation_by_harness.csv: final libFuzzer edge count and execs of every ablation job
  python scripts/analyze.py groups                 results/coverage_by_group.csv (SPEC table 4): line coverage by file group for the head stages
  python scripts/analyze.py r1|r2                  results/r1_harness.csv or r2_harness.csv (SPEC table 2, round 1 columns) from the r1 jobs and private/triage/r1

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
    write_cpu_summary(by)


# Ledger arms that are libFuzzer runs (the feasibility probe, speed runs, the compare-tracing experiment, the ablation including the
# discarded first attempt, round 1 and round 2). Everything else is tooling: builds, triage replays, coverage replays, bisects, merges,
# the leak pass, long play, hand runs and the OSS-Fuzz check. The headline CPU-hours are the fuzzing sum; the total is shown beside it.
FUZZING_ARMS = ("probe", "speed", "speed2", "speed3", "speed4", "t1", "t1p", "cmp-fuzz", "cmp-fuzz-nocmp",
                "abl-U", "abl-P", "abl-PS", "abl-PSD", "abl-discarded", "r1", "r2")


def write_cpu_summary(by):
    fuzzing = sum(v for k, v in by.items() if k in FUZZING_ARMS)
    total = sum(by.values())
    rows = [("fuzzing_jobs", fuzzing), ("tooling", total - fuzzing), ("total", total),
            ("ablation_kept_arms", sum(by.get(a, 0) for a in ("abl-U", "abl-P", "abl-PS", "abl-PSD"))),
            ("round_1", by.get("r1", 0)), ("round_2", by.get("r2", 0))]
    with open(os.path.join(ROOT, "results", "cpu_summary.csv"), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["item", "cpu_h"])
        w.writerows((k, f"{v:.2f}") for k, v in rows)
    print(f"fuzzing jobs {fuzzing:.2f} CPU-h, tooling {total - fuzzing:.2f}, total {total:.2f} (results/cpu_summary.csv)")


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
    "speed4-": "run 4 (step 3): the four API-level harnesses, 90 CPU-s each from their own seeds, short play pass and FM clock clamp",
}


def speed_row(job, r):
    lines = job_lines(job)
    cpu = float(r["user_s"]) + float(r["sys_s"])
    execs = int(r["execs"] or 0)
    eps = [x["eps"] for x in lines]
    return dict(job=job, harness=r["harness"], wall_s=r["wall_s"], cpu_s=f"{cpu:.1f}", cpu_over_wall=r["ratio"], execs=execs,
                exec_per_cpu_s=round(execs / cpu, 1) if cpu else "", median_job_exec_per_s=statistics.median(eps) if eps else "",
                edges_final=lines[-1]["cov"] if lines else "", load1_at_start=r["load1"], note=r["note"])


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
        print(f"{r['harness']:15s} execs {r['execs']:>6} cpu {r['cpu_s']:>6}s  {r['exec_per_cpu_s']:>7} exec/cpu-s  seed med {r['seed_replay_median_ms']} ms  load {r['load1_at_start']}")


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
                         edges_final=lines[-1]["cov"] if lines else "", load1_at_start=r["load1"]))
    with open(os.path.join(ROOT, "results", "lever_nocmp.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    for r in rows:
        print(r)


def cmd_ablation(_):
    """One row per arm: both repetitions side by side. Coverage and edges are the 100 % snapshots; rediscovery counts are distinct
    fix commits of results/known_bug_candidates.csv that the arm's jobs hit (results/known_bugs.csv), and the median is over
    the repetitions that found at least one, in CPU-seconds inside the job that found it."""
    ab = list(csv.DictReader(open(os.path.join(ROOT, "results", "ablation.csv"))))
    kb = list(csv.DictReader(open(os.path.join(ROOT, "results", "known_bugs.csv"))))
    cands = {r["fix_commit"] for r in csv.DictReader(open(os.path.join(ROOT, "results", "known_bug_candidates.csv")))}
    out = []
    for arm in ["U", "P", "PS", "PSD"]:
        full = {int(r["rep"]): r for r in ab if r["arm"] == arm and r["pct_of_budget"] == "100"}
        row = dict(arm=arm, harnesses=full[1]["harnesses"], cpu_h_per_rep=full[1]["cpu_h"], cpu_h_total=round(2 * float(full[1]["cpu_h"]), 3))
        for rep in (1, 2):
            row[f"core_line_pct_r{rep}"] = full[rep]["core_line_pct"]
            row[f"edges_r{rep}"] = full[rep]["edges_sum_of_harnesses"]
            seen = [(r["fix_commit"], r[f"{arm}_r{rep}_cpu_s"]) for r in kb if r[f"{arm}_r{rep}_cpu_s"]]
            row[f"known_bugs_r{rep}"] = sum(1 for c, _ in seen if c in cands)
            row[f"known_bugs_incl_non_candidates_r{rep}"] = len(seen)
            row[f"first_hit_cpu_s_r{rep}"] = min((float(v.rstrip("*")) for c, v in seen), default="")
        out.append(row)
    with open(os.path.join(ROOT, "results", "ablation_summary.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, list(out[0].keys()))
        w.writeheader()
        w.writerows(out)
    for r in out:
        print(r)


def cmd_ablation_harness(_):
    """Per harness, arm and repetition: edges (libFuzzer's own count, '#N: cov:' of the last progress line), execs and CPU-seconds.
    This is where H2 is read: which harnesses gain from seeds, which from dictionaries."""
    out = []
    for job, r in sorted(last_row_per_job(read_ledger()).items()):
        if not (job.startswith("abl-") and r["arm"] in ("abl-U", "abl-P", "abl-PS", "abl-PSD")):
            continue
        lines = job_lines(job)
        cpu = float(r["user_s"]) + float(r["sys_s"])
        out.append(dict(harness=r["harness"], arm=r["arm"].replace("abl-", ""), rep=r["rep"], cpu_s=f"{cpu:.0f}", execs=r["execs"],
                        exec_per_cpu_s=round(int(r["execs"] or 0) / cpu, 1) if cpu else "", edges_final=lines[-1]["cov"] if lines else "",
                        load1_at_start=r["load1"]))
    out.sort(key=lambda x: (x["harness"], ["U", "P", "PS", "PSD"].index(x["arm"]), x["rep"]))
    with open(os.path.join(ROOT, "results", "ablation_by_harness.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, list(out[0].keys()))
        w.writeheader()
        w.writerows(out)
    print(f"{len(out)} rows")


GROUPS = [   # first match wins; paths are relative to the source root, as in results/coverage_by_file.csv
    ("sound chips and DSPs", r"^gme/(ext/|Ym|Spc_Dsp|.*_Apu|.*_Oscs)"),
    ("CPU emulators", r"^gme/(.*_Cpu|.*cpu_io|Snes_Spc)"),
    ("format loaders", r"^gme/(Ay|Gbs|Gym|Hes|Kss|Nsf|Nsfe|Sap|Sp2|Spc|Vgm)_Emu"),
    ("playlist (M3U)", r"^gme/M3u_Playlist"),
    ("data readers", r"^gme/Data_Reader"),
    ("core, buffers and public API", r"^gme/"),
]


def cmd_groups(_):
    """Core line coverage by file group, for the stages Y_all (upstream tests and demos), S0 (seeds replayed once), C1 (round 1) and C2 (round 2 added), all on head."""
    import re
    stages = ["Y_all", "S0", "C1", "C2"]
    st = {r["stage"]: r for r in csv.DictReader(open(os.path.join(ROOT, "results", "coverage_stages.csv"))) if r["rev"] == "head"}
    stages = [x for x in stages if x in st]
    files = {x: {r["file"]: r for r in csv.DictReader(open(os.path.join(ROOT, "results", "coverage_by_file.csv"))) if r["stage"] == x and r["rev"] == "head"} for x in stages}
    out = []
    for name, pat in GROUPS:
        row = dict(group=name, files=0, lines=0)
        cov = {x: 0 for x in stages}
        seen = set()
        for f, r in files[stages[0]].items():
            if f.startswith("gme/ext/") and not pat.startswith("^gme/(ext/"):
                continue
            if f in GROUP_SEEN or not re.match(pat, f):
                continue
            seen.add(f); row["files"] += 1; row["lines"] += int(r["lines_total"])
            for x in stages:
                cov[x] += int(files[x][f]["lines_cov"])
        GROUP_SEEN.update(seen)
        for x in stages:
            row[f"{x}_line_pct"] = round(100.0 * cov[x] / row["lines"], 2) if row["lines"] else ""
        out.append(row)
    GROUP_SEEN.clear()
    with open(os.path.join(ROOT, "results", "coverage_by_group.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, list(out[0].keys()))
        w.writeheader()
        w.writerows(out)
    for r in out:
        print(r)


GROUP_SEEN = set()


def cmd_round(a):
    """results/<round>_harness.csv: one row per harness of round r1 or r2 (CPU, execs, exec per CPU-s, final edge count).
    A round-2 harness may have been run in two parts (job names r2-..., r2b-... and r2c-...: the control job was stopped once to fix the harness's
    cost accounting and continued on the same corpus; r2c continues five harnesses on the build with all private patches); CPU and execs are summed, the edge count is the last part's."""
    import yaml
    # No per-harness counts of artifacts, crash states or slow units here: that would name the component of an unfixed bug. Class counts are
    # in results/triage_<round>.csv (by class and arm only); per-harness numbers stay in private/triage/<round>.
    rnd = a.cmd
    ledger = last_row_per_job(read_ledger())
    hy = yaml.safe_load(open(os.path.join(ROOT, "scripts", "jobs", "harnesses.yaml")))
    parts = {}
    for job, r in sorted(ledger.items()):
        if job.startswith((rnd + "-", rnd + "b-", rnd + "c-")):
            parts.setdefault(r["harness"], []).append((job, r))
    out = []
    for h, js in sorted(parts.items()):
        cpu = sum(float(r["user_s"]) + float(r["sys_s"]) for _, r in js)
        execs = sum(int(r["execs"] or 0) for _, r in js)
        lines = job_lines(sorted(js)[-1][0])        # "r2-x" sorts before "r2b-x": the last part holds the final count
        out.append(dict(harness=h, seeds=" ".join(hy[h]["seeds"]), dict=hy[h]["dict"] or "none", cpu_h=round(cpu / 3600, 3), execs=execs,
                        exec_per_cpu_s=round(execs / cpu, 1) if cpu else "", edges_final=lines[-1]["cov"] if lines else "",
                        load1_at_start=js[0][1]["load1"], parts=len(js)))
    with open(os.path.join(ROOT, "results", f"{rnd}_harness.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, list(out[0].keys()))
        w.writeheader()
        w.writerows(out)
    for r in out:
        print(r)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("cpu")
    s = sub.add_parser("speed"); s.add_argument("--prefixes", nargs="+", default=["speed-", "speed2-", "speed3-", "speed4-"])
    l = sub.add_parser("lever"); l.add_argument("--prefix", default="cmp-")
    sub.add_parser("ablation"); sub.add_parser("ablation_harness"); sub.add_parser("groups"); sub.add_parser("r1"); sub.add_parser("r2")
    a = ap.parse_args()
    {"cpu": cmd_cpu, "speed": cmd_speed, "lever": cmd_lever, "ablation": cmd_ablation, "ablation_harness": cmd_ablation_harness, "groups": cmd_groups, "r1": cmd_round, "r2": cmd_round}[a.cmd](a)
