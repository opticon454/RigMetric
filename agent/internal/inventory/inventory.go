// Package inventory collects the hardware and software description stored with every run.
// Anything that cannot be read is left out (null), never reported as zero.
package inventory

import (
	"context"
	"encoding/csv"
	"os"
	"os/exec"
	"runtime"
	"strconv"
	"strings"
	"time"

	"rigmetric/agent/internal/config"
	"rigmetric/agent/internal/discovery"
)

// run executes a command with a timeout and returns stdout, or empty on any failure.
func run(ctx context.Context, name string, args ...string) string {
	ctx, cancel := context.WithTimeout(ctx, 10*time.Second)
	defer cancel()
	cmd := exec.CommandContext(ctx, name, args...)
	cmd.WaitDelay = 100 * time.Millisecond
	out, err := cmd.Output()
	if err != nil {
		return ""
	}
	return strings.TrimSpace(string(out))
}

// GPU is one NVIDIA device. VRAM is nil on unified-memory systems (nvidia-smi reports N/A there).
type GPU struct {
	Index       int    `json:"index"`
	Name        string `json:"name"`
	UUID        string `json:"uuid"`
	VRAMMiB     *int   `json:"vram_mib"`
	Driver      string `json:"driver"`
	VBIOS       string `json:"vbios,omitempty"`
	PCIBus      string `json:"pci_bus,omitempty"`
	PCIeGen     string `json:"pcie_gen,omitempty"`
	PCIeWidth   string `json:"pcie_width,omitempty"`
	PowerLimitW string `json:"power_limit_w,omitempty"`
	UnifiedMem  bool   `json:"unified_memory,omitempty"`
}

// ParseNvidiaSMI reads the CSV from `nvidia-smi --query-gpu=... --format=csv,noheader,nounits`.
func ParseNvidiaSMI(text string) []GPU {
	var gpus []GPU
	r := csv.NewReader(strings.NewReader(text))
	r.TrimLeadingSpace = true
	r.FieldsPerRecord = -1
	rows, _ := r.ReadAll()
	for _, f := range rows {
		if len(f) < 10 {
			continue
		}
		g := GPU{Name: f[1], UUID: f[2], Driver: f[4], VBIOS: f[5], PCIBus: f[6], PCIeGen: clean(f[7]), PCIeWidth: clean(f[8]), PowerLimitW: clean(f[9])}
		g.Index, _ = strconv.Atoi(f[0])
		if v, err := strconv.Atoi(strings.TrimSpace(f[3])); err == nil {
			g.VRAMMiB = &v
		} else {
			g.UnifiedMem = true
		}
		gpus = append(gpus, g)
	}
	return gpus
}

func clean(s string) string {
	s = strings.TrimSpace(s)
	if strings.Contains(s, "N/A") {
		return ""
	}
	return s
}

// Collect gathers everything it can. It never fails; missing sources are simply absent from the result.
func Collect(ctx context.Context) map[string]interface{} {
	host, _ := os.Hostname()
	inv := map[string]interface{}{"hostname": host, "os": runtime.GOOS, "arch": runtime.GOARCH}
	if smi := run(ctx, "nvidia-smi", "--query-gpu=index,name,uuid,memory.total,driver_version,vbios_version,pci.bus_id,pcie.link.gen.current,pcie.link.width.current,power.limit", "--format=csv,noheader,nounits"); smi != "" {
		inv["gpus"] = ParseNvidiaSMI(smi)
	}
	// The sandbox and task images are Linux containers, so a Docker that only runs Windows containers does not count.
	if DockerAvailable(ctx) {
		inv["docker"] = true
	}
	for k, v := range collectPlatform(ctx) {
		inv[k] = v
	}
	return inv
}

// Capabilities lists what this host can run, so the server can refuse a plan it cannot do rather than have a step fail silently.
func Capabilities(inv map[string]interface{}) []string {
	caps := []string{"endpoint", "speed", "load"}
	if d, _ := inv["docker"].(bool); d {
		caps = append(caps, "docker")
	}
	return caps
}

// Catalog gathers read-only engine evidence before hello, within one startup budget.
func Catalog(ctx context.Context, inv map[string]interface{}, cfg *config.Config) {
	ctx, cancel := context.WithTimeout(ctx, 8*time.Second)
	defer cancel()
	evidence := discovery.Installed(ctx, cfg.Discover.Docker == nil || *cfg.Discover.Docker)
	CatalogEvidence(ctx, inv, cfg, evidence)
}

