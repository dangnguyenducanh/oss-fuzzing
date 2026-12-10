"""The OSS-Fuzz project directory is a generated copy; these tests catch drift between it and the repository (a harness edited in
one place only), a wrong target list, and a Docker pin that no longer matches versions.env."""
import os
import re

import ossfuzz_sync as s

ROOT = s.ROOT
PROJ = s.DEST


def test_committed_copy_is_up_to_date():
    assert s.main(check=True) == 0


def test_check_notices_a_changed_a_missing_and_a_stale_file(tmp_path, monkeypatch):
    monkeypatch.setattr(s, "DEST", str(tmp_path))
    assert s.main(check=False) == 0 and s.main(check=True) == 0
    f = tmp_path / "fuzz" / "common.h"
    f.write_text(f.read_text() + "\n// edited\n")
    assert s.main(check=True) == 1                     # changed
    f.write_text(open(os.path.join(ROOT, "fuzz", "common.h")).read())
    assert s.main(check=True) == 0
    (tmp_path / "seeds" / "nsf" / "extra.bin").write_bytes(b"x")
    assert s.main(check=True) == 1                     # a seed deleted from the repository would stay behind in the copy
    os.remove(tmp_path / "seeds" / "nsf" / "extra.bin")
    os.remove(tmp_path / "dict" / "nsf.dict")
    assert s.main(check=True) == 1                     # missing


def test_targets_are_the_18_harnesses_and_every_input_exists():
    rows = [l.split(";") for l in open(os.path.join(PROJ, "targets.csv")).read().splitlines()]
    names = [r[0] for r in rows]
    assert len(names) == len(set(names)) == 18
    sources = {f[:-3] for f in os.listdir(os.path.join(ROOT, "fuzz")) if f.startswith("fuzz_") and f.endswith(".cc") and f != "fuzz_format.cc"}
    formats = {n for n in names if n not in sources}
    assert sources <= set(names) and len(formats) == 12      # 6 API/parser sources + 12 format harnesses from fuzz_format.cc
    for name, src, defs, max_len, dic, seeds in rows:
        assert os.path.exists(os.path.join(PROJ, "fuzz", src))
        assert int(max_len) > 0
        assert dic == "-" or os.path.exists(os.path.join(PROJ, dic))
        assert all(os.path.exists(os.path.join(PROJ, p)) for p in seeds.split(":"))
        assert (defs == "") == (src != "fuzz_format.cc") and (not defs or defs == "-DFMT=" + name[5:].upper())


def test_docker_pins_match_versions_env():
    env = dict(re.findall(r"^(\w+)=([\w.]+)", open(os.path.join(ROOT, "versions.env")).read(), re.M))
    dockerfile = open(os.path.join(PROJ, "Dockerfile")).read()
    assert env["GME_COMMIT"] in dockerfile
    assert "game-music-emu.git" in open(os.path.join(PROJ, "project.yaml")).read()
    # zlib: the tag v1.3.1 is the commit named in the Dockerfile (verified with git ls-remote when the file was written)
    assert env["ZLIB_VERSION"] == "1.3.1" and "51b7f2abdade71cd9bb0e7a373ef2610ec6f9daf" in dockerfile


def test_project_yaml_asks_for_both_sanitizers_and_libfuzzer():
    y = open(os.path.join(PROJ, "project.yaml")).read()
    assert "language: c++" in y and "- address" in y and "- undefined" in y and "- libfuzzer" in y
