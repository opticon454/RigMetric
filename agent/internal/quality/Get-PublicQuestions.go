package quality

import (
	"bufio"
	"compress/gzip"
	"context"
	"encoding/csv"
	"encoding/json"
	"fmt"
	"io"
	"maps"
	"os"
	"regexp"
	"slices"
	"strings"

	"github.com/parquet-go/parquet-go"
)

const (
	mmluRevision     = "b189ec765aa7ed75c8acfea42df31fdae71f97be"
	gpqaRevision     = "83022cefff930aea54f654c0b282e74b9eeda5c6"
	ifevalRevision   = "966cd89545d6b6acfd7638bc708b98261ca58e84"
	humanEvalVersion = "v0.1.10"
	mbppVersion      = "v0.2.0"
)

type PublicSet struct {
	Dataset  string
	Revision string
	Size     int
	Load     func(context.Context, Datasets, Grader) ([]Question, error)
}

func (p PublicSet) Questions(ctx context.Context, d Datasets, g Grader, size int) ([]Question, error) {
	qs, err := p.Load(ctx, d, g)
	if err != nil {
		return nil, fmt.Errorf("preparing %s: %w", p.Dataset, err)
	}
	if err := checkCount(p.Dataset, len(qs), p.Size); err != nil {
		return nil, err
	}
	if size < 1 || size > p.Size {
		return nil, fmt.Errorf("size must be between 1 and %d", p.Size)
	}
	qs = qs[:size]
	for i := range qs {
		qs[i].Index = i
	}
	return qs, nil
}

func checkCount(split string, got, want int) error {
	if got != want {
		return fmt.Errorf("%s contains %d rows; expected %d at the pinned revision", split, got, want)
	}
	return nil
}

const (
	mmluFullSize    = 12032
	mmluSampleSize  = 1203
	mmluSampleTitle = "MMLU-Pro (10% sample, 1,203 of 12,032 questions; scores within about 3 points of the full set)"
)

// WithMMLUSample selects the pinned MMLU-Pro sample or the entire test split.
func (s Set) WithMMLUSample(mode string) (Set, error) {
	switch mode {
	case "10%":
		return s, nil
	case "full":
		s.Title = "MMLU-Pro (full set, 12,032 questions)"
		s.Public = &PublicSet{s.Public.Dataset, s.Public.Revision, mmluFullSize, loadMMLU(false)}
		return s, nil
	default:
		return Set{}, fmt.Errorf("sample must be \"10%%\" or \"full\"")
	}
}

type mmluRow struct {
	Question string   `parquet:"question"`
	Options  []string `parquet:"options,list"`
	Answer   string   `parquet:"answer"`
	Category string   `parquet:"category"`
	CoT      string   `parquet:"cot_content"`
}

func loadMMLU(sampled bool) func(context.Context, Datasets, Grader) ([]Question, error) {
	return func(ctx context.Context, d Datasets, _ Grader) ([]Question, error) {
		return loadMMLUQuestions(ctx, d, sampled)
	}
}

func loadMMLUQuestions(ctx context.Context, d Datasets, sampled bool) ([]Question, error) {
	splits := make(map[string][]mmluRow)
	for _, split := range []string{"test", "validation"} {
		url := huggingFace + "TIGER-Lab/MMLU-Pro/resolve/" + mmluRevision + "/data/" + split + "-00000-of-00001.parquet"
		path, err := d.Download(ctx, url, false)
		if err != nil {
			return nil, err
		}
		rows, err := parquet.ReadFile[mmluRow](path)
		if err != nil {
			return nil, fmt.Errorf("unreadable MMLU-Pro %s parquet", split)
		}
		splits[split] = rows
	}
	if err := checkCount("MMLU-Pro validation", len(splits["validation"]), 70); err != nil {
		return nil, err
	}
	examples := make(map[string][]mmluRow)
	for _, row := range splits["validation"] {
		examples[row.Category] = append(examples[row.Category], row)
	}
	rows := splits["test"]
	if err := checkCount("MMLU-Pro test", len(rows), mmluFullSize); err != nil {
		return nil, err
	}
	for _, row := range rows {
		if err := checkCount("MMLU-Pro validation category "+row.Category, len(examples[row.Category]), 5); err != nil {
			return nil, err
		}
	}
	if sampled {
		rows = sampleMMLU(rows)
	}
	qs := make([]Question, 0, len(rows))
	for _, row := range rows {
		choices := len(row.Options)
		for _, option := range row.Options {
			if option == "N/A" {
				choices--
			}
		}
		if choices < 2 || choices > len(choiceLetters) || len(row.Answer) != 1 || !strings.Contains(choiceLetters[:choices], row.Answer) {
			return nil, fmt.Errorf("unreadable MMLU-Pro choices or key at row %d", len(qs)+1)
		}
		qs = append(qs, Question{Prompt: mmluPrompt(row, examples[row.Category]), Reference: row.Answer, Meta: map[string]interface{}{"choices": choices}})
	}
	return qs, nil
}

