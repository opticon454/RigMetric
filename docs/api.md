# API

All endpoints are under `/api`. Sign in with a browser session cookie, or send an API token as `Authorization: Bearer ...` (`rmu_...` is a personal token in multi-user mode, `rma_...` the single token of the other modes, made under Settings, API access) (`?token=` also works where headers cannot be set). Roles apply: reads need viewer, running and scheduling need operator, hosts and people need admin. `GET /api/health` and the sign-in endpoints are open.

## Accounts

| Endpoint                                                                                        | Does                                                                                                                               |
| ----------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------- |
| `GET /auth/status`                                                                              | Open: the mode (`multi`, `shared`, `open`) and whether first-time setup is needed                                                  |
| `POST /auth/login`, `POST /auth/logout`                                                         | Sign in with `username` and `password` (sets the session cookie), sign out                                                         |
| `POST /auth/setup`                                                                              | Claim the default user as the first administrator (once)                                                                           |
| `GET /auth/me`, `POST /auth/password`                                                           | Who you are; change your own password                                                                                              |
| `GET/POST /auth/tokens`, `PATCH/DELETE /auth/tokens/{id}`, `POST /auth/tokens/{id}/reset`       | Your personal API tokens (the token is returned once); `scope` is `system` (administrators only) or `user` (only what you created) |
| `GET/POST /users`, `PATCH/DELETE /users/{id}`                                                   | Admin: manage people (role, disabled, display name, password reset)                                                                |
| `GET /hosts/{id}/engine-keys`, `PUT/DELETE /hosts/{id}/engine-keys/{engine}`                    | Admin: which engines on a host have an API key (never the key), set or remove one (write-only)                                     |
| `GET /user-names`, `PATCH /auth/me`                                                             | Display names by user id (any signed-in caller); change your own display name                                                      |
| `GET /audit`                                                                                    | Admin: the audit log (`username`, `action`, `limit` filters); in every mode                                                        |
| `GET/POST /access-tokens`, `PATCH/DELETE /access-tokens/{id}`, `POST /access-tokens/{id}/reset` | Single-user modes: list the named API tokens (names and dates only), make one (shown once), rename, remove or reset one            |

Browser changes must send an `X-RigMetric-Client` header.

## Results

| Endpoint                           | Returns                                                                                                                                                                                                                           |
| ---------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `GET /runs`                        | `{total, runs}`; filters `kind`, `engine`, `family`, `quantisation`, `gpu_mode`, `host`, `status`, `source`, `tag`, `q`, `since_days`, `context_min`, `context_max`, `prompt_min`, `prompt_max`; `sort`, `dir`, `limit`, `offset` |
| `GET /runs/{id}`                   | The run, statistics, every sample, quality scores, host and outages (`?raw=1` adds the stored record)                                                                                                                             |
| `GET /runs/{id}/telemetry`         | Sensor readings for the run (thinned to `max_points`)                                                                                                                                                                             |
| `GET /compare?ids=a,b`             | Statistics and scores for up to ten runs, plus per-machine quality verdicts                                                                                                                                                       |
| `GET /quality-hosts`               | Registered machines with counts of valid quality runs, highest count first                                                                                                                                                        |
| `GET /standings?set=reasoning`     | Quality standings by machine, set and thinking mode                                                                                                                                                                               |
| `GET /filters`                     | Distinct values for every filter                                                                                                                                                                                                  |
| `GET /export/runs.csv` and `.json` | The current filter as a file                                                                                                                                                                                                      |

Comma-separate values in multi-value filters. Values are always bound as parameters. Run rows include `legacy`. Use `legacy=true` for archived runs or `legacy=false` for current runs. Omitting the filter includes both.

When present, `summary.validity` gives the status and any reasons. Graded quality runs include `summary.method_id` and `summary.thinking`. Quality score `extra` includes the method ID, input hashes, counts of answered, failed, truncated, unreadable and reasoning replies, and the Wilson interval `ci95`.

