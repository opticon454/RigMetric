package runner

import (
	"context"
	"encoding/json"
	"os"
	"path/filepath"
	"reflect"
	"runtime"
	"strings"
	"testing"
)

func TestDockerGPUSelectionPreservesService(t *testing.T) {
	uuids := []string{"GPU-00000000-0000-0000-0000-000000000001", "GPU-00000000-0000-0000-0000-000000000002", "GPU-00000000-0000-0000-0000-000000000003"}
	for _, cdi := range []bool{false, true} {
		service := map[string]interface{}{"image": "existing:local", "networks": map[string]interface{}{"management": map[string]interface{}{"ipv4_address": "192.0.2.3"}}, "volumes": []interface{}{"/models:/models:ro"}, "environment": map[string]interface{}{"API_KEY_FILE": "/run/secrets/key"}}
		env := service["environment"].(map[string]interface{})
		if cdi {
			service["runtime"] = "nvidia"
			env["NVIDIA_VISIBLE_DEVICES"] = "nvidia.com/gpu=all"
		} else {
			service["deploy"] = map[string]interface{}{"resources": map[string]interface{}{"reservations": map[string]interface{}{"devices": []interface{}{map[string]interface{}{"driver": "nvidia", "count": "all", "capabilities": []interface{}{"gpu"}}}}}}
		}
		for _, selection := range [][]string{uuids[:1], uuids[1:2], uuids[2:], uuids} {
			if err := setDockerGPUDevices(service, selection); err != nil {
				t.Fatal(err)
			}
			if env["API_KEY_FILE"] != "/run/secrets/key" || service["image"] != "existing:local" || env["CUDA_VISIBLE_DEVICES"] != strings.Join(selection, ",") {
				t.Fatalf("service settings lost: %+v", service)
			}
			if cdi {
				want := []string{}
				for _, u := range selection {
					want = append(want, "nvidia.com/gpu="+u)
				}
				if env["NVIDIA_VISIBLE_DEVICES"] != strings.Join(want, ",") || service["runtime"] != "nvidia" {
					t.Fatal("CDI selection lost")
				}
			} else {
				d := service["deploy"].(map[string]interface{})["resources"].(map[string]interface{})["reservations"].(map[string]interface{})["devices"].([]interface{})[0].(map[string]interface{})
				if _, ok := d["count"]; ok || !reflect.DeepEqual(d["device_ids"], selection) {
					t.Fatalf("incorrect reservation: %+v", d)
				}
			}
		}
	}
	if err := setDockerGPUDevices(map[string]interface{}{}, uuids); err == nil {
		t.Fatal("unsupported service accepted")
	}
}

