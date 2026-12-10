# SPEC: fuzzing game-music-emu (libgme) with libFuzzer + ASan/UBSan

Design contract of the project. Written 2026-12-10 against the state of the world on that day.
Everything below was checked on this host unless it says "judgement". Where a number comes from a probe,
the probe is named, and it is **not** a result (see section 4.5).

---------------------------------------------------------------------------------------------------

## 1. Goal and interview story

**Goal.** Fuzz one open-source C/C++ library that parses untrusted input and has weak public fuzzing, with
libFuzzer + AddressSanitizer + UndefinedBehaviorSanitizer; measure coverage the same way before and after
my work; triage the crashes properly (dedupe, minimize, classify, root cause); prepare, but not send,
disclosure reports; ship an OSS-Fuzz integration that is built but not submitted.

**Headline claim** (what the evidence has to support; every quantity is filled only from a measured result, see section 8):
the number of new harnesses and the CPU-hours spent, line coverage before and after with one method, the number of new
memory-safety bugs with disclosure reports prepared, how many of them are fixed upstream, and a CVE identifier only if one exists.

**Interview story (what I must be able to explain line by line).**
1. Why this library: the selection rubric in section 2, in numbers, and the honest caveat (its public issue
   tracker is already full of memory-safety reports, so deduplication is part of the work).
2. Why one harness per format and not one generic `gme_open_data` harness: the loader dispatches on a 4-byte
   magic, so a byte-mutating fuzzer wastes most inputs on the magic check. I measured it: an ablation of four
   harness-design arms (section 9) on the previous release, where the bugs fixed later are ground truth.
3. What a harness does and which API preconditions it respects (each harness has a header comment that
   quotes the precondition from `gme.h`). Harness misuse is my bug, not the library's.
4. How coverage is measured (llvm-cov, one method, whole-archive link so unreached files count as 0%) and
   what the baseline is (the upstream tests and demos, no fuzzing at all).
5. How a crash becomes a bug: stack-hash dedupe (ClusterFuzz-style crash state), `-minimize_crash`, sanitizer
   report classification, root cause by reading the code, a diagnostic patch and a regression test that fails
   before and passes after, a draft report written to the project's SECURITY.md. Nothing is sent by the repo.
6. What did not work, with numbers (section 9 and README "What didn't work").

---------------------------------------------------------------------------------------------------

## 2. Target selection (milestone 1)

### 2.1 How the five candidates were screened

Source of "already in OSS-Fuzz": the directory listing of `projects/` in `github.com/google/oss-fuzz`
(shallow, blobless clone on 2026-12-10: 1416 projects). Source of everything else: GitHub API read-only
calls, the repos' root listings, the Debian security tracker, and `git log` on a local clone.
Candidates were chosen to cover audio, archive and image formats and to exclude anything already in
OSS-Fuzz (libarchive, libsndfile, mpg123, libass, libheif, taglib, libzip, libyaml, openexr and many more
are in OSS-Fuzz and were dropped without scoring; libsixel is archived; libmodplug and libmikmod are old
codebases with no recent security process).

| # | Library (domain, language) | In OSS-Fuzz | Fuzzing inside the repo | SECURITY.md | Activity (2026-12-10) | Public vulnerability history |
|---|---|---|---|---|---|---|
| 1 | **game-music-emu / libgme** (chiptune audio: 12 file types incl. VGZ, plus NES/GB/Z80/HuC6280/SPC700 CPU emulators; C++, ~30k lines in `gme/*.cpp`) | no | none (only a checksum demo test) | yes (latest version only; private report by e-mail, GitHub Security tab, or Issues) | last push 2026-11-29; release 0.6.6 on 2026-11-28; 38 commits since 2026-06-10; 21 contributors; 212 stars | Debian tracker: 5 CVEs in 2016, 1 in 2017, 2 in 2026 (CVE-2026-111152 AY track table underflow, CVE-2026-111153 NSF voice table). Issues #164-#178 (Jul-Nov 2026) are public memory-safety reports |
| 2 | libxmp (tracker modules; C) | no | yes: `test-dev/libxmp_fuzz.c` plus dozens of `test_fuzzer_*.c` regression tests | no | push 2026-11-04; 4.7.4 on 2026-10-10; 49 commits; 37 contributors | no CVE entries under that source name in the Debian tracker |
| 3 | libmspack (CAB/CHM/LIT/HLP/KWAJ/SZDD/OAB archives; C) | no | none | no | push 2026-12-05; no releases on GitHub; 29 commits; 8 contributors | Debian tracker: 21 CVEs 2014-2026, 3 of them in 2026 |
| 4 | unarr (RAR/ZIP/TAR/7z; C) | no | `test/fuzzer.c` | yes | push 2026-11-29; v1.2.1 on 2026-11-22; 24 commits; 11 contributors | not looked up (not the leading candidate) |
| 5 | tinyexr (OpenEXR images; header-only C++) | no | `test/fuzzer/` with a corpus | none at repo root; issues tab disabled | push 2026-12-09; v3.5.0 on 2026-12-09; 100+ commits | not looked up |

Also screened and set aside: lhasa (has `test/fuzzer.c` and SECURITY.md, 2 commits in 6 months, small),
libfyaml (very active, 279 fuzz/crash-related issues, i.e. already hammered).

### 2.2 Rubric (judgement, 0-2 per column, totals shown)

Columns: fuzzing gap (2 = none in repo and none in OSS-Fuzz; 1 = in-repo harness only; 0 = OSS-Fuzz),
disclosure path (2 = SECURITY.md; 1 = issue tracker only; 0 = none visible), maintenance (2 = push in the last
90 days), attack surface (2 = many parsers plus emulated CPUs; 1 = one to a few parsers).

| Library | Fuzzing gap | Disclosure path | Maintained | Surface | Total |
|---|---|---|---|---|---|
| **game-music-emu** | 2 | 2 | 2 | 2 | **8** |
| libxmp | 1 | 1 | 2 | 2 | 6 |
| libmspack | 2 | 1 | 2 | 1 | 6 |
| unarr | 1 | 2 | 2 | 1 | 6 |
| tinyexr | 1 | 0 | 2 | 1 | 4 |

All five build with plain clang in well under 10 minutes (gme: 52 objects in about 4 s on 5 cores).

### 2.3 Recommendation

**Fuzz game-music-emu at commit `579fc3b64ae20fe3c1adbd4561c44c9f222136b9`** (upstream `master` on
2026-11-30, two commits after tag 0.6.6; verified to still be the head of `master` on 2026-12-10).
Runner-up if the target ever becomes unusable: libmspack. No automatic fallback is built; the target is not
switched during the work.

**Honest caveats, written into the README too.**
- The 0.6.6 release (2026-11-28/29) fixed about a dozen out-of-bounds reads and crashes in one weekend
  (`git log 0.6.5..0.6.6`, 43 commits). The head is freshly hardened, and many open issues are public
  reports of the same bugs. A crash I find may already be public or already fixed. Triage must compare
  against the upstream issue list and the fix commits before anything is called new (section 5.7).
- The repo's contribution policy asks for human-written code and for reports that are independently confirmed.
  My reports contain a fuzzer-found reproducer and a sanitizer trace that I re-run myself. Any patch I write is a
  private diagnostic (to prove the root cause and to build the regression test) and is never offered upstream.
  A fix, if one is wanted, is written by hand by a person.
- Result variance: K may legitimately be 0 or 1 new bugs. Section 8 gives the wording for each outcome.

### 2.4 Reachability checks done now (small requests only)

