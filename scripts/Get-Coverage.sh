#!/usr/bin/env bash
# Run coverage for server (Python), agent (Go) and web (TypeScript type check).
# Prints a summary table at the end.
set -euo pipefail
cd "$(dirname "$0")/.."

echo "=== Server coverage ==="
cd server
pip install -q -e ".[test]"
export RIGMETRIC_TEST_ADMIN_URL="${RIGMETRIC_TEST_ADMIN_URL:?RIGMETRIC_TEST_ADMIN_URL not set}"
export RIGMETRIC_DATABASE_URL="${RIGMETRIC_DATABASE_URL:-$RIGMETRIC_TEST_ADMIN_URL}"
SERVER_COV=$(python -m pytest -q --cov=app --cov-report=term-missing:skip-covered 2>&1 | tail -n 1)
echo "$SERVER_COV"
SERVER_LINE=$(echo "$SERVER_COV" | grep -oE '[0-9]+%' || echo "N/A")
cd ..

echo ""
echo "=== Agent coverage ==="
cd agent
go test -coverprofile=agent.cov ./... 2>&1 | grep -E 'coverage: [0-9]+\.?\d*%' || echo "coverage: N/A"
AGENT_COV=$(go tool cover -func=agent.cov | grep total | awk '{print $3}' || echo "0")
cd ..

echo ""
echo "=== Web type check ==="
cd web
npm ci -q
if npx tsc --noEmit 2>&1; then
  WEB_TYPE="PASS"
else
  WEB_TYPE="FAIL"
fi
echo "Type check: $WEB_TYPE"
cd ..

echo ""
echo "=== Coverage Summary ==="
printf "%-10s %s\n" "Server" "$SERVER_LINE"
printf "%-10s %s%%\n" "Agent" "$AGENT_COV"
printf "%-10s %s\n" "Web" "$WEB_TYPE"
