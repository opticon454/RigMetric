// Package config loads the agent's JSON configuration. Secrets are read from the environment, never stored in the file.
package config

import (
	"encoding/json"
	"errors"
	"fmt"
	"net/url"
	"os"
	"strings"
	"sync"
)

// Engine describes one local model server the agent can test.
type Engine struct {
	discovered          bool
	ProxyKey            string             `json:"-"`
	Kind                string             `json:"kind,omitempty"`
	ProviderID          string             `json:"provider_id,omitempty"`
	ModelID             string             `json:"model_id,omitempty"`
	Headers             map[string]string  `json:"extra_headers,omitempty"`
	Concurrency         int                `json:"request_concurrency,omitempty"`
	Prices              map[string]*string `json:"prices,omitempty"`
	BudgetEnabled       bool               `json:"budget_enabled,omitempty"`
	JobCapUSD           *string            `json:"job_cap_usd,omitempty"`
	MonthlyRemainingUSD *string            `json:"monthly_remaining_usd,omitempty"`
	MonthlyCapUSD       *string            `json:"monthly_cap_usd,omitempty"`
	Runnable            bool               `json:"runnable"`

	Name           string                 `json:"name"`
	BaseURL        string                 `json:"base_url"`
	APIKeyEnv      string                 `json:"api_key_env"`
	Model          string                 `json:"model"`
	EngineName     string                 `json:"engine"`
	EngineVersion  string                 `json:"engine_version"`
	Family         string                 `json:"family"`
	Quantisation   string                 `json:"quantisation"`
	GPUMode        string                 `json:"gpu_mode"`
	Context        int                    `json:"context"`
	Tags           []string               `json:"tags"`
	ExtraBody      map[string]interface{} `json:"extra_body"`
	StartCmd       []string               `json:"start_cmd"`
	StopCmd        []string               `json:"stop_cmd"`
	GPUCmd         []string               `json:"gpu_cmd"` // restarts the engine on the GPUs in RIGMETRIC_GPU_UUIDS / RIGMETRIC_GPU_INDEXES; needed to run a test on chosen GPUs
	ReadyURL       string                 `json:"ready_url"`
	ReadyTimeoutS  int                    `json:"ready_timeout_seconds"`
	RequestTimeout int                    `json:"request_timeout_seconds"`
}

var (
	serverKeysMu          sync.RWMutex
	serverKeys            = map[string]string{}
	discoveryKeyEndpoints = map[string]string{}
)

// SetServerKeys replaces the engine API keys the server supplied (by engine name). They live in memory only. It reports whether they changed.
func SetServerKeys(keys map[string]string) bool {
	serverKeysMu.Lock()
	defer serverKeysMu.Unlock()
	if len(keys) == len(serverKeys) {
		same := true
		for name, key := range keys {
			if serverKeys[name] != key {
				same = false
				break
			}
		}
		if same {
			return false
		}
	}
	next := make(map[string]string, len(keys))
	for name, old := range serverKeys {
		if keys[name] != old {
			delete(discoveryKeyEndpoints, name)
		}
	}
	for name, key := range keys {
		next[name] = key
	}
	serverKeys = next
	return true
}

// ServerKey returns the key the server supplied for an engine, or empty.
func ServerKey(name string) string {
	serverKeysMu.RLock()
	defer serverKeysMu.RUnlock()
	return serverKeys[name]
}

// DiscoveryKey prevents a reused discovery name from sending its key to a different endpoint.
func DiscoveryKey(name, endpoint string) string {
	serverKeysMu.Lock()
	defer serverKeysMu.Unlock()
	key := serverKeys[name]
	if key == "" || endpoint == "" {
		return ""
	}
	if bound := discoveryKeyEndpoints[name]; bound != "" && bound != endpoint {
		return ""
	}
	discoveryKeyEndpoints[name] = endpoint
	return key
}

// APIKey returns the key the server supplied for this engine (set under Hardware in the web interface), else the key named by APIKeyEnv, else empty.
func (e Engine) APIKey() string {
	if e.ProxyKey != "" {
		return e.ProxyKey
	}
	if e.discovered {
		if key := DiscoveryKey(e.Name, e.BaseURL); key != "" {
			return key
		}
	} else if key := ServerKey(e.Name); key != "" {
		return key
	}
	if e.APIKeyEnv == "" {
		return ""
	}
	return os.Getenv(e.APIKeyEnv)
}

