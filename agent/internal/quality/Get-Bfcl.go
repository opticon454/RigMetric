package quality

import (
	"context"
	_ "embed"
	"encoding/json"
	"fmt"
)

const bfclRevision = "6ea57973c7a6097fd7c5915698c54c17c5b1b6c8"
const bfclData = "https://raw.githubusercontent.com/ShishirPatil/gorilla/" + bfclRevision + "/berkeley-function-call-leaderboard/bfcl_eval/data/"

//go:embed grader/Invoke-BfclScorer.py
var bfclScorer string

func init() {
	register(Set{Name: "bfcl", Title: "BFCL non-live", Code: true, Tools: true, MaxTokens: 4096, ThinkingTokens: 16384,
		Public: &PublicSet{"BFCL v4 non-live", bfclRevision, 1390, loadBFCL},
		Score:  scorePublic("bfcl")})
}

func loadBFCL(ctx context.Context, d Datasets, g Grader) ([]Question, error) {
	scorer, ok := g.(publicGrader)
	if !ok {
		return nil, fmt.Errorf("BFCL tool preparation needs the Docker sandbox")
	}
	var allRows []bfclRow
	var tasks []map[string]interface{}
	for _, cat := range []struct {
		name string
		size int
	}{{"simple_python", 400}, {"simple_java", 100}, {"simple_javascript", 50}, {"multiple", 200}, {"parallel", 200}, {"parallel_multiple", 200}, {"irrelevance", 240}} {
		file := "BFCL_v4_" + cat.name + ".json"
		rows, err := bfclRows(ctx, d, file, cat.size)
		if err != nil {
			return nil, err
		}
		answers := map[string]json.RawMessage{}
		if cat.name != "irrelevance" {
			key, err := bfclRows(ctx, d, "possible_answer/"+file, cat.size)
			if err != nil {
				return nil, err
			}
			for _, row := range key {
				answers[row.ID] = row.Answer
			}
		}
		for _, row := range rows {
			if cat.name != "irrelevance" && len(answers[row.ID]) == 0 {
				return nil, fmt.Errorf("missing BFCL answer for %s", row.ID)
			}
			row.Category = cat.name
			allRows = append(allRows, row)
			tasks = append(tasks, map[string]interface{}{
				"category": cat.name, "function": row.Function, "ground_truth": answers[row.ID],
			})
		}
	}
	payload, err := json.Marshal(map[string]interface{}{"rows": allRows})
	if err != nil {
		return nil, err
	}
	var qs []Question
	if err := scorer.RunOfficial(ctx, bfclScorer, payload, &qs); err != nil {
		return nil, err
	}
	if err := checkCount("BFCL prepared prompts", len(qs), len(tasks)); err != nil {
		return nil, err
	}
	for i := range qs {
		qs[i].Meta = map[string]interface{}{"task": tasks[i]}
	}
	return qs, nil
}

type bfclRow struct {
	Category string          `json:"category,omitempty"`
	ID       string          `json:"id"`
	Question json.RawMessage `json:"question,omitempty"`
	Function json.RawMessage `json:"function,omitempty"`
	Answer   json.RawMessage `json:"ground_truth,omitempty"`
}

func bfclRows(ctx context.Context, d Datasets, file string, size int) ([]bfclRow, error) {
	path, err := d.Download(ctx, bfclData+file, false)
	if err != nil {
		return nil, err
	}
	seen := make(map[string]bool)
	var rows []bfclRow
	err = loadJSONLines(path, false, func(line []byte) error {
		var row bfclRow
		if err := json.Unmarshal(line, &row); err != nil || row.ID == "" || seen[row.ID] {
			return fmt.Errorf("unreadable or duplicate BFCL record at %s row %d", file, len(rows)+1)
		}
		seen[row.ID] = true
		rows = append(rows, row)
		return nil
	})
	if err != nil {
		return nil, err
	}
	return rows, checkCount(file, len(rows), size)
}

func (r Result) bfclAccuracy(names ...string) (float64, bool) {
	var sum float64
	for _, name := range names {
		m := r.Metrics[name]
		if m[1] == 0 {
			return 0, false
		}
		sum += 100 * float64(m[0]) / float64(m[1])
	}
	return sum / float64(len(names)), true
}

func (r Result) BFCLAccuracy() (simple, overall *float64) {
	s, ok := r.bfclAccuracy("simple_python", "simple_java", "simple_javascript")
	if !ok {
		return nil, nil
	}
	a, ok := r.bfclAccuracy("multiple", "parallel", "parallel_multiple")
	if !ok {
		return &s, nil
	}
	total := (s + 3*a) / 4
	return &s, &total
}
