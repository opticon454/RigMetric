package runner

import (
	"context"
	"errors"
	"fmt"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync"
	"testing"

	"rigmetric/agent/internal/config"
	"rigmetric/agent/internal/engine"
)

func cloudPrice(v string) *string { return &v }

func TestCloudJobCapCountsAllRequestsAndUnknownUsageKeepsReservation(t *testing.T) {
	e := config.Engine{BudgetEnabled: true, JobCapUSD: cloudPrice("0.002"), Prices: map[string]*string{"input_price": cloudPrice("1"), "output_price": cloudPrice("2"), "cached_input_price": cloudPrice("0.25")}}
	b := &cloudBudget{reserved: map[string]float64{}}
	if err := b.reserve("first", e, 1000, 100); err != nil {
		t.Fatal(err)
	}
	b.settle("first", e, engine.Usage{Known: true, Input: 1000, Output: 100, Cached: 200})
	if err := b.reserve("next", e, 1000, 100); !errors.Is(err, engine.ErrBudget) {
		t.Fatalf("cap not enforced: %v", err)
	}
	e.BudgetEnabled = false
	if err := b.reserve("off", e, 100000, 100000); err != nil {
		t.Fatalf("budget enforced while off: %v", err)
	}
	b.settle("off", e, engine.Usage{Known: false})
	if len(b.reserved) != 1 {
		t.Fatal("unknown usage released its reservation")
	}
}

type cloudUp struct {
	mu         sync.Mutex
	messages   []Message
	authorised int
}

func (u *cloudUp) StartRun(context.Context, string, Message) (string, error) { return "cloud-run", nil }
func (u *cloudUp) Reliable(_ context.Context, m Message) {
	u.mu.Lock()
	defer u.mu.Unlock()
	u.messages = append(u.messages, m)
}
func (u *cloudUp) Authorise(context.Context, Message) error {
	u.mu.Lock()
	defer u.mu.Unlock()
	u.authorised++
	return nil
}

func TestCloudBudgetStopsAFakeJobAndRetainsItsMeasuredSample(t *testing.T) {
	calls := 0
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		calls++
		fmt.Fprint(w, "data: {\"choices\":[{\"delta\":{\"content\":\"ok\"}}]}\n\ndata: {\"usage\":{\"prompt_tokens\":1000,\"completion_tokens\":100}}\n\ndata: [DONE]\n\n")
	}))
	defer srv.Close()
	e := config.Engine{Name: "cloud-example", ProviderID: "provider", ModelID: "model", Kind: "openai", BaseURL: srv.URL, Model: "example", Runnable: true, BudgetEnabled: true, JobCapUSD: cloudPrice("0.0025"), Prices: map[string]*string{"input_price": cloudPrice("1"), "output_price": cloudPrice("2")}}
	cfg := &config.Config{Cloud: true}
	cfg.SetCloudEngines([]config.Engine{e})
	up := &cloudUp{}
	r := &Runner{Cfg: cfg, Up: up}
	err := r.Step(context.Background(), "job", "speed.short", Message{"engine": e.Name, "_connection_test": true, "warmup": 0, "runs": 3, "prompt_tokens": 8, "output_tokens": 100})
	if !errors.Is(err, engine.ErrBudget) || calls != 2 || up.authorised != 2 {
		t.Fatalf("job %v made %d calls (%d authorised)", err, calls, up.authorised)
	}
	samples := 0
	stopped := false
	for _, m := range up.messages {
		if m["type"] == "run.samples" {
			ss := m["samples"].([]engine.Sample)
			if ss[0].OK {
				samples++
			}
		}
		if m["type"] == "run.finish" && m["status"] == "stopped by budget" {
			stopped = true
		}
	}
	if samples != 2 || !stopped {
		t.Fatalf("partial results lost: %d samples, stopped %v", samples, stopped)
	}
}

func TestAgentChecksTheMonthlyAllowanceAsWellAsTheJobCap(t *testing.T) {
	e := config.Engine{BudgetEnabled: true, MonthlyCapUSD: cloudPrice("10"), MonthlyRemainingUSD: cloudPrice("0.0012"), Prices: map[string]*string{"input_price": cloudPrice("1"), "output_price": cloudPrice("2")}}
	b := &cloudBudget{reserved: map[string]float64{}}
	if err := b.reserve("first", e, 1000, 100); err != nil {
		t.Fatal(err)
	}
	b.settle("first", e, engine.Usage{Known: true, Input: 1000, Output: 100})
	if err := b.reserve("next", e, 1000, 100); !errors.Is(err, engine.ErrBudget) {
		t.Fatalf("monthly allowance ignored: %v", err)
	}
}

func TestRejectedCloudCredentialsFailTheWholeStepAfterOneRequest(t *testing.T) {
	calls := 0
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		calls++
		w.WriteHeader(401)
		fmt.Fprint(w, "example-secret-must-not-enter-results")
	}))
	defer srv.Close()
	cfg := &config.Config{Cloud: true}
	cfg.SetCloudEngines([]config.Engine{{Name: "cloud-auth", ProviderID: "provider", Kind: "openai", BaseURL: srv.URL, Runnable: true}})
	up := &cloudUp{}
	r := &Runner{Cfg: cfg, Up: up}
	err := r.Step(context.Background(), "job", "speed.short", Message{"engine": "cloud-auth", "runs": 1000})
	if err == nil || !strings.Contains(err.Error(), "401") || calls != 1 || up.authorised != 1 {
		t.Fatalf("authentication failure made %d calls: %v", calls, err)
	}
	for _, m := range up.messages {
		if strings.Contains(fmt.Sprint(m), "example-secret-must-not-enter-results") {
			t.Fatal("provider error leaked a credential")
		}
	}
}
