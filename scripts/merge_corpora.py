#!/usr/bin/env python3
"""Corpus minimisation with libFuzzer's -merge=1 (SPEC 5.2), one harness per core on the project's five cores.

  python scripts/merge_corpora.py r2 [--rev head-patched]
      Start corpora of round 2: for every harness the round-1 start corpus (data/merged/r1) plus what round 1 added (data/corpora/r1/1) plus its seed
      directory (the four API-level harnesses of step 3 have only their seeds), reduced with -merge=1 on the fuzz-forward build. Output: data/merged/r2/.
  python scripts/merge_corpora.py union STAGE DIR [DIR ...]
      Hard-link union of the per-harness corpora under each DIR into data/union/STAGE/<harness>/ (no CPU, no minimisation). This is the corpus of a
      coverage stage: "everything the campaign kept up to that point" (round-1 start corpus + round-1 output, and so on).
  python scripts/merge_corpora.py r1 [--rev head-patched]
      Start corpora of round 1 on HEAD: for every harness, the corpora its ablation arm PSD built on tag 0.6.5 (both repetitions) plus
      its seed directory, reduced to the files that add coverage on the HEAD build. fuzz_open_any starts from the corpora of arm U
      plus every seed directory; fuzz_sp2 (no loader in 0.6.5) and fuzz_m3u (not in the ablation) start from their seeds.
      Output: data/merged/r1/<harness>/ ; the CPU used is added to the ledger.

Why merge instead of copying: -merge=1 keeps a file only if it reaches an edge no kept file reaches on THIS build, so the start corpus of
round 1 is small (fork-mode jobs re-read their whole corpus at every restart) and carries what the 0.6.5 runs learned, minus what
the 0.6.6 changes made unreachable. A file that crashes the build is skipped by -merge (it restarts after the crash).
"""
import argparse
import glob
import os
import resource
import shutil
import subprocess
import sys

import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import run_queue   # noqa: E402
import triage      # noqa: E402

FORMATS_065 = "ay gbs gym hes kss nsf nsfe sap spc vgm vgz".split()


def inputs_for(harness, what="r1"):
    """Directories (relative to ROOT) whose files are merged for this harness."""
    seeds = lambda f: [f"seeds/{f}"]
    if what == "r2":
        if harness == "fuzz_open_any":
            return [f"data/merged/r1/{harness}", f"data/corpora/r1/1/{harness}"] + [f"seeds/{d}" for d in sorted(os.listdir(os.path.join(ROOT, "seeds")))]
        return [f"data/merged/r1/{harness}", f"data/corpora/r1/1/{harness}"] + seeds(harness[len("fuzz_"):])
    if harness == "fuzz_open_any":
        return [f"data/corpora/abl-U/{r}/fuzz_open_any" for r in (1, 2)] + [f"seeds/{d}" for d in sorted(os.listdir(os.path.join(ROOT, "seeds")))]
    fmt = harness[len("fuzz_"):]
    if fmt in FORMATS_065:
        return [f"data/corpora/abl-PSD/{r}/{harness}" for r in (1, 2)] + seeds(fmt)
    return seeds(fmt)


def merge_one(harness, rev, core, out_root, what="r1"):
    out = os.path.join(out_root, harness)
    shutil.rmtree(out, ignore_errors=True)
    os.makedirs(out)
    ml = yaml.safe_load(open(os.path.join(ROOT, "scripts", "jobs", "harnesses.yaml")))[harness]["max_len"]
    dirs = [os.path.join(ROOT, d) for d in inputs_for(harness, what) if os.path.isdir(os.path.join(ROOT, d))]
    cmd = ["taskset", "-c", str(core), triage.binary(rev, harness), "-merge=1", f"-max_len={ml}", "-timeout=10", "-rss_limit_mb=2048",
           "-malloc_limit_mb=1024", out] + dirs
    p = subprocess.run(cmd, capture_output=True, text=True, errors="replace", env=triage.sanitizer_env(False), cwd=os.path.join(ROOT, "data", "tmp"))
    n_in = sum(len(os.listdir(d)) for d in dirs)
    return dict(harness=harness, files_in=n_in, files_out=len(os.listdir(out)), bytes_out=sum(os.path.getsize(os.path.join(out, f)) for f in os.listdir(out)),
                rc=p.returncode)


def union(stage, dirs):
    """Hard-link union (file names are sha1 of the content, so equal files collapse). A stage replay reads this directory."""
    out_root = os.path.join(ROOT, "data", "union", stage)
    shutil.rmtree(out_root, ignore_errors=True)
    n = {}
    for d in dirs:
        d = os.path.join(ROOT, d)
        for h in sorted(os.listdir(d)):
            src = os.path.join(d, h)
            if not os.path.isdir(src):
                continue
            dst = os.path.join(out_root, h)
            os.makedirs(dst, exist_ok=True)
            for f in os.listdir(src):
                if not os.path.exists(os.path.join(dst, f)):
                    os.link(os.path.join(src, f), os.path.join(dst, f))
            n[h] = len(os.listdir(dst))
    print(f"union {stage}: {sum(n.values())} files in {len(n)} harnesses -> {out_root}")


def main():
    if len(sys.argv) > 3 and sys.argv[1] == "union":
        return union(sys.argv[2], sys.argv[3:])
    ap = argparse.ArgumentParser()
    ap.add_argument("what", choices=["r1", "r2"])
    ap.add_argument("--rev", default="head-patched")
    a = ap.parse_args()
    out_root = os.path.join(ROOT, "data", "merged", a.what)
    harnesses = [h for h in yaml.safe_load(open(os.path.join(ROOT, "scripts", "jobs", "harnesses.yaml"))) if os.path.exists(triage.binary(a.rev, h))]
    ru0 = resource.getrusage(resource.RUSAGE_CHILDREN)
    res = triage.run_parallel(harnesses, lambda h, core: merge_one(h, a.rev, core, out_root, a.what))
    for r in sorted(res, key=lambda r: r["harness"]):
        print(r)
    triage.account_cpu(f"merge-{a.what}", ru0)


if __name__ == "__main__":
    main()
