## 20270102-0550

- Grade the final reply after an end-of-thinking marker and detect reasoning before it.
- Preview, apply and reverse archived marking corrections, retaining the original result and reporting clipped or unreproducible evidence. Corrected runs stay comparable with the same test version.

## 20270102-0535

- Rank on the test version most setups share, so a few longer finalist runs no longer leave the other setups unranked.
- Compare setups on their shared tests and keep setups with extra tests in the ranking.

## 20270102-0500

- Preserve live request statistics and interrupted answer counts while withholding incomplete scores.
- Resolve GPU selections from recorded card indices and keep shared speed tests separate.
- Use the same result visibility rules in the assistant and cloud cost view.

## 20270102-0447

- Rank benchmark results per machine and setup, use typical short-test speed, and label related quality by its actual settings.
- Keep complete quality results with cut-off replies, suppress incomplete results, and export benchmark and sample details.
- Add audited run exclusions and notes, and fix filtering runs by user.

## 20270101-2019

- Link same-machine quality tests to speed runs, show related GPU scores with their source, and group repeated unscored runs.

## 20261224-1107

- Count only measured answers when a quality run is interrupted, retain the requested question count and suppress partial percentage scores. Correct the counts of previously interrupted live runs from their recorded samples.
- Preserve the existing scoring method IDs for quality comparisons.

## 20261216-2154

- Confirm system-message and prior-turn handling with alternate prompts when a model misses the original one-word checks. Accept a single final answer in common model formatting and preserve the existing benchmark method IDs.
; /^>>>>>>> origin/main$/d
## 20261216-1844

- Recheck the Linux Docker daemon when the agent needs its grading sandbox, so a temporary startup failure can recover without an agent restart. Refresh the advertised capability while the agent is idle.

## 20261215-0404

- Accept an engine's calendar date during chat-template checks when the rest of the rendered prompt matches exactly.
- Give cut-off probes more time to finish, check the final answer after reasoning and select thinking on for generated sets when the engine still reasons with thinking off. Preserve the v1.2.0 method IDs.

## 20261214-2012

- Score unreadable and token-limited generated replies as wrong and show the counts with the score. All six generated sets use newly versioned method IDs at every size and thinking mode.
- Add a database rescoring command that retains the original generated-set records and reports missing reply evidence.

## 20261214-1842

- Restore the v1.1.0 quality method IDs accidentally changed by the v1.1.2 template validation release. Check all six generated sets in both thinking modes against their existing method IDs.

## 20261214-1816

- Compare the engine and reference chat templates using the thinking mode selected for the questions. Reject a render mismatch before the remaining inference probes.
- Render Transformers generation blocks in the template sandbox. Existing questions and grading are preserved.

## 20261214-1447

- Keep GPU and CPU temperature readings when thinning run telemetry and chart CPU package temperature when available.

## 20261210-0750

- Added a "How it works" section to the README: install the agent, how it discovers engines and models, picking a plan, running it and ranking the results

## 20261210-0712

- Added `quality.needle` to test exact code retrieval at different depths in generated prompts of about 32,000 tokens.

## 20261210-0709

- Added automatic version detection for benchmark runs on supported local engines when the engine profile leaves `engine_version` empty

## 20261209-2100

- Rewrote the top of the README around what RigMetric is for: the same tests on every model, engine and GPU combination, so you can find the best one for your hardware. Added the logo, with a light-text copy for dark themes, and a getting started section
- The getting started guide clones the public repository instead of asking for its address

## 20261209-2030

- Added `SECURITY.md`: vulnerabilities are reported through GitHub's private vulnerability reporting
- The new Wiki workflow publishes `docs/` to the GitHub wiki on every change to `main`, through `scripts/Convert-DocsToWiki.py`. `docs/` stays the source because the web app bundles it
- The README links to the wiki

## 20261209-1950

- Added `scripts/Get-Screenshots.py`, which captures pages for the README with private identifiers blurred
- Added screenshots of the recommendations, trade-off, standings, run detail and explore pages to the README, with host names blurred
- The README status now points to the v1.0.0 release

## 20261209-1630

- The template check now compares the engine's rendered prompt with the model's official chat template, rendered in the offline sandbox, where the engine shares both (llama.cpp). A difference makes the run invalid. This changes the quality test version, so new quality results are not compared with earlier ones

## 20261209-1610

- Updated the measurement plan's status: all ten planned pull requests have shipped, and the official chat template comparison is the one open item

## 20261209-1600

- The release workflow now refuses to build or publish a commit whose `CI result` check did not succeed
- Renamed the macOS and Windows agent check to `Agent (other platforms)`, so it no longer shows a raw matrix expression when skipped

## 20261209-1530

- Updated the development guide's Go container to 1.26, the version `agent/go.mod` now requires

## 20261209-1430

- Fixed the Windows agent rejecting Linux container paths when it remaps an engine's GPU profile for Docker (`engine profile must have an absolute path`)

## 20261209-1400

- Dependabot now bumps httpx, httpx2 and their httpcore releases in one pull request, since each pins the other exactly
- Made CI run only the tests a change needs: a web or docs change no longer runs the agent tests, and a change outside the server, web, docs and agent runs only the hygiene checks. A single `CI result` check reports the outcome for branch protection
- Dropped a duplicate TypeScript check from CI and cached the server's pip downloads. CI now takes its Go version from `agent/go.mod`
- The server image now builds the web interface and the agent binaries once on the build machine instead of again under arm64 emulation
- Release agent binaries are now exported from the server image build instead of six separate jobs, so the GitHub release and the server's downloads match. The image's agent builds now carry the release version instead of `dev`

## 20261209-1300

- Moved the project to the RigMetric repository with a fresh history. CI now always uses GitHub-hosted runners and a PostgreSQL service, the private-runner options and the publication notes were removed, and Dependabot is configured for Actions, pip, npm, Go modules and Docker

## 20261209-1230

- Renamed everything that echoed the old project name to RigMetric: the agent binary and folder (`rigmetric-agent`), release assets, image, container and Compose names, the secrets path, the example database and its user, the `RIGMETRIC_*` environment variables, the `X-RigMetric-Client` header, the session cookie, the database notification channel, logger names and the `rma_`, `rmu_` and `rml_` token prefixes. Existing databases, tokens and sessions from before the rename do not carry over
- Removed leftover references to the retired OriginalBench module from the test fixtures and the hygiene check

## 20261209-1130

- Removed files nothing uses: the unused `useUserNames` web hook, unlinked internal plans (`docs/HANDOFF.md`, `docs/TODO.md`, `docs/Invoke-CloudProviderPlan.md`, `docs/plan-web-redesign.md`), the benchmark campaign scripts (`Test-BenchLabLive.py`, `Test-BenchLabMcp.py`, `Watch-BenchLabMcp.py`) and the local worker scripts (`scripts/workers/`)

## 20261209-1100

## 20261209-1030

- Licensed the application under the Apache License 2.0 with a `NOTICE` file that forks must keep, and added a Licence section to the README

## 20261209-1000

- Removed the personal `codeman` assistant skill (`.claude/skills/codeman/`, `.agents/skills/codeman/`)
- Replaced the GPU UUIDs in the Docker GPU test with dummy values
- Removed housekeeping entries about private data from the changelog, and password-vault and tracked-screenshot references from the publication and web redesign docs

## 20261209-0743

- Raised the generated long-context, reasoning and coding reply limits. Long context checks that the configured context can hold the prompt and the selected thinking-mode budget.
- Read bare numeric answers and single named options in generated reasoning and long-context tests, including wrong answers that the grader can read.

## 20261208-2035

- Labelled the GPU memory size in the trade-off chart tooltip and Recommendations, and hid it when the run recorded no VRAM figure instead of showing a bare "unknown".

## 20261208-1944

- Isolated the archived reference browser tests so unrelated quality runs cannot push the reference results off the first page.

## 20261208-1923

- Split the trade-off chart by GPU results, group runs only when speed and quality are within 5%, and show each setup's results and selectable runs.

## 20261208-1914

- Preserved benchmark results and progress across server outages. Agents can start later steps offline, replay results without duplicates and recover interrupted jobs without rerunning queued work. Inventory updates continue while the queue replays.

## 20261208-1907

- Kept live GPU throttling badges visible on Runs when a list request started before the slowdown returns afterwards.

## 20261208-1904

- GPU throttling is now flagged for every run kind, not only speed runs, and shows live on Runs and the run report while a run is in progress.

## 20261208-1903

- Evaluated FrontierHarness Eval and recorded the decision not to integrate it in `docs/frontierharness-evaluation.md`; removed the todo item.

## 20261208-1730

- Updated web, server and CI dependencies in one batch (Vite, Vitest, React types and router, Pydantic, certifi, PyYAML, sse-starlette, setup-node).

## 20261208-1710

- Added test templates: pick one first under Choose tests to pre-select its tests, save the current selection as a template, and remove templates under Settings. Previously saved plans that were never queued or scheduled appear as templates.

## 20261208-1700

- Removed benchmark results and run evidence from the repository and ignored their folders. Six reference result files remain as test examples in `server/tests/fixtures/reference/`.

## 20261208-1609

- Added a Docs page to the application that shows the repository documentation.

## 20261208-1550

- Standings now has tick-box filters for Machine (All Machines by default) and Quality set, with one table per set ranked across the ticked machines.
- Explained on the Stability page and in the documentation what the page is for.
- Added a Family filter to Recommendations (all models and quantisations of the ticked families).
- Models with speed results but no quality score are now drawn on the trade-off chart (hollow dots in their own row) and listed in its table, on the Dashboard and Recommendations.

## 20261208-1534

- Recommendations opens on All Machines with a tick box per machine: leaders, charts, tables and reference tasks cover every model on each ticked machine, one result per model and machine (never averaged), on one test version per set.

## 20261201-0851

- Kept name-only speed fixtures separate from registered machine fixtures in the browser tests.

