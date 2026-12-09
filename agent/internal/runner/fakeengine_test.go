package runner

import (
	"context"
	"crypto/sha256"
	"encoding/json"
	"fmt"
	"hash/crc32"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"sync/atomic"
	"testing"

	"rigmetric/agent/internal/engine"
)

// fault is one way an engine can fail a test without failing the request: each must end as an invalid or unsupported run, never a score.
type fault struct {
	failThinkingProbe bool
	ignoreSystem      bool // a wrong chat template: the system message never reaches the model
	reasonAlways      bool // the model reasons in every reply, so thinking cannot be switched off
	reasonOnQuestions bool // the model reasons on real questions although the switch seemed to work
	contextSize       int
	promptTokens      int
	contextRejection  string
	cutOff            bool // every answer runs into the token limit
	failEvery         int  // every nth question fails with a server error
	textTools         bool // the engine leaves the model's tool call in the text instead of parsing it
	omitSpeedUsage    bool
	shortSpeed        bool // the stream stops early although more tokens were asked for
	version           string
}

type fakeEngine struct {
	*httptest.Server
	probes, questions atomic.Int32
	versionProbes     atomic.Int32
	mu                sync.Mutex
	bodies            []map[string]interface{}
}

func newFakeEngine(t *testing.T, f fault) *fakeEngine {
	fe := &fakeEngine{}
	fe.Server = httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch r.URL.Path {
		case "/version":
			fe.versionProbes.Add(1)
			if f.version == "" {
				http.NotFound(w, r)
			} else {
				_ = json.NewEncoder(w).Encode(map[string]string{"version": f.version})
			}
			return
		case "/props", "/upstream/m/props":
			if f.contextSize > 0 {
				fmt.Fprintf(w, `{"default_generation_settings":{"n_ctx":%d}}`, f.contextSize)
			} else {
				http.NotFound(w, r)
			}
			return
		case "/v1/models":
			fmt.Fprintf(w, `{"data":[{"id":"other","max_model_len":1},{"id":"m","max_model_len":%d}]}`, f.contextSize)
			return
		case "/tokenize":
			fmt.Fprintf(w, `{"count":%d}`, f.promptTokens)
			return
		case "/v1/chat/completions":
		default:
			http.NotFound(w, r)
			return
		}
		var body map[string]interface{}
		_ = json.NewDecoder(r.Body).Decode(&body)
		fe.mu.Lock()
		fe.bodies = append(fe.bodies, body)
		fe.mu.Unlock()
		msgs, _ := body["messages"].([]interface{})
		var all []string
		system, last, toolResult := "", "", false
		for _, m := range msgs {
			mm := m.(map[string]interface{})
			content, _ := mm["content"].(string)
			all = append(all, content)
			switch mm["role"] {
			case "system":
				system = content
			case "user":
				last = content
			case "tool":
				toolResult = true
			}
		}
		if body["stream"] == true {
			n := int(body["max_tokens"].(float64))
			if f.shortSpeed && n > 5 {
				n = 5
			}
			w.Header().Set("Content-Type", "text/event-stream")
			for i := 0; i < n; i++ {
				fmt.Fprint(w, "data: {\"choices\":[{\"delta\":{\"content\":\"x\"}}]}\n\n")
				w.(http.Flusher).Flush()
			}
			if !f.omitSpeedUsage {
				fmt.Fprintf(w, "data: {\"choices\":[],\"usage\":{\"prompt_tokens\":%d,\"completion_tokens\":%d}}\n\n", len(last)/4+8, n)
			}
			fmt.Fprint(w, "data: [DONE]\n\n")
			return
		}
		reply := map[string]interface{}{"content": "Working.\nAnswer: 0"}
		finish := "stop"
		joined := strings.Join(all, "\n")
		probe := true
		switch {
		case strings.Contains(last, "READY"):
			if f.failThinkingProbe {
				http.Error(w, "probe failed", http.StatusBadRequest)
				return
			}
			reply["content"] = "READY"
		case strings.Contains(system, "PINEAPPLE"):
			reply["content"] = "Paris."
			if !f.ignoreSystem {
				reply["content"] = "PINEAPPLE"
			}
		case strings.Contains(joined, "HELIOTROPE"):
			reply["content"] = "HELIOTROPE"
		case toolResult:
			reply["content"] = "It is 17 degrees and clear in Lyon."
		case strings.Contains(last, "weather in Lyon"):
			if f.textTools {
				reply["content"] = `<tool_call>{"name": "lookup_weather", "arguments": {"city": "Lyon"}}</tool_call>`
			} else {
				reply["content"] = ""
				reply["tool_calls"] = []map[string]interface{}{{"id": "c1", "type": "function", "function": map[string]interface{}{"name": "lookup_weather", "arguments": `{"city":"Lyon"}`}}}
			}
		default:
			probe = false
		}
		if probe {
			fe.probes.Add(1)
		} else {
			fe.questions.Add(1)
			if f.contextRejection != "" {
				http.Error(w, f.contextRejection, http.StatusBadRequest)
				return
			}
			if f.failEvery > 0 && int(crc32.ChecksumIEEE([]byte(last)))%f.failEvery == 0 { // the same questions fail on every retry
				http.Error(w, "engine fault", 500)
				return
			}
			if f.cutOff {
				reply["content"], finish = "Let me work through this carefully, step by", "length"
			}
			if f.reasonOnQuestions {
				reply["reasoning_content"] = "Thinking it over first."
			}
		}
		if f.reasonAlways {
			reply["reasoning_content"] = "Thinking it over first."
		}
		_ = json.NewEncoder(w).Encode(map[string]interface{}{"choices": []map[string]interface{}{{"message": reply, "finish_reason": finish}},
			"usage": map[string]int{"prompt_tokens": 20, "completion_tokens": 8}})
	}))
	t.Cleanup(fe.Server.Close)
	return fe
}

