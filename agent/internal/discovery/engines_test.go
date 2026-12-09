package discovery

import "testing"

func TestMergeEngines(t *testing.T) {
	// Configured Momoe engine
	configured := []Engine{{
		Name:       "Momoe",
		EngineName: "momoe",
		BaseURL:    "http://localhost:11434",
		Models:     []string{"model-a"},
		Status:     "ready",
		Sources:    []string{"config"},
		Configured: true,
	}}

	// Install evidence for Momoe and Strata (stopped)
	installs := []string{"momoe", "strata"}
	// Service evidence for Momoe (should not duplicate)
	services := []string{"Start-Momoe.service"}
	// Process evidence for SGLang (running)
	processes := []string{"sglang"}
	// Container evidence for Strata (stopped)
	containers := []Engine{{
		Name:       "strata-container",
		EngineName: "strata",
		Status:     "stopped",
		Sources:    []string{"container"},
	}}
	// Endpoint evidence: ready SGLang endpoint and invalid URL
	endpoints := []Engine{{
		EngineName: "sglang",
		BaseURL:    "https://example.com/api",
		Models:     []string{"sg-model"},
		Status:     "ready",
	}, {
		EngineName: "momoe",
		BaseURL:    "ftp://badurl",
	}}

	result := MergeEngines(configured, processes, services, installs, containers, endpoints)

	// Expect Momoe only once, configured stays first
	if len(result) < 1 || result[0].EngineName != "momoe" || !result[0].Configured {
		t.Fatalf("Momoe configured engine missing or not first: %+v", result)
	}
	// Strata should be present with stopped status from container
	var strataFound *Engine
	for i := range result {
		if result[i].EngineName == "strata" {
			strataFound = &result[i]
			break
		}
	}
	if strataFound == nil {
		t.Fatalf("Strata engine not found")
	}
	if strataFound.Status != "stopped" {
		t.Fatalf("Strata status expected 'stopped', got %s", strataFound.Status)
	}
	// SGLang should have ready status and merged models
	var sglang *Engine
	for i := range result {
		if result[i].EngineName == "sglang" {
			sglang = &result[i]
			break
		}
	}
	if sglang == nil {
		t.Fatalf("SGLang engine not found")
	}
	if sglang.Status != "ready" {
		t.Fatalf("SGLang status expected 'ready', got %s", sglang.Status)
	}
	if len(sglang.Models) != 1 || sglang.Models[0] != "sg-model" {
		t.Fatalf("SGLang models not merged correctly: %v", sglang.Models)
	}
	// Invalid URL should be ignored (no extra engine added)
	for _, e := range result {
		if e.BaseURL == "ftp://badurl" {
			t.Fatalf("Invalid URL should not appear in results")
		}
	}
	// Sources should be deduped and sorted
	for _, e := range result {
		for i := 1; i < len(e.Sources); i++ {
			if e.Sources[i-1] >= e.Sources[i] {
				t.Fatalf("Sources not sorted for %s: %v", e.EngineName, e.Sources)
			}
		}
	}
}
