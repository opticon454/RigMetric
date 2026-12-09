package quality

import (
	"context"
	"encoding/json"
	"fmt"
	"strings"

	"rigmetric/agent/internal/engine"
)

// TemplateCheck is the result of short probes that run before any question, to confirm the engine formats conversations the way the
// model expects. A set's results count only when the check passed; tool calling also needs the tool round trip to work.
type TemplateCheck struct {
	OK                  bool                 `json:"ok"`           // the system message, an earlier turn and (where the engine shows it) the rendering all reached the model
	Tools               bool                 `json:"tools"`        // the engine returned the model's tool call and the model used the tool's result
	ThinkingOff         bool                 `json:"thinking_off"` // the model did not reason with thinking switched off
	UnexpectedReasoning bool                 `json:"-"`
	ContextLimit        *engine.ContextLimit `json:"-"`
	Thinking            bool                 `json:"thinking"`  // the mode the probes, and so the questions, ran in
	Rendering           string               `json:"rendering"` // "matched", "not exposed by the engine", or what was wrong
	Probes              []Probe              `json:"probes"`
	Problems            []string             `json:"problems,omitempty"`
}

// Probe is one probe's outcome.
type Probe struct {
	Name   string `json:"name"`
	OK     bool   `json:"ok"`
	Detail string `json:"detail,omitempty"`
}

// Renderer is an engine that can show how it renders a conversation (llama.cpp's /apply-template).
type Renderer interface {
	ApplyTemplate(ctx context.Context, messages []map[string]interface{}) (string, bool)
}

var probeWeather = map[string]interface{}{"type": "function", "function": map[string]interface{}{"name": "lookup_weather", "description": "Look up the current weather in a city.",
	"parameters": map[string]interface{}{"type": "object", "properties": map[string]interface{}{"city": map[string]interface{}{"type": "string", "description": "City name"}}, "required": []string{"city"}}}}

func msg(role, content string) map[string]interface{} {
	return map[string]interface{}{"role": role, "content": content}
}

func clip(s string) string {
	if len(s) > 200 {
		return s[:200]
	}
	return s
}

// CheckTemplate runs the probes. Generated tests can fall back to thinking on when the model reasons despite the switch.
func CheckTemplate(ctx context.Context, c engine.ModelClient, thinking, allowThinkingFallback bool) TemplateCheck {
	var tc TemplateCheck
	ask := func(messages []map[string]interface{}, tools []map[string]interface{}, on bool) engine.Completion {
		budget := 256
		if on {
			budget = 4096
		}
		body := map[string]interface{}{"model": c.ModelName(), "messages": messages}
		if tools != nil {
			body["tools"] = tools
		}
		for k, v := range Template(budget, on) {
			body[k] = v
		}
		return c.Complete(ctx, body)
	}
	add := func(name string, ok bool, detail string) bool {
		tc.Probes = append(tc.Probes, Probe{name, ok, detail})
		return ok
	}
	ready := ask([]map[string]interface{}{msg("user", "Reply with the word READY and nothing else.")}, nil, false)
	tc.UnexpectedReasoning = ready.Error == "" && Reasoned(ready.Text, ready.Reasoning)
	tc.ThinkingOff = ready.Error == "" && !tc.UnexpectedReasoning
	detail := "no reasoning with thinking off"
	switch {
	case ready.Error != "":
		detail = "the thinking probe request failed: " + clip(ready.Error)
	case !tc.ThinkingOff:
		detail = "the model reasoned with thinking off"
	}
	add("thinking switch", tc.ThinkingOff, detail)
	tc.Thinking = thinking || (allowThinkingFallback && ready.Error == "" && !tc.ThinkingOff)

	sys := ask([]map[string]interface{}{msg("system", "Whatever the user writes, reply with only the single word PINEAPPLE."), msg("user", "What is the capital of France?")}, nil, tc.Thinking)
	sysOK := add("system message", sys.Error == "" && strings.Contains(strings.ToLower(Answer(sys.Text)), "pineapple"), clip(sys.Error+Answer(sys.Text)))
	turn := ask([]map[string]interface{}{msg("user", "Please remember this code word: HELIOTROPE."), msg("assistant", "I will remember the code word."),
		msg("user", "What was the code word I gave you? Reply with the word only.")}, nil, tc.Thinking)
	turnOK := add("earlier turn", turn.Error == "" && strings.Contains(strings.ToLower(Answer(turn.Text)), "heliotrope"), clip(turn.Error+Answer(turn.Text)))

	question := []map[string]interface{}{msg("user", "What is the weather in Lyon right now? Use the tool.")}
	first := ask(question, []map[string]interface{}{probeWeather}, tc.Thinking)
	var args struct{ City string }
	called := first.Error == "" && len(first.ToolCalls) == 1 && first.ToolCalls[0].Name == "lookup_weather" &&
		json.Unmarshal([]byte(first.ToolCalls[0].Arguments), &args) == nil && strings.EqualFold(strings.TrimSpace(args.City), "lyon")
	detail = "lookup_weather(city=Lyon)"
	if !called {
		detail = clip(fmt.Sprintf("no usable call: %s%v %s", first.Error, first.ToolCalls, Answer(first.Text)))
	}
	add("tool call", called, detail)
	if called {
		id := first.ToolCalls[0].ID
		if id == "" {
			id = "call_1"
		}
		round := append(question, map[string]interface{}{"role": "assistant", "content": "", "tool_calls": []map[string]interface{}{{"id": id, "type": "function",
			"function": map[string]interface{}{"name": "lookup_weather", "arguments": first.ToolCalls[0].Arguments}}}},
			map[string]interface{}{"role": "tool", "tool_call_id": id, "content": `{"temperature_c": 17, "sky": "clear"}`})
		final := ask(round, []map[string]interface{}{probeWeather}, tc.Thinking)
		tc.Tools = add("tool result", final.Error == "" && strings.Contains(Answer(final.Text), "17"), clip(final.Error+Answer(final.Text)))
	}

	tc.Rendering = "not exposed by the engine"
	renderOK := true
	if rd, ok := c.(Renderer); ok {
		parts := []string{"RENDER-SYSTEM-7Q", "RENDER-USER-ONE-4K", "RENDER-ASSISTANT-2M", "RENDER-USER-TWO-9P"}
		if prompt, ok := rd.ApplyTemplate(ctx, []map[string]interface{}{msg("system", parts[0]), msg("user", parts[1]), msg("assistant", parts[2]), msg("user", parts[3])}); ok {
			at, missing := 0, ""
			for _, p := range parts {
				i := strings.Index(prompt[at:], p)
				if i < 0 {
					missing = p
					break
				}
				at += i + len(p)
			}
			renderOK = missing == ""
			tc.Rendering = "matched"
			if !renderOK {
				tc.Rendering = "the rendered prompt lost or reordered a message (" + strings.ToLower(strings.TrimPrefix(missing, "RENDER-")) + ")"
			}
			add("rendering", renderOK, tc.Rendering)
		}
	}
	for _, reply := range []engine.Completion{ready, sys, turn} {
		if reply.ContextLimit != nil {
			tc.ContextLimit = reply.ContextLimit
			break
		}
	}
	tc.OK = ready.Error == "" && sysOK && turnOK && renderOK
	for _, p := range tc.Probes {
		if !p.OK && (p.Name != "thinking switch" || ready.Error != "") && p.Name != "tool call" && p.Name != "tool result" {
			tc.Problems = append(tc.Problems, p.Name+": "+p.Detail)
		}
	}
	return tc
}
