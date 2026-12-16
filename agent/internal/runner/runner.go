// Package runner executes the steps of a job against a local engine and streams every request to the server as it completes.
package runner

import (
	"context"
	"crypto/rand"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
	"net/url"
	"os"
	"os/exec"
	"strings"
	"sync"
	"sync/atomic"
	"time"

	"rigmetric/agent/internal/config"
	"rigmetric/agent/internal/engine"
	"rigmetric/agent/internal/quality"
)

// Message is a JSON object for the server.
type Message = map[string]interface{}

// toolEnvironment keeps controller access out of model-facing subprocesses.
func toolEnvironment() []string {
	var env []string
	for _, value := range os.Environ() {
		name, _, _ := strings.Cut(value, "=")
		switch name {
		case "RIGMETRIC_AGENT_TOKEN", "RIGMETRIC_ACCESS_PASSWORD":
			continue
		}
		env = append(env, value)
	}
	return env
}

// Uplink is what the runner needs from the server link (a fake in tests).
type Uplink interface {
	StartRun(ctx context.Context, jobID string, run Message) (string, error)
	Reliable(ctx context.Context, m Message)
}

// ErrUnsupported marks a step this agent build or host cannot run. The job fails with the reason; a step is never skipped silently.
var ErrUnsupported = errors.New("unsupported")

// ErrJobCancelled is the cancellation cause the executor uses when the server cancels a job, so a cancel can be told apart from the agent stopping.
var ErrJobCancelled = errors.New("cancelled by the server")

// Runner holds what steps share.
type Runner struct {
	budgetMu    sync.Mutex
	budgetJobID string
	budgets     map[string]*cloudBudget
	jobID       string
	stepIndex   int
	clientsMu   sync.Mutex
	stepClients []*engine.Client

	Cfg         *config.Config
	Up          Uplink
	Hardware    func() Message // inventory for the run record
	DockerReady func(context.Context) bool
	Grader      quality.Grader // sandbox for code answers; built on first use when Docker is available

	checksMu  sync.Mutex
	checks    map[string]quality.TemplateCheck // template probes already run in this job, by engine target
	checksJob string

	testID     string  // the test the current step runs (for example quality.coding), recorded with its runs
	gpuSel     Message // the GPUs the current step was restricted to, recorded with its runs
	gpuApplied string  // engine and GPU selection the engine was last started with

	CurrentRun atomic.Value // string: the run id telemetry should be tagged with
}

func (r *Runner) setRun(id string) { r.CurrentRun.Store(id) }

// RunID returns the run being measured, or empty.
func (r *Runner) RunID() string {
	s, _ := r.CurrentRun.Load().(string)
	return s
}

func intParam(p Message, key string, def int) int {
	switch v := p[key].(type) {
	case float64:
		return int(v)
	case int:
		return v
	}
	return def
}

func floatParam(p Message, key string, def float64) float64 {
	switch v := p[key].(type) {
	case float64:
		return v
	case int:
		return float64(v)
	}
	return def
}

func intList(p Message, key string, def []int) []int {
	raw, ok := p[key].([]interface{})
	if !ok {
		if n := intParam(p, key, -1); n >= 0 {
			return []int{n}
		}
		return def
	}
	var out []int
	for _, v := range raw {
		if f, ok := v.(float64); ok {
			out = append(out, int(f))
		}
	}
	if len(out) == 0 {
		return def
	}
	return out
}

func nonce() string {
	b := make([]byte, 6)
	_, _ = rand.Read(b)
	return hex.EncodeToString(b)
}

const filler = "The reef survey logged tidal height, salinity and water temperature for each of the forty monitoring stations along the coast. "

// buildPrompt makes a prompt of about `tokens` tokens. A random prefix defeats prompt caching so every request really processes its prompt.
func buildPrompt(chars int) string {
	var b strings.Builder
	fmt.Fprintf(&b, "[request %s] ", nonce())
	for b.Len() < chars {
		b.WriteString(filler)
	}
	s := b.String()
	if len(s) > chars && chars > 0 {
		s = s[:chars] // exact length, so calibration can converge on small targets
	}
	return s + "\nWrite a long, detailed story about a lighthouse keeper, and keep writing until you are stopped."
}

