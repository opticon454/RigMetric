package quality

import (
	"context"
	"encoding/base64"
	"encoding/json"
	"fmt"
	"regexp"
	"sort"
	"strings"
)

// A coding question is a pipeline of small operations described in words. Go computes the expected outputs; a Python reference built from
// the same operations must reproduce them in the sandbox before any model is asked (the self-test), so the two cannot disagree silently.
type listOp struct {
	text, py string
	apply    func([]int) []int
}

type listReduce struct {
	text, py string
	apply    func([]int) int
}

type strOp struct {
	text, py string
	apply    func(string) string
}

type strReduce struct {
	text, py string
	apply    func(string) int
}

func floorMod(a, m int) int { return ((a % m) + m) % m }

func absInt(x int) int {
	if x < 0 {
		return -x
	}
	return x
}

func mapInts(v []int, f func(int) int) []int {
	out := make([]int, len(v))
	for i, x := range v {
		out[i] = f(x)
	}
	return out
}

func filterInts(v []int, keep func(int) bool) []int {
	out := []int{}
	for _, x := range v {
		if keep(x) {
			out = append(out, x)
		}
	}
	return out
}

func randomListOp(r *PyRandom) listOp {
	k, c, t := r.RandInt(2, 7), r.RandInt(2, 9), r.RandInt(-10, 30)
	lo, hi := r.RandInt(-20, 0), r.RandInt(5, 40)
	switch r.RandBelow(17) {
	case 0:
		return listOp{fmt.Sprintf("Keep only the numbers that are divisible by %d.", k), fmt.Sprintf("v = [x for x in v if x %% %d == 0]", k),
			func(v []int) []int { return filterInts(v, func(x int) bool { return x%k == 0 }) }}
	case 1:
		return listOp{fmt.Sprintf("Remove every number that is divisible by %d.", k), fmt.Sprintf("v = [x for x in v if x %% %d != 0]", k),
			func(v []int) []int { return filterInts(v, func(x int) bool { return x%k != 0 }) }}
	case 2:
		return listOp{fmt.Sprintf("Keep only the numbers greater than %d.", t), fmt.Sprintf("v = [x for x in v if x > %d]", t),
			func(v []int) []int { return filterInts(v, func(x int) bool { return x > t }) }}
	case 3:
		return listOp{fmt.Sprintf("Keep only the numbers less than %d.", t), fmt.Sprintf("v = [x for x in v if x < %d]", t),
			func(v []int) []int { return filterInts(v, func(x int) bool { return x < t }) }}
	case 4:
		return listOp{"Keep only the odd numbers.", "v = [x for x in v if x % 2 != 0]", func(v []int) []int { return filterInts(v, func(x int) bool { return x%2 != 0 }) }}
	case 5:
		return listOp{"Keep only the even numbers.", "v = [x for x in v if x % 2 == 0]", func(v []int) []int { return filterInts(v, func(x int) bool { return x%2 == 0 }) }}
	case 6:
		return listOp{"Keep only the numbers in the 1st, 3rd, 5th (and so on) positions.", "v = v[::2]", func(v []int) []int {
			out := []int{}
			for i := 0; i < len(v); i += 2 {
				out = append(out, v[i])
			}
			return out
		}}
	case 7:
		return listOp{fmt.Sprintf("Add %d to every number.", c), fmt.Sprintf("v = [x + %d for x in v]", c), func(v []int) []int { return mapInts(v, func(x int) int { return x + c }) }}
	case 8:
		return listOp{fmt.Sprintf("Multiply every number by %d.", c), fmt.Sprintf("v = [x * %d for x in v]", c), func(v []int) []int { return mapInts(v, func(x int) int { return x * c }) }}
	case 9:
		return listOp{"Replace every number by the sum of the decimal digits of its absolute value (so -47 becomes 11).", "v = [sum(int(d) for d in str(abs(x))) for x in v]",
			func(v []int) []int {
				return mapInts(v, func(x int) int {
					s := 0
					for _, d := range fmt.Sprint(absInt(x)) {
						s += int(d - '0')
					}
					return s
				})
			}}
	case 10:
		return listOp{fmt.Sprintf("Replace every number by its remainder after division by %d, as a number from 0 to %d (so -1 becomes %d).", c, c-1, c-1), fmt.Sprintf("v = [x %% %d for x in v]", c),
			func(v []int) []int { return mapInts(v, func(x int) int { return floorMod(x, c) }) }}
	case 11:
		return listOp{"Reverse the order of the list.", "v = v[::-1]", func(v []int) []int {
			out := make([]int, len(v))
			for i, x := range v {
				out[len(v)-1-i] = x
			}
			return out
		}}
	case 12:
		if r.RandBelow(2) == 0 {
			return listOp{"Sort the numbers from largest to smallest.", "v = sorted(v, reverse=True)", func(v []int) []int {
				out := append([]int{}, v...)
				sort.Sort(sort.Reverse(sort.IntSlice(out)))
				return out
			}}
		}
		return listOp{"Sort the numbers from smallest to largest.", "v = sorted(v)", func(v []int) []int { out := append([]int{}, v...); sort.Ints(out); return out }}
	case 13:
		return listOp{"Remove repeated numbers, keeping only the first time each value appears.", "v = list(dict.fromkeys(v))", func(v []int) []int {
			seen, out := map[int]bool{}, []int{}
			for _, x := range v {
				if !seen[x] {
					seen[x] = true
					out = append(out, x)
				}
			}
			return out
		}}
	case 14:
		return listOp{"Replace every number by the running total up to and including it.", "v = [sum(v[:i + 1]) for i in range(len(v))]", func(v []int) []int {
			out, s := make([]int, len(v)), 0
			for i, x := range v {
				s += x
				out[i] = s
			}
			return out
		}}
	case 15:
		return listOp{fmt.Sprintf("Change every number below %d to %d and every number above %d to %d.", lo, lo, hi, hi), fmt.Sprintf("v = [min(max(x, %d), %d) for x in v]", lo, hi),
			func(v []int) []int { return mapInts(v, func(x int) int { return min(max(x, lo), hi) }) }}
	}
	return listOp{fmt.Sprintf("Rotate the list %d places to the left: move the first number to the end, %d times (an empty list stays empty).", k, k),
		fmt.Sprintf("v = v[%d %% len(v):] + v[:%d %% len(v)] if v else []", k, k), func(v []int) []int {
			if len(v) == 0 {
				return []int{}
			}
			s := k % len(v)
			return append(append([]int{}, v[s:]...), v[:s]...)
		}}
}

