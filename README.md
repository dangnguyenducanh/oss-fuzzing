# oss-fuzzing

Fuzzing game-music-emu (libgme), an open-source C++ library that parses chiptune files, with libFuzzer, ASan and UBSan: 18 new harnesses, one coverage method for the before and the after, a crash triage pipeline, and an OSS-Fuzz project that is built but not submitted.

## 1. Project Introduction

[game-music-emu](https://github.com/libgme/game-music-emu) (libgme) plays 12 kinds of video-game music files (NSF, GBS, SPC, VGM and others) by emulating the CPUs and sound chips of old consoles. It parses untrusted files, it is written in C++ with a lot of pointer arithmetic, and it is used by media players. It is not in OSS-Fuzz, it has no fuzzers of its own, and its issue tracker already contains many memory-safety reports. That makes it a good target for learning how to do the whole job well: write harnesses that respect the API, measure coverage honestly, triage thousands of crashes down to a few root causes, and decide for each one whether it is new.

I built this to practise vulnerability research end to end. Every number in this file comes from a CSV under `results/` that a committed script wrote, and the command is named next to it.

**Headline result.** I wrote 18 libFuzzer harnesses (upstream has none) and spent 30.14 CPU-hours fuzzing (34.74 with builds, triage and every other job). Line coverage of the library core went from 19.42 % (the upstream tests and demos) to 91.63 % (the final corpora), measured with the same llvm-cov script. I prepared 3 disclosure reports for new memory-safety bugs (1 null or wild pointer dereference, 2 out-of-bounds reads) with a regression test each. Nothing has been sent: 0 fixed upstream, no CVE. The reports and crash inputs stay out of this repository until the maintainers have them.

## 2. Project Overview, Features and Results

### Features

- **One harness per file type, plus API-level harnesses.** 12 format harnesses (one source file compiled once per type), a generic `gme_open_data` harness, a playlist (M3U) harness and four harnesses that fuzz API calls rather than file bytes (`fuzz_tracks`, `fuzz_reader`, `fuzz_file`, `fuzz_control`). Each harness quotes the `gme.h` precondition it relies on, because a crash that breaks a documented precondition is my bug, not the library's. Design notes: [docs/HARNESSES.md](docs/HARNESSES.md).
- **Generated seeds and dictionaries.** 31 seed files written by `scripts/gen_seeds.py` (175,892 bytes, no third-party music files), 13 dictionaries.
- **One coverage method.** llvm-cov line coverage of `gme/` with every harness linked with `--whole-archive`, so a file nothing calls counts as 0 % instead of vanishing from the denominator. The baseline is every upstream program on every input the project ships.
- **A queue runner with a CPU ledger.** Jobs stop on CPU time, not wall time, so every ablation arm gets the same CPU although other users share the machine. Every job (and every hand run, marked as an estimate where I could only estimate) is in `results/cpu_ledger.csv`.
- **Triage.** Stack-based crash states in the style of ClusterFuzz, replay on the unpatched pinned commit and on 0.6.6, `-minimize_crash`, class from the sanitizer report, slow inputs re-run on a plain build, a novelty check against all public issues and advisories.
- **A guard against publishing unfixed-bug material.** `scripts/check_public.sh` fails if sanitizer text, crash files or `gme/*.cpp:line` references would be committed.
- **An OSS-Fuzz project** in `oss-fuzz/projects/game-music-emu/` (18 targets with seed zips, dictionaries and options), built and run in the OSS-Fuzz images. Not submitted.
- **82 pytest tests** for the tools (synthetic sanitizer text for every row of the class table, a fake harness that reproduces a restart loop, synthetic coverage data, seed validity, the OSS-Fuzz copy).

### Architecture

```mermaid
flowchart LR
  subgraph IN[Pinned inputs]
    SRC[libgme at 579fc3b<br/>tags 0.6.5 and 0.6.6]
    ZL[zlib 1.3.1]
    SEED[generated seeds<br/>and dictionaries]
  end
  SRC --> BUILD[build.sh<br/>fuzz, cov, plain, asan]
  ZL --> BUILD
  H[18 harnesses in fuzz/] --> BUILD
  BUILD --> RUN[run_queue.py<br/>taskset, CPU-time budget,<br/>CPU ledger]
  SEED --> RUN
  RUN --> CORP[corpora]
  RUN --> ART[crash artifacts<br/>private]
  CORP --> COV[coverage.py<br/>llvm-cov replay]
  COV --> RES[results/*.csv]
  ART --> TRI[triage.py<br/>dedupe, replay on head and 0.6.6,<br/>minimize, classify]
  TRI --> NOV[novelty check<br/>issues and advisories]
  NOV --> PRIV[private register,<br/>regression tests,<br/>draft reports]
  TRI --> RES
  PRIV --> RES
  RES --> RD[readme_tables.py<br/>README tables, plot]
  H --> OSS[oss-fuzz project<br/>built and replayed in<br/>the OSS-Fuzz images]
  SEED --> OSS
```

### Method

1. **Target.** I screened five libraries that parse untrusted input (audio, archive and image formats) on four criteria: in OSS-Fuzz or not, fuzzing inside the repository, a `SECURITY.md`, recent maintenance. libgme scored highest ([SPEC.md](SPEC.md), section 2). Its main caveat is stated up front: the 0.6.6 release fixed about a dozen out-of-bounds reads in one weekend, so a crash I find may already be public.
2. **Pin.** Everything fuzzed is commit `579fc3b` (the tip of the default branch when I checked on 2026-12-11). The ablation runs on tag 0.6.5, because the fixes between 0.6.5 and 0.6.6 are public ground truth for what a harness design can find.
3. **Build flavours** (`scripts/build.sh`): `fuzz` (ASan + UBSan + libFuzzer, `-DNDEBUG`), `cov` (llvm-cov only), `plain` (no instrumentation, to tell a slow input from a hang), `asan` (ASan only, to tell a memory error from a UB report). zlib is built from source with the same flags, and the build fails if `HAVE_ZLIB_H` is missing from `Data_Reader.cpp`, because without it VGZ support silently disappears.
4. **Harness design.** The loader of each format checks a fixed tag and a mutator breaks a 4-byte tag within a few steps, so each format harness rewrites exactly the tag bytes the loader checks and the mutations go to the inner structure. The input is copied into an exact-size heap block (libFuzzer's own buffer is larger, so a read just past the end would go unseen). The emulator is created and deleted per input. After loading, a harness reads the track info and plays about 70 ms of audio (three calls of 2,048 samples) of the first and last track.
5. **Ablation** (0.6.5, 1.25 CPU-h per arm and repetition, 2 repetitions): U = one generic harness with the two upstream sample files, P = per-format harnesses with an empty corpus, PS = P + my seeds, PSD = PS + dictionaries.
6. **Round 1 and round 2 on the pinned commit.** Round 1: 14 harnesses from the merged ablation corpora. Gap analysis of what llvm-cov still shows as uncovered ([docs/GAPS.md](docs/GAPS.md)). Round 2: 17 harnesses including the four new API-level ones.
7. **Triage and findings** ([docs/FINDINGS.md](docs/FINDINGS.md)): a root cause counts once, only if it is a memory-safety class, only if it is new after the novelty check, and only with a regression test and a draft report.

### Results

All coverage numbers are line, function and region coverage of the library core (`gme/` without `gme/ext/`, 19,579 lines at the pinned commit), measured by the same script for every row (`python scripts/coverage.py baseline`, then `python scripts/coverage.py stage NAME CORPUS_DIR`). The file is `results/coverage_stages.csv`. The CPU-h of `C1u` and `C2` include the 2.50 CPU-h PSD arm that built the start corpora of round 1.

<!-- table:coverage -->
| Stage | What was run | Harnesses | CPU-h | Core lines % | Core functions % | Core regions % | Core + ext lines % |
|---|---|---|---|---|---|---|---|
| `Y_ctest` | `ctest` of the upstream repository | upstream | 0 | 10.13 (1984 of 19579) | 19.26 | 6.66 | 9.65 |
| `Y_all` | `ctest` + both upstream demos on their sample files (the baseline) | upstream | 0 | 19.42 (3802 of 19579) | 30.60 | 11.87 | 18.50 |
| `S0` | my generated seed files replayed once, no fuzzing | 13 | 0 | 49.62 (9716 of 19579) | 72.55 | 32.08 | 50.12 |
| `C1` | round 1 corpora | 14 | 6.6 | 87.20 (17073 of 19579) | 76.60 | 90.34 | 86.18 |
| `C1u` | round 1 plus the ablation corpora, no round 2 (control) | 14 | 9.1 | 87.43 (17118 of 19579) | 76.60 | 90.69 | 86.40 |
| `C2` | final corpora, after round 2 | 18 | 21.07 | 91.63 (17940 of 19579) | 83.71 | 94.20 | 90.62 |
<!-- /table -->

`C1u` is the control for "more corpus without round 2": 9.1 CPU-h instead of 6.6 moves the result by 0.23 points, while round 2 moves it by 4.20 points. 44 corpus files crash the sanitizer-free coverage build and are left out of the `C2` replay, so `C2` can only be low by that.

**Coverage by group of files** (`python scripts/analyze.py groups`, file `results/coverage_by_group.csv`). Most of the gain from round 1 to round 2 comes from the API-level harnesses: lines missing in `Effects_Buffer.cpp` went from 202 to 26, in `Data_Reader.cpp` from 144 to 25, in `gme.cpp` from 123 to 32, in `Music_Emu.cpp` from 95 to 12 (`python scripts/gaps.py compare C1 C2`, file `results/gaps_C1_to_C2.csv`). The saturated parser harnesses gained at most 10 edges in 0.3 to 0.6 CPU-h each.

<!-- table:groups -->
| Group of files | Files | Lines | `Y_all` % | `S0` % | `C1` % | `C2` % |
|---|---|---|---|---|---|---|
| sound chips and DSPs | 37 | 6065 | 26.35 | 69.33 | 86.31 | 88.59 |
| CPU emulators | 20 | 7515 | 3.49 | 17.54 | 90.99 | 91.82 |
| format loaders | 24 | 3824 | 13.60 | 74.22 | 92.00 | 96.34 |
| playlist (M3U) | 2 | 401 | 1.50 | 92.02 | 97.01 | 97.01 |
| data readers | 2 | 276 | 51.09 | 47.10 | 47.83 | 90.94 |
| core, buffers and public API | 21 | 2472 | 51.58 | 58.29 | 64.72 | 82.04 |
<!-- /table -->

1,639 core lines (8.4 %) are still uncovered. `Multi_Buffer.cpp` (153 lines, 0.8 points) cannot be reached through the public API, and about 540 lines in the six CPU emulators (mostly macro lines and interrupt paths) were not reached by any corpus.

**Key plot: what the harness design buys at equal CPU** (`python scripts/plot.py`, file `results/fig_coverage_vs_cpu.png`; ablation on 0.6.5, 1.25 CPU-h per arm and repetition, host load 26 to 74).

![Ablation on 0.6.5: coverage and rediscovered known bugs against CPU-hours](results/fig_coverage_vs_cpu.png)

<!-- table:ablation -->
| Arm | Harnesses | CPU-h (2 reps) | Core lines % (rep 1 / rep 2) | Edges (rep 1 / rep 2) | Fixed bugs rediscovered of 19 (rep 1 / rep 2) |
|---|---|---|---|---|---|
| U | 1 | 2.5 | 21.38 / 21.70 | 1275 / 1325 | 2 / 3 |
| P | 11 | 2.5 | 47.93 / 48.76 | 7093 / 7817 | 8 / 8 |
| PS | 11 | 2.5 | 78.19 / 74.48 | 11243 / 10832 | 10 / 10 |
| PSD | 11 | 2.5 | 78.55 / 74.28 | 11298 / 10779 | 11 / 9 |
<!-- /table -->

(`python scripts/analyze.py ablation`, file `results/ablation_summary.csv`.) On 0.6.5, the upstream tests and demos reach 19.96 % and my generated seeds replayed once reach 46.61 %. "Fixed bugs rediscovered" counts the 19 candidate fix commits between 0.6.5 and 0.6.6 whose bug an arm's crashes reproduce, found by bisecting (`python scripts/ablation.py rediscovery`, file `results/known_bugs.csv`); 11 of the 19 were rediscovered by at least one arm. With two repetitions I claim no effect of the dictionaries: they change line coverage by +0.36 and -0.20 points while two repetitions of the same arm differ by 3.7 points.

**Per harness** (`python scripts/analyze.py r1` and `r2`, files `results/r1_harness.csv` and `results/r2_harness.csv`; the last three columns are from the last round that ran the harness, `fuzz_vgz` only in round 1). Throughput is execs per CPU-second (user plus system time of the whole fork-mode process group), because wall-clock is inflated by other users' load: the machine is an Intel Core Ultra 9 285K with 24 cores, 156 GB of RAM and a load average of 26 to 84 at job start, with the jobs pinned to 5 cores.

<!-- table:harnesses -->
| Harness | Dictionary | Round 1 CPU-h | Round 2 CPU-h | Exec per CPU-s (last round) | Edges at the end (last round) | Load at job start |
|---|---|---|---|---|---|---|
| `fuzz_ay` | yes | 0.60 | 0.40 | 2201.2 | 1413 | 62.36 |
| `fuzz_control` | no | - | 1.50 | 18.5 | 2766 | 32.14 |
| `fuzz_file` | no | - | 1.23 | 113.2 | 5473 | 32.14 |
| `fuzz_gbs` | yes | 0.60 | 0.30 | 375.5 | 1194 | 27.67 |
| `fuzz_gym` | yes | 0.60 | 0.30 | 22.1 | 764 | 41.49 |
| `fuzz_hes` | yes | 0.60 | 0.40 | 201.7 | 1042 | 69.79 |
| `fuzz_kss` | yes | 0.60 | 0.30 | 369.8 | 1533 | 37.35 |
| `fuzz_m3u` | yes | 0.10 | 0.60 | 3138.5 | 1101 | 63.08 |
| `fuzz_nsf` | yes | 0.60 | 0.60 | 97.1 | 1456 | 32.14 |
| `fuzz_nsfe` | yes | 0.30 | 0.60 | 439.3 | 1749 | 26.43 |
| `fuzz_open_any` | no | 0.30 | 1.32 | 95.0 | 5598 | 32.14 |
| `fuzz_reader` | no | - | 1.23 | 236.7 | 5301 | 32.14 |
| `fuzz_sap` | yes | 0.60 | 0.30 | 163.1 | 840 | 43.04 |
| `fuzz_sp2` | yes | 0.30 | 0.30 | 1234.1 | 1028 | 61.61 |
| `fuzz_spc` | yes | 0.60 | 0.30 | 1032.6 | 898 | 48.92 |
| `fuzz_tracks` | no | - | 1.27 | 13.6 | 1640 | 54.36 |
| `fuzz_vgm` | yes | 0.60 | 1.02 | 9.0 | 1050 | 45.25 |
| `fuzz_vgz` | yes | 0.20 | - | 10.3 | 1361 | 79.64 |
<!-- /table -->

My goal was at least 20 execs per CPU-second for the playback harnesses. `fuzz_control` (18.5), `fuzz_tracks` (13.6), `fuzz_vgm` (9.0) and `fuzz_vgz` (10.3) miss it: the first two pay for playing audio through the sanitizers, the last two for the FM chip emulation.

**Findings** (`python scripts/findings.py summary`, file `results/findings_summary.csv`; counts and classes only, details in [docs/FINDINGS.md](docs/FINDINGS.md)).

<!-- table:findings -->
| Class | Count | Status |
|---|---|---|
| null or wild pointer dereference | 1 | report drafted, not yet sent |
| out-of-bounds read | 2 | report drafted, not yet sent |
| out-of-bounds read | 2 | already public (reproduced, not counted) |
| leak | 1 | not counted: leak |
| slow input or hang | 2 | not counted: slow input or hang |
| undefined behaviour only | 5 | not counted: undefined behaviour only |
| unbounded allocation | 2 | not counted: unbounded allocation |
<!-- /table -->

I count 3 root causes as mine (K = 3), at commit `579fc3b`. Two of the three need a particular use of the public API in addition to a valid or crafted file; the drafts say so. Round 2 saved 878 artifacts in 13 jobs, which fall into 41 first-stage groups and 19 crash states (`results/triage_r2.csv`). The novelty check on 2026-12-11 read 108 issues and 26 advisories; upstream `master` was still `579fc3b`. Two out-of-bounds reads that upstream has already published still reproduce on the 0.6.6 tag and on the pinned commit; I list them and do not count them. The regression tests (7 of 7 cases, run on 2026-12-11) fail on at least one unpatched build flavour and pass on all patched ones. Severity as I judge it in the drafts is low to medium. Nothing here is a claim of "reported": nothing has been sent, and the word is not used until it is true.

**Leak pass and long play** (`python scripts/leakpass.py data/union/c2`, file `results/leakpass.csv`; `python scripts/longplay.py ...`, file `results/longplay.csv`). Replaying the final corpora (56,909 files, 18 harnesses) with leak detection, 14 harnesses report one leak stack, 186,160 bytes in 26 allocations in total, caused by the empty input and reproduced with a three-line program. A 30-second play of 360 corpus files (30 per format) finished 355 files with no report; 5 hit the 120-second limit under ASan and all 5 finish on the plain build (up to 44.5 s of wall time for 30 s of audio, load 34): slow inputs, not hangs.

**OSS-Fuzz project** (`bash scripts/ossfuzz_check.sh`, files `results/ossfuzz_check.csv` and `results/ossfuzz_summary.csv`). It builds in the `base-builder` image with `compile` and runs each target in the `base-runner` image with `run_fuzzer`, on cores 8-12 with 4 GB.

<!-- table:ossfuzz -->
| Sanitizer | Targets | 100 mutated runs, clean | stopped in libgme code | other failure |
|---|---|---|---|---|
| address | 18 | 18 | 0 | 0 |
| undefined | 18 | 16 | 2 | 0 |

Seed replay (`-runs=0` over each target's seed zip): 36 of 36 target and sanitizer pairs exit 0.
<!-- /table -->

The two UBSan stops are the shift-exponent class of undefined behaviour that is already in the findings table as "not counted". I left the library as it is in this build instead of hiding them. The mutated runs use `-seed=1`; other seeds find other states, so this is a smoke test of the build and not a claim about the library.

**CPU** (`python scripts/analyze.py cpu`, files `results/cpu_ledger.csv` and `results/cpu_summary.csv`). The fuzzing figure is the sum of every libFuzzer job, including the 0.4 CPU-h probe I ran while choosing the target (an estimate), the 0.36 CPU-h of the discarded first ablation attempt and the speed runs. I planned 38 CPU-h at most and used less.

<!-- table:cpu -->
| Item | CPU-h |
|---|---|
| Fuzzing jobs (probe, speed runs, ablation, round 1, round 2) | 30.14 |
| Builds, triage, coverage replays, merges, leak pass, long play, OSS-Fuzz check | 4.60 |
| Total in the ledger (limit 38) | 34.74 |
<!-- /table -->

### What didn't work

- **Assertions compiled in hid the bugs.** My first ablation attempt (0.36 CPU-h, five jobs) ran on builds with asserts on. libgme aborted at the first violated invariant, so the memory error behind it was never reached, while several 0.6.6 fixes replaced exactly such asserts with real checks. I discarded it and re-ran all arms from zero with `-DNDEBUG`, like CMake's own Release builds.
- **The obvious harness.** One `gme_open_data` harness reached 21.4 to 21.7 % line coverage in 1.25 CPU-h, the level of the upstream tests and demos (19.96 % on 0.6.5), and rediscovered 2 or 3 of the 19 known bugs. Per-format harnesses without seeds reached 47.9 to 48.8 % and 8 bugs. Seeds were worth 26 to 30 points more.
- **Dictionaries.** No measurable gain (+0.36 and -0.20 points, +1 and -1 known bugs, inside the 3.7-point gap between repetitions).
- **Faster build without compare tracing.** Building the library without libFuzzer's compare tracing gave 1.8 to 4.7 times more execs per CPU-second (for example `fuzz_nsf` 55 to 258) but fewer edges after 60 s in 4 of 5 harnesses (for example `fuzz_gym` 663 to 574), one repetition (`python scripts/analyze.py lever`, file `results/lever_nocmp.csv`, load 45). I kept the standard build.
- **Harness mistakes, which are mine.** `fuzz_vgm` ran at 3.7 execs per CPU-second because a mutated YM2612 clock field made the first `gme_play` take 4.5 s for a 353-byte file; clamping the clock to 16 MHz gave 19.0 (documented in `docs/HARNESSES.md`; the price is that an input that depends on an extreme FM clock is out of reach). The first `fuzz_reader` ran at 3.7 execs per CPU-second and needed a shorter play pass (now 237). `fuzz_control` had 2 timeouts because it charged a seek in milliseconds instead of milliseconds divided by tempo; I stopped it, fixed it and continued with another seed. `fuzz_open_any` did not start in the first speed run because libFuzzer wants seed directories, not files.
- **A restart loop in my own leak pass.** libFuzzer reports a leak at exit as a crash with an empty artifact, my script looked for a corpus file to drop, found none, and restarted forever. I killed it after about 9 minutes and booked an estimated 0.75 CPU-h (an upper bound, in the ledger as `leakpass-discarded`). The script now recognises the report and a test with a fake harness reproduces the situation.
- **Coverage replay on a sanitizer-free build.** A corpus file that is harmless under ASan's allocator can corrupt the heap of the coverage build and hang or kill the replay with no crash file. The script now replays file by file when a replay dies, limits each replay to 1,200 s, and leaves out the 44 files that crash it.
- **Not rediscovered, not reachable.** 8 of the 19 known fixes were never rediscovered by any arm in 1.25 CPU-h; I did not check whether they are reachable through the public API. One HES repetition stalled at 388 edges against 825 in the other and I did not find the cause. A YM2413 VGM seed does not load because the default CMake build stubs that chip.
- **Fork-mode floods.** The arms saved 5,600 to 8,200 crash artifacts each, and one UB-only state produced 1,684 artifacts in a single round-1 job and made it restart instead of fuzz; 42,795 ablation artifacts reduce to 36 crash states. Two UB-only classes were silenced in a private build so the fuzzer could continue; the public ignorelist has one benign idiom in two files (`scripts/ubsan.ignorelist`).
- **OSS-Fuzz.** The library compiles with `-fno-rtti`, which clang refuses to combine with UBSan's `vptr` check, so the undefined-behaviour build needs `-fno-sanitize=vptr`. With leak detection on, 14 of 18 targets stop at the empty input, so the project options turn it off (`detect_leaks = 0`) until the leak is fixed. My first replay script failed on all 18 targets because `run_fuzzer` needs `RUN_FUZZER_MODE`.
- **Slow inputs under the sanitizers.** The sanitizers make the emulation much slower than native, so 5 of the 360 long-play files time out at 120 s there; they finish natively.

## 3. Tech Stack, APIs, and Other Resources

- **Languages:** C++17 (harnesses), Python 3.11 or later (tools), Bash (build and run scripts).
- **Fuzzing and analysis:** clang and LLVM 23.1.7 on my machine (libFuzzer, AddressSanitizer, UndefinedBehaviorSanitizer, `llvm-cov`, `llvm-profdata`, `llvm-symbolizer`); clang 19 in the repository's Dockerfile; the clang of the OSS-Fuzz base image in the OSS-Fuzz build. CMake, Ninja.
- **Python packages** (`requirements.txt`): matplotlib, pandas, numpy, pytest, PyYAML.
- **Containers:** Docker; `gcr.io/oss-fuzz-base/base-builder:ubuntu-24-04` and `base-runner:ubuntu-24-04` for the OSS-Fuzz check, `debian` for the repository's own smoke build.
- **Target library:** [game-music-emu](https://github.com/libgme/game-music-emu), LGPL-2.1, commit `579fc3b` (tags 0.6.5 and 0.6.6 for the ablation and the novelty check). zlib 1.3.1 (zlib license), built from source with the sanitizer flags.
- **Data:** no external dataset. The 31 seed files are generated by `scripts/gen_seeds.py`; I also use the sample files of the library's own repository (`test.nsf`, `test.vgz`, `test.m3u`) under its licence.
- **Network use:** the GitHub API through the `gh` command, read-only, to list upstream issues, advisories and commits for the novelty check and the bisect. Nothing is written to GitHub.
- **No machine-learning model, no external API and no GPU anywhere.** Every classification is a rule written in `scripts/triage.py` and tested on synthetic sanitizer text.
- **References:** the libFuzzer, SanitizerCoverage and source-based code coverage documents of LLVM, the OSS-Fuzz documentation (project layout and `compile`), and the ClusterFuzz notion of a crash state, which I re-implemented from its documentation (type, read or write, first three frames).

## 4. Getting Started: Setup and Running Instructions

**Prerequisites.** Linux on x86-64; clang and clang++ with libFuzzer, ASan and UBSan (19 or later), `llvm-cov`, `llvm-profdata`, `llvm-symbolizer`; CMake, Ninja, git, curl, `taskset`; Python 3.11 or later; the GitHub CLI `gh` (logged in, read-only use) for the novelty check; Docker for the container steps. About 15 GB of disk for `data/` and 12 GB of RAM.

```bash
git clone https://github.com/dangnguyenducanh/oss-fuzzing.git && cd oss-fuzzing
python3 -m venv .venv && . .venv/bin/activate && pip install -r requirements.txt
# scripts/env.sh takes the toolchain from $E/bin; point E at the prefix that holds clang and llvm-cov, for example /usr
export E=/usr CC=clang CXX=clang++ PY=python3
```

The scripts pin work to cores 8 to 12, the five cores I had. On another machine change `CORE_LIST` and `CORE_RANGE` in `scripts/env.sh` and the `CORES` lists in `scripts/run_queue.py` and `scripts/triage.py`.

**Build and test.**

```bash
bash scripts/fetch.sh                       # clones the pinned commit and tags, downloads zlib and checks its sha256
bash scripts/build.sh fuzz                  # also: cov, plain, asan; build.sh upstream-cov builds the upstream tests and demos
python -m pytest tests -q                   # 82 tests
bash scripts/check_public.sh                # must say "clean" before any commit
```

**Reproduce each result.**

| Result | Command | File |
|---|---|---|
| seeds and dictionaries | `python scripts/gen_seeds.py seeds` | `seeds/` |
| baseline coverage `Y_ctest`, `Y_all` | `python scripts/coverage.py baseline` | `results/coverage_stages.csv` |
| seeds only `S0` | `python scripts/coverage.py stage S0 seeds` | `results/coverage_stages.csv` |
| ablation on 0.6.5 | `python scripts/gen_jobs.py ablation && python scripts/run_queue.py scripts/jobs/ablation.yaml`, then `python scripts/ablation.py coverage`, `python scripts/ablation.py rediscovery`, `python scripts/analyze.py ablation`, `python scripts/plot.py` | `results/ablation_summary.csv`, `results/known_bugs.csv`, `results/fig_coverage_vs_cpu.png` |
| round 1, `C1` | `python scripts/gen_jobs.py r1 && python scripts/run_queue.py scripts/jobs/r1.yaml`, then `python scripts/coverage.py stage C1 data/corpora/r1/1 --rev head --cpu-h 6.6` | `results/r1_harness.csv`, `results/coverage_stages.csv` |
| gap analysis | `python scripts/gaps.py C1`, `python scripts/gaps.py compare C1 C2` | `results/gaps_*.csv` |
| round 2, `C2` | `python scripts/gen_jobs.py r2 && python scripts/run_queue.py scripts/jobs/r2.yaml`, then `python scripts/merge_corpora.py union c2 DIR...` and `python scripts/coverage.py stage C2 data/union/c2 --rev head --cpu-h 21.07` | `results/r2_harness.csv`, `results/coverage_stages.csv` |
| triage of a run | `python scripts/triage.py scan r2 r2-`, then `known r2`, `slow r2`, `minimize r2` | `results/triage_r2.csv` |
| novelty check | `python scripts/novelty.py fetch`, `python scripts/novelty.py search TERM...` | read-only, texts stay in `private/` |
| findings table | `python scripts/findings.py summary` | `results/findings_summary.csv` |
| leak pass, long play | `python scripts/leakpass.py data/union/c2`, `python scripts/longplay.py data/union/c2 --per-harness 30 --seconds 30` | `results/leakpass.csv`, `results/longplay.csv` |
| CPU ledger | `python scripts/analyze.py cpu` | `results/cpu_ledger.csv`, `results/cpu_summary.csv` |
| README tables | `python scripts/readme_tables.py --write` | this file |
| OSS-Fuzz project | `python scripts/ossfuzz_sync.py && bash scripts/ossfuzz_check.sh`, then `bash scripts/ossfuzz_check.sh --clean` removes the images | `results/ossfuzz_check.csv`, `results/ossfuzz_summary.csv` |
| Docker smoke build | `docker build -t oss-fuzzing-env .` then `docker run --rm --cpuset-cpus 8-12 --memory 4g oss-fuzzing-env` | prints "smoke ok" (the 30 s of `fuzz_nsf` may also end with a saved crash input; the library has known crashes, and the script says so) |

A reader who runs these will not get my exact numbers. Rounds 1 and 2 ran on "fuzz-forward" builds: libgme plus private diagnostic patches for the bugs I had already found, so that the fuzzer could get past them (and a private UBSan ignorelist for two UB-only classes). Those patches and the crash inputs are not published, so a rerun on the plain pinned commit will stop at those bugs more often and end with different corpora. Everything the tools do with them (every crash was replayed on the unpatched pinned commit and on 0.6.6) is in the scripts.

To run one harness by hand: `data/build/head/fuzz/bin/fuzz_nsf -max_len=65536 -dict=dict/nsf.dict corpus_dir seeds/nsf`.

## 5. How to Contribute and Report Issues

Issues and pull requests are welcome on GitHub: a harness that reaches code mine do not, a better seed generator, a fix to a tool. Before a pull request, run `python -m pytest tests -q`, `bash scripts/check_public.sh`, `python scripts/ossfuzz_sync.py --check` (the OSS-Fuzz directory is a generated copy; run `python scripts/ossfuzz_sync.py` after you change `fuzz/`, `seeds/` or `dict/`) and `python scripts/readme_tables.py --check` (README tables are generated from `results/`). Comments in code should say why, and a number in the README should come from a file in `results/`.

Do not put crash inputs, sanitizer traces or unfixed bug details in a public issue or pull request. For a vulnerability in game-music-emu itself, follow the `SECURITY.md` of that project. For a vulnerability in this repository's tools, use GitHub's private security advisory for this repository.

## 6. Conclusion and License

**What it shows.** Per-format harnesses, generated seeds and API-level harnesses took the same library from 19.42 % to 91.63 % core line coverage in 30.14 CPU-hours of fuzzing, with a measured reason for each design choice. Three new memory-safety root causes have regression tests and draft reports, and the work to tell new from known (108 issues, 26 advisories, 19 fix commits as ground truth) is part of the result.

**Limits.**
- The novelty verdict is my reading of the issue and advisory texts, with no second reviewer; a maintainer may lower the count of 3.
- Two of the three counted bugs need a particular API use, not only a crafted file.
- Nothing has been reported. 0 fixed upstream, no CVE.
- Default YM2612 core and default build options; each harness plays well under a second of audio and a 30-second play covered only 30 files per format, so bugs that need seconds of emulated time are mostly out of reach.
- Two repetitions per ablation arm, one build (0.6.5), one machine at a load of 26 to 84 from other users; no significance test.
- My reachability claims for the uncovered code (`Multi_Buffer.cpp`, the CPU emulators' macro and interrupt lines) rest on reading the source and `grep`, not on proof.
- I did not check why 4 of the 18 harnesses do not report the empty-input leak, and the leak is not in the count.
- Rounds 1 and 2 used private patches, so the corpora cannot be rebuilt exactly from this repository.

**Next steps.** Send the drafted reports through the project's `SECURITY.md`, rerun the novelty check first, move any bug that was fixed in the meantime to "fixed upstream" in `results/findings_summary.csv`, fill in `primary_contact` in `oss-fuzz/projects/game-music-emu/project.yaml`, and then consider submitting the OSS-Fuzz project. Fuzz the other YM2612 cores and longer play times.

**License.** MIT, see [LICENSE](LICENSE). The target library and the sample files taken from its repository are under their own licence (LGPL-2.1), and zlib keeps the zlib license.
