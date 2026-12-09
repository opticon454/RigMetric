# Reference checks

A reference check runs a small, known model after the agent version or the reference engine profile's reported version changes. RigMetric uses the same generated quality questions to check whether the machine still gives consistent results.

## Set up a reference check

1. Configure a local agent engine profile for a small, stable model and set its `engine_version`. Keep that version current when you update the engine.
2. As an administrator, open the machine's hardware details and find **Reference check**.
3. Choose the engine profile, select one or more quality sets, and enter 1 to 500 questions per set. Save the settings to queue the first check.
4. Confirm the check passes. The first valid run for each set establishes its baseline. A change to a set's test method, including question count, establishes a fresh baseline for that method.

Use **Run check now** to repeat a check. When you deliberately change the engine and have reviewed the new results, use **Accept as baseline** to adopt the latest check's results. Each configured set must have a valid result from that check.

## Held results

Results that finish while the reference check is pending or the machine is held stay visible in the run list. RigMetric excludes those runs from rankings and comparisons until a check passes.

A check passes when each set has a valid first baseline or agrees with its baseline on at least 90% of the shared question outcomes and the paired verdict is equivalent or too close to call. A mismatch or failed job holds the machine and shows the reason in its hardware details. A later pass or accepted baseline releases all held runs from the machine. The reference check runs themselves stay out of rankings.

Turning the check off stops future holds and leaves previously held results held. Set up a reference check again and pass it to release those results.
