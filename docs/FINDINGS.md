# Findings

Public part only: classes and counts. Crash inputs, stack traces, file and line locations, root-cause notes, the diagnostic
patches and the draft reports are kept outside this repository until the maintainers have them (the project's `SECURITY.md`
asks for a private report first). Everything below is at the pinned commit `579fc3b` of game-music-emu, which was the tip
of the upstream default branch when I checked on 2026-12-11.

## The claim, in the words the evidence supports

I prepared **3 disclosure reports for new memory-safety bugs** (1 null or wild pointer dereference, 2 out-of-bounds reads),
each with a regression test that fails on the unpatched library and passes with a diagnostic patch. **0 are fixed upstream,
no identifier has been assigned, nothing has been sent.** The word "reported" would be wrong until a report is sent, so I do
not use it. The count can only go down: it rests on my reading of the project's public issues and advisories (see
"Novelty"), with no second reviewer.

## Table (`results/findings_summary.csv`, written by `python scripts/findings.py summary`)

| Class | Count | Status |
|---|---|---|
| null or wild pointer dereference | 1 | report drafted, not yet sent |
| out-of-bounds read | 2 | report drafted, not yet sent |
| out-of-bounds read | 2 | already public (reproduced, not counted) |
| slow input or hang | 2 | not counted |
| undefined behaviour only | 5 | not counted |
| unbounded allocation | 2 | not counted |
| leak | 1 | not counted |

The table is generated from a private register with one row per root cause (15 rows). The script writes the class, the
count and the status and nothing else; a row that has no passing regression test or no draft report is listed as
"incomplete" instead of being counted (`tests/test_findings.py`).

## What counts

- **A root cause, not a crash file and not a stack hash.** Thousands of artifacts collapse to a few root causes: round 2
  saved 878 artifacts in 13 jobs, which fall into 41 stage-1 groups and 19 crash states (`results/triage_r2.csv`).
- **Memory-safety classes only**: out-of-bounds read or write, use after free, null or wild dereference. Undefined
  behaviour with no memory effect (a shift, a signed overflow), slow inputs, hangs, unbounded allocations and leaks are
  real defects and are listed, but they are not in K.
- **New only**: after the novelty check below. Two out-of-bounds reads that the project has already published are
  reproduced and listed as such. Its advisory lists 0.6.6 as the patched version, and both still reproduce on the 0.6.6 tag
  and on the pinned commit. They are not mine to claim.
- **With a regression test and a draft report.** The regression run (7 of 7 cases ok on 2026-12-11) compares unpatched
  and patched builds of the fuzz, ASan-only and plain flavours. The case for the one read-only overflow fails on the fuzz
  and ASan builds and passes on the plain build, which has no way to notice an out-of-bounds heap read. Two of the three
  counted bugs need a particular use of the public API and a valid or crafted file; the calls are documented and the file is
  valid, and the drafts say so.

My own judgement of severity, as written in the drafts: low to medium (denial of service, or a read or write next to an
emulator-owned buffer). I did not look for an information leak or write an exploit, and no proof of concept beyond a
minimised crashing input exists.

## Novelty

On 2026-12-11 I fetched all 108 issues and 26 security advisories of the upstream repository again (read-only requests,
`scripts/novelty.py fetch`; upstream `master` was still `579fc3b`) and searched them for each root cause by function name,
file name and symptom (`scripts/novelty.py search`). The closest hits were read in full and set aside because the code path,
the trigger or the fixed commit differs. A maintainer who knows the history may judge differently.

## Known-bug rediscovery on 0.6.5 (`results/known_bugs.csv`, `results/ablation_summary.csv`)

The bugs fixed between the releases 0.6.5 and 0.6.6 are public ground truth for the question "which harness design finds real
bugs". I bisected 19 candidate fix commits and ran four arms for 1.25 CPU-hours per arm and repetition on 0.6.5:

| Arm | Harnesses | Seeds | Dictionaries | Fixed bugs rediscovered (repetition 1 / 2) |
|---|---|---|---|---|
| U | `fuzz_open_any` only | upstream test files | no | 2 / 3 |
| P | 11 format harnesses | none | no | 8 / 8 |
| PS | 11 format harnesses | generated | no | 10 / 10 |
| PSD | 11 format harnesses | generated | yes | 11 / 9 |

11 of the 19 candidates were rediscovered by at least one arm; 8 never were, and I did not check whether those are reachable
through the public API. The seeds I generated reproduce one fixed bug with no mutation at all.

## Not counted, and why

- **Two out-of-bounds reads already public:** see above.
- **Five undefined-behaviour-only reports:** shifts, overflows and the like, with no memory effect shown; one of them also
  stops a release build with SIGFPE. Two UB-only classes were silenced
  in a private build so that fork mode could get past them; they are reported separately and never silenced in the public
  build, apart from one benign idiom in the two Z80 cores (`scripts/ubsan.ignorelist`).
- **Two slow inputs or hangs:** inputs that run far beyond the time limit; none shows a memory error. Both have draft notes
  for the maintainers' information.
- **Two unbounded allocations:** inputs that make the library ask for an unbounded amount of memory; the 2 GB limit of the
  runs stops them.
- **One leak:** 14 of 18 harnesses report one leak stack (186,160 bytes in 26 allocations in total), because libFuzzer always
  tries the empty input first and the library leaks on it. I reproduced it with a three-line program that calls the public API. The leak pass
  over the final corpora (56,909 files, 18 harnesses) is `results/leakpass.csv`. I did not find out why 4 of the 18
  harnesses do not report it.
- **Slow inputs under the sanitizers:** a 30-second play of 360 corpus files (12 format corpora, 30 files each) finished 355
  files cleanly; 5 hit the 120-second limit under ASan and all 5 finish on the plain build (up to 44.5 s of wall time for
  30 s of audio at a host load of 34). They are slow, not hung (`results/longplay.csv`).

## Disclosure

The repository sends nothing to anyone. The drafts follow the project's `SECURITY.md` (affected versions, reproducer, trace,
root cause, impact, a suggested timeline). Before any of them is sent, the novelty check should be re-run
(`python scripts/novelty.py fetch`): a bug fixed upstream in the meantime moves from "drafted" to "fixed upstream" in the table.

## Limits

Default YM2612 core and default build options; three short play calls per input in the harnesses plus a 30-second play of a
sample of the corpora, so bugs that need seconds of emulated audio are mostly out of reach; two repetitions per ablation arm;
one host at a load of 26 to 84 from other users; the novelty verdict is a reading of texts, not a proof.
