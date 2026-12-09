package inventory

import (
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strconv"
	"strings"
	"testing"

	"rigmetric/agent/internal/config"
	"rigmetric/agent/internal/discovery"
)

func TestCatalogueReachesRunnerPreservesDefaultAndSecrets(t *testing.T) {
	t.Setenv("ENGINE_KEY", "private-key")
	configured := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Header.Get("Authorization") != "Bearer private-key" {
			t.Error("configured credential not supplied")
		}
		w.Write([]byte(`{"data":[{"id":"configured-model"}]}`))
	}))
	defer configured.Close()
	found := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Header.Get("Authorization") != "" {
			t.Error("credential sent to discovery")
		}
		w.Write([]byte(`{"data":[{"id":"found-model"}]}`))
	}))
	defer found.Close()
	port, _ := strconv.Atoi(strings.Split(found.URL, ":")[2])
	cfg := &config.Config{Engines: []config.Engine{{Name: "default", EngineName: "llama-swap", BaseURL: configured.URL + "?key=private-reference", Model: "configured-model", APIKeyEnv: "ENGINE_KEY", Family: "family", Quantisation: "Q4", ExtraBody: map[string]interface{}{"keep": true}}}, Discover: config.Discover{Ports: []int{port}}}
	inv := map[string]interface{}{}
	CatalogEvidence(context.Background(), inv, cfg, discovery.Evidence{Services: []string{"Start-Momoe.service"}, Installs: []string{"momoe"}, Containers: []discovery.Engine{{EngineName: "strata", Status: "stopped", Sources: []string{"container"}}}})
	if len(cfg.Engines) != 1 {
		t.Fatalf("discovery changed explicit configuration: %+v", cfg.Engines)
	}
	def, err := cfg.Find("")
	if err != nil || def.Name != "default" || def.APIKeyEnv != "ENGINE_KEY" || def.Quantisation != "Q4" || def.ExtraBody["keep"] != true {
		t.Fatalf("default metadata changed %+v %v", def, err)
	}
	discovered, err := cfg.Find("discovered-openai-compatible")
	if err != nil || discovered.BaseURL != found.URL || discovered.Model != "found-model" || discovered.APIKeyEnv != "" || discovered.RequestTimeout != 600 {
		t.Fatalf("discovery not runnable %+v %v", discovered, err)
	}
	summaries := config.EngineSummaries(cfg)
	statuses := map[string]string{}
	for _, e := range summaries {
		statuses[e["engine"].(string)] = e["status"].(string)
		if e["status"] != "ready" {
			if _, err := cfg.Find(e["name"].(string)); err == nil {
				t.Fatal("unavailable discovery registered for runner")
			}
		}
	}
	if _, ok := statuses["momoe"]; ok {
		t.Fatalf("inactive discovery retained: %+v", summaries)
	}
	if _, ok := statuses["strata"]; ok {
		t.Fatalf("stopped discovery retained: %+v", summaries)
	}
	if len(inv["catalog"].(map[string]interface{})["containers"].([]discovery.Engine)) != 1 {
		t.Fatal("container evidence must remain available")
	}
	raw, _ := json.Marshal(inv)
	hello, _ := json.Marshal(summaries)
	for _, secret := range []string{"private-key", "private-reference", "ENGINE_KEY"} {
		if strings.Contains(string(raw)+string(hello), secret) {
			t.Fatalf("secret emitted: %s", secret)
		}
	}
}

func TestCatalogueEmptyConfigAndExplicitInventoryOnly(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) { w.Write([]byte(`{"data":[{"id":"available"}]}`)) }))
	defer srv.Close()
	port, _ := strconv.Atoi(strings.Split(srv.URL, ":")[2])
	for _, only := range []bool{false, true} {
		c := &config.Config{Discover: config.Discover{Ports: []int{port}}}
		if only {
			c.Engines = []config.Engine{{Name: "INVENTORY-ONLY", EngineName: "none (inventory and telemetry only)", BaseURL: "http://127.0.0.1:1"}}
		}
		inv := map[string]interface{}{}
		CatalogEvidence(context.Background(), inv, c, discovery.Evidence{})
		if only {
			if len(c.Engines) != 1 {
				t.Fatal("inventory-only intent lost")
			}
			for _, s := range config.EngineSummaries(c) {
				if s["runnable"] != false {
					t.Fatal("inventory-only discovery runnable")
				}
			}
		} else {
			found, err := c.Find("")
			if len(c.Engines) != 0 || err != nil || found.Model != "available" {
				t.Fatalf("empty configuration cannot discover runnable engine %+v %v", found, err)
			}
		}
	}
	c := &config.Config{Engines: []config.Engine{{Name: "cold", BaseURL: "http://127.0.0.1:1", StartCmd: []string{"never-execute-this"}}}}
	CatalogEvidence(context.Background(), map[string]interface{}{}, c, discovery.Evidence{})
	if config.EngineSummaries(c)[0]["runnable"] != true {
		t.Fatal("configured cold start profile disabled")
	}
}

