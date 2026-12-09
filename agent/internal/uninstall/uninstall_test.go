package uninstall

import (
	"os"
	"path/filepath"
	"testing"

	"rigmetric/agent/internal/config"
)

func mkcfg(t *testing.T, spool, cache string) *config.Config {
	t.Helper()
	c := &config.Config{SpoolDir: spool, CacheDir: cache}

	return c
}

func TestPathsListsFiles(t *testing.T) {
	dir := t.TempDir()
	cfgPath := filepath.Join(dir, "agent.json")
	exePath := filepath.Join(dir, "rigmetric-agent")
	if err := os.WriteFile(cfgPath, []byte(`{}`), 0o600); err != nil {
		t.Fatalf("WriteFile cfgPath: %v", err)
	}
	if err := os.WriteFile(exePath, []byte("#!/bin/sh"), 0o755); err != nil {
		t.Fatalf("WriteFile exePath: %v", err)
	}
	if err := os.WriteFile(cfgPath+".env", []byte("TOKEN=x"), 0o600); err != nil {
		t.Fatalf("WriteFile cfgPath.env: %v", err)
	}

	spoolDir := t.TempDir()
	cacheDir := t.TempDir()
	plan := Paths(cfgPath, exePath, "", mkcfg(t, spoolDir, cacheDir))

	if len(plan.Files) != 3 {
		t.Fatalf("want 3 files, got %d", len(plan.Files))
	}
	if plan.Files[0] != cfgPath {
		t.Errorf("files[0] = %q, want %q", plan.Files[0], cfgPath)
	}
	if plan.Files[1] != cfgPath+".env" {
		t.Errorf("files[1] = %q, want %q", plan.Files[1], cfgPath+".env")
	}
	if plan.Files[2] != exePath {
		t.Errorf("files[2] = %q, want %q", plan.Files[2], exePath)
	}
}

func TestPathsSkipsMissingEnvFile(t *testing.T) {
	dir := t.TempDir()
	cfgPath := filepath.Join(dir, "agent.json")
	exePath := filepath.Join(dir, "rigmetric-agent")
	if err := os.WriteFile(cfgPath, []byte(`{}`), 0o600); err != nil {
		t.Fatalf("WriteFile cfgPath: %v", err)
	}
	if err := os.WriteFile(exePath, []byte("#!/bin/sh"), 0o755); err != nil {
		t.Fatalf("WriteFile exePath: %v", err)
	}

	spoolDir := t.TempDir()
	cacheDir := t.TempDir()
	plan := Paths(cfgPath, exePath, "", mkcfg(t, spoolDir, cacheDir))

	if len(plan.Files) != 2 {
		t.Fatalf("want 2 files, got %d", len(plan.Files))
	}
}

func TestPathsListsDirs(t *testing.T) {
	plan := Paths("cfg", "exe", "", mkcfg(t, "/var/spool/agent", "/var/cache/agent"))

	if len(plan.Dirs) != 2 {
		t.Fatalf("want 2 dirs, got %d", len(plan.Dirs))
	}
	if plan.Dirs[0] != "/var/spool/agent" {
		t.Errorf("dirs[0] = %q", plan.Dirs[0])
	}
	if plan.Dirs[1] != "/var/cache/agent" {
		t.Errorf("dirs[1] = %q", plan.Dirs[1])
	}
}

func TestPathsEmptyDirsWhenNotSet(t *testing.T) {
	plan := Paths("cfg", "exe", "", &config.Config{})

	if len(plan.Dirs) != 0 {
		t.Errorf("want 0 dirs, got %d", len(plan.Dirs))
	}
}

func TestPathsSystemdUnitFromCgroup(t *testing.T) {
	cgroup := "0::/system.slice/rigmetric-agent.service\n"
	spoolDir := t.TempDir()
	cacheDir := t.TempDir()
	plan := Paths("cfg", "exe", cgroup, mkcfg(t, spoolDir, cacheDir))

	if plan.Unit != "rigmetric-agent.service" {
		t.Errorf("unit = %q, want %q", plan.Unit, "rigmetric-agent.service")
	}
	if plan.UserUnit {
		t.Error("userUnit should be false for system unit")
	}
}

func TestPathsUserUnitFromCgroup(t *testing.T) {
	cgroup := "0::/user.slice/user-1000.slice/user@1000.service/system.slice/rigmetric-agent.service\n"
	spoolDir := t.TempDir()
	cacheDir := t.TempDir()
	plan := Paths("cfg", "exe", cgroup, mkcfg(t, spoolDir, cacheDir))

	if plan.Unit != "rigmetric-agent.service" {
		t.Errorf("unit = %q, want %q", plan.Unit, "rigmetric-agent.service")
	}
	if !plan.UserUnit {
		t.Error("userUnit should be true for user unit")
	}
}

func TestPathsNoUnitFromEmptyCgroup(t *testing.T) {
	spoolDir := t.TempDir()
	cacheDir := t.TempDir()
	plan := Paths("cfg", "exe", "", mkcfg(t, spoolDir, cacheDir))

	if plan.Unit != "" {
		t.Errorf("unit = %q, want empty", plan.Unit)
	}
}

func TestPathsMarkerPath(t *testing.T) {
	dir := t.TempDir()
	cfgPath := filepath.Join(dir, "agent.json")

	spoolDir := t.TempDir()
	cacheDir := t.TempDir()
	plan := Paths(cfgPath, "exe", "", mkcfg(t, spoolDir, cacheDir))

	wantMarker := filepath.Join(dir, "uninstalled")
	if plan.Marker != wantMarker {
		t.Errorf("marker = %q, want %q", plan.Marker, wantMarker)
	}
}

func TestPathsMarkerUnderBootConfig(t *testing.T) {
	spoolDir := t.TempDir()
	cacheDir := t.TempDir()
	plan := Paths("/boot/config/agent.json", "exe", "", mkcfg(t, spoolDir, cacheDir))

	wantMarker := "/boot/config/uninstalled"
	if got := filepath.ToSlash(plan.Marker); got != wantMarker { // Windows joins paths with backslashes and adds a drive
		t.Errorf("marker = %q, want %q", got, wantMarker)
	}
}
