package engine

import (
	"context"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"time"
)

func TestCloudProtocolsStreamUsageAndSystemMessages(t *testing.T) {
	for _, kind := range []string{"openai", "azure-openai", "anthropic", "openai-responses"} {
		t.Run(kind, func(t *testing.T) {
			var seen []Usage
			srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				var body map[string]interface{}
				json.NewDecoder(r.Body).Decode(&body)
				wantPath := "/v1/chat/completions"
				switch kind {
				case "anthropic":
					wantPath = "/v1/messages"
					if r.Header.Get("x-api-key") != "example-key" || r.Header.Get("anthropic-version") != "2023-06-01" || body["max_tokens"] == nil {
						t.Error("missing Anthropic request settings")
					}
				case "azure-openai":
					wantPath = "/openai/deployments/example/chat/completions"
					if r.Header.Get("api-key") != "example-key" || r.URL.Query().Get("api-version") != "2024-10-21" || r.Header.Get("Authorization") != "" {
						t.Error("missing Azure request settings")
					}
				case "openai-responses":
					wantPath = "/v1/responses"
					if body["input"] == nil || body["messages"] != nil || body["max_output_tokens"] == nil {
						t.Error("Responses body uses chat fields")
					}
				}
				if r.URL.Path != wantPath {
					t.Errorf("path %s, want %s", r.URL.Path, wantPath)
				}
				if r.Header.Get("X-Title") != "Example" {
					t.Error("missing metadata header")
				}
				w.Header().Set("Content-Type", "text/event-stream")
				switch kind {
				case "anthropic":
					fmt.Fprint(w, "event: message_start\ndata: {\"type\":\"message_start\",\"message\":{\"usage\":{\"input_tokens\":20,\"output_tokens\":0,\"cache_read_input_tokens\":5}}}\n\n")
				}
				w.(http.Flusher).Flush()
				time.Sleep(12 * time.Millisecond)
				for i := 0; i < 2; i++ {
					switch kind {
					case "anthropic":
						fmt.Fprint(w, "event: content_block_delta\ndata: {\"type\":\"content_block_delta\",\"delta\":{\"type\":\"text_delta\",\"text\":\"x\"}}\n\n")
					case "openai-responses":
						fmt.Fprint(w, "event: response.output_text.delta\ndata: {\"type\":\"response.output_text.delta\",\"delta\":\"x\"}\n\n")
					default:
						fmt.Fprint(w, "data: {\"choices\":[{\"delta\":{\"content\":\"x\"}}]}\n\n")
					}
					w.(http.Flusher).Flush()
					time.Sleep(12 * time.Millisecond)
				}
				switch kind {
				case "anthropic":
					fmt.Fprint(w, "event: message_delta\ndata: {\"type\":\"message_delta\",\"usage\":{\"output_tokens\":12}}\n\nevent: message_stop\ndata: {\"type\":\"message_stop\"}\n\n")
				case "openai-responses":
					fmt.Fprint(w, "data: {\"type\":\"response.completed\",\"response\":{\"usage\":{\"input_tokens\":25,\"output_tokens\":12,\"input_tokens_details\":{\"cached_tokens\":5},\"output_tokens_details\":{\"reasoning_tokens\":10}}}}\n\n")
				default:
					fmt.Fprint(w, "data: {\"choices\":[],\"usage\":{\"prompt_tokens\":25,\"completion_tokens\":12,\"prompt_tokens_details\":{\"cached_tokens\":5},\"completion_tokens_details\":{\"reasoning_tokens\":10}}}\n\ndata: [DONE]\n\n")
				}
			}))
			defer srv.Close()
			base := srv.URL + "/v1"
			if kind == "azure-openai" {
				base = srv.URL + "/openai/deployments/example?api-version=2024-10-21"
			}
			c := &Client{BaseURL: base, Kind: kind, APIKey: "example-key", Headers: map[string]string{"X-Title": "Example"}, After: func(_ context.Context, _ string, u Usage) { seen = append(seen, u) }}
			s := c.Measure(context.Background(), Request{Prompt: "hi", MaxTokens: 12}, 1, "measured")
			if !s.OK || s.OutputTokens == nil || *s.OutputTokens != 12 || s.PromptTokens == nil || *s.PromptTokens != 25 || s.TTFTms == nil || s.DecodeTPS == nil {
				t.Fatalf("bad sample %+v", s)
			}
			if len(seen) != 1 || !seen[0].Known || seen[0].Cached != 5 || seen[0].Input != 25 || seen[0].Output != 12 {
				t.Fatalf("bad usage %+v", seen)
			}
		})
	}
}

