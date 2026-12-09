package runner

import "testing"

func TestEngineVersionReachesSpeedAndQualityRuns(t *testing.T) {
	for _, tc := range []struct {
		name, configured, reported, want string
		probes                           int32
	}{
		{"detected", "", "0.10.2", "0.10.2", 2},
		{"configured", "pinned-build", "0.10.2", "pinned-build", 0},
		{"unavailable", "", "", "", 2},
	} {
		t.Run(tc.name, func(t *testing.T) {
			fe := newFakeEngine(t, fault{version: tc.reported})
			cfg := cfg(fe.URL)
			cfg.Engines[0].EngineName = "vllm"
			cfg.Engines[0].EngineVersion = tc.configured
			for _, step := range []struct {
				test, kind string
				params     Message
			}{
				{"speed.short", "speed", Message{"warmup": 0, "runs": 1, "output_tokens": 4}},
				{"quality.reasoning", "quality", Message{"size": 1}},
			} {
				up := &fakeUp{}
				r := &Runner{Cfg: cfg, Up: up}
				if err := r.Step(t.Context(), "j", step.test, step.params); err != nil {
					t.Fatal(err)
				}
				if len(up.runs) != 1 || up.runs[0]["kind"] != step.kind || up.runs[0]["engine_version"] != tc.want {
					t.Errorf("%s should record version %q: %+v", step.test, tc.want, up.runs)
				}
				if status, _ := finishOf(t, up); status != "complete" {
					t.Errorf("%s finished with status %q", step.test, status)
				}
			}
			if got := fe.versionProbes.Load(); got != tc.probes {
				t.Errorf("version probes = %d, want %d", got, tc.probes)
			}
			if cfg.Engines[0].EngineVersion != tc.configured {
				t.Error("version lookup changed the engine profile")
			}
		})
	}
}
