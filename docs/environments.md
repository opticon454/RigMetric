# Environments and safe updates

A fix to the server, the web interface, the database schema or an agent must not disturb a test that is already running. This page describes how the parts are kept apart.

## What can be changed without touching a running test

| Part            | Can it change while a test runs? | Why                                                                                         |
| --------------- | -------------------------------- | ------------------------------------------------------------------------------------------- |
| Web interface   | Yes                              | It only displays data. Earlier builds' hashed files are kept, so an open page keeps working |
| Server          | Yes                              | Agents continue local benchmarks and replay queued results after reconnecting               |
| Database schema | Yes, if the change only adds     | The previous release can still read and write every table and column it knew                |
| Agent           | When idle                        | Restarting the agent interrupts its running benchmark                                       |

## Server restarts

An agent reconnects with backoff after a server restart or a dropped connection. It reports any active job and uploads its queued results before the server can dispatch more work to that host.

A disconnect alone leaves the job running. If the host is absent for `RIGMETRIC_JOB_GRACE_SECONDS` (default 600, ten minutes), the watchdog can mark the job interrupted and queue its unfinished steps. When the agent comes back with that job still active or uploads a late completion, the original job recovers and the server skips any queued resume for it. If the agent comes back without an active job or a queued completion, the original job is treated as interrupted and its unfinished work can resume.

## Agent updates

The agent runs benchmark steps itself. Restarting it interrupts the active step. When the agent returns without the job, the server applies its interruption handling.

**Update when idle.** An administrator can ask a host to update its agent from the server's downloads. The server sends the update only when the host has no running job; until then new jobs on that host wait with the reason "agent update pending". The agent checks the SHA-256 of the download before replacing itself.

A cancel from the server stops the current benchmark.

## The web interface and the API

The built interface uses file names with a content hash. Set `RIGMETRIC_ASSET_ARCHIVE` to a persistent folder (the compose file does) and each start copies the current build's files there. A page that is still open after an update finds the files it loaded. Archived files that no current build uses are removed after `RIGMETRIC_ASSET_KEEP_DAYS` days (default 30).

`/api/v1/...` is the stable contract and answers exactly like `/api/...`. Use it from scripts. A breaking change to the contract would be a new `/api/v2`, with `/api/v1` kept for at least one release.

## Database changes

Migrations follow expand then contract:

1. A release may add tables, columns and indexes. A new column that must be required needs a default.
2. A release may not drop, rename, retype or tighten anything the previous release still uses, and may not truncate a table.
3. A later release removes what nothing reads any more. Mark that statement with `-- contract` and say why.

The test `server/tests/test_resilience.py` fails the build on any other change. Take a database dump before every deployment.

## Staging

Run a second stack from the same compose file with its own project name, data folder, database and port:

```bash
cp deploy/.env.staging.example deploy/.env.staging
docker compose -p rigmetric-staging -f deploy/docker-compose.yml --env-file deploy/.env.staging up -d --build
```

Try a change there first, with an agent on a host that is not running anything important, then build the same commit for production. Automated tests already use a throwaway database and never touch production.

Docker work belongs on the container host, not on a development machine.

## Reviewing an interface change beside the live one

To look at a change that only touches the web interface, start the review front-end. It serves the new interface from nginx and passes every API call to the server that is already running, so it shows the same data and accounts and starts no second server (the scheduler and agent connections must stay in one process).

```bash
RIGMETRIC_UPSTREAM=server:8080 RIGMETRIC_STACK_NETWORK=rigmetric_default RIGMETRIC_REVIEW_PORT=8090 \
  docker compose -f deploy/docker-compose.review.yml up -d --build
```

`RIGMETRIC_UPSTREAM` is the server's container name and port, and `RIGMETRIC_STACK_NETWORK` the Docker network it is on. Everything done there is real: it is the live data behind a different interface. Remove it with `docker compose -f deploy/docker-compose.review.yml down`.
