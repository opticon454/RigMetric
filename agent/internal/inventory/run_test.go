package inventory

import (
	"context"
	"os"
	"os/exec"
	"testing"
	"time"
)

func TestRunInheritedOutputPipe(t *testing.T) {
	switch os.Getenv("RIGMETRIC_PIPE_TEST") {
	case "child":
		time.Sleep(2 * time.Second)
		os.Exit(0)
	case "parent":
		cmd := exec.Command(os.Args[0], "-test.run=^TestRunInheritedOutputPipe$")
		cmd.Env = append(os.Environ(), "RIGMETRIC_PIPE_TEST=child")
		cmd.Stdout = os.Stdout
		if cmd.Start() != nil {
			os.Exit(2)
		}
		cmd.Process.Release()
		os.Exit(0)
	}
	t.Setenv("GORACE", "atexit_sleep_ms=0")
	t.Setenv("RIGMETRIC_PIPE_TEST", "parent")
	start := time.Now()
	got := run(context.Background(), os.Args[0], "-test.run=^TestRunInheritedOutputPipe$")
	if got != "" || time.Since(start) > time.Second {
		t.Fatalf("inherited output pipe blocked %s: %v", got, time.Since(start))
	}
}
