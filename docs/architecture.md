# Architecture

```text
 browser ---- SSE / REST ----+
 AI command line -- MCP -----+--> server (FastAPI) ---- PostgreSQL
                                       ^
                                       | WebSocket, outbound from the agent
                                  agent (Go) on each GPU machine ---> model server (OpenAI API)
```

## Parts

| Part     | Language           | Job                                                                                                  |
| -------- | ------------------ | ---------------------------------------------------------------------------------------------------- |
| Server   | Python (FastAPI)   | REST API, event stream, scheduler, watchdog, MCP endpoint and the built web interface                |
| Database | PostgreSQL 17      | The system of record; raw records are kept as `jsonb` beside normalised columns                      |
| Agent    | Go                 | Runs tests on the GPU machine, samples sensors, spools results, reconnects; one static binary per OS |
| Web      | TypeScript (React) | The browser interface, served by the server as static files                                          |

The agent connects out to the server, so GPU machines need no open inbound port. A dedicated [cloud agent](cloud-providers.md) uses the same runner without GPU hardware and calls paid provider APIs. The server delivers configuration and keys, authorises requests, and maintains the ledger; it never executes provider requests itself.

## Data model

| Table                             | Holds                                                                                                     |
| --------------------------------- | --------------------------------------------------------------------------------------------------------- |
| `hosts`                           | Machines, their token hash, hardware inventory and settings (maintenance, power control)                  |
| `runs`                            | One row per test run: engine, model, quantisation, GPU selection, tags, settings, summary and legacy flag |
| `samples`                         | One row per request: prompt and output tokens, time to first token, latency, rates                        |
| `quality_scores`                  | One row per run and question set: correct, total, percent and the confidence interval                     |
| `telemetry`                       | Sensor readings (GPU and CPU power, temperature, clocks, memory) tagged with host and run                 |
| `plans`, `jobs`, `schedules`      | The ordered test list, a queued or running execution of it, and when to run it                            |
| `outages`                         | A host that stopped answering: start, end, power cycles and the run it interrupted                        |
| `events`                          | Every live change; a trigger sends `NOTIFY` so each server process can push it to browsers                |
| `cloud_providers`, `cloud_models` | Public endpoint settings, model labels, decimal prices, price dates and optional budgets                  |
| `cloud_spend`                     | Unique paid request reservations and usage, immutable prices, tokens and calculated cost                  |
| `evidence`                        | Files the importer saw but did not turn into a run, so nothing is silently dropped                        |

## Why these choices

- **PostgreSQL** because several people and agents write at once and results are filtered and compared in many ways. Original JSON files can always be re-imported.
- **Raw plus normalised.** Every request is a row, so any percentile or filter can be computed later without a re-run.
- **Agent in Go** so it is a single file with no runtime to install on a GPU machine, and cross-compiles to Linux, macOS and Windows on x64 and ARM64.

## One server process

The scheduler, the watchdog and the registry of connected agents live in the server process, so run one server process (the container does). PostgreSQL `LISTEN` and `NOTIFY` already fan events out across processes for browsers, but dispatching jobs from several processes is not supported yet.

## Measurement definitions

Time to first token, time to second token, request latency and inter-token latency follow the AIPerf definitions. See [tests](tests.md).

The Go agent generates and grades the five quality sets and runs model-written Python in a local offline sandbox. It records a method ID for graded quality results. Speed uses fixed-length streamed requests. The server stores the results, keeps legacy runs in the archive and computes comparisons across eligible runs. See [quality tests](quality-tests.md) and [dashboards](dashboards.md).
