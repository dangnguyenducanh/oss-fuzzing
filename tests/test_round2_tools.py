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