func sampleMMLU(rows []mmluRow) []mmluRow {
	categories := make(map[string][]mmluRow)
	for _, row := range rows {
		categories[row.Category] = append(categories[row.Category], row)
	}
	r := NewPyRandom(Seed)
	out := make([]mmluRow, 0, mmluSampleSize)
	for _, category := range slices.Sorted(maps.Keys(categories)) {
		group := categories[category]
		out = append(out, sample(r, group, (len(group)+5)/10)...)
	}
	shuffle(r, out)
	return out
}

const choiceLetters = "ABCDEFGHIJ"

func mmluPrompt(row mmluRow, examples []mmluRow) string {
	var b strings.Builder
	fmt.Fprintf(&b, "The following are multiple choice questions (with answers) about %s. Think step by step and then output the answer in the format of \"The answer is (X)\" at the end.\n\n", row.Category)
	writeExample := func(q mmluRow, cot string) {
		fmt.Fprintf(&b, "Question: %s\nOptions: ", q.Question)
		n := 0
		for _, option := range q.Options {
			if option != "N/A" {
				fmt.Fprintf(&b, "%c. %s\n", choiceLetters[n], option)
				n++
			}
		}
		fmt.Fprintf(&b, "Answer: %s\n\n", strings.TrimPrefix(cot, "A: "))
	}
	for _, example := range examples {
		writeExample(example, example.CoT)
	}
	writeExample(row, "Let's think step by step.")
	return b.String()
}

var (
	mmluAnswers = []*regexp.Regexp{
		regexp.MustCompile(`answer is \(?([A-J])\)?`),
		regexp.MustCompile(`.*[aA]nswer:\s*([A-J])`),
	}
	mmluLastLetter = regexp.MustCompile(`\b[A-J]\b`)
	gpqaAnswers    = []*regexp.Regexp{
		regexp.MustCompile(`answer is \((.)\)`),
		regexp.MustCompile(`Answer: \((.)\)`),
		regexp.MustCompile(`answer: \((.)\)`),
		regexp.MustCompile(`answer \((.)\)`),
		regexp.MustCompile(`\((.)\)`),
	}
)

func extractMMLU(text string) string {
	text = strings.ReplaceAll(text, "**", "")
	for _, pattern := range mmluAnswers {
		if match := pattern.FindStringSubmatch(text); match != nil {
			return match[1]
		}
	}
	letters := mmluLastLetter.FindAllString(text, -1)
	if len(letters) > 0 {
		return letters[len(letters)-1]
	}
	return ""
}

func extractGPQA(text string) string {
	for _, pattern := range gpqaAnswers {
		if match := pattern.FindStringSubmatch(text); match != nil && strings.Contains("ABCD", match[1]) {
			return match[1]
		}
	}
	return ""
}

func loadGPQA(ctx context.Context, d Datasets, _ Grader) ([]Question, error) {
	path, err := d.Download(ctx, huggingFace+"Idavidrein/gpqa/resolve/"+gpqaRevision+"/gpqa_diamond.csv", true)
	if err != nil {
		return nil, err
	}
	f, err := os.Open(path)
	if err != nil {
		return nil, err
	}
	defer f.Close()
	rows, err := csv.NewReader(f).ReadAll()
	if err != nil || len(rows) == 0 {
		return nil, fmt.Errorf("unreadable GPQA Diamond CSV")
	}
	columns := make([]int, 0, 5)
	for _, key := range []string{"Question", "Incorrect Answer 1", "Incorrect Answer 2", "Incorrect Answer 3", "Correct Answer"} {
		i := slices.Index(rows[0], key)
		if i < 0 {
			return nil, fmt.Errorf("GPQA Diamond CSV is missing the %s column", key)
		}
		columns = append(columns, i)
	}
	qs := make([]Question, 0, len(rows)-1)
	for i, row := range rows[1:] {
		q := gpqaQuestion(i, row[columns[0]], []string{row[columns[1]], row[columns[2]], row[columns[3]], row[columns[4]]})
		qs = append(qs, q)
	}
	return qs, nil
}

func gpqaQuestion(index int, question string, choices []string) Question {
	order := []int{0, 1, 2, 3}
	shuffle(NewPyRandom(Seed+uint64(index)), order)
	prompt := fmt.Sprintf("What is the correct answer to this question: %s\n\nChoices:\n(A) %s\n(B) %s\n(C) %s\n(D) %s\nLet's think step by step. Give your final answer in the format \"The correct answer is (X)\".",
		question, choices[order[0]], choices[order[1]], choices[order[2]], choices[order[3]])
	return Question{Prompt: prompt, Reference: string(choiceLetters[slices.Index(order, 3)])}
}

