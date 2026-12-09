//go:build !windows

package uninstall

import (
	"os/exec"
	"syscall"
)

// detach starts the command in its own session so it survives the agent exiting.
func detach(cmd *exec.Cmd) {
	cmd.SysProcAttr = &syscall.SysProcAttr{Setsid: true}
}
