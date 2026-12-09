# FrontierHarness evaluation

Decision record for the todo item "Evaluate FrontierHarness for RigMetric", 8 December 2026.

## Decision

Do not integrate FrontierHarness. Keep running RigMetric's own tests. Revisit only if RigMetric's goal changes from comparing models, engines and machines to comparing coding-agent harnesses.

## What it is

FrontierHarness Eval is a benchmark run by Runta that compares **coding-agent harnesses** (Codex CLI, Claude Code, OpenCode, Pi and others), not models or hardware. Each harness drives the same model on the same command-line tasks, and the result is pass rate, estimated cost per pass, cache hit rate and time per pass for each harness and model.

| Item           | Full benchmark (Eval v1.1)                                                                                  | Arena (Lite v1.0.0)                                   |
| -------------- | ----------------------------------------------------------------------------------------------------------- | ----------------------------------------------------- |
| Tasks          | 62, all Terminal-Bench packages in one Harbor dataset                                                       | 25, a subset of the 62                                |
| Models         | GLM-5.3, GLM-5.3-Flash, DeepSeek-V4.1-Flash-1017, Muse Spark Open, Kimi-K3, served by Baseten               | The same five, plus models that come with submissions |
| Attempts       | 4 per task                                                                                                  | 4 per task                                            |
| Model settings | Effort `max`, up to 131,072 output tokens per request                                                       | The same                                              |
| Sandbox        | A new Runta runtime per trial: 1 to 4 vCPU, 2 to 8 GB memory, 32 GB disk, 15-minute to 8-hour agent timeout | The same                                              |
| Scoring        | Verifier passes over scored attempts; infrastructure errors are rerun, not scored; reward hacking is a fail | The same                                              |
| Cost           | List price times reported tokens (an estimate, not billed spend)                                            | The same                                              |

Sources:

- [frontier-harness-eval/eval](https://github.com/frontier-harness-eval/eval) README, `datasets/dataset.toml` and `pyproject.toml`.
- [frontier-harness-eval/arena](https://github.com/frontier-harness-eval/arena) README.
- The Arena participate page, [arena.frontierharness.org/participate](https://arena.frontierharness.org/participate/), read from its script `src/participate.js` and its data file `data/lite.json`.
- The [`@frontierharness/eval`](https://www.npmjs.com/package/@frontierharness/eval) npm package (version 0.0.2), an installer that sets up the benchmark workspace and an agent skill that drives the run.

## How to take part

Two routes are documented:

1. **Arena submission.** Create an evaluation in Runta Evaluations, choose the Harbor dataset `frontier-harness-eval/frontier-harness-eval-lite`, a model provider and model, and either a built-in harness or a custom Python agent. Run a smoke evaluation, then the full set, enable the public dashboard link and submit it with the harness name, version and model as a GitHub issue or pull request in the Arena repository.
2. **Self-run with Harbor.** Install `uv`, `harbor[runta]` and the Runta CLI, sign in with `runta login`, then run `harbor run -d frontier-harness-eval/frontier-harness-eval@v1.1.0 -a <agent> -e runta`. The full 22-configuration suite needs a Runta model provider ID for Baseten.

Requirements found:

- A Runta account (both routes use Runta runtimes and its model proxy). One Arena submission ran with the Harbor CLI and a different provider instead, and was accepted and marked as such.
- Access to one of the five published models at effort `max` for a result to be comparable with the leaderboard.
- Python 3.14 and `harbor[runta]` 0.24.0 or later for the repository's suite launcher.
- Hardware: none on the participant's side; the sandbox and model both run remotely.

## Fit with RigMetric

| Question                | FrontierHarness                                                   | RigMetric                                                                             |
| ----------------------- | ----------------------------------------------------------------- | ------------------------------------------------------------------------------------- |
| What is compared        | Harnesses, with the model fixed                                   | Models, engines and machines, with the test fixed                                     |
| Where the model runs    | A hosted provider (Baseten through Runta)                         | Local engines on the machine under test                                               |
| Hardware speed          | Not measured; time per pass includes sandbox and provider latency | Measured with a fixed output length on one machine                                    |
| Questions               | Public Terminal-Bench tasks                                       | Generated sets, frozen and versioned, plus six pinned public benchmarks for finalists |
| Comparable result needs | One of five specific hosted models at `max` effort                | The same test version on the same machine                                             |

Technically, Harbor can run the same 62 tasks against a local OpenAI-compatible engine: it has local sandboxes such as Docker ([pre-integrated sandboxes](https://docs.harborframework.com/sandboxes/pre-integrated-sandboxes.md)) and a `--base-url` option for the model endpoint ([agent auth resolution](https://docs.harborframework.com/agents/agent-auth-resolution.md)). The result would not be comparable with the FrontierHarness leaderboard, because the model, effort and sandbox rules differ.

That run would also be Terminal-Bench through Harbor, which RigMetric removed on 27 November 2026 (see `CHANGELOG.md` and [the measurement plan](plan-measurement-accuracy.md#tests-dropped)): the tasks are public, there are too few to separate models, and agent runs are long. FrontierHarness does not change those reasons; its 62 tasks are all Terminal-Bench packages.

## Cost to integrate

- Bring back a Harbor runner on the agent (removed with the Harbor sidecar), with Docker access on each GPU machine, and a new catalogue entry, grading and validity rules.
- Long runs: the published time per pass is about 20 minutes to over an hour per task and harness, with agent timeouts up to 8 hours. Four attempts over 62 tasks is 248 agent runs per model.
- Context: the leaderboard settings allow 131,072 output tokens per request. Many local engines run with much smaller context windows, so cut-off replies would make runs invalid under RigMetric's rules or measure the engine's limit rather than the model.
- Submitting to the Arena adds a Runta account and a hosted model, which RigMetric does not use.

## Still unconfirmed

- The page linked from the todo item, [frontierharness.org/evaluate-your-own-harness](https://frontierharness.org/evaluate-your-own-harness/), is a JavaScript application and returned only its navigation and a "sample data" badge when fetched. The procedure above comes from the repository README, which says it is taken from frontierharness.org. Open the page in a browser if its wording matters.
- Licence: neither GitHub repository declares a licence, and the licence of each task package was not checked.
- Runta pricing and whether a free tier covers a smoke run.
- Whether the Arena accepts a run on a locally served model; the one accepted run through a private endpoint is labelled as unverifiable.
