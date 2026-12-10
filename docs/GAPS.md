# Reading of the ablation (and, later, the gap analysis)

This file has two parts. Part 1 is the reading of the 0.6.5 ablation (hypotheses H1 to H3 of the spec). Part 2, written after round 1,
holds the round-1 coverage and the decisions it implies. Every number below is in a CSV under `results/`; the command that wrote it is
named next to it. The host ran at load 26 to 74 on 24 cores (`results/cpu_ledger.csv`, column `load1`), so wall-clock figures are
not used anywhere; everything is per CPU-second (`user+sys` of the whole fork-mode process group).

## Part 1: the ablation on tag 0.6.5

Setup: four arms, 1.25 CPU-h per arm and repetition (arm U: one job of 4,500 CPU-s; arms P, PS, PSD: 11 jobs of 409 CPU-s, 0.6.5 has no
SP2 loader), two repetitions (`-seed=1,2`), the build with `-DNDEBUG`, a private UBSan ignorelist for two UB-only classes that is
identical in every arm. Coverage is llvm-cov line coverage of the library sources (core = `gme/*` without `gme/ext/`, 18,949 lines on
0.6.5), measured by replaying the corpus snapshots taken at 25/50/75/100 % of each job's CPU budget (`python scripts/ablation.py coverage`).
Rediscovery is the number of distinct 0.6.5-to-0.6.6 fix commits whose bug an arm's crashes reproduce (`python scripts/ablation.py rediscovery`;
19 candidate commits in `results/known_bug_candidates.csv`). Summary: `results/ablation_summary.csv` (`python scripts/analyze.py ablation`),
per harness: `results/ablation_by_harness.csv`, figure: `results/fig_coverage_vs_cpu.png`.

| Arm | harnesses | core line % at 1.25 CPU-h (rep 1 / rep 2) | libFuzzer edges, sum over harnesses (rep 1 / rep 2) | known bugs found (of 19) (rep 1 / rep 2) |
|---|---|---|---|---|
| Upstream tests and demos, no fuzzing (`Y_all` on 0.6.5) | - | 19.96 | - | - |
| Generated seeds only, replayed once (`S0_11fmt`) | 11 | 46.61 | - | - |
| U: `fuzz_open_any`, the two upstream files as seeds | 1 | 21.38 / 21.70 | 1,275 / 1,325 | 2 / 3 |
| P: per-format harnesses, empty corpus | 11 | 47.93 / 48.76 | 7,093 / 7,817 | 8 / 8 |
| PS: P + generated seeds | 11 | 78.19 / 74.48 | 11,243 / 10,832 | 10 / 10 |
| PSD: PS + dictionaries | 11 | 78.55 / 74.28 | 11,298 / 10,779 | 11 / 9 |

**H1 (per-format dispatch beats the obvious harness): confirmed, by a wide margin.** At the same CPU, U reaches 21.4 to 21.7 %, which is
the level of the upstream tests and demos (19.96 %), while P without any seed reaches 47.9 to 48.8 %. U executed 54 to 62 thousand inputs
in 4,500 CPU-s (13 per CPU-second); the 11 P jobs executed 18 to 21 million, because a mutated input that fails the 4-byte magic check
costs almost nothing in a per-format harness after the tag fix-up has already put the right magic in place. The generic harness spends its
budget on inputs that are not any format. U found 2 or 3 of the known bugs, P found 8. The reason is mechanical, not subtle: the loader
dispatches on the first four bytes and the mutator rarely produces one of the 12 valid tags.