// Calibrate finds a prompt whose real token count (as the server counts it) is within 3% of target, using up to four one-token requests.
// It returns the prompt length in characters and the measured token count; tokens is 0 when the server reports no usage.
func Calibrate(ctx context.Context, c engine.ModelClient, target int) (chars int, tokens int) {
	chars = target * 4
	for i := 0; i < 4; i++ {
		s := c.Measure(ctx, engine.Request{Prompt: buildPrompt(chars), MaxTokens: 1}, -100-i, "calibration")
		if !s.OK || s.PromptTokens == nil || *s.PromptTokens == 0 {
			return chars, 0
		}
		tokens = *s.PromptTokens
		diff := float64(tokens-target) / float64(target)
		if diff < 0.03 && diff > -0.03 {
			return chars, tokens
		}
		chars = int(float64(chars) * float64(target) / float64(tokens))
	}
	return chars, tokens
}

func (r *Runner) client(e config.Engine) *engine.Client {
	c := &engine.Client{BaseURL: e.BaseURL, Kind: e.Kind, Headers: e.Headers, Concurrency: e.Concurrency, APIKey: e.APIKey(), Model: e.Model, ExtraBody: e.ExtraBody, HTTP: &http.Client{Timeout: time.Duration(e.RequestTimeout) * time.Second}}
	if e.ProviderID != "" && c.Concurrency < 1 {
		c.Concurrency = 1
	}
	if e.ProviderID != "" {
		r.meter(c, e)
	}
	r.clientsMu.Lock()
	r.stepClients = append(r.stepClients, c)
	r.clientsMu.Unlock()
	return c
}
func (r *Runner) clientError() error {
	r.clientsMu.Lock()
	defer r.clientsMu.Unlock()
	for _, c := range r.stepClients {
		if err := c.Err(); err != nil {
			return err
		}
	}
	return nil
}

func (r *Runner) runMeta(ctx context.Context, e config.Engine, c *engine.Client, kind string, settings Message) Message {
	if e.EngineVersion == "" && e.ProviderID == "" {
		e.EngineVersion = c.GetEngineVersion(ctx, e.EngineName)
	}
	hw := Message{}
	if r.Hardware != nil && e.ProviderID == "" {
		hw = r.Hardware()
	}
	if e.ProviderID != "" {
		settings["cloud"] = Message{"step_index": r.stepIndex, "provider_id": e.ProviderID, "model_id": e.ModelID, "prices": e.Prices, "budget_enabled": e.BudgetEnabled, "job_cap_usd": e.JobCapUSD, "monthly_cap_usd": e.MonthlyCapUSD}
	}
	if r.gpuSel != nil {
		merged := Message{"gpus": r.gpuSel}
		for k, v := range settings {
			merged[k] = v
		}
		settings = merged
	}
	if r.testID != "" {
		with := Message{"test": r.testID}
		for k, v := range settings {
			with[k] = v
		}
		settings = with
	}
	return Message{"kind": kind, "engine": e.EngineName, "engine_version": e.EngineVersion, "family": e.Family, "model": e.Model, "quantisation": e.Quantisation,
		"gpu_mode": e.GPUMode, "context": e.Context, "tags": e.Tags, "settings": settings, "hardware": hw}
}

// send streams one sample to the server straight away, so the browser shows progress live.
func (r *Runner) send(ctx context.Context, runID string, s engine.Sample) {
	r.Up.Reliable(ctx, Message{"type": "run.samples", "run_id": runID, "samples": []engine.Sample{s}})
}

func (r *Runner) finish(ctx context.Context, runID, status string, summary Message) {
	if err := r.clientError(); err != nil {
		status = "failed"
		if errors.Is(err, engine.ErrBudget) {
			status = "stopped by budget"
		}
		summary["error"] = err.Error()
	}
	if errors.Is(context.Cause(ctx), engine.ErrBudget) {
		status = "stopped by budget"
		summary["error"] = context.Cause(ctx).Error()
	}
	r.Up.Reliable(ctx, Message{"type": "run.finish", "run_id": runID, "status": status, "summary": summary})
	r.setRun("")
}

// Result of a step.
type Result struct {
	Status string
	Reason string
}

