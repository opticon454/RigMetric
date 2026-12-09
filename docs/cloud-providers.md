# Cloud providers

Run speed, load and quality tests against a paid AI endpoint using the same Go runner as local engines. The FastAPI server manages settings and accounting; a dedicated cloud agent makes every provider request.

## Access and roles

Cloud providers work only in **multi-user** or **shared-password** mode. Open access and `RIGMETRIC_AUTH=off` disable cloud changes and execution, including API and MCP requests, reruns and schedules. Anyone who can reach an open server could otherwise spend the owner's money. A reverse proxy password alone does not enable this feature.

Set `RIGMETRIC_SHARED_SECRET=true` with `RIGMETRIC_ACCESS_PASSWORD` of at least 12 characters, or set `RIGMETRIC_MULTI_USER=true`. See [accounts](accounts.md). Administrators manage providers, models, keys and connection tests. Operators may queue paid jobs after confirming their estimate. Viewers may read recorded results.

## Start a cloud agent

1. Enable protected access and add a host named **Cloud** under **Hardware**. Keep its normal, one-time host token outside the repository.
2. Put that token in `RIGMETRIC_CLOUD_AGENT_TOKEN` in the protected Compose environment file.
3. Prepare the cloud agent's persistent cache with the same base path as `RIGMETRIC_DATA_DIR`, owned by UID 10001, then start the optional service:

```bash
cd deploy
sudo install -d -m 0700 -o 10001 -g 10001 ./data/cloud-agent/var/cache/rigmetric-agent
docker compose --profile cloud up -d --build cloud-agent
```

The `cloud-agent` target in [Dockerfile.server](../deploy/Dockerfile.server) runs the ordinary Go agent as UID 10001. Its [configuration](../deploy/Configure-CloudAgent.json) sets `cloud: true`, keeps its spool and cache under `/var/cache/rigmetric-agent`, and has no local engines. The service has no GPU devices or Docker socket. Registration and reconnection use the normal host token. The host gains a `cloud` profile flag and a cloud badge.

The stock image supports short-prompt and context speed, concurrency and quality sets graded without Docker, subject to protocol support. The coding set needs a custom agent environment with usable Linux Docker. A native agent can also use `"cloud": true`. Cloud mode skips local engine discovery and hardware measurements. See [agent](agent.md) and [quality tests](quality-tests.md).

## Add providers and models

Open **Settings > Cloud providers**, then **Add provider**. Enter its name, kind and base URL. Add the API model id and a display label for each model. Azure uses a deployment URL, optionally ending in `/chat/completions`, with the `api-version` query required by that deployment. Other base URLs can include `/v1`; custom path prefixes are retained.

Extra headers are restricted to non-secret metadata: `HTTP-Referer`, `X-Title`, `OpenAI-Organization`, `OpenAI-Project`, `anthropic-version` and `anthropic-beta`. Authentication belongs only in the API key field. URLs cannot contain credentials, fragments or secret query parameters. Use HTTPS for provider connections outside a trusted local test environment.

Save the provider and its write-only key. The list reports **key set** or **no key**, never the key itself. Save edits before choosing **Test connection**: it queues one tiny request, without calibration or warm-up, on an idle cloud agent using the first saved model. It reports success, HTTP status and latency. This request is paid and follows the same accounting and budget checks as other jobs. Without an idle cloud agent, it fails without making a provider request.

Existing models keep their internal ids and API model ids so spend history remains linked. Labels and prices are editable. Add a new model when its API id changes. Disable a provider to stop using it; historical providers and models are retained.

## Supported APIs and limits

| Kind               | Protocol and authentication                                       |
| ------------------ | ----------------------------------------------------------------- |
| `openai`           | OpenAI chat completions, bearer token                             |
| `azure-openai`     | Chat completions at a deployment URL, `api-key` and `api-version` |
| `openai-responses` | OpenAI Responses, bearer token                                    |
| `anthropic`        | Anthropic Messages, `x-api-key` and `anthropic-version`           |

`openai` covers compatible providers such as OpenRouter, Together and Groq when they accept the chat request parameters. Anthropic system messages are sent in the top-level `system` field. Responses requests use `input` and `max_output_tokens`, with response storage disabled. Protocol-specific adapters omit local-only sampling fields. Clouds can therefore apply different sampling settings or expose reasoning differently. The kind and job configuration are retained with each run.

The quality probes run on cloud endpoints too. Tool calling requires a successful tool round trip through chat completions. The Anthropic and OpenAI Responses adapters currently lack support for that round trip. Long-context questions need enough provider context. Speed uses a long-form prompt and stream timing. A measured reply that ends early invalidates the speed run.

Cold-start and several-model hardware tests are local-only. A concurrency sweep cannot exceed the provider's configured concurrency. Endpoint, model and GPU overrides cannot replace a server-managed cloud profile.

HTTP 429 and 5xx responses allow up to four attempts with exponential back-off, honouring both seconds and HTTP-date forms of `Retry-After`. HTTP 401 and 403 stop the job at once. Missing or incomplete provider usage stops further calls instead of inventing billable token counts. Provider-specific caching tiers, cache-write premiums, tools, images, audio, taxes and currency conversion are outside the token-only price model.

