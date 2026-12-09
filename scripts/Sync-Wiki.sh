#!/usr/bin/env bash
# Copies docs/ to the repository wiki. The wiki must exist (create its first page in the GitHub interface once) and be enabled for the repository.
# Usage: scripts/Sync-Wiki.sh owner/repo
set -euo pipefail
repo="${1:?usage: Sync-Wiki.sh owner/repo}"
work="$(mktemp -d "${XDG_CACHE_HOME:-$HOME/.cache}/wiki-sync.XXXXXX")"
trap 'rm -rf "$work"' EXIT
if ! git clone -q "https://github.com/${repo}.wiki.git" "$work/wiki" 2>/dev/null; then
  echo "The wiki for ${repo} does not exist or is not enabled. Enable it and create the first page, then run this again." >&2
  exit 1
fi
cp docs/index.md "$work/wiki/Home.md"
for f in docs/*.md; do [ "$f" = docs/index.md ] || cp "$f" "$work/wiki/$(basename "$f")"; done
sed -i -E 's#\]\(([a-z0-9-]+)\.md(#[a-z0-9-]+)?\)#](\1\2)#g' "$work/wiki"/*.md
cd "$work/wiki"
git add -A
if git diff --cached --quiet; then echo "Wiki already up to date."; exit 0; fi
git commit -q -m "Sync docs"
git push -q
echo "Wiki updated."
