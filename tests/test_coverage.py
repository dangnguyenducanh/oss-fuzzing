"""Coverage method checks (SPEC 5.6): the denominator contains files nothing executes, and the filter is by path prefix."""
import os
import subprocess
import tempfile

import pytest

from conftest import ROOT
import importlib.util

# scripts/coverage.py has the same name as the third-party `coverage` package, so load it by path under another name.
_spec = importlib.util.spec_from_file_location("gme_coverage", os.path.join(ROOT, "scripts", "coverage.py"))
cov = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cov)


def fake(name, lines_cov, lines_total):
    return {"filename": name, "summary": {"lines": {"covered": lines_cov, "count": lines_total},
                                          "functions": {"covered": 1 if lines_cov else 0, "count": 1},
                                          "regions": {"covered": lines_cov, "count": lines_total}}}


def test_summarize_filters_by_prefix_and_splits_ext(tmp_path):
    src = str(tmp_path / "gme-src")
    os.makedirs(os.path.join(src, "gme", "ext"))
    export = {"data": [{"files": [
        fake(f"{src}/gme/Nsf_Emu.cpp", 50, 100),
        fake(f"{src}/gme/Spc_Emu.cpp", 0, 40),                    # never executed: must stay in the denominator
        fake(f"{src}/gme/ext/emu2413.c", 10, 20),
        fake("/repo/fuzz/fuzz_format.cc", 30, 30),                # harness: excluded
        fake(f"{src}/gme-extra/other.cpp", 5, 5),                 # shares the string prefix "gme" but not the path prefix
        fake("/usr/include/c++/v1/vector", 9, 9),                 # system header: excluded
    ]}]}
    s = cov.summarize(export, src)
    assert s["core"]["lines_total"] == 140 and s["core"]["lines_cov"] == 50
    assert s["coreext"]["lines_total"] == 160 and s["coreext"]["lines_cov"] == 60
    assert "gme/Spc_Emu.cpp" in s["files"] and s["files"]["gme/Spc_Emu.cpp"]["lines_cov"] == 0
    assert len(s["files"]) == 3


COV_BIN = os.path.join(ROOT, "data", "build", "head", "cov", "bin", "fuzz_open_any")


@pytest.mark.skipif(not os.path.exists(COV_BIN), reason="run scripts/build.sh cov first")
def test_whole_archive_counts_unexecuted_files_as_zero():
    """Run the cov harness on ONE nsf file; the SPC/SAP/AY loaders never run but must appear with 0 covered lines."""
    with tempfile.TemporaryDirectory() as d:
        corp = os.path.join(d, "c"); prof = os.path.join(d, "p"); os.makedirs(corp); os.makedirs(prof)
        data = open(os.path.join(ROOT, "seeds", "nsf", "basic.bin"), "rb").read()
        open(os.path.join(corp, "a"), "wb").write(data)
        env = dict(os.environ, LLVM_PROFILE_FILE=os.path.join(prof, "x_%m.profraw"))
        subprocess.run([COV_BIN, "-runs=0", corp], env=env, check=True, capture_output=True)
        cov.merge(prof, os.path.join(d, "a.profdata"))
        s = cov.summarize(cov.export_summary(os.path.join(d, "a.profdata"), [COV_BIN]), cov.src_dir("head"))
        files = s["files"]
        for name in ("gme/Spc_Emu.cpp", "gme/Sap_Emu.cpp", "gme/Ay_Emu.cpp", "gme/Vgm_Emu.cpp"):
            assert name in files and files[name]["lines_total"] > 20, f"{name} missing from the denominator"
            assert files[name]["lines_cov"] == 0, f"{name} executed by an nsf-only input?"
        assert files["gme/Nsf_Emu.cpp"]["lines_cov"] > 50
        assert 0 < s["core"]["lines_cov"] < s["core"]["lines_total"]
        assert not any(k.startswith("fuzz/") or "zlib" in k for k in files)


def test_replay_dir_drops_the_input_that_crashes_and_leaves_the_corpus_alone(tmp_path):
    """A fake harness that "crashes" (exit 1, writes crash-<sha1>) on the file containing BAD: the replay must drop that file from
    its working copy, count it, and finish; the real corpus directory keeps all three files."""
    import hashlib
    fakebin = tmp_path / "fuzz_x"
    fakebin.write_text('#!/bin/bash\nfor a in "$@"; do case "$a" in -artifact_prefix=*) P="${a#-artifact_prefix=}";; /*) D="$a";; esac; done\n'
                       'for f in "$D"/*; do if grep -q BAD "$f"; then h=$(sha1sum "$f" | cut -d" " -f1); echo x > "${P}crash-$h"; exit 1; fi; done\nexit 0\n')
    fakebin.chmod(0o755)
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    for n, body in (("a", b"ok1"), ("b", b"BAD input"), ("c", b"ok2")):
        (corpus / n).write_bytes(body)
    work = tmp_path / "work"
    work.mkdir()
    n = cov.replay_dir(str(fakebin), 100, str(corpus), str(work / "in"), str(work), dict(os.environ))
    assert n == 1
    assert sorted(os.listdir(work / "in")) == ["a", "c"]
    assert sorted(os.listdir(corpus)) == ["a", "b", "c"]


def test_replay_dir_finds_a_file_that_kills_the_harness_without_a_crash_artifact(tmp_path):
    """A harness that aborts (heap corruption in the sanitizer-free cov build) leaves no crash-* file; the replay must find the culprit by
    running files one at a time, drop it, and still replay the others."""
    import os
    import coverage
    fake = tmp_path / "fake_harness.sh"
    fake.write_text("#!/bin/sh\nfor last; do :; done\nif [ -d \"$last\" ]; then grep -lq BAD \"$last\"/* 2>/dev/null && kill -ABRT $$; exit 0; fi\n"
                    "grep -q BAD \"$last\" && kill -ABRT $$\nexit 0\n")
    fake.chmod(0o755)
    cdir, work = tmp_path / "corpus", tmp_path / "work"
    cdir.mkdir(); work.mkdir()
    for name, body in (("a", "ok"), ("b", "ok BAD"), ("c", "fine")):
        (cdir / name).write_text(body)
    n = coverage.replay_dir(str(fake), 100, str(cdir), str(work / "view"), str(work), dict(os.environ))
    assert n == 1 and sorted(os.listdir(work / "view")) == ["a", "c"]
    assert sorted(os.listdir(cdir)) == ["a", "b", "c"]           # the real corpus is never touched
