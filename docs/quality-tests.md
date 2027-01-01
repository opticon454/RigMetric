# Quality tests

RigMetric generates six fixed question sets and computes the reference answers in code using the published seed `20261127`. Every set self-tests before the model sees its questions. Reference answers must pass and deliberately wrong answers must fail.

Generated tests use shared request settings and validity checks. Public benchmarks are available for finalists and have their own Standings group.

## Sets and reply budgets

The screen runs the first 100 questions in each set. Finalists run 500, starting with the same 100. The `size` parameter accepts 1 to 500 for smaller checks and defaults to 100. Budgets are per reply in tokens and include reasoning when thinking is on.

| Test                   | Screen | Finalists | Thinking off | Thinking on |
| ---------------------- | ------ | --------- | ------------ | ----------- |
| `quality.tools`        | 100    | 500       | 1,024        | 16,384      |
| `quality.instructions` | 100    | 500       | 1,024        | 16,384      |
| `quality.coding`       | 100    | 500       | 4,096        | 16,384      |
| `quality.reasoning`    | 100    | 500       | 4,096        | 16,384      |
| `quality.longcontext`  | 100    | 500       | 4,096        | 12,288      |
| `quality.needle`       | 100    | 500       | 4,096        | 12,288      |

- **Tool calling** measures tool selection and argument extraction. It generates requests for actions such as weather lookup, travel searches, currency conversion and bookings, plus parallel calls and requests that need no tool. The grader matches the exact calls and arguments after normalising values. Parallel calls may arrive in any order. A no-call request passes with a non-empty text reply and no calls.
- **Instruction following** measures compliance with checkable writing constraints. Prompts combine requirements such as word limits, paragraph or bullet counts, required or forbidden words, capitalisation, and JSON or other formatting. The reply must pass every constraint in code.
- **Coding** measures whether a Python function implements a written specification. Each prompt composes list or string operations, sometimes followed by a reduction, and gives a worked example. The grader runs the function against hidden cases with computed outputs in the offline sandbox.
- **Reasoning** measures multistep arithmetic and logic. Generated questions include money, rates, calendar arithmetic, counting, ordering and truth-teller puzzles with one correct answer. The grader reads the final `Answer:` field or a bare number or single named option.
- **Long context** measures retrieval and combination of facts from invented documents of about 7,000 words. Membership records are scattered through meeting notes. Questions compare dates or project counts, total projects, count members or link a joining year to a town. The grader reads and checks the final answer as for reasoning. The test needs 15,360 tokens of context with thinking off and 24,576 with thinking on.
- **Long-context needle** measures exact retrieval from generated meeting notes of about 29,000 words. Each document has five distinct seven-digit inventory codes, with one code at a seeded position in each fifth of the paragraphs. The five questions share the document and each asks for one cabinet's code. Prompts are about 32,000 tokens, depending on the model's tokeniser. The test needs 40,960 tokens of context with thinking off and 49,152 with thinking on. The run report's raw requests show the code's depth as a percentage of the document and whether the answer was correct. Results from the earlier needle test stay in the [legacy archive](dashboards.md#legacy-results).

## Template check and thinking

The agent runs probes before the benchmark questions and reuses them for the same model and engine target in the job. It first checks the thinking switch and selects a mode. Where the engine exposes `/apply-template`, the agent checks that the rendered prompt retains the probe messages in order. When the engine also shares the model's chat template (llama.cpp's `/props`) and the host has Docker, the agent renders the same conversation with that template in the offline sandbox. Both renderers receive the selected mode through `chat_template_kwargs.enable_thinking`. The prompts must match exactly after stripping BOS and EOS tokens at the ends, which engines can add during tokenisation. If the template injects a calendar date, the reference can use the engine’s date to compare the rest of the prompt byte for byte. The model then receives probes for the system message, prior turn and tool round trip. A template that refuses the probe conversation, for example because it disallows system messages, is recorded as unchecked.

A failed thinking-switch request, system-message, earlier-turn or rendering check makes the run invalid before any benchmark question. When a system-message or earlier-turn reply misses the original word, the agent tries an alternate prompt with the word supplied in the same role or earlier turn. The control accepts a single final answer in common formats, including a boxed answer. Request errors and rendering mismatches still fail preflight. A failed tool round trip makes `quality.tools` and `quality.bfcl` unsupported. Tests that require a scoring sandbox report unsupported on hosts without usable Docker.

The default `off` mode requests greedy decoding with seed `20261127`. Thinking `on` leaves sampling to the engine, which should be configured with the model's published settings. If an off probe detects reasoning, generated tests switch to thinking on and public tests report unsupported. A short probe that reaches its token limit gets one retry with a larger budget. The system-message and earlier-turn probes check the final reply after any reasoning. Results in thinking-on mode are compared only with other thinking-on runs. Cloud adapters can omit unsupported request fields. See [cloud providers](cloud-providers.md).

