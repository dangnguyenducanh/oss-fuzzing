#!/usr/bin/env python3
"""Writes the job files for the queue runner (scripts/run_queue.py). The generated YAML is committed so a run can be read.

  python scripts/gen_jobs.py ablation      scripts/jobs/ablation.yaml   (SPEC 9.1: arms U, P, PS, PSD on tag 0.6.5, 2 reps)
  python scripts/gen_jobs.py r1            scripts/jobs/r1.yaml         (SPEC 9.2: round 1 on the pinned head, fuzz-forward build)
  python scripts/gen_jobs.py speed4        scripts/jobs/speed4.yaml     (step 3: 90 CPU-s smoke and speed run of the four new API-level harnesses)
  python scripts/gen_jobs.py r2            scripts/jobs/r2.yaml         (SPEC 9.2: round 2, 17 jobs on the fuzz-forward build, continuing the round-1 corpora)
  python scripts/gen_jobs.py r2b|r2c       scripts/jobs/r2b.yaml, r2c.yaml  (second part of the control job; round 2c on the build with all private patches)

Equal CPU per arm: U is one job of ARM_CPU_S CPU-seconds; P, PS and PSD are one job per format harness with ARM_CPU_S / n
CPU-seconds each, so every arm and repetition gets the same total (1.25 CPU-h). The runner stops a job on CPU time, not wall time.
"""
import os
import sys

import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ARM_CPU_S = 4500                     # 1.25 CPU-h per arm and repetition (SPEC 9.1)
REPS = (1, 2)
# 0.6.5 has no SNES sp2 loader (gme_sp2_type came later), so the per-format arms have 11 harnesses there.
FORMATS_065 = "ay gbs gym hes kss nsf nsfe sap spc vgm vgz".split()
U_SEEDS = ["seeds/nsf/upstream_test.bin", "seeds/vgz/upstream_test.bin"]   # what upstream ships


def wall_limit(cpu_s):
    """Safety limit only (the CPU budget ends the job): generous because another user's process shares cores 8 and 11."""
    return int(cpu_s * 3 + 600)


def job(name, harness, arm, rep, cpu_s, rev, **kw):
    d = dict(name=name, harness=harness, rev=rev, arm=arm, rep=rep, cpu_s=int(cpu_s), budget_s=wall_limit(cpu_s))
    d.update(kw)
    return d


def ablation():
    jobs = []
    for rep in REPS:                  # the two long jobs first, so they overlap the many short ones
        jobs.append(job(f"abl-U-r{rep}-fuzz_open_any", "fuzz_open_any", "abl-U", rep, ARM_CPU_S, "0.6.5",
                        seeds=list(U_SEEDS), dict=None))
    per = ARM_CPU_S // len(FORMATS_065)
    for h in FORMATS_065:             # arms interleaved per harness and repetition: they see the same host load
        for rep in REPS:
            for arm, extra in (("P", dict(seeds=[], dict=None)), ("PS", dict(dict=None)), ("PSD", {})):
                jobs.append(job(f"abl-{arm}-r{rep}-fuzz_{h}", f"fuzz_{h}", f"abl-{arm}", rep, per, "0.6.5", **extra))
    return jobs


# Round 1 on the pinned head (SPEC 9.2). CPU-seconds per harness: 2,160 (0.6 CPU-h) for the nine large loaders and emulators, less for
# the small ones. fuzz_vgz gets 720: it runs at 14 exec per CPU-second (docs/GAPS.md says what it adds over fuzz_vgm).
R1_CPU_S = {"nsf": 2160, "vgm": 2160, "spc": 2160, "gbs": 2160, "hes": 2160, "kss": 2160, "ay": 2160, "sap": 2160, "gym": 2160,
            "nsfe": 1080, "sp2": 1080, "open_any": 1080, "vgz": 720, "m3u": 360}
R1_REV = "head-patched"      # fuzz-forward build: private diagnostic patch for the AY track-info read (PROGRESS decision 33)


def r1():
    """One job per harness, started from the merged corpora in data/merged/r1/<harness> (scripts/merge_corpora.py r1). The merged
    directory is the job's seed directory, the job's own corpus dir grows from it. Largest budgets first so the short jobs fill the gaps."""
    jobs = []
    for fmt, cpu_s in sorted(R1_CPU_S.items(), key=lambda kv: -kv[1]):
        h = f"fuzz_{fmt}"
        jobs.append(job(f"r1-{h}", h, "r1", 1, cpu_s, R1_REV, seeds=[f"data/merged/r1/{h}"]))
    return jobs


