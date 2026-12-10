#!/usr/bin/env python3
"""results/fig_coverage_vs_cpu.png from results/ablation.csv, results/known_bugs_timeline.csv and results/coverage_stages.csv.

Left: core line coverage (%) of the four ablation arms against cumulative CPU-hours (mean of 2 repetitions, band = min to max),
dashed line = the upstream tests and demos on the same tag (0.6.5, stage Y_all). Right: distinct fixed-in-0.6.6 bugs (from the
candidate list) that an arm had rediscovered by that CPU budget. Run: python scripts/plot.py
"""
import csv
import os
import statistics

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COL = {"U": "#7a7a7a", "P": "#d98c00", "PS": "#2a8fc9", "PSD": "#00916e"}      # colour-blind safe, readable on white and on dark
LABEL = {"U": "U: one open_any harness", "P": "P: per-format, no seeds", "PS": "PS: + seeds", "PSD": "PSD: + dictionaries"}


def rd(name):
    return list(csv.DictReader(open(os.path.join(ROOT, "results", name))))


def band(rows, arm, xkey, ykey):
    xs = sorted({float(r[xkey]) for r in rows if r["arm"] == arm})
    mean, lo, hi = [], [], []
    for x in xs:
        v = [float(r[ykey]) for r in rows if r["arm"] == arm and float(r[xkey]) == x]
        mean.append(statistics.mean(v)); lo.append(min(v)); hi.append(max(v))
    return xs, mean, lo, hi


def main():
    ab, tl = rd("ablation.csv"), rd("known_bugs_timeline.csv")
    st = {(r["stage"], r["rev"]): r for r in rd("coverage_stages.csv")}
    led = [float(r["load1"]) for r in rd("cpu_ledger.csv") if r["job"].startswith("abl-") and r["load1"]]
    fig, (a, b) = plt.subplots(1, 2, figsize=(12.5, 4.8), facecolor="white")
    for arm in COL:
        xs, m, lo, hi = band(ab, arm, "cpu_h", "core_line_pct")
        a.plot(xs, m, "-o", color=COL[arm], label=LABEL[arm], lw=2)
        a.fill_between(xs, lo, hi, color=COL[arm], alpha=0.18, lw=0)
    y = st.get(("Y_all", "0.6.5"))
    if y:
        a.axhline(float(y["core_line_pct"]), color="#444", ls="--", lw=1.2)
        a.text(0.02, float(y["core_line_pct"]) - 3.0, "upstream tests + demos, no fuzzing", fontsize=8.5, color="#444", ha="left")
    s0 = st.get(("S0_11fmt", "0.6.5"))
    if s0:      # the 31 generated seeds replayed once through the 11 harnesses: what arms PS and PSD start from
        a.axhline(float(s0["core_line_pct"]), color="#2a8fc9", ls=":", lw=1.4)
        a.text(0.02, float(s0["core_line_pct"]) + 1.0, "generated seeds only, no fuzzing", fontsize=8.5, color="#2a8fc9", ha="left")
    a.set_xlabel("cumulative CPU-hours per arm (user+sys)"); a.set_ylabel("core line coverage of libgme sources (%)")
    a.set_title("Line coverage (llvm-cov)", fontsize=11); a.grid(alpha=0.25); a.legend(fontsize=8.5, loc="upper center", ncol=2, frameon=False)
    a.set_xlim(0, 1.3); a.set_ylim(15, 100)
    budget = max(float(r["cpu_h"]) for r in ab)
    for arm in COL:
        for rep in (1, 2):
            rows = [r for r in tl if r["arm"] == arm and int(r["rep"]) == rep]
            b.step([float(r["pct_of_budget"]) / 100 * budget for r in rows], [int(r["candidates"]) for r in rows], where="post",
                   color=COL[arm], lw=2 if rep == 1 else 1.2, alpha=1 if rep == 1 else 0.6, label=LABEL[arm] if rep == 1 else None)
    b.set_xlabel("cumulative CPU-hours per arm (user+sys)"); b.set_ylabel("known bugs rediscovered (fixed in 0.6.6)")
    b.set_title("Rediscovery of bugs fixed between 0.6.5 and 0.6.6", fontsize=11); b.grid(alpha=0.25)
    b.text(1.28, 4.0, "thick line = repetition 1, thin = repetition 2", fontsize=8.5, ha="right", color="#444")
    b.set_xlim(0, 1.3)
    b.yaxis.get_major_locator().set_params(integer=True)
    fig.suptitle(f"Ablation on game-music-emu 0.6.5: {budget:.2f} CPU-h per arm and repetition, 2 repetitions, host load {min(led):.0f}-{max(led):.0f}",
                 fontsize=11)
    fig.tight_layout()
    out = os.path.join(ROOT, "results", "fig_coverage_vs_cpu.png")
    fig.savefig(out, dpi=140, facecolor="white")
    print(out)


if __name__ == "__main__":
    main()