## Scoring and validity

The score is correct answers divided by answered questions, with a 95% Wilson interval. Failed requests and sandbox infrastructure errors are reported separately. A leading `<think>` block is removed before grading. The grader also reads the text after an unmatched `</think>`, a North end-of-thinking marker or a marked analysis-to-final channel transition. Text before the closing marker counts as reasoning. An empty or stray leading closing marker does not count as reasoning. Runs whose marking or reasoning detection changes use a separate method ID.

An interrupted live run reports the questions attempted and answered, with the requested set size recorded separately when available. The partial run has no percentage score.

Generated tests count an unreadable answer or a reply cut off at the output token limit as wrong. Both counts accompany the score and can overlap. The reply budgets above apply. A run is invalid if more than 2% of requests fail. A generated set with zero answered questions cannot count, and a generated run where every request fails is recorded as failed. A thinking-off run is unsupported above 5% of answered replies containing reasoning. Invalid and unsupported results are excluded from rankings.

Long context and long-context needle report unsupported when the declared context is too small for the prompt and reply budget. A public run can also be unsupported if the engine's tokeniser shows that a prompt cannot fit. RigMetric uses the configured profile's context or the serving limit reported by the engine. It also recognises context rejections from engines without context metadata.

A graded run records its `method_id`, a hash of the set, the generated questions, the request template and the quality code, including the sandbox Dockerfile. Different sizes and thinking modes have different method IDs. Comparisons require the same method ID. See [dashboards](dashboards.md).

Questions are sent to the model one at a time. Coding grades replies in up to four concurrent sandboxes by default (`grade_workers`). A failed step is recorded and the job continues with the next step.

### Rescoring generated sets from v1.1

On the release checkout, generate the method map for the question counts in your database. The command defaults to 100 and 500. The PostgreSQL backup must cover the runs, scores and per-question samples.

```bash
cd agent
go run ./cmd/Get-QualityMethods 100 500 > Get-QualityMethods.json
cd ..
docker compose -f deploy/docker-compose.yml exec -T server python -m app.Invoke_QualityRescore < agent/Get-QualityMethods.json
```

Review the dry-run JSON and pass `--apply` to write the results in one transaction. Run the command again after older agents finish their active jobs to pick up late results. Use `--include-compatible-development` on the method command for pre-release development results with the matching questions, request template and per-question grader. Originals are retained under `summary.quality_rescore` on the same run ID. The sample's `original_correct` records any changed per-question grade. The report identifies runs with missing or inconsistent evidence for follow-up.

### Correct archived scores

Build the archive replayer from the agent source. From the server folder, run the correction against the configured database.

```bash
cd agent
go build -o /path/to/Get-QualityReplay ./cmd/Get-QualityReplay
cd ../server
python -m app.Invoke_QualityRescore --thinking-markers --replayer /path/to/Get-QualityReplay
```

The command previews the old and proposed scores for each run by default. Add `--apply` to save them. The run retains the original score, status and the reason for the correction. Use `--revert` to preview restoring those scores and `--revert --apply` to restore them. Repeat `--run-id` to limit either operation.

The replayer verifies the saved question hash. It marks archived generated text and tool tests using the agent's existing graders. Set `--dataset-cache` to an existing cache of the pinned datasets for MMLU-Pro or IFEval. For IFEval, also set `--ifeval-python` to a trusted Python environment with the official IFEval scorer, its dependencies and tokenizer data from the grader image. The replayer uses the local dataset cache without downloading questions. It leaves code tests, redacted tests and unreproducible scores alone, and lists clipped replies whose marks it skipped. A corrected run keeps its method ID, because only the mark changes. Exclude a run from comparisons when many of its skipped replies were marked wrong. When clipped text makes the MMLU-Pro guess sequence uncertain, the original score is kept.

## The sandbox

The coding grader runs Python in a throwaway container with no network, a read-only root filesystem, all capabilities dropped, no new privileges, a non-root user, 512 MB of memory, 64 processes, one CPU and a 60-second limit. The agent removes the container after grading, including after a timeout. Building the Python 3.13 image on first use needs network access for the base image, pinned Python libraries and official scorers.


## Public benchmarks

> Public set: the questions are published, so they may be in a model's training data. Compare with published scores that state the same method.

Run these tests on finalists. MMLU-Pro defaults to a fixed sample. The other benchmarks default to every question at the pinned revision. An optional `size` runs a prefix for smoke testing, with a different method ID. Smoke results remain in Runs. The public Standings group ranks runs at the complete size for their selected method and thinking mode. The trade-off composite and task recommendations use generated tests.

