#!/usr/bin/env bash
set -euo pipefail

TAG="${TAG:?Missing TAG}"
COMMIT="${COMMIT:?Missing COMMIT}"
CLASSIFICATION="${CLASSIFICATION:?Missing CLASSIFICATION}"

BRANCH="chore/vendor-telemetry-contract-${TAG}"
git config user.name "github-actions[bot]"
git config user.email "41898282+github-actions[bot]@users.noreply.github.com"

git checkout -B "${BRANCH}"
OLD_COMMIT="$(git show HEAD:contracts/contract-pin.json | jq -r .commit_sha)"
git add contracts/contract-pin.json clinician_ui/contract_compat.py tests/vectors/version-compat.json

if git diff --cached --quiet; then
  echo "No staged changes to commit."
  exit 0
fi

git commit -m "chore: update telemetry contract to ${TAG}" \
  -m "- Updated contracts/contract-pin.json" \
  -m "- Pinned to ${TAG} (${COMMIT})"

# Refresh the lease so a branch left by an earlier failed run is replaced.
git fetch origin "+refs/heads/${BRANCH}:refs/remotes/origin/${BRANCH}" 2>/dev/null || true
git push --force-with-lease origin "${BRANCH}"

PR_NUMBER=$(gh pr list --head "${BRANCH}" --base main --state open --json number --jq '.[0].number // empty')

PR_BODY=$(cat <<EOF
## Automated contract update

Pins [chaithubk/medtech-telemetry-contract@${TAG}](https://github.com/chaithubk/medtech-telemetry-contract/releases/tag/${TAG}).

| Field | Value |
|---|---|
| Tag | ${TAG} |
| Commit SHA | ${COMMIT} |
| Compatibility classification | ${CLASSIFICATION} |

### Review checklist
- [ ] Review the schema changes: https://github.com/chaithubk/medtech-telemetry-contract/compare/${OLD_COMMIT}...${COMMIT}
- [ ] Review metadata diff in contracts/contract-pin.json
- [ ] Verify CI passes
- [ ] For breaking changes, complete migration checklist before merge
EOF
)

if [[ -n "${PR_NUMBER}" ]]; then
  gh pr edit "${PR_NUMBER}" --title "chore: update telemetry contract to ${TAG}" --body "${PR_BODY}"
else
  gh pr create --title "chore: update telemetry contract to ${TAG}" --body "${PR_BODY}" --base main --head "${BRANCH}"
fi
