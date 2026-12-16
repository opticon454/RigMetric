package quality

import (
	"context"
	"encoding/json"
	"os/exec"
	"strings"
	"testing"

	"rigmetric/agent/internal/engine"
)

type templateClient struct {
	engine.ModelClient
	template, bos, eos string
}

func (c templateClient) GetChatTemplate(context.Context) (string, string, string, bool) {
	return c.template, c.bos, c.eos, c.template != ""
}

// fakeSandbox answers RunOfficial with a fixed result, standing in for the Docker sandbox.
type fakeSandbox struct{ result string }

func (fakeSandbox) Run(context.Context, string) (bool, error) { return true, nil }
func (s fakeSandbox) RunOfficial(_ context.Context, _ string, _ []byte, out interface{}) error {
	return json.Unmarshal([]byte(s.result), out)
}

var probeConversation = []map[string]interface{}{msg("system", "S"), msg("user", "U")}

type modeClient struct {
	templateClient
	t          *testing.T
	reasons    bool
	want       bool
	dropTurn   bool
	rawThought bool
	inferences int
	modes      []bool
}

func (c *modeClient) ModelName() string { return "test" }
func (c *modeClient) Complete(_ context.Context, body map[string]interface{}) engine.Completion {
	c.inferences++
	if c.inferences == 1 {
		if body["chat_template_kwargs"].(map[string]interface{})["enable_thinking"] != false {
			c.t.Fatal("the first probe must request thinking off")
		}
		if c.reasons {
			return engine.Completion{Text: "READY", Reasoning: "Thinking"}
		}
		return engine.Completion{Text: "READY"}
	}
	on := body["chat_template_kwargs"].(map[string]interface{})["enable_thinking"].(bool)
	if !c.rawThought && on != c.want {
		c.t.Fatal("completion used a different thinking mode from the render probe")
	}
	messages := body["messages"].([]map[string]interface{})
	switch messages[0]["role"] {
	case "system":
		if c.rawThought {
			if budget := body["max_tokens"]; !on && budget == 256 {
				return engine.Completion{Text: "I was asked to say PINEAPPLE.", FinishReason: "length"}
			}
			return engine.Completion{Text: "I should follow the system instruction.\n</think>\nPINEAPPLE"}
		}
		return engine.Completion{Text: "PINEAPPLE"}
	case "user":
		return engine.Completion{Text: "HELIOTROPE"}
	}
	return engine.Completion{}
}

func (c *modeClient) ApplyTemplate(_ context.Context, messages []map[string]interface{}, kwargs map[string]interface{}) (string, bool) {
	on := kwargs["enable_thinking"].(bool)
	c.modes = append(c.modes, on)
	if !c.rawThought && on != c.want {
		c.t.Fatalf("engine render used kwargs %v", kwargs)
	}
	var prompt strings.Builder
	for i, message := range messages {
		if i != 2 || !c.dropTurn {
			prompt.WriteString(message["content"].(string))
		}
	}
	return prompt.String(), true
}

func TestTemplateProbeRetriesUnsplitReasoningAndChecksFinalAnswer(t *testing.T) {
	client := &modeClient{t: t, rawThought: true}
	result := CheckTemplate(context.Background(), client, nil, false, true)
	if !result.OK || !result.Thinking || result.ThinkingOff || !result.UnexpectedReasoning ||
		len(client.modes) != 2 || client.modes[0] || !client.modes[1] {
		t.Fatalf("expected thinking-on fallback after the short system reply: %+v, renders %v", result, client.modes)
	}
	if result := CheckTemplate(context.Background(), &modeClient{t: t, rawThought: true}, nil, false, false); result.Thinking || !result.UnexpectedReasoning {
		t.Fatalf("public benchmarks must report unexpected reasoning without switching mode: %+v", result)
	}
	reply := probeReply(engine.Completion{Text: "The instructions mention PINEAPPLE.\n</think>\nParis."})
	if probeWord(reply, "PINEAPPLE") || !Reasoned(reply.Text, reply.Reasoning) {
		t.Fatalf("reasoning text must not satisfy the system-message probe: %+v", reply)
	}
}

type controlClient struct {
	engine.ModelClient
	recall string
}

func (c controlClient) ModelName() string { return "test" }
func (c controlClient) Complete(_ context.Context, body map[string]interface{}) engine.Completion {
	messages := body["messages"].([]map[string]interface{})
	first := messages[0]["content"].(string)
	switch {
	case strings.Contains(first, "READY"):
		return engine.Completion{Text: "READY"}
	case strings.Contains(first, "Your name for this conversation"):
		return engine.Completion{Text: "<nothink>My name is Pineapple."}
	case messages[0]["role"] == "system":
		return engine.Completion{Text: "Paris."}
	case strings.Contains(first, "ORANGE"):
		return engine.Completion{Text: c.recall}
	default:
		return engine.Completion{Text: "HALIE"}
	}
}

