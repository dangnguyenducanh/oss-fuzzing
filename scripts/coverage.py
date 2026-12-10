#!/usr/bin/env python3
"""One coverage method for the baseline and for every later stage (SPEC 5.6).

Metric: llvm-cov line coverage of the library sources (gme/*.cpp, gme/*.h) from the `cov` build, where every harness is
linked with --whole-archive so a file nothing calls is counted with 0% (not left out of the denominator).
Views: core = gme/ without gme/ext/ (headline), core+ext = also gme/ext/emu2413.c.

Usage:
  python scripts/coverage.py baseline [--rev head]
      "Before" numbers: the upstream demos/tests built with the same coverage flags (build.sh upstream-cov), no fuzzing.
      Y_ctest = what `ctest` runs; Y_all = ctest + demo_mem on test.vgz + demo_multi on test.nsf (every upstream
      program on every input the project ships).
  python scripts/coverage.py stage NAME CORPUS_ROOT [--rev head] [--cpu-h H] [--max-len N]
      Replay every corpus under CORPUS_ROOT/<harness or fmt>/ with the matching cov harness (libFuzzer -runs=0).
      NAME is a stage label (S0 = seeds only, C1 = round 1, C2 = final).
Output: results/coverage_stages.csv (one row per stage) and results/coverage_by_file.csv (one row per stage and file).
Running a command twice gives identical numbers (profile dirs are rebuilt from scratch; replay is deterministic).
"""
import argparse
import csv
import glob
import hashlib
import json
import os
import shutil
import subprocess
import sys

import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
E = os.path.expanduser(os.environ.get("E", "~/miniconda3/envs/swecy"))
PROFDATA = os.path.join(E, "bin", "llvm-profdata")
LLVMCOV = os.path.join(E, "bin", "llvm-cov")
STAGE_CSV = os.path.join(ROOT, "results", "coverage_stages.csv")
FILE_CSV = os.path.join(ROOT, "results", "coverage_by_file.csv")
STAGE_FIELDS = ["stage", "rev", "corpus", "harnesses", "cpu_h",
                "core_lines_cov", "core_lines_total", "core_line_pct",
                "core_funcs_cov", "core_funcs_total", "core_func_pct",
                "core_regions_cov", "core_regions_total", "core_region_pct",
                "coreext_lines_cov", "coreext_lines_total", "coreext_line_pct", "files_in_denominator", "excluded_inputs"]
FILE_FIELDS = ["stage", "rev", "file", "lines_cov", "lines_total", "line_pct", "funcs_cov", "funcs_total"]


def src_dir(rev):
    return os.path.realpath(os.path.join(ROOT, "data", "gme-src" if rev == "head" else f"gme-{rev}"))


def summarize(export, src_prefix):
    """Reduce an `llvm-cov export` JSON to per-file numbers for the library sources only.

    The filter is a path-prefix test on the absolute file name (not a regex): <src>/gme/ is the library, <src>/gme/ext/ is the
    bundled emu2413. Harnesses, zlib, system headers and the demos fall outside the prefix and are dropped.
    Returns {"files": {relpath: {...}}, "core": {...}, "coreext": {...}}.
    """
    lib = os.path.join(src_prefix, "gme") + os.sep
    ext = os.path.join(src_prefix, "gme", "ext") + os.sep
    files = {}
    for f in export["data"][0]["files"]:
        name = os.path.realpath(f["filename"])
        if not name.startswith(lib):
            continue
        s = f["summary"]
        files[os.path.relpath(name, src_prefix)] = {
            "ext": name.startswith(ext),
            "lines_cov": s["lines"]["covered"], "lines_total": s["lines"]["count"],
            "funcs_cov": s["functions"]["covered"], "funcs_total": s["functions"]["count"],
            "regions_cov": s["regions"]["covered"], "regions_total": s["regions"]["count"],
        }
    def total(sel):
        keys = ["lines_cov", "lines_total", "funcs_cov", "funcs_total", "regions_cov", "regions_total"]
        return {k: sum(v[k] for v in files.values() if sel(v)) for k in keys}
    return {"files": files, "core": total(lambda v: not v["ext"]), "coreext": total(lambda v: True)}