# Round 2 (SPEC 9.2): all harnesses except fuzz_vgz (decision 35), on the fuzz-forward build with the three private diagnostic patches, starting
# from the round-1 corpora reduced by -merge=1 (data/merged/r2). CPU-seconds follow docs/GAPS.md part 3: most to the four new API-level harnesses
# (nothing of them was explored before) and to the two that were still growing at the end of round 1 (fuzz_m3u, fuzz_open_any); small budgets for
# the saturated parser harnesses (under 1 % edge growth in the last quarter of round 1). 9.8 CPU-h in total.
R2_CPU_S = {"control": 5400, "reader": 3240, "file": 3240, "open_any": 3240, "nsf": 2160, "vgm": 2160, "nsfe": 2160, "tracks": 2160, "m3u": 2160,
            "hes": 1440, "ay": 1440, "spc": 1080, "gbs": 1080, "kss": 1080, "sap": 1080, "gym": 1080, "sp2": 1080}
R2_REV = "head-patched"
R2_SEED = 3            # libFuzzer -seed: not 1 (round 1) and not 2 (one HES run stalled under -seed=2 in the ablation, cause unknown)


def r2():
    jobs = []
    # Largest first so the short jobs fill the gaps; fuzz_vgm goes last only because its start corpus (many slow FM inputs) took 20+ minutes to merge
    # and the run was started while that merge was still going.
    for fmt, cpu_s in sorted(R2_CPU_S.items(), key=lambda kv: (kv[0] == "vgm", -kv[1])):
        h = f"fuzz_{fmt}"
        jobs.append(job(f"r2-{h}", h, "r2", R2_SEED, cpu_s, R2_REV, seeds=[f"data/merged/r2/{h}"]))
    return jobs


# Second part of the round-2 control job. The first part (r2-fuzz_control) was stopped after 1,164 CPU-s to fix the cost accounting of gme_seek_scaled in
# fuzz_control (PROGRESS decision 52); the rest of its 5,400 CPU-s runs on the same corpus directory with another libFuzzer seed.
R2_CONTROL_DONE_CPU_S = 1164


def r2b():
    return [job("r2b-fuzz_control", "fuzz_control", "r2", R2_SEED, R2_CPU_S["control"] - R2_CONTROL_DONE_CPU_S, R2_REV,
                seeds=["data/merged/r2/fuzz_control"], corpus="data/corpora/r2/3/fuzz_control", extra=["-seed=4"])]


# Round 2c: findings of round 2 that are kept in private/ stopped some harnesses from going deeper, so five harnesses continue on a build with all
# private patches (data/build/head-fwd2; `BUILD_TAG=head-fwd2 scripts/build.sh fuzz --patches private/patches`) on the same corpora as round 2,
# with another libFuzzer seed (PROGRESS decision 46).
R2C_CPU_S = {"tracks": 2400, "vgm": 1500, "open_any": 1500, "file": 1200, "reader": 1200}
R2C_REV = "head-fwd2"


def r2c():
    return [job(f"r2c-fuzz_{f}", f"fuzz_{f}", "r2", R2_SEED, cpu, R2C_REV, seeds=[f"data/merged/r2/fuzz_{f}"],
                corpus=f"data/corpora/r2/3/fuzz_{f}", extra=["-seed=5"])
            for f, cpu in sorted(R2C_CPU_S.items(), key=lambda kv: -kv[1])]


NEW_HARNESSES = ["tracks", "reader", "file", "control"]


def speed4():
    """Smoke and speed of the four harnesses added in step 3, on the unpatched head build, from their own seeds only. A finding here is checked
    for harness misuse before anything else (SPEC 11)."""
    return [job(f"speed4-fuzz_{f}", f"fuzz_{f}", "speed4", 1, 90, "head") for f in NEW_HARNESSES]


if __name__ == "__main__":
    what = sys.argv[1] if len(sys.argv) > 1 else ""
    if what not in ("ablation", "r1", "speed4", "r2", "r2b", "r2c"):
        raise SystemExit(__doc__)
    jobs = {"ablation": ablation, "r1": r1, "speed4": speed4, "r2": r2, "r2b": r2b, "r2c": r2c}[what]()
    path = os.path.join(ROOT, "scripts", "jobs", f"{what}.yaml")
    with open(path, "w") as f:
        f.write(f"# generated by scripts/gen_jobs.py {what}; do not edit by hand\n")
        yaml.safe_dump(jobs, f, sort_keys=False)
    tot = {}
    for j in jobs:
        tot[(j["arm"], j["rep"])] = tot.get((j["arm"], j["rep"]), 0) + j["cpu_s"]
    print(f"{len(jobs)} jobs -> {path}")
    for k, v in sorted(tot.items()):
        print(f"  {k[0]} rep{k[1]}: {v} CPU-s")
