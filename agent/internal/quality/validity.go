package quality

import (
	"crypto/sha256"
	"embed"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"io/fs"
	"regexp"
	"sort"
	"strings"
)

// A run counts only when the test worked (docs/plan-measurement-accuracy.md).
const (
	MaxErrors    = 0.02 // failed requests, of all questions
	MaxReasoning = 0.05 // replies with reasoning while the template switched thinking off, of the answered questions
)

// Run statuses beside complete: invalid means the test did not work; unsupported means the engine cannot do what the test needs.
const (
	StatusComplete    = "complete"
	StatusInvalid     = "invalid"
	StatusUnsupported = "unsupported"
)

// thinkBlock matches a <think> block left in the content; an empty one (some templates emit it with thinking off) is not reasoning.
var thinkBlock = regexp.MustCompile(`(?s)<think>(.*?)(</think>|$)`)

// leadingThink is a <think> block at the start of a reply, closed or cut off.
var leadingThink = regexp.MustCompile(`^\s*<think>(?s:.*?)(?:</think>|$)`)

func legacyAnswer(content string) string {
	return strings.TrimLeft(leadingThink.ReplaceAllString(content, ""), " \t\r\n")
}

// splitThinking handles templates whose opening token stayed in the prompt.
func splitThinking(content string) (answer, reasoning string, found bool) {
	answer = legacyAnswer(content)
	before, after, present := strings.Cut(answer, "</think>")
	if present && !strings.Contains(before, "<think>") {
		return strings.TrimLeft(after, " \t\r\n"), before, true
	}
	if before, after, present = strings.Cut(answer, "<|END_THINKING|>"); present {
		before = strings.TrimPrefix(before, "<|START_THINKING|>")
		after = strings.TrimLeft(after, " \t\r\n")
		after = strings.TrimPrefix(after, "<|START_TEXT|>")
		after = strings.TrimSuffix(strings.TrimRight(after, " \t\r\n"), "<|END_TEXT|>")
		return strings.TrimLeft(after, " \t\r\n"), before, true
	}
	if strings.HasPrefix(answer, "<|channel|>analysis") {
		if before, after, present = strings.Cut(answer, "<|channel|>final<|message|>"); present {
			return strings.TrimLeft(after, " \t\r\n"), before, true
		}
	}
	return answer, "", false
}

// Answer returns the final text the grader reads.
func Answer(content string) string {
	answer, _, _ := splitThinking(content)
	return answer
}

// Reasoned reports whether a reply contains reasoning, including before an unmatched closing tag.
func Reasoned(content, reasoning string) bool {
	_, inline, _ := splitThinking(content)
	return strings.TrimSpace(inline) != "" || legacyReasoned(content, reasoning)
}

func legacyReasoned(content, reasoning string) bool {
	if strings.TrimSpace(reasoning) != "" || strings.Contains(content, "<|channel|>analysis") {
		return true
	}
	for _, m := range thinkBlock.FindAllStringSubmatch(content, -1) {
		if strings.TrimSpace(m[1]) != "" {
			return true
		}
	}
	return false
}

// ThinkingMarkerMethod keeps unchanged runs on their existing test version.
func ThinkingMarkerMethod(method string, clipped ...int) string {
	h := sha256.New()
	fmt.Fprint(h, "thinking-markers-v1\x00", method)
	if len(clipped) != 0 {
		fmt.Fprint(h, "\x00partial")
		for _, seq := range clipped {
			fmt.Fprintf(h, "\x00%d", seq)
		}
	}
	return hex.EncodeToString(h.Sum(nil)[:16])
}

// Verdict decides whether a finished run counts. Unsupported (the engine did not switch thinking off) comes first, because it explains the
// other symptoms.
func Verdict(r Result) (string, []string) {
	answered := r.Answered()
	share := func(n, of int) float64 {
		if of == 0 {
			return 0
		}
		return float64(n) / float64(of)
	}
	if !r.Thinking && share(r.Reasoning, answered) > MaxReasoning {
		return StatusUnsupported, []string{fmt.Sprintf("thinking was not switched off: %d of %d replies reasoned", r.Reasoning, answered)}
	}
	if share(r.Errors, r.Total) > MaxErrors {
		return StatusInvalid, []string{fmt.Sprintf("%d of %d requests failed", r.Errors, r.Total)}
	}
	if !r.Public && answered <= 0 {
		return StatusInvalid, []string{"no questions were answered"}
	}
	return StatusComplete, nil
}

//go:embed *.go grader/Dockerfile grader/*.py
var source embed.FS

var sourceHash = hashQualitySource("")
var coreSourceHash = hashQualitySource("Get-NeedleQuestions.go")

// Compatibility entries preserve a scoring method when questions, requests and grading are identical.
// Match complete source digests so any later scoring change gets a new method ID.
//
//go:embed Get-MethodCompatibility.json
var methodCompatibilityJSON []byte

var methodCompatibility = func() map[string]string {
	var digests map[string]string
	if err := json.Unmarshal(methodCompatibilityJSON, &digests); err != nil {
		panic(err)
	}
	return digests
}()

// hashQualitySource covers the package code and sandbox Dockerfile, excluding tests and any set-specific file named by the caller.
func hashQualitySource(exclude string) string {
	var names []string
	_ = fs.WalkDir(source, ".", func(p string, d fs.DirEntry, err error) error {
		if err == nil && !d.IsDir() && p != exclude && !strings.HasSuffix(p, "_test.go") {
			names = append(names, p)
		}
		return nil
	})
	sort.Strings(names)
	h := sha256.New()
	for _, n := range names {
		b, _ := source.ReadFile(n)
		fmt.Fprintf(h, "%s\x00%d\x00", n, len(b))
		h.Write(b)
	}
	return hex.EncodeToString(h.Sum(nil))
}

// MethodID identifies everything that defines a quality run: the set, its questions, the request template and the code that builds and grades
// them. Results are compared only within one method ID, so a changed test can never be mixed with the old one.
func MethodID(set, questionsSHA, templateSHA string, revision ...string) string {
	codeHash := coreSourceHash
	if set == "needle" {
		codeHash = sourceHash
	}
	if registered := sets[set]; registered.Public != nil {
		if previous := methodCompatibility["public:"+codeHash]; previous != "" {
			codeHash = previous
		}
	}
	if previous := methodCompatibility[codeHash]; previous != "" {
		codeHash = previous
	}
	if set != "needle" && codeHash == needleReleaseCoreHash {
		codeHash = preNeedleCoreHash
	}
	parts := append([]string{"quality", set, questionsSHA, templateSHA, codeHash}, revision...)
	sum := sha256.Sum256([]byte(strings.Join(parts, "\x00")))
	return hex.EncodeToString(sum[:16])
}
