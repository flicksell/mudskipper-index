#!/usr/bin/env bash
# Writes the merged results of the workflow run at hand into measured/ and the README's numbers, and
# pushes that to main. Another run may push meanwhile: the results are then written again, over what
# that one wrote.
set -euo pipefail
results="$(realpath "$1")"
git config user.name "github-actions[bot]"
git config user.email "41898282+github-actions[bot]@users.noreply.github.com"
for attempt in 1 2 3 4 5; do
  git fetch --quiet origin main
  git checkout --quiet --force --detach FETCH_HEAD
  python3 tools/measured.py --results "${results}"
  git add measured README.md
  if git diff --cached --quiet; then echo "Nothing new."; exit 0; fi
  git commit --quiet -m "Record the builds of run ${GITHUB_RUN_ID}"
  if git push --quiet origin HEAD:main; then exit 0; fi
  sleep "$((attempt * 5))"
done
echo "error: main moved each time" >&2
exit 1
