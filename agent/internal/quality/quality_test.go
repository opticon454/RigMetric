package quality

import (
	"context"
	"crypto/sha256"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"os/exec"
	"strings"
	"sync"
	"testing"
	"time"

	"rigmetric/agent/internal/engine"
)

// pythonGrader runs programs with the local Python, so the coding set can be proved without Docker. Tests that need it skip without Python.
type pythonGrader struct{}

func (pythonGrader) Run(ctx context.Context, program string) (bool, error) {
	cmd := exec.CommandContext(ctx, "python3", "-I", "-")
	cmd.Stdin = strings.NewReader(program)
	err := cmd.Run()
	if err == nil {
		return true, nil
	}
	if _, ok := err.(*exec.ExitError); ok {
		return false, nil
	}
	return false, err
}

func needPython(t *testing.T) Grader {
	if out, err := exec.Command("python3", "-c", "import sys; print(sys.version_info >= (3, 8))").Output(); err != nil || strings.TrimSpace(string(out)) != "True" {
		t.Skip("Python 3.8 or later is not available")
	}
	return pythonGrader{}
}

func TestWilsonMatchesThePythonValues(t *testing.T) {
	if w := Wilson(237, 250); w != [2]float64{91.3, 96.9} {
		t.Errorf("Wilson(237,250) = %v", w)
	}
	if w := Wilson(0, 0); w != [2]float64{} {
		t.Errorf("empty: %v", w)
	}
}

// The same seed must give the same questions on every run and every machine, and the screen's questions are the start of the finalists'.
func TestEverySetIsFixedAndTheScreenIsTheStartOfTheFinalistSet(t *testing.T) {
	want := []string{"coding", "instructions", "longcontext", "needle", "reasoning", "tools"}
	if got := strings.Join(Names(), ","); got != "bfcl,coding,gpqa,humanevalplus,ifeval,instructions,longcontext,mbppplus,mmlupro,needle,reasoning,tools" {
		t.Fatalf("sets: %s", got)
	}
	for _, name := range want {
		set, _ := Get(name)
		big := set.Questions(FinalistSize)
		again := set.Questions(FinalistSize)
		small := set.Questions(ScreenSize)
		if len(big) != FinalistSize || len(small) != ScreenSize {
			t.Fatalf("%s: sizes %d/%d", name, len(big), len(small))
		}
		if QuestionsHash(big) != QuestionsHash(again) || QuestionsHash(small) != QuestionsHash(big[:ScreenSize]) {
			t.Errorf("%s: questions changed between runs or sizes", name)
		}
		seen := map[[32]byte]bool{}
		for i, q := range big {
			if q.Index != i || q.Prompt == "" || q.Reference == "" {
				t.Fatalf("%s question %d is incomplete: %+v", name, i, q)
			}
			if q.Reference != again[i].Reference || (i < len(small) && q.Reference != small[i].Reference) {
				t.Errorf("%s question %d: reference changed between runs or sizes", name, i)
			}
			key := sha256.Sum256(questionBytes(q))
			if seen[key] && name != "longcontext" {
				t.Errorf("%s question %d repeats an earlier one", name, i)
			}
			seen[key] = true
		}
	}
	if _, err := Get("nope"); err == nil {
		t.Error("an unknown set must fail")
	}
}

func TestNeedleQuestionsRetrieveDistinctCodesAcrossTheDocument(t *testing.T) {
	set, _ := Get("needle")
	qs := set.Questions(needleDepthBands)
	if err := set.SelfTest(context.Background(), nil, qs); err != nil {
		t.Fatal(err)
	}
	doc, _, _ := strings.Cut(qs[0].Prompt, "\n\nQuestion: ")
	if n := countWords(doc); n < 27000 || n > 31000 {
		t.Fatalf("the needle document has %d words", n)
	}
	bands := map[int]bool{}
	for i, q := range qs {
		qDoc, ask, _ := strings.Cut(q.Prompt, "\n\nQuestion: ")
		_, cabinet, _ := strings.Cut(ask, "code for the ")
		cabinet, _, _ = strings.Cut(cabinet, " cabinet?")
		entry := fmt.Sprintf("The recorded inventory code for the %s cabinet is %s.", cabinet, q.Reference)
		at := strings.Index(qDoc, entry)
		depth, ok := q.Meta["needle_depth_percent"].(int)
		if qDoc != doc || at == -1 || strings.Count(qDoc, q.Reference) != 1 || !ok || depth < 0 || depth >= 100 {
			t.Fatalf("question %d does not match one code in the document at a valid depth", i)
		}
		bands[at*needleDepthBands/len(qDoc)] = true
		wrong := qs[(i+1)%len(qs)].Reference
		got, err := set.Score(context.Background(), nil, q, Reply{Text: "Answer: " + wrong})
		if err != nil || got.Correct || !got.Readable {
			t.Errorf("question %d accepted another cabinet's code or marked it unreadable: %+v (%v)", i, got, err)
		}
	}
	if len(bands) != needleDepthBands {
		t.Errorf("needles cover %d of %d depth bands", len(bands), needleDepthBands)
	}
}