// Step runs one plan step.
func (r *Runner) Step(ctx context.Context, jobID, test string, params Message) (result error) {
	r.jobID = jobID
	r.stepIndex = intParam(params, "_step_index", 0)
	r.clientsMu.Lock()
	r.stepClients = nil
	r.clientsMu.Unlock()
	defer func() {
		if err := r.clientError(); err != nil {
			result = err
		}
	}()
	r.testID = test
	e, err := r.Cfg.Find(fmt.Sprint(params["engine"]))
	if params["engine"] == nil {
		e, err = r.Cfg.Find("")
	}
	if err != nil {
		return err
	}
	if e.ProviderID != "" && params["_cloud"] != nil {
		raw, encodeErr := json.Marshal(params["_cloud"])
		if encodeErr != nil {
			return encodeErr
		}
		var snapshot config.Engine
		if json.Unmarshal(raw, &snapshot) != nil || snapshot.Name != e.Name || snapshot.ProviderID != e.ProviderID {
			return errors.New("invalid cloud job configuration")
		}
		e = snapshot
	}
	if e.ProviderID != "" {
		if !r.Cfg.Cloud || !e.Runnable {
			return errors.New("cloud provider is disabled or has no key")
		}
		if (params["base_url"] != nil && params["base_url"] != e.BaseURL) || (params["model"] != nil && params["model"] != e.Model) || len(intList(params, "gpus", nil)) > 0 {
			return errors.New("cloud endpoint, model and GPU overrides are not supported")
		}
		if test == "speed.multi" || test == "load.coldstart" {
			return fmt.Errorf("%w: %s is a local hardware test", ErrUnsupported, test)
		}
	}
	// Apply per-step overrides so a discovered endpoint and model can be tested without editing the config.
	ee := e
	if params["context"] != nil {
		n := intParam(params, "context", 0)
		if n <= 0 || (e.Context > 0 && n > e.Context) {
			return errors.New("context must be positive and within the configured engine capacity")
		}
		ee.Context = n
	}
	if v, ok := params["base_url"].(string); ok && v != "" {
		ee.BaseURL = v
	}
	if v, ok := params["model"].(string); ok && v != "" {
		ee.Model = v
	}
	// One shared endpoint (llama-swap) serves many models, so a step labels its own family and quantisation.
	if v, ok := params["family"].(string); ok && v != "" {
		ee.Family = v
	}
	if v, ok := params["quantisation"].(string); ok && v != "" {
		ee.Quantisation = v
	}
	if test != "speed.multi" {
		if err := r.applyGPUs(ctx, &ee, params); err != nil {
			return err
		}
	}
	switch test {
	case "speed.short":
		return r.speed(ctx, jobID, ee, []int{intParam(params, "prompt_tokens", 256)}, params, false)
	case "speed.context":
		return r.speed(ctx, jobID, ee, intList(params, "prompt_tokens", []int{2000, 8000, 16000, 32000}), params, true)
	case "speed.multi":
		return r.speedMulti(ctx, jobID, params)
	case "load.concurrency":
		return r.concurrency(ctx, jobID, ee, params)
	case "load.coldstart":
		return r.coldStart(ctx, jobID, ee, params)
	}
	if name, ok := strings.CutPrefix(test, "quality."); ok {
		return r.quality(ctx, jobID, ee, name, params)
	}
	return fmt.Errorf("%w: this agent cannot run %q yet", ErrUnsupported, test)
}

func (r *Runner) speed(ctx context.Context, jobID string, e config.Engine, lengths []int, p Message, ladder bool) error {
	c := r.client(e)
	out, warm, runs := intParam(p, "output_tokens", 256), intParam(p, "warmup", 1), intParam(p, "runs", 3)
	if ladder && p["output_tokens"] == nil {
		out = 128
	}
	if ladder && p["runs"] == nil {
		runs = 1
	}
	for _, target := range lengths {
		if ctx.Err() != nil {
			return ctx.Err()
		}
		chars, actual := target*4, 0
		if p["_connection_test"] != true {
			chars, actual = Calibrate(ctx, c, target)
		}
		settings := Message{"prompt_tokens_target": target, "output_tokens": out, "warmup": warm, "runs": runs, "calibration_requests": "up to 4, not recorded as samples",
			"cache_defeated": "random prefix per request", "fixed_length": "ignore_eos on local engines and a long-form prompt", "timing": "stream"}
		if actual == 0 {
			settings["prompt_tokens_estimated"] = true
		}
		id, err := r.Up.StartRun(ctx, jobID, r.runMeta(ctx, e, c, "speed", settings))
		if err != nil {
			return err
		}
		r.setRun(id)
		okCount, firstErr, lengthProblem := 0, "", ""
		for i := 0; i < warm+runs && c.Err() == nil; i++ {
			phase, seq := "measured", i-warm
			if i < warm {
				phase, seq = "warmup", -1-i
			}
			s := c.Measure(ctx, engine.Request{Prompt: buildPrompt(chars), MaxTokens: out, IgnoreEOS: true}, seq, phase)
			r.send(ctx, id, s)
			if phase == "measured" {
				if s.OK {
					okCount++
					if lengthProblem == "" {
						lengthProblem = speedLengthProblem(s, out)
					}
				} else if firstErr == "" {
					firstErr = s.Error
				}
			}
			if ctx.Err() != nil {
				r.finish(ctx, id, "interrupted", Message{"error": "cancelled"})
				return ctx.Err()
			}
		}
		status, summary := speedFinish(okCount, firstErr, lengthProblem)
		r.finish(ctx, id, status, summary)
	}
	return nil
}