**H2 (seeds matter more than dictionaries): confirmed for seeds, and dictionaries made no measurable difference.** Adding the 31 generated
seeds to P adds 30.3 points (repetition 1) and 25.7 points (repetition 2) of line coverage and 3 to 4 thousand edges. Adding the dictionaries
to PS changes line coverage by +0.36 and -0.20 points, edges by +55 and -53, and known bugs by +1 and -1: smaller than the gap between the two
repetitions of the same arm (3.7 points for PS). With two repetitions I claim no effect of the dictionaries in either direction. I kept them in
round 1 because they cost no executions; the honest summary is "not shown to help at 1.25 CPU-h". The seeds help most where the format
is a program for an emulated CPU: a valid program has to exist before mutation can reach interesting opcodes (see `results/marginal_harness.csv`:
the SPC, GBS, KSS, SAP, HES and AY harnesses each reach 500 to 1,800 core lines that no other harness reaches; those are the CPU emulators, and the
largest edge gains from seeds in `results/ablation_by_harness.csv` are NSFE (456 to 1,437 in one repetition), VGZ (632 to 1,289), AY (376 to 925) and SPC (466 to 829)).
One more thing the P arm shows: the seeds replayed once (S0, no fuzzing) already reach 46.6 %, and P needs about half of its budget (0.6 CPU-h) to get there
from an empty corpus (44 % at 25 % of the budget, 46 to 47 % at 50 %, 48 to 49 % at 100 %).

**H3 (UB reports and crash floods stall fork mode): confirmed, and the first ablation attempt was wasted on it.** With asserts compiled in, the
runs spent most of their time in `SIGABRT` restarts (PROGRESS decision 29), so all arms were repeated from zero with `-DNDEBUG`. Even with the
two UB-only classes silenced, the arms saved 71 to 123 artifacts (U) and 5,600 to 8,200 artifacts (P, PS, PSD) per arm and repetition, i.e. about one
crashing input per 0.5 to 0.8 CPU-second in the per-format arms. Triage had to reduce 42,795 artifacts to 36 crash states (`results/triage_abl.csv`,
class and arm counts only). Without the dedupe the output would be unreadable. Fork mode keeps fuzzing after a finding, but each finding costs a process restart, and the same bug is saved again every time it is rediscovered.

**Rediscovery (E2).** Of the 19 candidate commits in `git log 0.6.5..0.6.6` that touch a memory-safety check, 11 were rediscovered by at least one arm
(`results/known_bugs.csv`), and all 11 are in the candidate list. The other 8 were not reached by any arm in 1.25 CPU-h per arm and repetition. I did not check whether they
are reachable through the public API at all. Several are found in the first 10 seconds of a job (the timeline has 10 s resolution) and some by replaying an
unmodified seed file (marked `*` in `results/known_bugs.csv`): the seed files I generated reproduce one of the fixed bugs (the NSF voice-table fix, 55c0bbf) on 0.6.5 with no mutation at all, so that
one is a property of my seeds, not of the mutator; I did not look into which field of the seed does it. Recall is a fraction of candidates, not of all bugs.

**Noise between repetitions.** The two repetitions of PS differ by 3.7 points. Almost all of it is one harness: in repetition 2 the HES job stopped
growing at 388 edges while repetition 1 reached 825 (`results/ablation_by_harness.csv`); `results/marginal_harness.csv` shows 1,492 core lines unique to HES in
repetition 1 and 533 in repetition 2. I did not find out why: repetition 2 stopped at 388 edges in both PS and PSD (same `-seed=2`, with and without the dictionary) and repetition 1 reached 825 and 839.
So it follows the libFuzzer seed, not the arm. It is a reminder that two repetitions give a range, not a confidence interval.

**Does `fuzz_vgz` earn its CPU?** `fuzz_vgz` reaches the VGM parser behind a gzip layer and runs at 14 executions per CPU-second.
Leaving its corpus out of the PSD snapshots removes 21 core lines (repetition 1) and 14 lines (repetition 2) out of 18,949 (0.11 and 0.07 points); leaving
out `fuzz_vgm` removes 34 and 58 lines. The two overlap almost completely: what `fuzz_vgz` adds is the gzip wrapper and the paths where the compressed
stream is the interesting part. Decision: it stays in round 1 with a small budget (720 CPU-s, a third of the large harnesses) and
round 2 gives it nothing unless round 1 finds something in the gzip path. The same overlap holds for `fuzz_nsf` and `fuzz_nsfe` (37 and 55 unique lines for NSF, 373 and 370 for NSFE).
These numbers are lower bounds on a harness's value: a harness may reach a line through a path another harness never takes, and line coverage does not see that.

