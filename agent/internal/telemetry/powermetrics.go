package telemetry

import (
	"regexp"
	"strconv"
	"time"
)

var (
	pmIntelPower = regexp.MustCompile(`Intel energy model derived package power \(CPUs\+GT\+SA\): ([0-9.]+)W`)
	pmFrequency  = regexp.MustCompile(`System Average frequency as fraction of nominal: [0-9.]+% \(([0-9.]+) Mhz\)`)
	pmDieTemp    = regexp.MustCompile(`CPU die temperature: ([0-9.]+) C`)
	pmFan        = regexp.MustCompile(`(?mi)^[ \t]*Fan:[ \t]+([0-9]+(?:\.[0-9]+)?)[ \t]+rpm\b`)
	pmCPUPowerMW = regexp.MustCompile(`(?m)^CPU Power: ([0-9.]+) mW`)
	pmGPUPowerMW = regexp.MustCompile(`(?m)^GPU Power: ([0-9.]+) mW`)
)

func first(re *regexp.Regexp, text string) (float64, bool) {
	m := re.FindStringSubmatch(text)
	if m == nil {
		return 0, false
	}
	v, err := strconv.ParseFloat(m[1], 64)
	return v, err == nil
}

// ParsePowermetrics reads the text of `powermetrics --samplers cpu_power,smc`. Only values that are present are returned.
// Intel Macs report derived package power in watts, the CPU die temperature and fan speed; Apple Silicon reports CPU and GPU power in
// milliwatts (that format is handled but has not been run on an Apple Silicon Mac by this project).
func ParsePowermetrics(text string, now time.Time) []Point {
	var pts []Point
	if v, ok := first(pmIntelPower, text); ok {
		pts = append(pts, point(now, "cpu", "package_power_w", v))
	}
	if v, ok := first(pmCPUPowerMW, text); ok {
		pts = append(pts, point(now, "cpu", "package_power_w", v/1000))
	}
	if v, ok := first(pmGPUPowerMW, text); ok {
		pts = append(pts, point(now, "gpu0", "power_w", v/1000))
	}
	if v, ok := first(pmFrequency, text); ok {
		pts = append(pts, point(now, "cpu", "avg_clock_mhz", v))
	}
	if v, ok := first(pmDieTemp, text); ok {
		pts = append(pts, point(now, "cpu", "package_temp_c", v))
	}
	if v, ok := first(pmFan, text); ok {
		pts = append(pts, point(now, "system", "fan_rpm", v))
	}
	return pts
}