| Source | Result |
|---|---|
| github.com clone, `raw.githubusercontent.com`, GitHub API through the authenticated `gh` (unauthenticated API is rate-limited to 0) | reachable |
| zlib 1.3.1 tarball from the official GitHub release | reachable, 1.5 MB, sha256 `9a93b2b7dfdac77ceba5a558a580e74667dd6fede4585b91eefb60f03b72df23` verified |
| Debian security tracker (`security-tracker.debian.org`) | reachable |
| osv.dev | reachable, but returns `{}` for all five GitHub purls (no data; not used) |
| `gcr.io/oss-fuzz-base/base-builder:ubuntu-24-04` | reachable; amd64 image is 36 layers, 0.76 GB compressed |
| Docker Hub (`registry-1.docker.io`) | slow from here; use the local `debian:latest` (Debian 13 trixie, digest `sha256:55a15a112b42be10bfc8092fcc40b6748dc236f7ef46a358d9392b339e9d60e8`); `apt-get` works inside a container (clang 19.0, cmake 3.31, ninja 1.12, zlib1g-dev) |
| conda-forge, PyPI | reachable (not needed: the swecy env already has everything) |

---------------------------------------------------------------------------------------------------

## 3. Architecture and components

```mermaid
flowchart LR
  subgraph SRC[Pinned sources]
    G[gme @ 579fc3b] --- G5[gme tag 0.6.5<br/>rediscovery benchmark]
    Z[zlib 1.3.1<br/>sha256 checked]
  end
  SRC --> B[scripts/build.sh<br/>fuzz / cov / plain builds]
  GS[scripts/gen_seeds.py<br/>synthetic seeds, 12 types] --> C
  D[dict/*.dict] --> C
  B --> H[fuzz/ harnesses<br/>17 libFuzzer targets]
  H --> C[run_queue.py<br/>5 cores 8-12, CPU ledger]
  C --> CR[(corpora)]
  C --> CRA[(crash artifacts<br/>private/)]
  CR --> COV[coverage.py<br/>llvm-cov, one method]
  UT[upstream tests + demos] --> COV
  COV --> GAP[gap analysis -> new seeds / harnesses]
  GAP --> H
  CRA --> TR[triage.py<br/>dedupe, minimize, classify]
  TR --> RC[root cause, diagnostic patch,<br/>regression test, draft report<br/>private/]
  COV --> R[results/*.csv, plot]
  TR --> R
  R --> RM[README]
  H --> OF[oss-fuzz/projects/game-music-emu<br/>built, not submitted]
```

Components (each is one file or one directory, section 6):
1. **Pinned sources and builds** (`scripts/fetch.sh`, `scripts/build.sh`): three build flavours of libgme and
   of each harness: `fuzz` (ASan+UBSan+libFuzzer), `cov` (llvm-cov instrumentation only), `plain` (no
   instrumentation, for slow-input checks and the Docker smoke test).
2. **Harnesses** (`fuzz/`): 17 libFuzzer targets, section 5.3.
3. **Seeds and dictionaries** (`scripts/gen_seeds.py`, `seeds/`, `dict/`).
4. **Runner** (`scripts/run_queue.py`): runs jobs on cores 8-12 only, one job per core, writes the CPU ledger.
5. **Coverage** (`scripts/coverage.py`): replay a corpus on the `cov` build, merge profiles, export, filter.
6. **Triage** (`scripts/triage.py`): parse sanitizer output, dedupe, minimize, classify; writes only counts to
   `results/`, everything else to `private/`.
7. **Analysis and plot** (`scripts/analyze.py`, `scripts/plot.py`): tables and the key figure.
8. **OSS-Fuzz integration** (`oss-fuzz/projects/game-music-emu/`).
9. **Dockerfile**: reproducible environment (Debian + clang), used for a smoke build and run.

No machine-learning model, no external API call and no GPU anywhere (`CUDA_VISIBLE_DEVICES=""` is exported by every script).

---------------------------------------------------------------------------------------------------

## 4. Data, targets, toolchain

### 4.1 Sources (all pinned in `versions.env`)

| Item | Pin | Size | Licence | Fallback |
|---|---|---|---|---|
| game-music-emu | `GME_COMMIT=579fc3b64ae20fe3c1adbd4561c44c9f222136b9` (fuzz target); `GME_BASE_TAG=0.6.5` (commit `9e23d10f9fd2a6a2f33b10912dd8dc7153258995`, rediscovery benchmark); `GME_FIXED_TAG=0.6.6` (commit `e5088858f504c200a65b798fa9553dabff089458`) | 1 MB packed, 486 commits | LGPL-2.1+ (library; bundled emu2413 in `gme/ext/` has its own licence file) | none needed; clone is at `data/gme-src` already |
| zlib | 1.3.1, URL `https://github.com/madler/zlib/releases/download/v1.3.1/zlib-1.3.1.tar.gz`, sha256 above | 1.5 MB | zlib licence | `zlib.net` mirror of the same tarball |
| Seeds | generated by `scripts/gen_seeds.py` (my own code, deterministic) plus upstream `test.nsf`, `test.vgz`, `test.m3u` (LGPL, shipped with the library) | < 300 KB | mine / LGPL | none |

No third-party music files are downloaded: they are copyrighted, and nothing about the method needs them.

### 4.2 Toolchain (host)

`E=~/miniconda3/envs/swecy`. clang/clang++ 23.1.7 (conda-forge), `lld`, `llvm-cov`, `llvm-profdata`,
`llvm-symbolizer`, cmake, ninja; Python 3.11 with matplotlib 3.11.2, pandas 3.1.2, numpy 2.4.6, pytest 9.2.0,
pyyaml 6.0.3 (all already in swecy; `requirements.txt` pins them). Use `PYTHONNOUSERSITE=1 $E/bin/python`.
`FuzzedDataProvider.h` is at `$E/lib/clang/23/include/fuzzer/`.

**Gotcha found:** the conda clang does not search `/usr/include`, so `zlib.h` is not found and the library
silently builds *without* VGZ/gzip support (CMake reports `ZLIB_LIBRARY NOTFOUND`). Therefore build zlib 1.3.1
from the verified tarball into `data/zlib-<flavour>/` with the same sanitizer flags as the fuzz build, and pass
`-DCMAKE_PREFIX_PATH=<that prefix>` to the gme configure. `build.sh` must fail if `HAVE_ZLIB_H` is not in the
compile flags of `Data_Reader.cpp`.

### 4.3 Build flavours (exact flags)

Common to gme configure: `-GNinja -DCMAKE_BUILD_TYPE=RelWithDebInfo -DGME_BUILD_SHARED=OFF
-DGME_BUILD_STATIC=ON -DGME_BUILD_EXAMPLES=OFF -DGME_BUILD_TESTING=OFF -DGME_ZLIB=ON`, defaults for all
`USE_GME_*` (all 12 types on) and for `GME_YM2612_EMU` (Nuked, the upstream default). Note: gme builds with
`-std=c++11 -fno-rtti -fno-exceptions` by itself.

| Flavour | CFLAGS / CXXFLAGS | Link of a harness |
|---|---|---|
| `fuzz` | `-O2 -g -fno-omit-frame-pointer -fsanitize=address,undefined,fuzzer-no-link -fno-sanitize-recover=undefined` | harness compiled with `-fsanitize=address,undefined,fuzzer`; `libgme.a` + sanitized `libz.a` |
| `cov` | `-O1 -g -fprofile-instr-generate -fcoverage-mapping` (no sanitizers) | harness with `-fsanitize=fuzzer` for the libFuzzer `main`; **`-Wl,--whole-archive libgme.a -Wl,--no-whole-archive`** so every object counts |
| `plain` | `-O2 -g` | harness built with the standalone replay driver (`fuzz/replay_main.cc`: reads files from argv, calls `LLVMFuzzerTestOneInput`) |

Build time budget: a full library build must take < 1 minute on 5 cores (measured: 4 s).
`-O2` instead of the probe's `-O1` is a throughput lever (section 10); keep it unless it hides a bug.

### 4.4 Disk, memory, corpora

