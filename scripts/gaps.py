#!/usr/bin/env python3
"""Gap analysis (SPEC 5.6): which functions of the library did a stage not reach, and how much of each?

  python scripts/gaps.py STAGE [--rev head] [--top 15]
  python scripts/gaps.py compare STAGE_A STAGE_B [--rev head] [--min-missing 40]
      before/after per file (lines missing in A and in B, from results/coverage_by_file.csv) and the number of functions that A never called
      and B did (from results/gaps_<STAGE>.csv): results/gaps_<A>_to_<B>.csv. This is the number every decision in docs/GAPS.md quotes.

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
import sys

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


def compare_files(rows_a, rows_b, min_missing=40):
    """[(file, total, missing_a, missing_b)] for files with at least min_missing lines missing in A, most missing first. rows_*: dicts of
    coverage_by_file.csv rows of one stage and revision."""
    out = []
    for f, a in rows_a.items():
        b = rows_b.get(f)
        if b is None:
            continue
        ma, mb = int(a["lines_total"]) - int(a["lines_cov"]), int(b["lines_total"]) - int(b["lines_cov"])
        if ma >= min_missing:
            out.append((f, int(a["lines_total"]), ma, mb))
    return sorted(out, key=lambda r: -r[2])


def newly_called(gaps_a, gaps_b):
    """Functions that stage A never called (called == 0 in its gap list) and that are called or fully covered in B (absent from B's gap list or called)."""
    never_a = {(r["file"], r["function"]) for r in gaps_a if r["called"] == "0"}
    still_b = {(r["file"], r["function"]) for r in gaps_b if r["called"] == "0"}
    return sorted(never_a - still_b), len(never_a), len(still_b)


def compare(a_stage, b_stage, rev, min_missing):
    rows = {}
    for st in (a_stage, b_stage):
        rows[st] = {r["file"]: r for r in csv.DictReader(open(os.path.join(ROOT, "results", "coverage_by_file.csv"))) if r["stage"] == st and r["rev"] == rev}
    files = compare_files(rows[a_stage], rows[b_stage], min_missing)
    path = os.path.join(ROOT, "results", f"gaps_{a_stage}_to_{b_stage}.csv")
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["file", "lines_total", f"missing_{a_stage}", f"missing_{b_stage}", "lines_gained"])
        for fn, tot, ma, mb in files:
            w.writerow([fn, tot, ma, mb, ma - mb])
    ga = list(csv.DictReader(open(os.path.join(ROOT, "results", f"gaps_{a_stage}.csv"))))
    gb = list(csv.DictReader(open(os.path.join(ROOT, "results", f"gaps_{b_stage}.csv"))))
    newly, na, nb = newly_called(ga, gb)
    print(f"{len(files)} files with >= {min_missing} lines missing in {a_stage} -> {path}")
    print(f"functions never called in {a_stage}: {na}; still never called in {b_stage}: {nb}; newly called: {len(newly)}")
    for fn, tot, ma, mb in files[:12]:
        print(f"  {fn}: missing {ma} -> {mb} (of {tot})")


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "compare":
        ap = argparse.ArgumentParser()
        ap.add_argument("cmd"); ap.add_argument("a"); ap.add_argument("b")
        ap.add_argument("--rev", default="head"); ap.add_argument("--min-missing", type=int, default=40)
        x = ap.parse_args()
        return compare(x.a, x.b, x.rev, x.min_missing)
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
