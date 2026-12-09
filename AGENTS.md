# Agent rules

## Keep private identifiers out of tracked files

The pre-push hook (`.githooks/pre-push`) runs `scripts/Test-Hygiene.py` on every outgoing commit. It rejects private network addresses, secret-store references and anything matching the local, untracked `scripts/.hygiene-private` list. That list holds real host names, user names and domains.

- Never write a real host name, user name, domain or IP address into `CHANGELOG.md`, `docs/`, `results/` or any other tracked file. Use generic wording, such as "the ARM64 host" or "the agent service user". 
- Before committing documentation or results, run `HYGIENE_REVISION=$(git rev-parse HEAD) python3 scripts/Test-Hygiene.py` after the commit. Fix every finding before pushing.
- The hook scans every commit that has not been pushed, not only yours. If it fails on content you did not write, redact that content in a new commit. Do not rewrite history unless the owner asks.
- Never push with `--no-verify` or otherwise skip the hook unless the owner says so in that message. A hook failure is not permission to bypass it.

## Benchmark changes

Use the catalogue in `server/app/testcatalog.py` and the generated sets in `agent/internal/quality/` as the sources for benchmark documentation. Update the affected docs when questions, settings, grading or validity rules change. Keep examples on the current test IDs and preserve the legacy archive in run listings. See [quality tests](docs/quality-tests.md) and [dashboards](docs/dashboards.md).
