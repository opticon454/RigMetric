// Package update replaces the agent's own executable with a build downloaded from its server, after checking the SHA-256.
package update

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"fmt"
	"io"
	"net/http"
	"net/url"
	"os"
	"runtime"
	"strings"
	"time"
)

// BaseURL turns the configured server address into the HTTP address downloads are served from.
func BaseURL(server string) (string, error) {
	u, err := url.Parse(server)
	if err != nil || u.Host == "" {
		return "", fmt.Errorf("server %q is not a valid URL", server)
	}
	switch u.Scheme {
	case "http", "ws":
		u.Scheme = "http"
	case "https", "wss":
		u.Scheme = "https"
	default:
		return "", fmt.Errorf("server must start with http, https, ws or wss, got %q", u.Scheme)
	}
	u.Path = strings.TrimRight(u.Path, "/")
	return u.String(), nil
}

// SHA256File returns the hex SHA-256 of a file.
func SHA256File(path string) (string, error) {
	f, err := os.Open(path)
	if err != nil {
		return "", err
	}
	defer f.Close()
	h := sha256.New()
	if _, err := io.Copy(h, f); err != nil {
		return "", err
	}
	return hex.EncodeToString(h.Sum(nil)), nil
}

// Apply downloads base+path with the host token, refuses it unless its SHA-256 is wantSHA, and puts it in place of exePath. The running process is
// not touched: on Unix the new file is renamed over the old one, which a running program keeps using until it exits; on Windows the old file is
// renamed aside first. Nothing is replaced when any check fails.
func Apply(ctx context.Context, client *http.Client, base, path, token, wantSHA, exePath string) error {
	if !strings.HasPrefix(path, "/downloads/") || strings.Contains(path, "..") {
		return fmt.Errorf("refusing to download from %q", path)
	}
	if len(wantSHA) != 64 {
		return fmt.Errorf("the server did not give a valid SHA-256")
	}
	if client == nil {
		client = &http.Client{Timeout: 10 * time.Minute}
	}
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, base+path, nil)
	if err != nil {
		return err
	}
	if token != "" {
		req.Header.Set("Authorization", "Bearer "+token)
	}
	resp, err := client.Do(req)
	if err != nil {
		return err
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		return fmt.Errorf("download failed: HTTP %d", resp.StatusCode)
	}
	next := exePath + ".new"
	mode := os.FileMode(0o755)
	if st, err := os.Stat(exePath); err == nil {
		mode = st.Mode().Perm() | 0o111
	}
	out, err := os.OpenFile(next, os.O_CREATE|os.O_WRONLY|os.O_TRUNC, mode)
	if err != nil {
		return err
	}
	h := sha256.New()
	_, copyErr := io.Copy(io.MultiWriter(out, h), resp.Body)
	closeErr := out.Close()
	if copyErr != nil || closeErr != nil {
		_ = os.Remove(next)
		return fmt.Errorf("download failed: %v %v", copyErr, closeErr)
	}
	if got := hex.EncodeToString(h.Sum(nil)); !strings.EqualFold(got, wantSHA) {
		_ = os.Remove(next)
		return fmt.Errorf("the download's SHA-256 %s is not the expected %s", got[:12], wantSHA[:12])
	}
	if runtime.GOOS == "windows" {
		old := exePath + ".old"
		_ = os.Remove(old)
		if err := os.Rename(exePath, old); err != nil {
			_ = os.Remove(next)
			return err
		}
		if err := os.Rename(next, exePath); err != nil {
			_ = os.Rename(old, exePath) // put the working one back
			return err
		}
		return nil
	}
	return os.Rename(next, exePath)
}
