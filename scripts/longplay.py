#!/usr/bin/env python3
"""Long-play replay (SPEC 5.3.2, 5.6): play 30 s of audio of a sample of every final corpus on the sanitizer build, outside libFuzzer.

  python scripts/longplay.py CORPUS_ROOT [--per-harness 30] [--seconds 30] [--rev head]
  python scripts/longplay.py recheck [--seconds 30]     replay every timeout of the last run on the plain build of head (no sanitizer, native speed, 120 s limit,
                                                        SPEC 5.7 step 7): it finishes = "slow input", it does not = "hang"; appends the counts to results/longplay.csv

CORPUS_ROOT has one directory per format harness (data/union/c2/<fuzz_ay>/...). The 12 format harnesses are replayed (the API-level ones have no single music
file as input). For each harness a fixed random sample (seed 1) of N files is played with fuzz/longplay.cc, one process per file, five at a time on the
project's cores. A sanitizer report or a timeout is saved in private/crashes/longplay/ (never committed) and counted. Public output: results/longplay.csv with
totals (files, seconds of audio, reports by class); which harness a report came from stays in private/triage/longplay.csv. CPU is added to the ledger.
"""
import argparse
import csv
import os
import random
import resource
import shutil
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import triage  # noqa: E402

FORMATS = "ay gbs gym hes kss nsf nsfe sap sp2 spc vgm vgz".split()


def sample_files(corpus_root, per_harness):
    """[(fmt, path)]: a fixed sample (random.Random(1)) of up to per_harness files of each format harness, sorted by name first so the sample is stable."""
    rng = random.Random(1)
    out = []
    for fmt in FORMATS:
        d = os.path.join(corpus_root, f"fuzz_{fmt}")
        if not os.path.isdir(d):
            continue
        files = sorted(os.listdir(d))
        for f in rng.sample(files, min(per_harness, len(files))):
            out.append((fmt, os.path.join(d, f)))
    return out


def classify_run(rc, text):
    """('ok'|'timeout'|class name, report) from one longplay run."""
    if rc == 124 or rc == -9:
        return "timeout", None
    if rc == 0:
        return "ok", None
    rep = triage.parse_report(text)
    if rep["kind"] == "none":
        return "crash-no-report", rep
    cls, _ms = triage.classify(rep)
    return cls, rep


def recheck(seconds):
    """Native-speed replay of the timeouts of the last run (private/triage/longplay.csv). The sanitizer build is about 20x slower than a release build, so a
    timeout there is only a "slow input" if the plain build finishes; the slowest finishing time is reported because SPEC 5.7 step 7 calls an input a problem
    only when it takes more than 10 s natively."""
    rows = [r for r in csv.DictReader(open(os.path.join(ROOT, "private", "triage", "longplay.csv"))) if r["kind"] == "timeout"]
    binp = os.path.join(ROOT, "data", "build", "head", "plain", "bin", "longplay")
    outdir = os.path.join(ROOT, "private", "crashes", "longplay")

    def one(r, core):
        t0 = time.time()
        try:
            rc = subprocess.run(["taskset", "-c", str(core), "timeout", "120", binp, r["fmt"], str(seconds), os.path.join(outdir, f"{r['fmt']}-{r['file']}")],
                                capture_output=True, text=True, errors="replace").returncode
        except Exception:  # noqa: BLE001
            rc = -2
        return dict(kind="slow-input-finishes" if rc == 0 else "hang" if rc == 124 else f"exit-{rc}", wall=round(time.time() - t0, 1), load1=os.getloadavg()[0])
    ru0 = resource.getrusage(resource.RUSAGE_CHILDREN)
    res = triage.run_parallel(rows, one)
    path = os.path.join(ROOT, "results", "longplay.csv")
    lines = [l for l in open(path).read().splitlines() if not l.startswith("native-recheck")]
    counts = {}
    for r in res:
        counts[r["kind"]] = counts.get(r["kind"], 0) + 1
    for k, v in sorted(counts.items()):
        lines.append(f"native-recheck,{seconds},{k},{v}")
    if res:
        lines.append(f"native-recheck-slowest-wall-s,{seconds},{max(r['wall'] for r in res)},load1 {max(r['load1'] for r in res):.0f} at the end")
    open(path, "w").write("\n".join(lines) + "\n")
    print(counts, "slowest wall", max((r["wall"] for r in res), default=0))
    triage.account_cpu("longplay-recheck", ru0)


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "recheck":
        ap = argparse.ArgumentParser()
        ap.add_argument("cmd"); ap.add_argument("--seconds", type=float, default=30)
        return recheck(ap.parse_args().seconds)
    ap = argparse.ArgumentParser()
    ap.add_argument("corpus_root")
    ap.add_argument("--per-harness", type=int, default=30)
    ap.add_argument("--seconds", type=float, default=30)
    ap.add_argument("--rev", default="head")
    a = ap.parse_args()
    binp = os.path.join(ROOT, "data", "build", a.rev, "fuzz", "bin", "longplay")
    items = sample_files(os.path.abspath(a.corpus_root), a.per_harness)
    ru0 = resource.getrusage(resource.RUSAGE_CHILDREN)
    outdir = os.path.join(ROOT, "private", "crashes", "longplay")
    os.makedirs(outdir, exist_ok=True)

    def one(it, core):
        fmt, path = it
        t0 = time.time()
        try:
            p = subprocess.run(["taskset", "-c", str(core), "timeout", "120", binp, fmt, str(a.seconds), path], capture_output=True, text=True, errors="replace",
                               env=triage.sanitizer_env(True))
            kind, rep = classify_run(p.returncode, p.stderr)
        except Exception as e:  # noqa: BLE001
            kind, rep = f"error:{e}", None
        if kind not in ("ok",):
            shutil.copy(path, os.path.join(outdir, f"{fmt}-{os.path.basename(path)}"))
        return dict(fmt=fmt, file=os.path.basename(path), kind=kind, key=triage.crash_key(rep, "longplay")[0] if rep and rep["kind"] != "none" else "", seconds=round(time.time() - t0, 1))
    res = triage.run_parallel(items, one)
    os.makedirs(os.path.join(ROOT, "private", "triage"), exist_ok=True)
    with open(os.path.join(ROOT, "private", "triage", "longplay.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, ["fmt", "file", "kind", "key", "seconds"])
        w.writeheader()
        w.writerows(sorted(res, key=lambda r: (r["fmt"], r["file"])))
    counts = {}
    for r in res:
        counts[r["kind"]] = counts.get(r["kind"], 0) + 1
    with open(os.path.join(ROOT, "results", "longplay.csv"), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["files_played", "audio_seconds_per_file", "result", "count"])
        for k, v in sorted(counts.items()):
            w.writerow([len(res), a.seconds, k, v])
    print(f"{len(res)} files, {counts}")
    triage.account_cpu("longplay", ru0)


if __name__ == "__main__":
    main()
