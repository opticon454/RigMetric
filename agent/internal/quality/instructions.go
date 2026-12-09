package quality

import (
	"context"
	"encoding/json"
	"fmt"
	"regexp"
	"strings"
	"unicode"
)

// constraint is one checkable instruction: the text shown, the check, and how to break a reply that meets it (for the self-test).
type constraint struct {
	ID    string
	Text  string
	Check func(reply string) bool
	Break func(reply string) string
}

var (
	topics = strings.Split("lighthouses,honey bees,tea ceremonies,city parks,river ferries,origami,public libraries,night markets,kite flying,sourdough bread,"+
		"bicycle repair,tide pools,stone bridges,board games,street murals,beekeeping,mountain huts,paper maps,vintage radios,community gardens,"+
		"glassblowing,migrating birds,clock towers,sailing knots,desert plants,folk music,puppet theatre,rock pools,windmills,handmade pottery", ",")
	writingKinds  = []string{"a short essay", "a blog post", "a letter to a friend", "a short guide", "a newsletter item"}
	includeWords  = strings.Fields("lantern orbit velvet compass harvest glacier ribbon meadow signal timber puzzle voyage")
	avoidWords    = strings.Fields("very really just thing good important also")
	repeatWords   = strings.Fields("community patience design craft balance")
	startWords    = strings.Fields("Certainly Today Imagine Honestly")
	endPhrases    = []string{"Is there anything else I can help with?", "Thanks for reading.", "That is all for now."}
	sentenceBank  = []string{"%s has a long history that many people find surprising.", "People who study %s often start with simple questions.", "There are many ways to learn more about %s.", "Most experts agree that %s rewards careful attention.", "A small change in how we think about %s can make a big difference.", "Books and museums offer a closer look at %s.", "Some of the best ideas about %s came from ordinary people.", "Learning about %s can be a fun weekend project.", "Every region has its own stories about %s.", "The details of %s are easy to overlook at first.", "Many families share their own memories of %s.", "With a little practice anyone can explain %s to a friend."}
	wordRe        = regexp.MustCompile(`[A-Za-z0-9']+`)
	bulletLine    = regexp.MustCompile(`(?m)^\s*[-*\x{2022}]\s+\S`)
	blankLine     = regexp.MustCompile(`\n\s*\n`)
	titleRe       = regexp.MustCompile(`<<[^<>\n]+>>`)
	jsonFence     = regexp.MustCompile("(?s)^```(?:json)?\\s*(.*?)\\s*```$")
	conflictsWith = map[string][]string{ // pairs that cannot both be met, or that a reference reply cannot show together
		"json":    {"bullets", "paragraphs", "title", "start", "end", "postscript", "quotes", "lowercase", "uppercase", "nocommas"},
		"bullets": {"paragraphs", "quotes"}, "lowercase": {"uppercase", "start", "end", "postscript"}, "uppercase": {"start", "end", "postscript"},
		"quotes": {"start", "end", "postscript"}, "end": {"postscript"}, "minwords": {"maxwords"},
	}
)

func clashes(a, b string) bool {
	for _, x := range conflictsWith[a] {
		if x == b {
			return true
		}
	}
	for _, x := range conflictsWith[b] {
		if x == a {
			return true
		}
	}
	return false
}

func countWords(s string) int { return len(wordRe.FindAllString(s, -1)) }

func hasWord(s, w string) bool {
	return regexp.MustCompile(`(?i)\b` + regexp.QuoteMeta(w) + `\b`).MatchString(s)
}

func wordCount(s, w string) int {
	return len(regexp.MustCompile(`(?i)\b`+regexp.QuoteMeta(w)+`\b`).FindAllString(s, -1))
}

func blocks(s string) int {
	n := 0
	for _, b := range blankLine.Split(strings.TrimSpace(s), -1) {
		if strings.TrimSpace(b) != "" {
			n++
		}
	}
	return n
}

