//go:build !linux && !darwin

package telemetry

// Only nvidia-smi is sampled on Windows for now. CPU power needs vendor drivers and is not collected.
func platformSources() []Source { return nil }
