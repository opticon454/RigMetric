// rigmetric-agent runs benchmarks on the machine that has the GPUs and reports to the RigMetric server over an outbound WebSocket.
package main

import (
	"context"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"log"
	"os"
	"os/signal"
	"path/filepath"
	"runtime"
	"strings"
	"sync"
	"syscall"
	"time"

	"rigmetric/agent/internal/config"
	"rigmetric/agent/internal/discovery"
	"rigmetric/agent/internal/engine"
	"rigmetric/agent/internal/inventory"
	"rigmetric/agent/internal/link"
	"rigmetric/agent/internal/runner"
	"rigmetric/agent/internal/telemetry"
	"rigmetric/agent/internal/uninstall"
	"rigmetric/agent/internal/update"
)

// version is set at build time with -ldflags "-X main.version=...".
var version = "dev"

const usage = `RigMetric agent
Local LLM benchmarking and hardware telemetry platform.

Usage: rigmetric-agent [--config agent.json] <command>

Commands:
  run         connect to the server and run jobs (default)
  inventory   print the hardware inventory as JSON and exit
  check       validate the configuration and exit
  measure     send one measured request to the first engine and print the sample (no server needed)
  set-docker-gpus <container>  recreate a Compose engine on RIGMETRIC_GPU_UUIDS
  version     print the version
`

func main() {
	cfgPath := flag.String("config", envOr("RIGMETRIC_AGENT_CONFIG", "agent.json"), "path to the agent configuration")
	flag.Usage = func() { fmt.Fprint(os.Stderr, usage) }
	flag.Parse()
	cmd := "run"
	if flag.NArg() > 0 {
		cmd = flag.Arg(0)
	}
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer stop()
	switch cmd {
	case "version":
		fmt.Println(version)
	case "inventory":
		printJSON(inventory.Collect(ctx))
	case "check":
		cfg := mustLoad(*cfgPath)
		if err := cfg.Validate(); err != nil {
			log.Fatalf("configuration problem: %v", err)
		}
		fmt.Println("configuration is valid")
	case "measure":
		cfg := mustLoad(*cfgPath)
		e, err := cfg.Find("")
		if err != nil {
			log.Fatal(err)
		}
		c := &engine.Client{BaseURL: e.BaseURL, APIKey: e.APIKey(), Model: e.Model, ExtraBody: e.ExtraBody}
		printJSON(c.Measure(ctx, engine.Request{Prompt: "Reply with the single word: ready.", MaxTokens: 16}, 0, "measured"))
	case "set-docker-gpus":
		if flag.NArg() != 2 {
			log.Fatal("set-docker-gpus requires one container name")
		}
		cfg := mustLoad(*cfgPath)
		if err := runner.SetDockerGPUs(ctx, cfg.CacheDir, flag.Arg(1), strings.Split(os.Getenv("RIGMETRIC_GPU_UUIDS"), ",")); err != nil {
			log.Fatal(err)
		}
	case "run":
		cfg := mustLoad(*cfgPath)
		if err := cfg.Validate(); err != nil {
			log.Fatalf("configuration problem: %v", err)
		}
		if err := serve(ctx, cfg, *cfgPath, stop); err != nil && !errors.Is(err, context.Canceled) {
			log.Fatal(err)
		}
	default:
		flag.Usage()
		os.Exit(2)
	}
}

func envOr(key, def string) string {
	if v := os.Getenv(key); v != "" {
		return v
	}
	return def
}

func mustLoad(path string) *config.Config {
	cfg, err := config.Load(path)
	if err != nil {
		log.Fatalf("cannot load %s: %v", path, err)
	}
	return cfg
}

func printJSON(v interface{}) {
	enc := json.NewEncoder(os.Stdout)
	enc.SetIndent("", "  ")
	_ = enc.Encode(v)
}

// executor runs one job at a time and lets the server cancel it.
type executor struct {
	mu     sync.Mutex
	active string
	cancel context.CancelCauseFunc
	run    *runner.Runner
	link   *link.Link
}

func (x *executor) ActiveJob() string {
	x.mu.Lock()
	defer x.mu.Unlock()
	return x.active
}

// Cancel stops a job the server cancelled; the cause tells a cancel apart from the agent stopping.
func (x *executor) Cancel(id string) { x.CancelReason(id, "") }
func (x *executor) CancelReason(id, reason string) {
	x.mu.Lock()
	defer x.mu.Unlock()
	if x.active == id && x.cancel != nil {
		if strings.Contains(reason, "budget") {
			x.cancel(fmt.Errorf("%w: %s", engine.ErrBudget, reason))
		} else {
			x.cancel(runner.ErrJobCancelled)
		}
	}
}

