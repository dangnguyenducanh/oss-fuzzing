#!/usr/bin/env python3
"""Fill oss-fuzz/projects/game-music-emu/ with everything its Docker build needs, or check that it is up to date.

  python scripts/ossfuzz_sync.py          copy harnesses, seeds, dictionaries, helper scripts and write targets.csv
  python scripts/ossfuzz_sync.py --check  exit 1 if any copy differs from its source (used by tests/test_ossfuzz.py)

Why copies: OSS-Fuzz builds an image with the project directory as the only Docker build context, so the harnesses, seeds and
dictionaries have to sit inside it. The repo root stays the single source; the copy is generated and checked, never edited by hand.

targets.csv (read by the project's build.sh, one line per fuzz target):
  target;source file;extra compiler flags;max_len;dictionary or -;seed paths separated by ':' (directories or files)
The per-format harnesses are one source file compiled with -DFMT=<TYPE>, like scripts/build.sh does.
"""
import filecmp
import os
import shutil
import sys

import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEST = os.path.join(ROOT, "oss-fuzz", "projects", "game-music-emu")
# Not fuzz targets: standalone drivers for the plain build, the long-play and the seed validator.
NOT_TARGETS = {"replay_main.cc", "longplay.cc", "seed_check.cc"}
FORMATS = "ay gbs gym hes kss nsf nsfe sap sp2 spc vgm vgz".split()


def targets():
    h = yaml.safe_load(open(os.path.join(ROOT, "scripts", "jobs", "harnesses.yaml")))
    rows = []
    for name in sorted(h):
        fmt = name[len("fuzz_"):]
        src, defs = ("fuzz_format.cc", f"-DFMT={fmt.upper()}") if fmt in FORMATS else (name + ".cc", "")
        rows.append((name, src, defs, str(h[name]["max_len"]), h[name]["dict"] or "-", ":".join(h[name]["seeds"])))
    return rows


def wanted_files():
    """(source path, destination path relative to DEST) for every copied file."""
    out = []
    for f in sorted(os.listdir(os.path.join(ROOT, "fuzz"))):
        if (f.endswith(".cc") and f not in NOT_TARGETS) or f in ("common.h", "fmt_table.h"):
            out.append((os.path.join("fuzz", f), os.path.join("fuzz", f)))
    for top in ("seeds", "dict"):
        for d, _, fs in sorted(os.walk(os.path.join(ROOT, top))):
            for f in sorted(fs):
                rel = os.path.relpath(os.path.join(d, f), ROOT)
                out.append((rel, rel))
    out += [("scripts/gen_seed_embed.py", "gen_seed_embed.py"), ("scripts/ubsan.ignorelist", "ubsan.ignorelist")]
    return out


def targets_text():
    return "".join(";".join(r) + "\n" for r in targets())


def main(check):
    bad = []
    for src, dst in wanted_files():
        s, d = os.path.join(ROOT, src), os.path.join(DEST, dst)
        if check:
            if not os.path.exists(d) or not filecmp.cmp(s, d, shallow=False):
                bad.append(dst)
        else:
            os.makedirs(os.path.dirname(d), exist_ok=True)
            shutil.copyfile(s, d)
    t = os.path.join(DEST, "targets.csv")
    if check:
        if not os.path.exists(t) or open(t).read() != targets_text():
            bad.append("targets.csv")
        # a file in the copy that no source has (a deleted seed) is stale too
        have = {dst for _, dst in wanted_files()}
        for top in ("fuzz", "seeds", "dict"):
            for d, _, fs in os.walk(os.path.join(DEST, top)):
                for f in fs:
                    rel = os.path.relpath(os.path.join(d, f), DEST)
                    if rel not in have:
                        bad.append(rel + " (stale)")
        print("stale or missing:", bad) if bad else print("oss-fuzz project copy is up to date")
        return 1 if bad else 0
    open(t, "w").write(targets_text())
    print(f"copied {len(wanted_files())} files, {len(targets())} targets")
    return 0


if __name__ == "__main__":
    sys.exit(main("--check" in sys.argv))
