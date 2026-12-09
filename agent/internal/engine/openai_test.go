package engine

import (
	"context"
	"fmt"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"
)

// fake streams n tokens with a first-token delay and a gap between tokens, then usage (and optionally llama.cpp style timings).
func fake(n int, firstDelay, gap time.Duration, withTimings bool) *httptest.Server {
	return httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Header.Get("Authorization") != "Bearer k" {
			http.Error(w, "no", 401)
			return
		}
		w.Header().Set("Content-Type", "text/event-stream")
		f := w.(http.Flusher)
		time.Sleep(firstDelay)
		for i := 0; i < n; i++ {
			if i > 0 {
				time.Sleep(gap)
			}
			field := "content"
			if i == 0 {
				field = "reasoning_content" // a thinking model streams reasoning before the answer
			}
			fmt.Fprintf(w, "data: {\"choices\":[{\"delta\":{\"%s\":\"t\"}}]}\n\n", field)
			f.Flush()
		}
		extra := ""
		if withTimings {
			extra = `,"timings":{"prompt_n":300,"prompt_ms":50,"predicted_n":4,"predicted_ms":40,"prompt_per_second":6000,"predicted_per_second":100,"cache_n":7}`
		}
		fmt.Fprintf(w, "data: {\"choices\":[],\"usage\":{\"prompt_tokens\":300,\"completion_tokens\":%d}%s}\n\ndata: [DONE]\n\n", n, extra)
		f.Flush()
	}))
}

func TestMeasureTimesTheStream(t *testing.T) {
	srv := fake(5, 60*time.Millisecond, 20*time.Millisecond, false)
	defer srv.Close()
	c := &Client{BaseURL: srv.URL, APIKey: "k", Model: "m"}
	s := c.Measure(context.Background(), Request{Prompt: "hi", MaxTokens: 5}, 3, "measured")
	if !s.OK || s.Seq != 3 || s.Phase != "measured" {
		t.Fatalf("sample not ok: %+v", s)
	}
	if *s.TTFTms < 55 || *s.TTFTms > 200 {
		t.Errorf("ttft %.1f ms, want about 60", *s.TTFTms)
	}
	if *s.TTSTms-*s.TTFTms < 15 {
		t.Errorf("ttst %.1f should be about one gap after ttft %.1f", *s.TTSTms, *s.TTFTms)
	}
	if *s.PromptTokens != 300 || *s.OutputTokens != 5 {
		t.Errorf("tokens %d/%d, want 300/5 from usage", *s.PromptTokens, *s.OutputTokens)
	}
	if *s.ITLms < 15 || *s.ITLms > 60 {
		t.Errorf("itl %.1f ms, want about 20", *s.ITLms)
	}
	if *s.LatencyMs < *s.TTFTms+60 {
		t.Errorf("latency %.1f too small for ttft %.1f plus 4 gaps", *s.LatencyMs, *s.TTFTms)
	}
	if s.Extra["rates_source"] != "stream" {
		t.Errorf("rates source %v", s.Extra["rates_source"])
	}
	// the first token was reasoning, so the first output (answer) token comes one gap later
	if s.Extra["ttfot_ms"].(float64) <= *s.TTFTms {
		t.Errorf("ttfot %v should be after ttft %v for a reasoning-first stream", s.Extra["ttfot_ms"], *s.TTFTms)
	}
}

// Every engine is timed the same way, from the stream; a server's own timings are kept beside the rates, never instead of them.
func TestServerTimingsAreKeptButTheStreamIsTheRate(t *testing.T) {
	srv := fake(4, 10*time.Millisecond, 5*time.Millisecond, true)
	defer srv.Close()
	s := (&Client{BaseURL: srv.URL, APIKey: "k"}).Measure(context.Background(), Request{Prompt: "x", MaxTokens: 4}, 0, "measured")
	if !s.OK || *s.DecodeTPS == 100 || *s.DecodeTPS < 50 || s.Extra["rates_source"] != "stream" || s.Extra["server_decode_tps"] != float64(100) || s.Extra["cached_tokens"].(int) != 7 {
		t.Fatalf("rates must come from the stream: %+v (decode %v)", s, *s.DecodeTPS)
	}
}

func TestFailuresAreRecordedNotLost(t *testing.T) {
	srv := fake(1, 0, 0, false)
	defer srv.Close()
	if s := (&Client{BaseURL: srv.URL, APIKey: "wrong"}).Measure(context.Background(), Request{Prompt: "x", MaxTokens: 1}, 0, "measured"); s.OK || !strings.Contains(s.Error, "401") {
		t.Errorf("401 not recorded: %+v", s)
	}
	srv.Close()
	if s := (&Client{BaseURL: srv.URL, APIKey: "k"}).Measure(context.Background(), Request{Prompt: "x", MaxTokens: 1}, 0, "measured"); s.OK || s.Error == "" {
		t.Errorf("connection failure not recorded: %+v", s)
	}
	ctx, cancel := context.WithCancel(context.Background())
	slow := fake(50, 0, 50*time.Millisecond, false)
	defer slow.Close()
	go func() { time.Sleep(100 * time.Millisecond); cancel() }()
	if s := (&Client{BaseURL: slow.URL, APIKey: "k"}).Measure(ctx, Request{Prompt: "x", MaxTokens: 50}, 0, "measured"); s.OK || s.Error != "cancelled" {
		t.Errorf("cancel not recorded: %+v", s)
	}
}