// speedFinish distinguishes an unusable run from a run whose measured output length cannot count towards rankings.
func speedFinish(okCount int, firstErr, lengthProblem string) (string, Message) {
	summary := Message{"error": nilIfEmpty(firstErr), "measured_ok": okCount}
	switch {
	case okCount == 0:
		return "failed", summary
	case lengthProblem != "":
		summary["validity"] = Message{"status": "invalid", "reasons": []string{lengthProblem}}
		return "invalid", summary
	}
	summary["validity"] = Message{"status": "complete"}
	return "complete", summary
}

func speedLengthProblem(s engine.Sample, want int) string {
	if s.OutputTokens == nil || s.Extra["output_tokens_source"] == "stream chunks" {
		return "the engine did not report how many tokens it generated"
	}
	got := *s.OutputTokens
	if got < want {
		return fmt.Sprintf("a speed sample was shorter than the %d tokens asked for (got %d)", want, got)
	}
	if got > want {
		return fmt.Sprintf("a speed sample was longer than the %d tokens asked for (got %d)", want, got)
	}
	return ""
}

func (r *Runner) speedMulti(ctx context.Context, jobID string, p Message) error {
	targetsRaw, ok := p["targets"].([]interface{})
	if !ok || len(targetsRaw) < 2 {
		return errors.New("speed.multi requires at least 2 targets")
	}
	targets := make([]Message, len(targetsRaw))
	for i, v := range targetsRaw {
		if m, ok := v.(map[string]interface{}); ok {
			targets[i] = make(Message)
			for k, val := range m {
				targets[i][k] = val
			}
		} else {
			return errors.New("each target must be an object with engine, model, base_url")
		}
	}
	promptTokens := intParam(p, "prompt_tokens", 256)
	outTokens := intParam(p, "output_tokens", 128)
	warm, runs := intParam(p, "warmup", 1), intParam(p, "runs", 3)
	groupID := nonce()
	var wg sync.WaitGroup
	barrier := &sync.WaitGroup{}
	barrier.Add(len(targets))
	results := make([]error, len(targets))
	for i, t := range targets {
		wg.Add(1)
		go func(idx int, target Message) {
			defer wg.Done()
			name, _ := target["engine"].(string)
			e, err := r.Cfg.Find(name)
			if err != nil {
				barrier.Done()
				results[idx] = err
				return
			}
			if v, ok := target["base_url"].(string); ok && v != "" {
				e.BaseURL = v
			}
			if v, ok := target["model"].(string); ok && v != "" {
				e.Model = v
			}
			var peers []Message
			for j, pt := range targets {
				if j != idx {
					peers = append(peers, Message{"engine": pt["engine"], "model": pt["model"]})
				}
			}
			settings := Message{
				"prompt_tokens_target": promptTokens,
				"output_tokens":        outTokens,
				"warmup":               warm,
				"runs":                 runs,
				"concurrency": Message{
					"group_id": groupID,
					"models":   len(targets),
					"peers":    peers,
				},
				"fixed_length": "ignore_eos on local engines and a long-form prompt",
				"timing":       "stream",
			}
			c := r.client(e)
			chars, actual := Calibrate(ctx, c, promptTokens)
			if actual == 0 {
				settings["prompt_tokens_estimated"] = true
			}
			id, err := r.Up.StartRun(ctx, jobID, r.runMeta(ctx, e, c, "speed", settings))
			if err != nil {
				barrier.Done()
				results[idx] = err
				return
			}
			barrier.Done()
			barrier.Wait()
			r.setRun(id)
			okCount, firstErr, lengthProblem := 0, "", ""
			for i := 0; i < warm+runs && c.Err() == nil; i++ {
				phase, seq := "measured", i-warm
				if i < warm {
					phase, seq = "warmup", -1-i
				}
				s := c.Measure(ctx, engine.Request{Prompt: buildPrompt(chars), MaxTokens: outTokens, IgnoreEOS: true}, seq, phase)
				r.send(ctx, id, s)
				if phase == "measured" {
					if s.OK {
						okCount++
						if lengthProblem == "" {
							lengthProblem = speedLengthProblem(s, outTokens)
						}
					} else if firstErr == "" {
						firstErr = s.Error
					}
				}
				if ctx.Err() != nil {
					r.finish(ctx, id, "interrupted", Message{"error": "cancelled"})
					results[idx] = ctx.Err()
					return
				}
			}
			status, summary := speedFinish(okCount, firstErr, lengthProblem)
			r.finish(ctx, id, status, summary)
			results[idx] = nil
		}(i, t)
	}
	wg.Wait()
	for _, err := range results {
		if err != nil {
			return err
		}
	}
	return nil
}

