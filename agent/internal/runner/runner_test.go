package runner

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"runtime"
	"strings"
	"sync"
	"testing"

	"rigmetric/agent/internal/config"
	"rigmetric/agent/internal/engine"
	"rigmetric/agent/internal/inventory"
)

type fakeUp struct {
	mu   sync.Mutex
	runs []Message
	msgs []Message
}

func (f *fakeUp) StartRun(_ context.Context, _ string, run Message) (string, error) {
	f.mu.Lock()
	defer f.mu.Unlock()
	f.runs = append(f.runs, run)
	return fmt.Sprintf("run-%d", len(f.runs)), nil
}
func (f *fakeUp) Reliable(_ context.Context, m Message) {
	f.mu.Lock()
	f.msgs = append(f.msgs, m)
	f.mu.Unlock()
}

func (f *fakeUp) of(kind string) []Message {
	f.mu.Lock()
	defer f.mu.Unlock()
	var out []Message
	for _, m := range f.msgs {
		if m["type"] == kind {
			out = append(out, m)
		}
	}
	return out
}

// engineFake counts tokens the way a tokenizer roughly would (1 per 4 characters) so calibration has something real to converge on,
// and records whether any two prompts were identical (which would let a prompt cache skip the work).
func engineFake(t *testing.T) (*httptest.Server, *[]string) {
	var mu sync.Mutex
	prompts := []string{}
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path == "/v1/models" {
			w.WriteHeader(200)
			return
		}
		var body struct {
			Messages  []struct{ Content string } `json:"messages"`
			MaxTokens int                        `json:"max_tokens"`
		}
		_ = json.NewDecoder(r.Body).Decode(&body)
		p := body.Messages[0].Content
		mu.Lock()
		prompts = append(prompts, p)
		mu.Unlock()
		w.Header().Set("Content-Type", "text/event-stream")
		n := body.MaxTokens
		for i := 0; i < n; i++ {
			fmt.Fprint(w, "data: {\"choices\":[{\"delta\":{\"content\":\"x\"}}]}\n\n")
			w.(http.Flusher).Flush()
		}
		fmt.Fprintf(w, "data: {\"choices\":[],\"usage\":{\"prompt_tokens\":%d,\"completion_tokens\":%d}}\n\ndata: [DONE]\n\n", len(p)/4+8, n)
	}))
	t.Cleanup(srv.Close)
	return srv, &prompts
}

func cfg(url string) *config.Config {
	return &config.Config{Engines: []config.Engine{{Name: "e", BaseURL: url, Model: "m", EngineName: "Fake", Family: "fam", Quantisation: "Q4", GPUMode: "a5000", Tags: []string{"Coding"}, RequestTimeout: 30, ReadyTimeoutS: 5}}}
}

func TestCalibrationHitsTheRequestedPromptLength(t *testing.T) {
	srv, _ := engineFake(t)
	r := &Runner{Cfg: cfg(srv.URL), Up: &fakeUp{}}
	for _, target := range []int{256, 2000, 8000} {
		chars, tokens := Calibrate(context.Background(), r.client(r.Cfg.Engines[0]), target)
		if tokens == 0 || float64(tokens) < float64(target)*0.97 || float64(tokens) > float64(target)*1.03 || chars <= 0 {
			t.Errorf("target %d: got %d tokens from %d chars", target, tokens, chars)
		}
	}
}

func TestSpeedShortRecordsWarmupAndMeasuredSamplesAndNeverRepeatsAPrompt(t *testing.T) {
	srv, prompts := engineFake(t)
	up := &fakeUp{}
	r := &Runner{Cfg: cfg(srv.URL), Up: up}
	if err := r.Step(context.Background(), "j", "speed.short", Message{"prompt_tokens": float64(300), "output_tokens": float64(6), "warmup": float64(1), "runs": float64(3)}); err != nil {
		t.Fatal(err)
	}
	if len(up.runs) != 1 || up.runs[0]["kind"] != "speed" || up.runs[0]["family"] != "fam" || up.runs[0]["quantisation"] != "Q4" {
		t.Fatalf("run meta: %+v", up.runs)
	}
	samples := up.of("run.samples")
	if len(samples) != 4 {
		t.Fatalf("want 1 warm-up + 3 measured, got %d", len(samples))
	}
	var phases []string
	for _, m := range samples {
		phases = append(phases, m["samples"].([]engine.Sample)[0].Phase)
	}
	if strings.Join(phases, ",") != "warmup,measured,measured,measured" {
		t.Fatalf("phases %v", phases)
	}
	fin := up.of("run.finish")
	if len(fin) != 1 || fin[0]["status"] != "complete" || fin[0]["run_id"] != "run-1" {
		t.Fatalf("finish: %+v", fin)
	}
	seen := map[string]bool{}
	for _, p := range *prompts {
		if seen[p] {
			t.Fatal("an identical prompt was sent twice; a prompt cache could skip the work")
		}
		seen[p] = true
	}
	if r.RunID() != "" {
		t.Error("the current run id must be cleared after the run")
	}
}