func randomListReduce(r *PyRandom) listReduce {
	switch r.RandBelow(10) {
	case 0:
		return listReduce{"Return the sum of the numbers (0 for an empty list).", "sum(v)", func(v []int) int {
			s := 0
			for _, x := range v {
				s += x
			}
			return s
		}}
	case 1:
		return listReduce{"Return the sum of the squares of the numbers (0 for an empty list).", "sum(x * x for x in v)", func(v []int) int {
			s := 0
			for _, x := range v {
				s += x * x
			}
			return s
		}}
	case 2:
		return listReduce{"Return the largest number, or 0 if the list is empty.", "max(v) if v else 0", func(v []int) int {
			if len(v) == 0 {
				return 0
			}
			m := v[0]
			for _, x := range v {
				m = max(m, x)
			}
			return m
		}}
	case 3:
		return listReduce{"Return the smallest number, or 0 if the list is empty.", "min(v) if v else 0", func(v []int) int {
			if len(v) == 0 {
				return 0
			}
			m := v[0]
			for _, x := range v {
				m = min(m, x)
			}
			return m
		}}
	case 4:
		return listReduce{"Return how many numbers are left.", "len(v)", func(v []int) int { return len(v) }}
	case 5:
		return listReduce{"Return the largest number minus the smallest, or 0 if the list is empty.", "max(v) - min(v) if v else 0", func(v []int) int {
			if len(v) == 0 {
				return 0
			}
			lo, hi := v[0], v[0]
			for _, x := range v {
				lo, hi = min(lo, x), max(hi, x)
			}
			return hi - lo
		}}
	case 6:
		return listReduce{"Return how many different values there are.", "len(set(v))", func(v []int) int {
			seen := map[int]bool{}
			for _, x := range v {
				seen[x] = true
			}
			return len(seen)
		}}
	case 7:
		return listReduce{"Return the alternating sum: the 1st number, minus the 2nd, plus the 3rd, minus the 4th, and so on (0 for an empty list).",
			"sum(x if i % 2 == 0 else -x for i, x in enumerate(v))", func(v []int) int {
				s := 0
				for i, x := range v {
					if i%2 == 0 {
						s += x
					} else {
						s -= x
					}
				}
				return s
			}}
	case 8:
		return listReduce{"Return the product of the numbers modulo 1000, as a number from 0 to 999, taking the product of an empty list as 1.",
			"functools.reduce(lambda a, b: a * b % 1000, v, 1)", func(v []int) int {
				p := 1
				for _, x := range v {
					p = floorMod(p*x, 1000)
				}
				return p
			}}
	}
	return listReduce{"Return the position (counting from 0) of the first occurrence of the largest number, or -1 if the list is empty.",
		"v.index(max(v)) if v else -1", func(v []int) int {
			best := -1
			for i, x := range v {
				if best < 0 || x > v[best] {
					best = i
				}
			}
			return best
		}}
}

