package discovery

import (
	"bytes"
	"context"
	"encoding/json"
	"io"
	"os"
	"os/exec"
	"path/filepath"
	"regexp"
	"runtime"
	"sort"
	"strconv"
	"strings"
	"time"
)

// Evidence contains names only; commands, environment and service contents stay private.
type Evidence struct {
	Processes  []string
	Services   []string
	Installs   []string
	Containers []Engine
	Ports      []int
}

// Installed reads bounded local evidence without running installed engines.
func Installed(ctx context.Context, docker bool) Evidence {
	ctx, cancel := context.WithTimeout(ctx, 3*time.Second)
	defer cancel()
	e := Evidence{}
	if runtime.GOOS == "linux" {
		e.Processes = readProcesses(ctx, "/proc")
		for _, dir := range []string{"/etc/systemd/system", "/usr/lib/systemd/system", "/lib/systemd/system"} {
			e.Services = append(e.Services, readInstalledNames(ctx, dir, ".service", false)...)
		}
		e.Installs = readInstalledNames(ctx, "/opt", "", true)
		for _, file := range []string{"/proc/net/tcp", "/proc/net/tcp6"} {
			if body, err := readLimited(file, 128<<10); err == nil {
				e.Ports = append(e.Ports, parseListeningPorts(string(body))...)
			}
		}
	}
	if docker && ctx.Err() == nil {
		cmd := exec.CommandContext(ctx, "docker", "ps", "-a", "--format", containerListFormat)
		cmd.WaitDelay = 100 * time.Millisecond
		var out limitedOutput
		cmd.Stdout = &out
		if cmd.Run() == nil {
			e.Containers, e.Ports = parseInstalledContainers(out.Bytes(), e.Ports)
			e.Containers = addContainerNetworks(ctx, e.Containers)
		}
	}
	return e
}

type limitedOutput struct{ bytes.Buffer }

func (b *limitedOutput) Write(p []byte) (int, error) {
	if b.Len()+len(p) > 1<<20 {
		return 0, io.ErrShortBuffer
	}
	return b.Buffer.Write(p)
}

func readLimited(path string, limit int64) ([]byte, error) {
	f, err := os.Open(path)
	if err != nil {
		return nil, err
	}
	defer f.Close()
	return io.ReadAll(io.LimitReader(f, limit))
}
func readInstalledNames(ctx context.Context, root, suffix string, dirsOnly bool) []string {
	f, err := os.Open(root)
	if err != nil {
		return nil
	}
	defer f.Close()
	entries, _ := f.ReadDir(1024)
	out := []string{}
	for _, entry := range entries {
		if ctx.Err() != nil || len(out) >= 256 {
			break
		}
		name := entry.Name()
		if (dirsOnly && !entry.IsDir()) || (!dirsOnly && entry.IsDir()) || !strings.HasSuffix(name, suffix) {
			continue
		}
		if recogniseEngine(name) != "" {
			out = append(out, strings.TrimSuffix(name, suffix))
		}
	}
	sort.Strings(out)
	return out
}
func readProcesses(ctx context.Context, root string) []string {
	f, err := os.Open(root)
	if err != nil {
		return nil
	}
	defer f.Close()
	entries, _ := f.ReadDir(4096)
	names := []string{}
	seen := map[string]bool{}
	for _, entry := range entries {
		if ctx.Err() != nil || len(names) >= 256 {
			break
		}
		if _, err := strconv.Atoi(entry.Name()); err != nil {
			continue
		}
		raw, err := readLimited(filepath.Join(root, entry.Name(), "comm"), 64)
		if err != nil {
			continue
		}
		name := strings.TrimSpace(string(raw))
		if recogniseEngine(name) != "" && !seen[name] {
			seen[name] = true
			names = append(names, name)
		}
	}
	sort.Strings(names)
	return names
}

func recogniseEngine(name string) string {
	name = strings.ToLower(name)
	for _, item := range []struct{ pattern, label string }{{"llama-swap", "llama-swap"}, {"momoe", "momoe"}, {"strata", "strata"}, {"vllm", "vllm"}, {"sglang", "sglang"}, {"ollama", "ollama"}, {"lmstudio", "lmstudio"}, {"koboldcpp", "koboldcpp"}, {"llama", "llama.cpp"}, {"text-generation-inference", "tgi"}} {
		if strings.Contains(name, item.pattern) {
			return item.label
		}
	}
	return ""
}
func parseListeningPorts(body string) []int {
	seen := map[int]bool{}
	out := []int{}
	for _, line := range strings.Split(body, "\n") {
		f := strings.Fields(line)
		if len(f) < 4 || f[3] != "0A" {
			continue
		}
		parts := strings.Split(f[1], ":")
		if len(parts) != 2 {
			continue
		}
		port, err := strconv.ParseInt(parts[1], 16, 32)
		if err == nil && port > 0 && port < 65536 && !seen[int(port)] && len(out) < 64 {
			seen[int(port)] = true
			out = append(out, int(port))
		}
	}
	sort.Ints(out)
	return out
}