func TestDockerGPURecreationUsesLocalServiceOnly(t *testing.T) {
	if runtime.GOOS == "windows" {
		t.Skip("shell fixture")
	}
	dir := t.TempDir()
	fixture := `#!/bin/sh
if [ "$1" = inspect ]; then
 printf '%s' '{"labels":{"com.docker.compose.project":"test","com.docker.compose.service":"engine","com.docker.compose.project.working_dir":"/stack","com.docker.compose.project.config_files":"/stack/compose.yml"},"entrypoint":["/engine"]}'
elif [ "$8" = config ]; then
 printf '%s' '{"services":{"engine":{"image":"engine:local","deploy":{"resources":{"reservations":{"devices":[{"driver":"nvidia","count":"all","capabilities":["gpu"]}]}}}}}}'
else
 printf '%s\n' "$@" > "$RIGMETRIC_TEST_DOCKER_ARGS"
fi
`
	if err := os.WriteFile(filepath.Join(dir, "docker"), []byte(fixture), 0700); err != nil {
		t.Fatal(err)
	}
	t.Setenv("PATH", dir+string(os.PathListSeparator)+os.Getenv("PATH"))
	argsFile := filepath.Join(dir, "args")
	t.Setenv("RIGMETRIC_TEST_DOCKER_ARGS", argsFile)
	uuid := "GPU-00000000-0000-0000-0000-000000000001"
	if err := SetDockerGPUs(context.Background(), dir, "engine", []string{uuid}); err != nil {
		t.Fatal(err)
	}
	args, err := os.ReadFile(argsFile)
	if err != nil {
		t.Fatal(err)
	}
	if !strings.HasSuffix(string(args), "up\n-d\n--no-build\n--pull\nnever\n--no-deps\n--force-recreate\nengine\n") {
		t.Fatalf("unsafe recreate arguments: %s", args)
	}
	path := filepath.Join(dir, "docker-gpus", "engine.json")
	raw, err := os.ReadFile(path)
	if err != nil {
		t.Fatal(err)
	}
	var config map[string]interface{}
	if json.Unmarshal(raw, &config) != nil || !strings.Contains(string(raw), uuid) {
		t.Fatalf("selection missing: %s", raw)
	}
	info, _ := os.Stat(path)
	if info.Mode().Perm() != 0600 {
		t.Fatal("resolved config permissions expose secrets")
	}
	for _, selection := range [][]string{nil, {"--bad"}} {
		if err := SetDockerGPUs(context.Background(), dir, "engine", selection); err == nil {
			t.Fatal("invalid selection accepted")
		}
	}
	if err := SetDockerGPUs(context.Background(), dir, "--bad", []string{uuid}); err == nil {
		t.Fatal("invalid container accepted")
	}
}

func TestDockerGPUProfileRemapsContainerIndexes(t *testing.T) {
	for _, count := range []int{1, 2, 3} {
		dir := t.TempDir()
		service := map[string]interface{}{"environment": map[string]interface{}{"MOMOE_CONFIG": "/data/config/selected.json"}, "volumes": []interface{}{map[string]interface{}{"type": "bind", "source": dir, "target": "/data"}}}
		if err := os.MkdirAll(filepath.Join(dir, "config"), 0700); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(filepath.Join(dir, "config", "selected.json"), []byte(`{"gpu":[0,1,2],"model_name":"real-model","args":[],"tokenizer":"/models/tokenizer"}`), 0600); err != nil {
			t.Fatal(err)
		}
		if err := setDockerGPUProfile(service, dir, "momoe", count); err != nil {
			t.Fatal(err)
		}
		raw, err := os.ReadFile(filepath.Join(dir, "momoe-profile.json"))
		if err != nil {
			t.Fatal(err)
		}
		var profile map[string]interface{}
		json.Unmarshal(raw, &profile)
		if len(profile["gpu"].([]interface{})) != count || profile["model_name"] != "real-model" || profile["tokenizer"] != "/models/tokenizer" {
			t.Fatalf("bad profile: %s", raw)
		}
		if len(service["volumes"].([]interface{})) != 2 {
			t.Fatal("model/data volume lost")
		}
		if err := setDockerGPUProfile(service, dir, "momoe", count); err != nil {
			t.Fatal(err)
		}
		if len(service["volumes"].([]interface{})) != 2 {
			t.Fatal("profile mount duplicated")
		}
	}
}

func TestDockerCDIPreservesOtherReservations(t *testing.T) {
	service := map[string]interface{}{}
	json.Unmarshal([]byte(`{"deploy":{"resources":{"reservations":{"memory":"1G","devices":[{"driver":"nvidia","count":"all"},{"driver":"other","device_ids":["other-device"]}]}}},"volumes":["/models:/models:ro"]}`), &service)
	enableDockerCDI(service)
	if err := setDockerGPUDevices(service, []string{"GPU-test"}); err != nil {
		t.Fatal(err)
	}
	r := service["deploy"].(map[string]interface{})["resources"].(map[string]interface{})["reservations"].(map[string]interface{})
	if r["memory"] != "1G" || len(r["devices"].([]interface{})) != 1 || service["runtime"] != "nvidia" {
		t.Fatal("unrelated reservations lost")
	}
}