func nilIfEmpty(s string) interface{} {
	if s == "" {
		return nil
	}
	return s
}

// load runs `total` requests with up to `workers` at once, starting each at its scheduled offset (zero offsets = as fast as workers free up).
func (r *Runner) load(ctx context.Context, c engine.ModelClient, id string, chars, out, total, workers int, gap time.Duration) (okCount int, firstErr string, tokens int, wall time.Duration) {
	var mu sync.Mutex
	sem := make(chan struct{}, workers)
	var wg sync.WaitGroup
	start := time.Now()
	for i := 0; i < total && ctx.Err() == nil && c.Err() == nil; i++ {
		if gap > 0 && i > 0 {
			select {
			case <-time.After(gap):
			case <-ctx.Done():
			}
		}
		sem <- struct{}{}
		wg.Add(1)
		go func(seq int) {
			defer wg.Done()
			defer func() { <-sem }()
			s := c.Measure(ctx, engine.Request{Prompt: buildPrompt(chars), MaxTokens: out, IgnoreEOS: true}, seq, "measured")
			r.send(ctx, id, s)
			mu.Lock()
			if s.OK {
				okCount++
				if s.OutputTokens != nil {
					tokens += *s.OutputTokens
				}
			} else if firstErr == "" {
				firstErr = s.Error
			}
			mu.Unlock()
		}(i)
	}
	wg.Wait()
	return okCount, firstErr, tokens, time.Since(start)
}

func (r *Runner) concurrency(ctx context.Context, jobID string, e config.Engine, p Message) error {
	c := r.client(e)
	levels, total, out := intList(p, "concurrency", []int{1, 2, 4}), intParam(p, "requests", 10), intParam(p, "output_tokens", 128)
	chars, actual := Calibrate(ctx, c, intParam(p, "prompt_tokens", 550))
	for _, level := range levels {
		if ctx.Err() != nil {
			return ctx.Err()
		}
		for w := 0; w < intParam(p, "warmup", 1); w++ { // warm-up requests are not recorded
			c.Measure(ctx, engine.Request{Prompt: buildPrompt(chars), MaxTokens: out, IgnoreEOS: true}, -1, "warmup")
		}
		id, err := r.Up.StartRun(ctx, jobID, r.runMeta(ctx, e, c, "load", Message{"mode": "concurrency", "concurrency": level, "requests": total, "output_tokens": out, "prompt_tokens_actual": actual}))
		if err != nil {
			return err
		}
		r.setRun(id)
		ok, firstErr, tokens, wall := r.load(ctx, c, id, chars, out, total, level, 0)
		status := "complete"
		if ok == 0 {
			status = "failed"
		}
		r.finish(ctx, id, status, Message{"concurrency": level, "request_count": total, "ok_count": ok, "duration_s": wall.Seconds(), "error": nilIfEmpty(firstErr),
			"output_token_throughput": float64(tokens) / wall.Seconds(), "request_throughput": float64(ok) / wall.Seconds()})
	}
	return nil
}