func TestEveryGeneratedSetPassesItsSelfTest(t *testing.T) {
	for _, name := range Names() {
		set, _ := Get(name)
		if set.Public != nil {
			continue
		}
		var g Grader
		if set.Code {
			g = needPython(t)
		}
		if err := set.SelfTest(context.Background(), g, set.Questions(FinalistSize)); err != nil {
			t.Errorf("%s: %v", name, err)
		}
	}
}

// The grading harness itself, not only the batched self-test: the reference passes, a wrong solution and a crashing one fail.
func TestCodingHarnessAcceptsTheReferenceAndRejectsWrongAnswers(t *testing.T) {
	g := needPython(t)
	set, _ := Get("coding")
	for _, q := range set.Questions(40) {
		reply := "Here it is.\n```python\n" + q.Reference + "```\n"
		if ok, err := set.Grade(context.Background(), g, q, Reply{Text: reply}); err != nil || !ok {
			t.Fatalf("question %d: the reference fails (%v):\n%s\n%s", q.Index, err, q.Prompt, q.Reference)
		}
		for _, bad := range []string{"def solve(x):\n    return None\n", "def solve(x):\n    raise ValueError()\n", "print('no function')\n"} {
			if ok, _ := set.Grade(context.Background(), g, q, Reply{Text: "```py\n" + bad + "```"}); ok {
				t.Fatalf("question %d: a wrong solution passes: %q", q.Index, bad)
			}
		}
	}
}

func TestFinalAnswersAreReadStrictly(t *testing.T) {
	cases := []struct {
		text, ref string
		number    bool
		options   []string
		want      bool
	}{
		{"Working.\nAnswer: 42", "42", true, nil, true},
		{"**Answer:** $1,250.", "1250", true, nil, true},
		{"Answer: 41\nWait, no.\nAnswer: 42", "42", true, nil, true},
		{"The answer is 42", "42", true, nil, false},
		{"Answer: 4.5 hours", "4.5", true, nil, true},
		{"Answer: Thursday", "Thursday", false, weekdays, true},
		{"Answer: thursday.", "Thursday", false, weekdays, true},
		{"Answer: Thursday or Friday", "Thursday", false, weekdays, false},
		{"Answer: Ada", "Ada", false, []string{"Ada", "Bram"}, true},
		{"Answer: Ada and Bram", "Ada", false, []string{"Ada", "Bram"}, false},
		{"Answer: knave", "knight", false, []string{"knight", "knave"}, false},
	}
	for _, c := range cases {
		q := Question{Reference: c.ref, Meta: map[string]interface{}{"number": c.number, "options": c.options}}
		if score, _ := scoreFinal(context.Background(), nil, q, Reply{Text: c.text}); score.Correct != c.want {
			t.Errorf("%q against %q: got %v, want %v", c.text, c.ref, score.Correct, c.want)
		}
	}
}

func TestBareFinalAnswers(t *testing.T) {
	number := Question{Reference: "1250", Meta: map[string]interface{}{"number": true}}
	choice := Question{Reference: "Hollin Cross", Meta: map[string]interface{}{"options": []string{"Hollin Cross", "Pennick"}}}
	for _, c := range []struct {
		q    Question
		text string
		want Score
	}{
		{number, "**$1,250.**", Score{Correct: true, Readable: true}},
		{number, "42", Score{Readable: true}},
		{number, "1250 + 30", Score{}},
		{choice, "Hollin Cross", Score{Correct: true, Readable: true}},
		{choice, "Pennick", Score{Readable: true}},
		{choice, "Hollin Cross or Pennick", Score{}},
	} {
		got, err := scoreFinal(context.Background(), nil, c.q, Reply{Text: c.text})
		if err != nil || got.Correct != c.want.Correct || got.Readable != c.want.Readable {
			t.Errorf("%q: got %+v (%v), want %+v", c.text, got, err, c.want)
		}
	}
}

