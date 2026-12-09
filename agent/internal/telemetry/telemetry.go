// Package telemetry samples power, temperature, clocks and memory. A value that a machine cannot report is omitted, never sent as zero.
package telemetry

import (
	"context"
	"os/exec"
	"strconv"
	"strings"
	"time"
)

// Point is one reading. Device is "gpu0", "cpu", "system" and so on.
type Point struct {
	TS     float64  `json:"ts"`
	Device string   `json:"device"`
	Metric string   `json:"metric"`
	Value  *float64 `json:"value"`
}

// Source produces readings; each platform contributes its own.
type Source interface {
	Name() string
	Sample(ctx context.Context, now time.Time) []Point
}

// Sampler polls every source on each tick.
type Sampler struct {
	Sources []Source
}

// NewSampler returns the sources available on this machine.
func NewSampler() *Sampler {
	s := &Sampler{}
	if _, err := exec.LookPath("nvidia-smi"); err == nil {
		s.Sources = append(s.Sources, &NvidiaSMI{})
	}
	s.Sources = append(s.Sources, platformSources()...)
	return s
}

// Sample reads every source once.
func (s *Sampler) Sample(ctx context.Context) []Point {
	now := time.Now()
	var out []Point
	for _, src := range s.Sources {
		out = append(out, src.Sample(ctx, now)...)
	}
	return out
}

func point(now time.Time, device, metric string, v float64) Point {
	return Point{TS: float64(now.UnixNano()) / 1e9, Device: device, Metric: metric, Value: &v}
}

// NvidiaSMI reads GPU power, temperature, utilisation, clocks and memory through nvidia-smi (works on Linux and Windows).
type NvidiaSMI struct {
	query string
}

func (*NvidiaSMI) Name() string { return "nvidia-smi" }

var nvidiaFields = []struct{ query, metric string }{
	{"power.draw", "power_w"}, {"temperature.gpu", "temp_c"}, {"utilization.gpu", "util_pct"}, {"clocks.current.sm", "clock_sm_mhz"},
	{"clocks.current.memory", "clock_mem_mhz"}, {"memory.used", "vram_used_mib"}, {"memory.total", "vram_total_mib"}, {"fan.speed", "fan_pct"}, {"power.limit", "power_limit_w"},
}

func (n *NvidiaSMI) Sample(ctx context.Context, now time.Time) []Point {
	ctx, cancel := context.WithTimeout(ctx, 5*time.Second)
	defer cancel()
	if n.query != "" {
		return ParseNvidia(n.queryGPU(ctx, n.query), now)
	}
	base := "index"
	for _, f := range nvidiaFields {
		base += "," + f.query
	}
	for _, reasonField := range []string{",clocks_event_reasons.active", ",clocks_throttle_reasons.active", ""} {
		query := base + reasonField
		if out := n.queryGPU(ctx, query); out != "" {
			n.query = query
			return ParseNvidia(out, now)
		}
	}
	return nil
}

func (*NvidiaSMI) queryGPU(ctx context.Context, query string) string {
	out, err := exec.CommandContext(ctx, "nvidia-smi", "--query-gpu="+query, "--format=csv,noheader,nounits").Output()
	if err != nil {
		return ""
	}
	return string(out)
}

// ParseNvidia turns nvidia-smi CSV rows into points, skipping [N/A] and unparsable cells.
func ParseNvidia(text string, now time.Time) []Point {
	var pts []Point
	for _, line := range strings.Split(strings.TrimSpace(text), "\n") {
		f := strings.Split(line, ",")
		if len(f) != len(nvidiaFields)+1 && len(f) != len(nvidiaFields)+2 {
			continue
		}
		index := strings.TrimSpace(f[0])
		if _, err := strconv.ParseUint(index, 10, 32); err != nil {
			continue
		}
		dev := "gpu" + index
		for i, field := range nvidiaFields {
			if v, err := strconv.ParseFloat(strings.TrimSpace(f[i+1]), 64); err == nil {
				pts = append(pts, point(now, dev, field.metric, v))
			}
		}
		if len(f) == len(nvidiaFields)+2 {
			mask := strings.TrimSpace(f[len(f)-1])
			base := 10
			if strings.HasPrefix(strings.ToLower(mask), "0x") {
				mask, base = mask[2:], 16
			}
			// The telemetry value is a float64, so only store masks it can represent exactly.
			if v, err := strconv.ParseUint(mask, base, 53); err == nil {
				pts = append(pts, point(now, dev, "throttle_reasons", float64(v)))
			}
		}
	}
	return pts
}
