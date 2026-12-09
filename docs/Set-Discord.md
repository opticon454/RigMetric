# Discord run notifications

Discord delivery is off by default. In Settings, under Watchdog and power, an administrator enables the global Discord master switch and chooses the default events. Available events are queued, started, completed (`done`), failed, cancelled, missed, interrupted and skipped.

Create an incoming webhook in the destination Discord channel and paste its URL into the password field. The webhook selects the server and channel; no bot installation is required. An optional Discord user ID adds an explicit user mention. Webhook URLs are credentials: they are stored in the application database and omitted from API responses. Restrict access to database backups.

In multi-user mode, each operator configures their own destination on the Account page. Only the run owner's settings are used. Accounts without a destination receive nothing. In single-user mode, the global destination applies unless personal settings have been saved. Personal event selections override global defaults.

Run tests offers a Discord notifications selector for immediate jobs and schedules. Use defaults follows the account's opt-in setting; Enabled and Disabled override that setting for this job or schedule. The master switch and event filters still apply. Scheduled executions inherit the schedule choice. Rerunning a job uses the new owner's current defaults.

Delivery processes committed job events independently of benchmark execution. A database cursor prevents routine replay and an advisory lock selects one worker across server processes. First activation starts from current events. Delivery failures are logged without retry; a worker crash during delivery can duplicate a message. Notifications contain the job ID and event, without benchmark outputs or failure details.

Protocol reference: [Discord webhook API](https://github.com/discord/discord-api-docs/blob/main/developers/resources/webhook.mdx).

Validation command:

```bash
PYTHONPATH=server python -m pytest server/tests/Test_Discord.py -q
npm run typecheck --prefix web
```
