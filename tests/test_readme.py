"""README rules: tables are generated from results/, the six sections are in order, and no process or CV wording or host path is in a tracked text file."""
import os
import re
import subprocess

import readme_tables

ROOT = readme_tables.ROOT


def readme():
    return open(os.path.join(ROOT, "README.md")).read()


def test_tables_match_results():
    t = readme()
    assert readme_tables.render(t) == t            # python scripts/readme_tables.py --write fixes a mismatch
    assert t.count("<!-- table:") == len(readme_tables.TABLES)


def test_render_replaces_a_stale_table():
    stale = "<!-- table:cpu -->\n| old | 1 |\n<!-- /table -->"
    assert "34." in readme_tables.render(stale) and "| old |" not in readme_tables.render(stale)


def test_empty_blocks_do_not_swallow_the_text_between_them():
    t = "<!-- table:cpu -->\n<!-- /table -->\n\nprose one\n\n<!-- table:cpu -->\n<!-- /table -->\n\nprose two\n"
    out = readme_tables.render(t)
    assert "prose one" in out and "prose two" in out and out.count("<!-- table:cpu -->") == 2 and readme_tables.render(out) == out


def test_six_sections_in_order():
    heads = re.findall(r"^## (.*)$", readme(), re.M)
    assert heads == ["1. Project Introduction", "2. Project Overview, Features and Results", "3. Tech Stack, APIs, and Other Resources",
                     "4. Getting Started: Setup and Running Instructions", "5. How to Contribute and Report Issues", "6. Conclusion and License"]
    assert "### What didn't work" in readme() and "```mermaid" in readme()


def test_no_process_or_cv_wording_and_no_host_path():
    bad = re.compile(r"\bowner|the brief|\bbrief\b|build agent|step agent|orchestrator|team rules|TEAM_RULES|claude|anthropic|CV bullet|\bCV\b|/home/|\bagents?\b", re.I)
    placeholder = re.compile(r"\[[XNYZKM]\]")
    files = subprocess.run(["git", "ls-files", "-co", "--exclude-standard"], cwd=ROOT, capture_output=True, text=True).stdout.split()
    hits = []
    for f in files:
        if not f.endswith((".md", ".py", ".sh", ".yaml", ".yml", ".txt", ".cc", ".h", ".env")) or f.startswith(("seeds/", "oss-fuzz/projects/game-music-emu/seeds/", "oss-fuzz/projects/game-music-emu/fuzz/")):
            continue
        if f == "tests/test_readme.py" or f == "tests/test_triage.py":    # this file holds the pattern; the triage test has a synthetic path
            continue
        for n, line in enumerate(open(os.path.join(ROOT, f), errors="replace"), 1):
            if bad.search(line) or placeholder.search(line):
                hits.append(f"{f}:{n}: {line.strip()[:80]}")
    assert not hits, hits


def test_headline_cpu_hours_match_the_ledger_summary():
    c = {r["item"]: r["cpu_h"] for r in readme_tables.rows("cpu_summary.csv")}
    head = readme().split("## 2.")[0]
    assert f"spent {c['fuzzing_jobs']} CPU-hours" in head and f"({c['total']} with builds" in head