`data/` (gitignored): source clones, zlib prefixes, build dirs, corpora (`data/corpora/<arm>/<rep>/<harness>/`),
profile data. Hard limits: corpora total ≤ 2 GB (enforced with `-max_len` per harness, section 5.3, and
`-merge=1` after each round), all of `data/` ≤ 8 GB (rule: ≤ 15 GB per project; root disk is 97% full),
RAM ≤ 12 GB (5 jobs × `-rss_limit_mb=2048` = 10 GB worst case). `data/probe-asan/` is a stale build
from an earlier attempt and may be deleted. `logs/` and `private/` are gitignored.

### 4.5 Feasibility probe (not part of the results)

Run while writing this spec, scratch directory, not committed, **about 0.4 CPU-hours which count against the
40 CPU-hour budget** (recorded in `logs/cpu_ledger.csv` as the first row, job `spec-probe`):
- full library build with ASan/UBSan: 52 objects, 4 s wall on cores 8-12; sanitized zlib: seconds;
- a loader-only harness (`gme_open_data` with `gme_info_only`) ran at about 200,000 exec/s on one core;
- a harness that also plays audio ran at only about 6 exec/s per core in `-fork=5`; mutating the shipped
  `test.nsf` produced an input that takes 23 s (bounded, not an infinite loop) and a few seconds-long inputs
  in the corpus; calling `gme_ignore_silence(emu, 1)` removed the "skip up to 2 s of silence" loop; the first
  `gme_play` call has a large fixed cost (24 s for 908 inputs with one 1024-sample call vs 58 s with eight
  2048-sample calls);
- the first sanitizer stop in a 4-minute `-fork=5 -ignore_crashes=1` run was a UBSan shift-exponent report in
  the SMS PSG noise setup (an undefined-behaviour class, not memory safety);
- one generic `gme_open_data` harness seeded with `test.nsf` and `test.vgz` reached 29.4% line coverage after
  4 minutes, with the SPC, SAP, NSFE, SP2 loaders at 0%: the magic-dispatch problem that motivates per-format
  harnesses.
These probe numbers justify the design; they must not be quoted in the README as results.

---------------------------------------------------------------------------------------------------

## 5. Method

### 5.1 Principles
- Only public, documented API; every precondition quoted in the harness (examples: `gme_play` generates
  `count` 16-bit samples of stereo output, so `count` is even; `gme_mute_voice(i)` is for `i` in
  `[0, gme_voice_count)`; `gme_set_tempo` is documented around 1.0 and the library clamps it, so the
  harness uses 0.02..4.0; `gme_load_tracks` takes sizes that sum to the buffer it is given and is only valid
  for types whose fixed track count is 1).
- The harness copies the input into an **exact-size heap buffer** (`malloc(n)`), so ASan sees any read past
  the end of the input. libFuzzer's own buffer is larger.
- No global state is carried between executions; the emulator is created and deleted per input.
- Run with `ASAN_OPTIONS=detect_leaks=0:allocator_may_return_null=1:malloc_context_size=30:detect_stack_use_after_return=1:symbolize=1`
  (leaks are checked in a separate replay pass, section 5.6),
  `UBSAN_OPTIONS=print_stacktrace=1:halt_on_error=1`, `ASAN_SYMBOLIZER_PATH=$E/bin/llvm-symbolizer`.

### 5.2 Why libFuzzer settings are what they are (source: LLVM libFuzzer docs, read 2026-12-10)
- `-fork=1 -ignore_crashes=1 -ignore_timeouts=1 -ignore_ooms=1`: fork mode is crash-, timeout- and
  OOM-resistant (children are separate processes), so one job keeps fuzzing after a finding and saves each
  artifact (`-artifact_prefix=private/crashes/<job>/`). Fork mode's `-ignore_crashes` defaults to false, so it
  must be set. Cost: the same bug is saved again every time it is rediscovered; triage dedupes (5.5).
- `-max_total_time=<s>`, `-timeout=10` (ASan makes emulation about 20x slower than native; slow units are
  re-checked on the `plain` build, 5.5), `-rss_limit_mb=2048` (the memory limit I set for the project), `-malloc_limit_mb=1024`,
  `-max_len=<per harness>`, `-dict=dict/<fmt>.dict`, `-print_final_stats=1`, `-seed=<rep>` for repeatability.
- `-use_value_profile=0` by default (it grows the corpus on every compare operand; one optional arm
  `PSD+VP` runs only if CPU-hours are left).
- Power schedule: libFuzzer default (entropic). Reference: Böhme, Manès, Cha, "Boosting Fuzzer Efficiency: An
  Information Theoretic Perspective", ESEC/FSE 2020 (not re-implemented; named because the interview question
  will come).
- `-merge=1` to minimize corpora between rounds; `-minimize_crash=1 -runs=N` for crashing inputs.

### 5.3 Harness set (17 targets; the N in the bullet)

All sources in `fuzz/`; one shared header `fuzz/common.h` (type table, exact-size copy, tag fix-up,
`play_a_bit()`); `fuzz/fuzz_format.cc` is compiled once per file type with `-DFMT=<NAME>`.

Common body of a **format harness** `fuzz_<fmt>` (12 targets: `ay gbs gym hes kss nsf nsfe sap sp2 spc vgm vgz`):
```
copy input to exact-size heap buffer b[n]
force the magic: if n >= MAGIC_LEN, overwrite b[0..MAGIC_LEN) with the format tag   (fix-up, section 5.3.1)
emu = gme_new_emu(TYPE, gme_info_only); if gme_load_data(emu, b, n) == NULL:       # info-only path
    for t in 0 .. min(track_count, 16)-1: gme_track_info(emu, &i, t); gme_free_info(i)
gme_delete(emu)
emu = gme_new_emu(TYPE, 44100); if gme_load_data(emu, b, n) == NULL:              # playback path
    gme_ignore_silence(emu, 1)
    for t in {0, track_count-1}: if gme_start_track(emu, t) == NULL:
        repeat PLAY_CALLS (default 3, env FUZZ_PLAY_CALLS): gme_play(emu, 2048, out[2048])  # stop on error
    read gme_warning(), gme_track_ended(), gme_tell()
gme_delete(emu)
```
Per-format settings:

| Harness | gme type / magic fixed up | `-max_len` | Notes |
|---|---|---|---|
| `fuzz_nsf` | `gme_nsf_type`, `NESM\x1A` (5 bytes) | 65536 | header 0x80; chip_flags bits enable VRC6/VRC7/FDS/MMC5/N163/FME7 emulation |
| `fuzz_nsfe` | `gme_nsfe_type`, `NSFE` | 65536 | chunked (INFO, DATA, BANK, auth, time, tlbl, plst, NEND) |
| `fuzz_gbs` | `gme_gbs_type`, `GBS\x01` | 65536 | header 112 |
| `fuzz_ay` | `gme_ay_type`, `ZXAYEMUL` | 32768 | header 0x14 |
| `fuzz_hes` | `gme_hes_type`, `HESM` | 65536 | header 0x20, `DATA` block |
| `fuzz_kss` | `gme_kss_type`, `KSSX` (a second seed set uses `KSCC`) | 65536 | header 0x10 + optional extra header |
| `fuzz_sap` | `gme_sap_type`, `SAP\r\n` | 32768 | text header then binary blocks (`0xFFFF`) |
| `fuzz_gym` | `gme_gym_type`, `GYMX` | 65536 | header 428 |
| `fuzz_spc` | `gme_spc_type`, `SNES-SPC700 Sound File Data` (27 bytes) | 66560 | full file is 66048 bytes (header 0x100 + 64 KB RAM + DSP) plus optional `xid6` |
| `fuzz_sp2` | `gme_sp2_type`, `KSPC` | 140000 | collection of SPC files, header 16 |
| `fuzz_vgm` | `gme_vgm_type`, `Vgm ` | 32768 | header 0x40, command stream, GD3 tag |
| `fuzz_vgz` | `gme_vgz_type`, `\x1F\x8B` (2 bytes) | 16384 | raw mutation of the gzip container; the inflated VGM is not fuzzed structurally here (see `fuzz_vgm`) |