// Discover describes optional auto-discovery settings.
type Discover struct {
	Docker *bool `json:"docker"` // nil means on
	Ports  []int `json:"ports"`
	// ProbeListeners: guess at listening local ports for engines. nil means on; the server's setting replaces it while connected.
	ProbeListeners *bool `json:"probe_listeners"`
	// ContainerAPIKeyEnvs names the env var holding the API key for a discovered container, by exact container name.
	ContainerAPIKeyEnvs map[string]string `json:"container_api_key_envs"`
}

// Config is the whole agent configuration.
type Config struct {
	Cloud        bool `json:"cloud"`
	cloudMu      sync.RWMutex
	cloudEngines []Engine

	Server                   string   `json:"server"`
	TokenEnv                 string   `json:"token_env"`
	Token                    string   `json:"-"`
	SpoolDir                 string   `json:"spool_dir"`
	CacheDir                 string   `json:"cache_dir"` // agent state (GPU selection); defaults to the user cache folder
	TelemetryIntervalSeconds int      `json:"telemetry_interval_seconds"`
	Engines                  []Engine `json:"engines"`
	discoveryMu              sync.RWMutex
	discoveredEngines        []Engine
	engineInventory          []map[string]interface{}
	ModelPaths               []string `json:"model_paths"`
	Discover                 Discover `json:"discover"`
}

// WebSocketURL turns the configured server address into the agent endpoint.
func (c *Config) WebSocketURL() (string, error) {
	u, err := url.Parse(c.Server)
	if err != nil || u.Host == "" {
		return "", fmt.Errorf("server %q is not a valid URL", c.Server)
	}
	switch u.Scheme {
	case "http", "ws":
		u.Scheme = "ws"
	case "https", "wss":
		u.Scheme = "wss"
	default:
		return "", fmt.Errorf("server must start with http, https, ws or wss, got %q", u.Scheme)
	}
	u.Path = strings.TrimRight(u.Path, "/") + "/ws/agent"
	return u.String(), nil
}

// Find returns the named engine, or the first one when name is empty.
func (c *Config) Find(name string) (Engine, error) {
	c.cloudMu.RLock()
	defer c.cloudMu.RUnlock()
	c.discoveryMu.RLock()
	defer c.discoveryMu.RUnlock()
	engines := append(append(append([]Engine{}, c.Engines...), c.discoveredEngines...), c.cloudEngines...)
	if len(engines) == 0 {
		return Engine{}, errors.New("no engines are configured")
	}
	if name == "" {
		return engines[0], nil
	}
	for _, e := range engines {
		if e.Name == name {
			return e, nil
		}
	}
	return Engine{}, fmt.Errorf("engine %q is not configured", name)
}

// Load reads the file and applies defaults and the RIGMETRIC_SERVER and token environment variables.
func Load(path string) (*Config, error) {
	raw, err := os.ReadFile(path)
	if err != nil {
		return nil, err
	}
	var c Config
	if err := json.Unmarshal(raw, &c); err != nil {
		return nil, fmt.Errorf("%s: %w", path, err)
	}
	if v := os.Getenv("RIGMETRIC_SERVER"); v != "" {
		c.Server = v
	}
	if c.TokenEnv == "" {
		c.TokenEnv = "RIGMETRIC_AGENT_TOKEN"
	}
	c.Token = os.Getenv(c.TokenEnv)
	if os.Getenv("RIGMETRIC_CLOUD_AGENT") == "true" {
		c.Cloud = true
	}
	if c.TelemetryIntervalSeconds <= 0 {
		c.TelemetryIntervalSeconds = 2
	}
	if c.Discover.Docker == nil {
		on := true
		c.Discover.Docker = &on
	}
	if len(c.Discover.Ports) == 0 {
		c.Discover.Ports = []int{8080, 8000, 11434, 1234, 8090}
	}
	for i := range c.Engines {
		if u, err := url.Parse(c.Engines[i].BaseURL); err == nil {
			u.Path = strings.TrimSuffix(strings.TrimRight(u.Path, "/"), "/v1")
			u.RawPath = ""
			c.Engines[i].BaseURL = u.String()
		}
		if c.Engines[i].Name == "" {
			c.Engines[i].Name = fmt.Sprintf("engine%d", i+1)
		}
		if c.Engines[i].RequestTimeout <= 0 {
			c.Engines[i].RequestTimeout = 600
		}
		if c.Engines[i].ReadyTimeoutS <= 0 {
			c.Engines[i].ReadyTimeoutS = 600
		}
	}
	return &c, nil
}

