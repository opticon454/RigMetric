package config

import (
	"encoding/json"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"testing"
)

func TestDiscoverySnapshotsAreSafeForConcurrentReaders(t *testing.T) {
	c := &Config{Engines: []Engine{{Name: "configured"}}}
	var wg sync.WaitGroup
	for worker := 0; worker < 4; worker++ {
		wg.Add(1)
		go func() {
			defer wg.Done()
			for i := 0; i < 100; i++ {
				c.SetDiscovery([]Engine{{Name: "discovered"}}, []map[string]interface{}{{"name": "discovered"}})
				if _, err := c.Find("discovered"); err != nil {
					t.Error(err)
				}
				if _, err := c.Find("configured"); err != nil {
					t.Error(err)
				}
				EngineSummaries(c)
			}
		}()
	}
	wg.Wait()
}

func TestDiscoveryNameReuseDoesNotForwardExistingCredentials(t *testing.T) {
	SetServerKeys(map[string]string{"discovered": "private-key"})
	t.Cleanup(func() { SetServerKeys(nil) })
	c := &Config{}
	c.SetDiscovery([]Engine{{Name: "discovered", BaseURL: "http://127.0.0.1:8080"}}, nil)
	old, _ := c.Find("discovered")
	if old.APIKey() != "private-key" {
		t.Fatal("original endpoint lost its credential")
	}
	c.SetDiscovery([]Engine{{Name: "discovered", BaseURL: "http://127.0.0.1:8081"}}, nil)
	next, _ := c.Find("discovered")
	if next.APIKey() != "" {
		t.Fatal("credential followed a discovery name to another endpoint")
	}
	SetServerKeys(map[string]string{"discovered": "new-key"})
	if next.APIKey() != "new-key" {
		t.Fatal("an explicitly changed credential was not applied")
	}
}

func write(t *testing.T, body string) string {
	p := filepath.Join(t.TempDir(), "agent.json")
	if err := os.WriteFile(p, []byte(body), 0o600); err != nil {
		t.Fatal(err)
	}
	return p
}

func TestLoadDefaultsAndEnvironment(t *testing.T) {
	t.Setenv("RIGMETRIC_AGENT_TOKEN", "tok")
	c, err := Load(write(t, `{"server":"https://rigmetric.example/app/","engines":[{"base_url":"http://127.0.0.1:8080","model":"m"}]}`))
	if err != nil {
		t.Fatal(err)
	}
	u, _ := c.WebSocketURL()
	if u != "wss://rigmetric.example/app/ws/agent" || c.Token != "tok" || c.TelemetryIntervalSeconds != 2 || c.Engines[0].Name != "engine1" || c.Engines[0].RequestTimeout != 600 {
		t.Fatalf("unexpected config: %+v url=%s", c, u)
	}
	if err := c.Validate(); err != nil {
		t.Fatal(err)
	}
	t.Setenv("RIGMETRIC_SERVER", "http://192.0.2.1:8000")
	c2, _ := Load(write(t, `{"server":"https://ignored","engines":[]}`))
	if u2, _ := c2.WebSocketURL(); u2 != "ws://192.0.2.1:8000/ws/agent" {
		t.Fatalf("env override failed: %s", u2)
	}
}

func TestValidateReportsEveryProblem(t *testing.T) {
	t.Setenv("RIGMETRIC_AGENT_TOKEN", "")
	c, _ := Load(write(t, `{"server":"ftp://x","engines":[{"name":"a"}]}`))
	err := c.Validate()
	if err == nil || !strings.Contains(err.Error(), "must start with") || !strings.Contains(err.Error(), "token is empty") || !strings.Contains(err.Error(), `engine "a" has no base_url`) {
		t.Fatalf("want three problems, got %v", err)
	}
}

func TestDiscoverDefaults(t *testing.T) {
	t.Setenv("RIGMETRIC_AGENT_TOKEN", "tok")
	c, err := Load(write(t, `{"server":"https://x.example/","engines":[]}`))
	if err != nil {
		t.Fatal(err)
	}
	if c.Discover.Docker == nil || !*c.Discover.Docker {
		t.Errorf("docker default true, got %v", c.Discover.Docker)
	}
	wantPorts := []int{8080, 8000, 11434, 1234, 8090}
	if len(c.Discover.Ports) != len(wantPorts) {
		t.Fatalf("ports length %d, want %d", len(c.Discover.Ports), len(wantPorts))
	}
	for i, w := range wantPorts {
		if c.Discover.Ports[i] != w {
			t.Errorf("ports[%d] = %d, want %d", i, c.Discover.Ports[i], w)
		}
	}
}

func TestModelPathsEmptyByDefault(t *testing.T) {
	t.Setenv("RIGMETRIC_AGENT_TOKEN", "tok")
	c, err := Load(write(t, `{"server":"https://x.example/","engines":[]}`))
	if err != nil {
		t.Fatal(err)
	}
	if c.ModelPaths != nil && len(c.ModelPaths) != 0 {
		t.Errorf("model_paths should be nil/empty, got %v", c.ModelPaths)
	}
}

