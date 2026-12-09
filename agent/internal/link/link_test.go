package link

import (
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/coder/websocket"
	"github.com/coder/websocket/wsjson"

	"rigmetric/agent/internal/config"
)

type fakeServer struct {
	mu              sync.Mutex
	received        []Message
	srv             *httptest.Server
	dropFirstResult bool
}

func newFake(t *testing.T, dropFirstResult bool) *fakeServer {
	f := &fakeServer{dropFirstResult: dropFirstResult}
	f.srv = httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Header.Get("Authorization") != "Bearer tok" {
			http.Error(w, "no", 401)
			return
		}
		c, err := websocket.Accept(w, r, nil)
		if err != nil {
			return
		}
		defer c.CloseNow()
		var hello Message
		if wsjson.Read(r.Context(), c, &hello) != nil {
			return
		}
		f.mu.Lock()
		f.received = append(f.received, hello)
		f.mu.Unlock()
		_ = wsjson.Write(r.Context(), c, Message{"type": "welcome", "name": "t", "result_ack": true})
		_ = wsjson.Write(r.Context(), c, Message{"type": "engine.config", "engines": []Message{}})
		for {
			var m Message
			if wsjson.Read(r.Context(), c, &m) != nil {
				return
			}
			f.mu.Lock()
			f.received = append(f.received, m)
			id := m["delivery_id"]
			drop := id != nil && f.dropFirstResult
			if drop {
				f.dropFirstResult = false
			}
			f.mu.Unlock()
			switch {
			case drop:
				return
			case m["type"] == "results.ready":
				_ = wsjson.Write(r.Context(), c, Message{"type": "job.start", "job_id": "j1", "steps": []Message{{"test": "speed.short"}}})
			case id != nil:
				_ = wsjson.Write(r.Context(), c, Message{"type": "result.ack", "delivery_id": id})
			}
		}
	}))
	t.Cleanup(f.srv.Close)
	return f
}

func (f *fakeServer) types() []string {
	f.mu.Lock()
	defer f.mu.Unlock()
	var out []string
	for _, m := range f.received {
		out = append(out, m["type"].(string)+":"+asString(m["seq"]))
	}
	return out
}

func asString(v interface{}) string {
	if v == nil {
		return ""
	}
	b, _ := json.Marshal(v)
	return string(b)
}

func wait(t *testing.T, cond func() bool) {
	t.Helper()
	for i := 0; i < 100; i++ {
		if cond() {
			return
		}
		time.Sleep(50 * time.Millisecond)
	}
	t.Fatal("timed out")
}

func TestHelloJobStartAndCloudRunCreated(t *testing.T) {
	f := newFake(t, false)
	l := New("ws"+strings.TrimPrefix(f.srv.URL, "http"), "tok", filepath.Join(t.TempDir(), "spool.jsonl"))
	l.Hello = func() Message { return Message{"os": "linux"} }
	started := make(chan string, 1)
	l.OnJobStart = func(id string, steps []Message) { started <- id }
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	go l.Run(ctx)
	select {
	case id := <-started:
		if id != "j1" {
			t.Fatalf("job id %s", id)
		}
	case <-time.After(5 * time.Second):
		t.Fatal("no job.start")
	}
	wait(t, l.Connected)
	id, err := l.StartRun(ctx, "j1", Message{"kind": "speed", "settings": Message{"cloud": Message{}}})
	if err != nil || len(id) != 36 {
		t.Fatalf("StartRun: %v %v", id, err)
	}
}

