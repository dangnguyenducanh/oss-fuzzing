#!/usr/bin/env python3
"""Markdown tables of the README, built from results/*.csv so that no number is typed by hand.

  python scripts/readme_tables.py            print every table
  python scripts/readme_tables.py --write    replace the blocks between <!-- table:NAME --> and <!-- /table --> in README.md
  python scripts/readme_tables.py --check    exit 1 if README.md differs from what --write would produce (tests/test_readme.py)
"""
import csv
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
R = os.path.join(ROOT, "results")


def rows(name):
    return list(csv.DictReader(open(os.path.join(R, name))))


def md(header, body):
    out = ["| " + " | ".join(header) + " |", "|" + "|".join("---" for _ in header) + "|"]
    out += ["| " + " | ".join(str(c) for c in r) + " |" for r in body]
    return "\n".join(out)


def pct(x):
    return f"{float(x):.2f}"


def coverage():
    st = {r["stage"]: r for r in rows("coverage_stages.csv") if r["rev"] == "head"}
    what = {"Y_ctest": ("`ctest` of the upstream repository", "upstream"),
            "Y_all": ("`ctest` + both upstream demos on their sample files (the baseline)", "upstream"),
            "S0": ("my generated seed files replayed once, no fuzzing", st["S0"]["harnesses"]),
            "C1": ("round 1 corpora", st["C1"]["harnesses"]),
            "C1u": ("round 1 plus the ablation corpora, no round 2 (control)", st["C1u"]["harnesses"]),
            "C2": ("final corpora, after round 2", st["C2"]["harnesses"])}
    body = []
    for k in ("Y_ctest", "Y_all", "S0", "C1", "C1u", "C2"):
        r = st[k]
        cpu = r["cpu_h"] if r["cpu_h"] not in ("", "0") else "0"
        body.append((f"`{k}`", what[k][0], what[k][1], cpu, f"{pct(r['core_line_pct'])} ({r['core_lines_cov']} of {r['core_lines_total']})",
                     pct(r["core_func_pct"]), pct(r["core_region_pct"]), pct(r["coreext_line_pct"])))
    return md(["Stage", "What was run", "Harnesses", "CPU-h", "Core lines %", "Core functions %", "Core regions %", "Core + ext lines %"], body)


def groups():
    body = [(r["group"], r["files"], r["lines"], pct(r["Y_all_line_pct"]), pct(r["S0_line_pct"]), pct(r["C1_line_pct"]), pct(r["C2_line_pct"]))
            for r in rows("coverage_by_group.csv")]
    return md(["Group of files", "Files", "Lines", "`Y_all` %", "`S0` %", "`C1` %", "`C2` %"], body)


def harnesses():
    r1 = {r["harness"]: r for r in rows("r1_harness.csv")}
    r2 = {r["harness"]: r for r in rows("r2_harness.csv")}
    body = []
    for h in sorted(set(r1) | set(r2)):
        last = r2.get(h) or r1[h]
        body.append((f"`{h}`", "yes" if last["dict"] != "none" else "no",
                     f"{float(r1[h]['cpu_h']):.2f}" if h in r1 else "-", f"{float(r2[h]['cpu_h']):.2f}" if h in r2 else "-",
                     f"{float(last['exec_per_cpu_s']):.1f}", last["edges_final"], last["load1_at_start"]))
    return md(["Harness", "Dictionary", "Round 1 CPU-h", "Round 2 CPU-h", "Exec per CPU-s (last round)", "Edges at the end (last round)", "Load at job start"], body)


def ablation():
    body = [(r["arm"], r["harnesses"], f"{float(r['cpu_h_total']):.1f}", f"{pct(r['core_line_pct_r1'])} / {pct(r['core_line_pct_r2'])}",
             f"{r['edges_r1']} / {r['edges_r2']}", f"{r['known_bugs_r1']} / {r['known_bugs_r2']}")
            for r in rows("ablation_summary.csv")]
    return md(["Arm", "Harnesses", "CPU-h (2 reps)", "Core lines % (rep 1 / rep 2)", "Edges (rep 1 / rep 2)", "Fixed bugs rediscovered of 19 (rep 1 / rep 2)"], body)


def findings():
    names = {"null-or-wild-deref": "null or wild pointer dereference", "oob-read": "out-of-bounds read", "slow-or-hang": "slow input or hang",
             "ub-non-memory": "undefined behaviour only", "unbounded-allocation": "unbounded allocation", "leak": "leak"}
    order = {"report drafted, not yet sent": 0, "already public (reproduced, not counted)": 1}
    rs = sorted(rows("findings_summary.csv"), key=lambda r: (order.get(r["status"], 2), r["class"]))
    return md(["Class", "Count", "Status"], [(names[r["class"]], r["count"], r["status"]) for r in rs])


def ossfuzz():
    body = [(r["sanitizer"], r["targets"], r["mutated_runs_clean"], r["mutated_runs_library_crash"], r["mutated_runs_other_failure"]) for r in rows("ossfuzz_summary.csv")]
    seeds = rows("ossfuzz_check.csv")
    ok = sum(1 for r in seeds if r["seed_replay_exit"] == "0")
    t = md(["Sanitizer", "Targets", "100 mutated runs, clean", "stopped in libgme code", "other failure"], body)
    return t + f"\n\nSeed replay (`-runs=0` over each target's seed zip): {ok} of {len(seeds)} target and sanitizer pairs exit 0."


def cpu():
    c = {r["item"]: r["cpu_h"] for r in rows("cpu_summary.csv")}
    return md(["Item", "CPU-h"], [("Fuzzing jobs (probe, speed runs, ablation, round 1, round 2)", c["fuzzing_jobs"]),
                                  ("Builds, triage, coverage replays, merges, leak pass, long play, OSS-Fuzz check", c["tooling"]),
                                  ("Total in the ledger (limit 38)", c["total"])])


TABLES = {"coverage": coverage, "groups": groups, "harnesses": harnesses, "ablation": ablation, "findings": findings, "ossfuzz": ossfuzz, "cpu": cpu}
# An empty block ("<!-- table:x -->" and "<!-- /table -->" on consecutive lines) must match too: the optional group is lazy, so
# the block ends at the first closing marker and never swallows the text of the next section.
BLOCK = re.compile(r"(<!-- table:(\w+) -->\n)(?:.*?\n)??(<!-- /table -->)", re.S)


def render(text):
    return BLOCK.sub(lambda m: m.group(1) + TABLES[m.group(2)]() + "\n" + m.group(3), text)


if __name__ == "__main__":
    p = os.path.join(ROOT, "README.md")
    if "--write" in sys.argv:
        text = render(open(p).read())      # read first: open(p, "w") would empty the file before it is read
        open(p, "w").write(text)
    elif "--check" in sys.argv:
        t = open(p).read()
        sys.exit(0 if render(t) == t else 1)
    else:
        for k, f in TABLES.items():
            print(f"### {k}\n{f()}\n")
