//go:build !windows

package runner

import (
	"os/exec"
	"syscall"
	"time"
)

// killTree makes cmd run in its own process group and, when its context ends, kills the whole group. A coding CLI starts child processes
// (shells, test runs); killing only the CLI would leave them running and holding its output open.
func killTree(cmd *exec.Cmd) {
	cmd.SysProcAttr = &syscall.SysProcAttr{Setpgid: true}
	cmd.Cancel = func() error { return syscall.Kill(-cmd.Process.Pid, syscall.SIGKILL) }
	cmd.WaitDelay = 5 * time.Second
}