Other harnesses (5 targets):

| Harness | Public API under test | Design |
|---|---|---|
| `fuzz_open_any` | `gme_open_data`, `gme_identify_header` | **Round-1 baseline**: the obvious single harness, no fix-up, then the same info + playback body. It is the "U" arm of the ablation and stays in the repo as the baseline. `-max_len=70000` |
| `fuzz_m3u` | `gme_load_m3u_data`, `gme_track_info` | loads an embedded valid multi-track NSF (generated seed, compiled in), then `gme_load_m3u_data(emu, input, n)` and `gme_track_info` for every track; the M3U text parser is ~500 lines and has its own field parsers. `-max_len=4096` |
| `fuzz_tracks` | `gme_load_tracks`, `gme_fixed_track_count`, `gme_start_track` | `FuzzedDataProvider`: picks a type with fixed track count 1, splits the rest of the input into 1..4 chunks, passes consistent sizes, then starts every track and plays one buffer each. `-max_len=140000` |
| `fuzz_reader` | `gme_load_custom` (Callback_Reader path) | feeds the input through a callback reader that serves exactly the requested bytes and fails the `k`-th read, `k` from the first two input bytes; the type comes from the third byte; covers error paths and partial-load cleanup. `-max_len=65536` |
| `fuzz_control` | `gme_seek`, `gme_seek_samples`, `gme_set_tempo`, `gme_mute_voice(s)`, `gme_set_equalizer`, `gme_set_stereo_depth`, `gme_disable_echo`, `gme_enable_accuracy`, `gme_set_fade_msecs`, `gme_new_emu_multi_channel`, `gme_play` | loads the embedded valid seed of a type chosen by the first byte, then interprets the rest of the input as an operation stream with `FuzzedDataProvider`; arguments stay inside the documented ranges; at most 64 operations, `gme_seek` capped at 3000 ms to bound run time. `-max_len=512` |

The 12 + 5 targets give **N = 17**. The count reported in the headline claim is the number of targets that ran in the
final campaign; upstream has 0 harnesses (no in-repo fuzzers, no OSS-Fuzz project, section 2.1).
If a harness is dropped (for example a `fuzz_vgz` that adds nothing over `fuzz_vgm`), N is reduced honestly.

#### 5.3.1 Magic fix-up (and its limit)
A byte-mutating fuzzer breaks a 4-byte magic with probability near 1 per few mutations. The fix-up rewrites the
magic bytes inside the harness, so no execution is spent on `gme_wrong_file_type`. The price: bytes `0..MAGIC_LEN-1`
of a stored corpus file are meaningless, and the harness no longer tests the dispatch in `gme_open_data`
(that path stays covered by `fuzz_open_any`, which the ablation shows is weak, and by the upstream tests).
Dictionary tokens (5.4) supply the magic and keywords for the inner structure.

#### 5.3.2 Throughput levers (decided up front, because the probe was slow)
1. `gme_ignore_silence(emu, 1)` in every playback harness.
2. At most `PLAY_CALLS=3` calls of `gme_play(emu, 2048, ...)` (about 46 ms of audio each; ~1 emulated frame per call).
   Limit, recorded in "Limits": bugs that need seconds of emulated time are out of reach of the format harnesses;
   `fuzz_control` and a once-per-round long-play replay of the corpus (30 s of audio per file, on the
   `fuzz` build, not libFuzzer-driven) are the mitigations.
3. `-O2` library build, per-harness `-max_len`, `-timeout=10`.
4. Goal: median ≥ 20 exec/s per core on the playback harnesses, ≥ 1000 exec/s on `fuzz_m3u`; measure and record in
   `results/harness_speed.csv`; if below, tune within these levers and document what was achieved.

### 5.4 Seeds and dictionaries
- **Seeds** (`scripts/gen_seeds.py`, deterministic, my own design; run: `python scripts/gen_seeds.py seeds/`). One
  minimal *valid, playable* file per type, built from the header structs in `gme/*_Emu.h` at the pinned commit
  (NSF header 0x80 bytes, GBS 112, AY 0x14, HES 0x20 + `DATA`, KSS 0x10, GYM 428, SPC 0x100 + 64 KB + 128 B DSP
  registers, VGM 0x40 + commands, SAP text header + binary block, SP2 16 + embedded SPC, NSFE chunks, VGZ = gzip of
  the VGM seed). The program inside is a few opcodes of the target CPU that write to the sound chip registers
  and return (for example 6502 `LDA #imm / STA $4015 / RTS`; Z80 `LD A,n / OUT / RET`). Plus 2-3 variants per
  type (different chip flags / track counts / a tag block) so libFuzzer starts with distinct features.
  Upstream `test.nsf`, `test.vgz`, `test.m3u` are added to the matching seed directories.
  Sizes: all seeds together < 300 KB (the SPC seeds are ~66 KB each; keep one or two), committed to the repo.
  Acceptance: every seed loads (`gme_load_data` returns NULL), reports `track_count >= 1` and plays 1 s without a
  sanitizer report (`tests/test_seeds.py`).
- **Dictionaries** (`dict/<fmt>.dict`, AFL/libFuzzer syntax, hand-written, one per type plus `m3u.dict`): the magic
  strings from the loaders' `memcmp`/`BLARGG_4CHAR` checks (e.g. NSFE chunk ids `INFO`, `BANK`, `auth`, `time`,
  `tlbl`, `plst`, `DATA`, `NEND`; SAP tags `AUTHOR`, `NAME`, `DATE`, `SONGS`, `DEFSONG`, `TYPE`, `INIT`, `PLAYER`,
  `MUSIC`, `FASTPLAY`, `STEREO`, `NTSC`; M3U field separators and `::TYPE`; VGM `Gd3 `, `Vgm `), boundary
  values for 16/32-bit fields (`\xff\xff`, `\x00\x80`, `\xff\xff\xff\x7f`), and the opcodes that matter most
  (VGM `0x50 0x52 0x53 0x61 0x62 0x63 0x66 0x67 0xE0`).

### 5.5 Running and accounting
- **Runner** (`scripts/run_queue.py`): input is a job list (YAML). Each job = (build, harness, arm, rep, seed
  dir, dict, budget seconds). Five slots, one per core in 8..12; a job is started as
  `taskset -c <core> /usr/bin/time -f "%e %U %S" <fuzzer> -fork=1 ...`; **CPU-hours are `(user+sys)` from
  `time`, not wall-clock**, appended to `logs/cpu_ledger.csv` (job, harness, arm, rep, start, wall_s, user_s,
  sys_s, execs, load1 at start, exit reason). The runner refuses to start a job if the ledger sum + budget
  would exceed `CPU_HARD_CAP_H=38`. A sanity check: for a pinned fork-mode job, `(user+sys) / wall` must be in
  0.8..1.05, otherwise the accounting is wrong (the fork driver waits for its child).
- Long jobs run as `setsid nohup ... > logs/<name>.log 2>&1 &` and are polled; nothing is left running at the end
  of a build step.
- **Time series**: libFuzzer prints one `#N: cov: ... ft: ... corp: ... exec/s: ... time: <s>` line per fork job
  (~5 s each); `scripts/analyze.py` parses these for edge-coverage-vs-time. New corpus files carry their
  creation time (mtime), so a corpus snapshot at time `t` is the set of files with `mtime <= start + t`.

### 5.6 Coverage measurement (one method for baseline and for everything else)
Metric: **llvm-cov line coverage of the `gme/` sources compiled into the library**, from a `cov` build.
- Denominator: every function in every object linked with `--whole-archive` (so a loader never exercised counts as
  0%). Two views: **core** = `gme/*.cpp` and `gme/*.h` excluding `gme/ext/`, and **core+ext** = also
  `gme/ext/emu2413.c`. The headline is **core**. Sources not compiled in the default configuration
  (`Ym2612_MAME.cpp`, `Ym2612_GENS.cpp`, `Ym2612_*` alternatives) are not in the denominator; stated in "Limits".
  The harnesses, zlib and system headers are excluded by path prefix filtering in `coverage.py` (not by regex).
