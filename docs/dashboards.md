# Dashboards

## Quality against speed

Each marker uses the median of repeated short speed runs on one machine, physical GPU set, model, quantisation, engine build, context and speed protocol. A run needs at least two successful measured requests. Context ladders stay in Explore. Rankings prefer a recorded speculation-off run where one is available for the setup.

The Machine selector defaults to the machine with the most eligible quality results. The horizontal axis is tokens per second on a log scale and the vertical axis is quality. Dot size is the number of runs. The green line joins the best directly scored results (the Pareto frontier), numbered from the fastest. The shaded area is slower than you can comfortably read (20 tokens per second by default).

- **Memory chips** filter by the memory the model used. GPUs with discrete memory count their VRAM; machines with unified memory report none and fall under unknown.
- **Time chips** show all results or the last 30 days.
- **Cards** under the chart give the best quality at 20 and at 50 tokens per second or more, and the fastest model with quality 80 or more.
- **Show as table** lists the plotted values and their GPU setups, for screen readers and for copying.
- Filters are in the address, so a view can be shared.
- Select a dot with a click, Enter or Space. A single-run dot opens the run directly. A dot with several runs opens a picker with each run's GPU setup and speed. Choose a run or press Escape to return to the chart. The table offers the same run links and picker.

### What quality means here

Quality is the mean of the latest eligible score for each selected test on that setup, with at least two tests by default. The 500-question result takes precedence over the 100-question result for display. Rankings use the same tests, question counts, methods and thinking mode. The default is thinking off.

A speed setup without a direct score links to quality on the same GPU set with different settings, then to another GPU set on the same machine. The related results identify the differences and link to their source. They stay below the quality axis. Cards and the frontier use directly matched results.

## Standings and comparisons

**Standings** ranks the newest eligible result for each setup within its machine, test version and thinking mode. **Compare** pairs quality answers on the same questions and method on one machine. The odds ratio of a correct answer has a 95% interval calculated from the paired counts, adding half a question to each of the four cells and applying the delta method to the log odds ratio. Speed uses a 95% Welch interval on log decode rates. It requires matching machine, GPU set, CPU, engine build, context, speed protocol and at least two usable rates in each run. [Comparison implementation](../server/app/compare.py)

- **Equivalent** means the entire interval falls within the equivalence margin. For quality that is an odds ratio from 0.8 to 1.25. For speed it is a rate ratio from 0.9 to `1 / 0.9`.
- **Better** means the interval lies above or below 1 after the equivalence check.
- **Too close to call** means the interval establishes neither equivalence nor a direction of improvement.
- **Not comparable** identifies an ineligible pair and gives a reason.

## Legacy results

Runs stored before the switch to generated tests, incoming runs from older agents and imports of earlier result files are marked `legacy`. They remain available in Runs and run reports. Standings, comparison verdicts and benchmark rankings exclude them. Use **Hide legacy results** in Runs to see only current results.

## Run annotations

Administrators can add an exclusion reason or a note from a run report. An exclusion keeps the run searchable and removes it from comparisons and rankings. A note leaves its eligibility as recorded. Clear the exclusion reason to restore eligibility. Lists and exports show both fields.

## GPU throttling

The agent records the active NVIDIA clock event bitmask with every telemetry sample, for every run that uses a GPU. Runs and the run report show a **throttled** badge when a GPU the run used reported a power, thermal, hardware or sync boost slowdown. This applies to speed, quality and agent runs alike. Idle and application clock settings do not count. The run report's telemetry summary lists the reasons per GPU, and Compare notes which speed run throttled.

While a run is in progress, the badge appears in Runs and the run report as soon as a slowdown is recorded, without reloading the page. AMD and Apple GPUs do not report throttling, so their runs are never flagged.

## Other reports

| Page            | Shows                                                                                                                                      |
| --------------- | ------------------------------------------------------------------------------------------------------------------------------------------ |
| Runs            | Every run with filters, sorting, CSV and JSON export of the current filter, and comparison                                                 |
| Run report      | The statistics table, latency histogram, hardware list, settings, quality scores, sensor charts and any outage during the run              |
| Standings       | One table per quality set, ranked within each machine on one test version and thinking mode                                                                   |
| Compare         | Two to ten runs side by side with verdicts for eligible pairs against the first                                                            |
| Explore         | By model, speed by prompt length and hardware. By tag, a quality ranking on the selected machine                                           |
| Recommendations | Best measured quality and fastest model by task tag on the selected machine, with filters for family and GPU setups                                   |
| Stability       | [Whether the machine, not the model, caused a missing result](watchdog-power.md): outages, power cycles and unfinished jobs                                                                        |
| Docs            | This documentation, inside the application                                                                                                  |
| Schedules       | Schedules and the job queue                                                                                                                |