Public benchmarks grade cut-off and unreadable replies as wrong, subject to the upstream rule described for MMLU-Pro below. Standings, Run Detail, Compare and MCP show both counts with the score. The request failure threshold, thinking-mode check and template check still apply.

- **MMLU-Pro (10% sample, 1,203 of 12,032 questions; scores within about 3 points of the full set)** (`quality.mmlupro`). [TIGER-Lab/MMLU-Pro](https://huggingface.co/datasets/TIGER-Lab/MMLU-Pro/tree/b189ec765aa7ed75c8acfea42df31fdae71f97be), MIT. [Official API evaluator](https://github.com/TIGER-AI-Lab/MMLU-Pro/blob/f418b116db00b065c2aea046518d8fcf74d39872/evaluate_from_api.py). The fixed draw uses seed `20261127` and rounds 10% of each of the 14 categories to the nearest question. About three percentage points is the estimated 95% sampling margin. Set `"sample": "full"` to run the 12,032 questions under a separate method ID. Both modes use five worked examples from the same category, official letter extraction and accuracy. Unreadable answers use the upstream guessing rule, seeded with 12345, and are still included in the unreadable count, even if the reply was cut off.
- **GPQA Diamond (`quality.gpqa`, 198).** [Idavidrein/gpqa](https://huggingface.co/datasets/Idavidrein/gpqa/tree/83022cefff930aea54f654c0b282e74b9eeda5c6), CC BY 4.0. One-request zero-shot chain of thought adapted from the [official baseline prompt](https://github.com/idavidrein/gpqa/blob/56686c06f5e19865c153de0fdb11be3890014df7/baselines/utils.py). Each row uses the published RigMetric seed plus its row index to shuffle choices. Accuracy uses the [baseline extractor](https://github.com/idavidrein/gpqa/blob/56686c06f5e19865c153de0fdb11be3890014df7/baselines/closed_book.py).
- **IFEval (`quality.ifeval`, 541).** [google/IFEval](https://huggingface.co/datasets/google/IFEval/tree/966cd89545d6b6acfd7638bc708b98261ca58e84), Apache 2.0. The original user prompts. The [official checkers](https://github.com/google-research/google-research/tree/e6890f85757dd84e27ca6df2dd30651dafad28e0/instruction_following_eval) report prompt- and instruction-level accuracy in strict and loose modes. Prompt-level strict is the headline.
- **HumanEval+ (`quality.humanevalplus`, 164).** [HumanEvalPlus v0.1.10](https://github.com/evalplus/humanevalplus_release/releases/tag/v0.1.10), Apache 2.0. The [EvalPlus 0.3.1](https://github.com/evalplus/evalplus/tree/v0.3.1) OpenAI chat prompt. Its sandboxed evaluator checks the base and plus inputs against canonical outputs, with greedy pass@1 by default. Passing both suites is the headline.
- **MBPP+ (`quality.mbppplus`, 378).** [MbppPlus v0.2.0](https://github.com/evalplus/mbppplus_release/releases/tag/v0.2.0), Apache 2.0. Uses the same EvalPlus chat prompt and base/plus evaluation, including official MBPP input deserialisation and output rules.
- **BFCL non-live (`quality.bfcl`, 1,390).** [BFCL v4 data](https://github.com/ShishirPatil/gorilla/tree/6ea57973c7a6097fd7c5915698c54c17c5b1b6c8/berkeley-function-call-leaderboard/bfcl_eval/data), Apache 2.0. Native OpenAI-format tools with the official schema conversion and offline AST checker. Scores simple (Python, Java and JavaScript), multiple, parallel, parallel multiple and irrelevance. The headline averages the four AST categories, matching the leaderboard's non-live AST aggregate. Irrelevance is reported separately, and the three simple language scores have equal weight.

The revision is the commit in each source link or the release version shown. The agent records it as `dataset_revision` and includes it in the method ID. It downloads pinned files into its cache and validates the full row counts before making model requests. MMLU-Pro uses `parquet-go` v0.25.1 to read the official files without requiring Docker. IFEval, EvalPlus and BFCL run with the offline scoring sandbox. EvalPlus keeps prompt helpers and accepts Python, Python 3, `py` and unlabelled fenced solutions.

For GPQA, accept the terms on its dataset page using the Hugging Face account that owns the token, then set `HF_TOKEN` in the agent service environment. A missing or unauthorised token gives an unsupported run. The token is used for Hugging Face downloads, and GPQA replies are kept out of RigMetric sample records because they may repeat the questions.
