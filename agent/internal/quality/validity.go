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

// A run counts only when the test worked (docs/plan-measurement-accuracy.md). Above these shares it did not measure what it claims.
const (
	MaxTruncated  = 0.05 // replies cut off by the token limit, of the answered questions
	MaxErrors     = 0.02 // failed requests, of all questions
	MaxUnreadable = 0.05 // answers the grader could not read, of the answered questions
	MaxReasoning  = 0.05 // replies with reasoning while the template switched thinking off, of the answered questions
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

// Answer is the part of a reply a grader reads: without a leading <think> block, which engines that do not split reasoning out
// (reasoning format none) leave in the content, even empty. Whether it held reasoning is judged separately by Reasoned.
func Answer(content string) string {
	return strings.TrimLeft(leadingThink.ReplaceAllString(content, ""), " \t\r\n")
}

// Reasoned reports whether a reply carries reasoning: text in a reasoning field, a non-empty <think> block, or a raw analysis channel.
func Reasoned(content, reasoning string) bool {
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

// Verdict decides whether a finished run counts. Unsupported (the engine did not switch thinking off) comes first, because it explains the
// other symptoms; otherwise every broken threshold is listed.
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
	var reasons []string
	if share(r.Errors, r.Total) > MaxErrors {
		reasons = append(reasons, fmt.Sprintf("%d of %d requests failed", r.Errors, r.Total))
	}
	if !r.Public && share(r.Truncated, answered) > MaxTruncated {
		reasons = append(reasons, fmt.Sprintf("%d of %d replies were cut off by the token limit", r.Truncated, answered))
	}
	if !r.Public && share(r.Unreadable, answered) > MaxUnreadable {
		reasons = append(reasons, fmt.Sprintf("%d of %d answers could not be read", r.Unreadable, answered))
	}
	if len(reasons) > 0 {
		return StatusInvalid, reasons
	}
	return StatusComplete, nil
}

//go:embed *.go grader/Dockerfile grader/*.py
var source embed.FS

var sourceHash = hashQualitySource("")
var coreSourceHash = hashQualitySource("Get-NeedleQuestions.go")

// Template probe fixes can preserve a scoring method when questions, requests and grading are identical.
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