func TestResultsAreSpooledWhileOfflineAndReplayedInOrder(t *testing.T) {
	f := newFake(t, false)
	spool := filepath.Join(t.TempDir(), "spool.jsonl")
	l := New("ws"+strings.TrimPrefix(f.srv.URL, "http"), "tok", spool)
	l.Hello = func() Message { return Message{} }
	if err := os.WriteFile(spool, []byte("{\"type\":\"run.samples\",\"seq\":1}\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	for i := 2; i <= 3; i++ { // continue an outbox written by an earlier agent
		l.Reliable(context.Background(), Message{"type": "run.samples", "seq": i})
	}
	if b, _ := os.ReadFile(spool); strings.Count(string(b), "\n") != 3 {
		t.Fatalf("want 3 spooled lines, got %q", b)
	}
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	go l.Run(ctx)
	wait(t, l.Connected)
	got := f.types()
	if got[0] != "hello:" || got[1] != "run.samples:1" || got[2] != "run.samples:2" || got[3] != "run.samples:3" {
		t.Fatalf("order wrong: %v", got)
	}
	if _, err := os.Stat(spool); !os.IsNotExist(err) {
		t.Error("spool should be removed once replayed")
	}
	l.Reliable(ctx, Message{"type": "run.samples", "seq": 4})
	wait(t, func() bool { return len(f.types()) == 6 })
}

func TestBadTokenKeepsRetryingWithoutConnecting(t *testing.T) {
	f := newFake(t, false)
	l := New("ws"+strings.TrimPrefix(f.srv.URL, "http"), "wrong", "")
	l.Hello = func() Message { return Message{} }
	ctx, cancel := context.WithTimeout(context.Background(), 1500*time.Millisecond)
	defer cancel()
	l.Run(ctx)
	if l.Connected() || len(f.types()) != 0 {
		t.Error("must not connect with a bad token")
	}
}

func TestDispatchPassesAnUpdateRequestToTheHandler(t *testing.T) {
	l := New("ws://x", "t", filepath.Join(t.TempDir(), "outbox.jsonl"))
	got := make(chan [3]string, 1)
	l.OnUpdate = func(file, path, sum string) { got <- [3]string{file, path, sum} }
	l.dispatch(Message{"type": "agent.update", "file": "rigmetric-agent-linux-amd64", "path": "/downloads/rigmetric-agent-linux-amd64", "sha256": "abc"})
	select {
	case v := <-got:
		if v != [3]string{"rigmetric-agent-linux-amd64", "/downloads/rigmetric-agent-linux-amd64", "abc"} {
			t.Errorf("handler got %v", v)
		}
	case <-time.After(2 * time.Second):
		t.Fatal("the handler was not called")
	}
	l.OnUpdate = nil
	l.dispatch(Message{"type": "agent.update"}) // no handler: must not panic
}

func TestEngineKeysReachTheHandlerAndAnEmptySetClearsThem(t *testing.T) {
	l := New("ws://unused", "token", filepath.Join(t.TempDir(), "outbox.jsonl"))
	var got []map[string]string
	l.OnEngineKeys = func(keys map[string]string) { got = append(got, keys) }
	l.dispatch(Message{"type": "engine.keys", "keys": map[string]interface{}{"strata": "k1", "empty": "", "bad": 5}})
	l.dispatch(Message{"type": "engine.keys", "keys": map[string]interface{}{}})
	l.dispatch(Message{"type": "engine.keys"}) // no keys field: the same as none
	if len(got) != 3 || len(got[0]) != 1 || got[0]["strata"] != "k1" || len(got[1]) != 0 || len(got[2]) != 0 {
		t.Fatalf("handler got %v", got)
	}
	l.OnEngineKeys = nil
	l.dispatch(Message{"type": "engine.keys", "keys": map[string]interface{}{"a": "b"}}) // no handler: must not panic
}

func TestARunStartedOfflineIsReplayedBeforeTheAgentIsReady(t *testing.T) {
	f := newFake(t, false)
	spool := filepath.Join(t.TempDir(), "spool.jsonl")
	l := New("ws"+strings.TrimPrefix(f.srv.URL, "http"), "tok", spool)
	l.Hello = func() Message { return Message{} }
	l.OnEngineConfig = func([]config.Engine) {
		l.Reliable(context.Background(), Message{"type": "inventory"})
	}
	id, err := l.StartRun(context.Background(), "j9", Message{"kind": "speed"}) // the server is unreachable
	if err != nil || len(id) != 36 || id[14] != '4' {
		t.Fatalf("offline StartRun: %q %v", id, err)
	}
	l.Reliable(context.Background(), Message{"type": "run.samples", "run_id": id, "seq": 0})
	l.Reliable(context.Background(), Message{"type": "job.finish", "job_id": "j9", "status": "done"})
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	go l.Run(ctx)
	wait(t, func() bool { return len(f.types()) == 6 })
	f.mu.Lock()
	defer f.mu.Unlock()
	var replay []Message
	for _, m := range f.received {
		if m["type"] != "inventory" {
			replay = append(replay, m)
		}
	}
	start := replay[1]
	if len(replay) != 5 || start["type"] != "run.start" || start["run_id"] != id || start["job_id"] != "j9" ||
		replay[2]["run_id"] != id || replay[3]["type"] != "job.finish" || f.received[5]["type"] != "results.ready" {
		t.Fatalf("unexpected replay and inventory order: %v", f.received)
	}
}

func TestOnlineResultStaysOnDiskUntilAcknowledgedAndRetriesWithTheSameID(t *testing.T) {
	f := newFake(t, true)
	spool := filepath.Join(t.TempDir(), "spool.jsonl")
	l := New("ws"+strings.TrimPrefix(f.srv.URL, "http"), "tok", spool)
	l.Hello = func() Message { return Message{} }
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	go l.Run(ctx)
	wait(t, l.Connected)
	l.Reliable(ctx, Message{"type": "run.finish", "run_id": "run-1"})
	wait(t, func() bool { return !l.Connected() })
	if _, err := os.Stat(spool); err != nil {
		t.Fatalf("spool must survive a lost acknowledgement: %v", err)
	}
	wait(t, func() bool { return len(f.types()) == 6 })
	wait(t, l.Connected)
	if _, err := os.Stat(spool); !os.IsNotExist(err) {
		t.Fatalf("spool must be removed after acknowledgement: %v", err)
	}
	f.mu.Lock()
	defer f.mu.Unlock()
	first, replay := f.received[2], f.received[4]
	if first["type"] != "run.finish" || replay["type"] != first["type"] || first["delivery_id"] == nil || replay["delivery_id"] != first["delivery_id"] {
		t.Fatalf("wanted the same durable delivery after reconnect, got %v and %v", first, replay)
	}
}