func TestToolCallsAreGradedExactly(t *testing.T) {
	q := Question{Meta: map[string]interface{}{"calls": []call{{"get_weather", map[string]interface{}{"city": "Oslo"}}, {"get_weather", map[string]interface{}{"city": "Lima"}}}}}
	tc := func(args ...string) []ToolCall {
		var out []ToolCall
		for _, a := range args {
			out = append(out, ToolCall{Name: "get_weather", Arguments: a})
		}
		return out
	}
	cases := []struct {
		name  string
		calls []ToolCall
		want  bool
	}{
		{"both, either order", tc(`{"city":"Lima"}`, `{"city":"oslo"}`), true},
		{"the default unit is allowed", tc(`{"city":"Oslo","unit":"celsius"}`, `{"city":"Lima"}`), true},
		{"another unit is not", tc(`{"city":"Oslo","unit":"fahrenheit"}`, `{"city":"Lima"}`), false},
		{"an unknown argument", tc(`{"city":"Oslo","country":"NO"}`, `{"city":"Lima"}`), false},
		{"one call missing", tc(`{"city":"Oslo"}`), false},
		{"a repeat instead of the second city", tc(`{"city":"Oslo"}`, `{"city":"Oslo"}`), false},
		{"broken JSON", tc(`{"city":`, `{"city":"Lima"}`), false},
	}
	for _, c := range cases {
		if got := gradeTools(q, Reply{ToolCalls: c.calls}); got != c.want {
			t.Errorf("%s: got %v, want %v", c.name, got, c.want)
		}
	}
	num := Question{Meta: map[string]interface{}{"calls": []call{{"set_timer", map[string]interface{}{"minutes": 90}}}}}
	if !gradeTools(num, Reply{ToolCalls: []ToolCall{{Name: "set_timer", Arguments: `{"minutes":"90"}`}}}) || gradeTools(num, Reply{ToolCalls: []ToolCall{{Name: "set_timer", Arguments: `{"minutes":91}`}}}) {
		t.Error("a number sent as text keeps its exact value; a different number fails")
	}
	none := Question{Meta: map[string]interface{}{"calls": []call(nil)}}
	if !gradeTools(none, Reply{Text: "A haiku is a short poem."}) || gradeTools(none, Reply{Text: "x", ToolCalls: tc(`{"city":"Oslo"}`)}) || gradeTools(none, Reply{}) {
		t.Error("a request no tool fits passes only with a text reply and no call")
	}
}

func TestInstructionChecks(t *testing.T) {
	p := map[string]interface{}{"bullets": 3, "paragraphs": 2, "include": []string{"orbit", "meadow"}, "avoid": "very", "minwords": 10, "maxwords": 12, "repeat": "craft", "end": "Thanks for reading.", "start": "Today"}
	cases := []struct {
		id, reply string
		want      bool
	}{
		{"bullets", "Intro\n- a\n- b\n* c", true}, {"bullets", "- a\n- b", false},
		{"paragraphs", "One.\n\nTwo.", true}, {"paragraphs", "One.\nStill one.", false},
		{"json", "```json\n{\"title\": \"T\", \"body\": \"B\"}\n```", true}, {"json", "{\"title\": \"T\"}", false},
		{"include", "An orbit over the meadow.", true}, {"include", "An orbital meadow.", false},
		{"avoid", "Quite nice.", true}, {"avoid", "Very nice.", false},
		{"maxwords", "one two three", true}, {"minwords", "one two three", false},
		{"repeat", "craft, Craft and CRAFT", true}, {"nocommas", "a, b", false},
		{"end", "All done. Thanks for reading.", true}, {"start", "today we", true}, {"start", "Well, today", false},
		{"title", "<<Bees>>\ntext", true}, {"postscript", "Body\nP.S. more", true}, {"postscript", "Body\nPS more", false},
		{"lowercase", "all lower", true}, {"lowercase", "Not lower", false}, {"uppercase", "ALL CAPS 123", true},
		{"quotes", "\"quoted\"", true}, {"quotes", "\"half", false},
	}
	for _, c := range cases {
		if got := makeConstraint(c.id, p).Check(c.reply); got != c.want {
			t.Errorf("%s on %q: got %v, want %v", c.id, c.reply, got, c.want)
		}
	}
}

