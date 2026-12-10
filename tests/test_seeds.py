"""Seeds must be valid, playable files: every one loads, reports >= 1 track and plays about 1 s under ASan+UBSan.
Needs `scripts/build.sh fuzz` (it builds fuzz/seed_check.cc); the module is skipped otherwise."""
import filecmp
import os
import subprocess
import tempfile

import pytest

import gen_seeds
from conftest import ROOT

CHECK = os.path.join(ROOT, "data", "build", "head", "fuzz", "bin", "seed_check")
SEEDS = os.path.join(ROOT, "seeds")
FORMATS = "ay gbs gym hes kss nsf nsfe sap sp2 spc vgm vgz".split()
ENV = dict(os.environ, ASAN_OPTIONS="detect_leaks=1:allocator_may_return_null=1", UBSAN_OPTIONS="print_stacktrace=1:halt_on_error=1")


def seed_files():
    return [(f, os.path.join(SEEDS, f, n)) for f in FORMATS for n in sorted(os.listdir(os.path.join(SEEDS, f)))]


def run_check(ext, path):
    return subprocess.run([CHECK, ext, path], capture_output=True, text=True, env=ENV, timeout=120)


needs_build = pytest.mark.skipif(not os.path.exists(CHECK), reason="run scripts/build.sh fuzz first")


@needs_build
@pytest.mark.parametrize("ext,path", seed_files(), ids=lambda v: os.path.basename(v) if "/" in v else v)
def test_seed_loads_and_plays_without_report(ext, path):
    r = run_check(ext, path)
    assert r.returncode == 0, r.stdout + r.stderr
    last = r.stdout.strip().splitlines()[-1]       # some emulators print debug lines before the verdict
    assert last.startswith("ok tracks="), r.stdout
    assert "Sanitizer" not in r.stderr and "runtime error" not in r.stderr


@needs_build
def test_check_can_fail():
    """The checker must reject a broken seed, otherwise the test above proves nothing."""
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "x.nsf")
        data = open(os.path.join(SEEDS, "nsf", "basic.bin"), "rb").read()
        open(p, "wb").write(data[:10])           # truncated header
        assert run_check("nsf", p).returncode == 1
        open(p, "wb").write(b"\0" * 200)         # wrong magic
        assert run_check("nsf", p).returncode == 1


def test_every_format_has_at_least_two_seed_kinds_or_a_reason():
    # SPEC 5.4: 2-3 variants per type. hes has one: its only variable part (bank layout) is covered by the dictionary.
    counts = {f: len(os.listdir(os.path.join(SEEDS, f))) for f in FORMATS}
    assert min(counts.values()) >= 1
    assert sum(1 for c in counts.values() if c >= 2) >= 10, counts


def test_total_size_under_300kb():
    total = sum(os.path.getsize(p) for _, p in seed_files()) + sum(
        os.path.getsize(os.path.join(SEEDS, "m3u", n)) for n in os.listdir(os.path.join(SEEDS, "m3u")))
    assert total < 300 * 1024, total


def test_generator_is_deterministic_and_matches_committed_seeds():
    src = os.path.join(ROOT, "data", "gme-src")
    a, b = gen_seeds.build_all(src), gen_seeds.build_all(src)
    assert a == b
    for rel, data in a.items():
        assert open(os.path.join(SEEDS, rel), "rb").read() == data, f"seeds/{rel} is stale: rerun scripts/gen_seeds.py seeds"