// begin claims the executor for a job; it reports false when another job is active.
func (x *executor) begin(parent context.Context, id string) (context.Context, bool) {
	x.mu.Lock()
	defer x.mu.Unlock()
	if x.active != "" {
		return nil, false
	}
	ctx, cancel := context.WithCancelCause(parent)
	x.active, x.cancel = id, cancel
	return ctx, true
}

func (x *executor) end() {
	x.mu.Lock()
	if x.cancel != nil {
		x.cancel(nil)
	}
	x.active, x.cancel = "", nil
	x.mu.Unlock()
}

func (x *executor) Start(parent context.Context, id string, steps []link.Message) {
	ctx, ok := x.begin(parent, id)
	if !ok {
		x.link.Reliable(parent, link.Message{"type": "job.finish", "job_id": id, "status": "failed", "reason": "the agent is already running another job"})
		return
	}
	defer x.end()
	x.runSteps(ctx, parent, id, steps)
}

// withStepIndex returns a copy of a step's parameters carrying the step's index, which the step records with its runs. It must be a copy, so
// the job's own steps are never changed.
func withStepIndex(params map[string]interface{}, i int) map[string]interface{} {
	out := make(map[string]interface{}, len(params)+1)
	for k, v := range params {
		out[k] = v
	}
	out["_step_index"] = i
	return out
}

// runSteps runs the plan in order. A failed step is recorded and the rest still run, so one broken test cannot hide the others' results;
// the job then finishes as failed with every failed step named. Cancellation, a spent budget and an agent shutdown still stop it at once.
func (x *executor) runSteps(ctx, parent context.Context, id string, steps []link.Message) {
	var failed []string
	for i := 0; i < len(steps); i++ {
		step := steps[i]
		test, _ := step["test"].(string)
		params, _ := step["params"].(map[string]interface{})
		params = withStepIndex(params, i)
		x.link.Reliable(parent, link.Message{"type": "job.progress", "job_id": id, "progress": map[string]interface{}{"step_index": i, "step": test, "steps": len(steps)}})
		log.Printf("job %s step %d/%d: %s", id, i+1, len(steps), test)
		if err := x.run.Step(ctx, id, test, params); err != nil {
			if errors.Is(err, engine.ErrBudget) || errors.Is(context.Cause(ctx), engine.ErrBudget) {
				x.link.Reliable(parent, link.Message{"type": "job.finish", "job_id": id, "status": "failed", "reason": "stopped by budget"})
				return
			}
			if ctx.Err() != nil {
				x.link.Reliable(parent, link.Message{"type": "job.finish", "job_id": id, "status": "cancelled", "reason": "cancelled by the server"})
				return
			}
			failed = append(failed, fmt.Sprintf("step %d (%s): %v", i+1, test, err))
			log.Printf("job %s step %d/%d failed, carrying on: %v", id, i+1, len(steps), err)
		}
	}
	if len(failed) > 0 {
		x.link.Reliable(parent, link.Message{"type": "job.finish", "job_id": id, "status": "failed", "reason": strings.Join(failed, "; ")})
		return
	}
	x.link.Reliable(parent, link.Message{"type": "job.finish", "job_id": id, "status": "done"})
}

// Update replaces the agent's executable with the build the server named, then exits so the service manager starts the new one. It refuses while a
// job is running (the server only asks when the host is idle, but a job can start in between).
func (x *executor) Update(ctx context.Context, cfg *config.Config, file, path, sum string) {
	reply := func(ok bool, msg string) {
		x.link.Reliable(ctx, link.Message{"type": "agent.update.result", "ok": ok, "file": file, "error": msg})
	}
	if id := x.ActiveJob(); id != "" {
		reply(false, "a job is running on this host")
		return
	}
	exe, err := os.Executable()
	if err != nil {
		reply(false, err.Error())
		return
	}
	base, err := update.BaseURL(cfg.Server)
	if err != nil {
		reply(false, err.Error())
		return
	}
	if err := update.Apply(ctx, nil, base, path, cfg.Token, sum, exe); err != nil {
		log.Printf("agent update failed: %v", err)
		reply(false, err.Error())
		return
	}
	log.Printf("agent updated from %s; restarting", file)
	reply(true, "")
	time.Sleep(2 * time.Second) // let the result reach the server
	os.Exit(75)                 // a non-zero exit, so Restart=on-failure and Restart=always both start the new build
}

func refreshInventory(ctx context.Context, interval time.Duration, activeJob func() string, refresh func()) {
	ticker := time.NewTicker(interval)
	defer ticker.Stop()
	for {
		select {
		case <-ctx.Done():
			return
		case <-ticker.C:
			if activeJob() == "" {
				refresh()
			}
		}
	}
}