// Each set mixes its kinds of question, so no one kind decides a score.
func TestEachSetMixesItsKindsOfQuestion(t *testing.T) {
	count := func(name string, key func(Question) string) map[string]int {
		set, _ := Get(name)
		out := map[string]int{}
		for _, q := range set.Questions(FinalistSize) {
			out[key(q)]++
		}
		return out
	}
	kinds := count("reasoning", func(q Question) string { return q.Meta["kind"].(string) })
	for _, k := range []string{"chain", "money", "rate", "ordering", "knights", "calendar", "counting"} {
		if kinds[k] < 30 {
			t.Errorf("reasoning: only %d %s questions in %v", kinds[k], k, kinds)
		}
	}
	calls := count("tools", func(q Question) string { return fmt.Sprint(len(expectedCalls(q))) })
	if calls["0"] < 40 || calls["0"] > 120 || calls["2"] < 15 {
		t.Errorf("tools: %v (no call, one call, two calls)", calls)
	}
	used := count("instructions", func(q Question) string { return strings.Join(q.Meta["ids"].([]string), ",") })
	ids := map[string]bool{}
	for k := range used {
		for _, id := range strings.Split(k, ",") {
			ids[id] = true
		}
	}
	if len(ids) < 16 {
		t.Errorf("instructions use only %d constraint types: %v", len(ids), ids)
	}
	shapes := count("coding", func(q Question) string { return strings.SplitN(q.Prompt, "`", 3)[1] })
	if len(shapes) < 4 {
		t.Errorf("coding signatures: %v", shapes)
	}
	long := count("longcontext", func(q Question) string { return q.Meta["kind"].(string) })
	if len(long) != 5 {
		t.Errorf("long context kinds: %v", long)
	}
}

// Members of a long-context register are spread through the document, so a question needs the whole of it.
func TestLongContextDocumentsAreLongAndFactsAreSpread(t *testing.T) {
	set, _ := Get("longcontext")
	q := set.Questions(1)[0]
	if n := countWords(q.Prompt); n < longDocWords {
		t.Fatalf("the document has %d words", n)
	}
	half := len(q.Prompt) / 2
	first := strings.Count(q.Prompt[:half], " projects")
	second := strings.Count(q.Prompt[half:], " projects")
	if first < 10 || second < 10 {
		t.Errorf("member facts are bunched: %d in the first half, %d in the second", first, second)
	}
}

func TestRunSendsTheSystemMessageToolsAndTemplate(t *testing.T) {
	var bodies []map[string]interface{}
	var mu sync.Mutex
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		var body map[string]interface{}
		_ = json.NewDecoder(r.Body).Decode(&body)
		mu.Lock()
		bodies = append(bodies, body)
		mu.Unlock()
		_ = json.NewEncoder(w).Encode(map[string]interface{}{"choices": []map[string]interface{}{{"message": map[string]interface{}{"content": "",
			"tool_calls": []map[string]interface{}{{"id": "c1", "type": "function", "function": map[string]interface{}{"name": "get_stock_price", "arguments": `{"symbol":"NVLE"}`}}}}, "finish_reason": "tool_calls"}},
			"usage": map[string]int{"prompt_tokens": 5, "completion_tokens": 5}})
	}))
	defer srv.Close()
	set, _ := Get("tools")
	q := Question{System: "sys", Prompt: "What are shares in Northvale Energy trading at?", Tools: []map[string]interface{}{toolCatalog[10].schema()},
		Meta: map[string]interface{}{"calls": []call{{"get_stock_price", map[string]interface{}{"symbol": "NVLE"}}}}}
	res := Run(context.Background(), set, []Question{q}, false, &engine.Client{BaseURL: srv.URL, Model: "m"}, nil, nil, 1)
	if res.Correct != 1 || res.Errors != 0 {
		t.Fatalf("a parsed tool call must be graded: %+v", res)
	}
	b := bodies[0]
	msgs := b["messages"].([]interface{})
	if len(msgs) != 2 || msgs[0].(map[string]interface{})["role"] != "system" || len(b["tools"].([]interface{})) != 1 || b["temperature"] != float64(0) || b["seed"] != float64(Seed) {
		t.Errorf("request: %+v", b)
	}
	on := set.Template(true)
	if on["temperature"] != nil || on["chat_template_kwargs"].(map[string]interface{})["enable_thinking"] != true || TemplateHash(on) == TemplateHash(set.Template(false)) {
		t.Errorf("thinking on leaves sampling to the engine and is a different template: %v", on)
	}
}

func TestRequestFailuresAreErrorsNotWrongAnswers(t *testing.T) {
	set, _ := Get("reasoning")
	qs := set.Questions(3)
	res := Run(context.Background(), set, qs, false, &engine.Client{BaseURL: "http://127.0.0.1:1", Model: "m"}, nil, nil, 1)
	if res.Errors != 3 || res.Correct != 0 {
		t.Errorf("unreachable engine: %+v", res)
	}
	ctx, cancel := context.WithCancel(context.Background())
	cancel()
	if r := Run(ctx, set, qs, false, &engine.Client{BaseURL: "http://127.0.0.1:1"}, nil, nil, 1); r.Errors != 0 {
		t.Errorf("a cancelled run stops before asking: %+v", r)
	}
}

