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

func TestReasonedIgnoresEmptyThinkBlocks(t *testing.T) {
	cases := []struct {
		content, reasoning string
		want               bool
	}{
		{"<think>\n\n</think>\n\nB", "", false}, // some templates emit an empty block with thinking off
		{"B", "", false},
		{"<think>The capital is Paris, so</think>B", "", true},
		{"<think>still going", "", true}, // cut off inside the block
		{"B", "Let me work through this.", true},
		{"<|channel|>analysis<|message|>hmm", "", true},
	}
	for _, c := range cases {
		if got := Reasoned(c.content, c.reasoning); got != c.want {
			t.Errorf("Reasoned(%q, %q) = %v, want %v", c.content, c.reasoning, got, c.want)
		}
	}
}

func TestVerdictThresholds(t *testing.T) {
	cases := []struct {
		name   string
		r      Result
		status string
		reason string
	}{
		{"clean", Result{Total: 100, Correct: 60}, StatusComplete, ""},
		{"truncation at the limit", Result{Total: 100, Truncated: 5}, StatusComplete, ""},
		{"truncation over the old threshold", Result{Total: 100, Truncated: 6}, StatusComplete, ""},
		{"failed requests", Result{Total: 100, Errors: 3}, StatusInvalid, "3 of 100 requests failed"},
		{"unreadable answers", Result{Total: 100, Unreadable: 100}, StatusComplete, ""},
		{"zero questions", Result{}, StatusInvalid, "no questions were answered"},
		{"public cut-offs and unreadable replies count", Result{Public: true, Total: 50, Errors: 1, Truncated: 10, Unreadable: 20}, StatusComplete, ""},
		{"public harness failures", Result{Public: true, Total: 50, Errors: 2}, StatusInvalid, "2 of 50 requests failed"},
		{"public thinking not switched off", Result{Public: true, Total: 50, Reasoning: 10}, StatusUnsupported, "thinking was not switched off"},
		{"thinking not switched off wins", Result{Total: 100, Reasoning: 40, Truncated: 40}, StatusUnsupported, "thinking was not switched off"},
	}
	for _, c := range cases {
		status, reasons := Verdict(c.r)
		if status != c.status || (c.reason != "" && !strings.Contains(strings.Join(reasons, "; "), c.reason)) {
			t.Errorf("%s: got %s %v, want %s with %q", c.name, status, reasons, c.status, c.reason)
		}
	}
}

func TestScoreLeavesFailedRequestsOut(t *testing.T) {
	r := Result{Total: 10, Errors: 2, Correct: 4}
	if r.Answered() != 8 || r.Percent() != 50 {
		t.Errorf("answered %d, percent %v: want 8 and 50", r.Answered(), r.Percent())
	}
	if (Result{Total: 3, Errors: 3}).Percent() != 0 {
		t.Error("no answered questions must score 0, not divide by zero")
	}
}

func TestInterruptedRunCountsOnlyAttemptedQuestions(t *testing.T) {
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	requests := 0
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		requests++
		if requests == 2 {
			cancel()
			return
		}
		_, _ = w.Write([]byte(`{"choices":[{"message":{"content":"Answer: 4"},"finish_reason":"stop"}]}`))
	}))
	defer srv.Close()
	qs := []Question{{Index: 0, Reference: "4"}, {Index: 1, Reference: "4"}, {Index: 2, Reference: "4"}}
	res := Run(ctx, sets["reasoning"], qs, false, &engine.Client{BaseURL: srv.URL, Model: "m"}, nil, nil, 1)
	if res.Total != 2 || res.Answered() != 1 || res.Errors != 1 {
		t.Fatalf("interrupted result: %+v, want 2 attempted, 1 answered and 1 error", res)
	}
}

func TestMethodIDChangesWithEveryInput(t *testing.T) {
	base := MethodID("reasoning", "q", "t")
	if base != MethodID("reasoning", "q", "t") || len(base) != 32 {
		t.Fatalf("method ID must be stable and 32 hex characters: %q", base)
	}
	for _, other := range []string{MethodID("coding", "q", "t"), MethodID("reasoning", "q2", "t"), MethodID("reasoning", "q", "t2")} {
		if other == base {
			t.Error("a different set, question list or template must give a different method ID")
		}
	}
}

// A run against a server that reasons with thinking switched off is counted, so the verdict can call it unsupported.
func TestRunCountsReasoningAndUnreadableAnswers(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		_ = json.NewEncoder(w).Encode(map[string]interface{}{"choices": []map[string]interface{}{{
			"message": map[string]string{"content": "I am not sure.", "reasoning_content": "Thinking it over first."}, "finish_reason": "stop"}}})
	}))
	t.Cleanup(srv.Close)
	num := map[string]interface{}{"number": true}
	qs := []Question{{Index: 0, Prompt: "x", Reference: "4", Meta: num}, {Index: 1, Prompt: "y", Reference: "5", Meta: num}}
	res := Run(context.Background(), sets["reasoning"], qs, false, &engine.Client{BaseURL: srv.URL, Model: "m"}, nil, nil, 1)
	if res.Reasoning != 2 || res.Unreadable != 2 || res.Answered() != 2 {
		t.Fatalf("result: %+v", res)
	}
	if status, _ := Verdict(res); status != StatusUnsupported {
		t.Errorf("reasoning with thinking off must make the run unsupported, got %s", status)
	}
	res.Thinking = true
	if status, reasons := Verdict(res); status != StatusComplete || len(reasons) != 0 {
		t.Errorf("with thinking on, reasoning is expected and unreadable answers still produce a complete score: %s %v", status, reasons)
	}
}

