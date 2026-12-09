# Development

## Layout

| Folder     | Contents                                                                                                       |
| ---------- | -------------------------------------------------------------------------------------------------------------- |
| `server/`  | FastAPI app (`app/`), SQL migrations, tests                                                                    |
| `agent/`   | Go module: `cmd/rigmetric-agent` and `internal/` (config, engine, inventory, telemetry, link, runner, quality) |
| `web/`     | React and TypeScript, built into `server/web`                                                                  |
| `deploy/`  | Dockerfile and compose stack                                                                                   |
| `scripts/` | Repository helpers (hygiene check, wiki sync)                                                                  |

## Run the tests

Start a throwaway PostgreSQL and point the tests at it:

```bash
docker run -d --rm --name rigmetric-test-pg -e POSTGRES_PASSWORD=test -p 127.0.0.1:55432:5432 postgres:17
export RIGMETRIC_TEST_ADMIN_URL=postgresql://postgres:test@127.0.0.1:55432/postgres
export RIGMETRIC_DATABASE_URL=$RIGMETRIC_TEST_ADMIN_URL
cd server && pip install -r requirements.txt pytest pytest-asyncio playwright && python -m playwright install chromium
python -m pytest -q          # server, end-to-end with the real agent, and real-browser tests
cd ../agent && go test -race ./...
cd ../web && npm ci && npx tsc --noEmit && npm run build
```

The end-to-end tests build and run the real agent against a real server and a fake engine. The browser tests drive Chromium and cover live updates, drag-and-drop ordering by keyboard, filters, sign-in, a server restart and phone-width layout. Docker-based tests (the code sandbox) skip when Docker is missing. The generated sets self-test their reference and wrong answers. The agent runner also exercises template failures, quality validity limits and short speed replies against fake engines.

## Coverage

Run `scripts/Get-Coverage.sh` from the repo root. It runs the server tests with `--cov=app --cov-report=term-missing:skip-covered`, the agent tests with `go test ./... -cover`, and the web type check, then prints a summary table. Set `RIGMETRIC_TEST_ADMIN_URL` before running.

## Continuous integration

`ci` runs the server, web and browser tests against PostgreSQL, the agent tests on Linux, macOS and Windows, and the hygiene check. `release` (on a version tag) builds the agent for six platforms with checksums, builds the multi-arch server image and creates the release. Actions are pinned by commit SHA.

## Conventions

- Do not use the system temp folder for work on a machine where it is memory-backed: set `TMPDIR` to a disk folder for test runs. The agent keeps its workspaces under its cache folder.
- Australian English in text; no em dashes.
- Raw data is kept; anything unknown is stored as null, never zero.
- A failure is recorded with its reason rather than hidden.
- No private hostnames, addresses or secrets in the repository: `scripts/Test-Hygiene.sh` enforces it. Put personal names and addresses to catch in `scripts/.hygiene-private` (one pattern per line); Git ignores that file.

## CI runners

CI (`.github/workflows/ci.yml`) uses GitHub-hosted runners and a throwaway PostgreSQL 17 service on loopback. It runs on pull requests, pushes to `main` and manual runs.

- `scripts/Get-ChangedAreas.sh` picks the test jobs a change needs. Server, web and browser tests run for changes under `server/`, `web/`, `docs/` or `agent/`. Agent tests run for changes under `agent/`. A manual run, or a push with no usable base, runs everything. Add a path there when a test starts reading a new folder.
- Native macOS and Windows agent tests run on pull requests that change the agent.
- Repository hygiene runs on every change. Secret scanning downloads a pinned Gitleaks archive and verifies its checksum.
- `CI result` is the one check for branch protection to require. It fails when any job failed or was cancelled, and treats skipped jobs as passed.

The release workflow (`.github/workflows/release.yml`) runs on `v*` tags. It first checks that the tagged commit's `CI result` check succeeded, so wait for CI on `main` to finish before tagging. It builds the server image once for amd64 and arm64, then exports the agent builds from the image's `downloads` stage as the release assets, so they match the image's downloads byte for byte.

## Testing cloud providers without paid calls

The cloud client tests use local Go `httptest` servers. `tests/test_e2e_cloud.py` runs the real agent against local protocol-specific providers and PostgreSQL, checking configuration, in-memory credentials, authorisation and immutable costs. Browser tests cover protected access, provider editing, cost displays and the separate paid-run confirmation.

When Go is unavailable on the workstation, run the agent checks in the pinned container, then build a Linux agent for the server end-to-end fixtures:

```bash
docker run --rm -v "$PWD/agent:/src" -w /src golang:1.26-trixie sh -c 'gofmt -l .; go vet ./...; go test ./...'
docker run --rm -v "$PWD/agent:/src" -w /src golang:1.26-trixie go build -o /src/bin/rigmetric-agent ./cmd/rigmetric-agent
export RIGMETRIC_AGENT_BIN="$PWD/agent/bin/rigmetric-agent"
cd web && npm run build
cd ../server && python -m pytest -q
```

Use the throwaway PostgreSQL and disk-backed `TMPDIR` described above. Keep protocol tests on fake endpoints and keep live credentials out of Git.

## README screenshots

`scripts/Get-Screenshots.py` captures pages of a running server for the README, with host names, user names, domains, IP addresses and MAC addresses blurred. It reads the private list in `scripts/.hygiene-private` and refuses to run without it. It needs Python Playwright and its Chromium (`pip install playwright` and `playwright install chromium`).

```bash
python3 scripts/Get-Screenshots.py https://rigmetric.example docs/images Show-Recommendations=/recommendations Show-TradeOff=/dashboard Show-Standings=/standings Show-RunDetail=/runs/<run-id> 'Show-Explore=/explore?family=<family>'
```

Add `#full` to a path for a full-page capture. Set `RM_USER` and `RM_PASS` to sign in on a server that needs it. Look at every image before committing it: the blur only covers text that matches the list.

## Wiki

The [wiki](https://github.com/opticon454/RigMetric/wiki) is generated from `docs/` by the Wiki workflow on every change to `main`, using `scripts/Convert-DocsToWiki.py`. Edit `docs/`, never the wiki: the web app bundles `docs/` for its Docs page, and the next sync overwrites wiki edits.
