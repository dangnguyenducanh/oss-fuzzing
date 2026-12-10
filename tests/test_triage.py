"""triage.py on synthetic sanitizer text: one case for every row of the class table in SPEC 5.7, plus the dedupe rules.
The text imitates ASan/UBSan/libFuzzer output; no real crash data is needed (and none may be committed)."""
import triage


def asan(kind, access="READ", frames=("Foo::bar(int) /src/gme/Foo.cpp:10:5", "Foo::baz() /src/gme/Foo.cpp:20:3"), extra=""):
    st = "\n".join(f"    #{i} 0x5555{i:04x} in {fr}" for i, fr in enumerate(frames))
    acc = f"{access} of size 4 at 0x602000000010 thread T0\n" if access else ""
    return f"==1==ERROR: AddressSanitizer: {kind} on address 0x602000000010 at pc 0x1 bp 0x2 sp 0x3\n{acc}{st}\n\n0x6020 is located 0 bytes after 16-byte region\nallocated by thread T0 here:\n    #0 0x1 in malloc x.cpp:1\n    #1 0x2 in Other::alloc() /src/gme/Alloc.cpp:7:1\n{extra}"


def ubsan(msg, loc="/src/gme/Apu.cpp:220:12"):
    return f"{loc}: runtime error: {msg}\n    #0 0x1 in Apu::run() /src/gme/Apu.cpp:220:12\n    #1 0x2 in Emu::play() /src/gme/Emu.cpp:5:1\n"


CASES = [  # (text, expected class, counts toward K)
    (asan("heap-buffer-overflow", "READ"), "oob-read", "yes"),
    (asan("heap-buffer-overflow", "WRITE"), "oob-write", "yes"),
    (asan("stack-buffer-overflow", "WRITE"), "oob-write", "yes"),
    (asan("global-buffer-overflow", "READ"), "oob-read", "yes"),
    (asan("heap-use-after-free", "READ"), "lifetime", "yes"),
    (asan("stack-use-after-return", "READ"), "lifetime", "yes"),
    (asan("attempting double-free", ""), "lifetime", "yes"),
    (asan("SEGV", ""), "null-or-wild-deref", "review"),
    (asan("allocation-size-too-big", ""), "unbounded-allocation", "no"),
    ("==1==ERROR: AddressSanitizer: requested allocation size 0xffffffff exceeds maximum supported size", "unbounded-allocation", "no"),
    ("==1==ERROR: libFuzzer: out-of-memory (malloc(3000000000))\n", "unbounded-allocation", "no"),
    ("ALARM: working on the last Unit for 11 seconds\n==1==ERROR: libFuzzer: timeout after 11 seconds\n", "slow-or-hang", "no"),
    (ubsan("index 20 out of bounds for type 'int [16]'"), "ub-with-memory-effect", "yes"),
    (ubsan("applying non-zero offset 18446744073709551615 to null pointer"), "ub-with-memory-effect", "yes"),
    (ubsan("load of null pointer of type 'int'"), "ub-with-memory-effect", "yes"),
    (ubsan("shift exponent 254 is too large for 32-bit type 'int'"), "ub-non-memory", "no"),
    (ubsan("left shift of negative value -1"), "ub-non-memory", "no"),
    (ubsan("signed integer overflow: 2147483647 + 1 cannot be represented in type 'int'"), "ub-non-memory", "no"),
    (ubsan("load of value 190, which is not a valid value for type 'bool'"), "ub-non-memory", "no"),
    (ubsan("-1e+30 is outside the range of representable values of type 'int'"), "ub-non-memory", "no"),
    (ubsan("load of misaligned address 0x1 for type 'int', which requires 4 byte alignment"), "ub-non-memory", "no"),
    ("==1==ERROR: LeakSanitizer: detected memory leaks\nDirect leak of 7160 byte(s)\n", "leak", "no"),
    ("Executed x in 3 ms\n", "no-report", "no"),
]


def test_every_row_of_the_class_table():
    for text, cls, k in CASES:
        got = triage.classify(triage.parse_report(text))
        assert got == (cls, k), (text.splitlines()[0], got)


def test_parse_asan_fields_and_first_stack_only():
    r = triage.parse_report(asan("heap-buffer-overflow", "WRITE"))
    assert (r["kind"], r["type"], r["access"], r["size"]) == ("asan", "heap-buffer-overflow", "WRITE", 4)
    names = [f[0] for f in r["frames"]]
    assert names == ["Foo::bar", "Foo::baz"]          # the allocation stack (Other::alloc) is not part of the crash state


