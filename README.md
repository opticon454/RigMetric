<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/Show-RigMetricLogo-Dark.png">
    <img src="web/src/assets/Show-RigMetricLogo.png" alt="RigMetric" width="420">
  </picture>
</p>

<p align="center"><strong>Find the best model, engine and GPU combination for your hardware.</strong></p>

<p align="center">
  <a href="https://github.com/opticon454/RigMetric/releases/latest">Latest release</a> ·
  <a href="docs/getting-started.md">Getting started</a> ·
  <a href="https://github.com/opticon454/RigMetric/wiki">Documentation</a> ·
  <a href="LICENSE">Apache 2.0</a>
</p>

# RigMetric

Which model should you run, on which engine, on which GPUs? Leaderboards are measured on someone else's hardware, and quick tests on your own are hard to compare. Was the prompt the same? Did the chat template break? Is a two-point difference real?

RigMetric answers that on your own machines. A small agent runs the same speed, load and quality tests against every model and engine you point it at, with the same prompts, questions and settings each time. The server stores every request, hardware detail and sensor reading, and ranks the results by quality, by speed and by the trade-off between the two. When two results are too close to call, it says so.

> Status: [v1.0.0](https://github.com/opticon454/RigMetric/releases/tag/v1.0.0) is the first public release. It is self-hosted and runs entirely on your own infrastructure.

## Why RigMetric

- **Like-for-like tests.** Speed tests aim for a fixed output length on a fixed prompt. The quality sets are generated from a published seed, so every model answers the same questions and reference answers are computed in code. Results from different test versions are never mixed.
- **Honest comparisons.** Quality scores carry 95% intervals, and paired comparisons say when the questions cannot separate two models. Runs with too many failed or cut-off replies, the wrong output length or a broken chat template are marked invalid and left out of rankings.
- **Your hardware, measured.** Every run records the GPUs, CPU, memory, engine build and settings, with power, temperature and clock telemetry while it runs. Pick which GPUs a test uses, and compare the same model across machines and GPU setups.
- **Any OpenAI-compatible engine.** llama.cpp, vLLM, Ollama, llama-swap and similar servers work, and the agent finds engines running on the machine for you. Paid cloud APIs can be tested too, with cost estimates and budgets.
- **Runs unattended.** Queue tests in order, run them now or on a schedule, and let the watchdog spot a machine that drops out. With Home Assistant it can power-cycle a hung machine.

## How it works

1. **Install the agent** on each GPU machine. It connects out to the server, so the machine needs no open inbound port.
2. **The agent finds what you already run.** At startup and every minute while idle it probes Docker containers, your configured engines and common local ports (8080, 8000, 11434, 1234 and 8090 by default) for OpenAI-compatible and Ollama APIs. On Linux it also lists engine processes, services and installs, including stopped ones. Each engine that answers is listed with the models it serves. It also scans your model folders for GGUF and safetensors files. Discovery only reads: it never starts, stops or loads anything.
3. **Pick a plan in the browser.** Choose machines, engines, models, GPUs and tests on Run tests, then run now, queue or schedule.
4. **The agent runs the plan** against the model the engine is serving and streams every request, hardware detail and sensor reading back as it goes. With a `gpu_cmd` in its configuration, the agent can also restart an engine on just the GPUs you picked.
5. **The server checks and ranks the results.** Invalid runs are flagged and left out, and the rest feed recommendations, standings and the trade-off chart.

See [agent](docs/agent.md#discovery) for discovery details and [architecture](docs/architecture.md) for how the parts fit together.

## What it does

- Runs fixed-length speed tests (short prompts, increasing context lengths, several models at once), concurrency and cold-start load tests, and six generated quality sets covering tool calling, instruction following, coding (graded in an offline sandbox), reasoning, long context and long-context needle retrieval. Public benchmarks are available for finalists.
- Recommends a quality-led, a speed-led and an overall leader for each task, plots quality against speed with the best trade-offs marked, and ranks every model in standings.
- Stores every request, hardware detail and telemetry sample in PostgreSQL, with the raw record kept alongside, and exports runs as CSV or JSON.
- Shows live progress in the browser, and offers the same data through a REST API, an MCP server for AI command lines and a built-in AI assistant.
- Tests [cloud AI APIs](docs/cloud-providers.md) through a dedicated agent, with saved token prices, cost estimates and optional job and monthly budgets.
- Supports open access, one shared password or individual accounts with roles, and keeps an audit log.

The agent runs on Linux and Windows, with builds for macOS. See [platforms](docs/agent.md#platforms) for what has been tested where.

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

## Get started

Follow [getting started](docs/getting-started.md) to bring up the server and database with Docker Compose, add a machine, install the agent from the [latest release](https://github.com/opticon454/RigMetric/releases/latest) and run a first test. The server image is `ghcr.io/opticon454/rigmetric-server`.

## Development

Run the server tests against a throwaway PostgreSQL:

```bash
docker run -d --name rigmetric-pg -e POSTGRES_PASSWORD=change-me -e POSTGRES_DB=rigmetric -p 127.0.0.1:55432:5432 postgres:17-bookworm
cd server
python3 -m venv .venv && .venv/bin/pip install -e '.[test]'
RIGMETRIC_DATABASE_URL=postgresql://postgres:change-me@127.0.0.1:55432/rigmetric .venv/bin/python -m pytest
```

See [development](docs/development.md) for the agent and web tests, and [docs/index.md](docs/index.md) or the [wiki](https://github.com/opticon454/RigMetric/wiki) for the full documentation. The wiki is generated from `docs/`.

## Licence

Licensed under the [Apache License 2.0](LICENSE). Redistributions and forks must keep the [NOTICE](NOTICE) file. Vendored third-party components keep their own licences; see [third-party notices](docs/THIRD_PARTY_NOTICES.md).
