"""Helpers of scripts/ablation.py: mapping between wall time and CPU time of a job, and snapshot cut-offs by CPU fraction."""
import os

import ablation

TL = [(0.0, 0.0), (10.0, 5.0), (20.0, 15.0), (30.0, 20.0)]      # a core shared with another process at the start, free in the middle


def test_wall_at_cpu_interpolates_between_samples():
    assert ablation.wall_at_cpu(TL, 0) == 0
    assert ablation.wall_at_cpu(TL, 5) == 10
    assert ablation.wall_at_cpu(TL, 10) == 15              # halfway through the fast stretch
    assert ablation.wall_at_cpu(TL, 20) == 30
    assert ablation.wall_at_cpu(TL, 99) == 30              # beyond the last sample: the end of the job


def test_cpu_at_wall_is_the_inverse():
    for c in (1, 5, 8, 12, 19):
        assert abs(ablation.cpu_at_wall(TL, ablation.wall_at_cpu(TL, c)) - c) < 1e-9
    assert ablation.cpu_at_wall(TL, 1000) == 20


def test_snapshot_keeps_only_files_older_than_the_cutoff(tmp_path, monkeypatch):
    """Files written after 50 % of the job's CPU are not in the 50 % snapshot, seeds always are."""
    monkeypatch.setattr(ablation, "ROOT", str(tmp_path))
    corpus = tmp_path / "data" / "corpora" / "abl-PS" / "1" / "fuzz_nsf"
    corpus.mkdir(parents=True)
    (tmp_path / "logs" / "jobs").mkdir(parents=True)
    (tmp_path / "seeds" / "nsf").mkdir(parents=True)
    (tmp_path / "seeds" / "nsf" / "a.bin").write_bytes(b"seed")
    t0 = 1_000_000.0
    for name, t in (("early", t0 + 5), ("late", t0 + 25)):   # TL: 50 % of 20 CPU-s (10 CPU-s) is reached at wall +15 s
        p = corpus / name
        p.write_bytes(name.encode())
        os.utime(p, (t, t))
    (tmp_path / "logs" / "jobs" / "j.cpu").write_text("".join(f"{w} {c}\n" for w, c in TL[1:]))
    job = dict(name="j", arm="abl-PS", rep=1, harness="fuzz_nsf", cpu_s=20, seeds=["seeds/nsf"])
    import time
    start = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(t0))
    n, w = ablation.snapshot(job, 50, {"j": {"start": start}}, str(tmp_path / "snap"))
    got = sorted(os.listdir(tmp_path / "snap" / "fuzz_nsf"))
    assert got == ["early", "seed_a.bin"] and n == 2 and w == 15