// CatalogEvidence separates host reads from merging, probing and runner registration.
func CatalogEvidence(ctx context.Context, inv map[string]interface{}, cfg *config.Config, evidence discovery.Evidence) {
	ctx, cancel := context.WithTimeout(ctx, 8*time.Second)
	defer cancel()
	modelResults := make(chan []discovery.Model, 1)
	// shortcut: filesystem calls cannot be cancelled, revisit the walker if remote model shares stall.
	go func() { modelResults <- discovery.Models(cfg.ModelPaths) }()
	inventoryOnly := len(cfg.Engines) > 0
	startable := map[string]bool{}
	for _, e := range cfg.Engines {
		if !strings.EqualFold(e.Name, "inventory-only") && !strings.EqualFold(e.EngineName, "inventory-only") {
			inventoryOnly = false
		}
		startable[e.Name] = len(e.StartCmd) > 0
	}
	configured := []discovery.Engine{}
	targets := []discovery.ProbeTarget{}
	summaries := config.ConfiguredEngineSummaries(cfg)
	for _, e := range cfg.Engines {
		models := []string{}
		if e.Model != "" {
			models = append(models, e.Model)
		}
		candidate := discovery.Engine{Name: e.Name, EngineName: e.EngineName, BaseURL: e.BaseURL, Models: models, Configured: true, Sources: []string{"configured"}}
		if candidate.EngineName == "" {
			candidate.EngineName = e.Name
		}
		configured = append(configured, candidate)
		targets = append(targets, discovery.ProbeTarget{Engine: candidate, APIKey: e.APIKey()})
	}
	for _, previous := range config.EngineSummaries(cfg) {
		if previous["configured"] != false {
			continue
		}
		name, _ := previous["name"].(string)
		address, _ := previous["base_url"].(string)
		engine, _ := previous["engine"].(string)
		key := config.DiscoveryKey(name, address)
		if found, err := cfg.Find(name); err == nil && found.BaseURL == address {
			key = found.APIKey()
		}
		targets = append(targets, discovery.ProbeTarget{Engine: discovery.Engine{Name: name, EngineName: engine, BaseURL: address, Sources: []string{"probe"}}, APIKey: key})
	}
	keyEnvs := map[string]string{}
	for _, e := range evidence.Containers {
		if e.BaseURL != "" && e.Status != "stopped" {
			key := ""
			if env := cfg.Discover.ContainerAPIKeyEnvs[e.Name]; env != "" {
				key = os.Getenv(env)
				keyEnvs[discovery.NormaliseBaseURL(e.BaseURL)] = env
			}
			targets = append(targets, discovery.ProbeTarget{Engine: e, APIKey: key})
		}
	}
	ports := append(append([]int(nil), cfg.Discover.Ports...), evidence.Ports...)
	probed := discovery.ProbeEngines(ctx, targets, ports)
	merged := discovery.MergeEngines(configured, evidence.Processes, evidence.Services, evidence.Installs, evidence.Containers, probed)
	endpoints := []discovery.Endpoint{}
	seenEndpoints := map[string]bool{}
	all := make([]map[string]interface{}, 0, len(merged))
	var discovered []config.Engine
	for _, e := range merged {
		if !e.Configured && e.Status != "ready" && e.Status != "auth_required" {
			continue
		}
		summary := map[string]interface{}{"name": e.Name, "engine": e.EngineName, "base_url": e.BaseURL, "models": e.Models}
		if e.Configured {
			for _, original := range summaries {
				if original["name"] == e.Name {
					for k, v := range original {
						summary[k] = v
					}
					break
				}
			}
		}
		summary["base_url"] = e.BaseURL
		isInventoryOnly := strings.EqualFold(e.Name, "inventory-only") || strings.EqualFold(e.EngineName, "inventory-only")
		runnable := !inventoryOnly && !isInventoryOnly && (e.Status == "ready" || (e.Configured && startable[e.Name]))
		summary["status"], summary["sources"], summary["configured"], summary["runnable"] = e.Status, e.Sources, e.Configured, runnable
		if inventoryOnly || isInventoryOnly {
			summary["unavailable_reason"] = "inventory only"
		}
		if len(e.Models) > 0 && !e.Configured {
			summary["model"] = e.Models[0]
		}
		if !inventoryOnly && !e.Configured && e.Status == "ready" && e.BaseURL != "" {
			model := ""
			if len(e.Models) > 0 {
				model = e.Models[0]
			}
			discovered = append(discovered, config.Engine{Name: e.Name, EngineName: e.EngineName, BaseURL: e.BaseURL, Model: model, APIKeyEnv: keyEnvs[e.BaseURL], RequestTimeout: 600, ReadyTimeoutS: 600})
		}
		if e.Status == "ready" && e.BaseURL != "" && !seenEndpoints[e.BaseURL] {
			seenEndpoints[e.BaseURL] = true
			source := "probe"
			if e.Configured {
				source = "configured"
			}
			endpoints = append(endpoints, discovery.Endpoint{BaseURL: e.BaseURL, Models: e.Models, Source: source})
		}
		all = append(all, summary)
	}
	cfg.SetDiscovery(discovered, all)
	var models []discovery.Model
	select {
	case models = <-modelResults:
	case <-ctx.Done():
	}
	inv["catalog"] = map[string]interface{}{"models": models, "endpoints": endpoints, "engines": all, "containers": evidence.Containers}
}

// DockerAvailable checks only whether Linux sandbox containers can run, without collecting host hardware.
func DockerAvailable(ctx context.Context) bool {
	return run(ctx, "docker", "version", "--format", "{{.Server.Os}}") == "linux"
}
