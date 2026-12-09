package discovery

import (
	"context"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"
)

func TestProbeStatusesShapeSecretsAndRedirect(t *testing.T) {
	var leaked bool
	other := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) { leaked = true; w.Write([]byte(`{"data":[]}`)) }))
	defer other.Close()
	for _, tc := range []struct {
		path, body, status string
		code               int
	}{{"/valid", `{"data":[]}`, "ready", 200}, {"/auth", "", "auth_required", 401}, {"/invalid", `{}`, "unreachable", 200}, {"/null", `{"data":null}`, "unreachable", 200}, {"/malformed", `{"data":[{}]}`, "unreachable", 200}, {"/large", strings.Repeat("x", (1<<20)+1), "unreachable", 200}, {"/redirect", "", "unreachable", 302}} {
		t.Run(tc.path, func(t *testing.T) {
			srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				if r.Header.Get("Authorization") != "Bearer private-key" {
					t.Error("missing configured key")
				}
				if tc.code == 302 {
					w.Header().Set("Location", other.URL)
				}
				w.WriteHeader(tc.code)
				w.Write([]byte(tc.body))
			}))
			defer srv.Close()
			got := ProbeEngines(context.Background(), []ProbeTarget{{Engine: Engine{BaseURL: srv.URL + "/v1?token=hidden#secret", Configured: true}, APIKey: "private-key"}}, nil)
			if len(got) != 1 || got[0].Status != tc.status || strings.Contains(got[0].BaseURL, "hidden") {
				t.Fatalf("unexpected probe %+v", got)
			}
			raw, _ := json.Marshal(got)
			if strings.Contains(string(raw), "private-key") {
				t.Fatal("key emitted")
			}
		})
	}
	if leaked {
		t.Fatal("followed authenticated redirect")
	}
}
func TestProbeCancellationAndParallelDeadline(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) { <-r.Context().Done() }))
	defer srv.Close()
	ctx, cancel := context.WithTimeout(context.Background(), 50*time.Millisecond)
	defer cancel()
	start := time.Now()
	got := ProbeEngines(ctx, []ProbeTarget{{Engine: Engine{BaseURL: srv.URL, Configured: true}}}, nil)
	if time.Since(start) > time.Second || len(got) != 1 || got[0].Status != "unreachable" {
		t.Fatalf("cancelled probe %+v duration %v", got, time.Since(start))
	}
}
func TestMergeConfiguredProfilesAndUnavailableEvidence(t *testing.T) {
	configured := []Engine{{Name: "z-default", EngineName: "momoe", BaseURL: "http://u:pass@EXAMPLE.test:8080/v1?key=secret", Models: []string{"chosen"}}, {Name: "a-profile", EngineName: "momoe", BaseURL: "http://example.test:8080"}}
	endpoints := []Engine{{EngineName: "OpenAI-compatible", BaseURL: "http://example.test:8080", Models: []string{"other"}, Status: "ready"}, {EngineName: "strata", BaseURL: "http://localhost:9000", Status: "auth_required"}}
	got := MergeEngines(configured, nil, []string{"Start-Momoe.service"}, []string{"momoe"}, []Engine{{EngineName: "strata", Status: "stopped"}}, endpoints)
	if len(got) != 3 || got[0].Name != "z-default" || got[1].Name != "a-profile" || got[0].Models[0] != "chosen" || got[0].Status != "ready" || got[2].Status != "auth_required" {
		t.Fatalf("wrong merged profiles %+v", got)
	}
	raw, _ := json.Marshal(got)
	if strings.Contains(string(raw), "pass") || strings.Contains(string(raw), "secret") {
		t.Fatalf("secret leaked %s", raw)
	}
	separate := MergeEngines(nil, []string{"llama-swap", "llama.cpp"}, nil, nil, nil, nil)
	if len(separate) != 2 || separate[0].EngineName == separate[1].EngineName {
		t.Fatalf("proxy conflated %+v", separate)
	}
}

func TestProtectedUnrelatedListenerIsNotAnEngine(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) { w.WriteHeader(http.StatusUnauthorized) }))
	defer srv.Close()
	parts := strings.Split(srv.URL, ":")
	var port int
	fmt.Sscan(parts[len(parts)-1], &port)
	if got := ProbeEngines(context.Background(), nil, []int{port}); len(got) != 0 {
		t.Fatalf("unproven protected listener became engine %+v", got)
	}
}