func mapWords(s string, f func(string) string) string {
	ws := strings.Split(s, " ")
	for i, w := range ws {
		ws[i] = f(w)
	}
	return strings.Join(ws, " ")
}

func isVowel(c byte) bool { return strings.IndexByte("aeiouAEIOU", c) >= 0 }

func randomStrOp(r *PyRandom) strOp {
	k := r.RandInt(1, 25)
	switch r.RandBelow(10) {
	case 0:
		return strOp{"Remove every vowel (a, e, i, o and u, in either case).", "s = ''.join(c for c in s if c.lower() not in 'aeiou')", func(s string) string {
			var b strings.Builder
			for i := 0; i < len(s); i++ {
				if !isVowel(s[i]) {
					b.WriteByte(s[i])
				}
			}
			return b.String()
		}}
	case 1:
		return strOp{"Reverse the letters of each word, keeping the words in their order (words are separated by single spaces).", "s = ' '.join(w[::-1] for w in s.split(' '))",
			func(s string) string {
				return mapWords(s, func(w string) string {
					b := []byte(w)
					for i, j := 0, len(b)-1; i < j; i, j = i+1, j-1 {
						b[i], b[j] = b[j], b[i]
					}
					return string(b)
				})
			}}
	case 2:
		return strOp{"Swap the case of every letter (upper case becomes lower case and the other way round).", "s = s.swapcase()", func(s string) string {
			b := []byte(s)
			for i, c := range b {
				switch {
				case c >= 'a' && c <= 'z':
					b[i] = c - 32
				case c >= 'A' && c <= 'Z':
					b[i] = c + 32
				}
			}
			return string(b)
		}}
	case 3:
		return strOp{fmt.Sprintf("Shift every letter %d places forward in the alphabet, wrapping from z back to a and keeping its case (other characters stay as they are).", k),
			fmt.Sprintf("s = ''.join(chr((ord(c) - 97 + %d) %% 26 + 97) if c.islower() else chr((ord(c) - 65 + %d) %% 26 + 65) if c.isupper() else c for c in s)", k, k),
			func(s string) string {
				b := []byte(s)
				for i, c := range b {
					switch {
					case c >= 'a' && c <= 'z':
						b[i] = byte((int(c)-97+k)%26 + 97)
					case c >= 'A' && c <= 'Z':
						b[i] = byte((int(c)-65+k)%26 + 65)
					}
				}
				return string(b)
			}}
	case 4:
		return strOp{"Replace every digit d by (d + 1) modulo 10, so 9 becomes 0.", "s = ''.join(str((int(c) + 1) % 10) if c.isdigit() else c for c in s)", func(s string) string {
			b := []byte(s)
			for i, c := range b {
				if c >= '0' && c <= '9' {
					b[i] = '0' + (c-'0'+1)%10
				}
			}
			return string(b)
		}}
	case 5:
		return strOp{"Remove every digit.", "s = ''.join(c for c in s if not c.isdigit())", func(s string) string {
			var b strings.Builder
			for i := 0; i < len(s); i++ {
				if s[i] < '0' || s[i] > '9' {
					b.WriteByte(s[i])
				}
			}
			return b.String()
		}}
	case 6:
		return strOp{"Collapse every run of the same character into a single character (so \"aabbbc\" becomes \"abc\").", "s = ''.join(c for i, c in enumerate(s) if i == 0 or c != s[i - 1])",
			func(s string) string {
				var b strings.Builder
				for i := 0; i < len(s); i++ {
					if i == 0 || s[i] != s[i-1] {
						b.WriteByte(s[i])
					}
				}
				return b.String()
			}}
	case 7:
		return strOp{"Make the first character of every word upper case and the rest of the word lower case (words are separated by single spaces).",
			"s = ' '.join(w[:1].upper() + w[1:].lower() for w in s.split(' '))", func(s string) string {
				return mapWords(s, func(w string) string {
					if w == "" {
						return w
					}
					return strings.ToUpper(w[:1]) + strings.ToLower(w[1:])
				})
			}}
	case 8:
		return strOp{"Sort the words by length, shortest first, keeping words of the same length in their original order (words are separated by single spaces).",
			"s = ' '.join(sorted(s.split(' '), key=len))", func(s string) string {
				ws := strings.Split(s, " ")
				sort.SliceStable(ws, func(i, j int) bool { return len(ws[i]) < len(ws[j]) })
				return strings.Join(ws, " ")
			}}
	}
	return strOp{"Keep only the 1st, 3rd, 5th (and so on) words (words are separated by single spaces).", "s = ' '.join(s.split(' ')[::2])", func(s string) string {
		ws, out := strings.Split(s, " "), []string{}
		for i := 0; i < len(ws); i += 2 {
			out = append(out, ws[i])
		}
		return strings.Join(out, " ")
	}}
}

