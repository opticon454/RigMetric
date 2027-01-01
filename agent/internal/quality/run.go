package quality

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"math"
	"sync"
	"time"

	"rigmetric/agent/internal/engine"
)

// Record is the outcome of one question.
type Record struct {
	ThinkingMarker bool
	Metrics        map[string]Measure
	RequestID      string
	CachedTokens   int
	Index          int
	OK             bool // the request succeeded and the grader ran (a wrong answer is still OK)
	Correct        bool
	Reasoning      bool // the reply reasoned although the template switched thinking off
	Unreadable     bool // the grader could not find an answer in the reply
	Error          string
	Finish         string
	PromptTokens   int
	OutputTokens   int
	LatencyMs      float64
	Response       string // first 1500 bytes, for reviewing failures
	ToolCalls      []ToolCall
	Meta           map[string]interface{}
}

// Result is a whole set.
type Result struct {
	Metrics         map[string]Measure
	Set             string
	Public          bool
	ContextLimit    *engine.ContextLimit
	Total           int
	Correct         int
	Errors          int // requests or sandbox problems; left out of the score and reported, so they are never mistaken for wrong answers
	Truncated       int // replies cut off by the token limit
	Reasoning       int // replies that reasoned while thinking was switched off
	Unreadable      int // answers the grader could not read
	Seconds         float64
	CI95            [2]float64
	Questions       string // sha256 of everything sent with each question, to prove two runs used the same questions
	Template        map[string]interface{}
	ThinkingMarkers bool // the marker correction changed a mark or reasoning detection
	Thinking        bool // thinking was switched on, so reasoning is expected rather than a fault
}

// Answered is the questions that got a reply, the base of the score.
func (r Result) Answered() int { return r.Total - r.Errors }

// Percent is correct answers over answered questions.
func (r Result) Percent() float64 {
	if r.Set == "bfcl" {
		if _, overall := r.BFCLAccuracy(); overall != nil {
			return *overall
		}
	}
	if r.Answered() <= 0 {
		return 0
	}
	return 100 * float64(r.Correct) / float64(r.Answered())
}

// MetricScores reports each supplementary metric as counts and a percentage.
func (r Result) MetricScores() map[string]map[string]interface{} {
	scores := make(map[string]map[string]interface{}, len(r.Metrics))
	for name, m := range r.Metrics {
		if m[1] > 0 {
			scores[name] = map[string]interface{}{"correct": m[0], "total": m[1], "percent": 100 * float64(m[0]) / float64(m[1])}
		}
	}
	if r.Set == "bfcl" {
		simple, overall := r.BFCLAccuracy()
		if simple != nil {
			scores["simple"] = map[string]interface{}{"percent": *simple}
		}
		if overall != nil {
			scores["overall"] = map[string]interface{}{"percent": *overall}
		}
	}
	return scores
}

// Wilson is the 95% Wilson score interval, in percent, rounded to one decimal.
func Wilson(correct, total int) [2]float64 {
	if total == 0 {
		return [2]float64{}
	}
	p, z, n := float64(correct)/float64(total), 1.96, float64(total)
	centre := (p + z*z/(2*n)) / (1 + z*z/n)
	spread := z * math.Sqrt(p*(1-p)/n+z*z/(4*n*n)) / (1 + z*z/n)
	round := func(v float64) float64 { return math.Round(1000*v) / 10 }
	return [2]float64{round(centre - spread), round(centre + spread)}
}

// TemplateHash identifies the request template, so two runs can be shown to have used identical settings.
func TemplateHash(t map[string]interface{}) string {
	b, _ := json.Marshal(t) // map keys are sorted, so this is stable
	sum := sha256.Sum256(b)
	return hex.EncodeToString(sum[:])
}

