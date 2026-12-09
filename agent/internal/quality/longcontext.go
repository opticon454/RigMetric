package quality

import (
	"fmt"
	"strings"
)

// Long context: an invented membership register of about 7,000 words (roughly 9,000 to 10,000 tokens), every member stated once among
// meeting notes, and questions that need two or more facts from different places in it. Five questions share each document, which comes
// first in the prompt, so an engine's prompt cache can reuse it.
const (
	longDocWords             = 7000
	longDocMembers           = 50
	questionsPerDoc          = 5
	LongContextNeeds         = 15360 // room for the prompt and thinking-off reply
	LongContextThinkingNeeds = 24576 // room for the prompt and thinking-on reply
)

var (
	societies  = []string{"Fenwick Islands Rowing Association", "Harrowgate Model Railway Society", "Coldwater Astronomy Circle", "Brindle Valley Beekeepers Guild", "Marrowby Choral Union", "Tarn Head Walking Club", "Quillon Bay Sailing Club", "Ashcombe Woodturners Circle"}
	towns      = []string{"Larkspur", "Tarrow", "Ellingham", "Pennick", "Valebridge", "Corby Fen", "Westmere", "Hollin Cross", "Ardwick", "Saltby"}
	nouns      = strings.Fields("budget newsletter rota trophy minibus clubhouse website raffle kettle archive banner noticeboard insurance timetable workshop")
	events     = strings.Fields("open day summer fair winter dinner annual outing spring show charity walk")
	verbs      = strings.Fields("check return label update review collect repaint sign")
	months     = strings.Fields("January February March April May June July August September October November December")
	seasons    = strings.Fields("spring summer autumn winter")
	articleFor = []string{"knots", "old maps", "lanterns", "hedgerows", "tide tables", "old photographs", "sea shanties", "seed swaps"}
)

type member struct {
	name, town     string
	year, projects int
}

func init() {
	register(Set{Name: "longcontext", Title: "Long context", MinContext: LongContextNeeds, MinThinkingContext: LongContextThinkingNeeds, MaxTokens: 4096, ThinkingTokens: 12288,
		Build: buildLongContext, Score: scoreFinal, SelfTest: selfTestFinal("longcontext")})
}

func fillerSentence(r *PyRandom) string {
	switch r.RandBelow(6) {
	case 0:
		return fmt.Sprintf("The committee discussed the %s for the %s.", pick(r, nouns), pick(r, events))
	case 1:
		return fmt.Sprintf("Members were reminded to %s the %s before the end of %s.", pick(r, verbs), pick(r, nouns), pick(r, months))
	case 2:
		return fmt.Sprintf("The %s newsletter carried a long article about %s.", pick(r, seasons), pick(r, articleFor))
	case 3:
		return fmt.Sprintf("A proposal to replace the %s was held over to the next meeting.", pick(r, nouns))
	case 4:
		return fmt.Sprintf("Volunteers are still needed to help with the %s at the %s.", pick(r, nouns), pick(r, events))
	}
	return fmt.Sprintf("It was agreed that the %s would be reviewed again in %s.", pick(r, nouns), pick(r, months))
}

func memberSentence(r *PyRandom, m member) string {
	switch r.RandBelow(4) {
	case 0:
		return fmt.Sprintf("%s joined the society in %d, lives in %s and has completed %d projects.", m.name, m.year, m.town, m.projects)
	case 1:
		return fmt.Sprintf("Living in %s, %s has completed %d projects since joining in %d.", m.town, m.name, m.projects, m.year)
	case 2:
		return fmt.Sprintf("%s, a member since %d, has completed %d projects and lives in %s.", m.name, m.year, m.projects, m.town)
	}
	return fmt.Sprintf("In %d %s joined from %s, and has completed %d projects so far.", m.year, m.name, m.town, m.projects)
}

func buildLongContext(r *PyRandom, size int) []Question {
	var qs []Question
	for len(qs) < size {
		qs = append(qs, longDocument(r)...)
	}
	return qs[:size]
}

func longDocument(r *PyRandom) []Question {
	society := pick(r, societies)
	docTowns := sample(r, towns, 6)
	var ms []member
	used := map[string]bool{}
	for len(ms) < longDocMembers {
		name := pick(r, firstNames) + " " + pick(r, lastNames)
		if used[name] {
			continue
		}
		used[name] = true
		ms = append(ms, member{name, pick(r, docTowns), r.RandInt(1985, 2024), r.RandInt(0, 40)})
	}
	var paras [][]string
	for words := 0; words < longDocWords; {
		var ss []string
		for i := r.RandInt(4, 8); i > 0; i-- {
			ss = append(ss, fillerSentence(r))
			words += countWords(ss[len(ss)-1])
		}
		paras = append(paras, ss)
	}
	for _, m := range sample(r, ms, len(ms)) { // members are spread over the whole document, not bunched at the start
		p := r.RandBelow(len(paras))
		at := r.RandBelow(len(paras[p]) + 1)
		paras[p] = append(paras[p][:at], append([]string{memberSentence(r, m)}, paras[p][at:]...)...)
	}
	var paragraphs []string
	for _, ss := range paras {
		paragraphs = append(paragraphs, strings.Join(ss, " "))
	}
	doc := fmt.Sprintf("Register and meeting notes of the %s\n\n%s", society, strings.Join(paragraphs, "\n\n"))
	ask := func(q string) string {
		return "Read the document below, then answer the question using only the information in it.\n\n" + doc + "\n\nQuestion: " + q + "\n" + answerInstruction
	}
	var out []Question
	for _, kind := range sample(r, []int{0, 1, 2, 3, 4}, questionsPerDoc) {
		switch kind {
		case 0:
			a, b := pick(r, ms), pick(r, ms)
			for a.year == b.year {
				b = pick(r, ms)
			}
			if a.year > b.year {
				a, b = b, a
			}
			out = append(out, numberQuestion("years", ask(fmt.Sprintf("How many years after %s did %s join the society?", a.name, b.name)), b.year-a.year))
		case 1:
			t := pick(r, ms)
			n := 0
			for _, m := range ms {
				if m.town == t.town && m.year <= t.year {
					n++
				}
			}
			out = append(out, numberQuestion("count", ask(fmt.Sprintf("How many members who live in %s joined the society before %d?", t.town, t.year+1)), n))
		case 2:
			a, b := pick(r, ms), pick(r, ms)
			for a.projects == b.projects {
				b = pick(r, ms)
			}
			winner := a.name
			if b.projects > a.projects {
				winner = b.name
			}
			out = append(out, optionQuestion("compare", ask(fmt.Sprintf("Who has completed more projects, %s or %s?", a.name, b.name)), winner, []string{a.name, b.name}))
		case 3:
			t := pick(r, docTowns)
			n := 0
			for _, m := range ms {
				if m.town == t {
					n += m.projects
				}
			}
			out = append(out, numberQuestion("sum", ask(fmt.Sprintf("What is the total number of projects completed by members who live in %s?", t)), n))
		case 4:
			years := map[int]int{}
			for _, m := range ms {
				years[m.year]++
			}
			var once []member
			for _, m := range ms {
				if years[m.year] == 1 {
					once = append(once, m)
				}
			}
			if len(once) == 0 {
				continue
			}
			m := pick(r, once)
			out = append(out, optionQuestion("hop", ask(fmt.Sprintf("In which town does the member who joined the society in %d live?", m.year)), m.town, docTowns))
		}
	}
	return out
}