Quality from different machines is incomparable. Standings, trade-off and recommendations accept a single `host`, either a registered UUID or the exact current name, and return the selected result with `host: {id, name}`. Omit `host` to receive `{hosts: [...]}`, with one complete result of that shape per registered machine, including machines with no eligible quality runs. Unknown hosts return HTTP 404. Quality runs without a registered machine remain available as individual scores and are excluded from rankings.

Compare returns `{runs, hosts: [{host, comparisons}]}`. The `runs` array contains the requested scores and statistics in order. Each quality comparison includes `against` (the first selected quality run on that machine), `run_id` (the run compared against it), the paired answer counts, `odds_ratio` and `ci95` when available. Pass `host` by ID or name to receive `{runs, host, comparisons}` with only that machine's quality comparisons. The selected runs' scores remain visible. There is no comparison entry for a cross-machine quality pair or a quality run with an unknown machine.

Speed keeps `runs[].versus_first` against the first returned run, with sample counts, decode-rate `ratio` and `ci95` when eligible. Paired verdicts include an equivalence `margin` and a `verdict` (`a better`, `b better`, `equivalent` or `too close to call`). An ineligible pair within a group returns `not comparable` and a `reason`.

For a speed run, `GET /runs/{id}` also returns `related_quality`, up to 12 quality source entries for the same machine, model and quantisation, ordered by match. It shows the latest run for each combination of set, engine, GPU setup, thinking mode and version. Each source has the fields described for trade-off below, plus `differences` for the engine, GPU setup, thinking mode or current test version. An empty array means there are no eligible runs for that model and quantisation on that machine.

Run detail and comparison include `run.telemetry_summary`, computed from all stored points with the run ID. This also summarises earlier runs using the readings they stored.

