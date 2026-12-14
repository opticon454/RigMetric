# Plan: consistent and reliable model comparisons

Goal: every model gets the same tests under the same conditions, a result counts only when the test worked, and every comparison says how sure it is. A test that cannot meet this is dropped. The tests are static and general: one fixed question set per test, the same for every model and engine, and not tailored to any particular use (owner, 26 November 2026). Existing tests and results can be reset.

## Status

The plan is complete. All ten pull requests below have shipped on `main`, including the generated tests, generator self-tests, fake-engine suite and reference model check. The owner also approved the pinned [public benchmarks](quality-tests.md#public-benchmarks) for finalists, with separate standings.

The template check now compares the engine's rendering with the model's official chat template, where the engine shares both, as described in [quality tests](quality-tests.md#template-check-and-thinking).

## Why

A review of a real campaign (about 1,600 runs) found results that measured the harness, not the model: replies cut off by tight token limits scored as wrong (one model scored 0 of 200 on one engine and 126 of 200 on another with the same file), test tools running with different settings per engine, subsets that were the first N questions instead of a fair sample, a speed test that measured 10 to 26 tokens, and rankings that mixed different tests and methods. Fixed public question sets can also be in a model's training data, so their scores can reflect memory rather than ability.

## Tests kept

Every quality test is a fixed question set, generated once from a published seed by a generator that computes the right answers in code, then frozen and versioned. The answer keys cannot be wrong, and because the questions are new rather than taken from a well-known public benchmark, they are not in any model's training data. Every model and engine answers the identical questions on every run. Quality results can be compared over time within the same machine and test version. If a set is ever suspected to have leaked into training data, a new version is generated from a new seed and compared only within itself. The seeded needle generator in `agent/internal/quality` is the pattern.

| Test                  | Measures                                                         | Graded by                                        |
| --------------------- | ---------------------------------------------------------------- | ------------------------------------------------ |
| Tool calling          | Choosing and filling the right tool call, or making no call      | Exact call and argument match                    |
| Instruction following | Meeting checkable constraints (length, lists, keywords, formats) | Code checks each constraint                      |
| Coding                | Writing functions from a specification                           | Hidden tests in the sandbox                      |
| Reasoning             | Word problems and logic puzzles with one right answer            | Exact answer                                     |
| Long context          | Finding and combining facts in long invented documents           | Exact answer                                     |
| Speed                 | Generation and prompt speed on this machine                      | Fixed output length, the same timing method      |

## Tests dropped

- MMLU, HumanEval, HumanEval+, MBPP+, GSM8K and the needle test, and the lm-eval and Inspect adapters with the public sets they run (IFEval, BFCL, GPQA, BBH): fixed public questions. The generated tests above replace them.
- General knowledge: it cannot be generated, so it is not measured.
- Terminal-Bench and `agent.cli`: public or too few tasks to compare models.
- `load.rate`: it showed nothing the speed test does not.

The code stays in Git history.

## Same conditions for every model

- The same fixed questions, the same number of questions, the same request settings and the same token limits, for every model and engine.
- Thinking off and deterministic (temperature 0, fixed seed). A model that cannot switch thinking off is tested with thinking on using its own published settings, and compared only with other thinking-on results.
- Before testing, a template check confirms the engine formats conversations the way the model expects: the engine's rendering is compared with the model's official chat template where the engine exposes it, and short behaviour probes (a system instruction, an earlier turn, a tool round trip, the thinking switch) run everywhere.
- Speed uses a fixed output length and one timing method, and is compared only between runs on the same hardware.

## A result counts only when the test worked

- An unreadable answer or a reply cut off at the output token limit counts as a wrong answer in generated tests. Invalid runs include template-check failures, generated sets with zero answers, quality sets with more than 2% request failures, and speed runs with shorter samples than requested. A thinking-off quality set is unsupported if more than 5% of its replies contain reasoning. Only complete runs are ranked.
- When an engine cannot do something (read a model's tool calls, switch thinking off), the result is "unsupported on this engine", never 0.
- The score is correct answers over answered questions, with errors and cut-off replies shown beside it.
- A failed step is recorded and the job carries on with the next one.

## Comparisons

- The owner decided on 1 December 2026 that quality results from different machines are incomparable, even when both machines pass their reference checks. Standings, paired verdicts, recommendations, leaders and trade-off charts use one machine at a time. Trade-off points pair quality and speed from that machine.
- Within each machine, only quality results from the same test version and thinking mode are compared. The test version is a hash of the test's code and settings, so it changes automatically when the test changes.
- Models are compared question by question on the same questions. On the campaign's stored results this separated more models with no extra runs: 55% to 62% of pairs on HumanEval+, and 37% to 49% on MMLU.
- Every comparison ends as better, equivalent, or too close to call at this size. Equivalent means the odds of a correct answer are within a ratio of 0.8 to 1.25 (about 2 points either way around 90%); for speed, within 10%.
- Sizes are fixed so every model gets the same: 100 questions per test in the screen (separates gaps of about 11 points) and 500 for the finalists (about 5 points).

## Keeping it reliable

- Each generator tests itself before it runs: reference answers pass, wrong answers fail, and every question has exactly one right answer.
- In CI, fake engines that fail in each known way (cut-off replies, reasoning while thinking is off, failed requests, broken tool calls, short speed output, a wrong template) must each produce an invalid run with the right reason, never a score.
- On each machine, a small reference model with known results runs after every update. If it does not match, that machine's results are held back until it does.

## Existing results

All quality results so far come from the dropped tests, so the test results are reset: the old ones are kept as a legacy archive and never ranked, and every model is re-tested on the new sets. Speed is re-measured with the fixed-length test.

## Pull requests

All shipped.

1. Validity, the scoring rule, the test version, unsupported results and carrying on after a failed step.
2. Remove the dropped tests and archive their results.
3. Same request settings, thinking handling and the template check.
4. Comparisons: question by question, the three verdicts, like with like, in the server and web.
5. Tool calling.
6. Instruction following.
7. Coding.
8. Reasoning and long context.
9. Speed and hardware.
10. Generator self-tests, the fake-engine suite and the reference model check.

## Rollout

Agents change only when an administrator requests an update for a host, so server changes can ship first and agent updates wait until no campaign is running.
