#!/usr/bin/env python3
"""Public findings table from the private register (SPEC 5.7, 8 and 9.3 table 5).

  python scripts/findings.py summary     read private/findings.csv, write results/findings_summary.csv (class, count, status only)

private/findings.csv has one row per root cause (never committed; it names components of unfixed bugs):
  id, class (a class of SPEC 5.7 step 6), counts_toward_k (yes|no), verdict, upstream_status, regression (pass|fail|none), report, note
verdict: new | already-public | already-fixed | not-a-memory-bug.  upstream_status: unreported | public-unfixed | fixed.
The public CSV groups by (class, status) where status is
  "report drafted, not yet sent"                              verdict new, memory-safety class, a draft report exists
  "already public (reproduced, not counted)"               verdict already-public
  "fixed upstream (reproduced, not counted)"               verdict already-fixed
  "not counted: <reason>"                                  everything else (undefined behaviour only, slow input, unbounded allocation, ...)
A row with counts_toward_k=yes that has no passing regression test or no report is listed as "incomplete" so it cannot be counted by mistake.
No component, file, function or line is written.
"""
import csv
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REG = os.path.join(ROOT, "private", "findings.csv")
OUT = os.path.join(ROOT, "results", "findings_summary.csv")


def status_of(r):
    if r["counts_toward_k"] == "yes" and r["verdict"] == "new":
        if r["regression"] == "pass" and r["report"]:
            return "report drafted, not yet sent"
        return "incomplete (no regression test or no report yet)"
    if r["verdict"] == "already-public":
        return "already public (reproduced, not counted)"
    if r["verdict"] == "already-fixed":
        return "fixed upstream (reproduced, not counted)"
    return "not counted: " + ("undefined behaviour only" if r["class"] == "ub-non-memory" else
                              "slow input or hang" if r["class"] == "slow-or-hang" else
                              "unbounded allocation" if r["class"] == "unbounded-allocation" else
                              "leak" if r["class"] == "leak" else
                              "not a memory-safety class" if r["counts_toward_k"] != "yes" else "see register")


def summarize(rows):
    """[(class, count, status)] sorted, one line per (class, status)."""
    agg = {}
    for r in rows:
        k = (r["class"], status_of(r))
        agg[k] = agg.get(k, 0) + 1
    return sorted((c, n, s) for (c, s), n in agg.items())


def main():
    rows = list(csv.DictReader(open(REG)))
    res = summarize(rows)
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["class", "count", "status"])
        w.writerows(res)
    k = sum(1 for r in rows if status_of(r) == "report drafted, not yet sent")
    print(f"{len(rows)} root causes, K = {k}; wrote {OUT}")
    for c, n, s in res:
        print(f"  {c:24s} {n}  {s}")


if __name__ == "__main__":
    if sys.argv[1:] != ["summary"]:
        print(__doc__)
        sys.exit(2)
    main()