- Procedure for a corpus `C` and harness `H`: `LLVM_PROFILE_FILE=prof/H_%m.profraw ./H_cov -runs=0 C`
  (libFuzzer replays every file once and exits); `llvm-profdata merge -sparse prof/*.profraw -o all.profdata`;
  `llvm-cov export -summary-only -instr-profile=all.profdata ./H_cov [-object ./H2_cov ...]`; the script sums
  `lines.covered` / `lines.count` over the filtered files. Also report function and region coverage.
- **Baseline ("before", Y)**: no fuzzing. Build the upstream demos and tests with the same `cov` flags
  (`-DGME_BUILD_EXAMPLES=ON -DGME_BUILD_TESTING=ON`, upstream CMake), then run `ctest` (the NSF sanity test), and
  additionally `demo_mem` (on the shipped `test.vgz`) and `demo_multi` (on `test.nsf`), i.e. **every upstream
  program on every input the project ships**. This is deliberately the larger baseline (`Y_all`); the CI-only
  `ctest` figure (`Y_ctest`) is also stored. No existing fuzzers exist, so there is no third baseline.
- **Stages** for the results table: `C0` = upstream tests/demos; `C1` = round-1 corpora (seeds + R1 fuzzing);
  `C2` = final corpora (R2, after gap analysis). Z = `C2`.
- **Leak pass**: after the campaign, replay the final corpora once on a `fuzz` build with `detect_leaks=1`
  (`-runs=0`); leaks are reported as "other defects", never as memory-safety bugs.
- **Gap analysis** (`scripts/analyze.py gaps`): from `llvm-cov export` list files below 60% line coverage and
  functions with 0 hits; a human reads the top 15 and decides: new seed (generator change), dictionary token, harness
  change, or "unreachable by API". Each decision is a line in `docs/GAPS.md` with before/after coverage.

### 5.7 Triage (milestone 4)
1. **Collect**: every `crash-*`, `timeout-*`, `oom-*` artifact under `private/crashes/`.
2. **Reproduce and parse**: run the artifact on the `fuzz` build 3 times with `-runs=1`; parse the text with regexes:
   `ERROR: AddressSanitizer: (\S+)`, `READ|WRITE of size N`, `runtime error: ...` (UBSan), `SUMMARY:`,
   `libFuzzer: (timeout|out-of-memory)`, frames `#k 0x... in <func> <file>:<line>[:<col>]`. Not reproducible in 3/3 →
   discarded and counted ("flaky").
3. **Dedupe by crash state** (method taken from ClusterFuzz: crash type + top 3 "interesting" stack frames,
   `MAX_CRASH_STATE_FRAMES = 3`; for timeouts and OOMs the stack is not used, the harness name is, as ClusterFuzz
   does). Implementation: frames from sanitizer runtime, libFuzzer, libc and the harness are dropped; the first 3
   remaining frames (function name only, no line, no args) plus crash type plus access kind (READ/WRITE) are
   hashed: `key = sha1(type|access|f1|f2|f3)[:12]`. A second, finer key adds `file:line` and is used only to show
   where two keys with identical function names differ. Keys are merged across harnesses.
4. **Merge by root cause** by hand: two keys with different stacks but the same faulty line are one bug;
   one key with two unrelated faulty lines is two. The count K is of root causes.
5. **Minimize**: `./fuzz_x -minimize_crash=1 -runs=20000 -exact_artifact_path=<out> <crash>` then re-parse to check
   the key is unchanged; keep the smallest input per root cause (and the original for the record).
6. **Classify** from the sanitizer report:

| Report | Class | Counts toward K (memory safety)? |
|---|---|---|
| ASan heap-buffer-overflow / stack-buffer-overflow / global-buffer-overflow, READ or WRITE | OOB read / OOB write | yes |
| ASan heap-use-after-free, stack-use-after-return/scope, double-free, invalid-free | lifetime | yes |
| ASan SEGV on unknown address / null deref | null or wild pointer dereference | yes if a pointer is invalid because of unchecked input; no if it is a plain missing-NULL-check DoS (reported as "null deref", listed separately in the table) |
| ASan `allocation-size-too-big`, rss limit | unbounded allocation | no (resource exhaustion, "OOM") |
| UBSan `index out of bounds`, `pointer-overflow`, `object-size`, load/store of a null pointer | UB with a memory effect | yes if the access is genuinely outside the object |
| UBSan `shift-exponent`, `shift-base`, `signed-integer-overflow`, `float-cast-overflow`, `invalid-enum/bool`, `misaligned` | undefined behaviour | no ("UB, non-memory-safety") |
| libFuzzer timeout | slow input or hang | no; classified in step 7 |
| LSan leak | leak | no |

   The headline count includes only the "yes" rows, only root causes, only after step 8. Everything else is reported
   under its own heading in `private/FINDINGS.md`, and as counts-by-class in the public README.
7. **Timeouts and slow units**: replay on the `plain` build with `-timeout=120`: finishes under the limit =
   "slow input" (bounded; not a bug unless the time is more than 10 s native); does not finish = "hang": replay on the
   `fuzz` build with `-timeout=20`; libFuzzer prints the stack of the stuck thread at the alarm, which gives the loop. OOMs: re-run with `-rss_limit_mb=4096` to separate a
   real allocation bug from an ASan-induced limit.
8. **Novelty check (mandatory before "new")**: (a) replay the minimized input on the build of tag 0.6.6 and on
   HEAD; (b) read the upstream issue list (`gh issue list -R libgme/game-music-emu --state all`, read-only) and the
   advisories, and compare function and line of the root cause with issues #164-#178 and anything newer;
   (c) `git log -S` on the root cause line. Outcome per root cause: `new`, `already public (issue #n)`,
   `already fixed upstream (commit)`. K counts only `new`. The other two are reported as "reproduced known",
   which is also a result (section 9, E2). When the reports are later sent, any bug fixed in the meantime
   moves to "fixed upstream".
9. **Root cause**: read the code path from the sanitizer frame up to the unchecked value, write 5-10 lines in
   `private/FINDINGS.md` (file, function, line, which field of the input controls what, which check is missing).
10. **Fix and regression test (milestone 5)**: a minimal diagnostic patch in `private/patches/<id>.patch`
    against the pinned commit, never offered upstream (project policy, section 2.3). A regression test runs the
    minimized input through the `plain` and `fuzz` builds: fails before the patch (nonzero exit / sanitizer
    report), passes after (exit 0, no report). `private/regress/run.sh` runs all; `scripts/replay.sh` is the public
    runner and only prints a notice when `private/` is absent. The same patches are applied in a "fuzz-forward"
    build (`build.sh fuzz --patches private/patches`) for round 2, so the fuzzer can get past known bugs instead of
    rediscovering them; findings are always re-verified against the unpatched build.
11. **Disclosure draft (milestone 6)**: `private/reports/<id>.md`, one per root cause, following the project's
    SECURITY.md: affected versions (bisect over tags 0.6.2..0.6.6 and HEAD with the plain build, recorded),
    reproducer (hex dump, minimized file kept in `private/`), sanitizer trace, root cause, impact in plain words
    (out-of-bounds read of N bytes / crash on a crafted file; no exploit), a prose description of the missing
    check (no code), reporter line, suggested coordinated timeline (90 days, a suggestion, not a
    promise). The SECURITY.md allows e-mail from the README, the GitHub Security tab (private), or Issues for
    non-critical issues; the sender chooses. Nothing is published or sent by any script.

