# Agent

One static binary per operating system and CPU, with no runtime to install. It connects out to the server, so the GPU machine needs no open inbound port.

## Platforms

| Platform                   | Status                                                                                                         |
| -------------------------- | -------------------------------------------------------------------------------------------------------------- |
| Linux x64                  | Built and tested in CI, with speed, load and quality testing on GPU hosts                                      |
| Linux ARM64                | Run natively on a real GB10 machine: inventory, sensors, connection and the code sandbox                       |
| Windows x64                | Run natively on a real Windows 11 machine with an RTX 5080: inventory, sensors, and a full speed and load plan |
| Windows ARM64              | Built in CI only                                                                                               |
| macOS (Apple Silicon, x64) | Built and unit-tested in CI only; never run on a Mac by this project                                           |

**macOS versions:** the release builds use Go 1.24, which runs on macOS 11 or later. A build made with a newer Go can need a newer macOS (one built with Go 1.27 refused to start on macOS 11), so keep the toolchain pinned when you build for an older Mac.

**macOS sensors:** CPU package power, die temperature, fan speed and average clock come from `powermetrics`, which macOS only lets root run. The agent uses it when it runs as root or when `sudo -n` works without a password, and otherwise reports only what needs no privilege. Keep a laptop awake while the agent runs it under `caffeinate -dimsu` or set `sudo pmset -a sleep 0 disablesleep 1`.

On Windows the agent was started by hand; no Windows service is provided. Windows reports GPU details and sensors through `nvidia-smi`, and no CPU power.

macOS and Windows binaries are not code-signed, so the system will warn.

## Benchmark capabilities

Agents advertise `endpoint`, `speed` and `load`. They add `docker` when a usable sandbox is available and `cloud` in cloud mode. The generated quality tests build questions locally from a seed. The coding set uses Docker for grading.

Speed requests aim for a fixed output length. The runner uses a long-form prompt, sends `ignore_eos` to local engines and times generation from the stream. A short measured reply invalidates the run. See [tests](tests.md#speed).

## Commands

| Command     | Does                                                               |
| ----------- | ------------------------------------------------------------------ |
| `run`       | Connect to the server and run jobs (the default)                   |
| `check`     | Validate the configuration                                         |
| `inventory` | Print the hardware inventory as JSON                               |
| `measure`   | Send one measured request to the first engine and print the sample |
| `version`   | Print the version                                                  |

Use `--config path` or set `RIGMETRIC_AGENT_CONFIG`.

## Configuration

```json
{
  "server": "https://rigmetric.example.org",
  "token_env": "RIGMETRIC_AGENT_TOKEN",
  "cache_dir": "/var/cache/rigmetric-agent",
  "telemetry_interval_seconds": 2,
  "engines": [ { "name": "main", "base_url": "http://127.0.0.1:8080", "model": "my-model" } ]
}
```

| Field                        | Meaning                                                                               |
| ---------------------------- | ------------------------------------------------------------------------------------- |
| `server`                     | Server address; `http(s)` or `ws(s)` (overridden by `RIGMETRIC_SERVER`)                   |
| `token_env`                  | Name of the environment variable holding the host token (default `RIGMETRIC_AGENT_TOKEN`) |
| `spool_dir`                  | Where unsent results wait while the server is unreachable                             |
| `cache_dir`                  | Agent state such as saved GPU selections and resolved Compose configurations          |
| `telemetry_interval_seconds` | Sensor sampling period (default 2)                                                    |

Each engine:

| Field                                           | Meaning                                                                     |
| ----------------------------------------------- | --------------------------------------------------------------------------- |
| `name`                                          | Name a test step can select with `"engine": "main"` (default: the first)    |
| `base_url`, `api_key_env`, `model`              | Where to send requests, the variable with the key, and the model name       |
| `engine`, `engine_version`                      | Engine name and optional version override recorded with each run            |
| `family`, `quantisation`, `gpu_mode`, `context` | Recorded with every run; `gpu_mode` names the GPU selection you set up      |
| `tags`                                          | Task tags (Coding, Agents, and so on) used for recommendations              |
| `extra_body`                                    | Fields merged into every speed request (for example to switch thinking off) |
| `start_cmd`, `stop_cmd`, `ready_url`            | Commands to restart the engine for the cold start test                      |
| `gpu_cmd`                                       | Restarts the engine on chosen GPUs; see the next section                    |

Instead of an environment variable, an administrator can set an engine's API key under **Hardware**, Engine API keys, in the web interface. The server sends it to the agent when it connects and whenever it changes; the agent keeps it in memory only, and it takes the place of `api_key_env` for that engine (matched by the engine's name). Discovered engines and containers can be given a key the same way.

