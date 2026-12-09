package quality

import (
	"context"
	_ "embed"
	"encoding/json"
	"fmt"
)

//go:embed grader/Invoke-PublicScorer.py
var publicScorer string

// Measure counts the checks passed and attempted for one metric.
type Measure [2]int

type Score struct {
	Correct  bool               `json:"correct"`
	Readable bool               `json:"readable"`
	Metrics  map[string]Measure `json:"metrics"`
}

type publicGrader interface {
	RunOfficial(context.Context, string, []byte, interface{}) error
}

func scorePublic(name string) func(context.Context, Grader, Question, Reply) (Score, error) {
	return func(ctx context.Context, g Grader, q Question, reply Reply) (Score, error) {
		scorer, ok := g.(publicGrader)
		if !ok {
			return Score{}, fmt.Errorf("the official scorer needs the Docker sandbox")
		}
		payload, err := json.Marshal(map[string]interface{}{"name": name, "task": q.Meta["task"], "response": reply.Text, "calls": reply.ToolCalls})
		if err != nil {
			return Score{}, err
		}
		var score Score
		program := publicScorer
		if name == "bfcl" {
			program = bfclScorer
		}
		err = scorer.RunOfficial(ctx, program, payload, &score)
		return score, err
	}
}