**Limits of this reading.** One build (0.6.5), two repetitions, a 1.25 CPU-h budget (about 7 CPU-minutes per format in P, PS and PSD), no significance test, coverage
measured by replaying snapshots on a build without sanitizers (0 to 2 corpus files per snapshot crashed that build and were left out: column
`excluded_inputs` of `results/ablation.csv`). Everything is tied to the default configuration (Nuked YM2612 core).

## Part 2: round 1 on the pinned head (579fc3b)

Setup: 14 jobs (`scripts/jobs/r1.yaml`, `python scripts/gen_jobs.py r1`), **6.60 CPU-h** in total (nine large harnesses 0.6 CPU-h each, NSFE, SP2 and `fuzz_open_any`
0.3, `fuzz_vgz` 0.2, `fuzz_m3u` 0.1), run on the fuzz-forward build (a private diagnostic patch for one out-of-bounds read, PROGRESS decision 33) with the same private
UBSan ignorelist as the ablation. Every job started from the corpora the PSD arm had built on 0.6.5 (both repetitions) plus its seeds, reduced with `-merge=1` on the head build
(`python scripts/merge_corpora.py r1`; for example 2,902 files in, 1,239 kept for AY; 4,245 in, 1,837 kept for GBS; SP2 and M3U had no ablation corpus and
started from their 2 and 3 seeds). So C1 includes what the 2.5 CPU-h PSD ablation learned; the CPU-hours column of Table 1 for C1 counts only the 6.60 CPU-h of round 1 and the
README must say so. Per-harness numbers: `results/r1_harness.csv` (`python scripts/analyze.py r1`). Load average at job start 43 to 84.

**Coverage, same llvm-cov method as the baseline** (`results/coverage_stages.csv`, head, core lines 19,579 in 106 files, whole-archive denominator):

| Stage | core line % | core function % | core region % | what it is |
|---|---|---|---|---|
| `Y_ctest` | 10.13 | 19.26 | 6.66 | what `ctest` runs |
| `Y_all` | 19.42 | 30.60 | 11.87 | ctest + `demo_mem` on `test.vgz` + `demo_multi` on `test.nsf` (the baseline "before") |
| `S0` | 49.62 | 72.55 | 32.08 | the 31 generated seeds replayed once through the 12 format harnesses and `fuzz_m3u`, no fuzzing |
| `C1` | **87.20** (17,073 lines) | 76.60 | 90.34 | corpora at the end of round 1 (0 files had to be left out of the replay) |

(These replace the head figures in the step 1 notes of `PROGRESS.md`, which were measured before `-DNDEBUG`.) By file group (`results/coverage_by_group.csv`, `python scripts/analyze.py groups`;
`gme/ext/emu2413.c` is counted under sound chips here, so this table is on core+ext, 20,553 lines):

| Group | lines | `Y_all` % | `S0` % | `C1` % |
|---|---|---|---|---|
| sound chips and DSPs | 6,065 | 26.35 | 69.33 | 86.31 |
| CPU emulators | 7,515 | 3.49 | 17.54 | 90.99 |
| format loaders | 3,824 | 13.60 | 74.22 | 92.00 |
| playlist (M3U) | 401 | 1.50 | 92.02 | 97.01 |
| data readers | 276 | 51.09 | 47.10 | 47.83 |
| core, buffers and public API | 2,472 | 51.58 | 58.29 | 64.72 |

The step is large because of the CPU emulators: the seeds contain a valid program for each emulated CPU, but only mutation walks through the instruction set (17.5 % to 91.0 %).
The number is a line count of a library that is mostly small emulators; it says nothing about how many bugs are left. I re-ran the stage computation twice (head and 0.6.5 baselines, S0, S0_11fmt, C1) and got
identical numbers, which also caught a mistake in my own script: the per-file CSV had been keyed by stage name only, so the 0.6.5 and head baselines overwrote each other; it now has a `rev` column.

