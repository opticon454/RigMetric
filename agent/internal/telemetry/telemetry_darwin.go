//go:build darwin

package telemetry

import (
	"context"
	"os"
	"os/exec"
	"time"
)

func platformSources() []Source { return []Source{&Darwin{}} }

// Darwin reads power, temperature, fan and clock through powermetrics, which macOS only lets root run. It is used when the agent runs as
// root or `sudo -n` works without a password; otherwise it quietly offers nothing and the agent reports only what needs no privilege.
type Darwin struct {
	checked, usable, asRoot bool
}

func (*Darwin) Name() string { return "powermetrics" }

func (d *Darwin) Sample(ctx context.Context, now time.Time) []Point {
	if !d.checked {
		d.checked = true
		d.asRoot = os.Geteuid() == 0
		d.usable = d.asRoot || exec.Command("sudo", "-n", "true").Run() == nil
	}
	if !d.usable {
		return nil
	}
	ctx, cancel := context.WithTimeout(ctx, 10*time.Second)
	defer cancel()
	args := []string{"powermetrics", "--samplers", "cpu_power,smc", "-n", "1", "-i", "500"}
	var cmd *exec.Cmd
	if d.asRoot {
		cmd = exec.CommandContext(ctx, args[0], args[1:]...)
	} else {
		cmd = exec.CommandContext(ctx, "sudo", append([]string{"-n"}, args...)...)
	}
	out, err := cmd.Output()
	if err != nil {
		return nil
	}
	return ParsePowermetrics(string(out), now)
}
