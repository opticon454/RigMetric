//go:build !linux

package inventory

import (
	"context"
	"runtime"
	"strconv"
	"strings"
)

// collectPlatform is best effort on macOS and Windows; these paths are built and vet-checked in CI but not yet run on real hardware.
func collectPlatform(ctx context.Context) map[string]interface{} {
	out := map[string]interface{}{}
	cpu := map[string]interface{}{}
	switch runtime.GOOS {
	case "darwin":
		if m := run(ctx, "sysctl", "-n", "machdep.cpu.brand_string"); m != "" {
			cpu["model"] = m
		}
		if n, err := strconv.ParseInt(run(ctx, "sysctl", "-n", "hw.memsize"), 10, 64); err == nil {
			out["memory_total_kib"] = n / 1024
		}
		if n, err := strconv.Atoi(run(ctx, "sysctl", "-n", "hw.logicalcpu")); err == nil {
			cpu["threads"] = n
		}
		if runtime.GOARCH == "arm64" {
			out["unified_memory"] = true // Apple Silicon shares one pool of memory; an Intel Mac does not
		}
		if v := run(ctx, "sw_vers", "-productVersion"); v != "" {
			out["os_release"] = "macOS " + v
		}
		if v := run(ctx, "sysctl", "-n", "hw.model"); v != "" {
			out["board"] = map[string]string{"product_name": v}
		}
	case "windows":
		ps := func(q string) string { return run(ctx, "powershell", "-NoProfile", "-Command", q) }
		if modules := GetWindowsDIMMs(ctx, "powershell"); len(modules) > 0 {
			out["dimms"] = modules
		}
		if m := ps("(Get-CimInstance Win32_Processor | Select-Object -First 1).Name"); m != "" {
			cpu["model"] = strings.TrimSpace(m)
		}
		if n, err := strconv.ParseInt(strings.TrimSpace(ps("(Get-CimInstance Win32_ComputerSystem).TotalPhysicalMemory")), 10, 64); err == nil {
			out["memory_total_kib"] = n / 1024
		}
		if n, err := strconv.Atoi(strings.TrimSpace(ps("(Get-CimInstance Win32_Processor | Measure-Object -Property NumberOfLogicalProcessors -Sum).Sum"))); err == nil {
			cpu["threads"] = n
		}
		if v := strings.TrimSpace(ps("$o = Get-CimInstance Win32_OperatingSystem; $o.Caption + ' ' + $o.Version")); v != "" {
			out["os_release"] = v
		}
		board := map[string]string{}
		if v := strings.TrimSpace(ps("(Get-CimInstance Win32_BaseBoard).Manufacturer")); v != "" {
			board["board_vendor"] = v
		}
		if v := strings.TrimSpace(ps("(Get-CimInstance Win32_BaseBoard).Product")); v != "" {
			board["board_name"] = v
		}
		if len(board) > 0 {
			out["board"] = board
		}
	}
	if len(cpu) > 0 {
		out["cpu"] = cpu
	}
	return out
}