// EngineSummaries returns one map per configured engine with the fields sent in the hello message.
func localEngineSummaries(c *Config) []map[string]interface{} {
	if c == nil {
		return nil
	}
	c.discoveryMu.RLock()
	defer c.discoveryMu.RUnlock()
	if c.engineInventory != nil {
		return c.engineInventory
	}
	return ConfiguredEngineSummaries(c)
}

// SetDiscovery replaces derived targets without changing the user's configured profiles.
func (c *Config) SetDiscovery(engines []Engine, summaries []map[string]interface{}) {
	c.discoveryMu.Lock()
	defer c.discoveryMu.Unlock()
	for i := range engines {
		engines[i].discovered = true
	}
	c.discoveredEngines, c.engineInventory = engines, summaries
}

// ConfiguredEngineSummaries reads explicit profiles without carrying over a previous discovery scan.
func ConfiguredEngineSummaries(c *Config) []map[string]interface{} {
	out := make([]map[string]interface{}, 0, len(c.Engines))
	for _, e := range c.Engines {
		baseURL := e.BaseURL
		if u, err := url.Parse(baseURL); err == nil && (u.Scheme == "http" || u.Scheme == "https") && u.Hostname() != "" {
			u.User = nil
			u.RawQuery = ""
			u.ForceQuery = false
			u.Fragment = ""
			u.RawFragment = ""
			baseURL = u.String()
		} else {
			baseURL = ""
		}
		out = append(out, map[string]interface{}{
			"name":           e.Name,
			"engine":         e.EngineName,
			"engine_version": e.EngineVersion,
			"base_url":       baseURL,
			"model":          e.Model,
			"quantisation":   e.Quantisation,
			"gpu_mode":       e.GPUMode,
			"context":        e.Context,
			"gpu_select":     len(e.GPUCmd) > 0,
		})
	}
	return out
}

// Validate reports every problem at once.
func (c *Config) Validate() error {
	var problems []string
	if _, err := c.WebSocketURL(); err != nil {
		problems = append(problems, err.Error())
	}
	if c.Token == "" {
		problems = append(problems, fmt.Sprintf("the agent token is empty: set %s", c.TokenEnv))
	}
	for _, e := range c.Engines {
		if e.BaseURL == "" {
			problems = append(problems, fmt.Sprintf("engine %q has no base_url", e.Name))
		}
	}
	if len(problems) > 0 {
		return errors.New(strings.Join(problems, "; "))
	}
	return nil
}

// SetCloudEngines replaces only the server-managed engines; local configuration is untouched.
func (c *Config) SetCloudEngines(engines []Engine) {
	c.cloudMu.Lock()
	defer c.cloudMu.Unlock()
	if c.Cloud {
		c.cloudEngines = append([]Engine{}, engines...)
	}
}

// EngineSummaries includes cloud profiles without credentials or request headers.
func EngineSummaries(c *Config) []map[string]interface{} {
	out := localEngineSummaries(c)
	if c == nil {
		return out
	}
	c.cloudMu.RLock()
	defer c.cloudMu.RUnlock()
	for _, e := range c.cloudEngines {
		out = append(out, map[string]interface{}{"name": e.Name, "engine": e.EngineName, "kind": e.Kind, "base_url": e.BaseURL, "model": e.Model, "models": []string{e.Model}, "family": e.Family, "gpu_mode": "cloud", "cloud": true, "provider_id": e.ProviderID, "model_id": e.ModelID, "runnable": e.Runnable})
	}
	return out
}
