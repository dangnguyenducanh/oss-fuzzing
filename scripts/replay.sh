#!/usr/bin/env bash
# Public runner for the private regression tests: for every unfixed bug found by this project, private/regress/ holds a minimized input and
# a test that fails on the unpatched build and passes on the build with the diagnostic patch. The inputs and patches of unfixed bugs are never
# committed, so a fresh clone only prints a notice. Run after `scripts/build.sh fuzz`, `plain`, and the same with `--patches private/patches`.
set -euo pipefail
cd "$(dirname "$0")/.."
if [ -x private/regress/run.sh ]; then
  exec private/regress/run.sh "$@"
fi
echo "replay: private/regress/ is not part of the public repository (it holds inputs of bugs that are not fixed upstream yet); nothing to run."
