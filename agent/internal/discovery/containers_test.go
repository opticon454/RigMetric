package discovery

import (
	"context"
	"os"
	"os/exec"
	"path/filepath"
	"runtime"
	"strconv"
	"strings"
	"testing"
	"time"
)

// buildFakeDocker builds a temporary executable named "docker" that behaves according to the given mode.
// mode "success" prints a single JSON line matching a container and exits.
// mode "hang" sleeps for a long time without producing output.
func buildFakeDocker(t *testing.T, mode string) (string, func()) {
	t.Helper()
	dir := t.TempDir()
	src := filepath.Join(dir, "main.go")
	var srcContent string
	switch mode {
	case "success":
		srcContent = `package main
import (
    "fmt"
    "os"
    "strings"
)
func main() {
    format := os.Args[len(os.Args)-1]
    if strings.Contains(format, "{{json .}}") { os.Exit(2) }
    for _, field := range []string{".Names", ".Image", ".State", ".Status", ".Ports"} {
        if !strings.Contains(format, field) { os.Exit(3) }
    }
    fmt.Println("invalid-json")
    fmt.Println("{\"Names\":\"database\",\"Image\":\"postgres\"}")
    fmt.Println("{\"Names\":\"llama\",\"Image\":\"myimg\",\"State\":\"running\",\"Ports\":\"0.0.0.0:8080->8080/tcp\"}")
}`
	case "hang":
		srcContent = `package main
import (
    "time"
)
func main() {
    // Sleep longer than any test timeout.
    time.Sleep(30 * time.Second)
}`
	case "pipe":
		srcContent = `package main
import ("fmt"; "os"; "os/exec"; "time")
func main() {
    if len(os.Args) > 1 && os.Args[1] == "child" { time.Sleep(30*time.Second); return }
    cmd := exec.Command(os.Args[0], "child")
    cmd.Stdout = os.Stdout
    if err := cmd.Start(); err != nil { panic(err) }
    if err := os.WriteFile(os.Getenv("RIGMETRIC_TEST_DOCKER_PID"), []byte(fmt.Sprint(cmd.Process.Pid)), 0600); err != nil { panic(err) }
}`
	default:
		t.Fatalf("unknown mode %s", mode)
		return "", nil
	}
	if err := os.WriteFile(src, []byte(srcContent), 0o644); err != nil {
		t.Fatalf("write source: %v", err)
	}
	// Build binary
	binName := "docker"
	if runtime.GOOS == "windows" {
		binName += ".exe"
	}
	binPath := filepath.Join(dir, binName)
	cmd := exec.Command("go", "build", "-o", binPath, src)
	cmd.Env = os.Environ()
	if out, err := cmd.CombinedOutput(); err != nil {
		t.Fatalf("build fake docker failed: %v, out=%s", err, string(out))
	}
	// Ensure executable permission on Unix
	if runtime.GOOS != "windows" {
		if err := os.Chmod(binPath, 0o755); err != nil {
			t.Fatalf("chmod: %v", err)
		}
	}
	// Prepend temp dir to PATH
	oldPath := os.Getenv("PATH")
	t.Setenv("PATH", dir+string(os.PathListSeparator)+oldPath)
	pidFile := filepath.Join(dir, "child.pid")
	t.Setenv("RIGMETRIC_TEST_DOCKER_PID", pidFile)
	t.Cleanup(func() {
		if data, err := os.ReadFile(pidFile); err == nil {
			pid, err := strconv.Atoi(strings.TrimSpace(string(data)))
			if err != nil {
				t.Error(err)
				return
			}
			if child, err := os.FindProcess(pid); err == nil {
				_ = child.Kill()
			}
		}
	})
	cleanup := func() {
		os.Setenv("PATH", oldPath)
	}
	return binPath, cleanup
}

func TestContainersSuccess(t *testing.T) {
	_, cleanup := buildFakeDocker(t, "success")
	defer cleanup()
	got := Containers(context.Background())
	if len(got) != 1 {
		t.Fatalf("expected 1 container, got %d", len(got))
	}
	if got[0].Name != "llama" || got[0].Image != "myimg" {
		t.Fatalf("unexpected container data: %+v", got[0])
	}
}

func TestContainersTimeout(t *testing.T) {
	_, cleanup := buildFakeDocker(t, "hang")
	defer cleanup()
	start := time.Now()
	// Use a parent context with a short deadline to trigger timeout quickly.
	ctx, cancel := context.WithTimeout(context.Background(), 200*time.Millisecond)
	defer cancel()
	got := Containers(ctx)
	elapsed := time.Since(start)
	if len(got) != 0 {
		t.Fatalf("expected empty result on timeout, got %d", len(got))
	}
	if elapsed > 2*time.Second {
		t.Fatalf("Containers did not return promptly, took %v", elapsed)
	}
}

func TestContainersDefaultTimeout(t *testing.T) {
	_, cleanup := buildFakeDocker(t, "hang")
	defer cleanup()
	start := time.Now()
	got := Containers(context.Background())
	if got == nil || len(got) != 0 {
		t.Fatalf("expected non-nil empty result: %+v", got)
	}
	if elapsed := time.Since(start); elapsed > 5*time.Second {
		t.Fatalf("discovery took %s", elapsed)
	}
}

func TestContainersInheritedStdout(t *testing.T) {
	_, cleanup := buildFakeDocker(t, "pipe")
	defer cleanup()
	start := time.Now()
	got := Containers(context.Background())
	if got == nil || len(got) != 0 {
		t.Fatalf("expected non-nil empty result: %+v", got)
	}
	if elapsed := time.Since(start); elapsed > time.Second {
		t.Fatalf("inherited pipe delayed discovery: %s", elapsed)
	}
}