**What round 1 did not reach (the input to step 3).** 2,506 core lines are still uncovered. The 15 files with the most missing lines (>= 40 each, `results/coverage_by_file.csv`, stage `C1`):
`ext/emu2413.c` 335 (65.6 %), `Effects_Buffer.cpp` 202 (53.0 %), `Multi_Buffer.cpp` 153 (4.4 %), `Data_Reader.cpp` 144 (47.5 %), `Ym2612_Nuked.cpp` 124 (90.0 %), `gme.cpp` 123 (60.8 %),
then the six CPU emulators (81 to 107 lines each, 89 to 92 %), `Music_Emu.cpp` 95, `Blip_Buffer.cpp` 90, `Vgm_Emu.cpp` 70. I have not read the code behind these numbers yet. The names suggest the stereo
effects buffers (`gme_set_stereo_depth`, equaliser and effects settings: never called by the round-1 harnesses), the file and memory readers (`fuzz_reader`), and public API functions no harness calls
(`fuzz_tracks`, `fuzz_control`); step 3 must confirm each by reading the uncovered functions before writing a harness.

**What the corpora look like.** Final libFuzzer edge counts per harness are in `results/r1_harness.csv`. Throughput on head (exec per CPU-second over the whole job) is within a factor of two of the 60 s step 1 measurement for ten harnesses (for example AY 2,199 against 1,322, SPC 1,069 against 1,016,
GBS 384 against 302) and lower for four: GYM 22 (39 in step 1), VGM 11.4 (19.0), VGZ 10.3 (13.8) and `fuzz_open_any` 18.5 (23). That is expected when the corpus is made of valid, deep inputs instead of the seeds. The spec goal of 20 per CPU-second is missed
by those same four (the FM-bound, gzip-bound and generic harnesses), as in step 1.

**Saturation.** Edge growth in the last quarter of each job (wall-clock fractions of the log, `logs/jobs/r1-*.log`) was under 1 % for 12 of 14 harnesses (for example SPC 894 to 896, GBS 1,193 to 1,193, SAP 839 to 840).
Only `fuzz_m3u` (742 to 986) and `fuzz_open_any` (3,317 to 3,706) were still growing at the end. So more CPU on the same harnesses and the same seeds will mostly add executions, not coverage.

**What round 1 found, by class only** (`results/triage_r1.csv`; stacks, harness names and files stay in `private/`): 21 stage-1 groups collapsed to 17 crash states: 1 out-of-bounds read (6 artifacts), 1 UB report with a memory effect
(1,684 artifacts: it filled most of one harness's run, so that job spent its time restarting after the report, 1,799 crash artifacts in 1,080 CPU-s), 3 UB-only reports (17 artifacts), 3 slow-input states,
1 out-of-memory state, 1 group that did not reproduce (24 artifacts, counted as flaky), and 7 groups of timeouts and out-of-memory artifacts that were counted but not replayed (184 artifacts; the cap is 3 replays per kind and job).
All 9 replayable states still crash both 0.6.6 and the unpatched head, none was fixed upstream in the 0.6.5 to 0.6.6 range, and none has been through the novelty check (step 3). Of the 9, 5 were minimized with `-minimize_crash`
and 3 kept their crash key; the others produce a different crash when shrunk, so the original stays the representative. The patched build produced **no** artifact for the harness whose bug the patch masks, in 4.75 million executions: that is the point
of the fuzz-forward build, and also the reason the unpatched head has to be used to re-verify every finding.

**Decisions for round 2 that follow from this part** (written here, executed in step 3): (1) the harness with the 1,684-artifact flood gets its reported state silenced or patched in the fuzz-forward build, otherwise round 2 repeats the
restart loop; (2) the budget goes first to the four API-level harnesses of step 3, because the largest uncovered blocks are API-level, not parser-level; (3) the saturated parser harnesses get small budgets in round 2 (a fresh seed or dictionary change is a better use than time), `fuzz_m3u` and `fuzz_open_any` get more because they were still growing; (4) `fuzz_vgz` gets nothing more.
