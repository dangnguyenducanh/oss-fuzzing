"""Small tools of step 3 on synthetic data: long-play sampling and result classes, LeakSanitizer summary parsing, corpus union."""
import os

import leakpass
import longplay
import merge_corpora


def test_leak_summary_parses_asan_and_lsan_wording_and_ignores_other_text():
    assert leakpass.leak_summary("x\nSUMMARY: AddressSanitizer: 1234 byte(s) leaked in 5 allocation(s).\n") == (1234, 5)
    assert leakpass.leak_summary("SUMMARY: LeakSanitizer: 8 byte(s) leaked in 1 allocation(s).") == (8, 1)
    assert leakpass.leak_summary("SUMMARY: AddressSanitizer: heap-buffer-overflow x.cpp:1 in f") is None


def test_sample_is_stable_bounded_and_per_format(tmp_path):
    for fmt in ("ay", "nsf"):
        d = tmp_path / f"fuzz_{fmt}"
        d.mkdir()
        for i in range(50):
            (d / f"{i:03d}").write_bytes(b"x")
    (tmp_path / "fuzz_tracks").mkdir()                      # API-level harnesses are not replayed
    a = longplay.sample_files(str(tmp_path), 10)
    assert a == longplay.sample_files(str(tmp_path), 10)    # same files every run
    assert [f for f, _ in a].count("ay") == 10 and [f for f, _ in a].count("nsf") == 10 and len(a) == 20
    assert len(longplay.sample_files(str(tmp_path), 100)) == 100   # fewer files than asked: all of them


def test_classify_run_distinguishes_ok_timeout_and_a_report():
    assert longplay.classify_run(0, "")[0] == "ok"
    assert longplay.classify_run(124, "")[0] == "timeout"
    asan = ("==1==ERROR: AddressSanitizer: heap-buffer-overflow on address 0x1 at pc 0x2\nREAD of size 4 at 0x1 thread T0\n"
            "    #0 0x1 in Foo::bar() /src/gme/Foo.cpp:10:5\n")
    assert longplay.classify_run(1, asan)[0] == "oob-read"
    assert longplay.classify_run(1, "no sanitizer text")[0] == "crash-no-report"


def test_union_hardlinks_each_content_once(tmp_path, monkeypatch):
    monkeypatch.setattr(merge_corpora, "ROOT", str(tmp_path))
    for d, names in (("a", ["f1", "f2"]), ("b", ["f2", "f3"])):
        p = tmp_path / d / "fuzz_x"
        p.mkdir(parents=True)
        for n in names:
            (p / n).write_bytes(n.encode())                 # same name = same content, as libFuzzer names files by their sha1
    merge_corpora.union("t", ["a", "b"])
    out = tmp_path / "data" / "union" / "t" / "fuzz_x"
    assert sorted(os.listdir(out)) == ["f1", "f2", "f3"]
    assert os.stat(out / "f1").st_nlink == 2                # a hard link, not a copy


def test_gap_comparison_reports_missing_lines_before_and_after_and_newly_called_functions():
    import gaps
    a = {"gme/X.cpp": {"lines_cov": "10", "lines_total": "100"}, "gme/Y.cpp": {"lines_cov": "95", "lines_total": "100"}}
    b = {"gme/X.cpp": {"lines_cov": "60", "lines_total": "100"}, "gme/Y.cpp": {"lines_cov": "99", "lines_total": "100"}}
    assert gaps.compare_files(a, b, min_missing=40) == [("gme/X.cpp", 100, 90, 40)]        # Y.cpp had only 5 missing: not listed
    ga = [dict(file="gme/X.cpp", function="f", called="0"), dict(file="gme/X.cpp", function="g", called="0"), dict(file="gme/X.cpp", function="h", called="1")]
    gb = [dict(file="gme/X.cpp", function="g", called="0"), dict(file="gme/X.cpp", function="h", called="1")]
    newly, n_a, n_b = gaps.newly_called(ga, gb)
    assert newly == [("gme/X.cpp", "f")] and (n_a, n_b) == (2, 1)       # f is gone from the list (called and fully covered), g is still never called


def test_leak_at_exit_is_a_result_not_a_corpus_file_to_drop(tmp_path, monkeypatch):
    """libFuzzer reports a leak found at exit as a crash (exit 1) with an artifact for the EMPTY unit. replay() must return the leak and finish
    after ONE run; an earlier version looked for the file that 'caused' it, found none and restarted for ever."""
    import subprocess
    fake = tmp_path / "fuzz_x"
    runs = tmp_path / "runs"
    fake.write_text("#!/bin/sh\necho x >> %s\n"
                    "for a; do case $a in -artifact_prefix=*) p=${a#-artifact_prefix=};; esac; done\n"
                    "echo 'ERROR: LeakSanitizer: detected memory leaks' >&2\n"
                    "echo 'SUMMARY: AddressSanitizer: 14320 byte(s) leaked in 2 allocation(s).' >&2\n"
                    ": > ${p}crash-da39a3ee5e6b4b0d3255bfef95601890afd80709\nexit 1\n" % runs)
    fake.chmod(0o755)
    monkeypatch.setattr(leakpass.triage, "binary", lambda rev, h: str(fake))
    corpus, work = tmp_path / "c", tmp_path / "w"
    corpus.mkdir(); work.mkdir()
    (corpus / "a").write_text("one")
    r = leakpass.replay("fuzz_x", str(corpus), 8, "head", {"fuzz_x": {"max_len": 100}}, str(work))
    assert r["leak"] == (14320, 2) and r["dropped"] == 0
    assert len(runs.read_text().split()) == 1                      # one run, not a loop
    assert os.listdir(work / "fuzz_x") == ["a"]
    assert [f for f in os.listdir(work) if f != "fuzz_x"] == []    # the empty-unit artifact was removed