Protocol references: [Anthropic streaming](https://platform.claude.com/docs/en/build-with-claude/streaming), [OpenAI Responses](https://developers.openai.com/api/reference/resources/responses/methods/create), and [Azure authentication and deployment URLs](https://learn.microsoft.com/en-us/azure/foundry/openai/reference).

## Prices and recorded cost

Enter US dollars per **one million** input and output tokens, and the date you checked the prices. No vendor prices are supplied. Zero or missing input/output prices mean **no price set**, never a free model. An optional cached-input price replaces the ordinary input price for cache hits. If omitted, cache hits use the input price; an explicit zero means their cost is unknown.

Reported input totals already include cached input. Cost is therefore:

```text
((input tokens - cached input tokens) * input price
 + cached input tokens * cached price
 + output tokens * output price) / 1,000,000
```

Reported output totals already include reasoning tokens. They are billed once as output. Jobs take an immutable copy of prices when dispatch starts. Later edits do not recalculate historical runs. Calibration, warm-up, template probes and quality questions all enter the ledger, including requests with no measured sample. Request ids make usage replay idempotent. Per-sample cost is recorded when its request id is available.

Runs, Compare and run reports show costs. Local runs have no monetary cost field. In **Recommendations**, choose **Cloud cost per run** to compare measured quality with total cost and effective cost per million output tokens. Compare the same tests and request/token limits. Unknown usage shows **cost unknown** when prices were available.

These are calculated charges using the owner's settings, rather than a provider invoice. Vendor pricing changes and charges outside this token model can make a real bill differ.

## Optional budgets

Budgets default to **off**. In that state neither a job cap nor a monthly cap is enforced, even if numbers are saved in their fields. The form and confirmation explicitly say so.

When **Enforce budgets** is on, enter a positive job cap, a positive monthly cap, or both. Known prices are required. A job cap limits the provider's cumulative spend across that job's steps. A monthly cap uses the server's calendar month and time zone, selected by `TZ` when set, otherwise its system time zone. The standard server image uses UTC unless configured otherwise. The tab shows the month's spend and outstanding reservations against the cap.

Before every request, the agent checks its running job cost and its starting monthly allowance, then asks the online server for permission. The server independently checks the job, host, provider, key, prices, both caps and provider-wide concurrency. An atomic reservation includes a conservative input estimate based on request bytes and the output token limit, using the higher applicable input rate. Jobs on different cloud hosts share the same provider capacity and monthly ledger.

Actual reported usage replaces each reservation. A lost response or incomplete usage keeps its reservation, including across a month boundary. This can stop a job before its nominal cap and requires checking provider billing; the server does not silently assume a failed connection was free. A month containing settled requests without prices cannot accept new monthly-budgeted work until that spend can be known, or the calendar month changes. Historical prices are never rewritten to hide that gap.

Before dispatch, the scheduler also checks the month's spend plus the plan estimate, limited by a job cap when one applies. A blocked job waits with a plain reason such as **monthly budget reached**. Reaching a running cap stops affected jobs. Measured samples and partial scores remain; the run says **stopped by budget**, and the job has failed status with that reason. Tightening caps can stop a running job. Loosening a cap does not remove the stricter limits already copied into that job.

The server can refuse requests and cancel its runner, but a vendor may still charge for an already accepted request after cancellation. Estimates and owner-entered prices are not a guarantee of the vendor's bill. Agents and cloud hosts remain trusted systems because they receive a usable API key in memory. Use the provider's own controls when a hard billing limit is required.

## Queueing and recurring work

On **Run tests**, choose the cloud host and engine/model, add tests, then choose **Run now**. Review the cost range, request assumptions and budget status, then choose **Confirm paid run**. Nothing is queued by the first click. Unpriced models can run with budgets off after acknowledging that their cost is unknown.

The estimate includes calibration and warm-ups for speed tests, and template probes and estimated prompt lengths for quality tests. Its high end allows the full output budget and up to four attempts. Actual usage can fall outside the range. Only enabled budgets enforce a limit.

API and MCP queueing require `cloud_confirmed=true`. Reruns need fresh consent. A schedule's confirmation applies to each execution; changing its saved plan invalidates that consent. Reconfirm it through the API after reviewing `/api/cloud-estimate`, or create a replacement schedule from Run tests. The built-in assistant directs paid queueing to Run tests instead of granting its own cost confirmation.

Cloud jobs interrupted by a restart are not automatically retried: a request may already have been billed. Review the retained results and queue a newly confirmed run.

## What cloud speed means

A cloud run measures network latency, provider queuing, rate limits and provider load. It does not measure the CPU or GPU of the agent container. Cloud runs have no GPU measurements, carry `gpu_mode: cloud`, and show a banner explaining this. Cloud entries stay separate from local hardware in trade-off grouping, and the Recommendations GPU picker never lists Cloud as a graphics card.