func jsonReply(s string) (map[string]interface{}, bool) {
	s = strings.TrimSpace(s)
	if m := jsonFence.FindStringSubmatch(s); m != nil {
		s = m[1]
	}
	var v map[string]interface{}
	if json.Unmarshal([]byte(s), &v) != nil {
		return nil, false
	}
	t, ok1 := v["title"].(string)
	b, ok2 := v["body"].(string)
	return v, ok1 && ok2 && strings.TrimSpace(t) != "" && strings.TrimSpace(b) != ""
}

func init() {
	register(Set{Name: "instructions", Title: "Instruction following", MaxTokens: 1024, ThinkingTokens: 16384,
		Build: buildInstructions,
		Grade: func(_ context.Context, _ Grader, q Question, reply Reply) (bool, error) {
			return len(failedConstraints(q, reply.Text)) == 0, nil
		},
		Readable: func(reply Reply) bool { return strings.TrimSpace(reply.Text) != "" },
		SelfTest: selfTestInstructions})
}

// failedConstraints lists the IDs of the constraints a reply does not meet.
func failedConstraints(q Question, reply string) []string {
	var failed []string
	for _, c := range q.Meta["constraints"].([]constraint) {
		if !c.Check(reply) {
			failed = append(failed, c.ID)
		}
	}
	return failed
}

func buildInstructions(r *PyRandom, size int) []Question {
	qs := make([]Question, 0, size)
	seen := map[string]bool{}
	for len(qs) < size {
		if q, ok := instructionQuestion(r); ok && !seen[q.Prompt] { // a repeat would count the same question twice
			seen[q.Prompt] = true
			qs = append(qs, q)
		}
	}
	return qs
}

// instructionQuestion picks a writing task and one to three compatible constraints, and builds a reply that meets them all.
func instructionQuestion(r *PyRandom) (Question, bool) {
	topic := pick(r, topics)
	format := pick(r, []string{"none", "none", "bullets", "paragraphs", "paragraphs", "json"})
	ids := []string{}
	if format != "none" {
		ids = append(ids, format)
	}
	extras := []string{"include", "avoid", "minwords", "maxwords", "repeat", "nocommas", "end", "start", "title", "postscript", "lowercase", "uppercase", "quotes"}
	target := 1 + r.RandBelow(3) // one to three constraints in all
	for _, id := range sample(r, extras, len(extras)) {
		if len(ids) >= target {
			break
		}
		clash := false
		for _, have := range ids {
			clash = clash || clashes(have, id)
		}
		if !clash {
			ids = append(ids, id)
		}
	}
	p := map[string]interface{}{
		"bullets": r.RandInt(3, 6), "paragraphs": r.RandInt(2, 4), "include": sample(r, includeWords, 2), "avoid": pick(r, avoidWords),
		"minwords": []int{80, 120, 150, 200}[r.RandBelow(4)], "maxwords": []int{60, 80, 100, 150}[r.RandBelow(4)], "repeat": pick(r, repeatWords),
		"end": pick(r, endPhrases), "start": pick(r, startWords),
	}
	var cs []constraint
	for _, id := range ids {
		cs = append(cs, makeConstraint(id, p))
	}
	reference := instructionReference(r, topic, ids, p)
	q := Question{Prompt: fmt.Sprintf("Write %s about %s.", pick(r, writingKinds), topic), Reference: reference, Meta: map[string]interface{}{"constraints": cs, "ids": ids}}
	order := sample(r, cs, len(cs))
	for _, c := range order {
		q.Prompt += " " + c.Text
	}
	for _, c := range cs {
		if !c.Check(reference) {
			return Question{}, false // the limits picked cannot all be met with this topic (a tight word limit); pick again
		}
	}
	return q, true
}

