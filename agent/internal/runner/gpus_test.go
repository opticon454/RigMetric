//go:build !windows

package runner

import (
	"context"
	"errors"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func gpuRunner(t *testing.T, gpuCmd []string, url string) (*Runner, *fakeUp) {
	c := cfg(url)
	c.CacheDir = t.TempDir()
	c.Engines[0].GPUCmd = gpuCmd
	up := &fakeUp{}
	hw := Message{"gpus": []map[string]interface{}{{"index": 0, "name": "GPU A", "uuid": "GPU-a"}, {"index": 1, "name": "GPU B", "uuid": "GPU-b"}, {"index": 2, "name": "GPU C", "uuid": "GPU-c"}}}
	return &Runner{Cfg: c, Up: up, Hardware: func() Message { return hw }}, up
}

// A step that names GPUs restarts the engine on exactly those GPUs once, and every run it makes records them.
func TestAStepRunsOnTheChosenGPUsOnly(t *testing.T) {
	srv, _ := engineFake(t)
	out := filepath.Join(t.TempDir(), "seen")
	r, up := gpuRunner(t, []string{"/bin/sh", "-c", `echo "$RIGMETRIC_GPU_UUIDS|$RIGMETRIC_GPU_INDEXES|$CUDA_VISIBLE_DEVICES" >> ` + out}, srv.URL)
	p := Message{"gpus": []interface{}{"GPU-c", "GPU-a"}, "prompt_tokens": float64(64), "output_tokens": float64(4), "warmup": float64(0), "runs": float64(1)}
	for i := 0; i < 2; i++ { // two steps with the same selection share one engine start
		if err := r.Step(context.Background(), "j", "speed.short", p); err != nil {
			t.Fatal(err)
		}
	}
	got, _ := os.ReadFile(out)
	if string(got) != "GPU-c,GPU-a|2,0|2,0\n" {
		t.Fatalf("gpu_cmd saw %q", got)
	}
	run := up.runs[0]
	if run["gpu_mode"] != "GPU C + GPU A" || run["settings"].(Message)["gpus"].(Message)["uuids"].([]string)[0] != "GPU-c" {
		t.Errorf("the run must record the chosen GPUs: %+v", run)
	}
	if run["settings"].(Message)["test"] != "speed.short" {
		t.Errorf("the run must record which test made it: %+v", run["settings"])
	}
}

func TestChosenGPUsNeedAGpuCmdAndKnownGPUs(t *testing.T) {
	srv, _ := engineFake(t)
	r, _ := gpuRunner(t, nil, srv.URL)
	err := r.Step(context.Background(), "j", "speed.short", Message{"gpus": []interface{}{"GPU-a"}})
	if !errors.Is(err, ErrUnsupported) || !strings.Contains(err.Error(), "gpu_cmd") {
		t.Errorf("an engine with no gpu_cmd must refuse: %v", err)
	}
	r, _ = gpuRunner(t, []string{"/bin/true"}, srv.URL)
	if err := r.Step(context.Background(), "j", "speed.short", Message{"gpus": []interface{}{"GPU-nope"}}); err == nil || !strings.Contains(err.Error(), "inventory") {
		t.Errorf("an unknown GPU must be refused: %v", err)
	}
}

// A later step that chooses no GPUs puts an engine an earlier job restricted back on every GPU, even after the agent restarted.
func TestNoGPUsChosenRestoresAllGPUsAfterARestrictedJob(t *testing.T) {
	srv, _ := engineFake(t)
	out := filepath.Join(t.TempDir(), "seen")
	r, _ := gpuRunner(t, []string{"/bin/sh", "-c", `echo "$RIGMETRIC_GPU_UUIDS" >> ` + out}, srv.URL)
	small := Message{"prompt_tokens": float64(64), "output_tokens": float64(4), "warmup": float64(0), "runs": float64(1)}
	with := Message{"gpus": []interface{}{"GPU-b"}}
	for k, v := range small {
		with[k] = v
	}
	if err := r.Step(context.Background(), "j1", "speed.short", with); err != nil {
		t.Fatal(err)
	}
	restarted := &Runner{Cfg: r.Cfg, Up: &fakeUp{}, Hardware: r.Hardware} // the agent restarted: only the file remembers
	for i := 0; i < 2; i++ {
		if err := restarted.Step(context.Background(), "j2", "speed.short", small); err != nil {
			t.Fatal(err)
		}
	}
	got, _ := os.ReadFile(out)
	if string(got) != "GPU-b\nGPU-a,GPU-b,GPU-c\n" { // restricted once, restored once, and not again
		t.Fatalf("gpu_cmd saw %q", got)
	}
}