// Run asks every question in order and grades the answers. progress is called after each question, so a browser can follow along.
//
// Questions are asked one at a time (the model server is the shared resource being measured), but grading runs in `workers` goroutines so a
// slow sandbox does not leave the GPU idle. Results are identical to grading in order; progress may arrive slightly out of order.
func Run(ctx context.Context, set Set, qs []Question, thinking bool, c engine.ModelClient, g Grader, progress func(Record), workers int) Result {
	if workers < 1 || set.Name == "mmlupro" {
		workers = 1
	}
	tpl := set.Template(thinking)
	res := Result{Set: set.Name, Public: set.Public != nil, Template: tpl, Thinking: thinking, Metrics: make(map[string]Measure)}
	start := time.Now()
	var mu sync.Mutex
	var wg sync.WaitGroup
	slots := make(chan struct{}, workers)
	mmluGuesses := NewPyRandom(12345)
	finish := func(rec Record) {
		mu.Lock()
		defer mu.Unlock()
		res.ThinkingMarkers = res.ThinkingMarkers || rec.ThinkingMarker
		if rec.Finish == "length" {
			res.Truncated++
		}
		if !rec.OK {
			res.Errors++
		}
		for name, measure := range rec.Metrics {
			existing := res.Metrics[name]
			res.Metrics[name] = Measure{existing[0] + measure[0], existing[1] + measure[1]}
		}
		if set.Name == "mmlupro" && rec.Unreadable {
			rec.Correct = guessMMLU(qs[rec.Index], mmluGuesses)
		}
		if rec.Correct {
			res.Correct++
		}
		if rec.Reasoning {
			res.Reasoning++
		}
		if rec.Unreadable {
			res.Unreadable++
		}
		if progress != nil {
			progress(rec)
		}
	}
	asked := 0
	for _, q := range qs {
		if ctx.Err() != nil {
			break
		}
		body := Body(c.ModelName(), q, tpl)
		if c.Err() != nil {
			break
		}
		comp := c.Complete(ctx, body)
		if errors.Is(c.Err(), engine.ErrBudget) {
			break
		}
		if comp.ContextLimit != nil {
			res.ContextLimit = comp.ContextLimit
			break
		}
		asked++
		rec := Record{RequestID: comp.RequestID, CachedTokens: comp.CachedTokens, Index: q.Index, Finish: comp.FinishReason, PromptTokens: comp.PromptTokens, OutputTokens: comp.OutputTokens, LatencyMs: comp.LatencyMs, Meta: q.Meta}
		if comp.Error != "" {
			rec.Error = comp.Error
			if set.Name == "gpqa" {
				rec.Error = "the model request failed"
			}
			finish(rec)
			continue
		}
		rec.OK = true
		answer, _, marker := splitThinking(comp.Text)
		rec.Reasoning = Reasoned(comp.Text, comp.Reasoning)
		rec.ThinkingMarker = marker && rec.Reasoning != legacyReasoned(comp.Text, comp.Reasoning)
		rec.Response, rec.ToolCalls = comp.Text, comp.ToolCalls
		if set.Name == "gpqa" {
			rec.Response, rec.ToolCalls = "", nil
		}
		if len(rec.Response) > 1500 {
			rec.Response = rec.Response[:1500]
		}
		slots <- struct{}{} // wait for a free grader before moving on, so at most `workers` programs run at once
		wg.Add(1)
		go func(q Question, rec Record, reply Reply, raw string, marker bool) {
			defer wg.Done()
			defer func() { <-slots }()
			score, err := gradeReply(ctx, set, g, q, reply, rec.Finish)
			if err != nil {
				rec.OK, rec.Error = false, err.Error()
			}
			rec.Correct = err == nil && score.Correct
			rec.Unreadable = err == nil && !score.Readable
			if err == nil {
				rec.Metrics = score.Metrics
				if marker && !rec.ThinkingMarker {
					previous := Reply{Text: legacyAnswer(raw), ToolCalls: reply.ToolCalls}
					if set.Code && set.Name != "ifeval" {
						// Code was graded in a sandbox. Preserve the changed input as a separate method.
						rec.ThinkingMarker = true
					} else if before, oldErr := gradeReply(ctx, set, g, q, previous, rec.Finish); oldErr == nil {
						rec.ThinkingMarker = before.Correct != score.Correct || before.Readable != score.Readable ||
							!sameMeasures(before.Metrics, score.Metrics)
					} else {
						rec.ThinkingMarker = true
					}
				}
			}
			finish(rec)
		}(q, rec, Reply{Text: answer, ToolCalls: comp.ToolCalls}, comp.Text, marker)
	}
	wg.Wait()
	res.Total = asked
	res.Seconds = time.Since(start).Seconds()
	res.CI95 = Wilson(res.Correct, res.Answered())
	res.Questions = QuestionsHash(qs)
	return res
}

func gradeReply(ctx context.Context, set Set, g Grader, q Question, reply Reply, finish string) (Score, error) {
	var score Score
	var err error
	if set.Score != nil {
		score, err = set.Score(ctx, g, q, reply)
	} else {
		score.Correct, err = set.Grade(ctx, g, q, reply)
		score.Readable = set.Readable == nil || score.Correct || set.Readable(reply)
	}
	if err == nil && (finish == "length" || !score.Readable) {
		score.Correct = false
		for name, measure := range score.Metrics {
			score.Metrics[name] = Measure{0, measure[1]}
		}
	}
	return score, err
}

func guessMMLU(q Question, guesses *PyRandom) bool {
	n, ok := q.Meta["choices"].(int)
	return ok && n > 0 && n <= len(choiceLetters) && q.Reference == string(choiceLetters[guesses.RandBelow(n)])
}

// Template is the set's request template for a thinking mode.
func (s Set) Template(thinking bool) map[string]interface{} {
	if thinking {
		return Template(s.ThinkingTokens, true)
	}
	return Template(s.MaxTokens, false)
}

// Body is the chat request for one question.
func Body(model string, q Question, tpl map[string]interface{}) map[string]interface{} {
	var messages []map[string]interface{}
	if q.System != "" {
		messages = append(messages, map[string]interface{}{"role": "system", "content": q.System})
	}
	body := map[string]interface{}{"model": model, "messages": append(messages, map[string]interface{}{"role": "user", "content": q.Prompt})}
	if len(q.Tools) > 0 {
		body["tools"] = q.Tools
	}
	for k, v := range tpl {
		body[k] = v
	}
	return body
}

// QuestionsHash identifies the planned model requests, including on a run stopped before asking them.
func QuestionsHash(qs []Question) string {
	h := sha256.New()
	for _, q := range qs {
		h.Write(questionBytes(q))
	}
	return hex.EncodeToString(h.Sum(nil))
}

// questionBytes is what identifies a question: everything sent with it.
func questionBytes(q Question) []byte {
	b, _ := json.Marshal([]interface{}{q.System, q.Prompt, q.Tools})
	return b
}
