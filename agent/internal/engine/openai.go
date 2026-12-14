// Package engine measures one streamed chat completion against any OpenAI-compatible server.
package engine

import (
	"bufio"
	"context"
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"sync"
	"time"
)

// Sample is one request's measurements, in the field names the server stores.
type Sample struct {
	Seq          int                    `json:"seq"`
	Phase        string                 `json:"phase"`
	OK           bool                   `json:"ok"`
	Error        string                 `json:"error,omitempty"`
	PromptTokens *int                   `json:"prompt_tokens,omitempty"`
	OutputTokens *int                   `json:"output_tokens,omitempty"`
	TTFTms       *float64               `json:"ttft_ms,omitempty"`
	TTSTms       *float64               `json:"ttst_ms,omitempty"`
	ITLms        *float64               `json:"itl_ms,omitempty"`
	LatencyMs    *float64               `json:"latency_ms,omitempty"`
	PrefillTPS   *float64               `json:"prefill_tps,omitempty"`
	DecodeTPS    *float64               `json:"decode_tps,omitempty"`
	Extra        map[string]interface{} `json:"extra,omitempty"`
}

// Client talks to one endpoint. ExtraBody is merged into every request (for example chat_template_kwargs to switch thinking off).
type Client struct {
	Kind        string
	Headers     map[string]string
	Concurrency int
	Before      func(context.Context, map[string]interface{}) (string, error)
	After       func(context.Context, string, Usage)
	mu          sync.Mutex
	fatal       error
	once        sync.Once
	slots       chan struct{}

	BaseURL   string
	APIKey    string
	Model     string
	ExtraBody map[string]interface{}
	HTTP      *http.Client
}

// Request describes one measurement.
type Request struct {
	Prompt    string
	MaxTokens int
	IgnoreEOS bool // generate exactly MaxTokens (local engines), so every speed sample has the same length
}

type chatUsage struct {
	PromptTokens     int `json:"prompt_tokens"`
	CompletionTokens int `json:"completion_tokens"`
	PromptDetails    struct {
		Cached int `json:"cached_tokens"`
	} `json:"prompt_tokens_details"`
}
type choice struct {
	Delta struct {
		Content          string `json:"content"`
		ReasoningContent string `json:"reasoning_content"`
	} `json:"delta"`
}
type chunk struct {
	Choices []choice   `json:"choices"`
	Usage   *chatUsage `json:"usage"`
	Timings *struct {
		PromptN            int     `json:"prompt_n"`
		PromptMs           float64 `json:"prompt_ms"`
		PredictedN         int     `json:"predicted_n"`
		PredictedMs        float64 `json:"predicted_ms"`
		PromptPerSecond    float64 `json:"prompt_per_second"`
		PredictedPerSecond float64 `json:"predicted_per_second"`
		CacheN             int     `json:"cache_n"`
	} `json:"timings"`
}

func ptrF(v float64) *float64 { return &v }
func ptrI(v int) *int         { return &v }

func ms(d time.Duration) float64 { return float64(d) / float64(time.Millisecond) }

