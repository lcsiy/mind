#!/usr/bin/env bash
# Offline project checks. Install the dev dependency group separately.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
export OPENSPEC_TELEMETRY=0 PYTHONDONTWRITEBYTECODE=1
unset MIND_CONFIG MIND_HOME
bash -n bin/mind
ruff check src tests
mypy src tests
PYTHONPATH=src python3 -W error -m unittest discover -s tests
openspec validate --all --strict
git diff --check
git diff --cached --check