def pct(a, b):
    return round(100.0 * a / b, 2) if b else 0.0


def run(cmd, **kw):
    return subprocess.run(cmd, check=True, **kw)


def export_summary(profdata, objects):
    """llvm-cov export with several -object arguments: the first is the whole-archive binary that defines every function."""
    cmd = [LLVMCOV, "export", "-summary-only", f"-instr-profile={profdata}", objects[0]]
    for o in objects[1:]:
        cmd += ["-object", o]
    out = subprocess.run(cmd, check=True, capture_output=True, text=True).stdout
    return json.loads(out)


def merge(profdir, out):
    raws = sorted(glob.glob(os.path.join(profdir, "*.profraw")))
    if not raws:
        raise SystemExit(f"no .profraw files in {profdir}: nothing ran, or the binary was not built with the cov flavour")
    run([PROFDATA, "merge", "-sparse", *raws, "-o", out])


def denominator_binary(rev):
    """Any cov harness works as the whole-archive denominator; fuzz_open_any is always built."""
    p = os.path.join(ROOT, "data", "build", rev, "cov", "bin", "fuzz_open_any")
    if not os.path.exists(p):
        raise SystemExit(f"{p} missing: run scripts/build.sh cov --rev {rev}")
    return p


def write_rows(stage, rev, corpus, harnesses, cpu_h, summ):
    os.makedirs(os.path.join(ROOT, "results"), exist_ok=True)
    c, ce = summ["core"], summ["coreext"]
    row = dict(stage=stage, rev=rev, corpus=corpus, harnesses=harnesses, cpu_h=cpu_h,
               core_lines_cov=c["lines_cov"], core_lines_total=c["lines_total"], core_line_pct=pct(c["lines_cov"], c["lines_total"]),
               core_funcs_cov=c["funcs_cov"], core_funcs_total=c["funcs_total"], core_func_pct=pct(c["funcs_cov"], c["funcs_total"]),
               core_regions_cov=c["regions_cov"], core_regions_total=c["regions_total"], core_region_pct=pct(c["regions_cov"], c["regions_total"]),
               coreext_lines_cov=ce["lines_cov"], coreext_lines_total=ce["lines_total"], coreext_line_pct=pct(ce["lines_cov"], ce["lines_total"]),
               files_in_denominator=len(summ["files"]), excluded_inputs=summ.get("excluded_inputs", ""))
    old = [r for r in csv.DictReader(open(STAGE_CSV))] if os.path.exists(STAGE_CSV) else []
    old = [r for r in old if not (r["stage"] == stage and r["rev"] == rev)]   # re-running a stage replaces its row
    with open(STAGE_CSV, "w", newline="") as f:
        w = csv.DictWriter(f, STAGE_FIELDS)
        w.writeheader()
        w.writerows(old + [row])
    oldf = [r for r in csv.DictReader(open(FILE_CSV))] if os.path.exists(FILE_CSV) else []
    oldf = [r for r in oldf if not (r["stage"] == stage and r["rev"] == rev)]   # same stage name exists for head and 0.6.5
    with open(FILE_CSV, "w", newline="") as f:
        w = csv.DictWriter(f, FILE_FIELDS)
        w.writeheader()
        w.writerows(oldf)
        for name, v in sorted(summ["files"].items()):
            w.writerow(dict(stage=stage, rev=rev, file=name, lines_cov=v["lines_cov"], lines_total=v["lines_total"],
                            line_pct=pct(v["lines_cov"], v["lines_total"]), funcs_cov=v["funcs_cov"], funcs_total=v["funcs_total"]))
    print(f"{stage}: core line {row['core_line_pct']}% ({c['lines_cov']}/{c['lines_total']}), "
          f"function {row['core_func_pct']}%, region {row['core_region_pct']}%, core+ext line {row['coreext_line_pct']}%")
    return row


