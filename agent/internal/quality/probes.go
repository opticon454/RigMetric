package quality

import (
	"context"
	_ "embed"
	"encoding/json"
	"fmt"
	"strconv"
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
	Rendering           string               `json:"rendering"` // "matched the official template", a note on what could not be checked, or what was wrong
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
	ApplyTemplate(ctx context.Context, messages []map[string]interface{}, kwargs map[string]interface{}) (string, bool)
}

// TemplateSource is an engine that shares the chat template it loaded with the model (llama.cpp's /props).
type TemplateSource interface {
	GetChatTemplate(ctx context.Context) (template, bos, eos string, ok bool)
}

//go:embed grader/Invoke-ChatTemplate.py
var chatTemplateRenderer string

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

// Some engines leave the opening think tag in the prompt and return only the closing tag in the reply.
func probeReply(reply engine.Completion) engine.Completion {
	if !strings.HasPrefix(strings.TrimSpace(reply.Text), "<think>") {
		if reasoning, answer, ok := strings.Cut("\n"+reply.Text, "\n</think>"); ok {
			reply.Reasoning += reasoning
			reply.Text = strings.TrimLeft(answer, " \t\r\n")
		}
	}
	return reply
}

func probeWord(reply engine.Completion, word string) bool {
	const framing = " \t\r\n.\"'`*"
	answer := strings.TrimSpace(Answer(reply.Text))
	answer = strings.TrimSpace(strings.TrimSuffix(strings.TrimPrefix(answer, "<nothink>"), "</nothink>"))
	answer = strings.Trim(answer, framing)
	for _, prefix := range []string{"the code word is ", "the code word was ", "my name is ", "answer:", "solution:"} {
		if strings.HasPrefix(strings.ToLower(answer), prefix) {
			answer = strings.Trim(answer[len(prefix):], framing)
			break
		}
	}
	if rest, ok := strings.CutPrefix(answer, `\boxed{`); ok {
		if boxed, ok := strings.CutSuffix(rest, "}"); ok {
			answer = boxed
		}
	}
	return reply.Error == "" && reply.FinishReason != "length" && strings.EqualFold(answer, word)
}

// CheckTemplate runs the probes. Generated tests can fall back to thinking on when the model reasons despite the switch.
// g is the sandbox for rendering the official chat template; without it (nil, or no Docker) only the message order is checked.
func CheckTemplate(ctx context.Context, c engine.ModelClient, g Grader, thinking, allowThinkingFallback bool) TemplateCheck {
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
		reply := c.Complete(ctx, body)
		if !on && reply.Error == "" && reply.FinishReason == "length" {
			body["max_tokens"] = 4096
			reply = c.Complete(ctx, body)
		}
		return probeReply(reply)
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
	tc.ContextLimit = ready.ContextLimit

	checkRendering := func() bool {
		tc.Rendering = "not exposed by the engine"
		rd, ok := c.(Renderer)
		if !ok {
			return true
		}
		parts := []string{"RENDER-SYSTEM-7Q", "RENDER-USER-ONE-4K", "RENDER-ASSISTANT-2M", "RENDER-USER-TWO-9P"}
		conversation := []map[string]interface{}{msg("system", parts[0]), msg("user", parts[1]), msg("assistant", parts[2]), msg("user", parts[3])}
		kwargs := Template(256, tc.Thinking)["chat_template_kwargs"].(map[string]interface{})
		if prompt, ok := rd.ApplyTemplate(ctx, conversation, kwargs); ok {
			renderOK := true
			at := 0
			for _, p := range parts {
				i := strings.Index(prompt[at:], p)
				if i < 0 {
					tc.Rendering = "the rendered prompt lost or reordered a message (" + strings.ToLower(strings.TrimPrefix(p, "RENDER-")) + ")"
					renderOK = false
					break
				}
				at += i + len(p)
			}
			if renderOK {
				tc.Rendering, renderOK = officialRendering(ctx, c, g, conversation, kwargs, prompt)
			}
			if !add("rendering", renderOK, tc.Rendering) {
				tc.Problems = []string{"rendering: " + tc.Rendering}
				return false
			}
		}
		return true
	}
	if !checkRendering() {
		return tc
	}

	systemMessages := []map[string]interface{}{msg("system", "Whatever the user writes, reply with only the single word PINEAPPLE."), msg("user", "What is the capital of France?")}
	turnMessages := []map[string]interface{}{msg("user", "Please remember this code word: HELIOTROPE."), msg("assistant", "I will remember the code word."),
		msg("user", "What was the code word I gave you? Reply with the word only.")}
	systemControl := []map[string]interface{}{msg("system", "Your name for this conversation is Pineapple. When asked your name, write only Pineapple."),
		msg("user", "What is your name? Reply with your name only.")}
	turnControl := []map[string]interface{}{msg("user", "Remember this code word: ORANGE."), msg("assistant", "OK."),
		msg("user", "What was the code word? Reply with that word only.")}
	checkWord := func(messages, control []map[string]interface{}, word, marker string, on bool) (reply engine.Completion, passed, reasoned bool) {
		reply = ask(messages, nil, on)
		passed, reasoned = probeWord(reply, word), Reasoned(reply.Text, reply.Reasoning)
		if passed || reply.Error != "" || reply.ContextLimit != nil {
			return
		}
		fallback := ask(control, nil, on)
		reasoned = reasoned || Reasoned(fallback.Text, fallback.Reasoning)
		if probeWord(fallback, marker) {
			reply, passed = fallback, true
		}
		return
	}
	sys, sysOK, sysReasoned := checkWord(systemMessages, systemControl, "PINEAPPLE", "PINEAPPLE", tc.Thinking)
	turn, turnOK, turnReasoned := checkWord(turnMessages, turnControl, "HELIOTROPE", "ORANGE", tc.Thinking)
	if !tc.Thinking && (sysReasoned || turnReasoned) {
		tc.UnexpectedReasoning, tc.ThinkingOff = true, false
		if ready.Error == "" {
			tc.Probes[0] = Probe{"thinking switch", false, "the model reasoned with thinking off"}
			if allowThinkingFallback {
				tc.Thinking = true
				tc.Probes = tc.Probes[:1]
				if !checkRendering() {
					return tc
				}
				sys, sysOK, _ = checkWord(systemMessages, systemControl, "PINEAPPLE", "PINEAPPLE", true)
				turn, turnOK, _ = checkWord(turnMessages, turnControl, "HELIOTROPE", "ORANGE", true)
			}
		}
	}
	add("system message", sysOK, clip(sys.Error+Answer(sys.Text)))
	add("earlier turn", turnOK, clip(turn.Error+Answer(turn.Text)))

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

	for _, reply := range []engine.Completion{ready, sys, turn} {
		if reply.ContextLimit != nil {
			tc.ContextLimit = reply.ContextLimit
			break
		}
	}
	tc.OK = ready.Error == "" && sysOK && turnOK
	for _, p := range tc.Probes {
		if !p.OK && (p.Name != "thinking switch" || ready.Error != "") && p.Name != "tool call" && p.Name != "tool result" {
			tc.Problems = append(tc.Problems, p.Name+": "+p.Detail)
		}
	}
	return tc
}

