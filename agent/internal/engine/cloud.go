package engine

import (
	"bufio"
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/url"
	"strconv"
	"strings"
	"time"
)

// Usage is provider-reported billing usage. Input includes cached input; reasoning is already included in output.
type Usage struct {
	Input     int     `json:"input_tokens"`
	Output    int     `json:"output_tokens"`
	Cached    int     `json:"cached_tokens"`
	Known     bool    `json:"known"`
	Status    int     `json:"status_code"`
	LatencyMs float64 `json:"latency_ms"`
}

// ModelClient is the small interface shared by the speed and built-in quality tests.
type ModelClient interface {
	Measure(context.Context, Request, int, string) Sample
	Complete(context.Context, map[string]interface{}) Completion
	Err() error
	ModelName() string
}

type requestStartKey struct{}

type HTTPError struct {
	Code         int
	Message      string
	ContextLimit *ContextLimit
}

func (e *HTTPError) Error() string { return e.Message }

var ErrBudget = errors.New("stopped by budget")

var errUnknownUsage = errors.New("provider returned no complete token usage")

func (c *Client) Err() error {
	c.mu.Lock()
	defer c.mu.Unlock()
	return c.fatal
}

func (c *Client) stop(err error) {
	c.mu.Lock()
	defer c.mu.Unlock()
	if c.fatal == nil {
		c.fatal = err
	}
}

func (c *Client) acquire(ctx context.Context) error {
	c.once.Do(func() {
		if c.Concurrency > 0 {
			c.slots = make(chan struct{}, c.Concurrency)
		}
	})
	if c.slots != nil {
		select {
		case c.slots <- struct{}{}:
		case <-ctx.Done():
			return ctx.Err()
		}
	}
	if err := c.Err(); err != nil {
		c.release()
		return err
	}
	return nil
}
func (c *Client) release() {
	if c.slots != nil {
		<-c.slots
	}
}

func (c *Client) prepare(body map[string]interface{}) (string, map[string]interface{}, error) {
	u, err := url.Parse(c.BaseURL)
	if err != nil || u.Host == "" || (u.Scheme != "http" && u.Scheme != "https") {
		return "", nil, errors.New("the engine URL must use HTTP or HTTPS")
	}
	out := make(map[string]interface{}, len(body))
	for k, v := range body {
		out[k] = v
	}
	if c.Kind != "" {
		delete(out, "chat_template_kwargs")
		delete(out, "top_k")
		if out["reasoning_effort"] == "none" {
			delete(out, "reasoning_effort")
		}
	}
	switch c.Kind {
	case "", "openai":
		u.Path = strings.TrimSuffix(strings.TrimRight(u.Path, "/"), "/v1") + "/v1/chat/completions"
	case "azure-openai":
		if !strings.HasSuffix(u.Path, "/chat/completions") {
			u.Path = strings.TrimRight(u.Path, "/") + "/chat/completions"
		}
		if u.Query().Get("api-version") == "" {
			return "", nil, errors.New("Azure needs an api-version query")
		}
	case "anthropic":
		delete(out, "presence_penalty")
		delete(out, "reasoning_effort")
		delete(out, "top_p")
		u.Path = strings.TrimSuffix(strings.TrimRight(u.Path, "/"), "/v1") + "/v1/messages"
		delete(out, "stream_options")
		delete(out, "seed")
		if v, ok := out["stop"]; ok {
			out["stop_sequences"] = v
		}
		delete(out, "stop")
		raw, _ := json.Marshal(body["messages"])
		var messages []map[string]interface{}
		if json.Unmarshal(raw, &messages) != nil {
			return "", nil, errors.New("messages must be a list")
		}
		var system []string
		var conversation []map[string]interface{}
		for _, m := range messages {
			if m["role"] == "system" {
				if text, ok := m["content"].(string); ok {
					system = append(system, text)
				}
			} else {
				conversation = append(conversation, m)
			}
		}
		out["messages"] = conversation
		if len(system) > 0 {
			out["system"] = strings.Join(system, "\n")
		}
		if out["max_tokens"] == nil {
			out["max_tokens"] = 1024
		}
	case "openai-responses":
		delete(out, "presence_penalty")
		delete(out, "reasoning_effort")
		u.Path = strings.TrimSuffix(strings.TrimRight(u.Path, "/"), "/v1") + "/v1/responses"
		out["input"] = out["messages"]
		out["max_output_tokens"] = out["max_tokens"]
		delete(out, "messages")
		delete(out, "max_tokens")
		delete(out, "stream_options")
		delete(out, "seed")
		delete(out, "stop")
		out["store"] = false
	default:
		return "", nil, fmt.Errorf("unsupported engine kind %q", c.Kind)
	}
	return u.String(), out, nil
}