func TestConcurrencyProducesLoadRunsWithThroughput(t *testing.T) {
	srv, _ := engineFake(t)
	up := &fakeUp{}
	r := &Runner{Cfg: cfg(srv.URL), Up: up}
	if err := r.Step(context.Background(), "j", "load.concurrency", Message{"concurrency": []interface{}{float64(1), float64(3)}, "requests": float64(6), "output_tokens": float64(4), "warmup": float64(0)}); err != nil {
		t.Fatal(err)
	}
	fin := up.of("run.finish")
	if len(fin) != 2 {
		t.Fatalf("one run per concurrency level, got %d", len(fin))
	}
	for i, level := range []float64{1, 3} {
		s := fin[i]["summary"].(Message)
		if s["concurrency"] != int(level) && s["concurrency"] != level || s["ok_count"] != 6 || s["output_token_throughput"].(float64) <= 0 {
			t.Errorf("level %v summary: %+v", level, s)
		}
	}
	if err := r.Step(context.Background(), "j", "load.rate", Message{}); err == nil || !strings.Contains(err.Error(), "unsupported") {
		t.Errorf("the request-rate test was dropped and must say so: %v", err)
	}
}

func TestUnsupportedStepsAndFailuresAreReportedNotHidden(t *testing.T) {
	srv, _ := engineFake(t)
	r := &Runner{Cfg: cfg(srv.URL), Up: &fakeUp{}}
	if err := r.Step(context.Background(), "j", "agent.unknown", Message{}); err == nil || !strings.Contains(err.Error(), "unsupported") {
		t.Errorf("unsupported step must fail loudly: %v", err)
	}
	if err := r.Step(context.Background(), "j", "quality.coding", Message{}); err == nil || !strings.Contains(err.Error(), "no usable Docker") {
		t.Errorf("a code set on a host without Docker must say why: %v", err)
	}
	if err := r.Step(context.Background(), "j", "load.coldstart", Message{}); err == nil || !strings.Contains(err.Error(), "start_cmd") {
		t.Errorf("cold start without commands must say what is missing: %v", err)
	}
	up := &fakeUp{}
	dead := &Runner{Cfg: cfg("http://127.0.0.1:1"), Up: up}
	_ = dead.Step(context.Background(), "j", "speed.short", Message{"warmup": float64(0), "runs": float64(2), "output_tokens": float64(2)})
	fin := up.of("run.finish")
	if len(fin) != 1 || fin[0]["status"] != "failed" {
		t.Errorf("an unreachable engine must produce a failed run, not nothing: %+v", fin)
	}
}

func TestColdStartRestartsTheEngineAndTimesTheFirstRequest(t *testing.T) {
	srv, _ := engineFake(t)
	c := cfg(srv.URL)
	noop := []string{"true"}
	if runtime.GOOS == "windows" {
		noop = []string{"cmd", "/c", "exit", "0"}
	}
	c.Engines[0].StopCmd, c.Engines[0].StartCmd = noop, noop
	up := &fakeUp{}
	r := &Runner{Cfg: c, Up: up}
	if err := r.Step(context.Background(), "j", "load.coldstart", Message{"repeats": float64(2), "prompt_tokens": float64(64), "output_tokens": float64(3)}); err != nil {
		t.Fatal(err)
	}
	samples := up.of("run.samples")
	if len(samples) != 2 {
		t.Fatalf("want 2 samples, got %d", len(samples))
	}
	for _, m := range samples {
		s := m["samples"].([]engine.Sample)[0]
		if _, ok := s.Extra["ready_seconds"]; !ok || !s.OK {
			t.Errorf("a cold-start sample must carry ready_seconds: %+v", s)
		}
	}
	fin := up.of("run.finish")[0]
	if fin["status"] != "complete" || fin["summary"].(Message)["ok_count"] != 2 {
		t.Errorf("finish: %+v", fin)
	}
}

type fakeGrader struct{}

func (fakeGrader) Run(_ context.Context, program string) (bool, error) {
	return strings.Contains(program, "return a + b"), nil
}

func TestAnInjectedGraderIsUsedAsIs(t *testing.T) {
	r := &Runner{Cfg: cfg("http://127.0.0.1:1"), Up: &fakeUp{}, Grader: fakeGrader{}}
	if _, err := r.grader(context.Background()); err != nil {
		t.Errorf("an injected grader is used as is: %v", err)
	}
}

func TestStepOverridesBaseURLAndModel(t *testing.T) {
	srv, _ := engineFake(t)
	up := &fakeUp{}
	c := cfg(srv.URL)
	origBaseURL := c.Engines[0].BaseURL
	origModel := c.Engines[0].Model
	r := &Runner{Cfg: c, Up: up}
	if err := r.Step(context.Background(), "j", "speed.short", Message{"engine": "e", "base_url": "http://override:8080", "model": "override-model", "warmup": float64(0), "runs": float64(1), "output_tokens": float64(1)}); err != nil {
		t.Fatal(err)
	}
	if c.Engines[0].BaseURL != origBaseURL {
		t.Errorf("config base_url was mutated: %q", c.Engines[0].BaseURL)
	}
	if c.Engines[0].Model != origModel {
		t.Errorf("config model was mutated: %q", c.Engines[0].Model)
	}
	runMeta := up.runs[0]
	if runMeta["model"] != "override-model" {
		t.Errorf("run meta model should be the override: got %v", runMeta["model"])
	}
}

