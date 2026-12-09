package quality

import (
	"fmt"
	"strconv"
	"strings"
	"time"
)

var (
	firstNames = strings.Fields("Ada Bram Cleo Dario Esme Farid Greta Hugo Iris Jonas Kiri Luca Mira Nils Opal Priya Quinn Rafe Sana Theo Una Vito Wren Yusuf Zara " +
		"Anouk Basil Calla Dev Elio Fenna Gil Hana Ivo Jemma Kai Lena Milo Nadia Oren Pia Rui Saskia Tomas Vera Wyatt Xena Yara Zeno")
	lastNames = strings.Fields("Abbott Barlow Castell Dunmore Ellery Fairweather Gallant Holloway Inglis Jessop Kettering Lockhart Marlow Northcote Oakes " +
		"Pemberton Quayle Redfern Sallow Thackeray Underhill Varga Whitlock Yarrow Ashdown Brightwell Corrigan Delacroix Everley Fenwick")
	itemNames = strings.Fields("stickers marbles stamps shells buttons beads postcards pebbles badges seeds")
	weekdays  = []string{"Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"}
)

func init() {
	register(Set{Name: "reasoning", Title: "Reasoning", MaxTokens: 4096, ThinkingTokens: 16384,
		Build: func(r *PyRandom, size int) []Question {
			kinds := []func(*PyRandom) Question{chainProblem, moneyProblem, rateProblem, orderingPuzzle, knightsPuzzle, calendarProblem, countingProblem}
			qs := make([]Question, size)
			for i := range qs {
				qs[i] = pick(r, kinds)(r)
				qs[i].Prompt = "Solve the problem. Keep any working short.\n\n" + qs[i].Prompt + "\n\n" + answerInstruction
			}
			return qs
		},
		Score: scoreFinal, SelfTest: selfTestFinal("reasoning")})
}

func numberQuestion(kind, prompt string, answer int) Question {
	return Question{Prompt: prompt, Reference: strconv.Itoa(answer), Meta: map[string]interface{}{"kind": kind, "number": true}}
}

func optionQuestion(kind, prompt, answer string, options []string) Question {
	return Question{Prompt: prompt, Reference: answer, Meta: map[string]interface{}{"kind": kind, "options": options}}
}

// chainProblem is a running count changed by three to five steps, each keeping the count a whole number.
func chainProblem(r *PyRandom) Question {
	name, item := pick(r, firstNames), pick(r, itemNames)
	n := r.RandInt(2, 12) * 12
	text := []string{fmt.Sprintf("%s has %d %s.", name, n, item)}
	steps := r.RandInt(3, 5)
	for len(text) <= steps {
		switch r.RandBelow(5) {
		case 0:
			var ks []int
			for _, k := range []int{2, 3, 4, 5} {
				if n%k == 0 && n/k > 0 {
					ks = append(ks, k)
				}
			}
			if len(ks) == 0 {
				continue
			}
			k := pick(r, ks)
			text = append(text, fmt.Sprintf("%s gives %s of them to a friend.", name, map[int]string{2: "half", 3: "a third", 4: "a quarter", 5: "a fifth"}[k]))
			n -= n / k
		case 1:
			p, q := r.RandInt(2, 6), r.RandInt(3, 12)
			text = append(text, fmt.Sprintf("Then %s buys %d packs of %d more.", name, p, q))
			n += p * q
		case 2:
			if n < 4 {
				continue
			}
			m := r.RandInt(1, n/2)
			text = append(text, fmt.Sprintf("%s loses %d of them.", name, m))
			n -= m
		case 3:
			text = append(text, fmt.Sprintf("A relative doubles %s's collection.", name))
			n *= 2
		case 4:
			var fs []int
			for f := 1; f <= 5; f++ {
				if n%(f+1) == 0 {
					fs = append(fs, f)
				}
			}
			if len(fs) == 0 || len(text) < steps { // sharing ends the story
				continue
			}
			f := pick(r, fs)
			text = append(text, fmt.Sprintf("Finally %s shares them equally between %s and %d friends, keeping one share.", name, map[bool]string{true: "himself", false: "herself"}[r.RandBelow(2) == 0], f))
			n /= f + 1
		}
	}
	return numberQuestion("chain", strings.Join(text, " ")+fmt.Sprintf(" How many %s does %s have at the end?", item, name), n)
}

// moneyProblem is a purchase with a discount rule and change from a note.
func moneyProblem(r *PyRandom) Question {
	name := pick(r, firstNames)
	tea, cake := r.RandInt(2, 6), r.RandInt(3, 9)
	a, b := r.RandInt(1, 6), r.RandInt(1, 6)
	over, off := r.RandInt(3, 8)*5, r.RandInt(2, 6)
	total := a*tea + b*cake
	if total > over {
		total -= off
	}
	note := 0
	for _, v := range []int{10, 20, 50, 100, 200} {
		if note == 0 && v > total {
			note = v
		}
	}
	prompt := fmt.Sprintf("A cafe sells tea for $%d a cup and cake for $%d a slice, and takes $%d off any order that costs more than $%d. %s buys %s of tea and %s of cake and pays with a $%d note. How many dollars of change does %s get?",
		tea, cake, off, over, name, plural(a, "cup"), plural(b, "slice"), note, name)
	return numberQuestion("money", prompt, note-total)
}

