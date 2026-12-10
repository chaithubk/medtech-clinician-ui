#!/usr/bin/env bash
# Run the same quality gates as .github/workflows/ci.yml.
set -euo pipefail
cd "$(dirname "$0")/.."
black --check clinician_ui tests
flake8 clinician_ui tests --max-line-length=110
mypy clinician_ui --ignore-missing-imports
bash .github/scripts/check_secrets.sh
bandit -q -r clinician_ui -ll
pytest --cov=clinician_ui --cov-fail-under=80