func TestFindEngine(t *testing.T) {
	c := &Config{Engines: []Engine{{Name: "a"}, {Name: "b"}}}
	if e, _ := c.Find(""); e.Name != "a" {
		t.Error("default should be the first engine")
	}
	if e, _ := c.Find("b"); e.Name != "b" {
		t.Error("named lookup failed")
	}
	if _, err := c.Find("zzz"); err == nil {
		t.Error("unknown engine must fail")
	}
	if _, err := (&Config{}).Find(""); err == nil {
		t.Error("no engines must fail")
	}
}

func TestEngineSummaries(t *testing.T) {
	c := &Config{
		Engines: []Engine{
			{Name: "qwen", EngineName: "llama.cpp", EngineVersion: "1.0", BaseURL: "http://127.0.0.1:8080", Model: "qwen2.5", Quantisation: "Q4_K_M", GPUMode: "cuda", Context: 8192},
			{Name: "vllm", EngineName: "vllm", EngineVersion: "0.6", BaseURL: "http://127.0.0.1:8000", Model: "llama3", Quantisation: "", GPUMode: "cuda", Context: 4096},
		},
	}
	sums := EngineSummaries(c)
	if len(sums) != 2 {
		t.Fatalf("expected 2 summaries, got %d", len(sums))
	}
	got := sums[0]
	if got["name"] != "qwen" || got["engine"] != "llama.cpp" || got["engine_version"] != "1.0" || got["base_url"] != "http://127.0.0.1:8080" || got["model"] != "qwen2.5" || got["quantisation"] != "Q4_K_M" || got["gpu_mode"] != "cuda" || got["context"] != 8192 {
		t.Fatalf("first summary mismatch: %+v", got)
	}
	got = sums[1]
	if got["name"] != "vllm" || got["context"] != 4096 {
		t.Fatalf("second summary mismatch: %+v", got)
	}
}

func TestDiscoverDockerCanBeSwitchedOff(t *testing.T) {
	c, err := Load(write(t, `{"server":"https://rigmetric.example","engines":[{"base_url":"http://127.0.0.1:8080","model":"m"}],"discover":{"docker":false}}`))
	if err != nil || c.Discover.Docker == nil || *c.Discover.Docker {
		t.Fatalf("docker should stay off: %v %v", err, c.Discover.Docker)
	}
}

func TestEngineBaseConventionAndSummaryRedaction(t *testing.T) {
	c, err := Load(write(t, `{"engines":[{"name":"e","base_url":"http://user:password@example.test:8080/v1/?token=secret#private"}]}`))
	if err != nil {
		t.Fatal(err)
	}
	if strings.Contains(c.Engines[0].BaseURL, "/v1") {
		t.Fatal("client would append /v1 twice")
	}
	got := EngineSummaries(c)[0]["base_url"].(string)
	if got != "http://example.test:8080" {
		t.Fatalf("unredacted summary %q", got)
	}
	c.Engines[0].BaseURL = "http://user:secret@%invalid"
	if got := EngineSummaries(c)[0]["base_url"]; got != "" {
		t.Fatal("malformed URL leaked")
	}
}

func TestServerKeysComeBeforeTheEnvironmentAndCanBeRemoved(t *testing.T) {
	t.Setenv("ENGINE_KEY_FROM_ENV", "from-env")
	e := Engine{Name: "strata", APIKeyEnv: "ENGINE_KEY_FROM_ENV"}
	defer SetServerKeys(nil)
	if got := e.APIKey(); got != "from-env" {
		t.Fatalf("without a server key the environment applies, got %q", got)
	}
	if !SetServerKeys(map[string]string{"strata": "from-server"}) {
		t.Fatal("a new key is a change")
	}
	if got := e.APIKey(); got != "from-server" {
		t.Fatalf("the key set in the web interface wins, got %q", got)
	}
	if SetServerKeys(map[string]string{"strata": "from-server"}) {
		t.Fatal("the same keys are not a change")
	}
	if got := (Engine{Name: "other"}).APIKey(); got != "" {
		t.Fatalf("a key is for one engine only, got %q", got)
	}
	if !SetServerKeys(map[string]string{}) {
		t.Fatal("removing the keys is a change")
	}
	if got := e.APIKey(); got != "from-env" {
		t.Fatalf("after removal the environment applies again, got %q", got)
	}
}

func TestCloudConfigMergesWithoutChangingLocalEnginesOrLeakingKeys(t *testing.T) {
	c := &Config{Cloud: true, Engines: []Engine{{Name: "local", BaseURL: "http://local.example.test"}}}
	c.SetCloudEngines([]Engine{{Name: "cloud-example", ProviderID: "example", Model: "model", GPUMode: "cloud", Runnable: true, Headers: map[string]string{"X-Title": "example"}}})
	SetServerKeys(map[string]string{"cloud-example": "example-provider-key"})
	defer SetServerKeys(nil)
	e, err := c.Find("cloud-example")
	if err != nil || e.APIKey() != "example-provider-key" || len(c.Engines) != 1 {
		t.Fatalf("cloud config %+v %v", e, err)
	}
	raw, _ := json.Marshal(EngineSummaries(c))
	if strings.Contains(string(raw), "example-provider-key") || strings.Contains(string(raw), "extra_headers") {
		t.Fatal("private configuration in inventory")
	}
	c.SetCloudEngines(nil)
	if _, err := c.Find("cloud-example"); err == nil {
		t.Fatal("removed cloud engine remains selectable")
	}
	if _, err := c.Find("local"); err != nil {
		t.Fatal(err)
	}
}
