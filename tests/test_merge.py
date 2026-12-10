"""Start corpora of round 1 (scripts/merge_corpora.py) and the round-1 job file (scripts/gen_jobs.py)."""
import os

import yaml

import gen_jobs
import merge_corpora

from conftest import ROOT


def test_inputs_for_follows_the_arm_that_built_the_corpus():
    assert merge_corpora.inputs_for("fuzz_nsf") == ["data/corpora/abl-PSD/1/fuzz_nsf", "data/corpora/abl-PSD/2/fuzz_nsf", "seeds/nsf"]
    assert merge_corpora.inputs_for("fuzz_sp2") == ["seeds/sp2"]            # 0.6.5 has no SP2 loader: no ablation corpus exists
    assert merge_corpora.inputs_for("fuzz_m3u") == ["seeds/m3u"]            # not in the ablation
    any_ = merge_corpora.inputs_for("fuzz_open_any")
    assert "data/corpora/abl-U/1/fuzz_open_any" in any_ and "seeds/vgz" in any_ and "data/corpora/abl-PSD/1/fuzz_nsf" not in any_


def test_r1_jobs_cover_every_round_1_harness_once_and_stay_in_the_budget():
    jobs = gen_jobs.r1()
    names = [j["harness"] for j in jobs]
    assert len(names) == len(set(names)) == 14
    assert all(j["rev"] == "head-patched" and j["seeds"] == [f"data/merged/r1/{j['harness']}"] for j in jobs)
    assert sum(j["cpu_s"] for j in jobs) / 3600 < 7.0                       # SPEC 9.2: about 7 CPU-h
    hy = yaml.safe_load(open(os.path.join(ROOT, "scripts", "jobs", "harnesses.yaml")))
    assert set(names) <= set(hy)