func runCmd(ctx context.Context, argv []string) error {
	if len(argv) == 0 {
		return errors.New("no command configured")
	}
	cmd := exec.CommandContext(ctx, argv[0], argv[1:]...)
	cmd.Env = toolEnvironment()
	return cmd.Run()
}

func validateURL(raw string) error {
	if raw == "" {
		return errors.New("url is empty")
	}
	u, err := url.Parse(raw)
	if err != nil {
		return fmt.Errorf("invalid url %q: %w", raw, err)
	}
	if u.Scheme != "http" && u.Scheme != "https" {
		return fmt.Errorf("url %q has disallowed scheme %q (only http and https are allowed)", raw, u.Scheme)
	}
	return nil
}

func waitReady(ctx context.Context, e config.Engine) (time.Duration, error) {
	url := e.ReadyURL
	if url == "" {
		url = strings.TrimRight(e.BaseURL, "/") + "/v1/models"
	}
	if err := validateURL(url); err != nil {
		return 0, err
	}
	start, deadline := time.Now(), time.Now().Add(time.Duration(e.ReadyTimeoutS)*time.Second)
	for time.Now().Before(deadline) {
		req, _ := http.NewRequestWithContext(ctx, http.MethodGet, url, nil)
		if key := e.APIKey(); key != "" {
			req.Header.Set("Authorization", "Bearer "+key)
		}
		if resp, err := http.DefaultClient.Do(req); err == nil {
			resp.Body.Close()
			if resp.StatusCode == http.StatusOK {
				return time.Since(start), nil
			}
		}
		select {
		case <-time.After(500 * time.Millisecond):
		case <-ctx.Done():
			return 0, ctx.Err()
		}
	}
	return 0, errors.New("the engine did not become ready in time")
}

// coldStart stops and starts the engine with the commands in its configuration, then times the first request after it reports ready.
func (r *Runner) coldStart(ctx context.Context, jobID string, e config.Engine, p Message) error {
	if len(e.StartCmd) == 0 || len(e.StopCmd) == 0 {
		return fmt.Errorf("%w: engine %q needs start_cmd and stop_cmd in the agent configuration for a cold start test", ErrUnsupported, e.Name)
	}
	c := r.client(e)
	repeats, out := intParam(p, "repeats", 3), intParam(p, "output_tokens", 64)
	chars := intParam(p, "prompt_tokens", 256) * 4
	id, err := r.Up.StartRun(ctx, jobID, r.runMeta(ctx, e, c, "load", Message{"mode": "coldstart", "repeats": repeats, "output_tokens": out}))
	if err != nil {
		return err
	}
	r.setRun(id)
	ok, firstErr := 0, ""
	for i := 0; i < repeats && ctx.Err() == nil; i++ {
		if err := runCmd(ctx, e.StopCmd); err != nil {
			firstErr = "stop failed: " + err.Error()
			break
		}
		if err := runCmd(ctx, e.StartCmd); err != nil {
			firstErr = "start failed: " + err.Error()
			break
		}
		ready, err := waitReady(ctx, e)
		if err != nil {
			firstErr = err.Error()
			break
		}
		s := c.Measure(ctx, engine.Request{Prompt: buildPrompt(chars), MaxTokens: out, IgnoreEOS: true}, i, "measured")
		if s.Extra == nil {
			s.Extra = map[string]interface{}{}
		}
		s.Extra["ready_seconds"] = ready.Seconds()
		r.send(ctx, id, s)
		if s.OK {
			ok++
		} else if firstErr == "" {
			firstErr = s.Error
		}
	}
	status := "complete"
	if ok == 0 {
		status = "failed"
	}
	r.finish(ctx, id, status, Message{"ok_count": ok, "error": nilIfEmpty(firstErr)})
	return nil
}

func str(m map[string]interface{}, k, def string) string {
	if v, ok := m[k].(string); ok && v != "" {
		return v
	}
	return def
}

func strList(m map[string]interface{}, k string) []string {
	raw, ok := m[k].([]interface{})
	if !ok {
		return nil
	}
	var out []string
	for _, v := range raw {
		if s, ok := v.(string); ok {
			out = append(out, s)
		}
	}
	return out
}

func copyParams(params Message) Message {
	out := Message{}
	for k, v := range params {
		out[k] = v
	}
	return out
}
