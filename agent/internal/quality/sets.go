package quality

import (
	"context"
	"fmt"
	"hash/crc32"
	"regexp"
	"sort"
	"strconv"
	"strings"
)

// Seed is the published seed every set is generated from. Changing it makes new sets, which are compared only within themselves.
const Seed uint64 = 20261127

// Screen and finalist sizes: every model gets the same number of questions (docs/plan-measurement-accuracy.md).
const (
	ScreenSize   = 100
	FinalistSize = 500
)

// Set describes one question set: how its questions are built, its reply budget and how it is graded.
type Set struct {
	Public             *PublicSet
	Score              func(context.Context, Grader, Question, Reply) (Score, error)
	Name               string
	Title              string
	MinContext         int  // known minimum context for the entire set
	MinThinkingContext int  // higher minimum when the set needs room for reasoning
	MaxTokens          int  // reply budget with thinking off
	ThinkingTokens     int  // reply budget with thinking on, which has to hold the reasoning as well
	Code               bool // uses the offline scoring sandbox
	Tools              bool // the questions offer tools, so the engine has to return the model's tool calls
	Build              func(r *PyRandom, size int) []Question
	Grade              func(ctx context.Context, g Grader, q Question, reply Reply) (bool, error)
	Readable           func(reply Reply) bool // whether the reply holds an answer at all; a wrong answer is readable, a missing one is not
	// SelfTest proves the set before a model sees it: every reference answer passes and a wrong answer fails.
	SelfTest func(ctx context.Context, g Grader, qs []Question) error
}

var sets = map[string]Set{}

func register(s Set) { sets[s.Name] = s }

// Get returns a set by name.
func Get(name string) (Set, error) {
	s, ok := sets[name]
	if !ok {
		return Set{}, fmt.Errorf("unknown quality set %q", name)
	}
	return s, nil
}

// Names lists the registered sets.
func Names() []string {
	var out []string
	for n := range sets {
		out = append(out, n)
	}
	sort.Strings(out)
	return out
}

// Questions builds the first size questions of a set. A smaller size is always the start of a larger one, so the screen's questions are
// the first ones the finalists answer too.
func (s Set) Questions(size int) []Question {
	qs := s.Build(NewPyRandom(Seed+uint64(crc32.ChecksumIEEE([]byte(s.Name)))), size)
	for i := range qs {
		qs[i].Index = i
	}
	return qs
}

// ContextNeeds is the total context a set needs in the selected thinking mode.
func (s Set) ContextNeeds(thinking bool) int {
	if thinking {
		return max(s.MinContext, s.MinThinkingContext)
	}
	return s.MinContext
}

// Template is the request template for every question of every set. Thinking off is greedy with a fixed seed. Thinking on, for models
// that cannot switch it off, leaves sampling to the engine, which is configured with the model's published settings; those results are
// compared only with other thinking-on results (the template is part of the method ID).
func Template(maxTokens int, thinking bool) map[string]interface{} {
	if thinking {
		return map[string]interface{}{"chat_template_kwargs": map[string]interface{}{"enable_thinking": true}, "seed": Seed, "max_tokens": maxTokens, "stream": false}
	}
	return map[string]interface{}{"temperature": 0, "top_p": 1, "top_k": 1, "presence_penalty": 0, "reasoning_effort": "none",
		"chat_template_kwargs": map[string]interface{}{"enable_thinking": false}, "seed": Seed, "max_tokens": maxTokens, "stream": false}
}

// answerInstruction ends every question that is graded on a final answer.
const answerInstruction = `Finish with a final line of the form "Answer: <answer>".`

var (
	answerLine = regexp.MustCompile(`(?i)\banswer\s*:\s*(.*\S)`)
	bareNumber = regexp.MustCompile(`^(?:\$)?-?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?$`)
	numberRe   = regexp.MustCompile(`-?\d[\d,]*(?:\.\d+)?`)
	nonWord    = regexp.MustCompile(`[^a-z0-9]+`)
)

// FinalAnswer is the text after the last "Answer:" in a reply, without markdown emphasis, quotes or a closing full stop.
func FinalAnswer(text string) (string, bool) {
	m := answerLine.FindAllStringSubmatch(text, -1)
	if len(m) == 0 {
		return "", false
	}
	a := trimAnswer(m[len(m)-1][1])
	return a, a != ""
}

