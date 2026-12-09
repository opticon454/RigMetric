#!/usr/bin/env bash
# Prints "server=true|false" and "agent=true|false" for CI: which test jobs the change since the base commit needs.
# Usage: Get-ChangedAreas.sh <event name> <push "before" SHA>. Run from a full clone (fetch-depth 0).
set -euo pipefail
cd "$(dirname "$0")/.."
event=${1:-} before=${2:-}

# A pull request checkout is the merge commit, so its first parent is the base it merges into.
if [ "$event" = pull_request ]; then
  files=$(git diff --name-only HEAD^1 HEAD)
elif [ "$event" = push ] && [ -n "$before" ] && git cat-file -e "$before^{commit}" 2>/dev/null; then
  files=$(git diff --name-only "$before" HEAD)
else
  # Manual run, new branch or force push: no trustworthy base, so test everything.
  echo "server=true"; echo "agent=true"; exit 0
fi
printf 'changed: %s\n' $files >&2

Test_Match() { grep -qE "$1" <<<"$files" && echo true || echo false; }
# The web bundle includes docs/*.md, the e2e test builds the agent and the publication test loads the hygiene script.
echo "server=$(Test_Match '^(server/|web/|docs/|agent/|scripts/Test-Hygiene\.py$|scripts/Convert-DocsToWiki\.py$|\.github/workflows/ci\.yml$)')"
echo "agent=$(Test_Match '^(agent/|\.github/workflows/ci\.yml$)')"