## 20261201-0846

- Scoped quality standings, comparisons, recommendations, leaders and trade-off points to individual machines in the web interface, API and MCP.
- Kept individual scores visible in Compare and reference evidence available for unidentified machines without assigning a quality rank or verdict.

## 20261201-0810

- Isolated the unconfigured Ask AI browser test from settings left by earlier tests and checked the actual configuration error.

## 20261201-0759

- Recorded explicit job cancellations so reconnecting agents cannot cause reconciliation to resume cancelled work.

## 20261127-2011

- Recorded CPU temperature from ACPI thermal zones when a Linux CPU package sensor is unavailable.
- Showed CPU temperature and power summaries in Run Detail and Compare, with an explicit message when a GB10 run has no CPU power reading.

## 20261127-1513

- Recorded Linux peak core clocks and fan RPM, NVIDIA clock slowdown reasons and optional macOS fan readings.
- Added per-run sensor summaries to the API, MCP, Run Detail and Compare, plus a throttling badge on the speed runs list.

## 20261127-1330

- Applied public benchmark scoring rules to cut-off and unreadable replies and showed both counts beside scores.
- Reported undersized model context as unsupported using engine metadata or context-specific request errors.

## 20261127-1135

- Prevented long saved plan names from widening the Run tests page on phones.

## 20261127-1122

- Updated schedule authorisation test fixtures to use valid benchmark plans.

## 20261127-1121

- Limited the reference check form to the generated test sets accepted by the server.
- Clarified how the template probes handle request failures and check renderings.

## 20261127-1113

- Defaulted MMLU-Pro to a fixed, category-stratified 1,203-question sample and kept the full set as a separate method.
- Kept reference check runs out of rankings.
- Prevented plans using retired tests from reaching agents through the scheduler.
- Required an engine-reported output token count for fixed-length speed results.
- Reported failed template requests accurately and recorded the planned method ID when a template check prevents a run.

## 20261127-1032

- Fixed sandbox timeouts to start after Docker launches the container so timed-out graders go through Docker cleanup.

## 20261127-1029

- Fixed the cloud schedule confirmation test to use one clock when PostgreSQL runs on a separate host.

## 20261127-1019

- Added six pinned public benchmarks for finalists, with official sandbox scoring where applicable and separate Standings.
- Fixed public dataset downloads to cache revisioned files and retry rate limits and server errors with backoff that honours Retry-After.
- Fixed task recommendations and leaders to use the selected thinking mode.

## 20261127-1005

- Added: a reference model check on each machine (`docs/reference-check.md`). A new agent or engine version queues a short check with a chosen reference engine; while it runs, or when its results do not match the baseline on the same questions, the machine's new results are held back from rankings and comparisons until it passes or an administrator accepts a new baseline (migration 017)
- Added: a Standings page per quality set and thinking mode, comparison verdicts on the Compare page, a Legacy badge and a "Hide legacy results" filter on Runs, each run's validity, thinking mode and template check on its page, and a thinking control on the trade-off chart
- Removed: the Harbor sidecar from the Compose file with its Dockerfile and launcher, and the Terminal-Bench, CLI agent and Harbor documentation; the documentation describes the generated sets, the template check, fixed-length speed, verdicts, standings and the legacy archive

## 20261127-0946

