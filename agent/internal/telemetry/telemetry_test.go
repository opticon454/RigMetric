package telemetry

import (
	"testing"
	"time"
)

func find(pts []Point, dev, metric string) *float64 {
	for _, p := range pts {
		if p.Device == dev && p.Metric == metric {
			return p.Value
		}
	}
	return nil
}

func TestParseNvidiaSkipsUnavailableValues(t *testing.T) {
	in := "0, 182.50, 61, 97, 1980, 8001, 22000, 24564, 45, 230.00\n1, [N/A], 40, 0, 210, 405, 10, 12288, [N/A], [Not Supported]\nbroken line\n"
	pts := ParseNvidia(in, time.Unix(1000, 0))
	if v := find(pts, "gpu0", "power_w"); v == nil || *v != 182.5 {
		t.Fatalf("gpu0 power: %v", v)
	}
	if find(pts, "gpu1", "power_w") != nil || find(pts, "gpu1", "fan_pct") != nil || find(pts, "gpu1", "power_limit_w") != nil {
		t.Error("unavailable values must be omitted, never sent as zero")
	}
	if v := find(pts, "gpu1", "vram_total_mib"); v == nil || *v != 12288 {
		t.Errorf("gpu1 vram: %v", v)
	}
	for _, p := range pts {
		if p.TS != 1000 {
			t.Fatalf("timestamp %v", p.TS)
		}
	}
}

// The text is what `powermetrics --samplers smc,cpu_power` printed on a real MacBookAir6,2 (Intel, macOS 11.7).
const intelMac = `
*** Sampled system activity (Sun Nov  8 17:54:50 2026 +0800) (1005.26ms elapsed) ***

**** Processor usage ****

Intel energy model derived package power (CPUs+GT+SA): 0.35W

System Average frequency as fraction of nominal: 82.55% (1073.19 Mhz)
Package 0 C-state residency: 98.00% (C2: 6.38% C3: 0.43% C6: 0.00% C7: 91.18% C8: 0.00% C9: 0.00% C10: 0.00% )

**** SMC sensors ****

CPU Thermal level: 0
IO Thermal level: 0
Fan: 1200 rpm
CPU die temperature: 37.13 C
CPU Plimit: 0.00
`

func TestParsePowermetricsIntelMac(t *testing.T) {
	pts := ParsePowermetrics(intelMac, time.Unix(5, 0))
	want := map[string]float64{"cpu.package_power_w": 0.35, "cpu.avg_clock_mhz": 1073.19, "cpu.package_temp_c": 37.13, "system.fan_rpm": 1200}
	got := map[string]float64{}
	for _, p := range pts {
		got[p.Device+"."+p.Metric] = *p.Value
	}
	if len(got) != len(want) {
		t.Fatalf("got %v", got)
	}
	for k, v := range want {
		if got[k] != v {
			t.Errorf("%s = %v, want %v", k, got[k], v)
		}
	}
}

func TestParsePowermetricsAppleSiliconAndEmpty(t *testing.T) {
	pts := ParsePowermetrics("CPU Power: 1500 mW\nGPU Power: 250 mW\n", time.Unix(5, 0))
	got := map[string]float64{}
	for _, p := range pts {
		got[p.Device+"."+p.Metric] = *p.Value
	}
	if got["cpu.package_power_w"] != 1.5 || got["gpu0.power_w"] != 0.25 {
		t.Errorf("milliwatts must become watts: %v", got)
	}
	if len(ParsePowermetrics("", time.Unix(5, 0))) != 0 || len(ParsePowermetrics("garbage\n", time.Unix(5, 0))) != 0 {
		t.Error("nothing readable must give no points, never zeros")
	}
}

func TestParseNvidiaThrottleReasons(t *testing.T) {
	// The first row is a recorded idle reading. The other rows cover slowdown, zero and unavailable masks.
	in := `0, 11.46, 33, 0, 135, 324, 0, 8192, 46, 120.00, 0x0000000000000001
1, 182.50, 61, 97, 1980, 8001, 22000, 24564, 45, 230.00, 0x0000000000000044
2, 11.46, 33, 0, 135, 324, 0, 8192, 46, 120.00, 0x0000000000000000
3, [N/A], 40, 0, 210, 405, 10, 12288, [N/A], [Not Supported], [N/A]
`
	pts := ParseNvidia(in, time.Unix(5, 0))
	for dev, want := range map[string]float64{"gpu0": 1, "gpu1": 68, "gpu2": 0} {
		if got := find(pts, dev, "throttle_reasons"); got == nil || *got != want {
			t.Errorf("%s throttle mask: got %v, want %v", dev, got, want)
		}
	}
	if find(pts, "gpu3", "throttle_reasons") != nil || find(pts, "gpu3", "clock_sm_mhz") == nil {
		t.Fatal("an unavailable mask must leave the other readings intact")
	}
}

func TestParsePowermetricsFan(t *testing.T) {
	for in, want := range map[string]float64{"Fan: 0 rpm": 0, "  Fan: 2987.5 RPM": 2987.5} {
		pts := ParsePowermetrics(in, time.Unix(5, 0))
		if got := find(pts, "system", "fan_rpm"); got == nil || *got != want {
			t.Errorf("%q: got %v, want %v", in, got, want)
		}
	}
	if got := ParsePowermetrics("The maximum Fan Speed is: 5656.64 RPM\nFan: N/A", time.Unix(5, 0)); len(got) != 0 {
		t.Errorf("only a measured fan speed should be reported: %v", got)
	}
}