### 5.8 Known-bug rediscovery (ground truth; used for E2)
Build tag 0.6.5. Between 0.6.5 and 0.6.6 upstream committed ~16 fixes for crashes and out-of-bounds reads (the
list is in `git log 0.6.5..0.6.6`: AY init and null-pointer fixes, GBS negative time, VGM bounds/PSG clock, SPC
sample offset, HES CPU reads/writes, GYM bounds, NSF voice table, Ym2612_Nuked init, Blip_Buffer offset, ...).
Procedure: fuzz the 0.6.5 build in each ablation arm; for each deduped crash, replay on 0.6.6; if it no longer
crashes, find the fixing commit by `git bisect run` over the 43 commits (`scripts/bisect_fix.sh`; each step is a
4-second build) and record `fix_commit`. Output `results/known_bugs.csv`: one row per distinct fix commit that
some arm rediscovered, with first-seen CPU-seconds per arm and rep. Denominator for "recall" is the number of
fix commits in `git log 0.6.5..0.6.6` that touch a memory-safety check (list kept in `results/known_bug_candidates.csv`,
chosen by reading each diff); some may not be reachable through the public API, so recall is reported as a
fraction of candidates, not as a fraction of "all bugs". These bugs are public and fixed, so they may be named in
public files; unfixed ones never.

---------------------------------------------------------------------------------------------------

## 6. Repository layout

```
oss-fuzzing/
  README.md                 results table first, mermaid diagram, key plot, method, What didn't work, reproduce, limits
  SPEC.md  PROGRESS.md  LICENSE  .gitignore  requirements.txt  versions.env  Dockerfile
  fuzz/
    common.h  fuzz_format.cc  fuzz_open_any.cc  fuzz_m3u.cc  fuzz_tracks.cc  fuzz_reader.cc  fuzz_control.cc
    replay_main.cc          standalone driver for the plain build
    seed_embed.h            generated by build.sh from seeds/ (compiled-in valid files for m3u/control)
  seeds/<fmt>/*.bin         generated, committed (<300 KB total)
  dict/<fmt>.dict  dict/m3u.dict
  scripts/
    fetch.sh  build.sh  gen_seeds.py  run_queue.py  coverage.py  triage.py  analyze.py  plot.py
    bisect_fix.sh  replay.sh  check_public.sh  jobs/*.yaml (ablation.yaml r1.yaml r2.yaml)
  tests/                    pytest: test_seeds.py  test_triage.py (synthetic sanitizer text)  test_coverage.py
  results/                  CSV/JSON/PNG written by scripts only (counts and classes; no stack traces, no file:line of unfixed bugs)
    cpu_ledger.csv (copy of logs/)  harness_speed.csv  ablation.csv  coverage_stages.csv  coverage_by_file.csv
    known_bug_candidates.csv  known_bugs.csv  findings_summary.csv  fig_coverage_vs_cpu.png
  docs/                     HARNESSES.md (one paragraph per harness + preconditions)  GAPS.md  FINDINGS.md (public: counts only)
  oss-fuzz/projects/game-music-emu/   project.yaml  Dockerfile  build.sh  *.options  (built, never submitted)
  data/      (gitignored) sources, zlib, builds, corpora, profiles
  logs/      (gitignored) job logs, cpu_ledger.csv
  private/   (gitignored) crashes/ reports/ patches/ regress/ FINDINGS.md   <- unfixed-bug material lives ONLY here
```

---------------------------------------------------------------------------------------------------

## 7. Milestones and acceptance checks

| ID | Milestone | Deliverable | Acceptance check (measurable) |
|---|---|---|---|
| M1 | 1 Target selection | section 2 of this spec | table present, one library recommended; `versions.env` pins the commit; `git -C data/gme-src rev-parse HEAD` equals the pin |
| M2 | 2 Build | `fetch.sh`, `build.sh`, `Dockerfile`, 12 format harnesses + `fuzz_open_any`, seeds, dicts | `build.sh fuzz` and `build.sh cov` succeed, library build < 60 s on 5 cores; compile flags of `Data_Reader.cpp` contain `HAVE_ZLIB_H`; every harness runs 60 s on its seeds with no harness-caused report; `tests/test_seeds.py` passes; `docker build` + in-container smoke run (build + 30 s of one harness) succeeds with `--cpuset-cpus 8-12 --memory 4g` |
| M3 | 3 Baseline | `coverage.py`, upstream tests under the `cov` flags | `results/coverage_stages.csv` has `Y_all` and `Y_ctest` (core and core+ext, lines/functions/regions), produced by the same script as the later stages; running it twice gives identical numbers |
| M4 | 3 Run, round 1 | ablation (E1/E2) + R1 campaign | CPU ledger sums to the plan in section 10 (±10%); each job's `(user+sys)/wall` in 0.8..1.05; `harness_speed.csv` written; corpora ≤ 2 GB |
| M5 | 3 Gap analysis, round 2 | `docs/GAPS.md`, harnesses `fuzz_m3u fuzz_tracks fuzz_reader fuzz_control` (if not already in R1), seed/dict updates, R2 campaign | `coverage_stages.csv` has `C1` and `C2`; `C2 >= C1` for core line coverage; every gap decision in `GAPS.md` has a before/after number |
| M6 | 4 Triage | `triage.py`, `private/FINDINGS.md`, `results/findings_summary.csv` | 100% of artifacts parsed (or listed as unparsed); each root cause has key, class, minimized file, novelty verdict; `tests/test_triage.py` passes on synthetic sanitizer text covering every row of the 5.7 table; `findings_summary.csv` has class + count + status only |
| M7 | 5 Fix | `private/patches`, `private/regress` | for every root cause counted in K: regression test fails on the unpatched `fuzz` and `plain` builds and passes on the patched ones (`private/regress/run.sh` prints one line per bug); zero root causes without a test |
| M8 | 6 Disclosure | `private/reports/*.md` | one draft per root cause counted in K, each with: affected versions, reproducer, trace, root cause, impact, timeline suggestion; `grep -r "private/" .gitignore` present and `git ls-files | grep -c private/` is 0 |
| M9 | 7 README + OSS-Fuzz | README, key plot, `oss-fuzz/projects/game-music-emu/` | README table numbers all trace to files in `results/` by named command; the OSS-Fuzz Dockerfile builds (`docker build`, then `docker run ... compile` with `FUZZING_ENGINE=libfuzzer SANITIZER=address`) and `$OUT` contains all 17 fuzz targets, each of which runs `-runs=100` over its seed zip without error; `docker compose -p oss-fuzzing down -v` and removal of own images done |

---------------------------------------------------------------------------------------------------

## 8. Measurement plan for the headline numbers

| Quantity | Definition | Measured by | If not measurable / reword |
|---|---|---|---|
| **library** | game-music-emu (libgme), commit `579fc3b` | `versions.env` | n/a |
| **new harnesses** | count of distinct libFuzzer targets in `fuzz/` that ran in the final campaign (17 planned) | `ls fuzz/fuzz_*.cc` plus ledger rows; upstream has 0 (section 2.1) | if some are dropped, the count is those that ran |
| **CPU-hours** | sum of `(user+sys)` over all fuzzing jobs in the ledger, **including the ablation, the probe, and R1/R2** (exact, two decimals); a second figure for fuzzing + triage tooling is shown too | `logs/cpu_ledger.csv` → `results/cpu_ledger.csv`; `analyze.py cpu` | planned limit 40, plan 33; never write a rounded-down number |
| **line coverage before** | `Y_all` core line coverage of upstream tests and demos (section 5.6) | `coverage.py baseline` | state as "upstream tests and demos"; if `Y_all` is tiny (the demos run one NSF and one VGZ), say so, do not hide it |
| **line coverage after** | core line coverage of the union of all final corpora (`C2`), same script | `coverage.py stage C2` | if after < before (impossible unless a bug), fix the script |
| **new memory-safety bugs (K)** | root causes that pass step 8 of 5.7 as `new`, are in a "yes" row of the class table, have a regression test (M7) and a draft report (M8) | `private/FINDINGS.md`, public count in `findings_summary.csv` | K = 0 → "fuzzed ... reproduced R memory-safety bugs already fixed in 0.6.6 and found no new ones in the CPU-hours spent" (this is the E2 result); K counts only new ones and R is stated separately; "found" is never used for public or already-fixed bugs |
| **"reported through coordinated disclosure"** | only true after someone sends the reports; the repo never sends | status stays `report drafted, not yet sent` | reword to **"prepared K disclosure reports to the project's SECURITY.md"** until sent |
| **fixed upstream** | root causes of K whose fix is in upstream history when the README is written (check `git log` on the target branch at writing time) | `git fetch` + novelty check rerun at M9 | default 0: write "0 fixed so far" or drop the clause; never claim a fix that has not been seen upstream |
| **CVE identifier** | assigned by MITRE/GitHub after a report is sent; none at writing | n/a | omit it until a real identifier exists |