func TestSpeedMultiRunsTargetsConcurrentlyWithCorrectPeers(t *testing.T) {
	srv1, prompts1 := engineFake(t)
	srv2, prompts2 := engineFake(t)
	srv3, prompts3 := engineFake(t)
	up := &fakeUp{}
	r := &Runner{Cfg: cfg(srv1.URL), Up: up}
	err := r.Step(context.Background(), "j", "speed.multi", Message{
		"targets": []interface{}{
			Message{"engine": "e", "base_url": srv1.URL, "model": "m1"},
			Message{"engine": "e", "base_url": srv2.URL, "model": "m2"},
			Message{"engine": "e", "base_url": srv3.URL, "model": "m3"},
		},
		"prompt_tokens": float64(300),
		"output_tokens": float64(4),
		"warmup":        float64(1),
		"runs":          float64(1),
	})
	if err != nil {
		t.Fatal(err)
	}
	if len(up.runs) != 3 {
		t.Fatalf("want 3 runs, got %d", len(up.runs))
	}
	groupID := ""
	modelToRun := make(map[string]int)
	for i, run := range up.runs {
		model := run["model"].(string)
		modelToRun[model] = i
		settings := run["settings"].(Message)
		conc, ok := settings["concurrency"].(Message)
		if !ok {
			t.Fatalf("run %d missing concurrency settings: %+v", i, settings)
		}
		gid, _ := conc["group_id"].(string)
		if gid == "" {
			t.Errorf("run %d missing group_id", i)
		}
		if groupID == "" {
			groupID = gid
		} else if groupID != gid {
			t.Errorf("run %d has different group_id %s from first %s", i, gid, groupID)
		}
		mc := conc["models"]
		switch v := mc.(type) {
		case float64:
			if int(v) != 3 {
				t.Errorf("run %d models count is %v, want 3", i, v)
			}
		case int:
			if v != 3 {
				t.Errorf("run %d models count is %v, want 3", i, v)
			}
		default:
			t.Fatalf("run %d models is wrong type: %T", i, mc)
		}
		peers := conc["peers"]
		switch v := peers.(type) {
		case []map[string]interface{}:
			if len(v) != 2 {
				t.Fatalf("run %d peers count is %d, want 2", i, len(v))
			}
		default:
			t.Fatalf("run %d peers is wrong type: %T", i, peers)
		}
		for j, p := range peers.([]map[string]interface{}) {
			if model, ok := p["model"].(string); ok {
				if model == run["model"].(string) {
					t.Errorf("run %d peer %d model is %s, should be one of the OTHER models. All peers: %+v", i, j, model, peers)
				}
			}
		}
	}
	fin := up.of("run.finish")
	if len(fin) != 3 {
		t.Fatalf("want 3 finish messages, got %d", len(fin))
	}
	for _, f := range fin {
		if f["status"] != "complete" {
			t.Errorf("finish status: %+v", f)
		}
	}
	samples := up.of("run.samples")
	if len(samples) != 6 {
		t.Fatalf("want 6 samples (2 per run), got %d", len(samples))
	}
	for _, p := range []*[]string{prompts1, prompts2, prompts3} {
		if len(*p) == 0 {
			t.Errorf("engine received no prompts")
		}
	}
}

func TestGraderRecoversWhenLinuxDockerBecomesReady(t *testing.T) {
	if runtime.GOOS == "windows" {
		t.Skip("the fake Docker CLI is a POSIX shell script")
	}
	bin := t.TempDir()
	t.Setenv("PATH", bin)
	marker := filepath.Join(bin, "server-os")
	t.Setenv("DOCKER_SERVER_OS_FILE", marker)
	docker := `#!/bin/sh
case "$1" in
	version)
		read -r server_os < "$DOCKER_SERVER_OS_FILE" || exit 1
		printf '%s\n' "$server_os" ;;
	image) [ "$2" = inspect ] ;;
	*) exit 1 ;;
esac
`
	if err := os.WriteFile(filepath.Join(bin, "docker"), []byte(docker), 0700); err != nil {
		t.Fatal(err)
	}
	r := &Runner{DockerReady: inventory.DockerAvailable}
	ctx := context.Background()
	if _, err := r.grader(ctx); !errors.Is(err, ErrUnsupported) {
		t.Fatalf("Docker daemon unavailable: %v", err)
	}
	if err := os.WriteFile(marker, []byte("windows\n"), 0600); err != nil {
		t.Fatal(err)
	}
	if _, err := r.grader(ctx); !errors.Is(err, ErrUnsupported) {
		t.Fatalf("Windows Docker daemon: %v", err)
	}
	if err := os.WriteFile(marker, []byte("linux\n"), 0600); err != nil {
		t.Fatal(err)
	}
	if grader, err := r.grader(ctx); err != nil || grader == nil {
		t.Fatalf("Docker daemon recovered: %v", err)
	}
}