func finishOf(t *testing.T, up *fakeUp) (string, Message) {
	t.Helper()
	fin := up.of("run.finish")
	if len(fin) != 1 {
		t.Fatalf("want one finished run, got %d: %+v", len(fin), fin)
	}
	return fmt.Sprint(fin[0]["status"]), fin[0]["summary"].(Message)
}

func reasons(summary Message) string {
	v, _ := summary["validity"].(Message)
	return fmt.Sprint(v["reasons"])
}

func TestAGoodEngineIsCheckedThenAskedEveryQuestion(t *testing.T) {
	fe := newFakeEngine(t, fault{})
	up := &fakeUp{}
	r := &Runner{Cfg: cfg(fe.URL), Up: up}
	if err := r.Step(context.Background(), "j", "quality.reasoning", Message{"size": float64(10)}); err != nil {
		t.Fatal(err)
	}
	status, summary := finishOf(t, up)
	settings := up.runs[0]["settings"].(Message)
	if status != "complete" || summary["total"] != 10 || summary["method_id"] == "" || settings["thinking"] != "off" || len(up.of("run.samples")) != 10 {
		t.Fatalf("status %s, summary %+v, settings %+v", status, summary, settings)
	}
	if tc := fmt.Sprintf("%+v", settings["template_check"]); !strings.Contains(tc, "OK:true") || !strings.Contains(tc, "Tools:true") {
		t.Errorf("template check: %s", tc)
	}
	probes := fe.probes.Load()
	if err := r.Step(context.Background(), "j", "quality.instructions", Message{"size": float64(3)}); err != nil {
		t.Fatal(err)
	}
	if fe.probes.Load() != probes {
		t.Error("the template check runs once per job and engine, not once per step")
	}
}

// The fake-engine suite of docs/plan-measurement-accuracy.md: each known fault must give a run that is never ranked, with its reason.
func TestEnginesThatFailInEachKnownWayNeverProduceAScore(t *testing.T) {
	cases := []struct {
		name, test string
		f          fault
		size       int
		status     string
		reason     string
	}{
		{"a failed thinking probe", "quality.reasoning", fault{failThinkingProbe: true}, 5, "invalid", "thinking probe request failed"},
		{"a wrong template", "quality.reasoning", fault{ignoreSystem: true}, 5, "invalid", "template check failed"},
		{"cut-off replies", "quality.reasoning", fault{cutOff: true}, 10, "invalid", "cut off by the token limit"},
		{"failed requests", "quality.reasoning", fault{failEvery: 4}, 12, "invalid", "requests failed"},
		{"reasoning while thinking is off", "quality.instructions", fault{reasonOnQuestions: true}, 6, "unsupported", "thinking was not switched off"},
		{"broken tool calls", "quality.tools", fault{textTools: true}, 5, "unsupported", "did not return the model's tool call"},
	}
	for _, c := range cases {
		fe := newFakeEngine(t, c.f)
		up := &fakeUp{}
		r := &Runner{Cfg: cfg(fe.URL), Up: up}
		_ = r.Step(context.Background(), "j", c.test, Message{"size": float64(c.size)})
		status, summary := finishOf(t, up)
		if summary["method_id"] == nil {
			t.Errorf("%s: missing method ID", c.name)
		}
		if status != c.status || !strings.Contains(reasons(summary), c.reason) {
			t.Errorf("%s: got %s %s, want %s with %q", c.name, status, reasons(summary), c.status, c.reason)
		}
		for _, m := range up.of("run.finish") {
			if status == "complete" || (m["scores"] != nil && status == "complete") {
				t.Errorf("%s must not be ranked", c.name)
			}
		}
	}
	for _, c := range []struct {
		f      fault
		reason string
	}{{fault{shortSpeed: true}, "shorter than the 32 tokens"}, {fault{omitSpeedUsage: true}, "did not report how many tokens"}} {
		fe := newFakeEngine(t, c.f)
		up := &fakeUp{}
		r := &Runner{Cfg: cfg(fe.URL), Up: up}
		if err := r.Step(context.Background(), "j", "speed.short", Message{"warmup": float64(0), "runs": float64(2), "output_tokens": float64(32), "prompt_tokens": float64(64)}); err != nil {
			t.Fatal(err)
		}
		if status, summary := finishOf(t, up); status != "invalid" || !strings.Contains(reasons(summary), c.reason) {
			t.Errorf("speed output: %s %s, want %q", status, reasons(summary), c.reason)
		}
	}
}