func TestAnswerDropsOnlyALeadingThinkBlock(t *testing.T) {
	cases := map[string]string{
		"<think>\n\n</think>\n\nB":                "B",
		"<think>Paris is the capital.</think>\nC": "C",
		"<think>cut off mid-thought":              "",
		"B":                                       "B",
		"B <think>later</think>":                  "B <think>later</think>",
	}
	for in, want := range cases {
		if got := Answer(in); got != want {
			t.Errorf("Answer(%q) = %q, want %q", in, got, want)
		}
	}
}

// Engines with reasoning format none leave an empty <think> block before the answer (seen live); the answer after it must be graded.
func TestRunGradesTheAnswerAfterAnEmptyThinkBlock(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		_ = json.NewEncoder(w).Encode(map[string]interface{}{"choices": []map[string]interface{}{{
			"message": map[string]string{"content": "<think>\n\n</think>\n\nAnswer: 4"}, "finish_reason": "stop"}}})
	}))
	t.Cleanup(srv.Close)
	num := map[string]interface{}{"number": true}
	qs := []Question{{Index: 0, Prompt: "x", Reference: "4", Meta: num}, {Index: 1, Prompt: "y", Reference: "4", Meta: num}}
	res := Run(context.Background(), sets["reasoning"], qs, false, &engine.Client{BaseURL: srv.URL, Model: "m"}, nil, nil, 1)
	if res.Correct != 2 || res.Unreadable != 0 || res.Reasoning != 0 {
		t.Fatalf("result: %+v", res)
	}
	if status, reasons := Verdict(res); status != StatusComplete {
		t.Errorf("an empty think block must not invalidate the run: %s %v", status, reasons)
	}
}

func TestMMLUProGuessesWhenExtractionFails(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		_, _ = w.Write([]byte(`{"choices":[{"message":{"content":"still working"},"finish_reason":"length"}]}`))
	}))
	t.Cleanup(srv.Close)
	// Python's Random(12345).randint(0, 3) starts with 3, then 0.
	qs := []Question{
		{Index: 0, Reference: "D", Meta: map[string]interface{}{"choices": 4}},
		{Index: 1, Reference: "A", Meta: map[string]interface{}{"choices": 4}},
	}
	res := Run(context.Background(), sets["mmlupro"], qs, false, &engine.Client{BaseURL: srv.URL, Model: "m"}, nil, nil, 2)
	if res.Correct != 2 || res.Truncated != 2 || res.Unreadable != 2 {
		t.Fatalf("expected both seeded guesses to count and the reply counts to remain: %+v", res)
	}
}
func TestGeneratedMethodIDsChange(t *testing.T) {
	for _, fixture := range []struct {
		name string
		ids  [2]string
	}{
		{"tools", [2]string{"3fa4c4cdbbbed2e5c015846afd9ae19d", "9f5ff9e0b8631ac96cb4981ac8ab6031"}},
		{"instructions", [2]string{"511eeb36098b9c86059b68cd8caa8f89", "9407c6c67b0301af1221355c29cb623e"}},
		{"coding", [2]string{"253f20c75281539b3ea46ddc393623a8", "721d62d5354f4a8920167dca39d5a2fc"}},
		{"reasoning", [2]string{"16344a60cffad9fc19baa4d4436a36f0", "53163ba314eddeceb22f354da24e0012"}},
		{"longcontext", [2]string{"60cf279a6397ba574d2149dd0c9cf7dd", "f90ed950f3e89d617318f2c4d99db8b8"}},
		{"needle", [2]string{"d84bffb574ca6b8a3ab937a18d37b500", "37b5fd14d89bfff07b862bee71aa3b68"}},
	} {
		set, err := Get(fixture.name)
		if err != nil {
			t.Fatal(err)
		}
		questions := QuestionsHash(set.Questions(100))
		for i, thinking := range []bool{false, true} {
			if got := MethodID(fixture.name, questions, TemplateHash(set.Template(thinking))); got == fixture.ids[i] {
				t.Errorf("%s thinking=%t still uses the previous method ID %s", fixture.name, thinking, got)
			}
		}
	}
}

func TestPublicMethodIDIsRetained(t *testing.T) {
	if got := MethodID("mmlupro", "q", "t", "10%", "revision"); got != "c3a25bba7669709127b88936fa21de2c" {
		t.Errorf("public method ID changed: %s", got)
	}
}

func TestGeneratedRunScoresCutOffAndOffFormatRepliesWrong(t *testing.T) {
	replies := []struct{ text, finish string }{
		{"Answer: 4", "stop"},
		{"Answer: 4", "length"},
		{"I think it is four.", "stop"},
	}
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		reply := replies[0]
		replies = replies[1:]
		_ = json.NewEncoder(w).Encode(map[string]interface{}{"choices": []map[string]interface{}{{
			"message": map[string]string{"content": reply.text}, "finish_reason": reply.finish}}})
	}))
	t.Cleanup(srv.Close)
	qs := []Question{
		{Index: 0, Reference: "4", Meta: map[string]interface{}{"number": true}},
		{Index: 1, Reference: "4", Meta: map[string]interface{}{"number": true}},
		{Index: 2, Reference: "4", Meta: map[string]interface{}{"number": true}},
	}
	var records []Record
	score := Run(context.Background(), sets["reasoning"], qs, false, &engine.Client{BaseURL: srv.URL, Model: "m"}, nil,
		func(record Record) { records = append(records, record) }, 1)
	status, reasons := Verdict(score)
	if status != StatusComplete || len(reasons) != 0 || score.Answered() != 3 || score.Correct != 1 || score.Unreadable != 1 || score.Truncated != 1 {
		t.Fatalf("result: %+v, %s %v", score, status, reasons)
	}
	if len(records) != 3 || !records[0].Correct || records[1].Correct || records[2].Correct || !records[2].Unreadable {
		t.Fatalf("records: %+v", records)
	}
}
