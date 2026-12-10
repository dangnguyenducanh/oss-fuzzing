#!/usr/bin/env python3
"""Gap analysis (SPEC 5.6): which functions of the library did a stage not reach, and how much of each?

  python scripts/gaps.py STAGE [--rev head] [--top 15]

Reads data/cov_work/<STAGE>-<rev>/all.profdata (written by coverage.py stage) and the whole-archive cov binary, asks llvm-cov for the
per-function export, and writes results/gaps_<STAGE>.csv: one row per function with at least one uncovered region (core + ext sources
only), with the number of uncovered regions, the function's first and last line, and whether the function was called at all.
A human reads the top of the list (docs/GAPS.md) and decides per file: new seed, dictionary token, harness change, or "unreachable
by the public API". Regions, not lines, because the per-function export carries regions; lines are in coverage_by_file.csv.
"""
import argparse
import csv
import json
import os
import subprocess

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
E = os.path.expanduser(os.environ.get("E", "~/miniconda3/envs/swecy"))


def uncovered_functions(export, src_prefix):
    """Rows for functions in <src>/gme/ with an uncovered region. A region is [l1,c1,l2,c2,count,fileid,expanded_fileid,kind]; kind 0 is
    code, other kinds (expansions, skipped, gaps, branches) are not counted. Only regions of the function's own file count, so a
    macro or an inline header function does not charge its caller."""
    lib = os.path.join(src_prefix, "gme") + os.sep
    out = []
    for fn in export["data"][0]["functions"]:
        files = fn["filenames"]
        name_file = os.path.realpath(files[0])
        if not name_file.startswith(lib):
            continue
        regs = [r for r in fn["regions"] if r[7] == 0 and r[5] == 0]
        if not regs:
            continue
        unc = [r for r in regs if r[4] == 0]
        if not unc:
            continue
        out.append(dict(file=os.path.relpath(name_file, src_prefix), function=fn["name"], called=int(fn["count"] > 0),
                        regions=len(regs), uncovered_regions=len(unc), first_line=min(r[0] for r in regs), last_line=max(r[2] for r in regs)))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("stage")
    ap.add_argument("--rev", default="head")
    ap.add_argument("--top", type=int, default=15)
    a = ap.parse_args()
    work = os.path.join(ROOT, "data", "cov_work", f"{a.stage}-{a.rev}")
    binp = os.path.join(ROOT, "data", "build", a.rev, "cov", "bin", "fuzz_open_any")
    src = os.path.realpath(os.path.join(ROOT, "data", "gme-src" if a.rev == "head" else f"gme-{a.rev}"))
    p = subprocess.run([os.path.join(E, "bin", "llvm-cov"), "export", f"-instr-profile={os.path.join(work, 'all.profdata')}", binp],
                       check=True, capture_output=True, text=True)
    rows = uncovered_functions(json.loads(p.stdout), src)
    rows.sort(key=lambda r: (-r["uncovered_regions"], r["file"], r["first_line"]))
    path = os.path.join(ROOT, "results", f"gaps_{a.stage}.csv")
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    per_file = {}
    for r in rows:
        d = per_file.setdefault(r["file"], [0, 0])
        d[0] += r["uncovered_regions"]; d[1] += 1
    print(f"{len(rows)} functions with uncovered regions -> {path}")
    for fn, (u, n) in sorted(per_file.items(), key=lambda kv: -kv[1][0])[:a.top]:
        print(f"  {fn}: {u} uncovered regions in {n} functions")


if __name__ == "__main__":
    main()