A configured `engine_version` takes precedence. Otherwise, the agent gives the selected local endpoint up to one second to report its version when it opens a run record. Run Detail shows the reported value. The run continues with an empty version if the engine is unidentified, its version API is unavailable or the reply has no version. Start the model with the settings you want measured before running a plan.

| Engine                    | Version API                                                    |
| ------------------------- | -------------------------------------------------------------- |
| llama.cpp, Strata, MoMoE  | `GET /props` returns `build_info`                              |
| vLLM                      | `GET /version` returns `version`                               |
| Ollama                    | `GET /api/version` returns `version`                           |
| SGLang                    | `GET /server_info` or `GET /get_server_info` returns `version` |
| Text Generation Inference | `GET /info` returns `version`                                  |
| llama-swap                | `GET /api/version` returns the router's `version`              |
| KoboldCpp                 | `GET /api/extra/version` returns `version`                     |

## Running a test on chosen GPUs

On **Run tests**, a host that reports GPUs shows a box for each. Tick one or more and every step in the plan carries `"gpus": [<GPU UUIDs>]`; tick none and the engine keeps its usual GPUs. The agent cannot restrict an engine by itself, so the engine needs a `gpu_cmd` in the agent configuration: a command (argument list) that stops the engine if it is running and starts it again on only those GPUs, with these variables set:

| Variable                | Value                                                      |
| ----------------------- | ---------------------------------------------------------- |
| `RIGMETRIC_GPU_UUIDS`       | The chosen GPU UUIDs, comma separated                      |
| `RIGMETRIC_GPU_INDEXES`     | Their `nvidia-smi` indexes, comma separated                |
| `CUDA_VISIBLE_DEVICES`  | The same indexes                                           |

The agent runs `gpu_cmd`, waits for the engine to be ready (`ready_url` or the models endpoint), then runs the step. Steps with the same selection share one start. Each run records the chosen GPUs in its settings and in `gpu_mode` (for example `RTX 3060 + RTX A5000`). Without a `gpu_cmd` the boxes are disabled and a step that names GPUs fails with a clear message. The server refuses a job that names a GPU the host has not reported. The agent remembers (in its cache folder, so it survives a restart) when it has restricted an engine. The next step that chooses no GPUs runs `gpu_cmd` once with every GPU, so a test is never measured on the leftovers of an earlier choice.

For NVIDIA engines managed by local Docker Compose, the agent includes `set-docker-gpus`; no separate host script is needed. Set each profile's `gpu_cmd` to `["/opt/rigmetric-agent/rigmetric-agent", "--config", "/etc/rigmetric-agent/agent.json", "set-docker-gpus", "<container-name>"]`. The command resolves the existing Compose configuration, changes its NVIDIA reservation or CDI selection to the requested UUIDs (preferring installed CDI devices when available), and recreates only that service with its local image. It preserves networking, storage, secrets and other service settings. Strata and MoMoE receive a private runtime copy of their model profile with GPU indexes remapped to the visible cards; original model profiles remain unchanged. Explicit GPU-role profiles require a custom command. Resolved configurations are retained privately under `<cache_dir>/docker-gpus` for subsequent selections and recovery. The agent user needs Docker access and read access to the original Compose and secret files. Unmanaged containers and services without NVIDIA reservations or CDI selection fail explicitly.


## Discovery

On hello the agent sends a `catalog` section with these sub-keys:

| Key          | Source                                                                                                                                                                  |
| ------------ | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `engines`    | Merged configured engines, recognised installations, services, processes, containers and API evidence, with status and sources                                          |
| `models`     | Files found by scanning `model_paths` (GGUF and safetensors)                                                                                                            |
| `endpoints`  | Probed local ports and configured engine base URLs                                                                                                                      |
| `containers` | Docker containers whose image or name matches llama, vllm, sglang, ollama, tgi, lmstudio, strata, momoe or koboldcpp (only when `discover.docker` is true, the default) |

On Linux, read-only discovery checks recognised process names, installed systemd service filenames, top-level installation names under `/opt`, local TCP listeners and running or stopped Docker containers. Other platforms skip the Linux evidence reads. Installed services need not be enabled. No engine binaries, service commands or model start/stop requests run during discovery.