- Removed: the fixed public question sets (GSM8K, MMLU, HumanEval, HumanEval+, MBPP+ and the needle test), the lm-eval and Inspect adapters, Terminal-Bench through Harbor, the CLI agent tasks and the request-rate test, with the code that downloaded datasets and adopted tools left running by a previous agent
- Added: five generated quality sets built from one published seed by code that also computes the answers: tool calling (exact call and argument match, including requests that need no call), instruction following (every constraint checked in code), coding (hidden tests in the sandbox), reasoning (word problems and logic puzzles with one right answer) and long context (facts combined from invented documents of about 7,000 words). The screen's 100 questions are the first 100 of the finalists' 500, and every set proves itself before a model sees it (reference answers pass, wrong answers fail)
- Added: a template check before each model's questions (a system message, an earlier turn, a tool round trip, the thinking switch and, where the engine shows it, the rendered prompt). A failed check makes the run invalid without asking any question; tool calling is unsupported when the engine does not return the model's tool calls; a model that reasons with thinking switched off is tested with thinking on, labelled so, and compared only with other thinking-on results
- Changed: speed tests generate exactly the tokens asked for (`ignore_eos` on local engines and a long-form prompt), time every engine from the stream (a server's own timings are kept beside the rates), and store a run as invalid when any sample is shorter than asked. The short-prompt test now generates 256 tokens
- Added: results stored before this change are a legacy archive (`runs.legacy`): listed and kept, never ranked or compared. Runs from agents older than this change are archived when they arrive
- Added: comparisons that say how sure they are. Each set is ranked on one test version and thinking mode; `/api/compare` and MCP `compare_runs` compare each run with the first question by question (or, for speed, on the same hardware) and end as better, equivalent or too close to call; `/api/standings` and MCP `get_standings` list every model on a set against the best

## 20261127-0608

- Fixed: answers after a leading `<think>` block are graded. Engines with reasoning format `none` leave the block in the reply, even empty, so an MMLU reply such as `<think></think> B` was unreadable (and stored as wrong by older agents). The block is now removed before grading; a non-empty block still counts as reasoning

## 20261126-2133

- Changed: a quality score is correct answers over answered questions; failed requests are reported beside it and no longer count as wrong answers
- Added: each quality run gets a verdict. It is stored as `invalid` with its reasons when more than 5% of replies were cut off, more than 2% of requests failed or more than 5% of answers were unreadable, and as `unsupported` when more than 5% of replies reasoned with thinking switched off (reasoning is read from `reasoning_content`, `reasoning` and non-empty `<think>` blocks). Such runs keep their scores but are never ranked
- Added: every quality run records a `method_id`, a hash of the set, its questions, the request template and the code that builds and grades them
- Changed: a failed step no longer ends a job; the remaining steps still run and the job finishes as failed naming every failed step
- Changed: dashboards and reference recommendations leave out stored quality runs that cross the same limits; MCP `get_run` and `compare_runs` and the assistant's `get_run` return each score's `extra`

## 20261126-2024

- Simplified `docs/plan-measurement-accuracy.md` to the owner's final direction: static, general tests only (one fixed, versioned, generated question set per test, identical for every model and engine, not tailored to any use), results reset with the old ones archived, no knowledge test, no use-case or real-task checks, fixed test sizes, and ten pull requests. Not implemented yet

## 20261126-2010

- Revised `docs/plan-measurement-accuracy.md` to the owner's rule that a test which cannot be shown to be reliable leaves the product: seven admission gates for tests, removal of the fixed public sets, their lm-eval and Inspect adapters, Terminal-Bench, `agent.cli` and `load.rate`, a knowledge family drawn from a Wikidata pool with audited keys, tuning resistance (surface variation, consistency pairs, a cross-family check, private task packs), an equivalence rule on the odds of a correct answer (0.8 to 1.25), and thinking-mode sampling from each model's published settings. Not implemented yet

## 20261126-2001

- Revised `docs/plan-measurement-accuracy.md` to the owner's decisions: comparisons use only generated tests whose answers cannot have been memorised (public sets become unranked reference tests), template and tokenizer fidelity checks, paired comparisons sized until a leader or equivalence is clear, a build-time method identity with golden regrading, and hardware fingerprints for speed. Not implemented yet

## 20261126-1934

- Added `docs/plan-measurement-accuracy.md`: the plan to make every stored score valid, comparable and self-checked (one request template for every harness, validity verdicts, method versions, intervals and ties, engine facts, grader self-test, canary and equivalence checks, staged default plans), with acceptance criteria and residual risks. Not implemented yet

## 20261124-0800

- Changed: the quality-led and speed-led leaders on Recommendations now follow plain rules, so they can differ. Quality-led is the highest quality among models running at 20 tokens/s or faster; speed-led is the fastest model within 5 quality points of the best. Before, both were a quality-times-speed score with one side doubled, which still picked the same fast model for both. The rules are returned as `leader_rules`

## 20261123-2100

- Documented the `leaders` and `sets_total` fields of `GET /dashboards/recommendations` and the `quality_sets` and `setups` fields of tradeoff points in `docs/api.md`

## 20261123-2000

- Changed: updated the pinned `httpx2` and `httpcore2` libraries together to 2.16.2. They must move as a pair, because `httpx2` pins its `httpcore2` version, so the two separate automatic update PRs could not install

## 20261123-1900

- Fixed: on the job queue, ticking Select all (or a row) while a new page, filter or sort was still loading selected the old rows, and the tick then vanished when the new rows arrived. The tick boxes are now disabled while the list loads. This was also the cause of an intermittent browser test failure

## 20261123-1800

- Fixed: the pre-push secret scan now works from a linked Git worktree (the shared Git directory is mounted into the scanner) and refuses to push when the scan covered no commits, instead of passing silently (issue 131)

## 20261123-1730

- Fixed: cancelling or failing a job left the run it was working on marked running with no finish time. Such runs now become cancelled or failed with a finish time when the job ends; runs that already finished keep their results (issue 100)

## 20261123-1700

- Fixed: restoring a database dump with `pg_restore` failed on the generated `model_series` column, because `model_series_of` found `model_family_of` through the search path, which a restore leaves empty. Migration 015 qualifies the call; results are unchanged (issue 137)

## 20261123-1600

- Added: the Recommendations page now shows a **Quality-led** and a **Speed-led** leader side by side (quality or speed counting double in the balanced score), each with its measured numbers, the host and GPU setups it was tested on, and caveats (few runs, one machine, mixed hardware, fewer quality sets than other models, small samples). `leaders` and `sets_total` in `GET /api/dashboards/recommendations`; points gain `quality_sets`. The existing balanced Overall leader is unchanged

## 20261123-1500

- Added: a **Reset filters** button on the Recommendations page that clears the GPUs, RAM, User, Machine, Model and Quantisation filters at once. It is greyed out when none are set

## 20261123-1400

- Changed: every multi-choice filter (Recommendations, Runs, queue) now lists an **All** option at the top, ticked when nothing else is. It replaces the Clear button

## 20261123-1300

- Removed: the host and GPU setup tick boxes from the Explore hardware table (added earlier today); they did not show where a result came from
- Added: hovering a dot on the quality against speed chart now lists the host and GPU setup of the tests behind it, one line per host and GPU combination. `points[].setups` in `GET /api/dashboards/tradeoff` carries them

## 20261123-1100

- Fixed: server tests read the `discovery.settings` message that every agent now receives after `welcome`, which had left 20 tests failing since the `probe_listeners` setting was added. Test change only

## 20261123-1000

- Added: tick any number of host and GPU setups in the Explore hardware table to compare them. The speed chart follows the selection, a "vs fastest shown" column compares each setup, and the selection is kept in the page URL

## 20261122-1430

- Added: a **Recommended (best all-round)** column on the Recommendations page: the best balanced quality-and-speed model for each task tag (`recommended` in each `results` row of `GET /api/dashboards/recommendations`)
- Changed: the Overall leader prefers a model that is scored in every task tag that has a contest (`suits_all`, `tags_scored`, and `tags` on `overall`); if no model covers every tag, the page says so and shows the one covering the most. The model table gains a Tags column

## 20261122-1400

- Changed: the **Overall leader** on the Recommendations page is now the best all-rounder, not the model with the most contest wins. Each model's quality times its speed is scaled to the best model in the same task tag (1.00 is best at both) and averaged over its tags; a tag with one model holds no contest. Wins stay as detail and break ties. The leader panel shows the balanced score and the model table gains a Balanced column. Applies to the per-GPU leaders too. Why: when every tag has the same best-quality and fastest model, wins always tie and the leader was simply the best-quality model, whatever its speed. Test updated

## 20261121-1100

- Added `AGENTS.md` with the rule for keeping private identifiers out of tracked files.

## 20261121-0900

- Agent no longer probes the SMB port (445) or other non-HTTP ports (22, 139, 2049 and similar) while looking for engines, which made smbd log an error on every scan.
- Added a `probe_listeners` setting to turn off the HTTP guesses at listening ports: app-wide under Settings (Watchdog tab), per machine on each host card, and `discover.probe_listeners` in `agent.json`.

## 20261118-0937

- Show engine names without model suffixes in the recent jobs table.

## 20261117-0848

- Recorded the clean ARM64 agent replacement, fresh RigMetric registration, retained engine settings and verified live connection.

## 20261117-0525

- Added opt-in Discord job notifications with global event defaults, private account destinations and scheduling overrides.

# Changelog

## 20261117-0511

- Replace the context input with doubling presets from 1,024 to 8,388,608 tokens and a final 10,000,000-token option.

## 20261117-0001

- Detect installed external evaluation tools in agent capabilities and expose a context token override in Run tests.

## 20261116-1759

- Bundle a Compose GPU-selection command in the agent for llama-swap, Strata and MoMoE, preserving service configuration, remapping model-profile indexes and preferring installed NVIDIA CDI devices to avoid legacy-hook timeouts.

## 20261116-1549

- Updated internal operational documentation.

## 20261116-1516

- Refresh local engine discovery every minute while idle and automatically remove inactive discovered targets without changing configured profiles or historical results.
- Keep discovered engines in a thread-safe snapshot instead of promoting them into configuration, preserving authentication and preventing credentials from following reused discovery names to another endpoint.

## 20261116-1308

- Replaced the 300-job queue truncation with numbered server pages, a direct page jump and accurate totals, applying filters and sorting to the complete job list.
- Added context token limits to the queue, using recorded runs or the selected engine profile for pending work, retained the existing Runs context column and kept responsive column sizing aligned.

## 20261116-1221

- Added a sortable context-capacity column to Runs, showing recorded token limits and an explicit missing-value label alongside measured prompt length.
- Covered context display and sorting with a browser check scoped to the results table.

## 20261116-1153

- Added the approved RigMetric logo to the app and repository, with a white version in dark mode and an icon crop in the collapsed sidebar.
- Added numbered Runs pages and a validated page jump, preserving filters and sorting when navigating directly to a page.

## 20261116-1020

- Renamed the application to RigMetric across the web interface, API, MCP, CLI help, package metadata and current documentation, and applied the placement-specific taglines.

## 20261116-1000

- Enabled opt-in on-premises Linux CI for trusted private-repository events, keeping public repositories and fork pull requests on hosted runners.
- Kept the CI database in private settings and added a checksum-verified secret scan without Docker access, plus cross-platform agent builds on Linux.

## 20261116-0836

- Grouped engine API key settings by engine endpoint so model profiles share one write-only key, while preserving existing keys and keeping separate endpoints isolated.
- Show engine names rather than individual model profile names in the key settings.

## 20261116-0822

- Updated server dependencies, web build tools and Docker build/runtime images from the pending dependency pull requests, keeping psycopg and its binary package at the same version.

## 20261116-0724

- Applied selected quantisations to task recommendations, overall and GPU leaders, and reference profiles; covered both Runs and Recommendations filters in the browser.

## 20261116-0046

- Kept Harbor controller and agent credentials out of coding CLI, external harness and engine-control subprocess environments.

## 20261116-0015

- Replaced new Terminal-Bench CLI launches with authenticated Harbor API jobs, live results and cancellation through the agent.
- Added an optional, pinned Harbor sidecar with persistent data, explicit Docker access and in-memory model inference relay.
- Fixed the publication hook to distinguish a new branch from an empty destination repository, without bypassing privacy checks.
- Changed Terminal-Bench capability checks to Harbor availability and documented Apache-2.0 redistribution notices and deployment.

## 20261115-2031

- Kept detached tools alive when Linux temporarily exposes an empty command line during exec, while retaining PID-reuse checks.

## 20261115-2025

- Extended publication checks to private IPv6 addresses and documented server-side push protection before the first public import.

## 20261115-2012

- Moved all CI to GitHub-hosted runners and a throwaway PostgreSQL service, removing private-runner settings.
- Added outgoing-commit pre-push checks and a pinned Gitleaks CI scan.
- Added publication checks and documented clean-snapshot publication, identity metadata and licence review requirements.

## 20261115-1846

- Kept ordinary context-budget errors free of monetary cost details; only explicit spend-budget stops show cost so far.

## 20261115-1840

- Associated calibration and late cloud charges with their own run in multi-run plans, and refreshed run reports when late usage arrives.
- Included recorded cost so far in budget-stop reasons and recognised zero cached-input prices as unknown cost.

## 20261115-1828

- Kept uncertain requests without prices marked unknown when monthly budgets are enabled later, rather than treating a zero reservation as free usage.

## 20261115-1824

- Fixed agent commands racing the welcome handshake, and delayed scheduling until initial configuration and keys have been delivered.
- Verified a connection test makes exactly one request and reports HTTP status and latency through the real agent for all four cloud protocols.

## 20261115-1819

- Fixed the uninstall end-to-end helper to run a disposable copy and preserve an agent executable supplied through `RIGMETRIC_AGENT_BIN`.

## 20261115-1808

- Disabled paid-run controls and explained protected access directly on Run tests when a saved cloud host is viewed in open or development mode.

## 20261115-1806

- Added final regression coverage for multi-user cloud administration and operator consent, and for stopping a large cloud test immediately when credentials are rejected.

## 20261115-1804

- Documented cloud access, provider setup, API kinds, pricing, optional budgets, the dedicated agent, protocol messages and test coverage across the user guides.
- Added the Compose `RIGMETRIC_TIMEZONE` setting for monthly cloud accounting and documented the cloud agent token and cache setup.

## 20261115-1755

- Fixed budget cancellation leaving detached harnesses running, clarified native quality tests that do not need Docker, and hardened cloud streaming and partially saved key forms found during review.

## 20261115-1743

- Added cloud cost estimates and explicit paid-run confirmation, with the same access, key, enabled-provider and budget checks for manual jobs, reruns, schedules and MCP. Changed cloud schedules require fresh consent, and interrupted cloud jobs are not automatically retried.

## 20261115-1733

- Added optional job and monthly budgets with atomic server request reservations, provider-wide concurrency limits, agent checks and a spend ledger that retains uncertain charges and honours calendar-month boundaries. Budget stops preserve measured results.

## 20261115-1723

- Added immutable cloud job prices, provider-reported usage and per-request and per-run costs, with cost displays on Runs, Compare, run reports and Recommendations. Cloud results are labelled separately from local hardware.

## 20261115-1715

- Added in-memory cloud engine configuration and cloud host capabilities, plus a dedicated non-root cloud agent container using normal host tokens and no GPU access.

## 20261115-1713

- Added streaming Anthropic Messages, OpenAI Responses and Azure OpenAI clients through the shared model client, with reported usage, bounded retries, concurrency control and fatal authentication handling tested against local fake servers.

## 20261115-1709

- Added the administrator Cloud providers tab, write-only managed keys, model prices and optional budget settings, plus agent-based connection test queueing and browser coverage.

## 20261115-1704

- Added additive cloud provider, model pricing and spend ledger tables, validated administrator settings and strict access checks for protected server modes.

## 20261115-1800

- Added: an API key for each engine on a machine. On the Hardware page each machine card has Engine API keys, listing the engines its agent reported with Save key and Remove key; the key is write-only, kept in a protected file in the managed secrets folder (never in the database or any response), sent to the machine's agent over its connection, and held in memory only; a key set there takes the place of the engine's `api_key_env`; the agent then looks at its engines again so a server that needed a key can list its models (the agent sends a new `inventory` message); removing a host removes its keys; setting and removing a key is audited. Agents need this version to use the keys

## 20261115-1700

- Changed: plans, jobs and schedules now record who created them as a user id (`created_by_id`), not a name; the interface looks the current display name up by id, so a name can change without touching the data; migration 010 adds the columns and fills them in (earlier names are matched to users, everything else goes to the default user); the old text column stays for the previous release and is no longer written
- Added: a default user (username `default`) created at start, locked, which owns everything in the open and shared modes; turning multi-user mode on later makes first-time setup claim that account (same id, so earlier runs are the new administrator's) instead of creating a new one; it cannot be removed
- Added: `GET /api/user-names`, `PATCH /api/auth/me` (change your own display name), a Display name form on Account and a Rename button on People
- Changed: scheduled and resumed jobs inherit the owner of their schedule or original job; the audit log records the default user, with the channel saying web, api or mcp

## 20261115-1600

- Added: a Rename button for API tokens (Settings, API access, and the Account page); the secret is unchanged and the audit log records the rename

## 20261115-1730

- Changed: API tokens in the single-user modes are now several, each with a name; Settings, API access lists them (name, created, last used, never the secret) with Reset (new secret, same name) and Remove; migration 009 copies any existing token as "First token" and leaves the old table unused
- Added: in multi-user mode a personal token controls either the whole system (administrators only) or only what its owner created; limited tokens cannot administer, make or reset tokens, or change a password; the Account page shows what each token controls and has Reset
- Added: the audit log records where each action came from (web, api or mcp) and the name of the token used; a token used for the REST API is noted on its first request and at most every 10 minutes, and every MCP connection and tool call is noted; the Audit page shows Via and Token columns
- Added: a short explanation under the tabs of each Settings page

## 20261115-1500

- Added: a Copy token button beside a newly made API token on the Settings page; it says Copied, and falls back to a selection copy where the clipboard API is not available (plain HTTP)

## 20261115-1330

- Changed: on Recommendations by task the Machine, Model and Quantisation filters sit on the same row as GPUs, RAM and User instead of in their own row

## 20261115-1100

- Changed: multi-user mode is now opt in with `RIGMETRIC_MULTI_USER` (default `false`). **A server that already has accounts must set `RIGMETRIC_MULTI_USER=true`.** Without it the server is open (no web password) or, with `RIGMETRIC_SHARED_SECRET=true`, asks for one access password (`RIGMETRIC_ACCESS_PASSWORD` or `RIGMETRIC_ACCESS_PASSWORD_FILE`, at least 12 characters; the server will not start without a usable one)
- Added: in the single-user modes, the REST API and MCP take one API token made on the Settings page under API access; it is shown once, stored only as a hash and replaced (never recovered) when lost; migration 008 adds its table and the shared-password sessions, and touches nothing else
- Changed: without multi-user mode there is no People or Account page and no By column (jobs) or person filter (audit log); nothing records who queued a run; the audit log still records every action, showing web or api as the source
- Changed: open mode shows an "Open access" notice; the web interface is recognised by the browser's Sec-Fetch-Site or X-RigMetric-Client header, so other sites cannot use it, and MCP never accepts it
- Fixed: the test suite no longer fails MCP tests that run after a test server has shut down (sse-starlette remembered the shutdown)
- Docs: accounts, security, deployment, API, MCP and getting-started describe the three modes
- Fixed: the single-user API token tests no longer depend on whether another test already made a token in the shared test database

## 20261115-0915

- Fixed: the agent update browser test looked for the old "Agent update pending" text; the host row now shows "Update pending"

## 20261115-0930

- Removed: the campaign queue watcher, its matrix, state, notes and result files from this repository; they now live in the BenchCampaign stack and its appdata folder

## 20261115-0830

- Added: a User filter (who queued the run) on the Runs and Explore pages and after RAM on Recommendations by task; it matches the queuing account by substring, and runs with no queuing account (scheduled or imported) are left out when it is set
- Changed: "Agent update pending" is a status item under the host name on the Hardware page instead of a paragraph at the bottom of the row
- Changed: the Hardware page host row lists CPU, motherboard, RAM then GPUs, and the identity column shows name, update status, version and last seen in that order
- Changed: an agent built without a version stamp shows "dev (build id)" on the Hardware page, and the run counts sit under Last seen as "Runs: N queued"
- Changed: on the Hardware page the maintenance switch sits inside Manage, and Manage is always visible instead of collapsed
- Changed: the Hardware page no longer shows a successful last agent update (a failed one still shows)

- Changed: the Hardware page lists each host as a horizontal row (identity, hardware and live readings in aligned columns, with a footer strip for maintenance, Manage and the last agent update)
- Added: a search box at the top of the Hardware page that filters hosts by name, OS, CPU, board, kernel or GPU
- Changed: the Add a host form sits at the top of the Hardware page

## 20261115-0800

- Documented that the agent's self-update needs a binary folder the service account can write, with the `/opt/rigmetric-agent` layout for Linux

## 20261114-1840

- Fixed: the Recent jobs table on Schedules and queue no longer hides its Status, Progress and Why columns behind a sideways scroll: its cells wrap, and when its panel is under 1450px wide each job becomes a card in a grid that fills the width, with the sort and filter controls kept above
- Changed: tables that fold into cards now do so by the width of their panel rather than the window, so the 640px phone layout also applies to a narrow panel on a larger screen
- Fixed: the Recent jobs sort test read the By column instead of Host since the Job ID column was added (issue 90)

## 20261114-1822

- Fixed: the GPUs filter on Recommendations listed one card several times when runs spelled it differently ("3060", "RTX 3060", "NVIDIA GeForce RTX 3060"); spellings are now merged and the fullest one is shown

## 20261114-1810

- Changed: the GPUs filter on Recommendations lists each card that tests were run on (instead of whole setups such as "A + B + C") and takes several; the results are the tests run on exactly the ticked cards, so one card is that card on its own and several are those cards together; the address now carries `gpus=` instead of `gpu_mode=`

## 20261114-1740

- Changed: "Schedules and queue" is no longer indented in the menu; it still sits directly under Run tests

## 20261114-1900

- Appended matrix cells for five new profiles and added `results/skipped.md`.

## 20261114-1731

- Fixed: the icon on the indented "Schedules and queue" menu entry was squeezed to a dot when the name was long

## 20261114-1720

- Changed: Run tests now holds only the settings for creating a run; the schedules and queue are on their own page, listed in the menu as "Schedules and queue" indented under Run tests for everyone, and a "See the queue" link appears after a run is queued or scheduled
- Changed: the page content now fills the browser window at any width instead of stopping at 1400 px
- Changed: browser tests that read the job table now open the queue page

## 20261114-1648

- Changed: the Schedules menu entry shows only for people who cannot open Run tests, since Run tests already opens with the schedules and queue

## 20261114-1640

- Removed: the Quality vs speed menu entry, which repeated the chart on Recommendations; the `/dashboard` page itself is unchanged and still opens by address

## 20261114-1628

- Fixed: the Sign out button no longer wraps onto two lines in the sidebar

## 20261114-1618

- Changed: Recent jobs and Schedules rows become cards on a phone; the Recent jobs sort and filter controls stay usable above the cards
- Changed: on Run tests the embedded "Schedules and queue" title is a level 2 heading, so the page has one main heading; the Run now bar only sticks once tests are added and is more compact
- Changed: Hardware live readings show readable names with units (for example "GPU 0 power 241 W"); Remove and Uninstall agent sit under "Manage" on each card
- Added: active Runs filters show as removable chips under the filters
- Added: the sidebar can collapse to an icon rail on a wide screen, kept in the browser; every menu page has an icon
- Added: browser test for collapsing the sidebar; updated the remove host and live readings tests for "Manage" and the new labels

## 20261114-1559

- Changed: new web interface shell with grouped navigation (Results, Testing, Lab, Admin) in two layouts, sidebar or top bar, switched with a button and kept in the browser; on a phone the sidebar layout has a bottom bar with More and the top bar layout a Menu drawer
- Changed: new visual theme (indigo accent, cards, larger touch targets, capped page width); variable names are unchanged so charts keep their colours by role
- Fixed: choosing the dark theme on a system set to light now takes effect
- Changed: Runs, Audit, Stability and People rows become cards on a phone; Runs and Audit filters fold behind one button on a phone; the Runs selection bar stays in view
- Changed: Recommendations shows the leader and results first, with the explanations under "How this is worked out"; a run page opens with its headline figures; Hardware lists machines before the add form; Ask AI is a header button
- Changed: Schedules and Stability are back in the menu (Stability link removed from the Hardware page)
- Added: `deploy/Dockerfile.review`, `deploy/review.nginx.conf` and `deploy/docker-compose.review.yml`, a review front-end that serves only the interface and proxies the API to a running server
- Added: browser tests for the grouped menu, the layout switch and phone navigation in both layouts

## 20261114-1500

- Added: a `get_health` MCP tool for `GET /api/health`, so every REST endpoint is either an MCP tool or listed with its reason in `docs/mcp.md`

## 20261114-1200

- Added: MCP tools for the rest of the REST API (run telemetry, context scaling, hardware comparison, export, plans, schedules, run and job rerun and delete, host profile, self-test, uninstall, delete, agent update, recovery and assistant settings); they call the API in process as the same caller, and changes need `RIGMETRIC_MCP_ALLOW_WRITE=1`
- Documented the endpoints deliberately not exposed over MCP and why in `docs/mcp.md`

## 20261114-1100

- Added: a `cancel_job` tool on the MCP server (queued jobs are cancelled, running jobs get a cancel sent to the agent); it needs the operator role and `RIGMETRIC_MCP_ALLOW_WRITE=1`, like `queue_run`

## 20261114-0700

## 20261114-0630

- Changed: the Update agent when idle (and Cancel agent update) button sits directly under the agent version on each node, no longer among the Remove and Uninstall buttons; the Add a host form is at the top of the Hardware page, above the nodes

## 20261114-0600

- Changed: the Update agent when idle button on the Hardware page only appears when the server holds a different build from the one the node reports (the API host list gains `update_available`). Agents already report their version and build hash
- Changed: Last seen is on its own line under each node's name and does not wrap, with the agent version under it; when an update is available the newer version is shown beside it in red in brackets. The server image records the version its agents were built with (`downloads/VERSION`)

## 20261114-0530

- Changed: the Engines table on a node's page shows profiles that share one engine and endpoint (for example 15 llama-swap model profiles) as a single row with the model names, and a button shows every profile. Nothing changes for jobs, which still name the individual profile

## 20261114-0420

- Fixed: agent discovery now finds running engine containers that have no published port (for example a container on its own macvlan or br0 address). It reads the container's network address and exposed ports from `docker inspect` and probes those. A container that needs an API key can name it in `discover.container_api_key_envs` (container name to environment variable); the key is sent only to that container's addresses

## 20261114-0500

- Added: a test step may set `family` and `quantisation` next to `model`, so one engine entry that fronts many models (llama-swap) records each run under the right model labels

## 20261114-0300

- Changed: each node on the Hardware page has a Maintenance mode switch directly under its name and status (it was a tickbox among the Remove and Uninstall buttons). It shows On or Off, and while on it says how many queued jobs are waiting and that a running job will finish

## 20261113-1900

- Changed: the filters on the Runs page, the Recent jobs table headers and the Recommendations page take several values: each opens a list with a tickbox per item (for example Status: cancelled and failed), shows how many are ticked, and has a Clear button. Nothing ticked means all. The Recommendations GPU setup filter accepts several setups too

## 20261113-1800

- Added: Machine, Model and Quantisation filters above the speed tradeoff chart on the Recommendations page (they narrow the chart's speed results; quality scores do not depend on the machine)
- Fixed: clicking a dot on the tradeoff chart (Recommendations and Dashboard) opens that run's own page instead of the Runs list

## 20261113-1700

- Added: a Test column on the Runs page (sortable) naming what each run performed: the quality set (`quality.gsm8k`), load mode (`load.rate`), agent task (`agent.cli opencode fix-bug`, `agent.terminalbench`) or the prompt size for speed runs, read from the run's settings
- Changed: the agent records the test id (`speed.short`, `quality.gsm8k` and so on) in each new run's settings, so the Test column shows the exact test for new runs of every kind; older runs keep the label worked out from their settings

## 20261114-1000

- Added: a **Job ID** column (first 8 characters, full ID on hover) at the start of the Recent jobs table on the Run tests and Schedules pages; the Runs page already shows the run ID in its first column

## 20261113-1600

- Added: an ID column on the Runs page (the first 8 characters of the run ID, full ID on hover) and the test ID (for example `speed.short`) beside each test on the Run tests page, in both the test list and the chosen steps, so a run or test can be named exactly

## 20261113-1200

- Added: the Recent jobs column headers sort: click a header to sort ascending, again for descending, a third time to go back to the default order (newest first). The current sort shows as an arrow and as `aria-sort` for screen readers, and works together with the header filters; Clear filters also clears the sort

## 20261113-1130

- Changed: in Recent jobs the running test's name (and the Terminal-Bench task) now sits under the progress bar, on its own lines, instead of beside it, so the Progress column stays narrow

## 20261113-1100

- Added: a running Terminal-Bench job shows which task it is on in the Recent jobs Progress column (for example `regex-chess (3 of 10)`), updating live as Harbor moves to the next task. The agent reads Harbor's trial folders and sends the running task with the job's progress; this needs the agent updated on each host
- Changed: the Recent jobs table refreshes on job progress events

## 20261113-1030

- Fixed: the Recent jobs filters were a separate row of boxes stacked down the page; each filter now sits inside its own column header, under the column name, and Clear filters moved to the toolbar above the table

## 20261113-0910

- Changed: **Recent jobs** no longer has Stop, Cancel, Run again and Delete buttons on every row. Click rows (or tick their boxes, or use the header box for every row shown) and use the single toolbar above the table: Stop or cancel, Run again and Delete each act on all the selected rows they apply to, with the count shown on the button
- Added: the **Hardware** page's Engines table has an **Admin portal** column linking to each engine's own web page: the agent's `admin_url` when it reports one, otherwise the root of the engine's endpoint, with a loopback address replaced by the host's name so the link works from your browser
- Added: the **Recent jobs** table on Schedules and queue has a filter under each column header: drop-downs for By, Host, Plan and Status, and search boxes for Queued, Engine, Model, GPUs and Why, with a Clear filters button. The list now loads the latest 300 jobs (was 40) so the filters have something to work with

## 20261112-2130

- Added: a **RAM** filter, built from the RAM the tested hosts reported (installed size and configured speed, for example `128 GB @ 3600 MT/s`), on the Runs page and the Recommendations page. The choices come from the results, so a new RAM setup appears as soon as a run with it exists. On Recommendations it narrows the speed results (quality does not depend on RAM) and is kept in the address (`?ram=`). `GET /api/runs`, `/api/filters` and `/api/dashboards/recommendations` take `ram`. Test added

## 20261112-2100

- Added: a **GPUs** selector on the Recommendations page (All GPUs, or one GPU setup such as `a5000` or `both`) that recomputes the tags, the chart and the overall leader for that setup, kept in the address (`?gpu_mode=`). The Overall leader panel lists the leader for each GPU setup, each linking to that view. `GET /api/dashboards/recommendations` takes `gpu_mode` and returns `gpu_leaders`; setups that differ only in letter case count as one

## 20261112-2030

- Added: an **Overall leader** panel on the Recommendations page: the model and quantisation that wins the most contests. Each task tag holds two contests (best measured quality and fastest); a contest counts only when at least two models took part. Shows wins for quality and speed, the tags won, and a list of every model with a win. Ties go to the most quality wins, then speed wins. `GET /api/dashboards/recommendations` returns it as `overall`. Test added

## 20261112-2000

- Fixed: the Quantisation list on the Explore page showed every quantisation of every model. The filter lists now depend on what is already chosen (`GET /api/filters` takes the chosen filters): pick a model and only its quantisations are offered, and the same applies to the Runs page filters. Models and quantisations that are added or deleted appear or disappear without a reload (new `run.deleted` live event). Test added\n\n## 20261112-1900

- Fixed: on the trade-off chart, dots that overlap (for example three models at about 26 tokens/s and quality 91 to 93) could not all be clicked, because the dot drawn on top took the click. The dot under the pointer or in keyboard focus is now drawn on top, so clicking it opens that model's runs. Browser test added

## 20261112-1330

- Added: a **GPUs** column on the job tables (Run tests and Schedules pages) showing the GPUs the job was told to use, by name (for example `NVIDIA RTX A5000`, or `A + B` for several; steps with different choices are listed separately). A job that chose none shows `Default`. `GET /api/jobs` returns it as `gpus`. Tests updated
- Fixed: the bulk-delete browser test counted other tests' jobs

## 20261112-1300

- Added: tick boxes with a select-all box on the job tables (Run tests and Schedules pages; only finished jobs have one) and a **Delete N selected** button
- Added: delete runs. `DELETE /api/runs/{id}` removes a run with its samples, scores and telemetry (409 while it is running, audited). The Runs page gets a select-all box in the header and a **Delete N** button with a confirmation that says it cannot be undone. Compare is offered for 2 to 10 selected runs and no longer stops you ticking more
- Tests: server (delete, cascade, running refused) and browser (select all then delete, for runs and for jobs)

## 20261112-1230

- Added: delete a job. `DELETE /api/jobs/{id}` removes a finished job (done, failed, cancelled, interrupted or missed); a queued or running job must be stopped first (409). Its runs and results stay, only the link to the job is cleared. The job tables get a **Delete** button (with a confirmation) for finished jobs, the list refreshes live, and the action is audited. Server and browser tests added

## 20261112-1200

- Changed: the list of tests that opens under **…** is now a single column inside the Progress cell (test name and status on one line each) instead of a full-width row that wrapped across the page. The browser test checks the list stays within the column

## 20261112-1140

- Fixed: `quality.inspect` failed with "should be in the format of <api_name>/<model_name>" when a step gave a plain model name (the form every other test takes). The agent adds the `openai/` prefix when it is missing. Test added

## 20261112-1115

- CI: the Linux jobs run on a self-hosted runner (the hosted Actions minutes are used up). The server job uses a runner-side PostgreSQL instead of a service container; macOS and Windows jobs are skipped while the repository variable `CI_RUNNER` is `self-hosted`. Documented how to return to hosted runners in `docs/development.md`

## 20261112-1000

- Fixed: `quality.lmeval` and `quality.inspect` failed with a 404 when the engine's `base_url` had no `/v1` (the form the built-in tests use). The agent now adds `/v1` for these two tools when it is missing, so one `base_url` works for every test except Terminal-Bench, whose `base_url` is given as the container sees it. Test added

## 20261112-0950

- Added: the job tables show a **…** button beside the progress bar that expands the row to list every test in the job with its status (completed, in progress, queued, failed, or the job's own status such as cancelled or interrupted, and not run for steps after a stop). The status is worked out from the job's status and current step. Browser test added

## 20261112-0900

- Fixed: an engine restricted to chosen GPUs stayed restricted for later jobs that chose none, so their runs were labelled with the wrong GPUs. The agent now remembers the restriction (surviving a restart) and runs `gpu_cmd` once with every GPU when a step chooses none. Test added

## 20261112-0730

- Added: run tests on chosen GPUs. **Run tests** shows a box per GPU the host reports; the choice goes into every step as `gpus` (UUIDs). The agent restarts the engine on those GPUs with the engine's new `gpu_cmd` (given `RIGMETRIC_GPU_UUIDS`, `RIGMETRIC_GPU_INDEXES` and `CUDA_VISIBLE_DEVICES`), waits for it to be ready and records the GPUs in each run's settings and `gpu_mode`. Engines report `gpu_select`; without a `gpu_cmd` the boxes are disabled
- The server rejects malformed `gpus` and a job that names a GPU the host did not report
- Fixed a timing flake in the detach tests: they waited 15 s for a reported task, which a loaded runner under `-race` can miss; they now wait up to 60 s
- Tests: agent (command environment, one start per selection, missing `gpu_cmd`, unknown GPU), server (validation) and browser (queued steps carry the choice, boxes disabled without `gpu_cmd`)

## 20261112-0230

- Rewrote `docs/HANDOFF.md` for the current state: what merged, how changes stay away from running tests, lessons from the deployment, and the ordered open work

## 20261112-0200

- Fixed: the server interrupted a running job (and queued a resume) the moment its agent disconnected, even though the agent's test tool keeps running and the agent reports it again on reconnect. A disconnect no longer interrupts anything; a reconnect without the job still does at once, and the watchdog interrupts the job of a host that stays gone longer than `RIGMETRIC_JOB_GRACE_SECONDS` (default 600)
- Added a real-WebSocket test that fails on the old behaviour, and a watchdog test for the grace period

## 20261112-0140

- Fixed: the first Terminal-Bench run on the new agent failed to save its state (`encountered a cycle`) because the executor added the job to each step's own parameters. The executor now passes a copy, and the state builder strips internal keys, so a job can never refer to itself. Tests reproduce the cycle
- Fixed: an unwritable web asset archive folder stopped the server starting; it now logs a warning and serves only the current build

## 20261111-0000

- Added `scripts/workers/`: the Qwen worker task runner, fix loop and second-model review script, moved from the lab Optimization repo and made configurable by environment variables (no lab addresses)

## 20261112-0110

- CI: the browser tests drive the Google Chrome that GitHub's Ubuntu runners already have (`RIGMETRIC_CHROMIUM`), so a pull request no longer waits on apt mirrors; Playwright's own download (with a retry) is the fallback when no Chrome is found

## 20261112-0100

- A test tool the agent starts (Harbor, lm_eval, Inspect) now runs in its own session with its output in a file and a state file in `<cache>/running/`. Stopping or restarting the agent leaves it running; the next agent start adopts it, sends only the results it has not sent, and carries on with the rest of the job. A cancel from the server still kills it, and so does the step's timeout
- The agent tells a server cancel from its own shutdown through the context cause (`ErrJobCancelled`); a stopping agent leaves the job open instead of reporting it failed
- `timeout_minutes` may be fractional. The run summary names how the tool ended (`exit`), including `timed out`
- Windows cannot detach the tool, so there it still stops with the agent

## 20261111-2230

- Terminal-Bench now reports each task as soon as Harbor finishes it, instead of all at the end, so the run page shows progress during a long run
- A task that hit an agent timeout but still earned a reward now counts as passed with an exception, not as an error; the run summary gains an `exceptions` count and `errors` means no verdict at all

## 20261111-2330

- CI: the browser install step retries up to three times with a growing wait, because the runner's Ubuntu mirrors are sometimes unreachable and that failed unrelated pull requests

## 20261111-2300

- Fixed a CI deadlock in `test_model_family_filtering`: it now clears runs with `DELETE FROM runs` (row locks, same cascades) instead of `TRUNCATE`, which deadlocked with the app's background loops

## 20261112-0000

- Added `/api/v1/...` as the stable API path (an alias of `/api/...`)
- The server keeps earlier web builds' hashed files in an archive (`RIGMETRIC_ASSET_ARCHIVE`, `RIGMETRIC_ASSET_KEEP_DAYS`) so a page left open across an update keeps working; the compose file mounts it
- Added a migration lint test: migrations may only add (expand then contract); a deliberate removal carries `-- contract`
- Added a test that a running job survives the agent reconnecting with it active
- Added `docs/environments.md` and a staging stack example (`deploy/.env.staging.example`)

## 20261112-0030

- Agents can update themselves from the server when idle: **Update agent when idle** on the Hosts page, `POST/DELETE /api/hosts/{id}/update`, an `agent.update` message carrying the file and its SHA-256, a verified download with the host token (`/downloads/...` now accepts an enrolled agent's token), atomic replacement, restart with status 75
- While an update is pending the host's queued jobs wait with the reason "agent update pending"; a failed update is recorded on the host and unblocks them
- The agent reports the SHA-256 of its executable in hello, so the server knows when the new build is running
- The documented systemd unit now sets `KillMode=process`

## 20261111-2200

- Added the optional `quality.lmeval` (EleutherAI lm-evaluation-harness) and `quality.inspect` (UK AISI Inspect with inspect_evals) steps: the agent runs the installed tool against the engine and stores each task as `lmeval.<task>` or `inspect.<task>`
- Added them to the test catalogue, `docs/tests.md` and the third-party notices; unit tests cover the command lines and both result parsers

## 20261111-1844

- Made the agent end-to-end check wait for its hello metadata before asserting capabilities, avoiding a race between the open connection and the committed hardware record.

## 20261111-1829

- Applied host, engine, GPU and time filters to both sides of the trade-off chart, kept shared measurements opt-in, and linked each point to a run actually used by its speed calculation (issue 45).
- Aligned browser quality fixtures with their selected host so chart and live-refresh checks exercise matching measurements.

## 20261111-1802

- Corrected the Terminal-Bench 2.1 dataset reference to its published Harbor package name, `terminal-bench/terminal-bench-2-1`, in the catalogue and agent defaults (issue 44).

## 20261111-1755

- Honoured the selected retrieval lengths, depths and trial count, rejected invalid grids before inference, and recorded the effective grid and per-request position instead of silently testing an unrequested 56K length (issue 43).

## 20261111-1701

- Removed invalid multi-model placeholder defaults and rejected incomplete targets before queuing or repeating jobs, with a clear test-builder message (issue 42).
- Updated the end-to-end single-target case to verify rejection before dispatch and an empty job queue.

## 20261111-1621

- Kept pending live refreshes and stream resynchronisation from fetching new results while the display is paused, and refreshed the display when resumed (issue 41).

## 20261111-1610

- Preserved explicitly selected models through Harbor provider naming, corrected the Terminal-Bench registry default and updated the browser check for the requested test-builder order.
- Formatted the focused Harbor regression check; its model-provider cases pass.

## 20261111-1556

- Added explicit engine/model selection and complete test steps to MCP queueing, preserving parameters and recording an audit entry.

## 20261111-1545

- Made Stop visible in job rows and run details, blocked repeating active jobs, and expanded page panels to the window width.

## 20261111-1536

- Added repeat controls and engine/model columns to Recent jobs, with a collapsible panel that sizes to its contents.

## 20261111-1519

- Added an operator-only Run again action that queues a run's saved test steps on its original host.

## 20261111-1518

- Honoured dataset-server rate limits and reported HTTP errors before attempting to parse response bodies.
- Added optional `HF_TOKEN` authentication for agent dataset downloads.

## 20261111-1206

- Moved Where and when above the test builder and removed the redundant host inventory panel.

## 20261111-1112

- Added an Add All button to populate the test plan with catalogue tests that are not already added.

## 20261111-1106

- Consolidated multi-file model shards into one model entry in the host model list and model selector.

## 20261111-1012

- Added upstream Momoe and Strata model-family support to the run model selector for locally catalogued models.

## 20261111-0920

- Kept ready discovered engines runnable alongside an inventory-only placeholder, while preserving inventory-only hosts as non-runnable.
- Filtered model choices by the selected engine endpoint and stopped showing model IDs in engine labels.

## 20261110-1445

- Stacked the Run tests Target engine selector below Host with full-width fields on desktop and mobile screens.

## 20261110-1405

- Shipped the adapted discovery code's complete MIT notice and checksum alongside served agent binaries.

## 20261110-1404

- Displayed recorded model IDs in run lists, reports and comparisons when imported evidence has no known family.

## 20261110-1400

- Isolated the manual Hardware retry browser test from live resynchronisation and verified the Retry click makes a successful inventory request.

## 20261110-1347

- Rendered structured and string OS releases consistently in Hardware cards, details and run pages, preventing object labels and render errors.

## 20261110-1339

- Added bounded automatic engine discovery from installed services, native processes, local APIs and stopped containers, with availability in Hardware and Run tests.
- Connected usable discoveries to runner selection while preserving configured defaults, cold-start profiles, inventory-only intent and private credentials.
- Added upstream MIT attribution and discovery, security, runner and browser regressions.
- Refreshed the handoff for the resolved issues, reference recommendations and startup discovery limits.

## 20261110-1336

- Imported canonical LocalBench SMB and Local-Bench reference tasks with separate weighted scores, binary counts and recorded profile provenance.
- Added reference task recommendations with missing evidence, tied comparison groups and informational speed scoring alongside existing task tags.

## 20261110-1330

- Added a separate sandbox transport adapter for null or missing LocalBench SMB final replies, preserving the pinned upstream files and normal grading of empty responses.
- Rejected incomplete evaluator results and preserved existing output files on failure; documented adapter provenance and added focused transport and wrapper checks.

## 20261110-1328

- Loaded nested AI settings in the configuration form and assistant permission chooser, retaining saved key references during unrelated edits and requiring explicit removal.
- Kept AI key references out of responses and audit details, and prevented saving defaults after a failed settings load.

## 20261110-1326

- Bounded optional Docker discovery, including inherited output pipes, so remote Docker failures cannot indefinitely delay agent connection.

## 20261110-0918

- Aligned recovery form labels and inputs and kept nested settings within narrow screens.

## 20261110-0916

- Restored DIMM capacities and speeds reported as inventory strings in hardware cards and the popup while retaining numeric-field support.

## 20261110-0904

- Added shared Home Assistant connection and recovery defaults with validated per-host overrides, preserving existing host settings and dry-run behaviour.
- Kept Home Assistant access tokens in managed server secret files with write-only updates, protected rollback and safe switch/notification discovery.

## 20261110-0901

- Replaced repeated per-machine Home Assistant forms with one global connection, protected token entry and clearer notification choices.
- Added machine recovery overrides with explicit inheritance, reset controls and structured failure checks inside the hardware popup.

## 20261110-0858

- Opened host hardware and per-machine recovery settings in an accessible embedded popup, retaining Hardware beneath direct host links.
- Fixed blank hardware views caused by object-valued inventory fields and corrected reported DIMM capacities and speed units.

## 20261110-0856

- Added a protected persistent folder for Home Assistant tokens entered through the app and documented global recovery defaults with per-machine overrides.

## 20261110-0824

- Retained complete MIT attribution, identified the Python port in result provenance, and separated the active reference comparison from historical synthetic evidence.

## 20261110-0801

## 20261110-0754

- Kept hierarchy case identities unique when context caps lower a requested level, while recording both the requested and actual level.

## 20261110-0730

- Fixed Ask AI host listing to read online status from its supplied application state, avoiding an undefined-request error when hosts exist.

## 20261110-0717

- Fixed non-terminating refusal-case generation under context caps by bounding filler while retaining the policy, question and answer format; reject impossible caps promptly.

## 20261110-0712

- Added physical DIMM inventory through a shared Windows CIM collector for native Windows and WSL, with parser checks and real native Windows and WSL verification.
- Omitted null, empty and zero-capacity module records from Windows inventory; documented the default Windows mount required by the WSL fallback.

## 20261110-0709

- Added an authenticated Ask AI modes endpoint that applies the configured permission limit and the caller's role without exposing AI settings or secrets.

## 20261110-0704

- Replaced ambiguous instruction-hierarchy cases with explicit policy tables, a prompt-reading solver and exact winning-rule grading; added expiry, role, tie, missing-rule and duplicate-rule regression checks.

## 20261110-0010

- Added `docs/HANDOFF.md`: state, rollback, open work and lessons for the next engineer

## 20261109-2350

## 20261109-1900

## 20261109-2300

- Pillar extracts structured JSON from semi-structured text cards with mixed units (cm/inches), multiple objects per card, and noisy input

## 20261109-2250

- Ask AI: removed a legacy duplicate router (`ai.py`) that exposed chat, settings and confirm routes outside the `/api` prefix without ownership checks; confirm and cancel now work only for the person the assistant acted for, including for administrators (authentication-off development mode excepted)

## 20261109-2152

- Cleared earlier browser scenarios' jobs before the AI confirmation scenario, preserving the assertions that no job is queued before confirmation and exactly one job is queued afterwards

## 20261109-2151

- Isolated model-family filter test data from earlier end-to-end runs, retaining the exact filter and count assertions

## 20261109-2145

- Fixed `test_host_name_opens_detail_with_sections` failing when run after other browser tests: its host was named `detail-host`, a substring of the `ui-detail-host` card created by `test_browser.py` in the shared session database, so the `has_text` selectors matched two cards and Playwright's strict mode failed. The test host is now `hw-detail-host`; no assertions were changed

## 20261109-2116

- Corrected the stale no-engine assertion in `test_host_with_no_engines_shows_warning_and_disabled_run_button`: the 20261109-2230 change made "Run now" stay enabled without an engine (the job queues and the engine is read from the step parameters), so the browser test now asserts the button is enabled while still checking the warning appears

## 20261109-2355

- Restored the honest Docker limit on the host cards: an online host whose agent reports no Docker now shows "no Docker: no quality or agent tests" in its hardware summary, so the gap is stated rather than silent (the "Can run" line removed earlier stays removed). The web bundle was rebuilt

## 20261109-2102

- Removed the "Can run" capabilities line from the host cards on the Hardware page; the agent capabilities (with the Docker note) are shown on the host detail page under the agent section, keeping the cards to hardware summaries. The web bundle was rebuilt

## 20261109-2230

- Fixed plan steps never reordering in the built web bundle: Vite 8 bundled `@dnd-kit/core` twice (once for the page, once transitively via `@dnd-kit/sortable`), so `useSortable` read a different DndContext than the page rendered and the drag handles never received their keyboard or pointer listeners; `vite.config.ts` now aliases all four `@dnd-kit` packages to one copy each, like the existing react aliases
- Run tests: "Run now" is no longer disabled when the host has not reported an engine. The job is dispatched when the host is free and the engine is read from the step parameters then, and the missing-engine note still explains the gap. The web bundle was rebuilt

## 20261109-2130

- Fixed Ask AI replies never reaching the configured model: `/api/ai/chat` now posts to `{base_url}/v1/chat/completions` (matching the rest of the codebase) instead of `{base_url}/chat/completions`, steps returned by the model are surfaced in the chat response, and the Ask AI drawer now renders those steps in the collapsed "How I found this" section; the web bundle was rebuilt. The browser test helper `Configure_Ai` was also corrected to pass parameters as a psycopg tuple with `Jsonb` and `%s` placeholders

## 20261109-2058

- Fixed proposed AI write actions never reaching the drawer as pending cards: `/api/ai/chat` now reads the model's top-level `actions`, persists each one in `ai_actions` as pending (committed so the row survives the request), and returns them to the client; `ai_actions.user_id` is now nullable so anonymous mode (`RIGMETRIC_AUTH=off`) can hold pending actions; confirming a `queue_run` action resolves the host name to its id and turns `tests` into job `steps` before calling the queue endpoint, so exactly one job is created; the Ask AI drawer renders pending cards only from the live actions list (the source Confirm and Cancel update) instead of duplicating them on the message snapshot; the web bundle was rebuilt

## 20261109-2029

- Restored **People** as its own page and top-level navigation entry for administrators; folding it into the Settings tabs had hidden the link the documentation points people to. Settings now holds only the Watchdog and power and AI assistant tabs, `/users` redirects to `/people`, and the web bundle was rebuilt

## 20261109-2025

- Run tests: the missing-engine guard now only blocks "Run now"; a host that has not reported an engine can still have a once or cron schedule created, because the engine is read when the job runs. The web bundle was rebuilt

## 20261109-2001

- Fixed the Recommendations page crashing (`a.map is not a function`) because the `/api/dashboards/recommendations` response is an object with `results`; the page now reads `data.results` and the web bundle was rebuilt

## 20261109-1300

- Fixed `test_concurrency_shared_filter_and_tradeoff_exclusion`: added quality runs to test data (speed runs alone produce no points), changed dashboard to filter shared runs by `solo_only` instead of `include_shared`, and always compute `shared_excluded` count
- Fixed `test_mcp_answers_a_proxied_hostname_and_the_path_without_a_slash` and `test_download_404_path_traversal` (pre-existing)

## 20261109-1200

- Fixed the `app_settings` migration to use `CREATE TABLE IF NOT EXISTS` so it is idempotent and no longer fails with `DuplicateTable` when re-run

## 20261109-0020

- Documented running the agent in a container and its limits

## 20261109-0010

- Run tests: choose the engine endpoint and model from what the host's agent discovered; the agent honours `base_url` and `model` step params without editing its config

## 20261108-2330

- Agent discovery: finds models in several `model_paths` (GGUF files, safetensors folders), probes configured and common ports for OpenAI-compatible and Ollama endpoints, and lists engine containers in Docker. Reported as `catalog` in the host inventory

## 20261108-2230

- Fixed the Explore model picker losing its selection
- Added a light/dark theme toggle at the top right
- Recommendations: links open the actual run, the trade-off chart is merged in, and Scored/Unscored is explained
- Renamed Hosts to Inventory with Stability under it; Schedules moved to the top of Run tests

## 20261108-2110

- Fixed the MCP endpoint behind a proxy: it no longer rejects the public hostname with 421 (DNS rebinding check off; the endpoint needs a bearer token and refuses cookies) and now answers `/mcp` without a trailing slash

## 20261109-2200

- Removed the setup token: the first person to open a new server creates the administrator, once, and only while there are no accounts (concurrent attempts produce exactly one administrator). `RIGMETRIC_ADMIN_TOKEN` remains an optional emergency admin credential.

## 20261109-2130

- Sign-in and first-time setup pages: centred card with consistent stacked, full-width fields; the setup form now explains what the setup token is and why it exists. The same field layout now applies to the Account, People and Hosts forms. Checked at desktop and phone widths.

## 20261109-2030

- Fixed a flaky test found by continuous integration (host names built from reused object ids collided); the two account commits had failed CI for this reason.

## 20261109-1100

- Replaced the single shared access token with multi-user accounts, which the plan intended: individual sign-in (scrypt password hashes, 12-hour sliding sessions, rate-limited and uniform failures), three roles (viewer, operator, admin) enforced on every endpoint, first-time setup, forced password change for new or reset passwords, personal API tokens (shown once, stored hashed, revocable, die with a disabled account), user management with last-admin protection, an audit log, and who-started-it on plans, jobs and schedules. The web interface has a sign-in page, Account, People and Audit pages and hides controls by role. The MCP endpoint uses the same accounts, enforces the operator role for `queue_run` and attributes the run to the caller; browser cookies are not accepted there.
- Cross-site protection: browser changes need an `X-RigMetric-Client` header; the event stream starts only after sign-in. `python -m app.cli create-user` and `set-password` added. `RIGMETRIC_ADMIN_TOKEN` is now a setup and break-glass token; `RIGMETRIC_AUTH=off` disables sign-in for development.
- macOS agent: sensors through `powermetrics` (package power, die temperature, fan speed, clock) when sudo is available; an Intel Mac is no longer flagged as unified memory. Verified on a real MacBook Air (macOS 11.7): the agent built with Go 1.24 runs, a Go 1.27 build needs macOS 13 and does not.
- Tests: 58 pass, including 9 account tests (roles, lockout, CSRF, tokens, audit, concurrent MCP callers) and a browser test of setup, sign-in, roles and tokens.

## 20261109-0800

- Safety fix before the first real power cycle: the watchdog treated a missing agent as a dead machine, so a crashed agent on a healthy host would have lost its power. Cycling now needs an independent probe (`watchdog.probe`, for example the SSH port) that also fails; if the machine still answers, the outage is recorded with `host.agent_down_host_up` and power is left alone. Without a probe, cycling is blocked (`host.power_cycle_blocked`) unless `allow_agent_only` is set. Covered by tests with a live listener and a dead port.
- Verified on a real GPU server through a real Home Assistant plug: (1) the agent was stopped on a healthy machine and power was left alone; (2) the network was taken down so the machine looked dead to both the agent and the probe, the watchdog cycled the plug once, the machine rebooted (the previous boot ended unclean), the agent reconnected and the outage closed with one cycle recorded, and the probe correctly left the machine alone while it was booting.

## 20261109-0700

- Fixed a race found by the continuous integration run: two watchdog passes at once could open the same outage or cycle the same plug twice. Passes now take a database lock and the outage insert is idempotent, with a test that runs five passes at once.
- The agent counts Docker only when it runs Linux containers (a Windows machine in Windows-container mode no longer claims sandbox support), and the coding CLI tests are portable to macOS (BSD sed, symlinked temp paths). The macOS and Windows agent jobs pass on the real runners.

## 20261109-0630

- Verified on real hardware: Terminal-Bench 2.1 (3 of 3 tasks passed, with token counts) through real Harbor and a real model; the Windows agent natively on Windows 11 with an RTX 5080 (inventory, sensors, speed and load plan; decode 344 tokens/s against 347.8 from the Linux agent on the same engine); the Linux ARM64 agent and sandbox on a real GB10.
- Windows inventory now reports the operating system version and the board; macOS reports its version and model (not run on a Mac).
- An unsupported-step check in the end-to-end tests now uses Terminal-Bench on a host without Harbor, because every catalogue test is implemented.

## 20261109-0600

- Real runs on a GPU host: HumanEval+ (146 of 164, 89.0%), MBPP+ (114 of 150, 76.0%), HumanEval (150 of 164, 91.5%), GSM8K (97 of 100) and needle retrieval (12 of 12) with a real coding model through the agent, with no errors. HumanEval is above the stricter HumanEval+ as it must be.
- Added `agent.cli`: a real coding CLI (OpenCode) works on two built-in tasks in a throwaway workspace, then the result is graded by unit tests in the sandbox. Hidden tests exist only in memory until grading, the visible tests are restored (an agent that edits them is not credited), and the whole process tree is killed on timeout. Verified with the real model: both tasks passed.
- Quality grading now runs in up to four sandboxes at once while the next question is answered, with identical scores (a code set that took over 30 seconds a question now takes about one).
- Added the power control self-test (`POST /api/hosts/<id>/power/selftest`): toggles only the plug's LED switch and restores it, waiting for the plug to report the new state. Verified against a real Home Assistant; never switches power.
- Agent: runs on real ARM64 hardware (GB10: unified memory left unset, no CPU power on Arm, big.LITTLE cores listed together); the sandbox passes on ARM64; empty module lists are omitted instead of null; the CLI and Terminal-Bench steps stop whole process trees; a job whose Terminal-Bench or quality step produced nothing now fails instead of reporting done.
- Workspaces for coding CLIs are made under the agent's cache folder, not the system temp folder (OpenCode treats that as outside the project, and it is often memory-backed).

## 20261109-0430

- Verified on a real GPU host: the agent (Linux x64) ran a speed, context-ladder and concurrency plan against a real engine through an SSH tunnel and reported hardware (board, CPU, two GPUs with UUIDs, driver), sensor readings and per-request statistics. Decode speed measured 347.8 tokens/s for a model the original harness recorded at 345.9 tokens/s on the same GPU, and prompt lengths calibrated to within 2.3% of their targets.
- Small interface fixes: long values in the run facts wrap, and the latency histogram uses sensible bins for tiny runs.

## 20261109-0330

- Added the documentation in `docs/`: getting started, architecture, deployment, agent, tests and definitions, quality tests and the sandbox, Terminal-Bench, dashboards, live updates, scheduling, outages and power cycling, MCP, API, security, development and known limits.
- Added `scripts/Sync-Wiki.sh` for when a wiki exists. Until then, `docs/` is the documentation.

## 20261109-0230

- Added the Terminal-Bench step (`agent.terminalbench`), which drives the Harbor command: dataset `terminal-bench/terminal-bench-2-1` (89 tasks) by default, a custom OpenAI-compatible endpoint through Harbor's `--base-url`, one sample per task, and the pass rate stored as the `terminalbench` score. The engine URL must be given as seen from inside a container (`base_url`); the API key travels by environment variable, never on the command line.
- Verified against real Harbor 0.25.0 output with a small local task and its oracle agent. Not yet verified: a full Terminal-Bench run with a real model, which needs the endpoint reachable from task containers and several hours.

## 20261109-0100

- Added the quality tests to the agent: GSM8K, MMLU, HumanEval, HumanEval+, MBPP+ and needle retrieval, one run per set with every question streamed as it is graded. Subsets, prompts, request template, answer parsing and needle prompts reproduce the original Python harness exactly (the seeded `random.sample`, `choice` and `randint` are ported and checked against CPython output), so new and old results are comparable.
- Code answers are graded in a throwaway container with no network, a read-only filesystem, no capabilities and limits on memory, processes, CPU and time; the container is always removed. A sandbox problem is reported as an error, never counted as a wrong answer. The sandbox image (Python with numpy) is built on first use.
- HumanEval+ and MBPP+ come from the public EvalPlus datasets (v0.2.0 for MBPP+) and are cached after the first download; `datasets_url` allows an offline mirror.
- The quality score on the trade-off chart now averages per set across completed runs, then across sets, so one run per set works as well as old files holding several sets.
- GitHub Actions: tests on Linux, macOS and Windows, the server, web and browser tests against PostgreSQL, and a hygiene check; release workflow for agent binaries and the multi-arch image.

## 20261108-2230

- Added the web interface (React, TypeScript, Vite): quality against speed with the Pareto frontier, memory and time filters, headline cards and a table view; runs table with URL-based filters, sorting, CSV and JSON export and comparison; run report with the avg/min/max/p99/p90/p50/std table, histogram, hardware list and live telemetry; model exploration (speed against measured prompt length, hardware comparison); recommendations by task; hosts with live gauges and a maintenance switch; a test builder with drag-to-order (pointer and keyboard) that runs now or on a once or cron schedule; schedules and job queue; stability and outages.
- Live updates: one event stream, refreshes on every connection so nothing is missed, a Live and Pause control, new dots highlighted rather than moved, the page and its filters never reset.
- Added the Docker image (Debian trixie slim, non-root, health check) and a compose stack with PostgreSQL 17; added `python -m app.cli` (migrate, import with an optional family map, create-host).
- Importer: non-result files that look like quality files are kept as evidence, partial saved quality runs are marked interrupted and not scored, and older quality files can be mapped to a model family.
- Fixed from testing: compare view highlighted a winner when no data existed; checkboxes now respond immediately; graceful shutdown no longer waits forever on open event streams.
- 43 server tests (including 17 real-browser tests) pass.

## 20261108-1900

- Added the MCP endpoint at `/mcp` (streamable HTTP, same bearer token): filter options, run listing, run reports, comparisons, trade-off, hosts, jobs, tests, recommendations and stability; queueing a run is off unless `RIGMETRIC_MCP_ALLOW_WRITE=1`.
- Added the Go agent: configuration, hardware inventory (GPUs, CPU, memory, board, DIMMs, Docker), telemetry (nvidia-smi, Linux RAPL, hwmon, CPU clock, free memory; unreadable values are omitted, never zero), an outbound WebSocket link with reconnect and a disk spool that replays results in order, and the runner (short-prompt speed, context ladder with prompt-length calibration and a cache-defeating random prefix, concurrency sweep, request rate, cold start through engine start and stop commands). Unsupported steps fail the job with the reason.
- Streaming measurements use the AIPerf definitions (time to first token, time to second token, inter-token latency, request latency) and the server's own timings when it sends them.
- End-to-end tests run the real agent binary against the real server and a fake engine, including a killed agent whose job is marked interrupted and resumed from the unfinished step.

## 20261108-1700

- Added the REST API (runs with filters, sorting and CSV/JSON export; run reports with the avg/min/max/p99/p90/p50/std table; comparisons; hosts, plans, jobs and schedules; the test catalogue including HumanEval+, MBPP+ and Terminal-Bench), and the dashboard calculations (quality against speed with Pareto frontier, headline cards and unscored models kept separate; context scaling; hardware comparison; recommendations by task; stability and outages).
- Added the agent WebSocket protocol (outbound connection, per-host token, run and sample streaming, telemetry, job progress), the scheduler (on-demand and scheduled jobs, one job per host, waiting reasons, missed and run-late schedules) and the watchdog (outage history, Home Assistant power cycling that is off unless enabled, dry run, cycle limits, maintenance switch, token never stored in the database).
- Interrupted jobs are marked and resumed from the unfinished step with a retry limit. Live events carry catch-up after a dropped connection.
- 20 server tests pass against PostgreSQL 17.

## 20261108-1520

- Created the repository with the server skeleton: PostgreSQL schema (hosts, runs, samples, quality scores, telemetry, events, jobs, schedules, outages, evidence), forward-only migrations, summary statistics (avg, min, max, p99, p90, p50, std), live event hub (NOTIFY and server-sent events with catch-up) and an importer for the original result files.
- Imported the existing 3,898 results (3,751 speed, 51 quality and 96 agent runs, 11,328 request samples) with no failures; 8,009 other files were kept as evidence.
