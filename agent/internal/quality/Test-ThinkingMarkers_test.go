package quality

import (
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"

	"rigmetric/agent/internal/engine"
)

func TestThinkingMarkerReplies(t *testing.T) {
	cases := []struct {
		content  string
		reasoned bool
	}{
		{"</think>7086106", false},
		{"Some work before the close.</think>7086106", true},
		{"<|START_THINKING|>Some work<|END_THINKING|><|START_TEXT|>7086106<|END_TEXT|>", true},
		{"<|channel|>analysis<|message|>Work<|end|><|start|>assistant<|channel|>final<|message|>7086106", true},
	}
	for _, tc := range cases {
		t.Run(tc.content, func(t *testing.T) {
			srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
				_ = json.NewEncoder(w).Encode(map[string]interface{}{"choices": []interface{}{map[string]interface{}{
					"message": map[string]string{"content": tc.content}, "finish_reason": "stop",
				}}})
			}))
			defer srv.Close()
			q := Question{Reference: "7086106", Meta: map[string]interface{}{"number": true}}
			result := Run(context.Background(), sets["needle"], []Question{q}, false,
				&engine.Client{BaseURL: srv.URL, Model: "fixture"}, nil, nil, 1)
			if result.Correct != 1 || result.Unreadable != 0 || !result.ThinkingMarkers || (result.Reasoning == 1) != tc.reasoned {
				t.Fatalf("unexpected result: %+v", result)
			}
			status, _ := Verdict(result)
			if (status == StatusUnsupported) != tc.reasoned {
				t.Fatalf("unexpected verdict %s", status)
			}
		})
	}
}

func TestArchiveSkipsClippedMarkerReplies(t *testing.T) {
	actual, cutoff := "</think>7086106", "</think>"+strings.Repeat("a", 1492)
	isTrue, isFalse, finish := true, false, "stop"
	archive := make([]ArchivedSample, 2)
	for i, text := range []string{actual, cutoff} {
		archive[i].Seq, archive[i].OK = i, true
		archive[i].Extra.Response, archive[i].Extra.Finish = &text, &finish
		archive[i].Extra.Correct, archive[i].Extra.Unreadable, archive[i].Extra.Reasoning = &isFalse, &isTrue, &isFalse
	}
	q := Question{Reference: "7086106", Meta: map[string]interface{}{"number": true}}
	report := Get_ArchivedMarks(context.Background(), sets["needle"], []Question{q, q}, archive, "previous", nil)
	if report.Outcome != "rescored" || report.Method != ThinkingMarkerMethod("previous", 1) ||
		len(report.Skipped) != 1 || report.Skipped[0] != 1 || len(report.Changes) != 1 || !report.Changes[0].Correct {
		t.Fatalf("unexpected replay: %+v", report)
	}
	if report.Method == ThinkingMarkerMethod("previous") || report.Method == "previous" || report.Method == ThinkingMarkerMethod("previous", 0) {
		t.Fatal("a partial replay needs its own method")
	}
}