func TestOtherCompletionsAndTopLevelAnthropicSystem(t *testing.T) {
	for _, kind := range []string{"anthropic", "openai-responses"} {
		t.Run(kind, func(t *testing.T) {
			srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				var body map[string]interface{}
				json.NewDecoder(r.Body).Decode(&body)
				if kind == "anthropic" {
					if body["system"] != "system prompt" || len(body["messages"].([]interface{})) != 1 {
						t.Errorf("system in wrong place: %+v", body)
					}
					fmt.Fprint(w, `{"content":[{"type":"text","text":"answer"}],"stop_reason":"max_tokens","usage":{"input_tokens":7,"cache_read_input_tokens":3,"output_tokens":2}}`)
				} else {
					fmt.Fprint(w, `{"output":[{"content":[{"type":"output_text","text":"answer"}]}],"status":"completed","usage":{"input_tokens":10,"output_tokens":2,"input_tokens_details":{"cached_tokens":3}}}`)
				}
			}))
			defer srv.Close()
			var usage Usage
			c := &Client{Kind: kind, BaseURL: srv.URL, After: func(_ context.Context, _ string, u Usage) { usage = u }}
			out := c.Complete(context.Background(), map[string]interface{}{"model": "example", "messages": []map[string]string{{"role": "system", "content": "system prompt"}, {"role": "user", "content": "hi"}}, "max_tokens": 2})
			if out.Error != "" || out.Text != "answer" || out.PromptTokens != 10 || out.OutputTokens != 2 || !usage.Known || usage.Cached != 3 {
				t.Fatalf("completion %+v, usage %+v", out, usage)
			}
		})
	}
}

func TestRetriesHonourRetryAfterAndCredentialsStopTheClient(t *testing.T) {
	for _, kind := range []string{"openai", "azure-openai", "anthropic", "openai-responses"} {
		t.Run(kind, func(t *testing.T) {
			var calls atomic.Int32
			srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				switch calls.Add(1) {
				case 1:
					w.Header().Set("Retry-After", "1")
					w.WriteHeader(429)
				case 2:
					w.Header().Set("Retry-After", time.Now().Add(time.Second).UTC().Format(http.TimeFormat))
					w.WriteHeader(503)
				default:
					w.WriteHeader(401)
					fmt.Fprint(w, "must never expose example-key")
				}
			}))
			defer srv.Close()
			base := srv.URL
			if kind == "azure-openai" {
				base += "/openai/deployments/example?api-version=2024-10-21"
			}
			c := &Client{Kind: kind, BaseURL: base, Concurrency: 1}
			start := time.Now()
			s := c.Measure(context.Background(), Request{Prompt: "hi", MaxTokens: 1}, 0, "measured")
			if s.OK || !strings.Contains(s.Error, "401") || strings.Contains(s.Error, "example-key") || c.Err() == nil || time.Since(start) < 3*time.Second {
				t.Fatalf("retries/authentication %+v, calls %d", s, calls.Load())
			}
			c.Measure(context.Background(), Request{Prompt: "hi", MaxTokens: 1}, 1, "measured")
			if calls.Load() != 3 {
				t.Fatalf("fatal client made %d calls", calls.Load())
			}
		})
	}
}

func TestCloudConcurrencyAndRedirectProtection(t *testing.T) {
	var active, peak atomic.Int32
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		now := active.Add(1)
		defer active.Add(-1)
		for {
			p := peak.Load()
			if now <= p || peak.CompareAndSwap(p, now) {
				break
			}
		}
		time.Sleep(10 * time.Millisecond)
		fmt.Fprint(w, `{"choices":[{"message":{"content":"ok"}}],"usage":{"prompt_tokens":1,"completion_tokens":1}}`)
	}))
	defer srv.Close()
	c := &Client{BaseURL: srv.URL, Kind: "openai", Concurrency: 1}
	var wg sync.WaitGroup
	for i := 0; i < 5; i++ {
		wg.Add(1)
		go func() { defer wg.Done(); c.Complete(context.Background(), map[string]interface{}{}) }()
	}
	wg.Wait()
	if peak.Load() != 1 {
		t.Fatalf("peak concurrency %d", peak.Load())
	}
	var leaked atomic.Bool
	target := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) { leaked.Store(true) }))
	defer target.Close()
	redirect := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) { http.Redirect(w, r, target.URL, 307) }))
	defer redirect.Close()
	out := (&Client{BaseURL: redirect.URL, APIKey: "example-key"}).Complete(context.Background(), map[string]interface{}{})
	if out.Error == "" || leaked.Load() {
		t.Fatal("followed a credential-bearing redirect")
	}
}