def test_key_ignores_addresses_and_line_numbers_but_not_functions():
    a = triage.parse_report(asan("heap-buffer-overflow"))
    b = triage.parse_report(asan("heap-buffer-overflow", frames=("Foo::bar(int) /src/gme/Foo.cpp:99:1", "Foo::baz() /src/gme/Foo.cpp:123:9")))
    c = triage.parse_report(asan("heap-buffer-overflow", frames=("Foo::other() /src/gme/Foo.cpp:10:5", "Foo::baz() /src/gme/Foo.cpp:20:3")))
    ka, kb, kc = (triage.crash_key(x, "fuzz_x") for x in (a, b, c))
    assert ka[0] == kb[0] and ka[1] != kb[1]           # same crash state, finer key shows the changed lines
    assert ka[0] != kc[0]                              # a different top function is a different state
    assert triage.crash_key(a, "fuzz_x")[0] == triage.crash_key(a, "fuzz_y")[0]   # merged across harnesses


def test_read_and_write_are_different_states():
    r = triage.parse_report(asan("heap-buffer-overflow", "READ"))
    w = triage.parse_report(asan("heap-buffer-overflow", "WRITE"))
    assert triage.crash_key(r, "h")[0] != triage.crash_key(w, "h")[0]


def test_runtime_and_harness_frames_are_dropped_and_only_three_frames_count():
    fr = ("__asan_memcpy x.cpp:1", "memcpy /usr/lib/libc.so", "A::one() /src/gme/A.cpp:1:1", "B::two() /src/gme/B.cpp:2:2",
          "C::three() /src/gme/C.cpp:3:3", "D::four() /src/gme/D.cpp:4:4", "LLVMFuzzerTestOneInput /home/x/oss-fuzzing/fuzz/fuzz_format.cc:9:1")
    r = triage.parse_report(asan("heap-buffer-overflow", frames=fr))
    assert [f[0] for f in triage.interesting_frames(r["frames"])] == ["A::one", "B::two", "C::three", "D::four"]
    r2 = triage.parse_report(asan("heap-buffer-overflow", frames=fr[:5] + ("E::different() /src/gme/E.cpp:1:1",)))
    assert triage.crash_key(r, "h")[0] == triage.crash_key(r2, "h")[0]       # the fourth frame is outside the crash state


def test_timeouts_and_ooms_are_keyed_by_harness_not_by_stack():
    t = triage.parse_report("==1==ERROR: libFuzzer: timeout after 11 seconds\n    #0 0x1 in Slow::loop() /src/gme/S.cpp:3:1\n")
    assert triage.crash_key(t, "fuzz_a")[0] != triage.crash_key(t, "fuzz_b")[0]
    t2 = triage.parse_report("==1==ERROR: libFuzzer: timeout after 11 seconds\n    #0 0x1 in Other::loop() /src/gme/O.cpp:3:1\n")
    assert triage.crash_key(t, "fuzz_a")[0] == triage.crash_key(t2, "fuzz_a")[0]


def test_stage1_key_groups_by_raw_offsets():
    raw = lambda off: ("==1==ERROR: AddressSanitizer: heap-buffer-overflow on address 0x1 at pc 0x2\nREAD of size 1 at 0x3 thread T0\n"
                       f"    #0 0x5555 (/x/bin/fuzz_ay+0x{off}) \n    #1 0x5556 (/x/bin/fuzz_ay+0x2222)\n")
    a, b, c = (triage.parse_report(raw(o)) for o in ("1111", "1111", "9999"))
    assert triage.stage1_key(a, "h") == triage.stage1_key(b, "h") != triage.stage1_key(c, "h")


def test_strip_args_and_frame_parsing():
    assert triage.strip_args("A::b<int, long>(int, short*) const") == "A::b<int, long>"
    f = triage.parse_frame("    #2 0x5 in non-virtual thunk to Gym_Emu::play_frame(int, int, short*) /src/gme/Gym_Emu.cpp")
    assert f[0] == "non-virtual thunk to Gym_Emu::play_frame" and f[2] == 0
    assert triage.parse_frame("    #0 0x5555 (/x/bin+0x1111)") is None      # unsymbolized frames have no function name
