package runner

import (
	"context"
	"encoding/json"
	"fmt"
	"os"
	"os/exec"
	"path"
	"path/filepath"
	"regexp"
	"strings"
)

var gpuUUIDPattern = regexp.MustCompile(`^GPU-[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$`)
var containerNamePattern = regexp.MustCompile(`^[a-zA-Z0-9][a-zA-Z0-9_.-]*$`)

// SetDockerGPUs recreates only the selected Compose service, using the existing local image.
func SetDockerGPUs(ctx context.Context, cacheDir, container string, uuids []string) error {
	if !containerNamePattern.MatchString(container) {
		return fmt.Errorf("invalid container name")
	}
	if len(uuids) == 0 {
		return fmt.Errorf("no GPU UUIDs selected")
	}
	for _, u := range uuids {
		if !gpuUUIDPattern.MatchString(u) {
			return fmt.Errorf("invalid GPU UUID %q", u)
		}
	}
	run := func(args ...string) ([]byte, error) {
		cmd := exec.CommandContext(ctx, "docker", args...)
		// Compose diagnostics may include interpolated secrets; return only the operation and exit status.
		out, err := cmd.Output()
		if err != nil {
			return nil, fmt.Errorf("docker %s failed: %w", args[0], err)
		}
		return out, nil
	}
	raw, err := run("inspect", "--format", `{"labels":{{json .Config.Labels}},"entrypoint":{{json .Config.Entrypoint}}}`, container)
	if err != nil {
		return err
	}
	var metadata struct {
		Labels     map[string]string
		Entrypoint []interface{}
	}
	if err = json.Unmarshal(raw, &metadata); err != nil {
		return fmt.Errorf("invalid container labels: %w", err)
	}
	labels := metadata.Labels
	project, service := labels["com.docker.compose.project"], labels["com.docker.compose.service"]
	files, dir := labels["com.docker.compose.project.config_files"], labels["com.docker.compose.project.working_dir"]
	if project == "" || service == "" || files == "" || !filepath.IsAbs(dir) {
		return fmt.Errorf("container %q has no local Compose configuration", container)
	}
	args := []string{"compose", "--project-name", project, "--project-directory", dir}
	for _, file := range strings.Split(files, ",") {
		if !filepath.IsAbs(file) {
			return fmt.Errorf("Compose file must be an absolute local path")
		}
		args = append(args, "-f", file)
	}
	if envFiles := labels["com.docker.compose.project.environment_file"]; envFiles != "" {
		for _, file := range strings.Split(envFiles, ",") {
			args = append(args, "--env-file", file)
		}
	}
	raw, err = run(append(args, "config", "--format", "json")...)
	if err != nil {
		return err
	}
	var compose map[string]interface{}
	if err = json.Unmarshal(raw, &compose); err != nil {
		return fmt.Errorf("invalid resolved Compose configuration: %w", err)
	}
	services, _ := compose["services"].(map[string]interface{})
	target, _ := services[service].(map[string]interface{})
	if target == nil {
		return fmt.Errorf("Compose service %q is missing", service)
	}
	if target["entrypoint"] == nil && metadata.Entrypoint != nil {
		target["entrypoint"] = metadata.Entrypoint
	}
	// Prefer the installed CDI specification when it covers every requested card.
	if cdi, e := exec.CommandContext(ctx, "nvidia-ctk", "cdi", "list").Output(); e == nil {
		available := map[string]bool{}
		for _, line := range strings.Fields(string(cdi)) {
			available[line] = true
		}
		all := true
		for _, u := range uuids {
			all = all && available["nvidia.com/gpu="+u]
		}
		if all {
			enableDockerCDI(target)
		}
	}
	if err = setDockerGPUDevices(target, uuids); err != nil {
		return err
	}
	if cacheDir == "" {
		cacheDir, err = os.UserCacheDir()
		if err != nil {
			return err
		}
		cacheDir = filepath.Join(cacheDir, "rigmetric-agent")
	}
	folder := filepath.Join(cacheDir, "docker-gpus")
	if err = os.MkdirAll(folder, 0700); err != nil {
		return err
	}
	if err = setDockerGPUProfile(target, folder, container, len(uuids)); err != nil {
		return err
	}
	path := filepath.Join(folder, container+".json")
	raw, err = json.Marshal(compose)
	if err != nil {
		return err
	}
	// Keep the resolved configuration for subsequent selections and recovery after a failed recreation.
	f, err := os.CreateTemp(folder, "Set-DockerGpus-*")
	if err != nil {
		return err
	}
	tmp := f.Name()
	defer os.Remove(tmp)
	if _, err = f.Write(raw); err != nil {
		f.Close()
		return err
	}
	if err = f.Close(); err != nil {
		return err
	}
	if err = os.Rename(tmp, path); err != nil {
		return err
	}
	_, err = run("compose", "--project-name", project, "--project-directory", dir, "-f", path, "up", "-d", "--no-build", "--pull", "never", "--no-deps", "--force-recreate", service)
	return err
}

