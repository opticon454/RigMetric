//go:build windows

package uninstall

import "os/exec"

// detach does nothing on Windows: uninstall is not supported there and the code path that uses it is never reached.
func detach(cmd *exec.Cmd) {}
