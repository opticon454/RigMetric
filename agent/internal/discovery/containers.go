package discovery

import (
	"context"
	"encoding/json"
	"os/exec"
	"strings"
	"time"
)

// Container represents a discovered LLM container.
type Container struct {
	Name  string `json:"name"`
	Image string `json:"image"`
	Ports string `json:"ports"`
}

var discoverPatterns = []string{
	"llama", "vllm", "sglang", "ollama", "tgi",
	"lmstudio", "strata", "momoe", "koboldcpp",
}

func containsPattern(s string) bool {
	lower := strings.ToLower(s)
	for _, p := range discoverPatterns {
		if strings.Contains(lower, p) {
			return true
		}
	}
	return false
}

// Only format required fields: complete Docker rows can perform slow filesystem reads.
const containerListFormat = `{"Names":{{json .Names}},"Image":{{json .Image}},"State":{{json .State}},"Status":{{json .Status}},"Ports":{{json .Ports}}}`

// Containers runs docker ps and returns containers whose
// name or image matches one of the known LLM server patterns. Returns an empty
// non-nil slice when docker is missing or the command fails.
func Containers(ctx context.Context) []Container {
	// Remote Docker contexts can stall before the agent connects to the server.
	cctx, cancel := context.WithTimeout(ctx, 3*time.Second)
	defer cancel()

	cmd := exec.CommandContext(cctx, "docker", "ps", "--format", containerListFormat)

	// An SSH helper may retain stdout after the Docker process exits.
	cmd.WaitDelay = 100 * time.Millisecond

	out, err := cmd.Output()
	if err != nil {
		return []Container{}
	}

	var result []Container
	for _, line := range strings.Split(strings.TrimSpace(string(out)), "\n") {
		line = strings.TrimSpace(line)
		if line == "" {
			continue
		}
		var row struct {
			Names string `json:"Names"`
			Image string `json:"Image"`
			Ports string `json:"Ports"`
		}
		if err := json.Unmarshal([]byte(line), &row); err != nil {
			continue
		}
		if !containsPattern(row.Names) && !containsPattern(row.Image) {
			continue
		}
		result = append(result, Container{
			Name:  row.Names,
			Image: row.Image,
			Ports: row.Ports,
		})
	}
	return result
}
