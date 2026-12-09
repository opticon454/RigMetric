package discovery

import (
	"fmt"
	"net/url"
	"sort"
	"strings"
)

type Engine struct {
	Name       string   `json:"name"`
	EngineName string   `json:"engine"`
	BaseURL    string   `json:"base_url"`
	Models     []string `json:"models"`
	Status     string   `json:"status"`
	Sources    []string `json:"sources"`
	Configured bool     `json:"configured"`
	Image      string   `json:"image,omitempty"`
	Ports      string   `json:"ports,omitempty"`
}

func inferEngine(s string) string { return recogniseEngine(s) }

func dedupSortStrings(in []string) []string {
	m := make(map[string]struct{})
	for _, s := range in {
		m[s] = struct{}{}
	}
	out := make([]string, 0, len(m))
	for s := range m {
		out = append(out, s)
	}
	sort.Strings(out)
	return out
}

// NormaliseBaseURL returns a secret-free base suitable for the engine client's /v1 paths.
func NormaliseBaseURL(raw string) string {
	u, err := url.Parse(raw)
	if err != nil || (u.Scheme != "http" && u.Scheme != "https") || u.Hostname() == "" || u.Opaque != "" {
		return ""
	}
	u.User = nil
	u.RawQuery = ""
	u.ForceQuery = false
	u.Fragment = ""
	u.RawFragment = ""
	u.Path = strings.TrimSuffix(strings.TrimRight(u.Path, "/"), "/v1")
	u.RawPath = ""
	u.Host = strings.ToLower(u.Host)
	return u.String()
}

// MergeEngines combines independent evidence without replacing explicit engine profiles.
// Adapted from homelab-monitor, MIT, Copyright (c) 2026 Arsen Apostolov.
// Pinned b6eda4e74377ee18e54ef4fbc1c126eb36fb9f41; see docs/THIRD_PARTY_NOTICES.md.
func MergeEngines(configured []Engine, processes, services, installs []string, containers, endpoints []Engine) []Engine {
	out := make([]Engine, 0, len(configured)+32)
	for _, e := range configured {
		e.Configured = true
		e.BaseURL = NormaliseBaseURL(e.BaseURL)
		e.Sources = []string{"configured"}
		e.Models = append([]string(nil), e.Models...)
		if e.Status == "" {
			e.Status = "unreachable"
		}
		out = append(out, e)
	}
	rank := map[string]int{"installed": 0, "stopped": 1, "unreachable": 2, "auth_required": 3, "ready": 4}
	merge := func(i int, e Engine) {
		target := &out[i]
		target.Sources = append(target.Sources, e.Sources...)
		if target.BaseURL == "" {
			target.BaseURL = e.BaseURL
		}
		target.Models = dedupSortStrings(append(target.Models, e.Models...))
		if rank[e.Status] > rank[target.Status] || target.Status == "" {
			target.Status = e.Status
		}
	}
	add := func(e Engine) {
		e.BaseURL = NormaliseBaseURL(e.BaseURL)
		if e.EngineName == "" {
			e.EngineName = inferEngine(e.Name)
		}
		if e.EngineName == "" {
			return
		}
		matches := []int{}
		if e.BaseURL != "" {
			for i, existing := range out {
				if existing.BaseURL == e.BaseURL {
					matches = append(matches, i)
				}
			}
		}
		if len(matches) == 0 {
			for i, existing := range out {
				if strings.EqualFold(existing.EngineName, e.EngineName) && (existing.BaseURL == "" || e.BaseURL == "") {
					matches = append(matches, i)
				}
			}
			if len(matches) != 1 && e.BaseURL != "" {
				matches = nil
			}
		}
		if len(matches) > 0 {
			for _, i := range matches {
				merge(i, e)
			}
			return
		}
		e.Configured = false
		e.Name = ""
		out = append(out, e)
	}
	for _, input := range []struct {
		names          []string
		source, status string
	}{{installs, "install", "installed"}, {services, "service", "installed"}, {processes, "process", "unreachable"}} {
		for i, name := range input.names {
			if i >= 256 {
				break
			}
			if label := inferEngine(name); label != "" {
				add(Engine{EngineName: label, Status: input.status, Sources: []string{input.source}})
			}
		}
	}
	for i, e := range containers {
		if i >= 256 {
			break
		}
		add(e)
	}
	for i, e := range endpoints {
		if i >= 256 {
			break
		}
		if NormaliseBaseURL(e.BaseURL) != "" {
			add(e)
		}
	}
	sort.SliceStable(out[len(configured):], func(i, j int) bool {
		a, b := out[len(configured)+i], out[len(configured)+j]
		if a.EngineName != b.EngineName {
			return a.EngineName < b.EngineName
		}
		return a.BaseURL < b.BaseURL
	})
	used := map[string]bool{}
	for _, e := range out {
		if e.Configured {
			used[e.Name] = true
		}
	}
	for i := range out {
		e := &out[i]
		e.Sources = dedupSortStrings(e.Sources)
		if !e.Configured {
			base := "discovered-" + strings.ToLower(strings.ReplaceAll(e.EngineName, " ", "-"))
			name := base
			for n := 2; used[name]; n++ {
				name = fmt.Sprintf("%s-%d", base, n)
			}
			e.Name = name
			used[name] = true
		}
	}
	return out
}
