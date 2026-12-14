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
	inferences int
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
	if body["chat_template_kwargs"].(map[string]interface{})["enable_thinking"] != c.want {
		c.t.Fatal("completion used a different thinking mode from the render probe")
	}
	return engine.Completion{Text: "PINEAPPLE HELIOTROPE"}
}

func (c *modeClient) ApplyTemplate(_ context.Context, messages []map[string]interface{}, kwargs map[string]interface{}) (string, bool) {
	if kwargs["enable_thinking"] != c.want {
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
