package engine

import (
	"context"
	"fmt"
	"net/http"
	"net/http/httptest"
	"testing"
	"time"
)

func TestGetEngineVersion(t *testing.T) {
	// These fixtures retain the version fields and selected neighbouring fields from the upstream APIs.
	for _, tc := range []struct {
		name, path, body, want string
	}{
		{"llama.cpp", "/props", `{"bos_token":"<|endoftext|>","eos_token":"<|im_end|>","build_info":"b1-36a0e2f","is_sleeping":false}`, "b1-36a0e2f"},
		{"vLLM", "/version", `{"version":"0.10.2"}`, "0.10.2"},
		{"Ollama", "/api/version", `{"version":"0.5.1"}`, "0.5.1"},
		{"SGLang", "/server_info", `{"internal_states":[{}],"version":"0.5.5","frontend":"python"}`, "0.5.5"},
		{"tgi", "/info", `{"model_id":"example-model","max_total_tokens":2048,"version":"3.3.5","sha":null}`, "3.3.5"},
		{"llama-swap", "/api/version", `{"version":"v280","commit":"acb9e0b","build_date":"2026-12-07T04:32:00Z"}`, "v280"},
		{"KoboldCpp", "/api/extra/version", `{"result":"KoboldCpp","version":"1.124.2","llm":true,"vision":false}`, "1.124.2"},
		{"Strata", "/props", `{"total_slots":1,"is_sleeping":false,"build_info":"Strata 0.1.70"}`, "Strata 0.1.70"},
		{"MoMoE", "/props", `{"total_slots":1,"is_sleeping":false,"build_info":"Momoe 0.1.44"}`, "Momoe 0.1.44"},
	} {
		t.Run(tc.name, func(t *testing.T) {
			srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				if r.Method != http.MethodGet || r.URL.Path != "/engine"+tc.path {
					t.Errorf("unexpected request: %s %s", r.Method, r.URL.Path)
					http.NotFound(w, r)
					return
				}
				if r.Header.Get("Authorization") != "Bearer example-key" || r.Header.Get("X-Example") != "value" {
					t.Error("missing engine credentials or headers")
				}
				fmt.Fprint(w, tc.body)
			}))
			defer srv.Close()
			c := &Client{BaseURL: srv.URL + "/engine/v1/", APIKey: "example-key", Headers: map[string]string{"X-Example": "value"}}
			if got := c.GetEngineVersion(t.Context(), tc.name); got != tc.want {
				t.Errorf("version = %q, want %q", got, tc.want)
			}
		})
	}
}

func TestGetEngineVersionSGLangLegacyRoute(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch r.URL.Path {
		case "/server_info":
			http.NotFound(w, r)
		case "/get_server_info":
			fmt.Fprint(w, `{"version":"0.4.6"}`)
		default:
			t.Errorf("unexpected request: %s", r.URL.Path)
			http.NotFound(w, r)
		}
	}))
	defer srv.Close()
	c := &Client{BaseURL: srv.URL}
	if got := c.GetEngineVersion(t.Context(), "sglang"); got != "0.4.6" {
		t.Errorf("version = %q, want 0.4.6", got)
	}
}

func TestGetEngineVersionIgnoresUnusableResponses(t *testing.T) {
	for _, tc := range []struct {
		name, body string
		status     int
	}{
		{"missing field", `{"model_id":"example-model","sha":"abcdef0"}`, http.StatusOK},
		{"invalid field", `{"version":123}`, http.StatusOK},
		{"invalid JSON", `{"version":"1.2.3"`, http.StatusOK},
		{"HTTP error", `{"version":"1.2.3"}`, http.StatusServiceUnavailable},
	} {
		t.Run(tc.name, func(t *testing.T) {
			srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
				w.WriteHeader(tc.status)
				fmt.Fprint(w, tc.body)
			}))
			defer srv.Close()
			c := &Client{BaseURL: srv.URL}
			if got := c.GetEngineVersion(t.Context(), "tgi"); got != "" {
				t.Errorf("version = %q, want empty", got)
			}
		})
	}
}

func TestGetEngineVersionTimesOut(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		<-r.Context().Done()
	}))
	defer srv.Close()
	c := &Client{BaseURL: srv.URL}
	ctx, cancel := context.WithTimeout(t.Context(), 5*time.Second)
	defer cancel()
	if got := c.GetEngineVersion(ctx, "vllm"); got != "" || ctx.Err() != nil {
		t.Errorf("version = %q, context error = %v, want an empty version before the job deadline", got, ctx.Err())
	}
}

func TestGetEngineVersionSkipsUnknownEngines(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		t.Errorf("unexpected request: %s", r.URL.Path)
		http.NotFound(w, r)
	}))
	defer srv.Close()
	c := &Client{BaseURL: srv.URL}
	for _, name := range []string{"OpenAI-compatible", "lmstudio"} {
		if got := c.GetEngineVersion(t.Context(), name); got != "" {
			t.Errorf("%s version = %q, want empty", name, got)
		}
	}
}
