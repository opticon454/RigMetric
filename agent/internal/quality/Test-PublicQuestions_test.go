package quality

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
	"net/http/httptest"
	"os"
	"os/exec"
	"reflect"
	"strings"
	"sync/atomic"
	"testing"
)

func TestPublicPromptAndExtraction(t *testing.T) {
	row := mmluRow{Question: "query?", Options: []string{"one", "N/A", "two"}, Category: "math", Answer: "B"}
	example := mmluRow{Question: "example?", Options: []string{"three", "four"}, CoT: "A: worked example"}
	got := mmluPrompt(row, []mmluRow{example})
	want := "The following are multiple choice questions (with answers) about math. Think step by step and then output the answer in the format of \"The answer is (X)\" at the end.\n\n" +
		"Question: example?\nOptions: A. three\nB. four\nAnswer: worked example\n\nQuestion: query?\nOptions: A. one\nB. two\nAnswer: Let's think step by step.\n\n"
	if got != want {
		t.Fatalf("prompt mismatch: %q", got)
	}
	for _, test := range []struct {
		in, out string
		read    func(string) string
	}{
		{"Mention A first. **The answer is (C)**", "C", extractMMLU},
		{"Some work. Answer: D", "D", extractMMLU},
		{"A\nB", "B", extractMMLU},
		{"no answer", "", extractMMLU},
		{"Choice (A) is wrong. The correct answer is (B)", "B", extractGPQA},
		{"Answer: (D)", "D", extractGPQA},
		{"answer is (E)", "", extractGPQA},
	} {
		if got := test.read(test.in); got != test.out {
			t.Errorf("%q yielded %q, want %q", test.in, got, test.out)
		}
	}
	choices := []string{"wrong1", "wrong2", "wrong3", "right"}
	q := gpqaQuestion(0, "query?", choices)
	if q.Prompt != gpqaQuestion(0, "query?", choices).Prompt || !strings.Contains(q.Prompt, "("+q.Reference+") right") ||
		q.Prompt == gpqaQuestion(1, "query?", choices).Prompt {
		t.Errorf("GPQA choices must be shuffled reproducibly with the right key")
	}
	if MethodID("gpqa", "q", "t", "one") == MethodID("gpqa", "q", "t", "two") {
		t.Error("different dataset revisions need different method IDs")
	}
}

func TestMMLUSampleIsStratifiedAndFixed(t *testing.T) {
	var rows []mmluRow
	for category, size := range []int{100, 46, 34} {
		for i := range size {
			rows = append(rows, mmluRow{Category: fmt.Sprint(category), Question: fmt.Sprint(i)})
		}
	}
	draw := sampleMMLU(rows)
	if !reflect.DeepEqual(draw, sampleMMLU(rows)) {
		t.Fatal("the same input yielded different questions")
	}
	counts := make(map[string]int)
	seen := make(map[[2]string]bool)
	for _, row := range draw {
		counts[row.Category]++
		key := [2]string{row.Category, row.Question}
		if seen[key] {
			t.Fatalf("duplicate question %v", key)
		}
		seen[key] = true
	}
	if want := map[string]int{"0": 10, "1": 5, "2": 3}; !reflect.DeepEqual(counts, want) {
		t.Fatalf("sample sizes = %v, want %v", counts, want)
	}
}

func TestPublicDatasetRetriesAndCaches(t *testing.T) {
	var requests atomic.Int32
	s := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if requests.Add(1) == 1 {
			w.Header().Set("Retry-After", "1")
			w.WriteHeader(http.StatusTooManyRequests)
			return
		}
		_, _ = w.Write([]byte("dataset"))
	}))
	defer s.Close()
	d := Datasets{CacheDir: t.TempDir(), HTTP: s.Client()}
	for range 2 {
		path, err := d.Download(context.Background(), s.URL, false)
		if err != nil {
			t.Fatal(err)
		}
		if content, err := os.ReadFile(path); err != nil || string(content) != "dataset" {
			t.Fatalf("cached file: %q, %v", content, err)
		}
	}
	if requests.Load() != 2 {
		t.Fatalf("expected retry and cache hit, got %d requests", requests.Load())
	}
	if _, err := d.Download(context.Background(), s.URL, true); !errors.Is(err, ErrDatasetAccess) {
		t.Fatalf("access without token: %v", err)
	}
	p := PublicSet{Dataset: "fixture", Revision: "pinned", Size: 2, Load: func(context.Context, Datasets, Grader) ([]Question, error) {
		return []Question{{Prompt: "only one"}}, nil
	}}
	if _, err := p.Questions(context.Background(), d, nil, 1); err == nil || !strings.Contains(err.Error(), "expected 2") {
		t.Fatalf("smoke test bypassed the full row count: %v", err)
	}
}

func officialSandbox(t *testing.T) *DockerGrader {
	t.Helper()
	if out, err := exec.Command("docker", "version", "--format", "{{.Server.Os}}").Output(); err != nil || strings.TrimSpace(string(out)) != "linux" {
		t.Skip("a Docker that runs Linux containers is not available")
	}
	g := &DockerGrader{}
	if err := g.EnsureImage(context.Background()); err != nil {
		t.Fatal(err)
	}
	return g
}