A running container with no published port is probed on its own network address and exposed TCP ports (port 8080 when none are declared), read from `docker inspect`, so containers on macvlan, br0 or user-defined networks are found. If such a container needs an API key, add `"discover": {"container_api_key_envs": {"<container name>": "<ENV_VAR>"}}` to the agent configuration; the key is sent only to that container's addresses, never to other endpoints.

Candidates have a status of `installed`, `stopped`, `unreachable`, `auth_required` or `ready`. Ready means the API returned a valid model catalogue, including an empty catalogue; it does not prove that a model is loaded. Unproven protected web listeners are omitted. Configured URLs and recognised container endpoints can report authentication requirements. Probes are bounded GET requests with body limits, eight workers and a four-second deadline. Configured credentials are sent only to their configured endpoint, and redirects are refused. Inventory URLs omit user information, query strings and fragments.

Ready discoveries join the runner configuration in memory, including when no engines were configured. Configuration files and the first configured default stay unchanged. An explicit engine named or typed `inventory-only` keeps the agent inventory-only. Configured profiles with a start command remain selectable for jobs that own startup and readiness. Other unavailable entries appear disabled in Run tests, with status and sources also visible in Hardware. Select an advertised model or provide an explicit model override when the API catalogue is empty.

The catalogue refreshes at agent startup and has an eight-second wait budget. Filesystem model scans may finish in the background if their result misses that deadline. Evidence and probe candidate counts are capped; permissions or missing tools can leave sources absent. The implementation adapts [homelab-monitor discovery](THIRD_PARTY_NOTICES.md).

Discovery is controlled by the `discover` block in the agent configuration:

```json
{
  "discover": { "docker": true, "ports": [8080, 8000, 11434, 1234, 8090] }
}
```

| Field          | Meaning                                                        |
| -------------- | -------------------------------------------------------------- |
| `docker`       | Whether to include discovered containers (default true)        |
| `ports`        | Local TCP ports to probe for OpenAI-compatible and Ollama APIs |

## What it collects

Local agents refresh discovery every minute while idle. After each completed scan, RM replaces the discovered-engine snapshot: unreachable, stopped and removed discoveries disappear from the engine list and runner targets. Explicitly configured profiles remain, including stopped servers that the agent can start. Responding services that require authentication remain visible so their keys can be configured. Container inventory still records stopped containers; historical benchmark results are unchanged.

Discovery refreshes are serialised, defer during active jobs and prevent a new job from starting during a scan. Discovered targets are held separately from the configuration file. Keys attached to a discovered name are bound to its endpoint, so reusing that name for another endpoint does not forward the previous credential.

Hardware (GPU name, UUID, memory, driver, vBIOS, PCIe link, power limit; CPU; memory and modules where permitted; board; kernel and OS) and sensor readings: GPU power, temperature, utilisation, clocks, memory and fan through `nvidia-smi`; on Linux also CPU package power (RAPL, needs read access), CPU package temperature, average clock and free memory. Anything a machine cannot report is left out, never sent as zero. Unified-memory GPUs report no VRAM and are labelled as such.

Windows memory modules come from `Win32_PhysicalMemory` through PowerShell. A Linux agent under WSL uses the same collector when `dmidecode` provides no modules and Windows interoperability is available at the default `/mnt/c/Windows` mount. These are the physical Windows host's DIMMs; WSL's total memory can be smaller because it describes the virtual machine. Configured and reported speeds are CIM/SMBIOS values, not proof that XMP is enabled. Missing data is omitted.

## Offline results

The agent writes run starts, samples, results and job progress to `outbox.jsonl` in its spool directory. It keeps local benchmark steps running through a server outage, including steps that start while offline. The agent reconnects with backoff and sends the queue in order. It keeps the file until the server acknowledges the database commits. Replaying an acknowledged result does not create another copy.

Live sensor readings are dropped while offline. Paid cloud requests still require live server authorisation. Upgrade the server before installing an agent that uses result acknowledgements.

## Running as a service

Linux systemd example:

```ini
[Unit]
Description=RigMetric agent
After=network-online.target docker.service
Wants=network-online.target

[Service]
EnvironmentFile=/etc/rigmetric-agent/env
ExecStart=/usr/local/bin/rigmetric-agent --config /etc/rigmetric-agent/agent.json run
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
```