func randomStrReduce(r *PyRandom) strReduce {
	switch r.RandBelow(5) {
	case 0:
		return strReduce{"Return the number of words, where a word is a run of characters other than spaces.", "len(s.split())", func(s string) int { return len(strings.Fields(s)) }}
	case 1:
		return strReduce{"Return the length of the longest word, where a word is a run of characters other than spaces (0 if there is none).", "max((len(w) for w in s.split()), default=0)",
			func(s string) int {
				m := 0
				for _, w := range strings.Fields(s) {
					m = max(m, len(w))
				}
				return m
			}}
	case 2:
		return strReduce{"Return the number of upper-case letters.", "sum(1 for c in s if c.isupper())", func(s string) int {
			return strings.Count(strings.Map(keepIf(func(c rune) bool { return c >= 'A' && c <= 'Z' }), s), "") - 1
		}}
	case 3:
		return strReduce{"Return the sum of all the digits in the text (0 if there are none).", "sum(int(c) for c in s if c.isdigit())", func(s string) int {
			n := 0
			for _, c := range s {
				if c >= '0' && c <= '9' {
					n += int(c - '0')
				}
			}
			return n
		}}
	}
	return strReduce{"Return the number of vowels (a, e, i, o and u, in either case).", "sum(1 for c in s if c.lower() in 'aeiou')", func(s string) int {
		n := 0
		for i := 0; i < len(s); i++ {
			if isVowel(s[i]) {
				n++
			}
		}
		return n
	}}
}

func keepIf(f func(rune) bool) func(rune) rune {
	return func(c rune) rune {
		if f(c) {
			return c
		}
		return -1
	}
}