func TestDockerOfficialScorers(t *testing.T) {
	g := officialSandbox(t)
	ctx := context.Background()
	for _, name := range []string{"humanevalplus", "mbppplus", "ifeval", "bfcl"} {
		t.Run(name, func(t *testing.T) {
			var task string
			var good, bad Reply
			switch name {
			case "humanevalplus", "mbppplus":
				task = `{"task_id":"Mbpp/1","entry_point":"solve","prompt":"def helper(n):\n    return n + 1\n\ndef solve(n):\n    'Increment n.'\n","canonical_solution":"    return helper(n)\n","base_input":[[3]],"plus_input":[[10]],"atol":0}`
				good = Reply{Text: "```python3\ndef solve(n):\n    return helper(n)\n```"}
				bad = Reply{Text: "```\ndef solve(n):\n    return 4\n```"}
			case "ifeval":
				task = `{"key":1,"prompt":"Write at least two sentences.","instruction_id_list":["length_constraints:number_sentences"],"kwargs":[{"num_sentences":2,"relation":"at least"}]}`
				good = Reply{Text: "The dog barked. The cat ran."}
				bad = Reply{Text: "The dog barked."}
			case "bfcl":
				task = `{"category":"simple_python","function":[{"name":"read.value","parameters":{"properties":{"id":{"type":"integer"}},"required":["id"]}}],"ground_truth":[{"read.value":{"id":[7]}}]}`
				good = Reply{ToolCalls: []ToolCall{{Name: "read_value", Arguments: `{"id":7}`}}}
				bad = Reply{ToolCalls: []ToolCall{{Name: "read_value", Arguments: `{"id":5}`}}}
			}
			set, _ := Get(name)
			q := Question{Meta: map[string]interface{}{"task": json.RawMessage(task)}}
			if name == "bfcl" {
				for _, category := range []string{"simple_python", "irrelevance"} {
					broken := Reply{ToolCalls: []ToolCall{{Name: "read_value", Arguments: `{"id":`}}}
					q := Question{Meta: map[string]interface{}{"task": map[string]string{"category": category}}}
					score, err := set.Score(ctx, g, q, broken)
					if err != nil || score.Correct || score.Readable || score.Metrics[category] != (Measure{0, 1}) {
						t.Errorf("malformed %s call should count as unreadable and wrong: %+v, %v", category, score, err)
					}
				}
			}
			for _, test := range []struct {
				reply Reply
				want  bool
			}{{good, true}, {bad, false}} {
				score, err := set.Score(ctx, g, q, test.reply)
				if err != nil || score.Correct != test.want || !score.Readable || len(score.Metrics) == 0 {
					t.Errorf("wanted correct=%v, received %+v, %v", test.want, score, err)
				}
				if (name == "humanevalplus" || name == "mbppplus") && score.Metrics["base_pass_at_1"] != (Measure{1, 1}) {
					t.Errorf("base tests should pass both candidates: %+v", score)
				}
			}
		})
	}
}

func TestPinnedPublicDownloads(t *testing.T) {
	if os.Getenv("RIGMETRIC_VERIFY_PUBLIC_DOWNLOADS") != "1" {
		t.Skip("opt in to downloading pinned public sets")
	}
	cache, err := os.UserCacheDir()
	if err != nil {
		t.Fatal(err)
	}
	d := Datasets{CacheDir: cache + "/rigmetric-public-verification", Token: os.Getenv("HF_TOKEN")}
	for _, name := range Names() {
		set, _ := Get(name)
		if set.Public == nil {
			continue
		}
		t.Run(name, func(t *testing.T) {
			var g Grader
			if name == "bfcl" {
				g = officialSandbox(t)
			}
			qs, err := set.Public.Questions(context.Background(), d, g, set.Public.Size)
			if errors.Is(err, ErrDatasetAccess) {
				t.Skip(err)
			}
			if err != nil {
				t.Fatal(err)
			}
			t.Logf("checked %d rows at %s", len(qs), set.Public.Revision)
			if name == "mmlupro" {
				full, err := set.WithMMLUSample("full")
				if err != nil {
					t.Fatal(err)
				}
				all, err := full.Public.Questions(context.Background(), d, g, full.Public.Size)
				if err != nil {
					t.Fatal(err)
				}
				sampleHash, fullHash := QuestionsHash(qs), QuestionsHash(all)
				t.Logf("sample hash %s, full hash %s", sampleHash, fullHash)
				tpl := TemplateHash(set.Template(false))
				if sampleHash != "441728027cbd86fe641339267ea8b427187b0d4f90b7ad62cc291bc1f85293ab" {
					t.Fatalf("the pinned sample changed: %s", sampleHash)
				}
				if len(qs) != 1203 || len(all) != 12032 || MethodID(name, sampleHash, tpl) == MethodID(name, fullHash, tpl) {
					t.Fatalf("wrong set sizes or shared methods: sample %d, full %d", len(qs), len(all))
				}
			}
			if name == "humanevalplus" || name == "mbppplus" {
				g = officialSandbox(t)
				var task struct {
					Prompt            string `json:"prompt"`
					CanonicalSolution string `json:"canonical_solution"`
				}
				if err := json.Unmarshal([]byte(qs[0].Meta["task"].(string)), &task); err != nil {
					t.Fatal("unreadable release canonical solution")
				}
				if task.CanonicalSolution == "" {
					t.Fatal("release is missing its canonical solution")
				}
				score, err := set.Score(context.Background(), g, qs[0], Reply{Text: "```py\n" + task.Prompt + task.CanonicalSolution + "\n```"})
				if err != nil || !score.Correct {
					t.Fatalf("release canonical solution: %+v, %v", score, err)
				}
			}
		})
	}
}