// Measure sends one streamed request and times it. A failed request returns a Sample with OK false, never an error, so it is recorded.
//
// Definitions (the same as AIPerf): TTFT is request start to the first streamed token of any kind, TTST to the second, request latency is
// start to the last token, and inter-token latency is (latency - TTFT) / (output tokens - 1). The prefill and decode rates always come from
// the stream (prompt tokens over TTFT, and output tokens after the first over the time from the first to the last), so every engine is timed
// the same way; a server's own timings are kept beside them for reference.
func (c *Client) Measure(ctx context.Context, r Request, seq int, phase string) (s Sample) {
	s = Sample{Seq: seq, Phase: phase, Extra: map[string]interface{}{}}
	body := map[string]interface{}{
		"model": c.Model, "messages": []map[string]string{{"role": "user", "content": r.Prompt}}, "max_tokens": r.MaxTokens,
		"stream": true, "stream_options": map[string]bool{"include_usage": true}, "temperature": 0,
	}
	for k, v := range c.ExtraBody {
		body[k] = v
	}
	if r.IgnoreEOS {
		body["max_tokens"] = r.MaxTokens
		if c.Kind == "" { // cloud providers reject unknown fields; the long-form prompt keeps them writing
			body["ignore_eos"] = true
		}
	}
	if err := c.acquire(ctx); err != nil {
		s.Error = err.Error()
		return s
	}
	defer c.release()
	start := time.Now()
	defer func() {
		if s.LatencyMs == nil {
			s.LatencyMs = ptrF(ms(time.Since(start)))
		}
	}()
	resp, id, err := c.do(ctx, body)
	if err != nil {
		s.Error = err.Error()
		s.LatencyMs = ptrF(ms(time.Since(start)))
		var httpError *HTTPError
		if errors.As(err, &httpError) {
			s.Extra["status_code"] = httpError.Code
		}
		return s
	}
	defer resp.Body.Close()
	if resp.Request != nil {
		if actualStart, ok := resp.Request.Context().Value(requestStartKey{}).(time.Time); ok {
			start = actualStart
		}
	}
	usage := Usage{Status: resp.StatusCode}
	s.Extra["status_code"] = resp.StatusCode
	if id != "" {
		s.Extra["request_id"] = id
	}
	defer func() {
		usage.LatencyMs = ms(time.Since(start))
		if c.Kind != "" && !usage.Known && ctx.Err() == nil {
			c.stop(errUnknownUsage)
		}
		if c.After != nil {
			c.After(ctx, id, usage)
		}
	}()
	var first, second, firstContent, last time.Time
	var tokenChunks int
	var usagePrompt, usageOutput int
	var sawInput, sawOutput, complete bool
	var timings *chunk
	sc := bufio.NewScanner(resp.Body)
	sc.Buffer(make([]byte, 0, 64*1024), 4*1024*1024)
	for {
		data, ok := nextSSE(sc)
		if !ok {
			break
		}
		ch, done, decodeErr := c.decode([]byte(data))
		if decodeErr != nil {
			s.Error = decodeErr.Error()
			return s
		}
		complete = complete || done
		now := time.Now()
		if len(ch.Choices) > 0 && (ch.Choices[0].Delta.Content != "" || ch.Choices[0].Delta.ReasoningContent != "") {
			tokenChunks++
			if tokenChunks == 1 {
				first = now
			} else if tokenChunks == 2 {
				second = now
			}
			if firstContent.IsZero() && ch.Choices[0].Delta.Content != "" {
				firstContent = now
			}
			last = now
		}
		if ch.Usage != nil {
			if ch.Usage.PromptTokens >= 0 {
				usagePrompt = ch.Usage.PromptTokens
				usage.Input = usagePrompt
				sawInput = true
				usage.Cached = ch.Usage.PromptDetails.Cached
			}
			if ch.Usage.CompletionTokens >= 0 {
				usageOutput = ch.Usage.CompletionTokens
				usage.Output = usageOutput
				sawOutput = true
			}
		}
		if done {
			break
		}
		if ch.Timings != nil {
			c := ch
			timings = &c
		}
	}
	usage.Known = sawInput && sawOutput && complete
	s.Extra["cached_tokens"] = usage.Cached
	if c.Kind != "" && (!usage.Known || !complete) {
		s.Error = "provider stream ended without complete token usage"
		c.stop(errors.New(s.Error))
		return s
	}
	end := time.Now()
	if err := sc.Err(); err != nil && ctx.Err() == nil {
		s.Error = "stream: " + err.Error()
		return s
	}
	if ctx.Err() != nil {
		s.Error = "cancelled"
		return s
	}
	if tokenChunks == 0 {
		s.Error = "the server returned no tokens"
		return s
	}
	s.OK = true
	latency := last.Sub(start)
	s.LatencyMs, s.TTFTms = ptrF(ms(latency)), ptrF(ms(first.Sub(start)))
	if !second.IsZero() {
		s.TTSTms = ptrF(ms(second.Sub(start)))
	}
	if !firstContent.IsZero() {
		s.Extra["ttfot_ms"] = ms(firstContent.Sub(start))
	}
	out := usageOutput
	if out == 0 && timings != nil {
		out = timings.Timings.PredictedN
	}
	if out == 0 {
		out = tokenChunks
		s.Extra["output_tokens_source"] = "stream chunks"
	}
	s.OutputTokens = ptrI(out)
	if usagePrompt > 0 {
		s.PromptTokens = ptrI(usagePrompt)
	}
	if out > 1 {
		s.ITLms = ptrF(ms(last.Sub(first)) / float64(out-1))
	}
	s.Extra["total_ms"] = ms(end.Sub(start))
	s.Extra["rates_source"] = "stream"
	if usagePrompt > 0 && first.Sub(start) > 0 {
		s.PrefillTPS = ptrF(float64(usagePrompt) / first.Sub(start).Seconds())
	}
	if out > 1 && last.Sub(first) > 0 {
		s.DecodeTPS = ptrF(float64(out-1) / last.Sub(first).Seconds())
	}
	if timings != nil && timings.Timings != nil {
		t := timings.Timings
		s.Extra["server_prefill_tps"], s.Extra["server_decode_tps"], s.Extra["cached_tokens"] = t.PromptPerSecond, t.PredictedPerSecond, t.CacheN
	}
	return s
}

// Completion is one non-streamed answer, used by the quality tests where only the text and its token counts matter.
type Completion struct {
	ContextLimit *ContextLimit
	Text         string
	FinishReason string
	PromptTokens int
	OutputTokens int
	LatencyMs    float64
	CachedTokens int
	RequestID    string
	Error        string
	Reasoning    string // reasoning the server returned beside the answer (reasoning_content or reasoning), so a test can see thinking it asked to switch off
	ToolCalls    []ToolCall
}

// ToolCall is one function call the server parsed out of a reply.
type ToolCall struct {
	ID        string `json:"id,omitempty"`
	Name      string `json:"name"`
	Arguments string `json:"arguments"` // a JSON object, as text
}

