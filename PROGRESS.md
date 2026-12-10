# PROGRESS

## Status
- 2026-12-10, spec step: SPEC.md, .gitignore, LICENSE, requirements.txt, versions.env written.
- 2026-12-10, **step 1 done** (foundation, builds, round-1 harnesses, seeds, dictionaries, runner, baseline coverage, Docker smoke).
  Step 2 (ablation and round-1 campaign) is next. Nothing is running; the ledger total is 1.03 CPU-h of the 38 CPU-h cap
  (0.40 of it is the spec probe).

## Step 1: what was built and the commands that produced the numbers
Run everything with `. scripts/env.sh` semantics (conda env `swecy`, `PYTHONNOUSERSITE=1`, cores 8-12 only).

| Item | Where | Command |
|---|---|---|
| pinned sources | `scripts/fetch.sh` | `bash scripts/fetch.sh` (gme at the pin, worktrees for 0.6.5 and 0.6.6, zlib 1.3.1 with sha256 check) |
| builds | `scripts/build.sh` | `bash scripts/build.sh fuzz` (also `cov`, `plain`, `upstream-cov`, `fuzz-nocmp`; `--rev 0.6.5`, `--patches DIR`) |
| 13 harnesses | `fuzz/` | built by `build.sh` (12 format harnesses from `fuzz_format.cc` + `fuzz_open_any`) |
| seeds, dictionaries | `scripts/gen_seeds.py`, `dict/` | `python scripts/gen_seeds.py seeds` (31 files, 175,892 bytes) |
| runner, CPU ledger | `scripts/run_queue.py` | `python scripts/run_queue.py scripts/jobs/speed.yaml` |
| coverage | `scripts/coverage.py` | `python scripts/coverage.py baseline`; `python scripts/coverage.py stage S0 seeds` |
| tables | `scripts/analyze.py` | `analyze.py cpu`, `analyze.py speed`, `analyze.py lever` |
| leak guard | `scripts/check_public.sh` | run before every commit |
| Docker | `Dockerfile`, `scripts/docker_smoke.sh` | `docker build --build-arg BASE=debian:latest` (legacy builder, for `--cpuset-cpus`), then `docker run --cpuset-cpus 8-12 --memory 4g` |
| tests | `tests/` | `PYTHONNOUSERSITE=1 python -m pytest tests` (40 tests, all pass) |

### Measured numbers (all in `results/`)
- **Library build:** 2.3-5.3 s on cores 8-12 at host load 36-55 (`logs/build_times.csv`; limit 60 s). `HAVE_ZLIB_H` is in the compile flags of
  `Data_Reader.cpp` (build.sh fails otherwise).
- **Baseline "before" (no fuzzing)**, `results/coverage_stages.csv`, core = `gme/` without `gme/ext/`, 19,713 lines in 106 files, whole-archive denominator:
  `Y_ctest` (what `ctest` runs) **10.16 %** lines (2,002), 19.32 % functions, 6.70 % regions; `Y_all` (ctest + `demo_mem` on `test.vgz` + `demo_multi` on `test.nsf`)
  **19.39 %** lines (3,823), 30.55 % functions, 11.76 % regions. Core+ext line %: 9.68 and 18.48. Running the command twice gave identical files.
- **Seeds alone** (`S0`, the 31 seed files replayed through the 12 format harnesses, no fuzzing): **47.44 %** lines (9,352), 69.99 % functions, 30.15 % regions.
  Because the seeds already contain a CPU program for each emulator, they reach more than twice the baseline. Step 2 must compare fuzzing
  against `S0` too, not only against `Y_all`.
- **Harness speed**, `results/harness_speed.csv` (60 s, one pinned core each, load average 37-57 at start, so wall-clock is inflated; use exec per CPU-second):

| harness | execs/CPU-s | harness | execs/CPU-s |
|---|---|---|---|
| fuzz_ay | 1322 | fuzz_sap | 142 |
| fuzz_sp2 | 1309 | fuzz_nsf | 74 |
| fuzz_spc | 1016 | fuzz_gym | 39 |
| fuzz_nsfe | 385 | fuzz_open_any | 23 |
| fuzz_kss | 383 | fuzz_vgm (after clamp) | 19 |
| fuzz_gbs | 302 | fuzz_vgz | 14 |
| fuzz_hes | 194 | | |

  The spec goal was at least 20 per core for playback harnesses. Met by 11 of 13; `fuzz_vgm` is at 19.0 (3.7 before the clamp below) and `fuzz_vgz` at 13.8.
  Valid-seed replay costs 0-2 ms for most formats, 56 ms for GYM (FM) and 118 ms for the upstream VGZ (`harness_speed.csv`, `seed_replay_median_ms`).