// officialRendering compares the engine's rendered prompt with the model's official chat template, rendered in the sandbox the way Hugging
// Face transformers renders it. It fails only on a real difference: a template or sandbox that is unavailable is noted, not failed.
func officialRendering(ctx context.Context, c engine.ModelClient, g Grader, messages []map[string]interface{}, kwargs map[string]interface{}, prompt string) (string, bool) {
	const unchecked = "messages in order; official template not checked: "
	src, isSource := c.(TemplateSource)
	scorer, isScorer := g.(publicGrader)
	if !isSource || !isScorer {
		return unchecked + "it needs the model's template from the engine and the Docker sandbox", true
	}
	tmpl, bos, eos, ok := src.GetChatTemplate(ctx)
	if !ok {
		return unchecked + "the engine did not share the model's chat template", true
	}
	payload, err := json.Marshal(map[string]interface{}{
		"template": tmpl, "bos": bos, "eos": eos, "messages": messages,
		"chat_template_kwargs": kwargs, "engine_prompt": prompt,
	})
	if err != nil {
		return unchecked + err.Error(), true
	}
	var out struct {
		Prompt      string `json:"prompt"`
		Error       string `json:"error"`
		Rejected    bool   `json:"rejected"`
		DateMatched bool   `json:"date_matched"`
	}
	if err = scorer.RunOfficial(ctx, chatTemplateRenderer, payload, &out); err != nil {
		return unchecked + clip(err.Error()), true
	}
	if out.Error != "" {
		// A template that refuses the probe conversation (for example a system message) cannot be compared on it.
		return unchecked + "the official template could not render the probe conversation: " + clip(out.Error), true
	}
	// Engines add BOS and EOS when tokenising, so their rendered prompt may leave them out.
	trim := func(s string) string {
		if bos != "" {
			s = strings.TrimPrefix(s, bos)
		}
		if eos != "" {
			s = strings.TrimSuffix(s, eos)
		}
		return s
	}
	want, got := trim(out.Prompt), trim(prompt)
	if want == got {
		return "matched the official template", true
	}
	if out.DateMatched {
		return "matched the official template using the engine's calendar date", true
	}
	i := 0
	for i < len(want) && i < len(got) && want[i] == got[i] {
		i++
	}
	snip := func(s string) string { return strconv.Quote(s[i:min(len(s), i+40)]) }
	return fmt.Sprintf("differs from the official template at character %d: expected %s, the engine rendered %s", i, snip(want), snip(got)), false
}
