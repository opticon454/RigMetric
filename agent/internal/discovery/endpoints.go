package discovery

import (
	"context"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"strings"
	"sync"
	"sync/atomic"
	"time"
)

var listenerProbingOff atomic.Bool

// SetListenerProbing turns the HTTP guesses at listening ports on or off (configured and container engines are always probed).
func SetListenerProbing(on bool) { listenerProbingOff.Store(!on) }

// Ports that never serve an LLM API. Probing them only makes the service log a failed connection every scan
// (smbd logs "read_fd_with_timeout failed ... NT_STATUS_END_OF_FILE" for each probe of 445).
var neverProbe = map[int]bool{21: true, 22: true, 25: true, 53: true, 111: true, 139: true, 445: true, 2049: true, 3389: true, 5900: true}

// Endpoint represents a discovered LLM API endpoint.
type Endpoint struct {
	BaseURL string   `json:"base_url"`
	Models  []string `json:"models"`
	Source  string   `json:"source"`
}

// ProbeTarget keeps configured credentials private and bound to one exact endpoint.
type ProbeTarget struct {
	Engine Engine
	APIKey string
}

// ProbeEngines adapts homelab-monitor's bounded, shape-checked GET discovery.
// MIT, Copyright (c) 2026 Arsen Apostolov; see docs/THIRD_PARTY_NOTICES.md.
// Source: b6eda4e74377ee18e54ef4fbc1c126eb36fb9f41.
func ProbeEngines(ctx context.Context, targets []ProbeTarget, ports []int) []Engine {
	ctx, cancel := context.WithTimeout(ctx, 4*time.Second)
	defer cancel()
	candidates := make([]ProbeTarget, 0, 64)
	seen := map[string]bool{}
	add := func(t ProbeTarget) {
		t.Engine.BaseURL = NormaliseBaseURL(t.Engine.BaseURL)
		if t.Engine.BaseURL == "" || seen[t.Engine.BaseURL] || len(candidates) >= 64 {
			return
		}
		seen[t.Engine.BaseURL] = true
		candidates = append(candidates, t)
	}
	for _, t := range targets {
		add(t)
	}
	for _, p := range ports {
		if p > 0 && p < 65536 && !neverProbe[p] && !listenerProbingOff.Load() {
			add(ProbeTarget{Engine: Engine{BaseURL: fmt.Sprintf("http://127.0.0.1:%d", p), Sources: []string{"listener"}}})
		}
	}
	results := make([]Engine, len(candidates))
	client := &http.Client{Timeout: 1500 * time.Millisecond, CheckRedirect: func(_ *http.Request, _ []*http.Request) error { return http.ErrUseLastResponse }}
	jobs := make(chan int)
	var wg sync.WaitGroup
	for n := 0; n < 8; n++ {
		wg.Add(1)
		go func() {
			defer wg.Done()
			for i := range jobs {
				t := candidates[i]
				e := t.Engine
				e.Status = "unreachable"
				if models, status := probeModels(ctx, client, e.BaseURL+"/v1/models", t.APIKey, "data", "id"); status != "unreachable" {
					e.Models, e.Status = models, status
				} else if models, status := probeModels(ctx, client, e.BaseURL+"/api/tags", t.APIKey, "models", "name"); status != "unreachable" {
					e.Models, e.Status = models, status
				}
				if e.EngineName == "" {
					e.EngineName = "OpenAI-compatible"
				}
				results[i] = e
			}
		}()
	}
	for i := range candidates {
		jobs <- i
	}
	close(jobs)
	wg.Wait()
	// Generic unsuccessful port guesses are not evidence of an installed engine.
	out := []Engine{}
	for i, e := range results {
		if e.Status == "ready" || candidates[i].Engine.Configured || candidates[i].Engine.EngineName != "" {
			out = append(out, e)
		}
	}
	return out
}

func probeModels(ctx context.Context, client *http.Client, address, key, listField, idField string) ([]string, string) {
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, address, nil)
	if err != nil {
		return nil, "unreachable"
	}
	if key != "" {
		req.Header.Set("Authorization", "Bearer "+key)
	}
	resp, err := client.Do(req)
	if err != nil {
		return nil, "unreachable"
	}
	defer resp.Body.Close()
	if resp.StatusCode == http.StatusUnauthorized || resp.StatusCode == http.StatusForbidden {
		return nil, "auth_required"
	}
	if resp.StatusCode != http.StatusOK {
		return nil, "unreachable"
	}
	body, err := io.ReadAll(io.LimitReader(resp.Body, (1<<20)+1))
	if err != nil || len(body) > 1<<20 {
		return nil, "unreachable"
	}
	var payload map[string]json.RawMessage
	if json.Unmarshal(body, &payload) != nil {
		return nil, "unreachable"
	}
	raw, ok := payload[listField]
	if !ok || len(raw) == 0 || raw[0] != '[' {
		return nil, "unreachable"
	}
	var rows []map[string]json.RawMessage
	if json.Unmarshal(raw, &rows) != nil || len(rows) > 4096 {
		return nil, "unreachable"
	}
	models := []string{}
	seen := map[string]bool{}
	for _, row := range rows {
		var id string
		if json.Unmarshal(row[idField], &id) != nil || strings.TrimSpace(id) == "" || len(id) > 512 {
			return nil, "unreachable"
		}
		if !seen[id] && len(models) < 256 {
			seen[id] = true
			models = append(models, id)
		}
	}
	return models, "ready"
}

// Endpoints preserves the catalogue API for existing consumers.
func Endpoints(ctx context.Context, configured []string, ports []int) []Endpoint {
	targets := []ProbeTarget{}
	for _, base := range configured {
		targets = append(targets, ProbeTarget{Engine: Engine{BaseURL: base, Configured: true, Sources: []string{"configured"}}})
	}
	out := []Endpoint{}
	for _, e := range ProbeEngines(ctx, targets, ports) {
		if e.Status != "ready" {
			continue
		}
		source := "probe"
		if e.Configured {
			source = "configured"
		}
		out = append(out, Endpoint{BaseURL: e.BaseURL, Models: e.Models, Source: source})
	}
	return out
}
