package inventory

import "testing"

func TestParseNvidiaSMIDiscreteAndUnified(t *testing.T) {
	in := "0, NVIDIA RTX A5000, GPU-aaa, 24564, 615.71.10, 94.02.5C.00.0D, 00000000:02:00.0, 4, 16, 230.00\n" +
		"1, NVIDIA GB10, GPU-bbb, [N/A], 580.178.04, [N/A], 0000000F:01:00.0, [N/A], [N/A], [N/A]\n"
	g := ParseNvidiaSMI(in)
	if len(g) != 2 {
		t.Fatalf("got %d gpus", len(g))
	}
	if g[0].VRAMMiB == nil || *g[0].VRAMMiB != 24564 || g[0].UnifiedMem || g[0].PCIeGen != "4" || g[0].PowerLimitW != "230.00" {
		t.Errorf("discrete GPU wrong: %+v", g[0])
	}
	if g[1].VRAMMiB != nil || !g[1].UnifiedMem || g[1].PCIeGen != "" || g[1].Index != 1 {
		t.Errorf("unified GPU must have null VRAM, never zero: %+v", g[1])
	}
	if len(ParseNvidiaSMI("")) != 0 || len(ParseNvidiaSMI("garbage")) != 0 {
		t.Error("bad input must give no GPUs")
	}
}

func TestCapabilities(t *testing.T) {
	if c := Capabilities(map[string]interface{}{"docker": true}); c[len(c)-1] != "docker" {
		t.Errorf("docker missing: %v", c)
	}
	for _, c := range Capabilities(map[string]interface{}{}) {
		if c == "docker" {
			t.Error("docker must not be claimed when absent")
		}
	}
}