var publishedPort = regexp.MustCompile(`(?:127\.0\.0\.1|0\.0\.0\.0|\[::\]):([0-9]+)->`)

func parseInstalledContainers(body []byte, ports []int) ([]Engine, []int) {
	engines := []Engine{}
	for _, line := range bytes.Split(body, []byte("\n")) {
		if len(engines) >= 256 {
			break
		}
		var row struct{ Names, Image, State, Status, Ports string }
		if json.Unmarshal(line, &row) != nil {
			continue
		}
		label := recogniseEngine(row.Names + " " + row.Image)
		if label == "" {
			continue
		}
		status := "stopped"
		running := row.State == "running" || (row.State == "" && strings.HasPrefix(row.Status, "Up"))
		if running {
			status = "unreachable"
		}
		e := Engine{Name: row.Names, EngineName: label, Status: status, Sources: []string{"container"}, Image: row.Image, Ports: row.Ports}
		// Published ports are read only for running containers; stopped bindings are not ready endpoints.
		if running {
			for _, match := range publishedPort.FindAllStringSubmatch(row.Ports, 8) {
				p, _ := strconv.Atoi(match[1])
				if p > 0 && p < 65536 {
					endpoint := e
					endpoint.BaseURL = "http://127.0.0.1:" + strconv.Itoa(p)
					engines = append(engines, endpoint)
					ports = append(ports, p)
				}
			}
		}
		if !running || len(publishedPort.FindAllStringSubmatch(row.Ports, 8)) == 0 {
			engines = append(engines, e)
		}
	}
	return engines, ports
}

// addContainerNetworks gives running containers with no published port an endpoint on their own network address
// (macvlan, br0 and user-defined networks are not reachable through 127.0.0.1).
func addContainerNetworks(ctx context.Context, in []Engine) []Engine {
	names := []string{}
	for _, e := range in {
		if e.BaseURL == "" && e.Status != "stopped" && len(names) < 64 {
			names = append(names, e.Name)
		}
	}
	if len(names) == 0 {
		return in
	}
	cmd := exec.CommandContext(ctx, "docker", append([]string{"inspect"}, names...)...)
	cmd.WaitDelay = 100 * time.Millisecond
	var out limitedOutput
	cmd.Stdout = &out
	if cmd.Run() != nil && out.Len() == 0 {
		return in
	}
	return applyContainerNetworks(in, out.Bytes())
}

func applyContainerNetworks(in []Engine, inspect []byte) []Engine {
	var rows []struct {
		Name            string
		Config          struct{ ExposedPorts map[string]json.RawMessage }
		NetworkSettings struct {
			Networks map[string]struct{ IPAddress string }
		}
	}
	if json.Unmarshal(inspect, &rows) != nil {
		return in
	}
	addr := map[string][]string{}
	for _, r := range rows {
		ports := []string{}
		for p := range r.Config.ExposedPorts {
			if n, proto, _ := strings.Cut(p, "/"); proto == "tcp" {
				ports = append(ports, n)
			}
		}
		sort.Strings(ports)
		if len(ports) == 0 {
			ports = []string{"8080"}
		}
		for _, n := range r.NetworkSettings.Networks {
			for _, p := range ports {
				if n.IPAddress != "" && len(addr[strings.TrimPrefix(r.Name, "/")]) < 8 {
					addr[strings.TrimPrefix(r.Name, "/")] = append(addr[strings.TrimPrefix(r.Name, "/")], "http://"+n.IPAddress+":"+p)
				}
			}
		}
	}
	out := make([]Engine, 0, len(in))
	for _, e := range in {
		urls := addr[e.Name]
		if e.BaseURL != "" || len(urls) == 0 {
			out = append(out, e)
			continue
		}
		for _, u := range urls {
			c := e
			c.BaseURL = u
			out = append(out, c)
		}
	}
	return out
}
