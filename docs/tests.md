# Tests

A plan is an ordered list of tests. Choose them on **Run tests**, drag them (or use the arrows) into order, edit their parameters as JSON and run them now or on a schedule. The page warns when a step needs a capability the host lacks.

## Catalogue

| Test                   | Measures                                                        | Needs                                                                |
| ---------------------- | --------------------------------------------------------------- | -------------------------------------------------------------------- |
| `speed.short`          | Prompt processing and fixed-length generation on a short prompt | Endpoint                                                             |
| `speed.context`        | Speed and time to first token at increasing prompt lengths      | Endpoint                                                             |
| `speed.multi`          | Short-prompt speed with several models running at once          | Endpoint, multiple targets                                           |
| `load.concurrency`     | Per-user and total throughput with simultaneous requests        | Endpoint                                                             |
| `load.coldstart`       | Time to readiness and the first request after an engine restart | Endpoint, start/stop commands                                        |
| `quality.tools`        | Tool choice, arguments, parallel calls and when to make no call | Endpoint with tool calls                                             |
| `quality.instructions` | Writing with checkable constraints                              | Endpoint                                                             |
| `quality.coding`       | Python functions graded by hidden tests                         | Endpoint, Docker                                                     |
| `quality.reasoning`    | Word problems and logic puzzles                                 | Endpoint                                                             |
| `quality.longcontext`  | Combining facts from invented long documents                    | Endpoint, 15,360 tokens with thinking off or 24,576 with thinking on |
| `quality.needle`       | Retrieving exact codes from prompts of about 32,000 tokens      | Endpoint, 40,960 tokens with thinking off or 49,152 with thinking on |

The **Public benchmarks** group is for finalists. It contains **MMLU-Pro (10% sample, 1,203 of 12,032 questions; scores within about 3 points of the full set)**, GPQA Diamond, IFEval, HumanEval+, MBPP+ and BFCL non-live. Add its tests individually. Set `"sample": "full"` to run all 12,032 MMLU-Pro questions with a separate method ID. The other benchmarks default to their full official sets. All default to thinking off. Use `size` only for smoke tests. IFEval, EvalPlus and BFCL need Docker, GPQA needs an authorised `HF_TOKEN`, and BFCL needs native tool calls.

See [quality tests](quality-tests.md) for question counts, reply budgets and validity checks. A failed step is recorded with its reason and the remaining steps still run.

## Speed

`speed.short` defaults to a 256-token prompt target, 256 output tokens, one warm-up and three measured requests. `speed.context` defaults to prompt targets of 2,000, 8,000, 16,000 and 32,000 tokens, with 128 output tokens, one warm-up and one measured request per target. `speed.multi` records each target under shared load.

Speed uses a long-form prompt to sustain generation and sends `ignore_eos` to local engines. A run is invalid if any successful measured sample lacks an engine-reported token count or differs from the requested length. Speed verdicts require the same hardware, speed test and prompt and output targets. Shared load is recorded so it can be distinguished from solo results. The trade-off chart defaults to solo measurements.

## Definitions

Latency measurements follow the AIPerf definitions.

| Metric                            | Meaning                                                                        |
| --------------------------------- | ------------------------------------------------------------------------------ |
| Time to first token               | Request start to the first streamed token of any kind                          |
| Time to second token              | Request start to the second streamed token                                     |
| Request latency                   | Request start to the last token                                                |
| Inter-token latency               | Time from first to last token divided by output tokens minus one               |
| Output tokens per second per user | Output tokens after the first, divided by the time from first to last token    |
| Prompt processing rate            | Prompt tokens divided by time to first token                                   |
| Input and output length           | Token counts reported by the server, with stream chunks as the output fallback |

Rates come from the stream (`extra.rates_source`). Server-reported rates, when available, are stored as `extra.server_prefill_tps` and `extra.server_decode_tps`. For thinking models, `ttfot_ms` records time to the first answer token.

The report shows avg, min, max, p99, p90, p50 and sample standard deviation. Warm-ups and failed requests are recorded separately from the measured statistics.

## Prompt length

The speed tests and concurrency sweep calibrate prompts against the server's token counts. The calibration makes up to four one-token requests, aiming within 3% of the target. Each measured request uses a random prefix to avoid a prompt cache hit. The run records measured lengths and flags estimated prompt counts with `prompt_tokens_estimated`.
