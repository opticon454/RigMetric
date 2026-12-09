# Deployment

Reproducible speed, load, and quality testing across your GPU fleet.

## Compose stack

`deploy/docker-compose.yml` runs the server and PostgreSQL. Copy `deploy/.env.example` to `deploy/.env`, set the database password, prepare the protected token folder and start it:

```bash
cd deploy
# Use the same base path as RIGMETRIC_DATA_DIR in .env. The server runs as UID 10001.
sudo install -d -m 0700 -o 10001 -g 10001 ./data/server/var/lib/rigmetric/secrets
docker compose up -d --build
```

| Setting                 | Meaning                                                                              |
| ----------------------- | ------------------------------------------------------------------------------------ |
| `POSTGRES_PASSWORD`     | Database password (required)                                                         |
| `RIGMETRIC_PORT`            | Host port for the web interface (default 8080)                                       |
| `RIGMETRIC_DATA_DIR`        | Where database files and managed secrets live on the host (default `./data`)         |
| `RIGMETRIC_SECRETS_DIR`     | Existing secret files mounted read-only (for example legacy integration keys)        |
| `RIGMETRIC_MCP_ALLOW_WRITE` | `1` lets AI command lines queue runs over MCP; the default `0` is read-only          |
| `RIGMETRIC_MULTI_USER`      | `true` turns on accounts, roles and personal API tokens (default `false`)            |
| `RIGMETRIC_SHARED_SECRET`   | With multi-user off, `true` asks for one access password (default `false`)           |
| `RIGMETRIC_ACCESS_PASSWORD` | The shared access password, at least 12 characters (or `RIGMETRIC_ACCESS_PASSWORD_FILE`) |

Multi-user is opt in. With both switches `false` the web interface asks for no password, so anyone who can reach it controls the lab; keep such a server behind a proxy or VPN that asks for one. **A server that already has accounts must be started with `RIGMETRIC_MULTI_USER=true`**, or it will start in open mode. See [accounts](accounts.md).

Outside compose the server reads `RIGMETRIC_DATABASE_URL`, `RIGMETRIC_AUTH=off` (development only: disables authentication) and `RIGMETRIC_SCHEDULER_INTERVAL` and `RIGMETRIC_WATCHDOG_INTERVAL` in seconds (defaults 3 and 10).

The image is Debian trixie (slim), runs as a non-root user and has a health check on `/api/health`.

## Dedicated cloud agent

Paid endpoints require shared-password or multi-user mode. Add a normal host named **Cloud** in Hardware, save its one-time token as `RIGMETRIC_CLOUD_AGENT_TOKEN` in the protected Compose environment, and prepare the cache using the configured `RIGMETRIC_DATA_DIR`:

```bash
cd deploy
sudo install -d -m 0700 -o 10001 -g 10001 ./data/cloud-agent/var/cache/rigmetric-agent
docker compose --profile cloud up -d --build cloud-agent
```

The optional service uses the `cloud-agent` Dockerfile target, runs as UID 10001, registers with its normal host token and has no GPU devices or Docker socket. Provider settings and keys arrive from the server. The stock image contains the Go binary and CA certificates; the coding quality test needs a custom agent environment with usable Docker. See [cloud providers](cloud-providers.md) and [agent](agent.md).

`RIGMETRIC_TIMEZONE` sets the server container's `TZ` for monthly cloud budgets; its default is `UTC`. Use an IANA name such as `Australia/Perth`. Outside Compose set `TZ` directly, or the server uses its system time zone. Changing it changes which timestamps belong to the current calendar month.

Back up the cloud agent cache to retain its unsent result spool. Back up provider key files with the managed secrets folder; PostgreSQL alone does not contain them. Provider prices and the spend ledger are in PostgreSQL.

## TLS and access

Put a reverse proxy in front for HTTPS. The event stream needs response buffering switched off (the server sends `X-Accel-Buffering: no`). WebSockets must be passed through for `/ws/agent`.

## Backups

Results, accounts and settings are in PostgreSQL:

```bash
docker compose exec db pg_dump -U rigmetric rigmetric > rigmetric-$(date +%Y%m%d).sql
```

Also back up `RIGMETRIC_DATA_DIR/server/var/lib/rigmetric/secrets` securely. It contains the Home Assistant token and write-only engine and cloud provider keys entered in Settings and must be restored separately from the database. Keep its directory at mode 0700 and token file at mode 0600, owned by UID 10001.

The original result files are not needed for the database to work, but keep them as evidence.

## Upgrades

Pull or rebuild the image and restart. Migrations in `server/migrations` are applied in order at start, under a database lock, and each is recorded so it runs once. Migrations only move forward; back up first.

Changes should never disturb a test that is running. [Environments and safe updates](environments.md) explains how: a staging stack, additive migrations, a stable API path and agents that update only when idle.

After upgrading to the generated tests, replace any retired test IDs in saved plans before rerunning or scheduling them. The Results API retains prior runs as legacy. See the [current test catalogue](tests.md) and [archive behaviour](dashboards.md#legacy-results).

## Secrets

Configure Home Assistant once in **Settings > Watchdog and power**. The password field accepts a long-lived access token; the server saves it in its protected managed-secret folder and returns only whether a token is saved. An empty token field keeps the existing token.

Compose mounts the managed-secret folder at `/var/lib/rigmetric/secrets` and sets `RIGMETRIC_MANAGED_SECRETS_DIR` to that location. Outside Compose, set this environment variable to a private, persistent directory writable by the server user. The existing `RIGMETRIC_SECRETS_DIR` mount remains read-only for legacy configurations. Never put token values in PostgreSQL, Git, exported settings or logs. See [watchdog and power](watchdog-power.md).
