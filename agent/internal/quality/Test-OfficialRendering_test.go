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
		got, ok := officialRendering(context.Background(), tc.c, tc.g, probeConversation, tc.engine)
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
	cases := []struct {
		name, template, want string
		rejected             bool
	}{
		{"chatml", chatML, "<|im_start|>system\nS<|im_end|>\n<|im_start|>user\nU<|im_end|>\n<|im_start|>assistant\n", false},
		{"dated", dated, "<s>Today: 2026-01-02\nsystem: S\nuser: U\n", false},
		{"refuses a system message", noSystem, "", true},
	}
	for _, tc := range cases {
		payload, _ := json.Marshal(map[string]interface{}{"template": tc.template, "bos": "<s>", "eos": "</s>", "now": "2026-01-02T23:30:00+10:00", "messages": probeConversation})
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
