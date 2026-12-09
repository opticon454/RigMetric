package engine

import (
	"context"
	"strings"
	"time"
)

// GetEngineVersion reads the serving build when the engine exposes it.
func (c *Client) GetEngineVersion(ctx context.Context, engineName string) string {
	ctx, cancel := context.WithTimeout(ctx, time.Second)
	defer cancel()
	var path string
	switch strings.ToLower(strings.TrimSpace(engineName)) {
	case "llama.cpp", "strata", "momoe":
		var props struct {
			BuildInfo string `json:"build_info"`
		}
		if c.queryModel(ctx, "", "/props", nil, &props) {
			return strings.TrimSpace(props.BuildInfo)
		}
		return ""
	case "vllm":
		path = "/version"
	case "ollama", "llama-swap":
		path = "/api/version"
	case "sglang":
		path = "/server_info"
	case "tgi", "text-generation-inference":
		path = "/info"
	case "koboldcpp":
		path = "/api/extra/version"
	default:
		return ""
	}
	var info struct {
		Version string `json:"version"`
	}
	if c.queryModel(ctx, "", path, nil, &info) && strings.TrimSpace(info.Version) != "" {
		return strings.TrimSpace(info.Version)
	}
	// Older SGLang servers only expose the legacy route.
	info.Version = ""
	if path == "/server_info" && c.queryModel(ctx, "", "/get_server_info", nil, &info) {
		return strings.TrimSpace(info.Version)
	}
	return ""
}