func serve(ctx context.Context, cfg *config.Config, cfgPath string, stop context.CancelFunc) error {
	url, _ := cfg.WebSocketURL()
	spool := cfg.SpoolDir
	if spool == "" {
		dir, err := os.UserCacheDir()
		if err != nil {
			dir = os.TempDir()
		}
		spool = filepath.Join(dir, "rigmetric-agent")
	}
	l := link.New(url, cfg.Token, filepath.Join(spool, "outbox.jsonl"))
	inv := map[string]interface{}{"os": runtime.GOOS, "arch": runtime.GOARCH}
	if !cfg.Cloud {
		inv = inventory.Collect(ctx)
	} else if inventory.DockerAvailable(ctx) {
		inv["docker"] = true
	}
	var invMu sync.Mutex // the inventory is looked at again when the server supplies engine keys
	currentInv := func() map[string]interface{} {
		invMu.Lock()
		defer invMu.Unlock()
		return inv
	}
	r := &runner.Runner{Cfg: cfg, Up: l, Hardware: currentInv}
	if d, _ := inv["docker"].(bool); d {
		r.Docker = true
	}
	x := &executor{run: r, link: l}
	selfSHA := ""
	if exe, err := os.Executable(); err == nil {
		selfSHA, _ = update.SHA256File(exe)
	}
	if !cfg.Cloud {
		inventory.Catalog(ctx, inv, cfg)
	}
	hello := func() link.Message {
		cur := currentInv()
		caps := inventory.Capabilities(cur)
		if cfg.Cloud {
			caps = append(caps, "cloud")
		}
		return link.Message{"cloud": cfg.Cloud, "os": cur["os"], "arch": cur["arch"], "agent_version": version, "agent_sha256": selfSHA, "hardware": cur, "capabilities": caps, "engines": config.EngineSummaries(cfg)}
	}
	l.Hello = hello
	var refreshMu sync.Mutex
	refresh := func() {
		refreshMu.Lock()
		defer refreshMu.Unlock()
		x.mu.Lock()
		if x.active != "" {
			x.mu.Unlock()
			return
		}
		// Keep a new job from starting halfway through a discovery scan.
		next := inventory.Collect(ctx)
		inventory.Catalog(ctx, next, cfg)
		invMu.Lock()
		inv = next
		invMu.Unlock()
		x.mu.Unlock()
		message := hello()
		message["type"] = "inventory"
		l.Reliable(ctx, message)
	}
	if !cfg.Cloud {
		go refreshInventory(ctx, time.Minute, x.ActiveJob, refresh)
	}
	discovery.SetListenerProbing(cfg.Discover.ProbeListeners == nil || *cfg.Discover.ProbeListeners)
	l.OnDiscovery = func(on bool) { discovery.SetListenerProbing(on) } // applies from the next scan
	l.OnEngineConfig = func(engines []config.Engine) {
		cfg.SetCloudEngines(engines)
		message := hello()
		message["type"] = "inventory"
		l.Reliable(ctx, message)
	}
	// Keys set under Hardware in the web interface: keep them in memory, then look at the engines again so ones that need a key show their models.
	l.OnEngineKeys = func(keys map[string]string) {
		if !config.SetServerKeys(keys) {
			return
		}
		if cfg.Cloud {
			message := hello()
			message["type"] = "inventory"
			l.Reliable(ctx, message)
			return
		}
		go refresh()
	}
	l.ActiveJob = x.ActiveJob
	l.OnUpdate = func(file, path, sum string) { x.Update(ctx, cfg, file, path, sum) }
	l.OnJobStart = func(id string, steps []link.Message) { x.Start(ctx, id, steps) }
	l.OnCancel = x.Cancel
	l.OnCancelReason = x.CancelReason

	exePath, _ := os.Executable()
	l.OnUninstall = func() {
		cgroup, _ := os.ReadFile("/proc/self/cgroup")
		plan := uninstall.Paths(cfgPath, exePath, string(cgroup), cfg)
		log.Printf("uninstall requested: removing %d files and %d directories", len(plan.Files), len(plan.Dirs))
		if err := uninstall.Run(plan); err != nil {
			log.Printf("uninstall failed: %v", err)
		}
		stop()
	}

	sampler := telemetry.NewSampler()
	go func() {
		tick, beat := time.NewTicker(time.Duration(cfg.TelemetryIntervalSeconds)*time.Second), time.NewTicker(15*time.Second)
		defer tick.Stop()
		defer beat.Stop()
		for {
			select {
			case <-ctx.Done():
				return
			case <-tick.C:
				l.Telemetry(ctx, r.RunID(), sampler.Sample(ctx))
			case <-beat.C:
				l.Reliable(ctx, link.Message{"type": "heartbeat"})
			}
		}
	}()
	log.Printf("RigMetric agent %s connecting to %s", version, url)
	l.Run(ctx)
	return ctx.Err()
}