// do retries only explicit HTTP throttling and server failures. It never follows redirects with a key.
func (c *Client) do(ctx context.Context, body map[string]interface{}) (*http.Response, string, error) {
	endpoint, prepared, err := c.prepare(body)
	if err != nil {
		return nil, "", err
	}
	payload, err := json.Marshal(prepared)
	if err != nil {
		return nil, "", errors.New("the request body is not valid JSON")
	}
	for attempt := 0; attempt < 4; attempt++ {
		if err := c.Err(); err != nil {
			return nil, "", err
		}
		id := ""
		if c.Before != nil {
			id, err = c.Before(ctx, prepared)
			if err != nil {
				if id != "" && c.After != nil {
					c.After(ctx, id, Usage{Known: true})
				}
				c.stop(err)
				return nil, "", err
			}
		}
		req, err := http.NewRequestWithContext(ctx, http.MethodPost, endpoint, bytes.NewReader(payload))
		if err != nil {
			return nil, id, errors.New("could not build the provider request")
		}
		req.Header.Set("Content-Type", "application/json")
		for k, v := range c.Headers {
			req.Header.Set(k, v)
		}
		switch c.Kind {
		case "anthropic":
			req.Header.Set("x-api-key", c.APIKey)
			if req.Header.Get("anthropic-version") == "" {
				req.Header.Set("anthropic-version", "2023-06-01")
			}
		case "azure-openai":
			req.Header.Set("api-key", c.APIKey)
		default:
			if c.APIKey != "" {
				req.Header.Set("Authorization", "Bearer "+c.APIKey)
			}
		}
		client := http.Client{}
		if c.HTTP != nil {
			client = *c.HTTP
		}
		client.CheckRedirect = func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }
		start := time.Now()
		req = req.WithContext(context.WithValue(req.Context(), requestStartKey{}, start))
		resp, err := client.Do(req)
		if err != nil {
			if c.After != nil {
				c.After(ctx, id, Usage{LatencyMs: ms(time.Since(start))})
			}
			requestErr := errors.New("provider request failed; check connectivity or the request timeout")
			if c.Kind != "" && ctx.Err() == nil {
				c.stop(requestErr)
			}
			return nil, "", requestErr
		}
		if resp.StatusCode >= 200 && resp.StatusCode < 300 {
			return resp, id, nil
		}
		status := resp.StatusCode
		raw, _ := io.ReadAll(io.LimitReader(resp.Body, 4096))
		resp.Body.Close()
		if c.After != nil {
			c.After(ctx, id, Usage{Status: status, Known: status >= 400 && status < 500, LatencyMs: ms(time.Since(start))})
		}
		if status == 401 || status == 403 {
			err = &HTTPError{Code: status, Message: fmt.Sprintf("credentials rejected (HTTP %d); the job was stopped", status)}
			c.stop(err)
			return nil, "", err
		}
		if (status != 429 && status < 500) || attempt == 3 {
			httpErr := &HTTPError{Code: status, Message: fmt.Sprintf("provider returned HTTP %d", status)}
			if status == http.StatusBadRequest {
				httpErr.ContextLimit = parseContextLimit(raw)
			}
			return nil, "", httpErr
		}
		delay := time.Second * time.Duration(1<<attempt)
		if retry := resp.Header.Get("Retry-After"); retry != "" {
			if seconds, e := strconv.Atoi(retry); e == nil && seconds >= 0 {
				delay = max(delay, time.Duration(seconds)*time.Second)
			} else if date, e := http.ParseTime(retry); e == nil {
				delay = max(delay, time.Until(date))
			}
		}
		select {
		case <-time.After(delay):
		case <-ctx.Done():
			return nil, "", ctx.Err()
		}
	}
	return nil, "", errors.New("provider retries exhausted")
}