func TestTemplateProbeControlsCheckTheFinalAnswer(t *testing.T) {
	for _, test := range []struct {
		name, recall      string
		passed, reasoning bool
	}{
		{"wrapped answer", `The code word is \boxed{ORANGE}.`, true, false},
		{"answer after reasoning", "<think>I should recall the word.</think>\nAnswer: ORANGE", true, true},
		{"word only in reasoning", "<think>The previous word is ORANGE.</think>\nLEMON", false, true},
		{"more than one answer", "ORANGE or LEMON", false, false},
	} {
		t.Run(test.name, func(t *testing.T) {
			result := CheckTemplate(context.Background(), controlClient{recall: test.recall}, nil, false, true)
			if result.OK != test.passed || result.Thinking != test.reasoning || result.Tools {
				t.Fatalf("unexpected template check: %+v", result)
			}
		})
	}
}

type modeSandbox struct {
	fakeSandbox
	t    *testing.T
	want bool
}

func (s modeSandbox) RunOfficial(_ context.Context, _ string, payload []byte, out interface{}) error {
	var data struct {
		Kwargs map[string]bool `json:"chat_template_kwargs"`
	}
	if err := json.Unmarshal(payload, &data); err != nil {
		return err
	}
	if value, ok := data.Kwargs["enable_thinking"]; !ok || value != s.want {
		s.t.Fatalf("reference render used kwargs %v", data.Kwargs)
	}
	return json.Unmarshal([]byte(`{"prompt":"RENDER-SYSTEM-7QRENDER-USER-ONE-4KRENDER-ASSISTANT-2MRENDER-USER-TWO-9P"}`), out)
}

func TestTemplateRenderingUsesActualThinkingMode(t *testing.T) {
	for _, test := range []struct {
		name                               string
		requested, reasons, fallback, want bool
	}{
		{"off", false, false, true, false},
		{"explicit on", true, false, true, true},
		{"fallback to on", false, true, true, true},
		{"public tests do not fall back", false, true, false, false},
	} {
		t.Run(test.name, func(t *testing.T) {
			client := &modeClient{templateClient: templateClient{template: "{{ messages }}"}, t: t, reasons: test.reasons, want: test.want}
			result := CheckTemplate(context.Background(), client, modeSandbox{t: t, want: test.want}, test.requested, test.fallback)
			if !result.OK || result.Thinking != test.want || result.Rendering != "matched the official template" {
				t.Fatalf("unexpected template check: %+v", result)
			}
		})
	}
	client := &modeClient{t: t, dropTurn: true}
	result := CheckTemplate(context.Background(), client, nil, false, true)
	if result.OK || client.inferences != 1 || !strings.Contains(result.Rendering, "lost or reordered") {
		t.Fatalf("broken rendering must stop after the thinking probe: %+v", result)
	}
}

func TestOfficialRenderingComparison(t *testing.T) {
	client := templateClient{template: "{{ messages }}", bos: "<s>", eos: "</s>"}
	cases := []struct {
		name    string
		c       engine.ModelClient
		g       Grader
		engine  string
		ok      bool
		message string
	}{
		{"matches once BOS and EOS are set aside", client, fakeSandbox{`{"prompt":"<s>A B</s>"}`}, "A B", true, "matched the official template"},
		{"engine that keeps the BOS", client, fakeSandbox{`{"prompt":"<s>A B"}`}, "<s>A B", true, "matched the official template"},
		{"date replay matches", client, fakeSandbox{`{"prompt":"A 2026-01-02 B","date_matched":true}`}, "A 2026-01-01 B", true, "using the engine's calendar date"},
		{"a real difference fails", client, fakeSandbox{`{"prompt":"<s>[INST] A B"}`}, "A B", false, `differs from the official template at character 0: expected "[INST] A B"`},
		{"a refused conversation is noted, not failed", client, fakeSandbox{`{"error":"System role not supported","rejected":true}`}, "A B", true, "could not render the probe conversation: System role not supported"},
		{"no template from the engine", templateClient{}, fakeSandbox{`{}`}, "A B", true, "the engine did not share"},
		{"no sandbox", client, nil, "A B", true, "needs the model's template from the engine and the Docker sandbox"},
	}
	for _, tc := range cases {
		got, ok := officialRendering(context.Background(), tc.c, tc.g, probeConversation, nil, tc.engine)
		if ok != tc.ok || !strings.Contains(got, tc.message) {
			t.Errorf("%s: got (%q, %v)", tc.name, got, ok)
		}
	}
}

