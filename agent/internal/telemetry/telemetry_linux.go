//go:build linux

package telemetry

import (
	"context"
	"math"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"time"
)

func platformSources() []Source { return []Source{&Linux{}} }

// Linux reads RAPL package power, CPU temperature, clocks, fan speeds and free memory.
type Linux struct {
	lastEnergy map[string]float64
	lastTime   time.Time
}

func (*Linux) Name() string { return "linux" }

func readNumber(path string) (float64, bool) {
	b, err := os.ReadFile(path)
	if err != nil {
		return 0, false
	}
	v, err := strconv.ParseFloat(strings.TrimSpace(string(b)), 64)
	return v, err == nil
}

func (l *Linux) Sample(_ context.Context, now time.Time) []Point {
	var pts []Point
	// RAPL: energy counters in microjoules; power is the change over the interval (the counter wraps at max_energy_range_uj).
	if l.lastEnergy == nil {
		l.lastEnergy = map[string]float64{}
	}
	dt := now.Sub(l.lastTime).Seconds()
	paths, _ := filepath.Glob("/sys/class/powercap/intel-rapl:[0-9]/energy_uj")
	for _, p := range paths {
		e, ok := readNumber(p)
		if !ok {
			continue
		}
		if prev, seen := l.lastEnergy[p]; seen && dt > 0 {
			delta := e - prev
			if delta < 0 {
				if max, ok := readNumber(filepath.Join(filepath.Dir(p), "max_energy_range_uj")); ok {
					delta += max
				} else {
					delta = -1
				}
			}
			if delta >= 0 {
				pts = append(pts, point(now, "cpu", "package_power_w", delta/1e6/dt))
			}
		}
		l.lastEnergy[p] = e
	}
	l.lastTime = now
	pts = append(pts, readLinuxSensors("/sys/class", now)...)
	pts = append(pts, readCPUClocks("/sys/devices/system/cpu", now)...)
	if b, err := os.ReadFile("/proc/meminfo"); err == nil {
		for _, line := range strings.Split(string(b), "\n") {
			if rest, ok := strings.CutPrefix(line, "MemAvailable:"); ok {
				if v, err := strconv.ParseFloat(strings.Fields(rest)[0], 64); err == nil {
					pts = append(pts, point(now, "system", "mem_available_mib", v/1024))
				}
			}
		}
	}
	return pts
}

func readCPUClocks(root string, now time.Time) []Point {
	freqs, _ := filepath.Glob(filepath.Join(root, "cpu[0-9]*", "cpufreq", "scaling_cur_freq"))
	var sum, highest float64
	var n int
	for _, freq := range freqs {
		if v, ok := readNumber(freq); ok && v > 0 {
			sum += v
			highest = max(highest, v)
			n++
		}
	}
	if n == 0 {
		return nil
	}
	return []Point{
		point(now, "cpu", "avg_clock_mhz", sum/float64(n)/1000),
		point(now, "cpu", "max_clock_mhz", highest/1000),
	}
}

func readLinuxSensors(root string, now time.Time) []Point {
	var pts []Point
	var cpuFan float64
	var hasCPUFan, hasCPUTemp bool
	names := map[string]bool{}
	dirs, _ := filepath.Glob(filepath.Join(root, "hwmon", "hwmon*"))
	for _, dir := range dirs {
		nameB, _ := os.ReadFile(filepath.Join(dir, "name"))
		chip := strings.TrimSpace(string(nameB))
		if chip == "coretemp" || chip == "k10temp" {
			inputs, _ := filepath.Glob(filepath.Join(dir, "temp*_input"))
			for _, in := range inputs {
				labelB, _ := os.ReadFile(strings.TrimSuffix(in, "_input") + "_label")
				label := strings.TrimSpace(string(labelB))
				if label == "Package id 0" || label == "Tctl" || label == "Tdie" {
					if v, ok := readNumber(in); ok && !math.IsNaN(v) && !math.IsInf(v, 0) {
						hasCPUTemp = true
						pts = append(pts, point(now, "cpu", "package_temp_c", v/1000))
					}
				}
			}
		}
		if chip == "" {
			chip = filepath.Base(dir)
		}
		inputs, _ := filepath.Glob(filepath.Join(dir, "fan[0-9]*_input"))
		for _, in := range inputs {
			sensor := strings.TrimSuffix(in, "_input")
			labelB, _ := os.ReadFile(sensor + "_label")
			label := strings.ToLower(strings.TrimSpace(string(labelB)))
			rpm, ok := readNumber(in)
			if strings.Contains(label, "cpu") {
				if ok && rpm >= 0 {
					cpuFan, hasCPUFan = max(cpuFan, rpm), true
				}
				continue
			}
			fan := filepath.Base(sensor)
			if label != "" {
				fan = strings.Join(strings.Fields(label), "_")
			}
			key := chip + "_" + fan + "_rpm"
			if names[key] {
				key = chip + "_" + fan + "_" + filepath.Base(dir) + "_" + filepath.Base(sensor) + "_rpm"
			}
			names[key] = true
			if ok && (rpm > 0 || rpm == 0 && label != "") {
				pts = append(pts, point(now, "fans", key, rpm))
			}
		}
	}
	if !hasCPUTemp {
		zones, _ := filepath.Glob(filepath.Join(root, "thermal", "thermal_zone*"))
		hottest := math.Inf(-1)
		for _, zone := range zones {
			kind, _ := os.ReadFile(filepath.Join(zone, "type"))
			if strings.TrimSpace(string(kind)) != "acpitz" {
				continue
			}
			if v, ok := readNumber(filepath.Join(zone, "temp")); ok && v > hottest && !math.IsInf(v, 1) {
				hottest = v
			}
		}
		if !math.IsInf(hottest, -1) {
			pts = append(pts, point(now, "cpu", "package_temp_c", hottest/1000))
		}
	}
	if hasCPUFan {
		pts = append(pts, point(now, "cpu", "fan_rpm", cpuFan))
	}
	return pts
}
