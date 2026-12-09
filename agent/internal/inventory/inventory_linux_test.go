//go:build linux

package inventory

import (
	"context"
	"testing"
)

func TestParseDIMMsKeepsPopulatedSlotsOnly(t *testing.T) {
	text := "Memory Device\n\tSize: 32 GB\n\tLocator: DIMM_A1\n\tManufacturer: Corsair\n\tPart Number: CMK64GX5M2B5600C40 \n\tSpeed: 5600 MT/s\n\tConfigured Memory Speed: 4800 MT/s\n\n" +
		"Memory Device\n\tSize: No Module Installed\n\tLocator: DIMM_B1\n"
	d := parseDIMMs(text)
	if len(d) != 1 || d[0]["manufacturer"] != "Corsair" || d[0]["part_number"] != "CMK64GX5M2B5600C40" || d[0]["configured_speed"] != "4800 MT/s" || d[0]["rated_speed"] != "5600 MT/s" {
		t.Fatalf("unexpected: %+v", d)
	}
}

func TestCollectNeverReportsEmptyDimmsAsNull(t *testing.T) {
	inv := collectPlatform(context.Background())
	if v, present := inv["dimms"]; present && v == nil {
		t.Error("dimms must be absent when unreadable, never null")
	}
	if cpu, ok := inv["cpu"].(map[string]interface{}); ok {
		if m, _ := cpu["model"].(string); m == "" {
			t.Error("cpu model should be set when lscpu works")
		}
	}
}