// The sandbox is exercised for real when Docker is available: a correct and a wrong HumanEval+ style program, a program that never ends,
// a program that tries the network, and one that writes to the filesystem.
func TestDockerGraderSandbox(t *testing.T) {
	if out, err := exec.Command("docker", "version", "--format", "{{.Server.Os}}").Output(); err != nil || strings.TrimSpace(string(out)) != "linux" {
		t.Skip("a Docker that runs Linux containers is not available")
	}
	g := &DockerGrader{}
	ctx := context.Background()
	if err := g.EnsureImage(ctx); err != nil {
		t.Fatal(err)
	}
	good := "import numpy as np\ndef add(a, b):\n    return a + b\n\ndef check(candidate):\n    assert np.allclose(candidate(1, 2), 3)\n\ncheck(add)\n"
	bad := strings.Replace(good, "a + b", "a - b", 1)
	cases := []struct {
		name, program string
		want          bool
	}{
		{"correct", good, true}, {"wrong", bad, false}, {"syntax error", "def (:", false},
		{"never ends", "while True:\n    pass\n", false},
		{"network blocked", "import socket\ns = socket.socket()\ns.settimeout(2)\ns.connect(('93.184.216.34', 80))\n", false},
		{"read only", "open('/etc/pwned', 'w').write('x')\n", false},
	}
	for _, c := range cases {
		if c.name == "never ends" {
			g.Timeout = 8 * time.Second
		} else {
			g.Timeout = 0
		}
		got, err := g.Run(ctx, c.program)
		if err != nil || got != c.want {
			t.Errorf("%s: got %v err %v, want %v", c.name, got, err, c.want)
		}
	}
	if out, _ := exec.Command("docker", "ps", "-a", "--filter", "name=rigmetric-grade-", "--format", "{{.Names}}").Output(); strings.TrimSpace(string(out)) != "" {
		t.Errorf("grader containers were left behind: %s", out)
	}
}

// slowGrader takes 150 ms per answer and records how many ran at once.
type slowGrader struct {
	mu            sync.Mutex
	running, peak int
}

func (g *slowGrader) Run(_ context.Context, program string) (bool, error) {
	g.mu.Lock()
	g.running++
	g.peak = max(g.peak, g.running)
	g.mu.Unlock()
	time.Sleep(150 * time.Millisecond)
	g.mu.Lock()
	g.running--
	g.mu.Unlock()
	return strings.Contains(program, "good"), nil
}

func TestParallelGradingIsFasterAndGivesTheSameScore(t *testing.T) {
	eng := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		var body struct{ Messages []struct{ Content string } }
		_ = json.NewDecoder(r.Body).Decode(&body)
		text := "```python\nbad\n```"
		if strings.Contains(body.Messages[0].Content, "even") {
			text = "```python\ngood\n```"
		}
		_ = json.NewEncoder(w).Encode(map[string]interface{}{"choices": []map[string]interface{}{{"message": map[string]string{"content": text}, "finish_reason": "stop"}}, "usage": map[string]int{"prompt_tokens": 1, "completion_tokens": 1}})
	}))
	defer eng.Close()
	set := Set{Name: "t", MaxTokens: 8, Code: true, Grade: func(ctx context.Context, g Grader, q Question, reply Reply) (bool, error) {
		return g.Run(ctx, ExtractCode(reply.Text))
	}}
	var qs []Question
	for i := 0; i < 12; i++ {
		kind := "odd"
		if i%2 == 0 {
			kind = "even"
		}
		qs = append(qs, Question{Index: i, Prompt: fmt.Sprintf("q%d is %s", i, kind)})
	}
	c := &engine.Client{BaseURL: eng.URL, Model: "m"}
	g1, g4 := &slowGrader{}, &slowGrader{}
	one := Run(context.Background(), set, qs, false, c, g1, nil, 1)
	four := Run(context.Background(), set, qs, false, c, g4, nil, 4)
	if one.Correct != 6 || four.Correct != 6 || one.Total != 12 || four.Total != 12 || one.Questions != four.Questions {
		t.Fatalf("scores must not depend on the worker count: %+v vs %+v", one, four)
	}
	if g1.peak != 1 || g4.peak < 2 || g4.peak > 4 {
		t.Errorf("peak concurrent graders: %d with one worker, %d with four", g1.peak, g4.peak)
	}
	if four.Seconds > one.Seconds*0.6 {
		t.Errorf("four workers took %.2fs against %.2fs for one", four.Seconds, one.Seconds)
	}
}
