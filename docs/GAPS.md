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
