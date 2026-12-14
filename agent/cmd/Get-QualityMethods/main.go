// Get-QualityMethods prints the generated-set method IDs used to rescore historical replies.
package main

import (
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"flag"
	"fmt"
	"os"
	"strconv"
	"strings"

	"rigmetric/agent/internal/quality"
)

type method struct {
	Set       string   `json:"set"`
	Size      int      `json:"size"`
	Thinking  string   `json:"thinking"`
	Questions string   `json:"questions_sha256"`
	Template  string   `json:"template_sha256"`
	Current   string   `json:"current"`
	Previous  []string `json:"previous"`
}

func main() {
	development := flag.Bool("include-compatible-development", false, "include the compatible development method used before the v1.1 agent rollout")
	flag.Parse()
	sizes := flag.Args()
	if len(sizes) == 0 {
		sizes = []string{"100", "500"}
	}
	var methods []method
	for _, arg := range sizes {
		size, err := strconv.Atoi(arg)
		if err != nil || size < 1 || size > quality.FinalistSize {
			fmt.Fprintf(os.Stderr, "invalid generated set size %q\n", arg)
			os.Exit(2)
		}
		for _, name := range quality.Names() {
			set, _ := quality.Get(name)
			if set.Public != nil {
				continue
			}
			questions := quality.QuestionsHash(set.Questions(size))
			for i, mode := range []string{"off", "on"} {
				template := quality.TemplateHash(set.Template(i == 1))
				current := quality.MethodID(name, questions, template)
				// v1.1.0, v1.1.1 and v1.1.3 shared IDs; v1.1.2 briefly used a different digest.
				hashes := []string{
					"55ab0f509ca3d4199bac96679b1caa019360ae1aa7ed51b6771bb6b629b35484",
					"beff4e38e6cbb216994a2bc5a363265b45a12cdfb3bb3043d5352a970da2305b",
				}
				if name == "needle" {
					hashes = []string{
						"7807973a9ea77b6ece163fa03d951b9fd39d949cd46434d5ed52a0c07525c820",
						"bbc874e8532118af88a171eefdbaf4ef699b6f4bba7713afd26fa46e1061aa16",
					}
				} else if *development {
					// These requests and graders also match the pre-release development build.
					hashes = append(hashes, "a7141e6d82c96ad96a3ef900bae9f62fbd9ae6bb486d0d74fe130bc10142b27d")
				}
				entry := method{Set: name, Size: size, Thinking: mode, Questions: questions, Template: template, Current: current}
				for _, hash := range hashes {
					data := strings.Join([]string{"quality", name, questions, template, hash}, "\x00")
					sum := sha256.Sum256([]byte(data))
					entry.Previous = append(entry.Previous, hex.EncodeToString(sum[:16]))
				}
				methods = append(methods, entry)
			}
		}
	}
	if err := json.NewEncoder(os.Stdout).Encode(methods); err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
}
