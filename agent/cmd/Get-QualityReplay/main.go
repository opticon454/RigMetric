// Get-QualityReplay checks archived replies using the agent's graders, without contacting a model.
package main

import (
	"context"
	"encoding/json"
	"flag"
	"fmt"
	"io"
	"net/http"
	"os"
	"os/exec"
	"strings"

	"rigmetric/agent/internal/quality"
)

type request struct {
	Set     string                   `json:"set"`
	Sample  string                   `json:"sample"`
	Hash    string                   `json:"questions_sha256"`
	Method  string                   `json:"method"`
	Size    int                      `json:"size"`
	Archive []quality.ArchivedSample `json:"archive"`
}

type cacheOnly struct{}

func (cacheOnly) RoundTrip(req *http.Request) (*http.Response, error) {
	return &http.Response{StatusCode: http.StatusNotFound, Body: io.NopCloser(strings.NewReader(""))}, nil
}

type officialPython struct {
	quality.Grader
	command    *exec.Cmd
	input      *json.Encoder
	output     *json.Decoder
	closeInput io.Closer
	path       string
}

func (g *officialPython) RunOfficial(ctx context.Context, program string, payload []byte, result interface{}) error {
	if g.path == "" {
		return fmt.Errorf("no trusted IFEval Python environment was supplied")
	}
	if g.command == nil {
		// Only the trusted IFEval adapter runs here. The archive is input data.
		g.command = exec.CommandContext(ctx, g.path, "-u", "-c", "__name__ = 'archive_replay'\n"+program+"\nfor line in sys.stdin: print(json.dumps(score_payload(json.loads(line))))")
		stdin, err := g.command.StdinPipe()
		if err != nil {
			return err
		}
		stdout, err := g.command.StdoutPipe()
		if err != nil {
			_ = stdin.Close()
			return err
		}
		g.input, g.output, g.closeInput = json.NewEncoder(stdin), json.NewDecoder(stdout), stdin
		if err = g.command.Start(); err != nil {
			_ = stdin.Close()
			g.command, g.closeInput = nil, nil
			return err
		}
	}
	if err := g.input.Encode(json.RawMessage(payload)); err != nil {
		return err
	}
	return g.output.Decode(result)
}

func main() {
	cache := flag.String("dataset-cache", "", "existing cache for pinned public questions")
	python := flag.String("ifeval-python", "", "trusted Python with the official IFEval scorer and dependencies")
	flag.Parse()
	ctx := context.Background()
	datasets := quality.Datasets{CacheDir: *cache, HTTP: &http.Client{Transport: cacheOnly{}}}
	grader := &officialPython{path: *python}
	defer func() {
		if grader.closeInput != nil {
			_ = grader.closeInput.Close()
			_ = grader.command.Wait()
		}
	}()
	type questions struct {
		set  quality.Set
		rows []quality.Question
		err  error
	}
	known := make(map[string]questions)
	in, out := json.NewDecoder(os.Stdin), json.NewEncoder(os.Stdout)
	for {
		var req request
		if err := in.Decode(&req); err == io.EOF {
			return
		} else if err != nil {
			fmt.Fprintln(os.Stderr, "Could not read archived marking data")
			os.Exit(1)
		}
		key := fmt.Sprintf("%s/%s/%d/%s", req.Set, req.Sample, req.Size, req.Hash)
		q, ok := known[key]
		if !ok {
			q.set, q.rows, q.err = quality.Get_ArchivedQuestions(ctx, req.Set, req.Sample, req.Hash, req.Size, datasets, grader)
			known[key] = q
		}
		report := quality.ArchivedReplay{Outcome: "questions_unavailable_or_mismatched"}
		if q.err == nil {
			report = quality.Get_ArchivedMarks(ctx, q.set, q.rows, req.Archive, req.Method, grader)
		}
		if err := out.Encode(report); err != nil {
			fmt.Fprintln(os.Stderr, "Could not write the replay report")
			os.Exit(1)
		}
	}
}