// A model that reasons even with thinking switched off is tested with thinking on, labelled so, and compared only with other thinking-on runs.
func TestAModelThatAlwaysReasonsIsTestedWithThinkingOn(t *testing.T) {
	fe := newFakeEngine(t, fault{reasonAlways: true})
	up := &fakeUp{}
	r := &Runner{Cfg: cfg(fe.URL), Up: up}
	if err := r.Step(context.Background(), "j", "quality.reasoning", Message{"size": float64(4)}); err != nil {
		t.Fatal(err)
	}
	status, summary := finishOf(t, up)
	settings := up.runs[0]["settings"].(Message)
	if status != "complete" || settings["thinking"] != "on" || settings["thinking_note"] == nil || summary["thinking"] != "on" {
		t.Fatalf("status %s, settings %+v", status, settings)
	}
	fe.mu.Lock()
	last := fe.bodies[len(fe.bodies)-1]
	fe.mu.Unlock()
	if kw := last["chat_template_kwargs"].(map[string]interface{}); kw["enable_thinking"] != true || last["temperature"] != nil {
		t.Errorf("questions must use the thinking-on template: %+v", last)
	}
}

func TestQualityStepsCheckTheirParametersAndContext(t *testing.T) {
	fe := newFakeEngine(t, fault{})
	up := &fakeUp{}
	c := cfg(fe.URL)
	c.Engines[0].Context = 8192
	r := &Runner{Cfg: c, Up: up}
	for _, p := range []Message{{"size": float64(0)}, {"size": float64(501)}, {"thinking": "maybe"}} {
		if err := r.Step(context.Background(), "j", "quality.reasoning", p); err == nil {
			t.Errorf("accepted %v", p)
		}
	}
	if len(up.runs) != 0 || fe.questions.Load() != 0 {
		t.Fatalf("invalid parameters reached the engine: %d runs", len(up.runs))
	}
	if err := r.Step(context.Background(), "j", "quality.longcontext", Message{"size": float64(2)}); err != nil {
		t.Fatal(err)
	}
	if status, summary := finishOf(t, up); status != "unsupported" || !strings.Contains(reasons(summary), "the model's context (8192 tokens) is smaller than the 15360 this test needs") || fe.questions.Load() != 0 {
		t.Errorf("long context on a short context: %s %s (%d questions asked)", status, reasons(summary), fe.questions.Load())
	}
}

func TestLongContextChecksTheFallbackThinkingBudget(t *testing.T) {
	fe := newFakeEngine(t, fault{reasonAlways: true})
	up := &fakeUp{}
	c := cfg(fe.URL)
	c.Engines[0].Context = 16384
	r := &Runner{Cfg: c, Up: up}
	if err := r.Step(context.Background(), "j", "quality.longcontext", Message{"size": float64(2)}); err != nil {
		t.Fatal(err)
	}
	status, summary := finishOf(t, up)
	if status != "unsupported" || !strings.Contains(reasons(summary), "24576 this test needs") || fe.questions.Load() != 0 {
		t.Fatalf("long context with fallback: %s %v (%d questions)", status, summary, fe.questions.Load())
	}
}

