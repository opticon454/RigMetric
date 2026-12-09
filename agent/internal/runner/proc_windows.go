//go:build windows

package runner

import (
	"os/exec"
	"time"
)

// On Windows only the CLI process itself is stopped; WaitDelay stops a surviving child from holding the output open forever.
func killTree(cmd *exec.Cmd) { cmd.WaitDelay = 5 * time.Second }