// Complete sends body to /v1/chat/completions as is (the caller owns every sampling parameter, so a test's request template is exact)
// and returns the first choice. A failed request returns Error rather than an error value, so it is recorded like any other result.
func (c *Client) Complete(ctx context.Context, body map[string]interface{}) Completion {
	var out Completion
	if err := c.acquire(ctx); err != nil {
		out.Error = err.Error()
		return out
	}
	defer c.release()
	start := time.Now()
	resp, id, err := c.do(ctx, body)
	if err != nil {
		out.Error = err.Error()
		var httpErr *HTTPError
		if errors.As(err, &httpErr) {
			out.ContextLimit = httpErr.ContextLimit
		}
		return out
	}
	out.RequestID = id
	defer resp.Body.Close()
	if resp.Request != nil {
		if actualStart, ok := resp.Request.Context().Value(requestStartKey{}).(time.Time); ok {
			start = actualStart
		}
	}
	usage := Usage{Status: resp.StatusCode}
	defer func() {
		usage.LatencyMs = ms(time.Since(start))
		if c.Kind != "" && !usage.Known && ctx.Err() == nil {
			c.stop(errUnknownUsage)
		}
		if c.After != nil {
			c.After(ctx, id, usage)
		}
	}()
	raw, err := io.ReadAll(io.LimitReader(resp.Body, 64<<20))
	out.LatencyMs = ms(time.Since(start))
	if err != nil {
		out.Error = "reading the provider response failed"
		return out
	}
	if c.Kind == "anthropic" || c.Kind == "openai-responses" {
		out, usage = c.completeOther(raw)
		out.RequestID = id
		out.LatencyMs = ms(time.Since(start))
		return out
	}
	var parsed struct {
		Choices []struct {
			Message struct {
				Content          string `json:"content"`
				ReasoningContent string `json:"reasoning_content"`
				Reasoning        string `json:"reasoning"`
				ToolCalls        []struct {
					ID       string `json:"id"`
					Function struct {
						Name      string          `json:"name"`
						Arguments json.RawMessage `json:"arguments"`
					} `json:"function"`
				} `json:"tool_calls"`
			} `json:"message"`
			FinishReason string `json:"finish_reason"`
		} `json:"choices"`
		Usage *chatUsage `json:"usage"`
	}
	if err := json.Unmarshal(raw, &parsed); err != nil {
		out.Error = "invalid provider response"
		return out
	}
	if parsed.Usage != nil {
		out.PromptTokens, out.OutputTokens = parsed.Usage.PromptTokens, parsed.Usage.CompletionTokens
		out.CachedTokens = parsed.Usage.PromptDetails.Cached
		usage.Input, usage.Output, usage.Cached, usage.Known = out.PromptTokens, out.OutputTokens, out.CachedTokens, true
	} else if c.Kind != "" {
		out.Error = "provider returned no token usage"
		c.stop(errors.New(out.Error))
	}
	if len(parsed.Choices) == 0 {
		out.Error = "the server returned no choices"
		if c.Kind != "" {
			c.stop(errors.New(out.Error))
		}
		return out
	}
	m := parsed.Choices[0].Message
	out.Text, out.FinishReason, out.Reasoning = m.Content, parsed.Choices[0].FinishReason, m.ReasoningContent+m.Reasoning
	for _, tc := range m.ToolCalls {
		args := string(tc.Function.Arguments)
		var text string
		if json.Unmarshal(tc.Function.Arguments, &text) == nil { // OpenAI sends the arguments as a JSON string; some servers send the object itself
			args = text
		}
		out.ToolCalls = append(out.ToolCalls, ToolCall{ID: tc.ID, Name: tc.Function.Name, Arguments: args})
	}
	return out
}

// ApplyTemplate asks a llama.cpp-style server how it renders messages for the model (POST /apply-template). ok is false when the server
// does not expose that endpoint, which is normal for most engines and every cloud provider.
func (c *Client) ApplyTemplate(ctx context.Context, messages []map[string]interface{}, kwargs map[string]interface{}) (prompt string, ok bool) {
	if c.Kind != "" {
		return "", false
	}
	var out struct {
		Prompt string `json:"prompt"`
	}
	ok = c.queryModel(ctx, "", "/apply-template", map[string]interface{}{
		"messages": messages, "chat_template_kwargs": kwargs,
	}, &out)
	return out.Prompt, ok && out.Prompt != ""
}

// GetChatTemplate reads the chat template a llama.cpp-style server loaded with the model, with its BOS and EOS tokens (GET /props). ok is
// false when the server does not share it.
func (c *Client) GetChatTemplate(ctx context.Context) (template, bos, eos string, ok bool) {
	if c.Kind != "" {
		return "", "", "", false
	}
	var out struct {
		Template string `json:"chat_template"`
		BOS      string `json:"bos_token"`
		EOS      string `json:"eos_token"`
	}
	ok = c.queryModel(ctx, "", "/props", nil, &out)
	return out.Template, out.BOS, out.EOS, ok && out.Template != ""
}
