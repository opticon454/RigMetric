// Package uninstall builds and executes an uninstall plan for the agent.
package uninstall

import (
	"bufio"
	"errors"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"runtime"
	"strings"
	"time"

	"rigmetric/agent/internal/config"
)

// Plan lists everything to remove when uninstalling the agent.
type Plan struct {
	Files    []string // config file, env file next to it, executable
	Dirs     []string // spool_dir, cache_dir from config
	Unit     string   // systemd unit name ending .service, empty if none
	UserUnit bool     // true when the unit runs under the user slice
	Marker   string   // <config dir>/uninstalled, written when start-agent.sh exists or config dir is under /boot/config
}

// Paths returns a Plan without performing any removals.
func Paths(cfgPath, exePath, cgroupText string, cfg *config.Config) Plan {
	p := Plan{}

	// Files to remove
	p.Files = append(p.Files, cfgPath)
	envPath := cfgPath + ".env"
	if _, err := os.Stat(envPath); err == nil {
		p.Files = append(p.Files, envPath)
	}
	p.Files = append(p.Files, exePath)

	// Directories to remove
	if cfg.SpoolDir != "" {
		p.Dirs = append(p.Dirs, cfg.SpoolDir)
	}
	if cfg.CacheDir != "" {
		p.Dirs = append(p.Dirs, cfg.CacheDir)
	}

	// Systemd unit from cgroup text
	p.Unit, p.UserUnit = parseUnit(cgroupText)

	// Marker path
	cfgDir := filepath.Dir(cfgPath)
	p.Marker = filepath.Join(cfgDir, "uninstalled")

	return p
}

// parseUnit extracts the systemd unit name and whether it is a user unit
// from cgroup text (lines from /proc/self/cgroup).
func parseUnit(cgroupText string) (unit string, userUnit bool) {
	scanner := bufio.NewScanner(strings.NewReader(cgroupText))
	for scanner.Scan() {
		line := scanner.Text()
		// cgroup lines look like:
		// 0::/system.slice/rigmetric-agent.service
		// 0::/user.slice/user-1000.slice/user@1000.service/system.slice/rigmetric-agent.service
		// Split on colons, take the third field (cgroup path)
		parts := strings.SplitN(line, ":", 3)
		if len(parts) < 3 {
			continue
		}
		path := parts[2]

		// Check if this is a user unit
		if strings.Contains(path, "/user.slice/") && strings.Contains(path, "/user@") {
			userUnit = true
		}

		// Look for .service names, keep the last one (deepest in the path)
		for _, seg := range strings.Split(path, "/") {
			if strings.HasSuffix(seg, ".service") {
				unit = seg
			}
		}
	}
	return
}

// Run executes the uninstall plan on Linux.
func Run(plan Plan) error {
	if runtime.GOOS != "linux" {
		return fmt.Errorf("uninstall is not supported on this system")
	}

	// Remove files
	var errs []error
	for _, f := range plan.Files {
		if err := os.Remove(f); err != nil {
			errs = append(errs, fmt.Errorf("remove %s: %w", f, err))
		}
	}

	// Remove directories
	for _, d := range plan.Dirs {
		if err := os.RemoveAll(d); err != nil {
			errs = append(errs, fmt.Errorf("remove %s: %w", d, err))
		}
	}

	// Write marker
	if len(errs) > 0 {
		return errors.Join(errs...)
	}
	if plan.Marker != "" {
		_ = os.WriteFile(plan.Marker, []byte("uninstalled\n"), 0o600)
	}

	// Schedule unit disable after a short delay
	if plan.Unit != "" {
		go func() {
			time.Sleep(2 * time.Second)
			args := []string{"systemctl"}
			if plan.UserUnit {
				args = append(args, "--user")
			}
			args = append(args, "disable", "--now", plan.Unit)
			cmd := exec.Command(args[0], args[1:]...)
			detach(cmd)
			_ = cmd.Start()
		}()
	}

	return nil
}