func TestChatTemplateDatesAcrossMidnight(t *testing.T) {
	if out, err := exec.Command("docker", "version", "--format", "{{.Server.Os}}").Output(); err != nil || strings.TrimSpace(string(out)) != "linux" {
		t.Skip("a Docker that runs Linux containers is not available")
	}
	g := &DockerGrader{}
	ctx := context.Background()
	if err := g.EnsureImage(ctx); err != nil {
		t.Fatal(err)
	}
	cases := []struct {
		template, engine string
		match            bool
	}{
		{"Current date: {{ strftime_now('%Y-%m-%d') }}\n{{ messages[0].content }}", "Current date: 2026-12-14\nS", true},
		{"Today Date: {{ date_string | default('26 Jul 2024') }}\n{{ messages[0].content }}", "Today Date: 14 Dec 2026\nS", true},
		{"Current date: {{ strftime_now('%Y-%m-%d') }}\n{{ messages[0].content }}", "Current date: 2026-12-14\nother", false},
		{"Current date: {{ strftime_now('%Y-%m-%d') }}\n{{ messages[0].content }}", "Current date: 2026-02-30\nS", false},
		{"Knowledge cutoff: 2024-06-01\n{{ messages[0].content }}", "Knowledge cutoff: 2024-06-02\nS", false},
	}
	for _, tc := range cases {
		payload, _ := json.Marshal(map[string]interface{}{
			"template": tc.template, "bos": "", "eos": "", "now": "2026-12-15T00:00:01+08:00",
			"messages": probeConversation, "engine_prompt": tc.engine,
		})
		var out struct {
			Matched bool   `json:"date_matched"`
			Error   string `json:"error"`
		}
		if err := g.RunOfficial(ctx, chatTemplateRenderer, payload, &out); err != nil || out.Error != "" || out.Matched != tc.match {
			t.Errorf("%q: got %+v, error %v, want match %t", tc.engine, out, err, tc.match)
		}
	}
}

// The renderer runs for real in the sandbox when Docker is available: a ChatML template, a dated template with a BOS token, and one that
// refuses a system message.
func TestChatTemplateRendererSandbox(t *testing.T) {
	if out, err := exec.Command("docker", "version", "--format", "{{.Server.Os}}").Output(); err != nil || strings.TrimSpace(string(out)) != "linux" {
		t.Skip("a Docker that runs Linux containers is not available")
	}
	g := &DockerGrader{}
	ctx := context.Background()
	if err := g.EnsureImage(ctx); err != nil {
		t.Fatal(err)
	}
	chatML := "{% for message in messages %}{{'<|im_start|>' + message['role'] + '\n' + message['content'] + '<|im_end|>' + '\n'}}{% endfor %}" +
		"{% if add_generation_prompt %}{{ '<|im_start|>assistant\n' }}{% endif %}"
	dated := "{{ bos_token }}{% for message in messages %}{% if loop.first %}Today: {{ strftime_now('%Y-%m-%d') }}\n{% endif %}" +
		"{{ message['role'] }}: {{ message['content'] | trim }}\n{% endfor %}"
	noSystem := "{% if messages[0]['role'] == 'system' %}{{ raise_exception('System role not supported') }}{% endif %}x"
	thinking := "{% generation %}{% if enable_thinking %}<think>{% else %}<think></think>{% endif %}{% endgeneration %}"
	cases := []struct {
		name, template, want string
		rejected             bool
		thinking             bool
	}{
		{"chatml", chatML, "<|im_start|>system\nS<|im_end|>\n<|im_start|>user\nU<|im_end|>\n<|im_start|>assistant\n", false, false},
		{"dated", dated, "<s>Today: 2026-01-02\nsystem: S\nuser: U\n", false, false},
		{"refuses a system message", noSystem, "", true, false},
		{"thinking off", thinking, "<think></think>", false, false},
		{"thinking on", thinking, "<think>", false, true},
	}
	for _, tc := range cases {
		payload, _ := json.Marshal(map[string]interface{}{
			"template": tc.template, "bos": "<s>", "eos": "</s>", "now": "2026-01-02T23:30:00+10:00",
			"messages": probeConversation, "chat_template_kwargs": map[string]bool{"enable_thinking": tc.thinking},
		})
		var out struct {
			Prompt   string `json:"prompt"`
			Error    string `json:"error"`
			Rejected bool   `json:"rejected"`
		}
		if err := g.RunOfficial(ctx, chatTemplateRenderer, payload, &out); err != nil {
			t.Fatalf("%s: %v", tc.name, err)
		}
		if out.Prompt != tc.want || out.Rejected != tc.rejected {
			t.Errorf("%s: got %+v", tc.name, out)
		}
	}
}