func makeConstraint(id string, p map[string]interface{}) constraint {
	switch id {
	case "bullets":
		k := p["bullets"].(int)
		return constraint{id, fmt.Sprintf("Use exactly %d bullet points, each on its own line starting with \"- \", and no other bullet points.", k),
			func(s string) bool { return len(bulletLine.FindAllString(s, -1)) == k }, func(s string) string { return s + "\n- One more point." }}
	case "paragraphs":
		k := p["paragraphs"].(int)
		return constraint{id, fmt.Sprintf("Write exactly %d paragraphs, separated by a blank line.", k),
			func(s string) bool { return blocks(s) == k }, func(s string) string { return s + "\n\nAnother paragraph." }}
	case "json":
		return constraint{id, "Reply with only a JSON object that has two string fields, \"title\" and \"body\".",
			func(s string) bool { _, ok := jsonReply(s); return ok }, func(s string) string { return "Here it is: " + s }}
	case "include":
		w := p["include"].([]string)
		return constraint{id, fmt.Sprintf("Include the words \"%s\" and \"%s\".", w[0], w[1]),
			func(s string) bool { return hasWord(s, w[0]) && hasWord(s, w[1]) },
			func(s string) string {
				return regexp.MustCompile(`(?i)\b`+regexp.QuoteMeta(w[0])+`\b`).ReplaceAllString(s, "item")
			}}
	case "avoid":
		w := p["avoid"].(string)
		return constraint{id, fmt.Sprintf("Do not use the word \"%s\" anywhere.", w), func(s string) bool { return !hasWord(s, w) }, func(s string) string { return s + " " + w }}
	case "minwords":
		n := p["minwords"].(int)
		return constraint{id, fmt.Sprintf("Use at least %d words.", n), func(s string) bool { return countWords(s) >= n },
			func(s string) string { return strings.Join(strings.Fields(s)[:min(len(strings.Fields(s)), n/2)], " ") }}
	case "maxwords":
		n := p["maxwords"].(int)
		return constraint{id, fmt.Sprintf("Use no more than %d words.", n), func(s string) bool { return countWords(s) <= n },
			func(s string) string { return s + strings.Repeat(" more", n) }}
	case "repeat":
		w := p["repeat"].(string)
		return constraint{id, fmt.Sprintf("Use the word \"%s\" at least three times.", w), func(s string) bool { return wordCount(s, w) >= 3 },
			func(s string) string {
				return regexp.MustCompile(`(?i)\b`+regexp.QuoteMeta(w)+`\b`).ReplaceAllString(s, "item")
			}}
	case "nocommas":
		return constraint{id, "Do not use any commas.", func(s string) bool { return !strings.ContainsAny(s, ",，") }, func(s string) string { return s + "," }}
	case "end":
		e := p["end"].(string)
		return constraint{id, fmt.Sprintf("End your reply with the exact phrase \"%s\" and nothing after it.", e),
			func(s string) bool { return strings.HasSuffix(strings.TrimSpace(s), e) }, func(s string) string { return s + " Done." }}
	case "start":
		w := p["start"].(string)
		return constraint{id, fmt.Sprintf("Begin your reply with the word \"%s\".", w),
			func(s string) bool {
				return strings.HasPrefix(strings.ToLower(strings.TrimSpace(s)), strings.ToLower(w))
			}, func(s string) string { return "Well. " + s }}
	case "title":
		return constraint{id, "Give it a title wrapped in double angular brackets, such as <<my title>>.", titleRe.MatchString,
			func(s string) string { return strings.NewReplacer("<<", "", ">>", "").Replace(s) }}
	case "postscript":
		return constraint{id, "End with a postscript that starts with \"P.S.\".",
			func(s string) bool {
				lines := strings.Split(strings.TrimSpace(s), "\n")
				for i := len(lines) - 1; i >= 0; i-- {
					if strings.HasPrefix(strings.TrimSpace(lines[i]), "P.S.") {
						return true
					}
				}
				return false
			}, func(s string) string { return strings.ReplaceAll(s, "P.S.", "PS") }}
	case "lowercase":
		return constraint{id, "Write the whole reply in lowercase letters, with no capital letters at all.",
			func(s string) bool { return !strings.ContainsFunc(s, unicode.IsUpper) }, func(s string) string { return s + " Capital" }}
	case "uppercase":
		return constraint{id, "Write the whole reply in capital letters.", func(s string) bool { return !strings.ContainsFunc(s, unicode.IsLower) },
			func(s string) string { return s + " lower" }}
	case "quotes":
		return constraint{id, "Wrap your entire reply in double quotation marks.",
			func(s string) bool {
				s = strings.TrimSpace(s)
				return len(s) > 1 && strings.HasPrefix(s, "\"") && strings.HasSuffix(s, "\"")
			},
			func(s string) string { return strings.Trim(strings.TrimSpace(s), "\"") }}
	}
	panic("unknown constraint " + id)
}

