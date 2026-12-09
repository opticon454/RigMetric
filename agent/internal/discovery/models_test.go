package discovery

import (
	"fmt"
	"os"
	"path/filepath"
	"testing"
)

func TestModels_GGUFFiles(t *testing.T) {
	tmp := t.TempDir()

	f1 := filepath.Join(tmp, "model-a.Q4_0.gguf")
	f2 := filepath.Join(tmp, "model-b.Q8_0.gguf")
	if err := os.WriteFile(f1, []byte("fake"), 0644); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(f2, []byte("fake"), 0644); err != nil {
		t.Fatal(err)
	}

	got := Models([]string{f1, f2})
	if len(got) != 2 {
		t.Fatalf("expected 2 models, got %d", len(got))
	}
	for _, m := range got {
		if m.Format != "gguf" {
			t.Errorf("expected format gguf, got %s", m.Format)
		}
		if m.SizeBytes != 4 {
			t.Errorf("expected size 4, got %d", m.SizeBytes)
		}
	}
}

func TestModels_SafetensorsDir(t *testing.T) {
	tmp := t.TempDir()

	modelDir := filepath.Join(tmp, "my-model")
	if err := os.Mkdir(modelDir, 0755); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(modelDir, "config.json"), []byte("{}"), 0644); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(modelDir, "model.safetensors"), []byte("fake"), 0644); err != nil {
		t.Fatal(err)
	}

	got := Models([]string{modelDir})
	if len(got) != 1 {
		t.Fatalf("expected 1 model, got %d", len(got))
	}
	m := got[0]
	if m.Format != "safetensors" {
		t.Errorf("expected format safetensors, got %s", m.Format)
	}
	if m.Name != "my-model" {
		t.Errorf("expected name my-model, got %s", m.Name)
	}
}

func TestModels_SafetensorsMissingConfig(t *testing.T) {
	tmp := t.TempDir()

	modelDir := filepath.Join(tmp, "no-config")
	if err := os.Mkdir(modelDir, 0755); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(modelDir, "model.safetensors"), []byte("fake"), 0644); err != nil {
		t.Fatal(err)
	}

	got := Models([]string{modelDir})
	if len(got) != 0 {
		t.Fatalf("expected 0 models, got %d", len(got))
	}
}

func TestModels_SafetensorsMissingSafetensors(t *testing.T) {
	tmp := t.TempDir()

	modelDir := filepath.Join(tmp, "no-tensors")
	if err := os.Mkdir(modelDir, 0755); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(modelDir, "config.json"), []byte("{}"), 0644); err != nil {
		t.Fatal(err)
	}

	got := Models([]string{modelDir})
	if len(got) != 0 {
		t.Fatalf("expected 0 models, got %d", len(got))
	}
}

func TestModels_MissingPath(t *testing.T) {
	got := Models([]string{"/nonexistent/path/that/does/not/exist.gguf"})
	if len(got) != 0 {
		t.Fatalf("expected 0 models for missing path, got %d", len(got))
	}
}

func TestModels_GlobPattern(t *testing.T) {
	tmp := t.TempDir()

	f1 := filepath.Join(tmp, "a.gguf")
	f2 := filepath.Join(tmp, "b.gguf")
	f3 := filepath.Join(tmp, "c.txt")
	for _, p := range []string{f1, f2, f3} {
		if err := os.WriteFile(p, []byte("fake"), 0644); err != nil {
			t.Fatal(err)
		}
	}

	got := Models([]string{filepath.Join(tmp, "*.gguf")})
	if len(got) != 2 {
		t.Fatalf("expected 2 models from glob, got %d", len(got))
	}
}

func TestModels_NestedGGUF(t *testing.T) {
	tmp := t.TempDir()

	deep := filepath.Join(tmp, "a", "b", "c", "d", "e", "f", "g")
	if err := os.MkdirAll(deep, 0755); err != nil {
		t.Fatal(err)
	}
	deepFile := filepath.Join(deep, "deep.gguf")
	if err := os.WriteFile(deepFile, []byte("deep"), 0644); err != nil {
		t.Fatal(err)
	}

	// Depth 6 means tmp/a/b/c/d/e/f/g is depth 7 from tmp (0-indexed: a=1, b=2, c=3, d=4, e=5, f=6, g=7)
	// So this should NOT be found (depth > 6)
	got := Models([]string{tmp})
	if len(got) != 0 {
		t.Fatalf("expected 0 models at depth 7, got %d", len(got))
	}

	// At depth 5 (a/b/c/d/e/f)
	shallow := filepath.Join(tmp, "a", "b", "c", "d", "e", "shallow.gguf")
	if err := os.WriteFile(shallow, []byte("shallow"), 0644); err != nil {
		t.Fatal(err)
	}

	got = Models([]string{tmp})
	if len(got) != 1 {
		t.Fatalf("expected 1 model at depth 5, got %d", len(got))
	}
	if got[0].Name != "shallow.gguf" {
		t.Errorf("expected shallow.gguf, got %s", got[0].Name)
	}
}

func TestModels_Deduplication(t *testing.T) {
	tmp := t.TempDir()

	f := filepath.Join(tmp, "model.gguf")
	if err := os.WriteFile(f, []byte("fake"), 0644); err != nil {
		t.Fatal(err)
	}

	got := Models([]string{f, f})
	if len(got) != 1 {
		t.Fatalf("expected 1 model after dedup, got %d", len(got))
	}
}

func TestModels_5000Limit(t *testing.T) {
	tmp := t.TempDir()

	for i := 0; i < 5005; i++ {
		p := filepath.Join(tmp, fmt.Sprintf("model-%05d.gguf", i))
		if err := os.WriteFile(p, []byte("fake"), 0644); err != nil {
			t.Fatal(err)
		}
	}

	got := Models([]string{filepath.Join(tmp, "*.gguf")})
	if len(got) > 5000 {
		t.Fatalf("expected at most 5000 models, got %d", len(got))
	}
	if len(got) != 5000 {
		t.Fatalf("expected exactly 5000 models, got %d", len(got))
	}
}