type publicRow struct {
	ID         string `json:"task_id"`
	Key        *int   `json:"key"`
	Prompt     string `json:"prompt"`
	EntryPoint string `json:"entry_point"`
}

func loadJSONLines(path string, compressed bool, visit func([]byte) error) error {
	f, err := os.Open(path)
	if err != nil {
		return err
	}
	defer f.Close()
	var in io.Reader = f
	if compressed {
		z, err := gzip.NewReader(f)
		if err != nil {
			return err
		}
		defer z.Close()
		in = z
	}
	sc := bufio.NewScanner(in)
	sc.Buffer(make([]byte, 4096), 8<<20)
	for sc.Scan() {
		if err := visit(sc.Bytes()); err != nil {
			return err
		}
	}
	return sc.Err()
}

// One EvalPlus release row has infinite values accepted by the official Python loader.
var evalPlusJSONToken = regexp.MustCompile(`"(?:[^"\\]|\\.)*"|-?Infinity|NaN`)

func evalPlusMetadata(line []byte) []byte {
	return evalPlusJSONToken.ReplaceAllFunc(line, func(token []byte) []byte {
		if token[0] == '"' {
			return token
		}
		return []byte("null")
	})
}

func loadPublicText(url, set string) func(context.Context, Datasets, Grader) ([]Question, error) {
	return func(ctx context.Context, d Datasets, _ Grader) ([]Question, error) {
		path, err := d.Download(ctx, url, false)
		if err != nil {
			return nil, err
		}
		var qs []Question
		seen := make(map[string]bool)
		err = loadJSONLines(path, set != "ifeval", func(line []byte) error {
			var row publicRow
			metadata := line
			if set != "ifeval" && !json.Valid(line) {
				metadata = evalPlusMetadata(line)
			}
			if err := json.Unmarshal(metadata, &row); err != nil || strings.TrimSpace(row.Prompt) == "" {
				return fmt.Errorf("unreadable record at row %d", len(qs)+1)
			}
			id := row.ID
			if set == "ifeval" && row.Key != nil {
				id = fmt.Sprint(*row.Key)
			}
			if id == "" || seen[id] {
				return fmt.Errorf("missing or duplicate task ID at row %d", len(qs)+1)
			}
			seen[id] = true
			q := Question{Prompt: row.Prompt, Meta: map[string]interface{}{"task": json.RawMessage(slices.Clone(line))}}
			if set != "ifeval" {
				if row.EntryPoint == "" {
					return fmt.Errorf("missing entry point at row %d", len(qs)+1)
				}
				q.Meta["task"] = string(line)
				q.System = "You are a helpful assistant good at coding."
				q.Prompt = "Please provide a self-contained Python script that solves the following problem in a markdown code block:\n```python\n" + strings.TrimSpace(row.Prompt) + "\n```"
			}
			qs = append(qs, q)
			return nil
		})
		return qs, err
	}
}

func init() {
	for _, cfg := range []struct {
		name, title string
		public      PublicSet
		tokens      int
		extract     func(string) string
	}{
		{"mmlupro", mmluSampleTitle, PublicSet{"TIGER-Lab/MMLU-Pro", mmluRevision, mmluSampleSize, loadMMLU(true)}, 4000, extractMMLU},
		{"gpqa", "GPQA Diamond", PublicSet{"Idavidrein/gpqa", gpqaRevision, 198, loadGPQA}, 4096, extractGPQA},
		{"ifeval", "IFEval", PublicSet{"google/IFEval", ifevalRevision, 541, loadPublicText(huggingFace+"google/IFEval/resolve/"+ifevalRevision+"/ifeval_input_data.jsonl", "ifeval")}, 4096, nil},
		{"humanevalplus", "HumanEval+", PublicSet{"EvalPlus/HumanEval+", humanEvalVersion, 164, loadPublicText("https://github.com/evalplus/humanevalplus_release/releases/download/"+humanEvalVersion+"/HumanEvalPlus.jsonl.gz", "humanevalplus")}, 4096, nil},
		{"mbppplus", "MBPP+", PublicSet{"EvalPlus/MBPP+", mbppVersion, 378, loadPublicText("https://github.com/evalplus/mbppplus_release/releases/download/"+mbppVersion+"/MbppPlus.jsonl.gz", "mbppplus")}, 4096, nil},
	} {
		set := Set{Name: cfg.name, Title: cfg.title, Public: &cfg.public, MaxTokens: cfg.tokens, ThinkingTokens: 16384}
		if cfg.extract != nil {
			set.Grade = func(_ context.Context, _ Grader, q Question, reply Reply) (bool, error) {
				return cfg.extract(reply.Text) == q.Reference, nil
			}
			set.Readable = func(reply Reply) bool { return cfg.extract(reply.Text) != "" }
		} else {
			set.Code = true
			set.Score = scorePublic(cfg.name)
		}
		register(set)
	}
}
