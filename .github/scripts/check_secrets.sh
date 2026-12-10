#!/usr/bin/env bash
set -euo pipefail
! grep -rn --include='*.py' --include='*.js' -iE '(password|secret|api_key)\s*=\s*"[^"]+"' clinician_ui/ \
  || (echo "::error::Hardcoded secret detected in source" && exit 1)