func randomWords(r *PyRandom) string {
	letters := "abcdefghijklmnopqrstuvwxyzAEIOUBCDTRS0123456789"
	n := r.RandInt(1, 6)
	ws := make([]string, n)
	for i := range ws {
		b := make([]byte, r.RandInt(1, 8))
		for j := range b {
			b[j] = letters[r.RandBelow(len(letters))]
		}
		ws[i] = string(b)
	}
	return strings.Join(ws, " ")
}

func init() {
	register(Set{Name: "coding", Title: "Coding", MaxTokens: 4096, ThinkingTokens: 16384, Code: true,
		Build: buildCoding,
		Grade: func(ctx context.Context, g Grader, q Question, reply Reply) (bool, error) {
			return codeGrade(ctx, g, ExtractCode(reply.Text)+"\n\n"+codingHarness(q.Meta["cases"].(string)))
		},
		Readable: func(reply Reply) bool { return codeSeen.MatchString(reply.Text) },
		SelfTest: selfTestCoding})
}

var (
	codeRe   = regexp.MustCompile("(?s)```[ \\t]*(?:python3?|py)?[ \\t]*\\r?\\n(.*?)```")
	codeSeen = regexp.MustCompile("(?m)```|^\\s*def ")
)

// ExtractCode returns the first fenced block (python, py or unlabelled), or the whole reply when there is none.
func ExtractCode(text string) string {
	if m := codeRe.FindStringSubmatch(text); m != nil {
		return m[1]
	}
	return text
}

func codeGrade(ctx context.Context, g Grader, program string) (bool, error) {
	if g == nil {
		return false, fmt.Errorf("a sandbox is needed to grade code")
	}
	return g.Run(ctx, program)
}

// codingHarness checks a solution against the hidden cases; any wrong answer or exception exits non-zero.
func codingHarness(cases string) string {
	return "import base64 as _b64, json as _json\nfor _arg, _want in _json.loads(_b64.b64decode('" + cases + "').decode()):\n    assert solve(_arg) == _want\n"
}

func buildCoding(r *PyRandom, size int) []Question {
	qs := make([]Question, size)
	for i := range qs {
		qs[i] = codingQuestion(r)
	}
	return qs
}