func (c *Client) decode(data []byte) (chunk, bool, error) {
	var ch chunk
	if string(data) == "[DONE]" {
		return ch, true, nil
	}
	if c.Kind == "" || c.Kind == "openai" || c.Kind == "azure-openai" {
		if err := json.Unmarshal(data, &ch); err != nil {
			return ch, false, errors.New("invalid JSON in provider stream")
		}
		var event struct {
			Error json.RawMessage `json:"error"`
		}
		json.Unmarshal(data, &event)
		if len(event.Error) > 0 && string(event.Error) != "null" {
			return ch, false, errors.New("provider reported a stream error")
		}
		return ch, false, nil
	}
	var event struct {
		Type    string          `json:"type"`
		Delta   json.RawMessage `json:"delta"`
		Usage   *billingUsage   `json:"usage"`
		Message struct {
			Usage *billingUsage `json:"usage"`
		} `json:"message"`
		Response struct {
			Usage *billingUsage `json:"usage"`
		} `json:"response"`
	}
	if err := json.Unmarshal(data, &event); err != nil {
		return ch, false, errors.New("invalid JSON in provider stream")
	}
	var text, reasoning string
	switch event.Type {
	case "error", "response.failed":
		return ch, false, errors.New("provider reported a stream error")
	case "message_start":
		ch.Usage = event.Message.Usage.chat(true)
	case "message_delta":
		ch.Usage = event.Usage.chat(true)
	case "content_block_delta":
		var delta struct {
			Text     string `json:"text"`
			Thinking string `json:"thinking"`
		}
		json.Unmarshal(event.Delta, &delta)
		text, reasoning = delta.Text, delta.Thinking
	case "message_stop":
		return ch, true, nil
	case "response.output_text.delta":
		json.Unmarshal(event.Delta, &text)
	case "response.reasoning_text.delta", "response.reasoning_summary_text.delta":
		json.Unmarshal(event.Delta, &reasoning)
	case "response.completed", "response.incomplete":
		ch.Usage = event.Response.Usage.chat(false)
		return ch, true, nil
	}
	if text != "" || reasoning != "" {
		ch.Choices = append(ch.Choices, choice{})
		ch.Choices[0].Delta.Content = text
		ch.Choices[0].Delta.ReasoningContent = reasoning
	}
	return ch, false, nil
}

type billingUsage struct {
	Input        *int `json:"input_tokens"`
	Output       *int `json:"output_tokens"`
	CacheRead    int  `json:"cache_read_input_tokens"`
	CacheWrite   int  `json:"cache_creation_input_tokens"`
	InputDetails struct {
		Cached int `json:"cached_tokens"`
	} `json:"input_tokens_details"`
}

func (u *billingUsage) chat(anthropic bool) *chatUsage {
	if u == nil {
		return nil
	}
	out := &chatUsage{PromptTokens: -1, CompletionTokens: -1}
	if u.Input != nil {
		out.PromptTokens = *u.Input
	}
	if u.Output != nil {
		out.CompletionTokens = *u.Output
	}
	out.PromptDetails.Cached = u.InputDetails.Cached
	if anthropic {
		if out.PromptTokens >= 0 {
			out.PromptTokens += u.CacheRead + u.CacheWrite
		}
		out.PromptDetails.Cached = u.CacheRead
	}
	return out
}

func (c *Client) completeOther(raw []byte) (Completion, Usage) {
	out := Completion{}
	usage := Usage{Status: 200}
	var parsed struct {
		Content []struct {
			Text string `json:"text"`
		} `json:"content"`
		Output []struct {
			Content []struct {
				Text string `json:"text"`
			} `json:"content"`
		} `json:"output"`
		Usage      *billingUsage `json:"usage"`
		StopReason string        `json:"stop_reason"`
		Status     string        `json:"status"`
	}
	if json.Unmarshal(raw, &parsed) != nil {
		out.Error = "invalid provider response"
		return out, usage
	}
	u := parsed.Usage.chat(c.Kind == "anthropic")
	if u == nil || u.PromptTokens < 0 || u.CompletionTokens < 0 {
		out.Error = "provider returned no token usage"
		c.stop(errors.New(out.Error))
		return out, usage
	}
	out.PromptTokens, out.OutputTokens, out.CachedTokens = u.PromptTokens, u.CompletionTokens, u.PromptDetails.Cached
	usage.Input, usage.Output, usage.Cached, usage.Known = out.PromptTokens, out.OutputTokens, out.CachedTokens, true
	for _, b := range parsed.Content {
		out.Text += b.Text
	}
	for _, item := range parsed.Output {
		for _, b := range item.Content {
			out.Text += b.Text
		}
	}
	out.FinishReason = "stop"
	if parsed.StopReason == "max_tokens" || parsed.Status == "incomplete" {
		out.FinishReason = "length"
	}
	if parsed.Status == "failed" {
		out.Error = "provider response failed"
	}
	return out, usage
}

func (c *Client) ModelName() string { return c.Model }

func nextSSE(scanner *bufio.Scanner) (string, bool) {
	var data []string
	for scanner.Scan() {
		line := scanner.Text()
		if line == "" && len(data) > 0 {
			return strings.Join(data, "\n"), true
		}
		if strings.HasPrefix(line, "data:") {
			data = append(data, strings.TrimPrefix(strings.TrimPrefix(line, "data:"), " "))
		}
	}
	if len(data) > 0 {
		return strings.Join(data, "\n"), true
	}
	return "", false
}
