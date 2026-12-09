package quality

import (
	"bytes"
	"context"
	_ "embed"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"os/exec"
	"strings"
	"sync/atomic"
	"time"
)

//go:embed grader/Dockerfile
var graderDockerfile string

// GraderImage is the sandbox image's name. Its tag changes whenever the Dockerfile changes.
const GraderImage = "rigmetric-grader:2"

// Grader runs a Python program and reports whether it exited cleanly (every assertion passed).
type Grader interface {
	Run(ctx context.Context, program string) (bool, error)
}

// DockerGrader runs untrusted, model-written code in a throwaway container: no network, read-only filesystem, no capabilities, limited
// memory, processes and CPU, killed after Timeout. The container is removed even when the run times out.
type DockerGrader struct {
	Image   string
	Timeout time.Duration
	n       atomic.Int64
}

// EnsureImage builds the sandbox image when it is missing (needs network once, for pip).
func (g *DockerGrader) EnsureImage(ctx context.Context) error {
	if g.Image == "" {
		g.Image = GraderImage
	}
	if exec.CommandContext(ctx, "docker", "image", "inspect", g.Image).Run() == nil {
		return nil
	}
	cmd := exec.CommandContext(ctx, "docker", "build", "-t", g.Image, "-")
	cmd.Stdin = strings.NewReader(graderDockerfile)
	var out bytes.Buffer
	cmd.Stdout, cmd.Stderr = &out, &out
	if err := cmd.Run(); err != nil {
		return fmt.Errorf("building the grader image: %w: %s", err, tail(out.String(), 600))
	}
	return nil
}

func tail(s string, n int) string {
	if len(s) > n {
		return s[len(s)-n:]
	}
	return s
}

// Run grades one program. A wrong answer is (false, nil); a problem with the sandbox itself is an error, so it is never counted as a wrong answer.
func (g *DockerGrader) Run(ctx context.Context, program string) (bool, error) {
	out, err := g.run(ctx, strings.NewReader(program), "-")
	if err == nil {
		return true, nil
	}
	if err == errGradeTimeout {
		return false, nil
	}
	if ee, ok := err.(*exec.ExitError); ok {
		if ee.ExitCode() == 125 || ee.ExitCode() == 126 || ee.ExitCode() == 127 {
			return false, fmt.Errorf("the sandbox did not start: %s", tail(out, 300))
		}
		return false, nil
	}
	return false, err
}

// RunOfficial grades data with trusted adapter code and reads its structured result.
func (g *DockerGrader) RunOfficial(ctx context.Context, program string, payload []byte, result interface{}) error {
	out, err := g.run(ctx, bytes.NewReader(payload), "-c", program)
	if err != nil {
		return fmt.Errorf("official sandbox scorer failed: %w", err)
	}
	if err := json.Unmarshal([]byte(out), result); err != nil {
		return fmt.Errorf("the official sandbox scorer returned an invalid result")
	}
	return nil
}

var errGradeTimeout = errors.New("the sandbox timed out")

func (g *DockerGrader) run(ctx context.Context, input io.Reader, pythonArgs ...string) (string, error) {
	timeout := g.Timeout
	if timeout == 0 {
		timeout = 60 * time.Second
	}
	name := fmt.Sprintf("rigmetric-grade-%d-%d", time.Now().UnixNano(), g.n.Add(1))
	// Let Docker finish creating the container before the grading deadline starts.
	cctx, cancel := context.WithTimeout(ctx, timeout+time.Minute)
	defer cancel()
	args := []string{"run", "--rm", "-i", "--name", name, "--network", "none", "--memory", "512m", "--pids-limit", "64", "--cpus", "1",
		"--read-only", "--tmpfs", "/tmp:rw,size=64m", "--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--user", "65534",
		"-e", "OPENBLAS_NUM_THREADS=1", g.Image, "timeout", "--kill-after=2s", fmt.Sprintf("%.3fs", timeout.Seconds()), "python"}
	cmd := exec.CommandContext(cctx, "docker", append(args, pythonArgs...)...)
	cmd.Stdin = input
	var out, stderr bytes.Buffer
	cmd.Stdout, cmd.Stderr = &out, &stderr
	err := cmd.Run()
	if cctx.Err() != nil || (cmd.ProcessState != nil && (cmd.ProcessState.ExitCode() < 0 || cmd.ProcessState.ExitCode() >= 125)) {
		// A stopped Docker client may leave the container running on the daemon.
		cleanup, cancel := context.WithTimeout(context.Background(), 30*time.Second)
		defer cancel()
		_ = exec.CommandContext(cleanup, "docker", "rm", "-f", name).Run()
	}
	if ctx.Err() != nil {
		return "", ctx.Err()
	}
	if cctx.Err() != nil || (cmd.ProcessState != nil && cmd.ProcessState.ExitCode() == 124) {
		return "", errGradeTimeout
	}
	if err != nil {
		return stderr.String(), err
	}
	return out.String(), nil
}

// RunTests runs `python -m unittest discover -s tests` in a copy of dir mounted read-only, in the same sandbox as code answers: no network,
// read-only root, no capabilities, limited memory, processes and CPU. It returns whether the tests passed and the tail of their output.
// An agent-edited repository is untrusted code, so it is never run on the host.
func (g *DockerGrader) RunTests(ctx context.Context, dir string) (bool, string, error) {
	timeout := g.Timeout
	if timeout == 0 {
		timeout = 120 * time.Second
	}
	name := fmt.Sprintf("rigmetric-grade-%d-%d", time.Now().UnixNano(), g.n.Add(1))
	cctx, cancel := context.WithTimeout(ctx, timeout)
	defer cancel()
	cmd := exec.CommandContext(cctx, "docker", "run", "--rm", "--name", name, "--network", "none", "--memory", "512m", "--pids-limit", "64", "--cpus", "1",
		"--read-only", "--tmpfs", "/tmp:rw,size=64m", "--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--user", "65534",
		"-v", dir+":/work:ro", "-w", "/work", "-e", "PYTHONDONTWRITEBYTECODE=1", g.Image, "python", "-m", "unittest", "discover", "-s", "tests")
	var out bytes.Buffer
	cmd.Stdout, cmd.Stderr = &out, &out
	err := cmd.Run()
	defer func() { _ = exec.Command("docker", "rm", "-f", name).Run() }()
	if cctx.Err() != nil {
		if ctx.Err() != nil {
			return false, "", ctx.Err()
		}
		return false, "the tests did not finish in time", nil
	}
	if err == nil {
		return true, tail(out.String(), 600), nil
	}
	if ee, ok := err.(*exec.ExitError); ok {
		if code := ee.ExitCode(); code == 125 || code == 126 || code == 127 {
			return false, "", fmt.Errorf("the sandbox did not start: %s", tail(out.String(), 300))
		}
		return false, tail(out.String(), 600), nil
	}
	return false, "", err
}
