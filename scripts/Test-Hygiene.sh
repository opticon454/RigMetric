#!/usr/bin/env bash
# Private deny-list values stay in the ignored local file.
set -euo pipefail
cd "$(dirname "$0")/.."
exec python3 scripts/Test-Hygiene.py
