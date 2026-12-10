#!/usr/bin/env bash
# Run before every commit: fail if anything that belongs in private/ would be published.
# Checks the files git would commit (tracked + untracked-but-not-ignored). See SPEC 11 and TEAM RULES section 5.
set -uo pipefail
cd "$(dirname "$0")/.."
bad=0
fail() { echo "check_public: $*" >&2; bad=1; }

# 1. nothing from private/ (or crash artifacts, profiles, corpora) may be tracked or about to be
priv='^(private|data|logs|corpora|build)/|(^|/)(crash|timeout|oom|slow-unit|leak)-[0-9a-f]{6,}'
if git ls-files -co --exclude-standard | grep -E "$priv" >/dev/null; then
  git ls-files -co --exclude-standard | grep -E "$priv" >&2
  fail "files from private/, data/, logs/ or crash artifacts are committable"
fi
grep -q '^private/' .gitignore || fail ".gitignore does not ignore private/"

# 2. no sanitizer output, no crash-state lines, no file:line of library sources in committable text files.
# The checker itself, the triage tool and its tests contain these patterns on purpose (they parse sanitizer text).
# SPEC.md is the plan (written before any run) and quotes format names, not findings.
skip='^(scripts/check_public\.sh|scripts/triage\.py|tests/.*|SPEC\.md)$'
files=$(git ls-files -co --exclude-standard | grep -Ev "$skip" || true)
pat='ERROR: (Address|Leak|Memory)Sanitizer|SUMMARY: (Address|Undefined|Leak)|==[0-9]+==|runtime error:|#[0-9]+ 0x[0-9a-f]+ in |libFuzzer: (deadly|timeout|out-of-memory)|[A-Za-z0-9_]+\.(cpp|cc|h|c):[0-9]+(:[0-9]+)?'
if [ -n "$files" ]; then
  hits=$(echo "$files" | xargs grep -InE "$pat" 2>/dev/null || true)
  if [ -n "$hits" ]; then echo "$hits" >&2; fail "sanitizer text or file:line references found"; fi
fi
[ $bad -eq 0 ] && echo "check_public: clean ($(echo "$files" | wc -l) files checked)"
exit $bad