func setDockerGPUDevices(service map[string]interface{}, uuids []string) error {
	env, _ := service["environment"].(map[string]interface{})
	if env == nil {
		env = map[string]interface{}{}
	}
	visible, _ := env["NVIDIA_VISIBLE_DEVICES"].(string)
	if strings.HasPrefix(visible, "nvidia.com/gpu=") {
		devices := make([]string, len(uuids))
		for i, u := range uuids {
			devices[i] = "nvidia.com/gpu=" + u
		}
		env["NVIDIA_VISIBLE_DEVICES"] = strings.Join(devices, ",")
	} else {
		deploy, _ := service["deploy"].(map[string]interface{})
		resources, _ := deploy["resources"].(map[string]interface{})
		reservations, _ := resources["reservations"].(map[string]interface{})
		devices, _ := reservations["devices"].([]interface{})
		found := false
		for _, raw := range devices {
			device, _ := raw.(map[string]interface{})
			if device["driver"] == "nvidia" {
				delete(device, "count")
				device["device_ids"] = uuids
				found = true
			}
		}
		if !found {
			return fmt.Errorf("Compose service has no NVIDIA device reservation or CDI selection")
		}
	}
	env["CUDA_VISIBLE_DEVICES"] = strings.Join(uuids, ",")
	service["environment"] = env
	return nil
}

// Strata-family profiles use container-local indexes, which change when visibility is restricted.
func setDockerGPUProfile(service map[string]interface{}, folder, container string, count int) error {
	env, _ := service["environment"].(map[string]interface{})
	profile, _ := env["MOMOE_CONFIG"].(string)
	entrypoint, _ := service["entrypoint"].([]interface{})
	if profile == "" {
		for _, arg := range entrypoint {
			if arg == "/opt/strata/Start-StrataApi.py" {
				profile = "/data/config/Start-Strata.json"
			}
		}
	}
	if profile == "" {
		return nil
	}
	// Container paths are POSIX even when the agent runs on Windows, so they use path, not filepath.
	if !path.IsAbs(profile) {
		return fmt.Errorf("engine profile must have an absolute path")
	}
	volumes, _ := service["volumes"].([]interface{})
	source, longest := "", 0
	for _, volume := range volumes {
		mount, _ := volume.(map[string]interface{})
		target, _ := mount["target"].(string)
		host, _ := mount["source"].(string)
		if mount["type"] != "bind" || !filepath.IsAbs(host) || !path.IsAbs(target) {
			continue
		}
		target = path.Clean(target)
		clean := path.Clean(profile)
		rel, inside := strings.CutPrefix(clean, strings.TrimSuffix(target, "/")+"/")
		if clean == target {
			rel, inside = "", true
		}
		if inside && len(target) > longest {
			source, longest = filepath.Join(host, filepath.FromSlash(rel)), len(target)
		}
	}
	if source == "" {
		return fmt.Errorf("engine GPU profile is not on a local bind mount")
	}
	raw, err := os.ReadFile(source)
	if err != nil {
		return fmt.Errorf("cannot read engine GPU profile: %w", err)
	}
	var config map[string]interface{}
	if len(raw) > 2<<20 {
		return fmt.Errorf("engine profile is too large")
	}
	if err = json.Unmarshal(raw, &config); err != nil || config == nil {
		return fmt.Errorf("invalid engine GPU profile")
	}
	if roles, _ := config["gpu_roles"].(map[string]interface{}); len(roles) > 0 {
		return fmt.Errorf("explicit GPU roles require a custom gpu_cmd")
	}
	indexes := make([]int, count)
	for i := range indexes {
		indexes[i] = i
	}
	config["gpu"], config["gpus_asked"] = indexes, true
	raw, err = json.Marshal(config)
	if err != nil {
		return err
	}
	copied := filepath.Join(folder, container+"-profile.json")
	if err = os.WriteFile(copied, raw, 0600); err != nil {
		return err
	}
	updated := make([]interface{}, 0, len(volumes)+1)
	for _, volume := range volumes {
		mount, _ := volume.(map[string]interface{})
		if mount["target"] != profile {
			updated = append(updated, volume)
		}
	}
	service["volumes"] = append(updated, map[string]interface{}{"type": "bind", "source": copied, "target": profile, "read_only": true})
	return nil
}

func enableDockerCDI(service map[string]interface{}) {
	deploy, _ := service["deploy"].(map[string]interface{})
	resources, _ := deploy["resources"].(map[string]interface{})
	reservations, _ := resources["reservations"].(map[string]interface{})
	devices, _ := reservations["devices"].([]interface{})
	filtered := []interface{}{}
	found := false
	for _, raw := range devices {
		device, _ := raw.(map[string]interface{})
		if device["driver"] == "nvidia" {
			found = true
		} else {
			filtered = append(filtered, raw)
		}
	}
	env, _ := service["environment"].(map[string]interface{})
	if !found {
		return
	}
	if len(filtered) == 0 {
		delete(reservations, "devices")
	} else {
		reservations["devices"] = filtered
	}
	if env == nil {
		env = map[string]interface{}{}
	}
	env["NVIDIA_VISIBLE_DEVICES"] = "nvidia.com/gpu=all"
	service["environment"], service["runtime"] = env, "nvidia"
}