// rateProblem has one machine working alone before a second joins it.
func rateProblem(r *PyRandom) Question {
	a, b, alone, together := r.RandInt(3, 12), r.RandInt(3, 12), r.RandInt(2, 9), r.RandInt(2, 15)
	pages := a*alone + (a+b)*together
	prompt := fmt.Sprintf("Printer A prints %d pages a minute and printer B prints %d pages a minute. A job of %d pages starts on printer A alone; after %d minutes printer B joins in, and both print until the job is finished. How many minutes does the whole job take from the start?",
		a, b, pages, alone)
	return numberQuestion("rate", prompt, alone+together)
}

type clue struct {
	text string
	ok   func(pos map[string]int) bool
}

// orderingPuzzle is a queue of people with clues added until exactly one order fits them.
func orderingPuzzle(r *PyRandom) Question {
	n := r.RandInt(4, 5)
	people := sample(r, firstNames, n)
	truth := map[string]int{}
	for i, p := range sample(r, people, n) {
		truth[p] = i + 1
	}
	ord := func(k int) string { return []string{"", "first", "second", "third", "fourth", "fifth"}[k] }
	var clues []clue
	var perms [][]string
	permute(people, func(p []string) { perms = append(perms, append([]string(nil), p...)) })
	fits := func() []map[string]int {
		var out []map[string]int
		for _, p := range perms {
			pos := map[string]int{}
			for i, x := range p {
				pos[x] = i + 1
			}
			all := true
			for _, c := range clues {
				if !c.ok(pos) {
					all = false
					break
				}
			}
			if all {
				out = append(out, pos)
			}
		}
		return out
	}
	stated := map[int]bool{}
	for len(clues) < 12 && len(fits()) > 1 {
		x, y := pick(r, people), pick(r, people)
		if x == y {
			continue
		}
		var c clue
		switch r.RandBelow(6) {
		case 0:
			c = clue{fmt.Sprintf("%s is directly in front of %s.", x, y), func(p map[string]int) bool { return p[x] == p[y]-1 }}
		case 1:
			c = clue{fmt.Sprintf("%s is somewhere in front of %s.", x, y), func(p map[string]int) bool { return p[x] < p[y] }}
		case 2:
			c = clue{fmt.Sprintf("%s and %s are next to each other.", x, y), func(p map[string]int) bool { return p[x]-p[y] == 1 || p[y]-p[x] == 1 }}
		case 3:
			c = clue{fmt.Sprintf("%s is not next to %s.", x, y), func(p map[string]int) bool { return p[x]-p[y] != 1 && p[y]-p[x] != 1 }}
		case 4:
			c = clue{fmt.Sprintf("%s is not at either end of the queue.", x), func(p map[string]int) bool { return p[x] != 1 && p[x] != n }}
		case 5:
			k := truth[x]
			stated[k] = true
			c = clue{fmt.Sprintf("%s is %s in the queue.", x, ord(k)), func(p map[string]int) bool { return p[x] == k }}
		}
		if c.ok(truth) {
			clues = append(clues, c)
		}
	}
	if len(fits()) != 1 {
		return orderingPuzzle(r)
	}
	var open []int
	for k := 1; k <= n; k++ {
		if !stated[k] {
			open = append(open, k)
		}
	}
	if len(open) == 0 {
		return orderingPuzzle(r)
	}
	k := pick(r, open)
	var answer string
	for p, at := range truth {
		if at == k {
			answer = p
		}
	}
	var lines []string
	for _, c := range clues {
		lines = append(lines, "- "+c.text)
	}
	prompt := fmt.Sprintf("%s are standing in a queue. The first person in the queue is at the front.\n%s\nWho is %s in the queue?", joinAnd(people), strings.Join(lines, "\n"), ord(k))
	return optionQuestion("ordering", prompt, answer, people)
}

func permute(list []string, visit func([]string)) {
	var rec func(int)
	rec = func(i int) {
		if i == len(list) {
			visit(list)
			return
		}
		for j := i; j < len(list); j++ {
			list[i], list[j] = list[j], list[i]
			rec(i + 1)
			list[i], list[j] = list[j], list[i]
		}
	}
	rec(0)
}

