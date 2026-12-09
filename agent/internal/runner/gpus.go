package runner

import (
	"context"
	"encoding/json"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"strconv"
	"strings"

	"rigmetric/agent/internal/config"
)

type hostGPU struct {
	Index int    `json:"index"`
	Name  string `json:"name"`
	UUID  string `json:"uuid"`
}

func (r *Runner) hostGPUs() []hostGPU {
	if r.Hardware == nil {
		return nil
	}
	raw, _ := json.Marshal(r.Hardware()["gpus"])
	var out []hostGPU
	_ = json.Unmarshal(raw, &out)
	return out
}

// applyGPUs puts the engine on the GPUs a step asks for (params "gpus": GPU UUIDs from the host's inventory). The engine's gpu_cmd runs with
// RIGMETRIC_GPU_UUIDS, RIGMETRIC_GPU_INDEXES and CUDA_VISIBLE_DEVICES set, then the agent waits for the engine to be ready. The same selection is not applied
// twice in a row, so a job's steps share one engine start. It records the choice so every run made by the step says which GPUs it used.
func (r *Runner) applyGPUs(ctx context.Context, e *config.Engine, params Message) error {
	want := strList(params, "gpus")
	if len(want) == 0 {
		r.gpuSel = nil
		// An engine an earlier job left on a subset goes back to every GPU, so a test that chose none is not measured on leftovers.
		if len(e.GPUCmd) > 0 && r.lastGPUKey(e.Name) != "" {
			for _, g := range r.hostGPUs() {
				want = append(want, g.UUID)
			}
			if err := r.restartOnGPUs(ctx, e, want); err != nil {
				return err
			}
			r.setLastGPUKey(e.Name, "")
			r.gpuApplied = ""
		}
		return nil
	}
	if len(e.GPUCmd) == 0 {
		return fmt.Errorf("%w: engine %q has no gpu_cmd in the agent configuration, so it cannot be restricted to chosen GPUs", ErrUnsupported, e.Name)
	}
	have := r.hostGPUs()
	var sel []hostGPU
	for _, u := range want {
		found := false
		for _, g := range have {
			if g.UUID == u {
				sel, found = append(sel, g), true
				break
			}
		}
		if !found {
			return fmt.Errorf("GPU %q is not in this host's inventory", u)
		}
	}
	var uuids, idx, names []string
	for _, g := range sel {
		uuids, idx, names = append(uuids, g.UUID), append(idx, strconv.Itoa(g.Index)), append(names, g.Name)
	}
	r.gpuSel = Message{"uuids": uuids, "indexes": idx, "names": names}
	e.GPUMode = strings.Join(names, " + ")
	key := e.Name + "|" + strings.Join(uuids, ",")
	if r.gpuApplied == key {
		return nil
	}
	if err := r.restartOnGPUs(ctx, e, uuids); err != nil {
		r.gpuApplied = ""
		return err
	}
	r.gpuApplied = key
	r.setLastGPUKey(e.Name, strings.Join(uuids, ","))
	return nil
}

// restartOnGPUs runs the engine's gpu_cmd for the given GPU UUIDs and waits for the engine to be ready.
func (r *Runner) restartOnGPUs(ctx context.Context, e *config.Engine, uuids []string) error {
	have := r.hostGPUs()
	var idx []string
	for _, u := range uuids {
		for _, g := range have {
			if g.UUID == u {
				idx = append(idx, strconv.Itoa(g.Index))
			}
		}
	}
	cmd := exec.CommandContext(ctx, e.GPUCmd[0], e.GPUCmd[1:]...)
	cmd.Env = append(toolEnvironment(), "RIGMETRIC_GPU_UUIDS="+strings.Join(uuids, ","), "RIGMETRIC_GPU_INDEXES="+strings.Join(idx, ","), "CUDA_VISIBLE_DEVICES="+strings.Join(idx, ","))
	if out, err := cmd.CombinedOutput(); err != nil {
		return fmt.Errorf("gpu_cmd failed: %v: %s", err, tailString(string(out), 400))
	}
	if _, err := waitReady(ctx, *e); err != nil {
		return fmt.Errorf("the engine did not become ready on the chosen GPUs: %w", err)
	}
	return nil
}

// The selection an engine was last restricted to survives an agent restart in a small file, so "no GPUs chosen" can undo it.
func (r *Runner) gpuKeyFile(engine string) string {
	return filepath.Join(r.cacheRoot(), "gpu-selection-"+strings.Map(func(c rune) rune {
		if c >= 'a' && c <= 'z' || c >= 'A' && c <= 'Z' || c >= '0' && c <= '9' || c == '-' {
			return c
		}
		return '_'
	}, engine)+".txt")
}

func (r *Runner) lastGPUKey(engine string) string {
	b, _ := os.ReadFile(r.gpuKeyFile(engine))
	return strings.TrimSpace(string(b))
}

func (r *Runner) setLastGPUKey(engine, key string) {
	if key == "" {
		_ = os.Remove(r.gpuKeyFile(engine))
		return
	}
	_ = os.MkdirAll(r.cacheRoot(), 0o700)
	_ = os.WriteFile(r.gpuKeyFile(engine), []byte(key), 0o600)
}

func (r *Runner) cacheRoot() string {
	if r.Cfg != nil && r.Cfg.CacheDir != "" {
		return r.Cfg.CacheDir
	}
	base, err := os.UserCacheDir()
	if err != nil {
		base = os.TempDir()
	}
	return filepath.Join(base, "rigmetric-agent")
}

func tailString(s string, n int) string {
	if len(s) > n {
		return s[len(s)-n:]
	}
	return s
}
