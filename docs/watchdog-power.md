# Outages and power cycling

## What the Stability page is for

**Stability and outages** answers two questions: was a missing or failed result caused by the machine rather than the model, and which machine keeps dropping out? It lists outages and power cycles from the last 90 days, and the jobs that were interrupted, failed, missed or skipped, with the reason. It does not rate models, and it does not say why a machine went away: a crash, freeze, reboot, shutdown, network fault and stopped agent all look the same.

## Outages

The server knows a host is up while its agent is connected. If the agent has been gone for 45 seconds, an **outage** is recorded from the moment the host was last seen. The outage is tied to the run that was active, so a crash during a test is visible on that result and on the Stability page. When the agent reconnects the outage is closed and the interrupted job is recovered (see [scheduling](scheduling.md)).

Hosts in maintenance never get outages.

## Power cycling through Home Assistant

The server can switch a host's smart plug off and on to recover a dead machine. It is **off for every host** until you turn it on, and the Home Assistant token is never stored in the database.

Set the Home Assistant address and long-lived access token once in **Settings > Watchdog and power**. The token is a password field: its value is saved in a protected server file, never returned by the settings API or stored in PostgreSQL. Leave it blank when keeping the saved token. Choose **Recovery notifications** to select where Home Assistant sends recovery alerts; leave it empty to disable alerts.

The same Settings tab holds app-wide recovery defaults, including the power switch, dry run, off duration, outage delay, recovery interval, cycle limit and independent failure check. Use **Load Home Assistant choices** to choose a switch or notification destination, or enter its Home Assistant entity/service ID manually.

Click a machine's name under **Hardware** to inspect its inventory and customise recovery in an embedded dialog. Each option starts with **Use global setting**. Clear that option to set an override for this machine, or select it again to restore inheritance. The Home Assistant connection is shared and is not repeated in each machine's form. Only administrators can edit these settings; other users can inspect hardware.

The API exposes defaults through `GET /api/settings/recovery` and updates them with an administrator's `PUT`. A host's `effective_recovery` contains resolved power and watchdog values. Host-specific overrides use `PATCH /api/hosts/<id>/profile`, for example:

```json
{
  "power": {
    "entity": "switch.my_gpu_server"
  },
  "watchdog": {
    "probe": { "host": "gpu-server.example", "port": 22, "expect": "SSH-" }
  }
}
```

An omitted field inherits its global value; an explicit `false` overrides a global `true`. Save empty override objects (`"power": {}, "watchdog": {}`) to restore the visible global defaults. Changing a default affects hosts that inherit that field. Saving configuration never calls a power-switch service.

| Field              | Meaning                                                                                                                                                       |
| ------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `enabled`          | Enable automatic power recovery; the initial global default is false                                                                                          |
| `dry_run`          | Record what would happen without switching power; the initial global default is true                                                                          |
| `entity`           | The Home Assistant switch supplying this machine's power                                                                                                      |
| `off_seconds`      | How long power stays off before it is restored; default 10 seconds                                                                                            |
| `down_minutes`     | How long the host must be down before recovery starts; default 5 minutes                                                                                      |
| `recover_minutes`  | Minimum time between recovery attempts; default 10 minutes                                                                                                    |
| `max_cycles_6h`    | Maximum cycles per host in six hours; default 3                                                                                                               |
| `probe`            | Independent TCP failure check: host, port, optional banner prefix and timeout. An agent failure only permits cycling when this check also fails               |
| `allow_agent_only` | Allow recovery without an independent check. Initially false: a failed agent on a working machine should not cause its power to be cut                        |

Existing per-host connection settings remain a compatibility fallback until a shared Home Assistant connection is configured. A single unambiguous legacy connection can seed the global form; conflicting connections are reported rather than chosen silently. Existing per-host overrides are retained.

Start with `dry_run` on and watch the Stability page and the event log. Make sure the machine's firmware is set to power on after power returns, and that only one watchdog acts on a given plug: switch off any older watchdog before enabling this one.

## Self-test

Before enabling cycling, prove the Home Assistant path with `POST /api/hosts/<id>/power/selftest`. Add `"selftest_entity"` to the `power` profile: the plug's own LED switch. The test reads its state, switches it the other way, waits (`selftest_seconds`, default 2), restores it, waits for Home Assistant to report the restored state (up to `selftest_wait_seconds`, default 15) and, if `notify` is set, sends a message saying no power was touched. It refuses to run when `selftest_entity` is the power entity, so it can never switch power.

The behaviour is covered by tests against a fake Home Assistant, and the self-test has been run once against a real Home Assistant and plug LED. A real power cycle has been run once by this project on a real server and plug (supervised, with the network taken down to simulate an outage): the outage was detected, the probe failed, the plug was cycled once, the machine rebooted and the outage closed with the cycle recorded.