// instructionReference writes a reply that meets every constraint, which proves the question can be answered.
func instructionReference(r *PyRandom, topic string, ids []string, p map[string]interface{}) string {
	has := map[string]bool{}
	for _, id := range ids {
		has[id] = true
	}
	var extra []string
	if has["include"] {
		w := p["include"].([]string)
		extra = append(extra, fmt.Sprintf("It brings to mind the %s and the %s.", w[0], w[1]))
	}
	if has["repeat"] {
		w := p["repeat"].(string)
		extra = append(extra, fmt.Sprintf("Think of %s as %s built on %s.", w, w, w))
	}
	bank := sample(r, sentenceBank, len(sentenceBank))
	next := 0
	sentence := func() string {
		s := bank[next%len(bank)]
		next++
		t := fmt.Sprintf(s, topic)
		return strings.ToUpper(t[:1]) + t[1:]
	}
	units := 1
	switch {
	case has["bullets"]:
		units = p["bullets"].(int)
	case has["paragraphs"]:
		units = p["paragraphs"].(int)
	}
	parts := make([][]string, units)
	for i := range parts {
		parts[i] = []string{sentence()}
	}
	for i, e := range extra {
		parts[i%units] = append(parts[i%units], e)
	}
	render := func() string {
		var lines []string
		for _, part := range parts {
			line := strings.Join(part, " ")
			if has["bullets"] {
				line = "- " + line
			}
			lines = append(lines, line)
		}
		sep := "\n\n"
		if has["bullets"] {
			sep = "\n"
		}
		body := strings.Join(lines, sep)
		if has["json"] {
			b, _ := json.Marshal(map[string]string{"title": capitalise(topic), "body": body})
			return string(b)
		}
		if has["title"] {
			body = "<<" + capitalise(topic) + ">>\n" + body
		}
		if has["start"] {
			body = p["start"].(string) + ". " + body
			if has["bullets"] {
				body = p["start"].(string) + ". Here are my notes.\n" + strings.Join(lines, sep)
				if has["title"] {
					body = p["start"].(string) + ". <<" + capitalise(topic) + ">>\n" + strings.Join(lines, sep)
				}
			}
		}
		if has["end"] {
			body += "\n" + p["end"].(string)
		}
		if has["postscript"] {
			body += "\nP.S. " + sentence()
		}
		switch {
		case has["lowercase"]:
			body = strings.ToLower(body)
		case has["uppercase"]:
			body = strings.ToUpper(body)
		}
		if has["quotes"] {
			body = "\"" + body + "\""
		}
		return body
	}
	out := render()
	for has["minwords"] && countWords(out) < p["minwords"].(int) {
		i := next % units
		more := sentence()
		parts[i] = append(parts[i], more)
		out = render()
	}
	return out
}

func selfTestInstructions(_ context.Context, _ Grader, qs []Question) error {
	for _, q := range qs {
		if f := failedConstraints(q, q.Reference); len(f) > 0 {
			return fmt.Errorf("instructions question %d: the reference reply fails %v", q.Index, f)
		}
		for _, c := range q.Meta["constraints"].([]constraint) {
			if c.Check(c.Break(q.Reference)) {
				return fmt.Errorf("instructions question %d: a reply that breaks %s still passes", q.Index, c.ID)
			}
		}
	}
	return nil
}
