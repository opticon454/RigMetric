package quality

import (
	"fmt"
	"strings"
)

const (
	needleDepthBands = 5
	needleParagraphs = 435

	// The shared quality code changed only to register the separate needle method and its context limits.
	// Keep the pre-needle method IDs until the shared code changes again.
	preNeedleCoreHash     = "55ab0f509ca3d4199bac96679b1caa019360ae1aa7ed51b6771bb6b629b35484"
	needleReleaseCoreHash = "c605f26ab26444a0c54088019f580df48e3a263e751b2abc2b76f44925e091c6"
)

func init() {
	register(Set{Name: "needle", Title: "Long-context needle", MinContext: 40960, MinThinkingContext: 49152,
		MaxTokens: 4096, ThinkingTokens: 12288, Build: buildNeedle, Score: scoreFinal, SelfTest: selfTestFinal("needle")})
}

func buildNeedle(r *PyRandom, size int) []Question {
	qs := make([]Question, 0, size)
	for len(qs) < size {
		qs = append(qs, needleDocument(r)...)
	}
	return qs[:size]
}

func needleDocument(r *PyRandom) []Question {
	cabinets := []string{"amber", "cedar", "indigo", "ochre", "willow"}
	shuffle(r, cabinets)
	codes := r.Sample(9000000, len(cabinets))
	positions := make([]int, len(cabinets))
	for i := range positions {
		const band = needleParagraphs / needleDepthBands
		positions[i] = i*band + r.RandBelow(band)
	}

	var notes strings.Builder
	fmt.Fprintf(&notes, "Meeting notes of the %s\n\n", pick(r, societies))
	var offsets [needleDepthBands]int
	next := 0
	for p := 0; p < needleParagraphs; p++ {
		sentences := r.RandInt(4, 8)
		notes.WriteString(fillerSentence(r))
		for i := 1; i < sentences; i++ {
			notes.WriteByte(' ')
			notes.WriteString(fillerSentence(r))
		}
		if next < len(positions) && p == positions[next] {
			notes.WriteByte(' ')
			offsets[next] = notes.Len()
			fmt.Fprintf(&notes, "The recorded inventory code for the %s cabinet is %d.", cabinets[next], 1000000+codes[next])
			next++
		}
		notes.WriteString("\n\n")
	}

	doc := "Read the meeting notes below and answer using only the information in them.\n\n" + notes.String()
	qs := make([]Question, len(cabinets))
	for i, cabinet := range cabinets {
		ask := fmt.Sprintf("Question: What is the seven-digit inventory code for the %s cabinet? Give only the code in the final answer.\n", cabinet)
		qs[i] = numberQuestion("needle", doc+ask+answerInstruction, 1000000+codes[i])
		qs[i].Meta["needle_depth_percent"] = 100 * offsets[i] / notes.Len()
	}
	shuffle(r, qs)
	return qs
}
