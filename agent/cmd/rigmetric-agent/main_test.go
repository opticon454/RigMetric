package main

import (
	"context"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"time"

	"rigmetric/agent/internal/config"
	"rigmetric/agent/internal/link"
	"rigmetric/agent/internal/runner"
)

func TestRefreshInventoryWaitsForIdleAndStopsOnCancellation(t *testing.T) {
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	var busy atomic.Bool
	busy.Store(true)
	checked := make(chan struct{}, 1)
	refreshed := make(chan struct{}, 1)
	done := make(chan struct{})
	go func() {
		defer close(done)
		refreshInventory(ctx, time.Millisecond, func() string {
			select {
			case checked <- struct{}{}:
			default:
			}
			if busy.Load() {
				return "active-job"
			}
			return ""
		}, func() {
			select {
			case refreshed <- struct{}{}:
			default:
			}
		})
	}()
	select {
	case <-checked:
	case <-time.After(time.Second):
		t.Fatal("inventory timer did not run")
	}
	select {
	case <-refreshed:
		t.Fatal("inventory refreshed during a job")
	default:
	}
	busy.Store(false)
	select {
	case <-refreshed:
	case <-time.After(time.Second):
		t.Fatal("idle inventory was not refreshed")
	}
	cancel()
	select {
	case <-done:
	case <-time.After(time.Second):
		t.Fatal("inventory refresh did not stop")
	}
}

func TestWithStepIndexCopies(t *testing.T) {
	params := map[string]interface{}{"size": 10, "engine": "e"}
	got := withStepIndex(params, 2)
	if _, polluted := params["_step_index"]; polluted || got["_step_index"] != 2 || got["size"] != 10 || got["engine"] != "e" {
		t.Errorf("params %+v, copy %+v", params, got)
	}
	if got2 := withStepIndex(nil, 1); got2["_step_index"] != 1 {
		t.Errorf("a step with no parameters still gets its index: %+v", got2)
	}
}

type recordingUp struct {
	mu   sync.Mutex
	runs []map[string]interface{}
	msgs []map[string]interface{}
}

func (u *recordingUp) StartRun(_ context.Context, _ string, run runner.Message) (string, error) {
	u.mu.Lock()
	defer u.mu.Unlock()
	u.runs = append(u.runs, run)
	return "run-1", nil
}

func (u *recordingUp) Reliable(_ context.Context, m runner.Message) {
	u.mu.Lock()
	defer u.mu.Unlock()
	u.msgs = append(u.msgs, m)
}

func (u *recordingUp) Send(_ context.Context, m runner.Message) error {
	u.Reliable(context.Background(), m)
	return nil
}

// speedEngine streams exactly the tokens asked for, so a speed step finishes complete.
func speedEngine(t *testing.T) *httptest.Server {
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		var body struct {
			MaxTokens int `json:"max_tokens"`
		}
		_ = json.NewDecoder(r.Body).Decode(&body)
		w.Header().Set("Content-Type", "text/event-stream")
		for i := 0; i < body.MaxTokens; i++ {
			fmt.Fprint(w, "data: {\"choices\":[{\"delta\":{\"content\":\"x\"}}]}\n\n")
		}
		fmt.Fprintf(w, "data: {\"choices\":[],\"usage\":{\"prompt_tokens\":40,\"completion_tokens\":%d}}\n\ndata: [DONE]\n\n", body.MaxTokens)
	}))
	t.Cleanup(server.Close)
	return server
}

// A failed step must not hide the steps after it: the later step runs and keeps its result, and the job finishes failed naming the failed step.
func TestAFailedStepIsRecordedAndTheRestStillRun(t *testing.T) {
	server := speedEngine(t)
	cache := t.TempDir()
	cfg := &config.Config{CacheDir: cache, Engines: []config.Engine{{Name: "e", BaseURL: server.URL, Model: "m"}}}
	up := &recordingUp{}
	outbox := filepath.Join(cache, "outbox.jsonl")
	x := &executor{run: &runner.Runner{Cfg: cfg, Up: up}, link: link.New("ws://127.0.0.1:1", "t", outbox)}
	steps := []link.Message{
		{"test": "quality.nosuchset", "params": map[string]interface{}{}},
		{"test": "speed.short", "params": map[string]interface{}{"warmup": float64(0), "runs": float64(1), "output_tokens": float64(4), "prompt_tokens": float64(32)}},
	}
	ctx, ok := x.begin(context.Background(), "job-carry-on")
	if !ok {
		t.Fatal("begin")
	}
	x.runSteps(ctx, context.Background(), "job-carry-on", steps)
	x.end()
	up.mu.Lock()
	complete := 0
	for _, m := range up.msgs {
		if m["type"] == "run.finish" && m["status"] == "complete" {
			complete++
		}
	}
	up.mu.Unlock()
	if complete != 1 {
		t.Fatalf("the step after the failed one must still run and finish: %d complete runs", complete)
	}
	raw, err := os.ReadFile(outbox)
	if err != nil {
		t.Fatal(err)
	}
	var finish map[string]interface{}
	for _, line := range strings.Split(strings.TrimSpace(string(raw)), "\n") {
		var m map[string]interface{}
		if json.Unmarshal([]byte(line), &m) == nil && m["type"] == "job.finish" {
			finish = m
		}
	}
	if finish == nil || finish["status"] != "failed" || !strings.Contains(fmt.Sprint(finish["reason"]), "step 1 (quality.nosuchset)") || strings.Contains(fmt.Sprint(finish["reason"]), "step 2") {
		t.Fatalf("the job must finish failed, naming only step 1: %+v", finish)
	}
}