func TestNeedleChecksDeclaredContextAndThinkingBudget(t *testing.T) {
	for _, tc := range []struct {
		name, thinking string
		context, needs int
		fallback       bool
	}{
		{"thinking off", "off", 40959, 40960, false},
		{"thinking on", "on", 49151, 49152, false},
		{"thinking fallback", "off", 40960, 49152, true},
	} {
		t.Run(tc.name, func(t *testing.T) {
			fe := newFakeEngine(t, fault{reasonAlways: tc.fallback})
			up := &fakeUp{}
			c := cfg(fe.URL)
			c.Engines[0].Context = tc.context
			r := &Runner{Cfg: c, Up: up}
			if err := r.Step(context.Background(), "j", "quality.needle", Message{"size": float64(1), "thinking": tc.thinking}); err != nil {
				t.Fatal(err)
			}
			status, summary := finishOf(t, up)
			want := fmt.Sprintf("the model's context (%d tokens) is smaller than the %d this test needs", tc.context, tc.needs)
			if status != "unsupported" || !strings.Contains(reasons(summary), want) || fe.questions.Load() != 0 {
				t.Fatalf("needle run %s %v, %d questions", status, summary, fe.questions.Load())
			}
			if !tc.fallback && fe.probes.Load() != 0 {
				t.Error("known insufficient context should prevent template probes")
			}
		})
	}
}

func TestNeedleReportsTheDepthOfAGradedAnswer(t *testing.T) {
	fe := newFakeEngine(t, fault{})
	up := &fakeUp{}
	c := cfg(fe.URL)
	c.Engines[0].Context = 40960
	r := &Runner{Cfg: c, Up: up}
	if err := r.Step(context.Background(), "j", "quality.needle", Message{"size": float64(1)}); err != nil {
		t.Fatal(err)
	}
	status, summary := finishOf(t, up)
	requests := up.of("run.samples")
	if status != "complete" || len(requests) != 1 {
		t.Fatalf("needle run %s %v, %d samples", status, summary, len(requests))
	}
	sample := requests[0]["samples"].([]engine.Sample)[0]
	depth, ok := sample.Extra["needle_depth_percent"].(int)
	if !sample.OK || sample.Extra["correct"] != false || !ok || depth < 0 || depth >= 100 {
		t.Errorf("want a graded wrong answer with needle depth, got %+v", sample)
	}
}

func TestQualityReportsEngineContextLimits(t *testing.T) {
	for _, tc := range []struct {
		name, engine  string
		f             fault
		wantQuestions int32
	}{
		{"llama.cpp slot", "llama.cpp", fault{contextSize: 6144}, 0},
		{"llama-swap upstream", "llama-swap", fault{contextSize: 6144}, 0},
		{"vLLM selected model", "vllm", fault{contextSize: 6144}, 0},
		{"llama.cpp HTTP 400", "llama-swap", fault{contextRejection: `{"error":{"code":400,"type":"exceed_context_size_error","message":"request (9100 tokens) exceeds the available context size (6144 tokens), try increasing it","n_ctx":6144,"n_prompt_tokens":9100}}`}, 1},
		{"vLLM HTTP 400", "vllm", fault{contextRejection: `{"error":{"message":"This model's maximum context length is 6144 tokens. However, your request has 9100 input tokens."}}`}, 1},
	} {
		for test, required := range map[string]int{"quality.longcontext": 15360, "quality.needle": 40960} {
			t.Run(tc.name+"/"+test, func(t *testing.T) {
				fe := newFakeEngine(t, tc.f)
				up := &fakeUp{}
				c := cfg(fe.URL + "/v1")
				c.Engines[0].EngineName = tc.engine
				r := &Runner{Cfg: c, Up: up}
				if err := r.Step(context.Background(), "j", test, Message{"size": float64(2)}); err != nil {
					t.Fatal(err)
				}
				status, summary := finishOf(t, up)
				want := fmt.Sprintf("the model's context (6144 tokens) is smaller than the %d this test needs", required)
				if status != "unsupported" || !strings.Contains(reasons(summary), want) ||
					fe.questions.Load() != tc.wantQuestions || len(up.of("run.samples")) != 0 || up.of("run.finish")[0]["scores"] != nil {
					t.Fatalf("run %s %v, %d requests", status, summary, fe.questions.Load())
				}
				if tc.wantQuestions == 0 && fe.probes.Load() != 0 {
					t.Fatal("known context should prevent template probes too")
				}
			})
		}
	}
}

