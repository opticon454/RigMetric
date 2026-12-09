package inventory

import "testing"

func TestParseWindowsDIMMs(t *testing.T) {
	for _, text := range []string{
		`[{"slot":"DIMMA1","manufacturer":"Example","part_number":"RAM-32","size":"32 GB","configured_speed":"4800 MT/s","rated_speed":"5600 MT/s"}]`,
		"\ufeff" + `[{"slot":"DIMMA1","manufacturer":"Example","part_number":"RAM-32","size":"32 GB","configured_speed":"4800 MT/s","rated_speed":"5600 MT/s"}]`,
	} {
		modules := ParseWindowsDIMMs(text)
		if len(modules) != 1 || modules[0]["configured_speed"] != "4800 MT/s" || modules[0]["part_number"] != "RAM-32" {
			t.Fatalf("unexpected modules: %#v", modules)
		}
	}
	if modules := ParseWindowsDIMMs(`[{"slot":"A","size":"32 GB"},null,{"slot":"B","size":"16 GB"}]`); len(modules) != 2 {
		t.Fatalf("lost modules: %#v", modules)
	}
	for _, text := range []string{"", "unavailable", "null", "[]", `[null]`, `[{"size":"0 GB"}]`, `[{}]`, `{}`, `[{"size":32}]`, `[{`} {
		if modules := ParseWindowsDIMMs(text); len(modules) != 0 {
			t.Fatalf("invalid or unavailable inventory produced modules: %#v", modules)
		}
	}
}