- **Throughput experiment, `fuzz` vs `fuzz-nocmp`** (library without libFuzzer's compare tracing; `results/lever_nocmp.csv`, 60 s, one rep, load 45): exec per CPU-second
  1.8x to 4.7x higher without it (ay 1280 to 2292, gym 41 to 134, nsf 55 to 258, spc 998 to 2891, vgm 3.7 to 11.4), but fewer edges after 60 s in 4 of 5 (gym 663 to 574, nsf 1256 to 1194,
  spc 801 to 703, vgm 844 to 771; ay equal at 910 vs 909). I kept the standard build (with compare tracing). One rep, 60 s: no claim beyond "faster per exec, less coverage per minute here".
- **Docker:** image built from the local `debian:latest` (trixie, clang 19) with `--cpuset-cpus 8-12 --memory 4g`; in the container: fetch, build of the fuzz flavour (5.3 s) and 30 s of
  `fuzz_nsf` with no finding. Image removed afterwards (`docker images | grep oss-fuzzing` is empty).

### What the 60 s runs on seeds showed (counts and classes only; details are in `private/`)
Four report classes, none caused by harness misuse (the harnesses only make documented calls on an emulator that loaded successfully; each stack is inside libgme):
1. an out-of-bounds read in one format harness (one candidate, novelty not yet checked): dozens of artifacts per 60 s run (ASan);
2. an uninitialised-value UB report plus 2 out-of-memory artifacts in one format harness;
3. a shift-exponent UB report in a sound-chip emulator shared by three harnesses: 22 artifacts in the fastest run;
4. a benign pointer-before-array idiom in the two Z80 cores (AY and KSS), reported by UBSan on every seed run until silenced (decision 21).
Classes 1 to 3 flood fork mode and must be handled before the round-1 campaign (see handoff).

## Handoff to step 2
- The ledger and runner are ready: `scripts/jobs/speed.yaml` shows the job format; `harnesses.yaml` has `max_len`, dict and seeds per harness. `run_queue.py` refuses jobs above the cap.
- Before the long runs, make the fork-mode runs usable: create `private/ubsan.ignorelist` (picked up automatically by `build.sh fuzz`) for UB-only classes and private patches
  (`build.sh fuzz --patches private/patches`) for the out-of-bounds read, as SPEC 5.7 step 10 describes. Re-verify every finding on the unpatched build. `private/FINDINGS.md` lists what step 1 saw.
- The runner keeps every artifact. With classes 1-3 active that is more than 100 files per minute per harness: dedupe with `triage.py` before deleting.
- `fuzz_vgz` is slow (13.8 per CPU-s) and `fuzz_vgm` borderline (19.0). Decide in the ablation whether `fuzz_vgz` earns its CPU.
- `fuzz_open_any` seeds are the two upstream files (arm U); `harnesses.yaml` already says so.
- Timing caveat for all later numbers: the host runs at load 35-57 on 24 cores and another user's process shares cores 8 and 12 at times (cpu/wall 0.4-0.9 in the ledger).

## Problems and dead ends (also for the README "What didn't work")
- First speed run: `fuzz_open_any` did not start because libFuzzer wants seed directories, not files (runner now stages single files in a temp dir). KSS filled the run with a UBSan report on a benign idiom (fixed by the ignorelist).
  Both runs are kept in `results/harness_speed_all_runs.csv`.
- The YM2413 VGM seed does not load: the default CMake build compiles a stub for that chip, so no VGM with an FM chip of that family can be loaded in the shipped configuration (not a bug, a limit).
- zlib 1.3.1 always builds a shared library too, and CMake's FindZLIB would prefer it; build.sh deletes `libz.so*` after install so the static library is linked.
- `(user+sys)/wall` was 0.4-0.9 in most runs, outside the 0.8-1.05 sanity range of the spec, because other load shares the core; the ledger still counts CPU actually consumed. The check now distinguishes "core shared" (below 0.8) from "accounting suspect" (above 1.05).

## Decisions
1. **Target: game-music-emu (libgme) at 579fc3b.** Highest score in the rubric (SPEC section 2): not in OSS-Fuzz (checked against the
   1416-entry `projects/` list), no fuzzing in the repo, has SECURITY.md, active (release 0.6.6 on 2026-11-28), 12 file types plus
   emulated CPUs, builds in 4 s. Caveats recorded in SPEC 2.3 (freshly hardened head, many public issues, anti-AI contribution policy).
2. **Pin and benchmark.** Fuzz 579fc3b; ablation and rediscovery on tag 0.6.5, because the 0.6.5 to 0.6.6 fix commits are public ground truth
   for "which bugs does this harness design find".
3. **Cores 8-12 means cores 8,9,10,11,12 (5 cores).** `taskset -c 8-12`, one job per core. Conservative reading of the range.
4. **CPU-hour accounting** = user+sys from `time` per pinned job, ledger in `logs/cpu_ledger.csv`; hard cap 38, brief limit 40. The 0.4 CPU-h
   used by the feasibility probe while writing the spec counts against the budget.
5. **zlib built from source (1.3.1, sha256 verified) with sanitizers**, because the conda clang cannot see `/usr/include/zlib.h` and
   the library would silently drop VGZ support. Build fails if `HAVE_ZLIB_H` is missing.
6. **Default YM2612 core (Nuked) and default options** for all 12 file types; MAME/GENS cores are not covered (limit).
7. **Per-format harnesses with magic fix-up**, plus the generic `gme_open_data` harness as the measured baseline arm (U). Reason: the loader
   dispatches on a 4-byte magic; probe coverage showed four loaders at 0% with the generic harness.
8. **Seeds generated by my own script**, no third-party music files (licences; no manual labelling). Upstream `test.nsf/.vgz/.m3u` added.
9. **UBSan with halt_on_error.** UB-only classes (shift, signed overflow) are reported separately and do not count as memory-safety bugs;
   known ones are silenced in a private fuzz-forward build so harnesses can go deeper.
10. **Counting rule for K:** root causes (not stack hashes, not crashes), memory-safety classes only, verdict `new` after the novelty
    check, with a regression test and a draft report. Public/already-fixed ones are "reproduced known", reported separately.
11. **Patch policy:** diagnostic patches live only in `private/patches`, are never offered upstream (the project forbids AI-written
    code in contributions); reports describe the fix in prose. The owner decides whether to write a fix by hand.
12. **Baseline "before" = every upstream program on every shipped input** (`Y_all`: ctest + demo_mem + demo_multi), with `Y_ctest` stored too;
    same llvm-cov script as the "after" stages. Headline is the larger (harder) baseline.
13. **Public/private split:** unfixed-bug facts (stack, file, line, format name) only in `private/`; public files have class and count.
    Fixed 0.6.5 to 0.6.6 bugs may be named.
14. **Docker:** repo `Dockerfile` is Debian trixie + apt clang 19 (local official `debian:latest`), used as a smoke build and run;
    OSS-Fuzz files use `gcr.io/oss-fuzz-base/base-builder:ubuntu-24-04` (0.76 GB compressed; reachable) and are built, not submitted.
15. **`primary_contact` in OSS-Fuzz `project.yaml` stays a placeholder** for the owner to fill (an e-mail address is not mine to invent).
16. **No automatic fallback target.** Runner-up is libmspack; K = 0 is an acceptable, honestly worded outcome (SPEC section 8).
17. **Documentation reachability caveat:** unauthenticated GitHub API is rate-limited to 0 from this host; read-only calls go through
    the authenticated `gh` CLI. Nothing is written to GitHub.
18. **`fuzz_vgz` uses `-max_len` 40000, not 16384:** the upstream `test.vgz` seed is 32,857 bytes and must fit.
19. **No YM2413 seed:** the shipped configuration stubs that chip, so such a file cannot load (see Problems).
20. **Tag fix-up follows the loader exactly:** GBS rewrites 3 bytes (byte 3 is the version field), SP2 rewrites 6 (`KSPC`, 0x1A, major 1), KSS keeps the `KSCC`/`KSSX` arm the mutator picked,
    GYM rewrites `GYMX` only when the first byte is above 3 (a first byte of 0 to 3 selects the header-less stream the loader also accepts). The spec listed fixed 4-byte tags; this keeps more loader paths reachable.
21. **Public UBSan ignorelist for two files only** (`scripts/ubsan.ignorelist`, array-bounds family, `Ay_Cpu.cpp` and `Kss_Cpu.cpp`): the Z80 register macro `(r8_ - offset)[n]` forms a pointer before the array, every `OUT (C),r` trips it,
    the address is always inside the array. Nothing else is silenced publicly. UB-only classes that name an unfixed location go in `private/ubsan.ignorelist` (picked up by `build.sh`, never committed).
22. **A `gme_play(2048)` call is 1024 stereo frames, 23 ms at 44.1 kHz,** not 46 ms as the spec says. Three calls per track are about 70 ms of audio.
23. **`fuzz_vgm` clamps the YM2612 clock to 16 MHz** (documented in `docs/HARNESSES.md`, `FUZZ_NO_CLAMP=1` disables it): 3.7 to 19.0 execs per CPU-second. Accepted loss: inputs that depend on an extreme FM clock.
24. **Keep the standard libFuzzer build (with compare tracing)** after the `fuzz-nocmp` experiment: more execs, but fewer edges per minute. To be re-checked in the step 2 ablation only if CPU-hours are left.
25. **Throughput is reported per CPU-second,** with the load average next to it, because wall-clock is inflated by other load on the cores.
26. **Builds and hand-run checks are in the ledger too** (arm `build` and `manual`, marked ESTIMATE where only an estimate exists), so the cap is conservative. The CV figure X will be the sum over fuzzing jobs; the total including builds is shown beside it.
27. **Docker built with the legacy builder** (`DOCKER_BUILDKIT=0`): BuildKit ignores `--cpuset-cpus`. The image holds only the toolchain; the smoke script fetches, builds and fuzzes at `docker run` time. The image is deleted after the check.
28. **Seed set keeps one HES file:** its variable part (bank layout) is covered by the dictionary; every other type has 2 to 4 seeds (31 files in total, 175,892 bytes, under the 300 KB limit).

## CPU ledger (hours, user+sys; `python scripts/analyze.py cpu` writes `results/cpu_ledger.csv`)
| Item | CPU-h |
|---|---|
| Spec probe (scratch, not committed; estimate) | 0.400 |
| 60 s speed run 1 (13 jobs; open_any failed to start) | 0.146 |
| 60 s speed run 2 (13 jobs) | 0.175 |
| fuzz vs fuzz-nocmp experiment, standard build (5 jobs) | 0.070 |
| fuzz vs fuzz-nocmp experiment, no-cmp build (5 jobs) | 0.064 |
| fuzz_vgm with the FM clock clamp | 0.014 |
| hand-run checks (smoke runs, slow-unit hunt, container smoke, coverage replays; some ESTIMATE) | 0.058 |
| builds (ESTIMATE, 12 x 30 CPU-s) | 0.100 |
| **Total after step 1** | **1.028** |

Cap 38 (brief limit 40). Step 1 own use (total minus the 0.4 probe): 0.63 CPU-h of the 1.0 planned.

## Step 2 (ablation and round 1): decisions made so far
29. **All flavours are built with `-DNDEBUG`.** The first ablation attempt (5 min, 5 jobs, 0.37 CPU-h, ledger rows `abl-*-discarded`) ran on builds with asserts on: libgme aborted
    (SIGABRT) at the first violated invariant and the memory error behind the assert was never reached, while several 0.6.6 fixes replaced exactly such asserts with real checks.
    CMake's own Release/RelWithDebInfo builds define `NDEBUG`, so that is what users run. The outputs were moved to `data/discarded_ablation_run0/` and the arms were re-run from zero.
30. **CPU-time budgets, not wall time.** `run_queue.py` stops a job with SIGINT when the process group has used `cpu_s` CPU-seconds (read from `/proc`), so every arm gets the same
    CPU although other users share cores 8-12 (`budget_s` stays as a wall-clock safety limit). It also writes `logs/jobs/<job>.cpu` (wall, cpu every 10 s) so corpus snapshots can be taken at 25/50/75/100 % of the CPU budget.
31. **0.6.5 has no SP2 loader**, so the per-format ablation arms have 11 harnesses on 0.6.5 (`build.sh` skips a harness whose `gme_<fmt>_type` the revision lacks). Each arm and repetition still gets 4,500 CPU-s (U: one job; P/PS/PSD: 11 jobs of 409 s).
32. **Same private UBSan ignorelist on the 0.6.5 and HEAD builds** (two UB-only classes, described in private/FINDINGS.md): a UB-only class that is not a memory-safety bug must not stop fork mode in one arm and not in another.
    Nothing else is silenced, so the AY and VGM bounds bugs fixed in 0.6.6 stay visible to all arms (they are the ground truth of experiment E2).
33. **Fuzz-forward build for round 1:** HEAD fuzzing uses `data/build/head-patched` (private diagnostic patch for the out-of-bounds read, never public, never offered upstream). Every crash found there is re-verified on the unpatched `head` build and on 0.6.6 by `triage.py known`.
