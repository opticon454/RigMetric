package discovery

import (
	"os"
	"path/filepath"
	"strings"
)

// Model represents a discovered LLM model file or directory.
type Model struct {
	Path      string `json:"path"`
	Name      string `json:"name"`
	Format    string `json:"format"`
	SizeBytes int64  `json:"size_bytes"`
}

// Models scans the given paths and returns discovered models.
// Paths may contain glob patterns which are expanded.
// Missing or unreadable paths are skipped silently.
// Directory traversal depth is limited to 6 levels.
// Results are capped at 5000 entries.
func Models(paths []string) []Model {
	var models []Model
	seen := make(map[string]struct{})

	for _, p := range paths {
		matches, err := filepath.Glob(p)
		if err != nil {
			continue
		}
		if len(matches) == 0 {
			continue
		}
		for _, m := range matches {
			discover(m, &models, seen, 0)
			if len(models) >= 5000 {
				return models
			}
		}
	}

	return models
}

func discover(path string, models *[]Model, seen map[string]struct{}, depth int) {
	if depth > 6 {
		return
	}

	info, err := os.Stat(path)
	if err != nil {
		return
	}

	if info.IsDir() {
		discoverDir(path, models, seen, depth)
		return
	}

	discoverFile(path, info, models, seen)
}

func discoverFile(path string, info os.FileInfo, models *[]Model, seen map[string]struct{}) {
	if !strings.HasSuffix(strings.ToLower(info.Name()), ".gguf") {
		return
	}

	abs, err := filepath.Abs(path)
	if err != nil {
		abs = path
	}
	if _, ok := seen[abs]; ok {
		return
	}
	seen[abs] = struct{}{}

	*models = append(*models, Model{
		Path:      abs,
		Name:      info.Name(),
		Format:    "gguf",
		SizeBytes: info.Size(),
	})
}

func discoverDir(dirPath string, models *[]Model, seen map[string]struct{}, depth int) {
	files, err := os.ReadDir(dirPath)
	if err != nil {
		return
	}

	// Check if this is a safetensors directory: must have config.json and at least one *.safetensors
	hasConfig, hasSafetensors := false, false
	for _, f := range files {
		if !f.IsDir() {
			name := f.Name()
			if name == "config.json" {
				hasConfig = true
			}
			if strings.HasSuffix(strings.ToLower(name), ".safetensors") {
				hasSafetensors = true
			}
		}
	}
	if hasConfig && hasSafetensors {
		abs, err := filepath.Abs(dirPath)
		if err != nil {
			abs = dirPath
		}
		if _, ok := seen[abs]; ok {
			return
		}
		seen[abs] = struct{}{}
		*models = append(*models, Model{
			Path:   abs,
			Name:   filepath.Base(dirPath),
			Format: "safetensors",
		})
		return
	}

	// Check for .gguf files at this level
	for _, f := range files {
		if !f.IsDir() {
			info, err := f.Info()
			if err == nil {
				discoverFile(filepath.Join(dirPath, f.Name()), info, models, seen)
			}
		}
	}

	// Recurse into subdirectories
	for _, f := range files {
		if f.IsDir() {
			discover(filepath.Join(dirPath, f.Name()), models, seen, depth+1)
		}
	}
}