func codingQuestion(r *PyRandom) Question {
	var steps []string
	var py []string
	var run func(interface{}) interface{}
	var sig, example string
	inputs := []interface{}{}
	if r.RandBelow(10) < 6 {
		n := r.RandInt(1, 3)
		ops := make([]listOp, n)
		for i := range ops {
			ops[i] = randomListOp(r)
			steps, py = append(steps, ops[i].text), append(py, ops[i].py)
		}
		reduce := listReduce{}
		ret := "list[int]"
		if r.RandBelow(4) > 0 {
			reduce = randomListReduce(r)
			steps, ret = append(steps, reduce.text), "int"
		} else {
			steps = append(steps, "Return the resulting list.")
		}
		run = func(in interface{}) interface{} {
			v := append([]int{}, in.([]int)...)
			for _, op := range ops {
				v = op.apply(v)
			}
			if reduce.apply != nil {
				return reduce.apply(v)
			}
			return v
		}
		result := "v"
		if reduce.apply != nil {
			result = reduce.py
		}
		py = append([]string{"v = list(nums)"}, py...)
		py = append(py, "return "+result)
		sig = "solve(nums: list[int]) -> " + ret
		inputs = append(inputs, []int{}, []int{r.RandInt(-40, 60)})
		for len(inputs) < 14 {
			v := make([]int, r.RandInt(2, 12))
			for i := range v {
				v[i] = r.RandInt(-40, 60)
			}
			inputs = append(inputs, v)
		}
		ex := []int{r.RandInt(-9, 30), r.RandInt(-9, 30), r.RandInt(-9, 30), r.RandInt(-9, 30), r.RandInt(-9, 30)}
		example = fmt.Sprintf("solve(%s) returns %s.", pyLiteral(ex), pyLiteral(run(ex)))
	} else {
		n := r.RandInt(1, 3)
		ops := make([]strOp, n)
		for i := range ops {
			ops[i] = randomStrOp(r)
			steps, py = append(steps, ops[i].text), append(py, ops[i].py)
		}
		reduce := strReduce{}
		ret := "str"
		if r.RandBelow(10) < 4 {
			reduce = randomStrReduce(r)
			steps, ret = append(steps, reduce.text), "int"
		} else {
			steps = append(steps, "Return the resulting text.")
		}
		run = func(in interface{}) interface{} {
			s := in.(string)
			for _, op := range ops {
				s = op.apply(s)
			}
			if reduce.apply != nil {
				return reduce.apply(s)
			}
			return s
		}
		result := "s"
		if reduce.apply != nil {
			result = reduce.py
		}
		py = append([]string{"s = text"}, py...)
		py = append(py, "return "+result)
		sig = "solve(text: str) -> " + ret
		inputs = append(inputs, "", randomWords(r))
		for len(inputs) < 14 {
			inputs = append(inputs, randomWords(r))
		}
		ex := randomWords(r)
		example = fmt.Sprintf("solve(%s) returns %s.", pyLiteral(ex), pyLiteral(run(ex)))
	}
	var cases [][2]interface{}
	for _, in := range inputs {
		cases = append(cases, [2]interface{}{in, run(in)})
	}
	raw, _ := json.Marshal(cases)
	encoded := base64.StdEncoding.EncodeToString(raw)
	var lines []string
	for i, s := range steps {
		lines = append(lines, fmt.Sprintf("%d. %s", i+1, s))
	}
	arg := "nums"
	if strings.HasPrefix(sig, "solve(text") {
		arg = "text"
	}
	reference := "import functools\n\ndef solve(" + arg + "):\n    " + strings.Join(py, "\n    ") + "\n"
	prompt := fmt.Sprintf("Write a Python function `%s` that works through these steps in order, each on the result of the step before:\n%s\n\nFor example, %s\n\n"+
		"Reply with the complete function, and any imports it needs, in one ```python block and nothing else. Do not read input or print anything.",
		sig, strings.Join(lines, "\n"), example)
	return Question{Prompt: prompt, Reference: reference, Meta: map[string]interface{}{"cases": encoded}}
}

// pyLiteral writes a value the way Python prints it.
func pyLiteral(v interface{}) string {
	switch x := v.(type) {
	case string:
		b, _ := json.Marshal(x) // the generated text has no characters where JSON and Python quoting differ
		return "'" + strings.ReplaceAll(strings.Trim(string(b), "\""), "'", "\\'") + "'"
	case []int:
		parts := make([]string, len(x))
		for i, n := range x {
			parts[i] = fmt.Sprint(n)
		}
		return "[" + strings.Join(parts, ", ") + "]"
	}
	return fmt.Sprint(v)
}

// selfTestCoding runs every reference solution against its hidden cases, and a wrong solution that must fail them, in one sandbox program.
func selfTestCoding(ctx context.Context, g Grader, qs []Question) error {
	var b strings.Builder
	b.WriteString("import base64, functools, json\nbad = []\ndef check(fn, cases):\n    try:\n        return all(fn(a) == w for a, w in json.loads(base64.b64decode(cases).decode()))\n    except Exception:\n        return False\n")
	for _, q := range qs {
		ref := strings.Replace(q.Reference, "def solve(", fmt.Sprintf("def solve_%d(", q.Index), 1)
		fmt.Fprintf(&b, "%s\nif not check(solve_%d, '%s'): bad.append('reference %d')\nif check(lambda a: None, '%s'): bad.append('wrong %d')\n",
			strings.Replace(ref, "import functools\n", "", 1), q.Index, q.Meta["cases"], q.Index, q.Meta["cases"], q.Index)
	}
	b.WriteString("assert not bad, bad\n")
	ok, err := codeGrade(ctx, g, b.String())
	if err != nil {
		return fmt.Errorf("coding self-test: %w", err)
	}
	if !ok {
		return fmt.Errorf("coding self-test: a reference solution fails its own hidden tests, or a wrong one passes")
	}
	return nil
}
