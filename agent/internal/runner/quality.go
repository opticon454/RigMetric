package runner

import (
	"context"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"strings"
	"time"

	"rigmetric/agent/internal/config"
	"rigmetric/agent/internal/engine"
	"rigmetric/agent/internal/quality"
)

func (r *Runner) grader(ctx context.Context) (quality.Grader, error) {
	if r.Grader != nil {
		return r.Grader, nil
	}
	if r.DockerReady == nil || !r.DockerReady(ctx) {
		return nil, fmt.Errorf("%w: this set is graded in a sandbox container and this host has no usable Docker", ErrUnsupported)
	}
	g := &quality.DockerGrader{}
	if err := g.EnsureImage(ctx); err != nil {
		return nil, err
	}
	r.Grader = g
	return g, nil
}

// templateCheck runs the template probes once per job and engine target, and reuses the result for the job's other quality steps.
func (r *Runner) templateCheck(ctx context.Context, e config.Engine, c engine.ModelClient, thinking, allowThinkingFallback bool) quality.TemplateCheck {
	key := strings.Join([]string{r.jobID, e.Name, e.BaseURL, e.Model, fmt.Sprint(thinking), fmt.Sprint(allowThinkingFallback)}, "\x00")
	r.checksMu.Lock()
	defer r.checksMu.Unlock()
	if tc, ok := r.checks[key]; ok {
		return tc
	}
	if r.checks == nil || r.checksJob != r.jobID {
		r.checks, r.checksJob = map[string]quality.TemplateCheck{}, r.jobID
	}
	g, _ := r.grader(ctx) // without a sandbox the check still runs, comparing message order only
	tc := quality.CheckTemplate(ctx, c, g, thinking, allowThinkingFallback)
	r.checks[key] = tc
	return tc
}

