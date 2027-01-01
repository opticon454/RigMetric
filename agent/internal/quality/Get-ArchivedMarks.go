package quality

import (
	"context"
	"fmt"
	"strings"
)

// ArchivedSample contains only saved marking evidence. Reasoning from a separate field is reflected in the saved flag.
type ArchivedSample struct {
	Seq   int  `json:"seq"`
	OK    bool `json:"ok"`
	Extra struct {
		Response   *string            `json:"response"`
		Reference  *string            `json:"reference"`
		Finish     *string            `json:"finish_reason"`
		Correct    *bool              `json:"correct"`
		Unreadable *bool              `json:"unreadable"`
		Reasoning  *bool              `json:"reasoning"`
		Calls      []ToolCall         `json:"tool_calls"`
		Metrics    map[string]Measure `json:"metrics"`
	} `json:"extra"`
}

type ArchivedMark struct {
	Seq        int                `json:"seq"`
	Correct    bool               `json:"correct"`
	Unreadable bool               `json:"unreadable"`
	Reasoning  bool               `json:"reasoning"`
	Metrics    map[string]Measure `json:"metrics,omitempty"`
}

type ArchivedReplay struct {
	Outcome string         `json:"outcome"`
	Method  string         `json:"method,omitempty"`
	Changes []ArchivedMark `json:"changes,omitempty"`
	Clipped []int          `json:"clipped,omitempty"`
	Skipped []int          `json:"skipped,omitempty"`
}

func Get_ArchivedMarks(ctx context.Context, set Set, qs []Question, archive []ArchivedSample, method string, g Grader) ArchivedReplay {
	out := ArchivedReplay{Outcome: "unchanged"}
	if len(qs) != len(archive) {
		return ArchivedReplay{Outcome: "missing_samples"}
	}
	oldGuesses, newGuesses := NewPyRandom(12345), NewPyRandom(12345)
	mmlu := set.Name == "mmlupro"
	for seq, sample := range archive {
		if seq != sample.Seq {
			return ArchivedReplay{Outcome: "missing_samples"}
		}
		if !sample.OK {
			continue
		}
		q, extra := qs[seq], sample.Extra
		if extra.Response == nil || extra.Finish == nil || extra.Correct == nil || extra.Unreadable == nil || extra.Reasoning == nil ||
			(extra.Reference != nil && *extra.Reference != q.Reference) {
			return ArchivedReplay{Outcome: "missing_or_inconsistent_marks"}
		}
		text := *extra.Response
		answer, inline, marker := splitThinking(text)
		mark := ArchivedMark{Seq: seq, Correct: *extra.Correct, Unreadable: *extra.Unreadable, Reasoning: *extra.Reasoning, Metrics: extra.Metrics}
		if len(text) >= 1500 || (len(text) >= 1498 && strings.HasSuffix(text, "\uFFFD")) {
			out.Clipped = append(out.Clipped, seq)
			if marker {
				out.Skipped = append(out.Skipped, seq)
			}
		} else if marker {
			old, err := gradeReply(ctx, set, g, q, Reply{Text: legacyAnswer(text), ToolCalls: extra.Calls}, *extra.Finish)
			if err != nil {
				return ArchivedReplay{Outcome: "scorer_unavailable"}
			}
			// MMLU guesses are checked in sequence below so earlier changes cannot advance the wrong stream.
			if old.Readable == *extra.Unreadable || (!mmlu || old.Readable) && old.Correct != *extra.Correct ||
				!sameMeasures(old.Metrics, extra.Metrics) {
				return ArchivedReplay{Outcome: "old_mark_does_not_replay"}
			}
			revised, err := gradeReply(ctx, set, g, q, Reply{Text: answer, ToolCalls: extra.Calls}, *extra.Finish)
			if err != nil {
				return ArchivedReplay{Outcome: "scorer_unavailable"}
			}
			mark.Correct = revised.Correct
			mark.Unreadable = !revised.Readable
			mark.Reasoning = *extra.Reasoning || strings.TrimSpace(inline) != ""
			mark.Metrics = revised.Metrics
		}
		if mmlu {
			if *extra.Unreadable && guessMMLU(q, oldGuesses) != *extra.Correct {
				return ArchivedReplay{Outcome: "old_mark_does_not_replay"}
			}
			if mark.Unreadable {
				mark.Correct = guessMMLU(q, newGuesses)
			}
		}
		if mark.Correct != *extra.Correct || mark.Unreadable != *extra.Unreadable ||
			mark.Reasoning != *extra.Reasoning || !sameMeasures(mark.Metrics, extra.Metrics) {
			out.Changes = append(out.Changes, mark)
		}
	}
	if mmlu && len(out.Skipped) != 0 {
		// One unknown readability change can shift the seeded guesses for the rest of the set.
		out.Outcome = "clipped_guess_sequence"
		out.Changes = nil
	} else if len(out.Changes) != 0 {
		out.Outcome = "rescored"
		out.Method = ThinkingMarkerMethod(method, len(out.Skipped) != 0)
	} else if len(out.Skipped) != 0 {
		out.Outcome = "clipped_marker_answers"
	}
	return out
}

func sameMeasures(a, b map[string]Measure) bool {
	if len(a) != len(b) {
		return false
	}
	for name, value := range a {
		if b[name] != value {
			return false
		}
	}
	return true
}

// Get_ArchivedQuestions checks the pinned questions, including their order, before any grade can change.
func Get_ArchivedQuestions(ctx context.Context, name, sample, hash string, size int, datasets Datasets, grader Grader) (Set, []Question, error) {
	set, err := Get(name)
	if err != nil {
		return Set{}, nil, err
	}
	var qs []Question
	switch name {
	case "instructions", "reasoning", "tools", "longcontext", "needle":
		if size < 1 || size > FinalistSize {
			return set, nil, fmt.Errorf("unsupported question count")
		}
		qs = set.Questions(size)
	case "mmlupro":
		if sample == "" {
			sample = "10%"
		}
		set, err = set.WithMMLUSample(sample)
		if err != nil {
			return set, nil, err
		}
		fallthrough
	case "ifeval":
		if datasets.CacheDir == "" {
			return set, nil, fmt.Errorf("pinned public data is required")
		}
		qs, err = set.Public.Questions(ctx, datasets, grader, size)
		if err != nil {
			return set, nil, err
		}
	default:
		return set, nil, fmt.Errorf("the archived set cannot be reproduced")
	}
	if len(qs) != size || QuestionsHash(qs) != hash {
		return set, nil, fmt.Errorf("question count or hash did not match the archive")
	}
	return set, qs, nil
}