---------------------------------------------------------------------------------------------------

## 9. Experiments, results table, key plot

### 9.1 Arms (E1 coverage, E2 known-bug rediscovery) on the **0.6.5** build, equal CPU budget per arm

| Arm | Harnesses | Seeds | Dictionary | What it tests |
|---|---|---|---|---|
| **U** | `fuzz_open_any` only | `test.nsf`, `test.vgz` (what upstream ships) | none | the obvious first harness |
| **P** | 12 format harnesses (magic fix-up) | none (empty corpus) | none | does per-format dispatch help |
| **PS** | P | generated seeds + upstream files | none | do seeds help |
| **PSD** | PS | same | `dict/*.dict` | do dictionaries help |
| *(optional)* PSD+VP | PSD | same | same | `-use_value_profile=1`, only if ≥ 4 CPU-h unspent |

Budget per arm and repetition: **1.25 CPU-hours** (U: one job of 75 min; P/PS/PSD: 12 jobs of 6.25 min), 2
repetitions (`-seed=1,2`), so 4 arms × 2 reps × 1.25 = **10 CPU-hours**. Checkpoints for coverage at 25/50/75/100% of the
budget are taken from corpus file mtimes (5.5). Same `-timeout`, `-max_len`, `-rss_limit_mb` in all arms.
With 2 reps no significance test is claimed: report both reps and the min-max.

### 9.2 Campaign on HEAD (579fc3b)
- **R1**: all 13 round-1 harnesses (12 format + `fuzz_open_any`) + `fuzz_m3u`, started from the merged PSD corpora, ~7 CPU-h
  (`fuzz_nsf`, `fuzz_vgm`, `fuzz_spc`, `fuzz_gbs`, `fuzz_hes`, `fuzz_kss`, `fuzz_ay`, `fuzz_sap`, `fuzz_gym`: 0.6 h each;
  the smaller ones less). Then triage round 1, forward-patch build, gap analysis.
- **R2**: all 17 harnesses on the fuzz-forward build, ~11 CPU-h, weighted by gap-analysis results, continuing the
  R1 corpora. Then final coverage and triage.
- Leak pass and the long-play replay (5.3.2, 5.6) on the final corpora.

### 9.3 Tables and plot (all produced by `scripts/analyze.py` / `scripts/plot.py` from `results/*.csv`)

**Table 1, headline (README top).** Columns: `Stage | Corpus/tests | Harnesses | CPU-h | core line % | core function % | core+ext line %`.
Rows: `Upstream tests+demos (Y_all)`, `Upstream ctest only (Y_ctest)`, `C1 round 1`, `C2 final (Z)`.

**Table 2, per harness.** `Harness | API / format | seeds | dict | CPU-h | execs | median exec/s/core | final libFuzzer edge count | unique crash states | slow units`.

**Table 3, ablation.** `Arm | harnesses | CPU-h (total) | line % core at 100% budget (rep1, rep2) | edge count (sum of per-harness maxima) | known bugs rediscovered (of candidates) | median CPU-seconds to first rediscovery`.

**Table 4, coverage by file group.** `Group (formats loaders / CPU emulators / sound chips / core (Music_Emu, Blip, Effects) / tag+M3U / data readers / ext) | lines | Y_all % | C1 % | C2 %`.

**Table 5, findings (public).** `Class | count | status`. Status values: `report drafted, not yet sent`, `fixed upstream`,
`already public/fixed before my report (reproduced, not counted)`. No component names, no lines, for unfixed bugs.

**Key plot** `results/fig_coverage_vs_cpu.png` (matplotlib; one PNG, light and dark safe colours, labelled axes, units):
left panel = core line coverage (%) vs cumulative CPU-hours for arms U, P, PS, PSD (mean line, min-max band over
2 reps), a horizontal dashed line at `Y_all`; right panel = number of distinct known (0.6.5->0.6.6 fixed) bugs
rediscovered vs CPU-hours for the same arms (step curves). Title states the build (0.6.5), the budget (1.25 CPU-h per
arm per rep) and the host load range.

### 9.4 Hypotheses (to confirm or refute, and to write in "What didn't work" either way)
H1: U reaches clearly lower coverage than P/PS at equal CPU (probe: 29% with 4 loaders at 0%). H2: seeds matter more than
dictionaries for the CPU-emulator formats (a valid program has to exist before mutation reaches interesting opcodes).
H3: the 4-minute probe suggests UB reports appear early; a UB class can stall a harness until forward-patched.
Whatever the data says is what the README says.

---------------------------------------------------------------------------------------------------

## 10. Resource plan (cores 8-12 only; 5 cores)

| Item | CPU-h |
|---|---|
| Spec probe (already spent) | 0.4 |
| Step 1 smoke runs, speed tuning, docker smoke | 1.0 |
| Ablation, 4 arms × 2 reps × 1.25 | 10.0 |
| R1 campaign | 7.0 |
| R2 campaign | 11.0 |
| Triage, minimization (`-minimize_crash`), bisects, leak pass, long-play replay, coverage replays | 3.0 |
| **Planned total** | **32.4** |
| Reserve (optional arm PSD+VP, or extending R2) | 7.6 |
| Planned limit / hard cap enforced by the runner | 40 / 38 |

Wall-clock at 5 jobs in parallel: ablation ~2 h, R1 ~1.5 h, R2 ~2.3 h, plus idle time.
Processes: every job `taskset -c <core>`; builds `-j5` under `taskset -c 8-12`; Python analysis single process on core 8.
RAM ≤ 10 GB (5 × 2 GB), disk ≤ 8 GB under `data/`. Every timing number in the README (exec/s, speed) is taken from
pinned runs and printed with the load average at start (`uptime`); the host runs at load 15-45 from other users.
Docker: `--cpuset-cpus 8-12 --memory 4g`, names prefixed `oss-fuzzing-`; at the end `docker compose -p oss-fuzzing down -v`
if compose is used, and `docker rmi` of the images built here (never a global prune; never touch other containers).

---------------------------------------------------------------------------------------------------

## 11. Risks and mitigations

