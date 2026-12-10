#!/usr/bin/env python3
"""Leak pass (SPEC 5.6): replay the final corpora once on a sanitizer build with LeakSanitizer enabled. Fork-mode runs have detect_leaks=0 because a
leak report at every restart would cost more than the run, so leaks are checked here, once, per harness.

  python scripts/leakpass.py CORPUS_ROOT [--rev head-patched]

One `-runs=0` replay per harness (libFuzzer runs every file once; LeakSanitizer reports at exit). A corpus file that crashes the build is dropped from a
hard-linked working copy and counted, as in coverage.py. Leaks are other defects, never memory-safety bugs (SPEC 5.7); public output
results/leakpass.csv has totals only (harnesses replayed, how many reported a leak, leaked bytes and allocations summed); the leaking stacks stay
in private/triage/leakpass/. CPU is added to the ledger.
"""
import argparse
import csv
import glob
import hashlib
import os
import re
import resource
import shutil
import subprocess
import sys

import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import triage  # noqa: E402


def leak_summary(text):
    """(bytes, allocations) from the leak summary line of ASan/LSan (N byte(s) leaked in M allocation(s)), or None."""
    m = re.search(r"SUMMARY: (?:Address|Leak)Sanitizer: (\d+) byte\(s\) leaked in (\d+) allocation\(s\)", text)
    return (int(m.group(1)), int(m.group(2))) if m else None


def replay(h, corpus, core, rev, hy, work):
    view = os.path.join(work, h)
    shutil.rmtree(view, ignore_errors=True)
    os.makedirs(view)
    for f in os.listdir(corpus):
        os.link(os.path.join(corpus, f), os.path.join(view, f))
    env = triage.sanitizer_env(True)
    env["ASAN_OPTIONS"] = env["ASAN_OPTIONS"].replace("detect_leaks=0", "detect_leaks=1")
    dropped = 0
    while True:
        p = subprocess.run(["taskset", "-c", str(core), triage.binary(rev, h), "-runs=0", f"-max_len={hy[h]['max_len']}", "-timeout=60",
                            "-rss_limit_mb=2048", f"-artifact_prefix={work}/{h}-", view], capture_output=True, text=True, errors="replace", env=env, cwd=work)
        bad = [b for pre in ("crash-", "timeout-", "oom-") for b in glob.glob(os.path.join(work, f"{h}-{pre}*"))]
        if re.search(r"ERROR: (?:Leak)Sanitizer", p.stderr):
            # libFuzzer turns a leak found at exit into a "crash" (exit 1) and saves the EMPTY unit as the artifact; no corpus file is to blame, so
            # looking for the file to drop would restart the replay for ever (the first version of this loop did, 20 minutes of CPU for nothing).
            for b in bad:
                os.unlink(b)
            bad = []
        if p.returncode in (0, 23) or not bad:
            return dict(harness=h, files=len(os.listdir(view)), dropped=dropped, rc=p.returncode, leak=leak_summary(p.stderr), text=p.stderr)
        for b in bad:
            sha = os.path.basename(b).split("-", 2)[2]
            for f in os.listdir(view):
                if hashlib.sha1(open(os.path.join(view, f), "rb").read()).hexdigest() == sha:
                    os.unlink(os.path.join(view, f)); dropped += 1
            os.unlink(b)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("corpus_root")
    ap.add_argument("--rev", default="head-patched")
    a = ap.parse_args()
    hy = yaml.safe_load(open(os.path.join(ROOT, "scripts", "jobs", "harnesses.yaml")))
    root = os.path.abspath(a.corpus_root)
    hs = [h for h in sorted(os.listdir(root)) if h in hy and os.path.exists(triage.binary(a.rev, h))]
    work = os.path.join(ROOT, "data", "tmp", "leakpass")
    os.makedirs(work, exist_ok=True)
    priv = os.path.join(ROOT, "private", "triage", "leakpass")
    os.makedirs(priv, exist_ok=True)
    ru0 = resource.getrusage(resource.RUSAGE_CHILDREN)
    res = triage.run_parallel(hs, lambda h, core: replay(h, os.path.join(root, h), core, a.rev, hy, work))
    for r in res:
        open(os.path.join(priv, r["harness"] + ".txt"), "w").write(r["text"])
    leaking = [r for r in res if r["leak"]]
    with open(os.path.join(ROOT, "results", "leakpass.csv"), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["harnesses_replayed", "corpus_files", "files_dropped_because_they_crash", "harnesses_with_a_leak_report", "leaked_bytes_total", "leaked_allocations_total"])
        w.writerow([len(res), sum(r["files"] for r in res), sum(r["dropped"] for r in res), len(leaking), sum(r["leak"][0] for r in leaking), sum(r["leak"][1] for r in leaking)])
    print(f"{len(res)} harnesses, {len(leaking)} with a leak report")
    triage.account_cpu("leakpass", ru0)


if __name__ == "__main__":
    main()