func TestTruncatedCloudUsageIsNeverTreatedAsKnown(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		fmt.Fprint(w, "data: {\"choices\":[{\"delta\":{\"content\":\"x\"}}]}\n\n")
	}))
	defer srv.Close()
	var usage Usage
	c := &Client{BaseURL: srv.URL, Kind: "openai", After: func(_ context.Context, _ string, u Usage) { usage = u }}
	s := c.Measure(context.Background(), Request{Prompt: "hi", MaxTokens: 1}, 0, "measured")
	if s.OK || usage.Known || c.Err() == nil {
		t.Fatalf("truncated usage accepted %+v %+v", s, usage)
	}
}

func TestChatProxyMetersAzureAndKeepsTheProviderKeyOutOfTheHarness(t *testing.T) {
	var calls int
	upstream := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		calls++
		if r.Header.Get("api-key") != "provider-key-in-memory" || r.Header.Get("Authorization") != "" || r.URL.Query().Get("api-version") == "" {
			t.Error("Azure credentials or URL are wrong")
		}
		fmt.Fprint(w, `{"choices":[{"message":{"content":"ok"}}],"usage":{"prompt_tokens":10,"completion_tokens":2}}`)
	}))
	defer upstream.Close()
	var before, after int
	c := &Client{Kind: "azure-openai", BaseURL: upstream.URL + "/openai/deployments/example?api-version=2024-10-21", APIKey: "provider-key-in-memory", Concurrency: 1,
		Before: func(context.Context, map[string]interface{}) (string, error) { before++; return "request", nil },
		After: func(_ context.Context, _ string, u Usage) {
			after++
			if !u.Known || u.Input != 10 || u.Output != 2 {
				t.Errorf("unmetered usage %+v", u)
			}
		}}
	endpoint, key, closeProxy, err := c.ChatProxy(context.Background())
	if err != nil {
		t.Fatal(err)
	}
	defer closeProxy()
	harness := &Client{BaseURL: endpoint, APIKey: key, Model: "example"}
	result := harness.Complete(context.Background(), map[string]interface{}{"model": "example", "messages": []map[string]string{{"role": "user", "content": "hi"}}, "max_tokens": 2})
	if result.Error != "" || result.Text != "ok" || before != 1 || after != 1 || calls != 1 || key == c.APIKey {
		t.Fatalf("proxy failed: %+v, calls %d/%d/%d", result, before, after, calls)
	}
}

func TestSSEEventsCanContainMultipleDataLines(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		fmt.Fprint(w, ": keep-alive\nevent: message\ndata: {\"choices\":\ndata: [{\"delta\":{\"content\":\"ok\"}}]}\n\ndata: {\"usage\":{\"prompt_tokens\":1,\ndata: \"completion_tokens\":1}}\n\ndata: [DONE]\n\n")
	}))
	defer srv.Close()
	s := (&Client{BaseURL: srv.URL, Kind: "openai"}).Measure(context.Background(), Request{Prompt: "hi", MaxTokens: 1}, 0, "measured")
	if !s.OK || s.PromptTokens == nil || *s.PromptTokens != 1 {
		t.Fatalf("SSE framing failed: %+v", s)
	}
}

func TestCloudTimingExcludesTheServerAuthorisationRoundTrip(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		fmt.Fprint(w, "data: {\"choices\":[{\"delta\":{\"content\":\"ok\"}}]}\n\ndata: {\"usage\":{\"prompt_tokens\":1,\"completion_tokens\":1}}\n\ndata: [DONE]\n\n")
	}))
	defer srv.Close()
	c := &Client{Kind: "openai", BaseURL: srv.URL, Before: func(context.Context, map[string]interface{}) (string, error) {
		time.Sleep(100 * time.Millisecond)
		return "example", nil
	}}
	started := time.Now()
	s := c.Measure(context.Background(), Request{Prompt: "hi", MaxTokens: 1}, 0, "measured")
	if !s.OK || s.TTFTms == nil || ms(time.Since(started))-*s.TTFTms < 90 {
		t.Fatalf("authorisation inflated TTFT: %+v", s)
	}
}

func TestMalformedCloudStreamsStopFurtherPaidCalls(t *testing.T) {
	calls := 0
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) { calls++; fmt.Fprint(w, "data: {invalid}\n\n") }))
	defer srv.Close()
	c := &Client{Kind: "openai", BaseURL: srv.URL}
	for i := 0; i < 2; i++ {
		if c.Measure(context.Background(), Request{Prompt: "hi", MaxTokens: 1}, i, "measured").OK {
			t.Fatal("malformed stream accepted")
		}
	}
	if calls != 1 || c.Err() == nil {
		t.Fatalf("made %d calls after a malformed stream", calls)
	}
}
