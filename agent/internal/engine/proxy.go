package engine

import (
	"bufio"
	"context"
	"crypto/rand"
	"encoding/hex"
	"encoding/json"
	"io"
	"net"
	"net/http"
	"strings"
	"time"
)

// ChatProxy lets an unmodified OpenAI chat harness use the same authorisation, concurrency and usage accounting as built-in tests.
// Only a short-lived proxy credential reaches the tool; the provider key remains in the agent's memory.
func (c *Client) ChatProxy(ctx context.Context) (string, string, func(), error) {
	listener, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		return "", "", nil, err
	}
	keyBytes := make([]byte, 32)
	if _, err = rand.Read(keyBytes); err != nil {
		listener.Close()
		return "", "", nil, err
	}
	key := hex.EncodeToString(keyBytes)
	server := &http.Server{ReadHeaderTimeout: 5 * time.Second}
	server.Handler = http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Method != "POST" || r.URL.Path != "/v1/chat/completions" {
			http.NotFound(w, r)
			return
		}
		if r.Header.Get("Authorization") != "Bearer "+key {
			w.WriteHeader(401)
			return
		}
		var body map[string]interface{}
		raw, err := io.ReadAll(io.LimitReader(r.Body, 4<<20+1))
		if err != nil || len(raw) > 4<<20 || json.Unmarshal(raw, &body) != nil {
			http.Error(w, "invalid chat request", 400)
			return
		}
		body["model"] = c.Model
		if body["max_tokens"] == nil {
			body["max_tokens"] = 1024
		}
		if body["stream"] == true {
			body["stream_options"] = map[string]bool{"include_usage": true}
		}
		if err := c.acquire(ctx); err != nil {
			http.Error(w, "cloud job stopped", 409)
			return
		}
		defer c.release()
		resp, id, err := c.do(ctx, body)
		if err != nil {
			http.Error(w, err.Error(), 502)
			return
		}
		defer resp.Body.Close()
		usage := Usage{Status: resp.StatusCode}
		started := time.Now()
		defer func() {
			usage.LatencyMs = ms(time.Since(started))
			if c.After != nil {
				c.After(ctx, id, usage)
			}
		}()
		w.Header().Set("Content-Type", resp.Header.Get("Content-Type"))
		if body["stream"] == true {
			scan := bufio.NewScanner(resp.Body)
			scan.Buffer(make([]byte, 65536), 4<<20)
			var sawInput, sawOutput, complete bool
			for scan.Scan() {
				line := scan.Text()
				if strings.HasPrefix(line, "data:") {
					ch, done, err := c.decode([]byte(strings.TrimSpace(strings.TrimPrefix(line, "data:"))))
					if err != nil {
						return
					}
					complete = complete || done
					if ch.Usage != nil {
						usage.Input = ch.Usage.PromptTokens
						usage.Output = ch.Usage.CompletionTokens
						usage.Cached = ch.Usage.PromptDetails.Cached
						sawInput = usage.Input >= 0
						sawOutput = usage.Output >= 0
					}
				}
				if _, err := io.WriteString(w, line+"\n"); err != nil {
					return
				}
				w.(http.Flusher).Flush()
			}
			usage.Known = scan.Err() == nil && complete && sawInput && sawOutput
		} else {
			raw, err := io.ReadAll(io.LimitReader(resp.Body, 64<<20))
			var parsed struct {
				Usage *chatUsage `json:"usage"`
			}
			if err != nil || json.Unmarshal(raw, &parsed) != nil {
				http.Error(w, "invalid provider response", 502)
				return
			}
			if parsed.Usage != nil {
				u := parsed.Usage
				usage.Input, usage.Output, usage.Cached, usage.Known = u.PromptTokens, u.CompletionTokens, u.PromptDetails.Cached, true
			}
			w.Write(raw)
		}
		if !usage.Known {
			c.stop(errUnknownUsage)
		}
	})
	go server.Serve(listener)
	return "http://" + listener.Addr().String(), key, func() { server.Close() }, nil
}
