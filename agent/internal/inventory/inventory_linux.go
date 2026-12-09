//go:build linux

package inventory

import (
	"bufio"
	"context"
	"os"
	"slices"
	"strconv"
	"strings"
)

func readFile(path string) string {
	b, err := os.ReadFile(path)
	if err != nil {
		return ""
	}
	return strings.TrimSpace(string(b))
}

func collectPlatform(ctx context.Context) map[string]interface{} {
	out := map[string]interface{}{}
	cpu := map[string]interface{}{}
	if lscpu := run(ctx, "lscpu"); lscpu != "" {
		var models []string
		for _, line := range strings.Split(lscpu, "\n") {
			k, v, ok := strings.Cut(line, ":")
			if !ok {
				continue
			}
			switch strings.TrimSpace(k) {
			case "Model name": // big.LITTLE parts list one line per core type, so keep every distinct one
				if m := strings.TrimSpace(v); !slices.Contains(models, m) {
					models = append(models, m)
				}
			case "CPU(s)":
				if n, err := strconv.Atoi(strings.TrimSpace(v)); err == nil {
					cpu["threads"] = n
				}
			case "Architecture":
				cpu["architecture"] = strings.TrimSpace(v)
			}
		}
		if len(models) > 0 {
			cpu["model"] = strings.Join(models, " + ")
		}
	}
	if len(cpu) > 0 {
		out["cpu"] = cpu
	}
	if f, err := os.Open("/proc/meminfo"); err == nil {
		defer f.Close()
		sc := bufio.NewScanner(f)
		for sc.Scan() {
			if rest, ok := strings.CutPrefix(sc.Text(), "MemTotal:"); ok {
				if n, err := strconv.ParseInt(strings.Fields(rest)[0], 10, 64); err == nil {
					out["memory_total_kib"] = n
				}
				break
			}
		}
	}
	board := map[string]string{}
	for key, file := range map[string]string{"board_vendor": "board_vendor", "board_name": "board_name", "system_vendor": "sys_vendor", "product_name": "product_name", "bios_version": "bios_version"} {
		if v := readFile("/sys/class/dmi/id/" + file); v != "" {
			board[key] = v
		}
	}
	if len(board) > 0 {
		out["board"] = board
	}
	if k := run(ctx, "uname", "-r"); k != "" {
		out["kernel"] = k
	}
	if rel := readFile("/etc/os-release"); rel != "" {
		for _, line := range strings.Split(rel, "\n") {
			if v, ok := strings.CutPrefix(line, "PRETTY_NAME="); ok {
				out["os_release"] = strings.Trim(v, `"`)
			}
		}
	}
	// Memory modules need root; without it this is simply left out.
	if dmi := run(ctx, "dmidecode", "--type", "memory"); dmi != "" {
		if d := parseDIMMs(dmi); len(d) > 0 {
			out["dimms"] = d // left out, not null, when nothing could be read
		}
	}
	// shortcut: WSL uses the default Windows mount; discover the executable if other mount layouts need support.
	if kernel, _ := out["kernel"].(string); out["dimms"] == nil && strings.Contains(strings.ToLower(kernel), "microsoft") {
		if modules := GetWindowsDIMMs(ctx, "/mnt/c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe"); len(modules) > 0 {
			out["dimms"] = modules
		}
	}
	return out
}

// parseDIMMs keeps the populated slots with make, part number, size and configured speed.
func parseDIMMs(text string) []map[string]string {
	var dimms []map[string]string
	var cur map[string]string
	flush := func() {
		if cur != nil && cur["size"] != "" && !strings.Contains(cur["size"], "No Module") {
			dimms = append(dimms, cur)
		}
		cur = nil
	}
	for _, line := range strings.Split(text, "\n") {
		line = strings.TrimSpace(line)
		if line == "Memory Device" {
			flush()
			cur = map[string]string{}
			continue
		}
		if cur == nil {
			continue
		}
		k, v, ok := strings.Cut(line, ": ")
		if !ok {
			continue
		}
		switch k {
		case "Size":
			cur["size"] = v
		case "Manufacturer":
			cur["manufacturer"] = v
		case "Part Number":
			cur["part_number"] = strings.TrimSpace(v)
		case "Configured Memory Speed", "Configured Clock Speed":
			cur["configured_speed"] = v
		case "Speed":
			cur["rated_speed"] = v
		case "Locator":
			cur["slot"] = v
		}
	}
	flush()
	return dimms
}