def baseline(rev):
    bd = os.path.join(ROOT, "data", "build", rev, "upstream-cov", "cmake")
    demo = os.path.join(bd, "demo")
    for b in ("demo", "demo_mem", "demo_multi"):
        if not os.path.exists(os.path.join(demo, b)):
            raise SystemExit(f"{b} missing: run scripts/build.sh upstream-cov --rev {rev}")
    work = os.path.join(ROOT, "data", "cov_work", f"baseline-{rev}")
    shutil.rmtree(work, ignore_errors=True)
    for stage in ("ctest", "all"):
        os.makedirs(os.path.join(work, "prof_" + stage))
    env = dict(os.environ, CUDA_VISIBLE_DEVICES="")

    # 1. ctest: the project's own test suite (sanity_test_NSF runs `demo`, check_proper_NSF_output compares sha256 of out.wav)
    env1 = dict(env, LLVM_PROFILE_FILE=os.path.join(work, "prof_ctest", "ctest_%p.profraw"))
    r = subprocess.run(["ctest", "--output-on-failure"], cwd=bd, env=env1, capture_output=True, text=True)
    print(r.stdout.strip().splitlines()[-3:] if r.stdout else r.stderr)
    ctest_ok = r.returncode == 0
    # 2. the other upstream programs on the other shipped inputs, run in a scratch cwd (they write out.wav)
    scratch = os.path.join(work, "run")
    os.makedirs(scratch)
    src = src_dir(rev)
    for name in ("test.nsf", "test.vgz"):
        shutil.copy(os.path.join(src, name), scratch)
    env2 = dict(env, LLVM_PROFILE_FILE=os.path.join(work, "prof_all", "demo_%p.profraw"))
    for prog, arg in (("demo_mem", "test.vgz"), ("demo_multi", "test.nsf")):
        run([os.path.join(demo, prog), arg], cwd=scratch, env=env2, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL)
    for f in glob.glob(os.path.join(work, "prof_ctest", "*.profraw")):      # Y_all includes everything ctest ran
        shutil.copy(f, os.path.join(work, "prof_all"))
    objs = [denominator_binary(rev)] + [os.path.join(demo, b) for b in ("demo", "demo_mem", "demo_multi")]
    rows = []
    for stage, label in (("ctest", "Y_ctest"), ("all", "Y_all")):
        pd = os.path.join(work, f"{stage}.profdata")
        merge(os.path.join(work, "prof_" + stage), pd)
        summ = summarize(export_summary(pd, objs), src_dir(rev))
        what = "ctest only (sanity_test_NSF + checksum, ctest %s)" % ("passed" if ctest_ok else "FAILED") if stage == "ctest" \
            else "ctest + demo_mem(test.vgz) + demo_multi(test.nsf)"
        rows.append(write_rows(label, rev, what, "upstream demos", 0, summ))
    return rows


def drop_crashing_files(binp, ml, view, work, env):
    """Run the harness once per file of view (-runs=1, 20 s limit; a hung crash handler counts as a failure) and unlink every file that makes it exit with an error or hang. Returns the count."""
    dropped = 0
    for f in sorted(os.listdir(view)):
        path = os.path.join(view, f)
        try:
            rc = subprocess.run([binp, "-runs=1", f"-max_len={ml}", "-timeout=60", f"-artifact_prefix={work}/single-", path], env=env,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, cwd=work, timeout=20).returncode
        except subprocess.TimeoutExpired:
            rc = -1
        if rc != 0:
            os.unlink(path)
            dropped += 1
    for b in glob.glob(os.path.join(work, "single-*")):
        os.unlink(b)
    return dropped