- `gpus` is keyed by device, for example `gpu0`. It contains `median_clock_sm_mhz`, `min_clock_sm_mhz`, `median_clock_mem_mhz`, `max_temp_c`, `median_power_w`, `median_fan_pct`, `max_fan_pct` and `throttle_reasons`. Recorded GPU selections limit the summary to those GPUs. Otherwise, it matches names in the run's configured GPU mode to its saved hardware inventory where possible. If the GPU mode cannot be matched, it includes all sampled GPUs.
- `cpu` contains `median_avg_clock_mhz`, `median_max_clock_mhz`, `median_fan_rpm` `max_fan_rpm`, `median_package_power_w` and `max_package_temp_c`. `fans` maps each other fan's metric to its highest RPM, including `system_fan_rpm` when available on macOS.
- Missing metrics are omitted. An empty `throttle_reasons` array means at least one bitmask was recorded and none contained a recognised slowdown. RigMetric counts power, thermal, hardware and sync boost slowdowns according to [NVIDIA's clock event reference](https://docs.nvidia.com/deploy/nvml-api/620/api/group__nvmlClocksEventReasons.html).

On Linux, the agent uses the hottest readable ACPI thermal zone when a CPU package sensor is unavailable. On a GB10-class SoC, this is the shared chip's temperature. Run Detail and Compare show “not available on this hardware” for GB10 CPU package power when no CPU power was recorded.

The telemetry summary's `throttled` flag indicates a recorded slowdown on a summarised GPU. The Runs list includes a `throttled` flag for every run kind. Live `telemetry` events carry `payload.throttled`, which is `true` when that batch reported a recognised slowdown and a GPU the run used has recorded one. For two speed runs, `versus_first.note` identifies which run or runs recorded throttling. The comparison verdict uses the same speed measurements and eligibility rules.

Standings accepts `set` as `tools`, `instructions`, `coding`, `reasoning`, `longcontext`, `needle`, `mmlupro`, `gpqa`, `ifeval`, `humanevalplus`, `mbppplus` or `bfcl`, and `thinking` as `off` (default) or `on`. Each host result returns `set`, `thinking`, `method_id`, `rows` and `other_versions`, the number of results on other versions in that mode. Public standings include `public_set_label` and exclude smoke runs. MMLU-Pro standings also return `set_title` for the selected method. Each row carries the run ID, model and host details, score and `versus_best`. Official scorer submetrics, where available, appear in `metrics`. The first row has verdict `best`. For the other rows A is the leader and B is the row's run. See [dashboards](dashboards.md#standings-and-comparisons).

`GET /dashboards/recommendations?quantisation=Q4_K_M,Q8_0` filters task recommendations and the overall and GPU leaders by quantisation. Omit the parameter to include all quantisations. Set `thinking=on` to use thinking-on quality runs for task recommendations and leaders. The trade-off composite uses generated sets. Task results, overall and GPU leaders, and reference rankings each use the selected machine.
The `overall` leader is ranked by a balanced score (`score`: quality times speed, each scaled to the best model in the same task tag and averaged over its tags; 1.0 is best at both), then by contest wins.

`leaders` in the same response gives two answers to which is best, each with the measured `point` behind it so a client can say how much evidence it rests on: `quality` is the highest quality among models at a readable speed, and `speed` is the fastest model whose quality is within a margin of the best scored. `leader_rules` holds the thresholds (`readable_tps`, `quality_margin`). `sets_total` is the number of quality sets the composite can use. `reference_tasks` contains that machine’s reference profiles. `GET /dashboards/reference-archive` returns eligible reference profiles without a machine ID, with no best marks. It accepts `quantisation`. Each point in `/dashboards/tradeoff` and in `leaders` carries `quality_sets` (how many sets scored it) and `setups`, the distinct `{host, gpus}` pairs its speed runs came from.

## Dashboards

`GET /dashboards/tradeoff` accepts `host`, `gpu_mode`, `engine`, `bucket`, `since_days`, `sets`, `min_sets`, `max_prompt_tokens` and `thinking`. Each host result includes `points`, `unscored`, `frontier`, `cards`, `thinking`, `methods` by set and `other_versions`. Each point uses that machine’s quality and speed.

`points`, `frontier` and `cards` continue to use direct quality scores. Directly scored members expose `quality_engines` for the engines that contributed to their score. Each `unscored` point groups speed runs by machine, model, quantisation, GPU setup and engine, with median `tps` and individual `members[].speed_runs`.

An unscored point's `related_quality` has a `reason` and `sources` from the point's own machine, including when machines are pooled with `hosts`. The reasons are:

- `other_gpu` for a qualifying alternate GPU setup on the same model, quantisation, test versions and thinking mode. It also has a linked `score`, `sets` and `runs` (the largest run count for any contributing set). The point has no direct `quality` field.
- `other_version` or `other_thinking` for evidence on the same model and quantisation.
- `insufficient_sets` for same-quantisation evidence with too few matching sets under the chart filters.
- `other_quantisation` when only another quantisation of the model has eligible evidence.
- `not_tested` when the machine has no eligible evidence for the model.

A source entry represents one set result and carries `run_id`, `set_name`, `engine`, `gpu_mode`, `quantisation`, `thinking`, `method_id`, `question_count`, `percent` and `finished_at`.

Other dashboard endpoints include `/dashboards/context-scaling?family=`, `/dashboards/hardware?family=`, `/dashboards/recommendations` and `/dashboards/stability?days=`.

## Control

| Endpoint                                                             | Does                                                                  |
| -------------------------------------------------------------------- | --------------------------------------------------------------------- |
| `GET /tests`                                                         | The test catalogue                                                    |
| `GET/POST /hosts`, `PATCH /hosts/{id}/profile`, `DELETE /hosts/{id}` | List hosts, add one (the token is shown once), merge settings, remove |
| `GET/POST /plans`, `PUT/DELETE /plans/{id}`                          | Plans (an invalid plan is rejected)                                   |
| `GET/POST /jobs`, `POST /jobs/{id}/cancel`                           | Jobs; `POST` takes `host_id` and `plan_id` or `steps`                 |
| `DELETE /jobs/{id}`                                                  | Remove a finished job (409 if queued or running); its runs are kept   |
| `DELETE /runs/{id}`                                                  | Delete a run with its samples, scores and telemetry (409 if running)  |
| `GET/POST /schedules`, `PATCH/DELETE /schedules/{id}`                | Schedules (`kind` once or cron, `tz`, `misfire`)                      |
| `GET /events`                                                        | Server-sent events (see [live updates](live-updates.md))              |

## Agents

Agents use `WS /ws/agent` with their host token. Messages from the agent: `hello`, `heartbeat`, `telemetry`, `run.start`, `run.samples`, `run.finish`, `job.progress`, `job.finish`. From the server: `welcome`, `run.created`, `job.start`, `job.cancel`, `error`.


## Cloud providers and cost

Provider administration needs administrator access. Writes, key changes and connection tests additionally require mode `multi` or `shared`; `open` and development `off` return 403. Keys are write-only and never appear in any of these responses.

| Endpoint                                  | Does                                                                                          |
| ----------------------------------------- | --------------------------------------------------------------------------------------------- |
| `GET /cloud-providers`                    | Availability, providers, models, public prices, key-present flags, monthly spend/reservations |
| `POST /cloud-providers`                   | Create a provider and its model list                                                          |
| `PUT /cloud-providers/{id}`               | Replace saved provider settings and edit/add models; retain existing model ids                |
| `PUT /cloud-providers/{id}/key`           | Store a write-only key with body `{"key":"..."}`                                              |
| `DELETE /cloud-providers/{id}/key`        | Remove the key and replace the agent's key set                                                |
| `POST /cloud-providers/{id}/test`         | Queue one tiny paid request on an idle cloud agent; returns `job_id`                          |
| `GET /cloud-providers/{id}/test/{job_id}` | Connection test status, success, HTTP status code and latency                                 |
| `POST /cloud-estimate`                    | Operator: cost range for `{host_id, steps}`, with request/token assumptions                   |
| `GET /jobs/{id}/estimate`                 | Operator: a fresh estimate of the saved steps before a rerun                                  |
| `GET /dashboards/cloud-cost`              | Viewer: latest cloud runs and their recorded quality/cost, using normal run filters           |

A provider body has `name`, `kind`, `base_url`, `extra_headers`, `enabled`, `request_concurrency` (default 1), `budget_enabled` (default false), optional positive `job_cap_usd` and `monthly_cap_usd`, and `models`. Each model has `model`, `label`, optional decimal `input_price`, `output_price`, `cached_input_price` in USD per million tokens, and `price_date` in ISO date format. Existing models also supply their internal `id`; that id and their API `model` cannot change. There is no provider delete operation: disable it to retain accounting history.

`POST /jobs`, run/job reruns and `POST /schedules` require `cloud_confirmed=true` for cloud targets. They reject disabled providers, missing keys and budgets enabled without a cap or known prices. Each scheduled execution revalidates access and provider readiness; changing a plan clears its schedules' cloud confirmation. `PATCH /schedules/{id}` may supply a new `cloud_confirmed=true` after a fresh estimate. Local jobs need no cost confirmation.

Cloud runs use `gpu_mode: cloud`, save their dispatch configuration under `settings.cloud`, and expose `summary.cost` with `usd`, `input_tokens`, `output_tokens`, `cached_tokens`, `requests`, `unknown_requests` and `price_set`. Unknown cost is null, never a fictitious zero. USD values are decimal strings and token totals are integers. Matching samples have `extra.request_id` and `extra.cost_usd`. The spend ledger survives result deletion. See [cloud providers](cloud-providers.md) for the calculation and limitations.

A budget stop retains samples, marks its run `stopped by budget`, and marks its job `failed` with a plain budget reason. An unaffordable queued job stays queued with a waiting reason.

Cloud agent messages add `cloud: true` and the `cloud` capability to hello. The server replies with `engine.config` and the existing `engine.keys`. Before each attempt the agent sends `cloud.request` with `request_id`, `job_id`, `step_index`, `input_limit`, `output_limit` and an optional current `run_id`; `cloud.grant` supplies `allowed`, a reason or a retry indication. `cloud.usage` reports provider counts by the same request id. These are host-authenticated WebSocket messages, rather than REST routes. Usage is spooled reliably; admission is live-only. A server `job.cancel` can include a budget reason.