**Updating the agent.** On the Hosts page an administrator can choose **Update agent when idle**. The server sends the update only when the host has no running job; until then new jobs on it wait with the reason "agent update pending". The agent downloads its build from the server with its host token, checks the SHA-256 the server names, replaces its executable and exits with status 75 so the service manager starts the new build (`Restart=always` or `Restart=on-failure` both do). A failed update is shown on the host card and does not block jobs. Update by hand by replacing the binary and restarting the service. The update writes `<executable>.new` beside the running binary and renames it over the old one, so the account the service runs as needs write access to that folder. On Linux, install the binary in a folder that account owns (for example `/opt/rigmetric-agent`, with `ExecStart` pointing there) instead of root-owned `/usr/local/bin`, or the update fails with `permission denied`.

Put `RIGMETRIC_AGENT_TOKEN=...` in `/etc/rigmetric-agent/env` with mode 0600. CPU power (RAPL) and module details (`dmidecode`) need root or extra permissions; without them those fields are simply absent.

Service setup for macOS (launchd) and Windows (a Windows service) is not provided or tested yet.

## Running the agent in a container

The optional **cloud-agent** Compose service and Dockerfile target run this same binary without GPU access. See [cloud providers](cloud-providers.md#start-a-cloud-agent) for its host token, persistent cache and protected access requirements. It supports native speed, load and non-code quality tests. Coding quality needs a custom environment with usable Docker.

For local GPU machines, the systemd service remains the supported route on Linux. A custom container has these limits:

- Use host networking, so the agent reaches engines on `127.0.0.1` and discovery can probe common ports.
- Mount the Docker socket to see engine containers and to run the grading sandbox. This is effectively root on the host.
- Mount model folders at the same path as on the host, and list that path in `model_paths`.
- GPU telemetry needs the NVIDIA container runtime. Memory module and board details (`dmidecode`) and the macOS and Windows sensors cannot be read from inside a container.

The served agent downloads include `THIRD_PARTY_NOTICES.md` and its checksum alongside the binaries, retaining the adapted discovery code's full MIT notice in binary distributions.


## Telemetry

The agent samples sensors every two seconds by default and associates readings with the active run. Unavailable readings are omitted. A sensor that reports zero can still produce a reading.

- Linux CPU clocks come from `scaling_cur_freq`. `avg_clock_mhz` is the mean of the readable core clocks, and `max_clock_mhz` is the highest current core clock.
- Linux fan speeds come from hwmon. A label containing `cpu` identifies the CPU fan (`cpu.fan_rpm`). If several CPU-labelled fans report a speed, the reading is the highest. Other fans report as `fans.<chip>_<label or fanN>_rpm`, with spaces in labels replaced by underscores. Unlabelled zero-RPM headers are skipped.
- NVIDIA GPU telemetry includes core and memory clocks, power, temperature, utilisation, VRAM and fan percent. `throttle_reasons` is the active bitmask from `clocks_event_reasons.active`, with a fallback to `clocks_throttle_reasons.active` for older drivers. Hardware that reports the field as unavailable still sends its other readings.
- On supported macOS systems, `powermetrics` includes a system fan RPM reading when the SMC sampler reports it.

## Cloud profiles and messages

Set `"cloud": true` in the configuration, or `RIGMETRIC_CLOUD_AGENT=true`, to register a dedicated cloud host. It skips local engine discovery and GPU inventory/telemetry. Linux Docker availability is checked separately, so a custom cloud environment with a sandbox can still grade code. Server-managed engines merge with local configuration in memory and are replaced by a full `engine.config` message after welcome and whenever provider settings change. Their keys arrive through the existing full `engine.keys` message. Neither message rewrites the agent configuration file.

Each dispatched cloud step contains a server-owned snapshot of its model, kind, endpoint, headers, prices and budget settings. Every attempt sends a live `cloud.request` and waits for `cloud.grant` before contacting the provider. Admission requests are never spooled as future paid calls. `cloud.usage` is reliably reported with a unique request id, including calibration and warm-up. Timings exclude the server authorisation round trip. Provider-wide concurrency and monthly limits are enforced by the server across all cloud hosts.

Native clients handle local chat completions and the supported cloud protocols. See [cloud protocols and limits](cloud-providers.md#supported-apis-and-limits).

A budget cancellation stops the current benchmark and retains measured results. Interrupted cloud jobs require review and a newly confirmed run.

## Shared engine keys

Under **Hardware**, **Engine API keys** shows one entry per engine endpoint. All model profiles on that endpoint share the key. Separate endpoints and engine types keep separate keys. Existing profile keys remain usable; saving a replacement consolidates them into one protected file. If old profiles have different keys, the interface asks for a replacement rather than silently choosing one. The server expands shared keys to profile names for existing agents, so this change does not require an agent update.
