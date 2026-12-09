# AI Assistant

The AI Assistant lets you ask questions about benchmark results and host status through a chat interface built into the application. Questions and answers are sent to the configured external AI endpoint (the `base_url` address), and the assistant uses a set of read-only tools to look up runs, hosts, stability data and recommendations, as well as a small set of write tools that can queue jobs, cancel jobs, toggle schedules and set host maintenance flags.

## What it is

The assistant answers questions about LLM benchmark results. It cites runs as markdown links to the runs page and says when data is missing rather than guessing. All text inside tool results is treated as untrusted data and never interpreted as instructions.

Every question and answer travels to the `base_url` you configure, which must start with `http://` or `https://`. The assistant calls the `{base_url}/chat/completions` endpoint using the configured model name.

## Setup in Settings

An administrator configures the assistant in **Settings > AI**. The fields are:

| Field | Description |
| --- | --- |
| **Enabled** | Turns the assistant on or off |
| **Address** (`base_url`) | The AI endpoint URL (must start with `http://` or `https://`) |
| **Model** (`model`) | The model name to use |
| **API key secret** (`api_key_secret`) | The name of an environment secret that holds the API key. The key value itself is never stored or displayed |
| **System note** (`system_note`) | Extra instructions appended to the system prompt (max 2,000 characters) |
| **Max steps** (`max_steps`) | Maximum tool-calling steps per request, between 1 and 10 (default 6) |
| **Max mode** (`max_mode`) | The highest permission level the assistant may use (see Permission modes below) |

When saving `max_mode` set to `bypass`, you must also set `confirm_bypass` to `true`; otherwise the update is rejected.

The API key is retrieved at request time via the `Get_Secret` function using the secret name you provide. The key is never stored in the database.

All settings changes are recorded in the audit log.

## Read-only tools

The following tools operate in read-only mode and are always available regardless of permission level:

| Tool | Description |
| --- | --- |
| `list_runs` | Filtered list of benchmark runs |
| `get_run` | Detailed information about a specific run |
| `compare_runs` | Compare multiple runs side by side |
| `get_tradeoff` | Quality vs speed tradeoff data |
| `list_hosts` | All hosts with status and hardware |
| `get_stability` | Outages and failed jobs |
| `get_filter_options` | Valid values for all filter options |
| `get_recommendations` | Data-driven recommendations per task tag |

## Write tools

The following tools can modify state. Their behaviour depends on the effective permission mode:

| Tool | Risk | Description |
| --- | --- | --- |
| `queue_run` | High | Queue a benchmark run on a host |
| `cancel_job` | Medium | Cancel a queued or running job |
| `set_schedule_enabled` | Low | Enable or disable a schedule |
| `set_host_maintenance` | Low | Put a host in or out of maintenance mode |

## Permission modes

Permission is determined by the **lowest** of three values: the mode selected in the chat UI, the `max_mode` configured in Settings, and the user's role cap. The role caps are:

| Role | Maximum effective rank |
| --- | --- |
| Viewer | 1 (manual) |
| Operator | 4 (auto) |
| Admin | 5 (bypass) |

The modes, in order from least to most permissive, are:

| Mode | What happens automatically | What is asked about |
| --- | --- | --- |
| `read_only` | Read-only tools run directly | All write tools are proposed and queued for confirmation |
| `plan` | Read-only tools run directly | All write tools are proposed and queued for confirmation |
| `manual` | Read-only tools run directly | All write tools are proposed and queued for confirmation |
| `accept_edits` | Read-only tools run directly; disabling schedules and putting hosts into maintenance run automatically | Nothing is queued, but re-enabling schedules and taking hosts out of maintenance are still proposed |
| `auto` | Read-only tools and all write tools run automatically | Nothing is queued |
| `bypass` | All tools run automatically | Nothing is queued |

The highest mode available in the UI is determined by the `max_mode` setting and the user's role. Non-admin users fetch their available modes from the `/api/ai/modes` endpoint. Admin users see all modes up to and including `max_mode`.

To set `max_mode` to `bypass`, the Settings form requires `confirm_bypass: true`.

## Confirm and cancel cards

When a write tool is proposed (not auto-executed), the assistant returns a pending action. The frontend displays an action card with:

- The tool name and a summary of what it will do
- A **Confirm** button to execute the action
- A **Cancel** button to reject the action
- A expandable **Details** section showing the full arguments

Actions have a **10 minute expiry**. After 10 minutes the card shows "Expired, ask again" and can no longer be confirmed or cancelled. The frontend checks for expired actions every 10 seconds.

Confirmed actions are executed server-side and the card updates to "Done: ..." with the result message. Failed actions show the failure message.

## What the assistant can never do

The assistant is limited to the tools defined in the codebase. It has no tools to:

- Delete hosts or results
- Uninstall agents
- Power cycle machines
- Change user accounts or application settings

## Rate limits

Each user is limited to **20 requests per minute** to the `/api/ai/chat` endpoint. Exceeding this limit returns a 429 error.

Write tools are also subject to a per-tool, per-user hourly cap of **10 executions per hour**. When the cap is reached the action is queued for confirmation instead of executing automatically.

## Audit log

Every chat request is logged with the first question text, the requested mode and the effective mode. Every executed write action is logged with the tool name, arguments and the action ID. Settings changes are also logged.

## Troubleshooting

- **"The AI assistant is not set up"** -- The assistant is disabled, or `base_url` or `model` is missing. An administrator needs to configure it in Settings.
- **"Too many requests"** -- The 20 requests per minute limit has been reached. Wait and try again.
- **Actions expiring** -- Pending actions expire after 10 minutes. Ask the question again if an action expires before you confirm it.
- **Mode not available** -- The effective mode is capped by your role. Viewers cannot exceed `manual`, operators cannot exceed `auto`.
- **Bypass not available** -- The `max_mode` in Settings is set below `bypass`, or the `confirm_bypass` flag was not set when configuring bypass.
