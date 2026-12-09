package engine

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"net/url"
	"regexp"
	"strconv"
	"strings"
	"time"
)

// ContextLimit is a prompt rejection. Zero means the engine omitted that count.
type ContextLimit struct {
	Available int
	Required  int
}

func (l ContextLimit) Reason() string {
	switch {
	case l.Available > 0 && l.Required > l.Available:
		return fmt.Sprintf("the model's context (%d tokens) is smaller than the %d this test needs", l.Available, l.Required)
	case l.Available > 0:
		return fmt.Sprintf("the test prompt exceeds the model's context (%d tokens)", l.Available)
	default:
		return "the engine rejected the test prompt because it exceeds the model's context"
	}
}

var (
	contextPattern  = regexp.MustCompile(`(?i)(?:available context size\s*\(|(?:maximum|max) context (?:length|size)(?: is| of|:)?\s*|context length is only\s*)([0-9]+)`)
	requiredPattern = regexp.MustCompile(`(?i)(?:request\s*\(|(?:you requested|your request has|your messages resulted in)\s*)([0-9]+)`)
)

func parseContextLimit(raw []byte) *ContextLimit {
	var envelope struct {
		Error struct {
			Type    string `json:"type"`
			Code    string `json:"code"`
			Message string `json:"message"`
			Context int    `json:"n_ctx"`
			Prompt  int    `json:"n_prompt_tokens"`
		} `json:"error"`
	}
	// Some engines use a numeric error code and some return a plain-text rejection.
	_ = json.Unmarshal(raw, &envelope)
	e := envelope.Error
	message := e.Message
	if message == "" {
		message = string(raw)
	}
	lower := strings.ToLower(message)
	if e.Type != "exceed_context_size_error" && e.Code != "context_length_exceeded" &&
		!strings.Contains(lower, "exceeds the available context size") &&
		!strings.Contains(lower, "maximum context length") &&
		!strings.Contains(lower, "context length is only") &&
		!strings.Contains(lower, "context length exceeded") {
		return nil
	}
	limit := ContextLimit{Available: e.Context, Required: e.Prompt}
	if limit.Available == 0 {
		if match := contextPattern.FindStringSubmatch(message); match != nil {
			limit.Available, _ = strconv.Atoi(match[1])
		}
	}
	if limit.Required == 0 {
		if match := requiredPattern.FindStringSubmatch(message); match != nil {
			limit.Required, _ = strconv.Atoi(match[1])
		}
	}
	return &limit
}

// GetContextLimit reads the active slot or the selected model's serving limit.
func (c *Client) GetContextLimit(ctx context.Context, engineName string) int {
	if c.Kind != "" {
		return 0
	}
	if engineName == "llama.cpp" || engineName == "llama-swap" {
		var props struct {
			Settings struct {
				Context int `json:"n_ctx"`
			} `json:"default_generation_settings"`
		}
		if c.queryModel(ctx, engineName, "/props", nil, &props) {
			return props.Settings.Context
		}
	}
	var models struct {
		Data []struct {
			ID      string `json:"id"`
			Context int    `json:"max_model_len"`
		} `json:"data"`
	}
	if c.queryModel(ctx, engineName, "/v1/models", nil, &models) {
		for _, model := range models.Data {
			if model.ID == c.Model || (c.Model == "" && len(models.Data) == 1) {
				return model.Context
			}
		}
	}
	return 0
}

// GetPromptTokens counts the rendered tokens without generating an answer.
func (c *Client) GetPromptTokens(ctx context.Context, engineName string, body map[string]interface{}) int {
	if c.Kind != "" {
		return 0
	}
	switch engineName {
	case "llama.cpp", "llama-swap":
		var rendered struct {
			Prompt string `json:"prompt"`
		}
		var tokens struct {
			IDs []int `json:"tokens"`
		}
		if c.queryModel(ctx, engineName, "/apply-template", body, &rendered) && rendered.Prompt != "" &&
			c.queryModel(ctx, engineName, "/tokenize", map[string]interface{}{"content": rendered.Prompt, "add_special": true}, &tokens) {
			return len(tokens.IDs)
		}
	case "vllm":
		var tokens struct {
			Count int `json:"count"`
		}
		if c.queryModel(ctx, engineName, "/tokenize", body, &tokens) {
			return tokens.Count
		}
	}
	return 0
}

func (c *Client) queryModel(ctx context.Context, engineName, path string, body map[string]interface{}, out interface{}) bool {
	u, err := url.Parse(c.BaseURL)
	if err != nil || u.Host == "" || (u.Scheme != "http" && u.Scheme != "https") {
		return false
	}
	u.Path = strings.TrimSuffix(strings.TrimRight(u.Path, "/"), "/v1")
	if engineName == "llama-swap" {
		u.RawPath = u.EscapedPath() + "/upstream/" + url.PathEscape(c.Model) + path
		u.Path += "/upstream/" + c.Model + path
	} else {
		u.Path += path
	}
	method := http.MethodGet
	var payload []byte
	if body != nil {
		method = http.MethodPost
		payload, err = json.Marshal(body)
		if err != nil {
			return false
		}
	}
	req, err := http.NewRequestWithContext(ctx, method, u.String(), bytes.NewReader(payload))
	if err != nil {
		return false
	}
	for k, v := range c.Headers {
		req.Header.Set(k, v)
	}
	req.Header.Set("Content-Type", "application/json")
	if c.APIKey != "" {
		req.Header.Set("Authorization", "Bearer "+c.APIKey)
	}
	client := http.Client{Timeout: 30 * time.Second}
	if c.HTTP != nil {
		client = *c.HTTP
		if client.Timeout <= 0 {
			client.Timeout = 30 * time.Second
		}
	}
	client.CheckRedirect = func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }
	resp, err := client.Do(req)
	if err != nil {
		return false
	}
	defer resp.Body.Close()
	return resp.StatusCode == http.StatusOK && json.NewDecoder(io.LimitReader(resp.Body, 8<<20)).Decode(out) == nil
}
