# RigMetric

Self-hosted benchmarking, telemetry, and evaluation for local LLM infrastructure.

The proving ground for local inference. Run tests on any GPU machine, record results and telemetry in PostgreSQL, and explore them live in a web dashboard, through an API, or over MCP.

> Status: [v1.0.0](https://github.com/opticon454/RigMetric/releases/tag/v1.0.0) is the first public release.

The [RigMetric logo](web/src/assets/Show-RigMetricLogo.png) is included as a transparent PNG.

## What it does

- Runs fixed-length speed and load tests and five generated quality sets through a small agent. The quality sets cover tool calling, instruction following, coding, reasoning and long context.
- Tests [cloud AI APIs](docs/cloud-providers.md) through a dedicated agent, with saved token prices, cost estimates and optional job and monthly budgets. Cloud calls require shared-password or multi-user access.
- Stores every request, hardware detail and telemetry sample in PostgreSQL, with the raw record kept alongside.
- Shows live progress, standings and comparison verdicts in the browser, with CSV and JSON exports. Earlier results remain available as legacy records.
- Lets you queue tests in a chosen order, run them on demand or on a schedule, and detect and recover from outages.

## Screenshots

Host names are blurred in these captures.

Recommendations pick a quality-led and a speed-led leader for each task, and an overall leader, from the runs you have recorded.

![Recommendations by task](docs/images/Show-Recommendations.png)

Quality against speed plots every scored model on one machine. The green line joins the best trade-offs: nothing else shown is both faster and better.

![Quality against speed](docs/images/Show-TradeOff.png)

Standings rank every model on a quality set, with a 95% interval and a verdict against the best result.

![Standings](docs/images/Show-Standings.png)

Each run keeps its full statistics table, settings, hardware and telemetry.

![Run detail](docs/images/Show-RunDetail.png)

Explore shows how one model's speed changes with prompt length and across hardware.

![Explore a model](docs/images/Show-Explore.png)

## Layout

| Folder    | Contents                                                      |
| --------- | ------------------------------------------------------------- |
| `server/` | FastAPI server, PostgreSQL migrations, importer, MCP endpoint |
| `agent/`  | Cross-platform agent written in Go                            |
| `web/`    | Browser interface (React and TypeScript)                      |
| `deploy/` | Docker Compose stack and images                               |
| `docs/`   | Documentation                                                 |

## Quick start (development)

```bash
docker run -d --name rigmetric-pg -e POSTGRES_PASSWORD=change-me -e POSTGRES_DB=rigmetric -p 127.0.0.1:55432:5432 postgres:17-bookworm
cd server
python3 -m venv .venv && .venv/bin/pip install -e '.[test]'
RIGMETRIC_DATABASE_URL=postgresql://postgres:change-me@127.0.0.1:55432/rigmetric .venv/bin/python -m pytest
```

See [docs/index.md](docs/index.md) or the [wiki](https://github.com/opticon454/RigMetric/wiki) for the full documentation. The wiki is generated from `docs/`.

## Licence

Licensed under the [Apache License 2.0](LICENSE). Redistributions and forks must keep the [NOTICE](NOTICE) file. Vendored third-party components keep their own licences; see [third-party notices](docs/THIRD_PARTY_NOTICES.md).