def replay_dir(binp, ml, cdir, view, work, env):
    """Run the cov harness once over every file of cdir; returns how many files had to be dropped because they crashed it.
    The cov build has no sanitizer, so a corpus file that only misbehaves under ASan's allocator layout (an uninitialised read, say)
    can SEGV here. Work on a hard-linked copy (view) of the corpus, drop the file that crashed and replay again. The caller reports
    the number of dropped files so the loss is visible. The real corpus is never touched."""
    os.makedirs(view)
    for f in os.listdir(cdir):
        os.link(os.path.join(cdir, f), os.path.join(view, f))
    excluded = 0
    while True:
        # -runs=0 with a corpus dir: libFuzzer executes every file once and exits. -timeout is generous: no sanitizers here.
        try:
            rc = subprocess.run([binp, "-runs=0", f"-max_len={ml}", "-timeout=60", f"-artifact_prefix={work}/", view], env=env,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, cwd=work, timeout=1200).returncode
        except subprocess.TimeoutExpired:       # libFuzzer's own crash handler can hang when the heap is corrupted
            rc = -1
        if rc == 0:
            return excluded
        bad = [b for pre in ("crash-", "timeout-", "oom-") for b in glob.glob(os.path.join(work, pre + "*"))]
        if not bad:
            # No artifact: the process died (abort in the allocator, a hung crash handler) before libFuzzer could save the input, which
            # happens when a file corrupts the heap of this sanitizer-free build. Find the files by running them one at a time.
            n = drop_crashing_files(binp, ml, view, work, env)
            if n == 0:
                raise subprocess.CalledProcessError(rc, binp)
            excluded += n
            continue
        for b in bad:
            sha = os.path.basename(b).split("-", 1)[1]
            for f in os.listdir(view):
                if hashlib.sha1(open(os.path.join(view, f), "rb").read()).hexdigest() == sha:
                    os.unlink(os.path.join(view, f)); excluded += 1
            os.unlink(b)


def replay_stage(name, corpus_root, rev, max_len=0):
    """Replay every corpus under corpus_root on the cov build and return (summary, number of harnesses used). Writes no CSV, so
    several stages can run in parallel processes (scripts/ablation.py does that)."""
    harnesses = yaml.safe_load(open(os.path.join(ROOT, "scripts", "jobs", "harnesses.yaml")))
    bindir = os.path.join(ROOT, "data", "build", rev, "cov", "bin")
    work = os.path.join(ROOT, "data", "cov_work", f"{name}-{rev}")
    shutil.rmtree(work, ignore_errors=True)
    prof = os.path.join(work, "prof")
    os.makedirs(prof)
    used = []
    excluded = 0
    objs = [denominator_binary(rev)]
    for d in sorted(os.listdir(corpus_root)):
        h = d if d.startswith("fuzz_") else "fuzz_" + d
        binp = os.path.join(bindir, h)
        cdir = os.path.join(corpus_root, d)
        if not os.path.isdir(cdir) or h not in harnesses or not os.path.exists(binp):
            continue
        ml = max_len or harnesses[h]["max_len"]
        env = dict(os.environ, LLVM_PROFILE_FILE=os.path.join(prof, h + "_%m.profraw"), CUDA_VISIBLE_DEVICES="")
        # The cov build has no sanitizer, so a corpus file that only misbehaves under ASan's allocator layout (an uninitialised read, say)
        # can SEGV here. Work on a hard-linked copy of the corpus, drop the file that crashed and replay again; the number of dropped
        # files is reported (summ["excluded_inputs"]) so the loss is visible. Never touch the real corpus.
        excluded += replay_dir(binp, ml, cdir, os.path.join(work, "in", d), work, env)
        used.append(h)
        if binp not in objs:
            objs.append(binp)
    pd = os.path.join(work, "all.profdata")
    merge(prof, pd)
    summ = summarize(export_summary(pd, objs), src_dir(rev))
    summ["excluded_inputs"] = excluded
    shutil.rmtree(os.path.join(work, "in"), ignore_errors=True)
    shutil.rmtree(prof, ignore_errors=True)       # raw profiles are large and not needed once merged
    return summ, len(used)


def stage(name, corpus_root, rev, cpu_h, max_len):
    summ, n = replay_stage(name, corpus_root, rev, max_len)
    return write_rows(name, rev, os.path.relpath(corpus_root, ROOT), n, cpu_h, summ)


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("baseline"); b.add_argument("--rev", default="head")
    s = sub.add_parser("stage"); s.add_argument("name"); s.add_argument("corpus_root")
    s.add_argument("--rev", default="head"); s.add_argument("--cpu-h", default=""); s.add_argument("--max-len", type=int, default=0)
    a = ap.parse_args()
    if a.cmd == "baseline":
        baseline(a.rev)
    else:
        stage(a.name, os.path.abspath(a.corpus_root), a.rev, a.cpu_h, a.max_len)


if __name__ == "__main__":
    main()
