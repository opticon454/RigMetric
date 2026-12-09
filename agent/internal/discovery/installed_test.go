package discovery

import (
	"context"
	"os"
	"path/filepath"
	"testing"
)

func TestInstalledEvidenceUsesNamesAndCancellation(t *testing.T) {
	root := t.TempDir()
	for _, name := range []string{"Start-Momoe.service", "unrelated.service"} {
		if err := os.WriteFile(filepath.Join(root, name), []byte("SECRET_COMMAND"), 0600); err != nil {
			t.Fatal(err)
		}
	}
	got := readInstalledNames(context.Background(), root, ".service", false)
	if len(got) != 1 || got[0] != "Start-Momoe" {
		t.Fatalf("unexpected installed services %v", got)
	}
	if err := os.Mkdir(filepath.Join(root, "42"), 0700); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(root, "42", "comm"), []byte("momoe\n"), 0600); err != nil {
		t.Fatal(err)
	}
	got = readProcesses(context.Background(), root)
	if len(got) != 1 || got[0] != "momoe" {
		t.Fatalf("unexpected processes %v", got)
	}
	ctx, cancel := context.WithCancel(context.Background())
	cancel()
	if len(readProcesses(ctx, root)) != 0 || len(readInstalledNames(ctx, root, ".service", false)) != 0 {
		t.Fatal("cancelled collection read evidence")
	}
}
func TestInstalledContainerStatesAndListeningPorts(t *testing.T) {
	body := []byte("{\"Names\":\"strata\",\"Image\":\"example/strata\",\"State\":\"exited\",\"Ports\":\"0.0.0.0:8080->8080/tcp\"}\n" +
		"{\"Names\":\"momoe\",\"Image\":\"example/momoe\",\"State\":\"running\",\"Ports\":\"0.0.0.0:8081->8080/tcp\"}\n" +
		"{\"Names\":\"db\",\"Image\":\"postgres\",\"State\":\"running\"}")
	engines, ports := parseInstalledContainers(body, nil)
	if len(engines) != 2 || engines[0].Image != "example/strata" || engines[0].Ports != "0.0.0.0:8080->8080/tcp" {
		t.Fatalf("container metadata lost %+v", engines)
	}
	if len(engines) != 2 || engines[0].Status != "stopped" || engines[0].BaseURL != "" || engines[1].BaseURL != "http://127.0.0.1:8081" || len(ports) != 1 || ports[0] != 8081 {
		t.Fatalf("unexpected containers %+v ports %v", engines, ports)
	}
	got := parseListeningPorts(" 0: 00000000:1F91 00000000:0000 0A\n 1: 00000000:1F90 00000000:0000 01\n")
	if len(got) != 1 || got[0] != 8081 {
		t.Fatalf("unexpected listener ports %v", got)
	}
}

func TestNativeAliasesSurviveEvidenceMerge(t *testing.T) {
	got := MergeEngines(nil, []string{"llama-server", "text-generation-inference"}, nil, nil, nil, nil)
	if len(got) != 2 || got[0].EngineName != "llama.cpp" || got[1].EngineName != "tgi" {
		t.Fatalf("native aliases lost %+v", got)
	}
}

func TestContainerOnItsOwnNetworkGetsAnEndpoint(t *testing.T) {
	in := []Engine{{Name: "llama-swap", EngineName: "llama-swap", Status: "unreachable"}, {Name: "gone", Status: "stopped"}}
	body := []byte(`[{"Name":"/llama-swap","Config":{"ExposedPorts":{"8080/tcp":{}}},"NetworkSettings":{"Networks":{"br0.11":{"IPAddress":"192.0.2.3"}}}}]`)
	out := applyContainerNetworks(in, body)
	if len(out) != 2 || out[0].BaseURL != "http://192.0.2.3:8080" || out[1].BaseURL != "" {
		t.Fatalf("unexpected %+v", out)
	}
}

func TestInstalledDockerUsesBoundedFields(t *testing.T) {
	_, cleanup := buildFakeDocker(t, "success")
	defer cleanup()
	got := Installed(context.Background(), true)
	if len(got.Containers) != 1 || got.Containers[0].BaseURL != "http://127.0.0.1:8080" {
		t.Fatalf("running container missing: %+v", got.Containers)
	}
}
