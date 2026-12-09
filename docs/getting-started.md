# Getting started

This brings up the server and database with Docker, adds a host, installs the agent on it and runs a first test.

## What you need

- A machine to run the server and database (any Linux machine with Docker; it does not need a GPU).
- At least one machine with a model server that speaks the OpenAI chat API (llama.cpp, vLLM, Ollama, llama-swap and similar).
- Usable Docker on the agent machine for the coding quality test. The other quality sets and speed and load tests can run without it.

## 1. Start the server

Set `REPOSITORY_URL` to the repository you intend to use before running these commands.

```bash
git clone "$REPOSITORY_URL"
cd RigMetric/deploy
cp .env.example .env
# edit .env: set POSTGRES_PASSWORD to a long random value
docker compose up -d --build
```

Open `http://<server>:8080`. With the default settings it asks for no password, so set `RIGMETRIC_SHARED_SECRET=true` and `RIGMETRIC_ACCESS_PASSWORD` in `.env` first if the server is reachable by anyone you do not trust, or `RIGMETRIC_MULTI_USER=true` for individual accounts (the first visitor then chooses the administrator's username and password; add people under **People**). See [accounts](accounts.md), and [deployment](deployment.md) for TLS and backups.

## 2. Add a host

Open **Hosts**, choose **Add a host**, enter the machine's name and copy the token it shows. The token is shown once.

From a shell on the server you can do the same with `docker compose exec server python -m app.cli create-host <name>`.

## 3. Install the agent

Download the agent for the machine from the releases page (or build it with `go build ./cmd/rigmetric-agent` in `agent/`), then write a configuration file:

```json
{
  "server": "http://<server>:8080",
  "engines": [
    {
      "name": "main",
      "base_url": "http://127.0.0.1:8080",
      "api_key_env": "ENGINE_API_KEY",
      "model": "my-model",
      "engine": "llama.cpp",
      "engine_version": "b4567",
      "family": "my-model",
      "quantisation": "Q4_K_M",
      "gpu_mode": "a5000",
      "context": 32768,
      "tags": ["Coding"]
    }
  ]
}
```

Run it:

```bash
export RIGMETRIC_AGENT_TOKEN=<the token from step 2>
rigmetric-agent --config agent.json check     # validates the file
rigmetric-agent --config agent.json run
```

The host turns **online** on the Hosts page, with its GPUs, CPU, memory and board listed. See [agent](agent.md) for running it as a service.

## 4. Run a test

Open **Run tests**, add **Short-prompt speed**, choose the host and press **Run now**. The run appears on the **Runs** page while it is still going, and the numbers fill in as each request finishes.

To reuse a set of tests, add them, enter a name beside **Save as template** and press it. Next time, pick it from **Test template** at the top of **Choose tests**. Remove templates under **Settings**, **Test templates**.

## 5. Look at the results

- The menu is grouped into Results, Testing, Lab and Admin. The layout button next to the theme button switches between a sidebar and a top bar; the choice is kept in the browser. On a phone the sidebar layout shows a bottom bar with **More**, and the top bar layout a **Menu** button.
- **Runs** lists everything and exports the current filter as CSV or JSON. Use **Quantisation** to select one or several quantisations; clear the selection to show all.
- **Recommendations** uses its **Quantisation** selection for task results, leaders, the chart, reference profiles and cloud cost results. Selections stay in the page URL so they survive a reload and can be shared.
- Open a run for the statistics table, hardware and sensor charts.
- **Trade-off** plots quality against speed once a model has both.