// knightsPuzzle: knights always tell the truth and knaves always lie; statements are added until one assignment fits.
func knightsPuzzle(r *PyRandom) Question {
	people := sample(r, firstNames, 3)
	truth := [3]bool{r.RandBelow(2) == 0, r.RandBelow(2) == 0, r.RandBelow(2) == 0}
	type statement struct {
		speaker int
		text    string
		holds   func(k [3]bool) bool
	}
	var said []statement
	consistent := func(k [3]bool) bool {
		for _, s := range said {
			if k[s.speaker] != s.holds(k) {
				return false
			}
		}
		return true
	}
	solutions := func() int {
		n := 0
		for m := 0; m < 8; m++ {
			if consistent([3]bool{m&1 != 0, m&2 != 0, m&4 != 0}) {
				n++
			}
		}
		return n
	}
	kind := func(b bool) string { return map[bool]string{true: "a knight", false: "a knave"}[b] }
	for tries := 0; (len(said) < 3 || solutions() > 1) && tries < 40; tries++ {
		s := r.RandBelow(3)
		t := (s + 1 + r.RandBelow(2)) % 3
		u := 3 - s - t
		var st statement
		switch r.RandBelow(5) {
		case 0:
			b := r.RandBelow(2) == 0
			st = statement{s, fmt.Sprintf("%s is %s.", people[t], kind(b)), func(k [3]bool) bool { return k[t] == b }}
		case 1:
			st = statement{s, fmt.Sprintf("%s and %s are both knights.", people[t], people[u]), func(k [3]bool) bool { return k[t] && k[u] }}
		case 2:
			st = statement{s, fmt.Sprintf("%s and I are the same kind.", people[t]), func(k [3]bool) bool { return k[t] == k[s] }}
		case 3:
			c := r.RandInt(1, 2)
			st = statement{s, fmt.Sprintf("Exactly %s of us three %s.", map[int]string{1: "one", 2: "two"}[c], map[int]string{1: "is a knight", 2: "are knights"}[c]),
				func(k [3]bool) bool { return btoi(k[0])+btoi(k[1])+btoi(k[2]) == c }}
		case 4:
			st = statement{s, fmt.Sprintf("At least one of %s and %s is a knave.", people[t], people[u]), func(k [3]bool) bool { return !k[t] || !k[u] }}
		}
		if truth[s] == st.holds(truth) {
			said = append(said, st)
		}
	}
	if solutions() != 1 {
		return knightsPuzzle(r)
	}
	var lines []string
	for _, s := range said {
		lines = append(lines, fmt.Sprintf("- %s says: \"%s\"", people[s.speaker], s.text))
	}
	prompt := fmt.Sprintf("On an island, every person is either a knight, who always tells the truth, or a knave, who always lies. You meet %s, %s and %s.\n%s\n",
		people[0], people[1], people[2], strings.Join(lines, "\n"))
	if r.RandBelow(2) == 0 {
		return numberQuestion("knights", prompt+"How many of the three are knights?", btoi(truth[0])+btoi(truth[1])+btoi(truth[2]))
	}
	who := r.RandBelow(3)
	return optionQuestion("knights", prompt+fmt.Sprintf("Is %s a knight or a knave?", people[who]), map[bool]string{true: "knight", false: "knave"}[truth[who]], []string{"knight", "knave"})
}

func plural(n int, word string) string {
	if n == 1 {
		return "1 " + word
	}
	return fmt.Sprintf("%d %ss", n, word)
}

// joinAnd lists words as "a, b and c".
func joinAnd(list []string) string {
	if len(list) < 2 {
		return strings.Join(list, "")
	}
	return strings.Join(list[:len(list)-1], ", ") + " and " + list[len(list)-1]
}

func btoi(b bool) int {
	if b {
		return 1
	}
	return 0
}

// calendarProblem asks for the weekday some days away from a stated date.
func calendarProblem(r *PyRandom) Question {
	day := time.Date(2026, 1, 1, 12, 0, 0, 0, time.UTC).AddDate(0, 0, r.RandBelow(730))
	n := r.RandInt(20, 400)
	before := r.RandBelow(3) == 0
	target, ask := day.AddDate(0, 0, n), fmt.Sprintf("What day of the week will it be %d days from today?", n)
	if before {
		target, ask = day.AddDate(0, 0, -n), fmt.Sprintf("What day of the week was it %d days ago?", n)
	}
	prompt := fmt.Sprintf("Today is %s, %d %s %d. %s", day.Weekday(), day.Day(), day.Month(), day.Year(), ask)
	return optionQuestion("calendar", prompt, target.Weekday().String(), weekdays)
}

// countingProblem counts whole numbers in a range by a divisibility rule.
func countingProblem(r *PyRandom) Question {
	a := r.RandInt(1, 200)
	b := a + r.RandInt(60, 400)
	p := r.RandInt(2, 9)
	q := r.RandInt(2, 13)
	for q == p || q%p == 0 || p%q == 0 {
		q = r.RandInt(2, 13)
	}
	n := 0
	for x := a; x <= b; x++ {
		if (x%p == 0) != (x%q == 0) {
			n++
		}
	}
	prompt := fmt.Sprintf("How many whole numbers from %d to %d inclusive are divisible by %d or by %d, but not by both?", a, b, p, q)
	return numberQuestion("counting", prompt, n)
}