func TestPublicRunChecksAccessBeforeAskingTheEngine(t *testing.T) {
	t.Setenv("HF_TOKEN", "")
	fe := newFakeEngine(t, fault{})
	up := &fakeUp{}
	r := &Runner{Cfg: cfg(fe.URL), Up: up}
	r.Cfg.CacheDir = t.TempDir()
	if err := r.Step(context.Background(), "j", "quality.gpqa", Message{}); err != nil {
		t.Fatal(err)
	}
	status, summary := finishOf(t, up)
	settings := up.runs[0]["settings"].(Message)
	if status != "unsupported" || !strings.Contains(reasons(summary), "requires HF_TOKEN") ||
		settings["size"] != 198 || settings["dataset_revision"] == nil || fe.probes.Load()+fe.questions.Load() != 0 {
		t.Fatalf("unexpected GPQA run: %s %v, settings %v", status, summary, settings)
	}
}

type publicFixtureGrader struct{}

func (publicFixtureGrader) Run(context.Context, string) (bool, error) { return false, nil }
func (publicFixtureGrader) RunOfficial(_ context.Context, _ string, _ []byte, output interface{}) error {
	return json.Unmarshal([]byte(`{"correct":true,"readable":true,"metrics":{"prompt_strict":[1,1]}}`), output)
}

func TestPublicRunScoringAndValidity(t *testing.T) {
	for _, tc := range []struct {
		name      string
		fault     fault
		status    string
		thinking  string
		reason    string
		questions int32
	}{
		{"thinking off rejected", fault{reasonAlways: true}, "unsupported", "off", "reasoned with thinking switched off", 0},
		{"thinking on", fault{reasonAlways: true}, "complete", "on", "", 2},
		{"cut-off", fault{cutOff: true}, "complete", "off", "", 2},
		{"public prompt exceeds context", fault{contextSize: 2048, promptTokens: 2500}, "unsupported", "off", "smaller than the 2501 this test needs", 0},
		{"public HTTP 400", fault{contextRejection: "This model's maximum context length is 2048 tokens. However, your request has 2500 input tokens."}, "unsupported", "off", "smaller than the 2500 this test needs", 1},
		{"other HTTP 400", fault{contextRejection: "invalid parameter"}, "invalid", "off", "2 of 2 requests failed", 2},
	} {
		t.Run(tc.name, func(t *testing.T) {
			fe := newFakeEngine(t, tc.fault)
			up := &fakeUp{}
			r := &Runner{Cfg: cfg(fe.URL), Up: up, Grader: publicFixtureGrader{}}
			r.Cfg.CacheDir = t.TempDir()
			r.Cfg.Engines[0].EngineName = "vllm"
			dir := filepath.Join(r.Cfg.CacheDir, "public-datasets")
			if err := os.Mkdir(dir, 0o700); err != nil {
				t.Fatal(err)
			}
			const url = "https://huggingface.co/datasets/google/IFEval/resolve/966cd89545d6b6acfd7638bc708b98261ca58e84/ifeval_input_data.jsonl"
			var rows strings.Builder
			for i := range 541 {
				fmt.Fprintf(&rows, "{\"key\":%d,\"prompt\":\"Fixture question %d\"}\n", i, i)
			}
			file := filepath.Join(dir, fmt.Sprintf("%x", sha256.Sum256([]byte(url))))
			if err := os.WriteFile(file, []byte(rows.String()), 0o600); err != nil {
				t.Fatal(err)
			}
			if err := r.Step(context.Background(), "j", "quality.ifeval", Message{"size": float64(2), "thinking": tc.thinking}); err != nil {
				t.Fatal(err)
			}
			status, summary := finishOf(t, up)
			settings := up.runs[0]["settings"].(Message)
			if status != tc.status || settings["thinking"] != tc.thinking || settings["smoke"] != true ||
				fe.questions.Load() != tc.questions || summary["method_id"] == nil || !strings.Contains(reasons(summary), tc.reason) {
				t.Fatalf("unexpected IFEval run: %s %v, settings %v", status, summary, settings)
			}
			if tc.fault.cutOff {
				metrics := summary["metrics"].(map[string]map[string]interface{})
				if summary["correct"] != 0 || summary["truncated"] != 2 || summary["answered"] != 2 ||
					metrics["prompt_strict"]["correct"] != 0 || metrics["prompt_strict"]["total"] != 2 {
					t.Fatalf("cut-offs must count as wrong in the headline and supplementary scores: %v", summary)
				}
				up = &fakeUp{}
				r.Up = up
				if err := r.Step(context.Background(), "j", "quality.reasoning", Message{"size": float64(2)}); err != nil {
					t.Fatal(err)
				}
				if status, summary := finishOf(t, up); status != "invalid" || summary["truncated"] != 2 {
					t.Fatalf("generated cut-offs must invalidate the run: %s %v", status, summary)
				}
			}
		})
	}
}
