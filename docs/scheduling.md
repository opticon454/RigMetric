# Scheduling and jobs

## Plans and jobs

A **plan** is a named, ordered list of tests with parameters. A **job** is one execution of a plan (or of ad-hoc steps) on one host. Only one job runs on a host at a time; others wait in the queue with the reason shown (another job is running, the host is offline, the host is in maintenance).

## Run now, once, or repeatedly

On **Run tests**, choose when:

- **Run now** queues a job immediately.
- **Once, at a set time** runs at the date and time you pick (your local time, stored with its offset).
- **Repeat on a schedule** uses a five-field cron expression and a time zone (default Australia/Perth), for example `0 2 * * *` for every night at 2 am.

For scheduled runs choose what happens if the server was down at the time: **skip it and record that it was missed** (the default), or **run it late**. A schedule that was skipped is shown as a `missed` job with the reason; it is never dropped silently. One-off schedules switch themselves off after they fire. Switch any schedule off or delete it on **Schedules**.

## Job states

| State         | Meaning                                                                      |
| ------------- | ---------------------------------------------------------------------------- |
| `queued`      | Waiting; the reason (busy, offline, maintenance) is written on the job       |
| `running`     | The agent is executing the steps; progress shows the current step            |
| `done`        | Every step finished                                                          |
| `failed`      | A step failed or could not run; the reason names the step                    |
| `cancelled`   | Cancelled by a person                                                        |
| `missed`      | A scheduled time passed while the server was down and the schedule says skip |
| `interrupted` | The host restarted or disconnected during the run                            |

## Recovery

If a host reconnects and is not running a job the server thought was running, that job becomes `interrupted`, its half-finished run is marked `interrupted`, and a new job is queued with only the unfinished steps. A job is retried at most three times in total, so a host that crashes every time does not loop. Results already stored are kept.

## Maintenance

Set **Maintenance** on a host before planned work. Jobs wait, and a missing agent is not treated as an outage.

## Cancelling

Cancel a queued job at once, or a running one: the agent stops after the current request and the run is marked `interrupted`.
