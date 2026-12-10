#!/usr/bin/env python3
"""Marginal line coverage of each format harness: replay the final corpora of ablation arm PSD (100 % snapshots, both repetitions) with
one harness's corpus left out and report how many core lines only that harness reaches (results/marginal_harness.csv).

  python scripts/marginal.py        (one core, about 22 replays of the cov build; CPU goes to the ledger)

This answers "does harness X earn its CPU" (PROGRESS decision 35, docs/GAPS.md): fuzz_vgz covers the same VGM code as fuzz_vgm behind a
gzip layer and runs at 14 exec per CPU-second, so its marginal lines are the number that decides its round-1 budget. Lines are
a lower bound on the value of a harness (a harness can reach the same line through a different path, which line coverage does not see).
"""
import csv
import importlib.util
import os
import resource
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import run_queue   # noqa: E402

_spec = importlib.util.spec_from_file_location("gme_coverage", os.path.join(ROOT, "scripts", "coverage.py"))
cov = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cov)
REV = "0.6.5"


def lines_without(rep, drop):
    """Core lines covered by the PSD snapshot of repetition rep without the corpus of harness `drop` (None = all harnesses)."""
    src = os.path.join(ROOT, "data", "snap", f"abl-PSD-r{rep}-p100")
    tmp = os.path.join(ROOT, "data", "tmp", f"marginal-r{rep}-{drop}")
    os.makedirs(tmp, exist_ok=True)
    for d in os.listdir(src):
        if d != drop and not os.path.exists(os.path.join(tmp, d)):
            os.symlink(os.path.join(src, d), os.path.join(tmp, d))
    summ, _ = cov.replay_stage(f"marginal-r{rep}-{drop}", tmp, REV)
    return summ["core"]["lines_cov"], summ["core"]["lines_total"]


def main():
    ru0 = resource.getrusage(resource.RUSAGE_CHILDREN)
    os.sched_setaffinity(0, {8})
    harnesses = sorted(d for d in os.listdir(os.path.join(ROOT, "data", "snap", "abl-PSD-r1-p100")))
    out = []
    full = {rep: lines_without(rep, None) for rep in (1, 2)}
    for h in harnesses:
        row = dict(harness=h)
        for rep in (1, 2):
            c, t = lines_without(rep, h)
            row[f"unique_lines_r{rep}"] = full[rep][0] - c
        row["unique_lines_pct_of_core_r1"] = round(100 * row["unique_lines_r1"] / full[1][1], 2)
        out.append(row)
    with open(os.path.join(ROOT, "results", "marginal_harness.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, list(out[0].keys()))
        w.writeheader()
        w.writerows(out)
    for r in out:
        print(r)
    ru1 = resource.getrusage(resource.RUSAGE_CHILDREN)
    run_queue.add_manual("marginal-harness", "ablation-analysis", f"{(ru1.ru_utime - ru0.ru_utime) + (ru1.ru_stime - ru0.ru_stime):.1f}",
                         "coverage replays with one harness left out (getrusage of children)")


if __name__ == "__main__":
    main()
