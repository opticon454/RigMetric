//go:build linux

package telemetry

import (
	"os"
	"path/filepath"
	"testing"
	"time"
)

func writeSensors(t *testing.T, root string, sensors map[string]string) {
	t.Helper()
	for name, value := range sensors {
		path := filepath.Join(root, name)
		if err := os.MkdirAll(filepath.Dir(path), 0700); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(path, []byte(value+"\n"), 0600); err != nil {
			t.Fatal(err)
		}
	}
}

func TestReadLinuxSensors(t *testing.T) {
	now := time.Unix(5, 0)
	root := t.TempDir()
	writeSensors(t, filepath.Join(root, "hwmon"), map[string]string{
		"hwmon0/name": "nct6798", "hwmon0/fan1_input": "1450", "hwmon0/fan1_label": "CPU Fan",
		"hwmon0/fan2_input": "950", "hwmon0/fan2_label": "Front Intake",
		"hwmon0/fan3_input": "0", "hwmon0/fan4_input": "1100",
		"hwmon0/fan5_input": "0", "hwmon0/fan5_label": "Rear",
		"hwmon0/fan6_input": "unavailable", "hwmon0/fan6_label": "Top",
		"hwmon1/name": "coretemp", "hwmon1/temp1_input": "42000", "hwmon1/temp1_label": "Package id 0",
		"hwmon2/name": "board", "hwmon2/fan1_input": "1250",
	})
	pts := readLinuxSensors(root, now)
	want := map[string]float64{
		"cpu.fan_rpm": 1450, "cpu.package_temp_c": 42, "fans.nct6798_front_intake_rpm": 950,
		"fans.nct6798_fan4_rpm": 1100, "fans.nct6798_rear_rpm": 0, "fans.board_fan1_rpm": 1250,
	}
	if len(pts) != len(want) {
		t.Fatalf("got %d readings, want %d: %v", len(pts), len(want), pts)
	}
	for _, p := range pts {
		if v, ok := want[p.Device+"."+p.Metric]; !ok || *p.Value != v {
			t.Errorf("unexpected %s.%s reading: %v", p.Device, p.Metric, *p.Value)
		}
	}
}

func TestReadLinuxSensorsACPITemperature(t *testing.T) {
	root := t.TempDir()
	now := time.Unix(5, 0)
	if pts := readLinuxSensors(root, now); len(pts) != 0 {
		t.Fatalf("unexpected readings without sensors: %v", pts)
	}
	writeSensors(t, root, map[string]string{
		"thermal/thermal_zone0/type": "acpitz", "thermal/thermal_zone0/temp": "66500",
		"thermal/thermal_zone1/type": "acpitz", "thermal/thermal_zone1/temp": "58000",
		"thermal/thermal_zone2/type": "acpitz", "thermal/thermal_zone2/temp": "unavailable",
		"thermal/thermal_zone3/type": "acpitz",
		"thermal/thermal_zone4/type": "acpitz", "thermal/thermal_zone4/temp": "+Inf",
		"thermal/thermal_zone5/type": "nvme", "thermal/thermal_zone5/temp": "79000",
		"hwmon/hwmon0/name": "coretemp", "hwmon/hwmon0/temp1_label": "Package id 0",
		"hwmon/hwmon0/temp1_input": "unavailable",
	})
	checkTemp := func(want float64) {
		t.Helper()
		pts := readLinuxSensors(root, now)
		if len(pts) != 1 || pts[0].Device != "cpu" || pts[0].Metric != "package_temp_c" ||
			*pts[0].Value != want {
			t.Fatalf("want one CPU package temperature of %v °C, got %v", want, pts)
		}
	}
	checkTemp(66.5)
	writeSensors(t, root, map[string]string{"hwmon/hwmon0/temp1_input": "42000"})
	checkTemp(42)
}

func TestReadCPUClocks(t *testing.T) {
	root := t.TempDir()
	now := time.Unix(5, 0)
	if pts := readCPUClocks(root, now); len(pts) != 0 {
		t.Fatalf("unavailable clocks must be omitted: %v", pts)
	}
	writeSensors(t, root, map[string]string{
		"cpu0/cpufreq/scaling_cur_freq": "800000", "cpu1/cpufreq/scaling_cur_freq": "4000000",
		"cpu2/cpufreq/scaling_cur_freq": "unavailable",
	})
	pts := readCPUClocks(root, now)
	for metric, want := range map[string]float64{"avg_clock_mhz": 2400, "max_clock_mhz": 4000} {
		if got := find(pts, "cpu", metric); got == nil || *got != want {
			t.Errorf("%s: got %v, want %v", metric, got, want)
		}
	}
}