| Risk | Likelihood | Mitigation |
|---|---|---|
| Few or no new bugs (head freshly hardened, public issues already cover many) | medium-high | novelty check is mandatory; E2 gives a measured result even with K=0; wording in section 8; do not inflate K |
| UBSan noise (benign shifts, overflow) stops harnesses early | high (seen in the probe) | UB class table 5.7; fuzz-forward build with private patches; if a UB class blocks > 20% of jobs, compile that one check with `-fno-sanitize-recover` lifted for that harness only and write it down |
| Low exec/s with playback | high (seen: ~6/s/core) | levers in 5.3.2, measured and recorded; slow units replayed on `plain` |
| Harness misuse mistaken for library bugs | medium | preconditions quoted in each harness; every crash checked against `gme.h` docs before it counts; harness-caused crashes go to "What didn't work" with a count |
| Same bug saved thousands of times in fork mode | high | cap artifacts per job at 200 (runner deletes extra files by key after dedupe); dedupe by key |
| Disk (root 97% full) | medium | corpora minimized with `-merge=1`; `data/` ≤ 8 GB; delete build dirs of finished experiments |
| CPU accounting wrong in fork mode | low | `(user+sys)/wall` check per job; `time` wraps the driver |
| Coverage inflated by non-linked objects | low | whole-archive link; test in `tests/test_coverage.py` that a file with no executed function appears with 0% |
| Upstream moves | low | all numbers are tied to the pinned commit; README says so |
| Maintainer policy on code contributions | certain | no patch offered; reports are human-confirmed; any fix is written by a person |
| Mistaken disclosure of unfixed bug through a committed file | low, severe | `private/` ignored; `scripts/check_public.sh` greps tracked files for `ERROR: AddressSanitizer`, `crash-`, `SUMMARY:` and for file:line patterns of `gme/*.cpp`; run before every commit and in M8 |
| OSS-Fuzz base image large | low | 0.76 GB compressed; pulled once; removed at the end |

---------------------------------------------------------------------------------------------------

## 12. Binding security and ethics rules

Defensive only: no exploit, no proof-of-concept beyond a minimized crashing input kept in `private/`, no payloads.
Fuzz only processes started on this host. Never contact the maintainers or anyone else: no issues, PRs, comments,
advisories or e-mails; reading public pages is allowed. Unfixed-bug material (crash files, traces, file/line,
root cause, patches, draft reports) exists only in `private/` (gitignored, never committed). Public files give
counts and bug classes only. `fuzz/` and `scripts/` are public and contain no crash data. No machine-learning model in the pipeline.
Honesty: every README number comes from a file under `results/` written by a committed script, named with its command;
the host load is printed next to timing numbers; failed ideas go into "What didn't work" with numbers.

---------------------------------------------------------------------------------------------------

## 13. Decisions

Recorded with reasons in `PROGRESS.md` under "Decisions" (target, pin, cores, zlib, flags, UB policy, patch policy,
counting rule, baseline definition, arms, budgets, Docker base).

---------------------------------------------------------------------------------------------------

## 14. Build steps

Four sequential steps. Each step ends with a commit (Conventional Commits, no trailers), an updated
`PROGRESS.md`, no job left running, and `scripts/check_public.sh` clean.

### Step 1: Foundation, build, round-1 harnesses, baseline coverage (M2, M3; ≤ 1.0 CPU-h)
**Goal.** Reproducible builds of libgme at the pinned commit in three flavours; 12 format harnesses +
`fuzz_open_any` + `replay_main`; generated seeds and dictionaries; baseline coverage of the upstream tests; the runner and
the CPU ledger; the Dockerfile.
**Do.** `fetch.sh` (clone/checkout pin, zlib download + sha256, `git worktree`/second clone for tag 0.6.5 and 0.6.6 builds);
`build.sh {fuzz|cov|plain} [--rev REV] [--patches DIR]`; harness sources with preconditions commented; `gen_seeds.py`;
dictionaries; `run_queue.py` with ledger and hard cap (first ledger row is the 0.4 CPU-h probe, from section 4.5);
`coverage.py baseline` / `stage`; `check_public.sh`; `tests/test_seeds.py`, `tests/test_coverage.py`; `Dockerfile`
(`FROM debian:trixie`, apt clang cmake ninja zlib1g-dev python3; copies the repo; builds the fuzz flavour and runs
`fuzz_nsf` for 30 s; use the local `debian:latest` if the pull is slow).
**Acceptance.** M2 and M3 rows of section 7 pass; `results/harness_speed.csv` has a 60 s pinned speed measurement for
each of the 13 harnesses (median exec/s with load average) and the levers in 5.3.2 were applied; `Y_all` and `Y_ctest`
recorded; the ledger's first rows are correct; `data/probe-asan` removed.

### Step 2: Ablation and round-1 campaign (M4; ≈ 17 CPU-h)
**Goal.** Measured answer to H1-H3 and a first corpus on HEAD.
**Do.** Build 0.6.5, run the arms U/P/PS/PSD × 2 reps (`jobs/ablation.yaml`), snapshot checkpoints, replay on the
`cov` build, rediscovery via `bisect_fix.sh` (`known_bug_candidates.csv`, `known_bugs.csv`); then R1 on HEAD
(`jobs/r1.yaml`) with `fuzz_m3u` added. Write `ablation.csv`, `coverage_stages.csv` (C1), `harness_speed.csv` update, first
version of `fig_coverage_vs_cpu.png`. Triage of R1 crashes starts here (parse, dedupe, minimize) because round 2 needs the
forward-patch build.
**Acceptance.** M4 row of section 7; ablation table filled with both reps; figure renders; every arm used equal CPU
(ledger, ±5%); a short written reading of the ablation in `docs/GAPS.md` (what it says about H1-H3, numbers, not adjectives).

### Step 3: Gap analysis, round 2, triage, fixes, reports (M5, M6, M7, M8; ≈ 14 CPU-h)
**Goal.** Raise coverage where it is cheap to, finish the findings pipeline, produce the private deliverables.
**Do.** Gap analysis (5.6) and its decisions; add `fuzz_tracks`, `fuzz_reader`, `fuzz_control`; extend seeds/dicts; patch
build from private patches; R2 (`jobs/r2.yaml`); final coverage `C2`; leak pass and long-play replay; complete
triage (5.7 steps 1-9) with the novelty check; diagnostic patches and regression tests (step 10); draft reports (step 11);
`private/FINDINGS.md`; `results/findings_summary.csv`; `docs/FINDINGS.md` (public counts only); `tests/test_triage.py`.
**Acceptance.** M5, M6, M7, M8 rows of section 7; ledger total ≤ 38 CPU-h; if K = 0 the E2 result and the wording of section 8
are in `docs/FINDINGS.md`; `check_public.sh` passes; no `private/` path in `git ls-files`.

### Step 4: OSS-Fuzz integration, README, final verification (M9; ≤ 0.5 CPU-h)
**Goal.** Ship the repo: integration files, README written in the first person, every number traceable.
**Do.** `oss-fuzz/projects/game-music-emu/` (`project.yaml` with `language: c++`, `sanitizers: [address, undefined]`,
`fuzzing_engines: [libfuzzer]`, `main_repo` = the upstream URL, `primary_contact` left as a marked value to fill before
submitting, since a contact address is not mine to invent; `Dockerfile` from `gcr.io/oss-fuzz-base/base-builder:ubuntu-24-04` that clones the pinned
commit; `build.sh` that builds libgme with `$CFLAGS/$CXXFLAGS`, compiles each harness against `$LIB_FUZZING_ENGINE`,
zips the seeds into `$OUT/<target>_seed_corpus.zip`, copies dictionaries as `<target>.dict` and writes `.options` with
`max_len`); build it in the base-builder image on cores 8-12 and run each target `-runs=100`; README (results table first,
Mermaid architecture diagram, key plot, method, harness design, coverage table, findings table with only counts and the
status `report drafted, not yet sent`, "What didn't work" with numbers including harness-caused crashes and the dead ends of
the throughput work, reproduce steps with generic commands, limits: default YM2612 core, 3 short play calls, one
host, 2 reps, no human review of the claim "new" beyond the novelty check); state the headline claim with measured values and
reworded clauses per section 8; `docker rmi` own images, `docker compose -p oss-fuzzing down -v` if used; final
`check_public.sh`; final commit.
**Acceptance.** M9 row of section 7; every number in the README appears in a file under `results/` with the command that
wrote it; README has no absolute host path, no process wording; `git status` clean; no container,
volume or image of this project left (`docker ps -a --filter name=oss-fuzzing`, `docker images | grep oss-fuzzing` empty).