func trimAnswer(text string) string {
	a := strings.TrimSpace(strings.Trim(strings.TrimSpace(text), "*_`\"'"))
	return strings.TrimSpace(strings.TrimRight(a, ".*_`"))
}

// ParseNumber reads the first number in a final answer ("$1,250", "12 minutes").
func ParseNumber(answer string) (float64, bool) {
	m := numberRe.FindString(answer)
	if m == "" {
		return 0, false
	}
	v, err := strconv.ParseFloat(strings.ReplaceAll(m, ",", ""), 64)
	return v, err == nil
}

func words(s string) string {
	return " " + strings.TrimSpace(nonWord.ReplaceAllString(strings.ToLower(s), " ")) + " "
}

// MatchOption is true when the answer names the reference and none of the other options, as whole words.
func MatchOption(answer, reference string, options []string) bool {
	a := words(answer)
	if !strings.Contains(a, words(reference)) {
		return false
	}
	for _, o := range options {
		if !strings.EqualFold(o, reference) && strings.Contains(a, words(o)) && !strings.Contains(words(reference), words(o)) {
			return false
		}
	}
	return true
}

// scoreFinal also accepts a bare number or a single named option. It does not infer answers from prose.
func scoreFinal(_ context.Context, _ Grader, q Question, reply Reply) (Score, error) {
	a, labelled := FinalAnswer(reply.Text)
	if !labelled {
		a = trimAnswer(reply.Text)
	}
	if q.Meta["number"] == true {
		want, err := strconv.ParseFloat(q.Reference, 64)
		if err != nil {
			return Score{}, fmt.Errorf("question %d has an unreadable reference %q", q.Index, q.Reference)
		}
		if !labelled && !bareNumber.MatchString(a) {
			return Score{}, nil
		}
		got, ok := ParseNumber(a)
		return Score{Correct: ok && got == want, Readable: labelled || ok}, nil
	}
	opts, _ := q.Meta["options"].([]string)
	if labelled {
		return Score{Correct: MatchOption(a, q.Reference, opts), Readable: true}, nil
	}
	for _, option := range opts {
		if strings.EqualFold(a, option) {
			return Score{Correct: option == q.Reference, Readable: true}, nil
		}
	}
	return Score{}, nil
}

// selfTestFinal checks that each reference answer passes and a wrong one fails, and that options are unambiguous.
func selfTestFinal(set string) func(context.Context, Grader, []Question) error {
	return func(ctx context.Context, g Grader, qs []Question) error {
		for _, q := range qs {
			if score, err := scoreFinal(ctx, g, q, Reply{Text: "Working.\nAnswer: " + q.Reference}); err != nil || !score.Correct {
				return fmt.Errorf("%s question %d: the reference answer %q does not pass (%v)", set, q.Index, q.Reference, err)
			}
			wrong := "Answer: none of these"
			if q.Meta["number"] == true {
				v, _ := strconv.ParseFloat(q.Reference, 64)
				wrong = "Answer: " + strconv.FormatFloat(v+1, 'f', -1, 64)
			} else if opts, _ := q.Meta["options"].([]string); len(opts) > 1 {
				for _, o := range opts {
					if o != q.Reference {
						wrong = "Answer: " + o
						break
					}
				}
			}
			if score, _ := scoreFinal(ctx, g, q, Reply{Text: wrong}); score.Correct {
				return fmt.Errorf("%s question %d: a wrong answer (%q) passes", set, q.Index, wrong)
			}
		}
		return nil
	}
}

// pick returns a random element.
func pick[T any](r *PyRandom, list []T) T { return list[r.Choice(len(list))] }

// shuffle puts a slice in random order (Fisher-Yates, as Python's random.shuffle).
func shuffle[T any](r *PyRandom, list []T) {
	for i := len(list) - 1; i > 0; i-- {
		j := r.RandBelow(i + 1)
		list[i], list[j] = list[j], list[i]
	}
}

// sample returns k different elements in random order.
func sample[T any](r *PyRandom, list []T, k int) []T {
	idx := r.Sample(len(list), k)
	out := make([]T, len(idx))
	for i, n := range idx {
		out[i] = list[n]
	}
	return out
}

func chance(r *PyRandom, percent int) bool { return r.RandBelow(100) < percent }

func capitalise(s string) string {
	if s == "" {
		return s
	}
	return strings.ToUpper(s[:1]) + s[1:]
}
