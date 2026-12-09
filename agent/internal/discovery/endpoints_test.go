package discovery

import (
	"context"
	"encoding/json"
	"net"
	"net/http"
	"net/http/httptest"
	"strconv"
	"testing"
)

func TestEndpoints_Configured(t *testing.T) {
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		json.NewEncoder(w).Encode(map[string]interface{}{
			"data": []map[string]string{{"id": "gpt-4"}, {"id": "gpt-3.5"}},
		})
	}))
	defer server.Close()

	got := Endpoints(context.Background(), []string{server.URL}, nil)
	if len(got) != 1 {
		t.Fatalf("expected 1 endpoint, got %d", len(got))
	}
	e := got[0]
	if e.Source != "configured" {
		t.Errorf("expected source configured, got %s", e.Source)
	}
	if len(e.Models) != 2 {
		t.Fatalf("expected 2 models, got %d", len(e.Models))
	}
	if e.Models[0] != "gpt-4" || e.Models[1] != "gpt-3.5" {
		t.Errorf("unexpected models: %v", e.Models)
	}
}

func TestEndpoints_ConfiguredFails(t *testing.T) {
	got := Endpoints(context.Background(), []string{"http://127.0.0.1:1"}, nil)
	if len(got) != 0 {
		t.Fatalf("expected 0 endpoints for unreachable URL, got %d", len(got))
	}
}

func TestEndpoints_ProbeOllama(t *testing.T) {
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path == "/v1/models" {
			w.WriteHeader(http.StatusNotFound)
			return
		}
		w.Header().Set("Content-Type", "application/json")
		json.NewEncoder(w).Encode(map[string]interface{}{
			"models": []map[string]string{{"name": "llama3"}, {"name": "mistral"}},
		})
	}))
	defer server.Close()

	_, portStr, _ := net.SplitHostPort(server.URL[7:])
	port, _ := strconv.Atoi(portStr)

	got := Endpoints(context.Background(), nil, []int{port})
	var found *Endpoint
	for i := range got {
		if got[i].BaseURL == server.URL {
			found = &got[i]
			break
		}
	}
	if found == nil {
		t.Fatalf("expected probe endpoint at %s, got %v", server.URL, got)
	}
	if found.Source != "probe" {
		t.Errorf("expected source probe, got %s", found.Source)
	}
	if len(found.Models) != 2 {
		t.Fatalf("expected 2 models from ollama, got %d", len(found.Models))
	}
	if found.Models[0] != "llama3" || found.Models[1] != "mistral" {
		t.Errorf("unexpected models: %v", found.Models)
	}
}

func TestEndpoints_ProbeOpenAI(t *testing.T) {
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		json.NewEncoder(w).Encode(map[string]interface{}{
			"data": []map[string]string{{"id": "local-model"}},
		})
	}))
	defer server.Close()

	_, portStr, _ := net.SplitHostPort(server.URL[7:])
	port, _ := strconv.Atoi(portStr)

	got := Endpoints(context.Background(), nil, []int{port})
	var found *Endpoint
	for i := range got {
		if got[i].BaseURL == server.URL {
			found = &got[i]
			break
		}
	}
	if found == nil {
		t.Fatalf("expected probe endpoint at %s, got %v", server.URL, got)
	}
	if len(found.Models) != 1 || found.Models[0] != "local-model" {
		t.Errorf("unexpected models: %v", found.Models)
	}
}

func TestEndpoints_MultipleConfigured(t *testing.T) {
	s1 := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		json.NewEncoder(w).Encode(map[string]interface{}{
			"data": []map[string]string{{"id": "model-a"}},
		})
	}))
	defer s1.Close()

	s2 := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		json.NewEncoder(w).Encode(map[string]interface{}{
			"data": []map[string]string{{"id": "model-b"}},
		})
	}))
	defer s2.Close()

	got := Endpoints(context.Background(), []string{s1.URL, s2.URL}, nil)
	if len(got) != 2 {
		t.Fatalf("expected 2 endpoints, got %d", len(got))
	}
}

func TestEndpoints_JSONTags(t *testing.T) {
	e := Endpoint{BaseURL: "http://localhost:8080", Models: []string{"m1"}, Source: "configured"}
	data, err := json.Marshal(e)
	if err != nil {
		t.Fatal(err)
	}
	var raw map[string]interface{}
	if err := json.Unmarshal(data, &raw); err != nil {
		t.Fatal(err)
	}
	if _, ok := raw["base_url"]; !ok {
		t.Error("missing base_url JSON tag")
	}
	if _, ok := raw["models"]; !ok {
		t.Error("missing models JSON tag")
	}
	if _, ok := raw["source"]; !ok {
		t.Error("missing source JSON tag")
	}
}
