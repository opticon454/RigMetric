# Dashboards

## Quality against speed

Each marker represents one or more speed runs for the same model and quantisation on one machine. Directly scored runs share a dot only if every pair differs by at most 5% of the lower value for both tokens per second and setup quality. The dot uses the median speed across its runs and the median quality across its GPU setups. Hover over or focus a dot to see each setup's own median speed, quality and run count.

The Machine selector defaults to the machine with the most eligible quality results. The horizontal axis is tokens per second on a log scale and the vertical axis is quality. Dot size is the number of runs. The green line joins the best directly scored results (the Pareto frontier), numbered from the fastest. The shaded area is slower than you can comfortably read (20 tokens per second by default).

- **Memory chips** filter by the memory the model used. GPUs with discrete memory count their VRAM; machines with unified memory report none and fall under unknown.
- **Time chips** show all results or the last 30 days.
- **Cards** under the chart give the best quality at 20 and at 50 tokens per second or more, and the fastest model with quality 80 or more.
- **Show as table** lists the plotted values and their GPU setups, for screen readers and for copying.
- Filters are in the address, so a view can be shared.
- Select a dot with a click, Enter or Space. A single-run dot opens the run directly. A dot with several runs opens a picker with each run's GPU setup and speed. Choose a run or press Escape to return to the chart. The table offers the same run links and picker.

### What quality means here

Quality is the mean percentage across the selected generated sets. Within each set, scores are averaged across eligible runs for the same model, quantisation and recorded GPU setup on the same machine. A setup needs scores on at least two sets by default. When the engines differ, the tooltip and table identify which engines produced the quality results.

Each set uses one test version (`method_id`) in the selected thinking mode. The version with the most eligible results is used, with the newest result breaking a tie. Trade-off defaults to thinking off, as do the task recommendations and leaders. Invalid, unsupported and interrupted runs are excluded.

A diamond shows related quality for the same model and quantisation on a different GPU setup on that machine. It uses the same test versions, thinking mode and minimum number of sets as a direct score. If several GPU setups qualify, the one with the most sets wins, with the newest result breaking a tie. The tooltip and table name the engine and GPU setup that produced the score. The frontier, quality rankings and cards use direct scores.

Below the axis, one row shows results with related quality that could not be plotted, and another shows models with no eligible quality tests on that machine. Tests from another version, another thinking mode or another quantisation are linked for reference, along with any results that have too few matching sets. Repeated speed runs on the same GPU setup and engine share a marker with their median speed and run count. **Unscored results** gives the counts, reasons and run links. Each speed run report also links to eligible quality tests for its model and quantisation on its own machine.

## Standings and comparisons

**Standings** lists each model family's latest eligible result for each quantisation and engine on one machine for the selected set, version and thinking mode. Results are ordered by score and each is compared with the highest-scoring run. **Compare** shows scores side by side and gives quality verdicts against the first selected run when both runs share a machine. Speed verdicts require matching hardware.

Quality pairs answers on the same questions in the same method on one machine. The odds ratio of a correct answer has a 95% interval calculated from the paired counts, adding half a question to each of the four cells and applying the delta method to the log odds ratio. Speed uses a 95% Welch interval on log decode rates. It requires the same GPU mode and CPU model, the same speed test and prompt and output targets, and at least two measured rates in each run. [Comparison implementation](../server/app/compare.py)

- **Equivalent** means the entire interval falls within the equivalence margin. For quality that is an odds ratio from 0.8 to 1.25. For speed it is a rate ratio from 0.9 to `1 / 0.9`.
- **Better** means the interval lies above or below 1 after the equivalence check.
- **Too close to call** means the interval establishes neither equivalence nor a direction of improvement.
- **Not comparable** identifies an ineligible pair and gives a reason.

## Legacy results

Runs stored before the switch to generated tests, incoming runs from older agents and imports of earlier result files are marked `legacy`. They remain available in Runs and run reports. Standings, comparison verdicts and benchmark rankings exclude them. Use **Hide legacy results** in Runs to see only current results.

## GPU throttling

The agent records the active NVIDIA clock event bitmask with every telemetry sample, for every run that uses a GPU. Runs and the run report show a **throttled** badge when a GPU the run used reported a power, thermal, hardware or sync boost slowdown. This applies to speed, quality and agent runs alike. Idle and application clock settings do not count. The run report's telemetry summary lists the reasons per GPU, and Compare notes which speed run throttled.

While a run is in progress, the badge appears in Runs and the run report as soon as a slowdown is recorded, without reloading the page. AMD and Apple GPUs do not report throttling, so their runs are never flagged.

## Other reports

| Page            | Shows                                                                                                                                      |
| --------------- | ------------------------------------------------------------------------------------------------------------------------------------------ |
| Runs            | Every run with filters, sorting, CSV and JSON export of the current filter, and comparison                                                 |
| Run report      | The statistics table, latency histogram, hardware list, settings, quality scores, sensor charts and any outage during the run              |
| Standings       | One table per quality set, ranked across the ticked machines on one test version and thinking mode                                                                   |
| Compare         | Two to ten runs side by side with verdicts for eligible pairs against the first                                                            |
| Explore         | By model, speed by prompt length and hardware. By tag, a quality ranking on the selected machine                                           |
| Recommendations | Best measured quality and fastest model by task tag across the ticked machines, with filters for family and GPU setups                                   |
| Stability       | [Whether the machine, not the model, caused a missing result](watchdog-power.md): outages, power cycles and unfinished jobs                                                                        |
| Docs            | This documentation, inside the application                                                                                                  |
| Schedules       | Schedules and the job queue                                                                                                                |