func TestCatalogueRefreshRemovesUnavailableDiscoveryAndPreservesConfiguredProfiles(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Write([]byte(`{"data":[{"id":"temporary-model"}]}`))
	}))
	defer srv.Close()
	cfg := &config.Config{Engines: []config.Engine{{Name: "kept", EngineName: "llama-swap", BaseURL: "http://127.0.0.1:1", StartCmd: []string{"never-execute"}}}}
	evidence := discovery.Evidence{Containers: []discovery.Engine{{Name: "temporary", EngineName: "momoe", BaseURL: srv.URL, Status: "running", Sources: []string{"container"}}}}
	inv := map[string]interface{}{}
	CatalogEvidence(context.Background(), inv, cfg, evidence)
	if found, err := cfg.Find("discovered-momoe"); err != nil || found.Model != "temporary-model" {
		t.Fatalf("ready discovery not registered: %+v %v", found, err)
	}
	srv.Close()
	for _, next := range []discovery.Evidence{evidence, {}, {Containers: []discovery.Engine{{EngineName: "momoe", Status: "stopped"}}}} {
		CatalogEvidence(context.Background(), inv, cfg, next)
		if _, err := cfg.Find("discovered-momoe"); err == nil {
			t.Fatal("stale discovery remains runnable")
		}
		summaries := config.EngineSummaries(cfg)
		if len(summaries) != 1 || summaries[0]["name"] != "kept" || summaries[0]["runnable"] != true || len(cfg.Engines) != 1 {
			t.Fatalf("explicit cold-start profile changed: %+v", summaries)
		}
		if len(inv["catalog"].(map[string]interface{})["engines"].([]map[string]interface{})) != 1 {
			t.Fatal("catalogue still contains stale discovery")
		}
	}
}

func TestCatalogueRefreshUsesKeysWithoutPromotingDiscovery(t *testing.T) {
	config.SetServerKeys(nil)
	t.Cleanup(func() { config.SetServerKeys(nil) })
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Header.Get("Authorization") != "Bearer private-key" {
			w.WriteHeader(http.StatusUnauthorized)
			return
		}
		w.Write([]byte(`{"data":[{"id":"protected-model"}]}`))
	}))
	defer srv.Close()
	cfg := &config.Config{}
	evidence := discovery.Evidence{Containers: []discovery.Engine{{Name: "protected", EngineName: "momoe", BaseURL: srv.URL, Status: "running"}}}
	CatalogEvidence(context.Background(), map[string]interface{}{}, cfg, evidence)
	if config.EngineSummaries(cfg)[0]["status"] != "auth_required" {
		t.Fatal("protected discovery missing")
	}
	config.SetServerKeys(map[string]string{"discovered-momoe": "private-key"})
	for i := 0; i < 2; i++ {
		CatalogEvidence(context.Background(), map[string]interface{}{}, cfg, evidence)
		found, err := cfg.Find("discovered-momoe")
		if err != nil || found.Model != "protected-model" || found.APIKey() != "private-key" || len(cfg.Engines) != 0 {
			t.Fatalf("authenticated discovery refresh failed: %+v %v", found, err)
		}
	}
}

func TestCatalogueContainerEnvironmentKeySurvivesRefresh(t *testing.T) {
	t.Setenv("DISCOVERED_KEY", "private-key")
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Header.Get("Authorization") != "Bearer private-key" {
			w.WriteHeader(http.StatusUnauthorized)
			return
		}
		w.Write([]byte(`{"data":[{"id":"protected-model"}]}`))
	}))
	defer srv.Close()
	cfg := &config.Config{Discover: config.Discover{ContainerAPIKeyEnvs: map[string]string{"protected": "DISCOVERED_KEY"}}}
	evidence := discovery.Evidence{Containers: []discovery.Engine{{Name: "protected", EngineName: "momoe", BaseURL: srv.URL, Status: "running"}}}
	for i := 0; i < 2; i++ {
		CatalogEvidence(context.Background(), map[string]interface{}{}, cfg, evidence)
		found, err := cfg.Find("discovered-momoe")
		if err != nil || found.APIKey() != "private-key" {
			t.Fatalf("container key lost: %+v %v", found, err)
		}
	}
}