// quality runs one set as one run: the template check, the set's self-test, then every question, streamed as it is graded.
func (r *Runner) quality(ctx context.Context, jobID string, e config.Engine, name string, p Message) error {
	set, err := quality.Get(name)
	if err != nil {
		return fmt.Errorf("%w: %v", ErrUnsupported, err)
	}
	sampleMode := "10%"
	if name == "mmlupro" {
		if value, exists := p["sample"]; exists {
			sampleMode, _ = value.(string)
		}
		set, err = set.WithMMLUSample(sampleMode)
		if err != nil {
			return err
		}
	}
	defaultSize, maxSize := quality.ScreenSize, quality.FinalistSize
	if set.Public != nil {
		defaultSize, maxSize = set.Public.Size, set.Public.Size
	}
	size := intParam(p, "size", defaultSize)
	if size < 1 || size > maxSize {
		return fmt.Errorf("size must be between 1 and %d", maxSize)
	}
	requested := "off"
	if v, ok := p["thinking"].(string); ok && v != "" {
		requested = v
	}
	if requested != "off" && requested != "on" {
		return fmt.Errorf("thinking must be \"off\" or \"on\"")
	}
	var g quality.Grader
	if set.Code {
		if g, err = r.grader(ctx); err != nil {
			return err
		}
	}
	var qs []quality.Question
	var refusal string
	status := quality.StatusComplete
	revision := []string{}
	settings := Message{"set": name, "size": size, "seed": quality.Seed, "thinking_requested": requested}
	if name == "mmlupro" {
		settings["sample"], settings["set_title"] = sampleMode, set.Title
		revision = append(revision, sampleMode)
	}
	if set.Public != nil {
		settings["dataset"], settings["dataset_revision"] = set.Public.Dataset, set.Public.Revision
		settings["smoke"] = size != set.Public.Size
		revision = append(revision, set.Public.Revision)
		datasets := quality.Datasets{CacheDir: filepath.Join(r.Cfg.CacheDir, "public-datasets"), Token: os.Getenv("HF_TOKEN")}
		qs, err = set.Public.Questions(ctx, datasets, g, size)
		if errors.Is(err, quality.ErrDatasetAccess) {
			status, refusal = quality.StatusUnsupported, quality.ErrDatasetAccess.Error()
		} else if err != nil {
			return err
		}
	} else {
		qs = set.Questions(size)
	}
	if set.SelfTest != nil {
		if err := set.SelfTest(ctx, g, qs); err != nil {
			return fmt.Errorf("the %s questions failed their self-test, so no model was asked: %w", name, err)
		}
	}
	c := r.client(e)
	thinking := requested == "on"
	requiredContext := set.ContextNeeds(thinking)
	if refusal == "" && (set.MinContext > 0 || set.Public != nil) && e.Context <= 0 {
		probeCtx, cancel := context.WithTimeout(ctx, 30*time.Second)
		e.Context = c.GetContextLimit(probeCtx, e.EngineName)
		cancel()
	}
	if refusal == "" && e.Context > 0 && e.Context < requiredContext {
		status, refusal = quality.StatusUnsupported, (engine.ContextLimit{Available: e.Context, Required: requiredContext}).Reason()
	}
	settings["template_check"] = nil
	var tc quality.TemplateCheck
	if refusal == "" {
		tc = r.templateCheck(ctx, e, c, thinking, set.Public == nil)
		thinking = tc.Thinking
		requiredContext = set.ContextNeeds(thinking)
		settings["template_check"] = tc
	}
	tpl := set.Template(thinking)
	settings["template"], settings["template_sha256"] = tpl, quality.TemplateHash(tpl)
	settings["thinking"] = map[bool]string{true: "on", false: "off"}[thinking]
	if thinking && requested == "off" {
		settings["thinking_note"] = "the model reasoned with thinking switched off, so it was tested with thinking on and is compared only with thinking-on results"
	}
	if set.Code {
		settings["grader_image"] = quality.GraderImage
	}
	switch {
	case refusal != "":
	case tc.ContextLimit != nil:
		status, refusal = quality.StatusUnsupported, contextReason(*tc.ContextLimit, e.Context, requiredContext)
	case !tc.OK:
		status, refusal = quality.StatusInvalid, "the template check failed: "+strings.Join(tc.Problems, "; ")
	case e.Context > 0 && e.Context < requiredContext:
		status, refusal = quality.StatusUnsupported, (engine.ContextLimit{Available: e.Context, Required: requiredContext}).Reason()
	case set.Tools && !tc.Tools:
		status, refusal = quality.StatusUnsupported, "the engine did not return the model's tool call, or the model could not use the tool's result, in the template check"
	case set.Public != nil && !thinking && tc.UnexpectedReasoning:
		status, refusal = quality.StatusUnsupported, "the model reasoned with thinking switched off during the template check"
	case set.Public != nil && e.Context > 0:
		// Use the engine's own tokenizer. HTTP rejections cover prompts when tokenisation is unavailable.
		probeCtx, cancel := context.WithTimeout(ctx, 30*time.Second)
		for _, q := range qs {
			tokens := c.GetPromptTokens(probeCtx, e.EngineName, quality.Body(e.Model, q, tpl))
			if tokens == 0 {
				break
			}
			if tokens >= e.Context {
				status, refusal = quality.StatusUnsupported, (engine.ContextLimit{Available: e.Context, Required: tokens + 1}).Reason()
				break
			}
		}
		cancel()
	}
	id, err := r.Up.StartRun(ctx, jobID, r.runMeta(ctx, e, c, "quality", settings))
	if err != nil {
		return err
	}
	r.setRun(id)
	if refusal != "" { // no question is asked: the result would not measure the model
		summary := Message{"validity": Message{"status": status, "reasons": []string{refusal}}, "total": 0, "thinking": settings["thinking"]}
		if len(qs) > 0 {
			summary["method_id"] = quality.MethodID(name, quality.QuestionsHash(qs), quality.TemplateHash(tpl), revision...)
		}
		r.Up.Reliable(ctx, Message{"type": "run.finish", "run_id": id, "status": status, "summary": summary})
		r.setRun("")
		return nil
	}
	workers := 1
	if set.Code {
		workers = intParam(p, "grade_workers", 4) // the sandbox is the slow part of code sets; the GPU should not wait for it
	}
	res := quality.Run(ctx, set, qs, thinking, c, g, func(rec quality.Record) {
		s := engine.Sample{Seq: rec.Index, Phase: "measured", OK: rec.OK, Error: rec.Error, Extra: map[string]interface{}{"request_id": rec.RequestID, "cached_tokens": rec.CachedTokens,
			"set": name, "correct": rec.Correct, "finish_reason": rec.Finish, "response": rec.Response, "reasoning": rec.Reasoning, "unreadable": rec.Unreadable}}
		if len(rec.Metrics) > 0 {
			s.Extra["metrics"] = rec.Metrics
		}
		if depth, ok := rec.Meta["needle_depth_percent"]; ok {
			s.Extra["needle_depth_percent"] = depth
		}
		if len(rec.ToolCalls) > 0 {
			s.Extra["tool_calls"] = rec.ToolCalls
		}
		if rec.Index >= 0 && rec.Index < len(qs) && !set.Code && name != "gpqa" { // the expected answer, for reviewing failures (code sets keep their hidden tests hidden)
			s.Extra["reference"] = qs[rec.Index].Reference
		}
		if rec.PromptTokens > 0 {
			s.PromptTokens = &rec.PromptTokens
		}
		if rec.OutputTokens > 0 {
			s.OutputTokens = &rec.OutputTokens
		}
		if rec.LatencyMs > 0 {
			s.LatencyMs = &rec.LatencyMs
		}
		r.send(ctx, id, s)
	}, workers)
	switch {
	case errors.Is(c.Err(), engine.ErrBudget) || errors.Is(context.Cause(ctx), engine.ErrBudget):
		status = "stopped by budget"
	case c.Err() != nil:
		status = "failed"
	case ctx.Err() != nil:
		status = "interrupted"
	case set.Public == nil && res.Errors == res.Total && res.Total > 0:
		status = "failed"
	}
	var reasons []string
	if res.ContextLimit != nil {
		status, reasons = quality.StatusUnsupported, []string{contextReason(*res.ContextLimit, e.Context, requiredContext)}
	} else if status == quality.StatusComplete {
		status, reasons = quality.Verdict(res)
	}
	method := quality.MethodID(name, res.Questions, quality.TemplateHash(tpl), revision...)
	if res.ThinkingMarkers {
		method = quality.ThinkingMarkerMethod(method, false)
	}
	counts := Message{"correct": res.Correct, "total": res.Total, "answered": res.Answered(), "errors": res.Errors, "truncated": res.Truncated,
		"reasoning": res.Reasoning, "unreadable": res.Unreadable, "seconds": res.Seconds, "method_id": method, "thinking": settings["thinking"], "public": res.Public}
	summary := Message{"validity": Message{"status": status, "reasons": reasons}}
	if res.ThinkingMarkers {
		summary["thinking_marker_method"] = true
	}
	extra := Message{"ci95": res.CI95, "questions_sha256": res.Questions, "template_sha256": quality.TemplateHash(tpl)}
	if name == "bfcl" {
		delete(extra, "ci95")
	}
	if len(res.Metrics) > 0 && status != "interrupted" {
		metrics := res.MetricScores()
		summary["metrics"], extra["metrics"] = metrics, metrics
	}
	for k, v := range counts {
		summary[k], extra[k] = v, v
	}
	finish := Message{"type": "run.finish", "run_id": id, "status": status, "summary": summary}
	if status == "interrupted" {
		summary["requested_total"] = len(qs)
	} else if res.ContextLimit == nil {
		finish["scores"] = []Message{{"set_name": name, "correct": res.Correct, "total": res.Total, "percent": res.Percent(), "extra": extra}}
	}
	r.Up.Reliable(ctx, finish)
	r.setRun("")
	if status == "interrupted" {
		return ctx.Err()
	}
	if c.Err() != nil {
		return c.Err()
	}
	if errors.Is(context.Cause(ctx), engine.ErrBudget) {
		return context.Cause(ctx)
	}
	if status == "failed" {
		return fmt.Errorf("every %s request failed (%d of %d): is the engine reachable and the model name right?", name, res.Errors, res.Total)
	}
	return nil
}

func contextReason(limit engine.ContextLimit, available, required int) string {
	if limit.Available == 0 {
		limit.Available = available
	}
	limit.Required = max(limit.Required, required)
	return limit.Reason()
}
