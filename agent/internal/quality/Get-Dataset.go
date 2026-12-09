package quality

import (
	"context"
	"crypto/sha256"
	"errors"
	"fmt"
	"io"
	"net/http"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"time"
)

var ErrDatasetAccess = errors.New("GPQA Diamond requires HF_TOKEN from a Hugging Face account with access to Idavidrein/gpqa")

const huggingFace = "https://huggingface.co/datasets/"

type Datasets struct {
	CacheDir string
	Token    string
	HTTP     *http.Client
}

func (d Datasets) Download(ctx context.Context, url string, gated bool) (string, error) {
	if gated && d.Token == "" {
		return "", ErrDatasetAccess
	}
	cache := filepath.Join(d.CacheDir, fmt.Sprintf("%x", sha256.Sum256([]byte(url))))
	if _, err := os.Stat(cache); err == nil {
		return cache, nil
	} else if !errors.Is(err, os.ErrNotExist) {
		return "", err
	}
	if err := os.MkdirAll(d.CacheDir, 0o700); err != nil {
		return "", err
	}
	client := d.HTTP
	if client == nil {
		client = &http.Client{Timeout: time.Minute}
	}
	ctx, cancel := context.WithTimeout(ctx, 6*time.Minute)
	defer cancel()
	backoff := time.Second
	for {
		req, err := http.NewRequestWithContext(ctx, http.MethodGet, url, nil)
		if err != nil {
			return "", err
		}
		if d.Token != "" && strings.HasPrefix(url, huggingFace) {
			req.Header.Set("Authorization", "Bearer "+d.Token)
		}
		resp, err := client.Do(req)
		delay := backoff
		if err == nil {
			switch {
			case resp.StatusCode == http.StatusOK:
				defer resp.Body.Close()
				return cache, saveDataset(cache, resp.Body)
			case gated && (resp.StatusCode == 401 || resp.StatusCode == 403):
				resp.Body.Close()
				return "", ErrDatasetAccess
			case resp.StatusCode == 429 || resp.StatusCode >= 500:
				err = fmt.Errorf("dataset download returned HTTP %d", resp.StatusCode)
				delay = max(delay, retryAfter(resp.Header.Get("Retry-After")))
			default:
				resp.Body.Close()
				return "", fmt.Errorf("dataset download returned HTTP %d", resp.StatusCode)
			}
			resp.Body.Close()
		} else {
			// Transport errors can include a signed redirect URL.
			err = errors.New("dataset download failed to connect")
		}
		select {
		case <-ctx.Done():
			return "", fmt.Errorf("%v: %w", err, ctx.Err())
		case <-time.After(delay):
		}
		backoff = min(backoff*2, 30*time.Second)
	}
}

func retryAfter(header string) time.Duration {
	if seconds, err := strconv.ParseInt(header, 10, 32); err == nil {
		return time.Duration(seconds) * time.Second
	}
	if date, err := http.ParseTime(header); err == nil {
		return time.Until(date)
	}
	return 0
}

func saveDataset(path string, body io.Reader) error {
	f, err := os.CreateTemp(filepath.Dir(path), ".download-*")
	if err != nil {
		return err
	}
	defer os.Remove(f.Name())
	const limit = 32 << 20
	n, err := io.Copy(f, io.LimitReader(body, limit+1))
	closeErr := f.Close()
	if err != nil || closeErr != nil {
		return errors.New("could not cache the dataset file")
	}
	if n > limit {
		return errors.New("dataset file exceeded the download limit")
	}
	return os.Rename(f.Name(), path)
}
