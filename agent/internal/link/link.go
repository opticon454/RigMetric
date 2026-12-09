// Package link is the agent's outbound WebSocket to the server: hello, reconnect with back-off, and a disk spool for results.
//
// Results are written to disk before upload and kept until the server confirms the commit.
// Telemetry is live-only and is dropped while offline.
package link

import (
	"bufio"
	"context"
	"crypto/rand"
	"crypto/sha256"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"log"
	"net/http"
	"os"
	"path/filepath"
	"runtime"
	"sync"
	"time"

	"github.com/coder/websocket"
	"github.com/coder/websocket/wsjson"

	"rigmetric/agent/internal/config"
	"rigmetric/agent/internal/telemetry"
)

// Message is any JSON object exchanged with the server.
type Message = map[string]interface{}

// Link owns the connection.
type Link struct {
	URL, Token     string
	Hello          func() Message
	ActiveJob      func() string
	OnJobStart     func(jobID string, steps []Message)
	OnCancel       func(jobID string)
	OnCancelReason func(jobID, reason string)
	OnUninstall    func()
	OnEngineConfig func(engines []config.Engine)
	OnDiscovery    func(probeListeners bool)    // the server's effective setting for guessing at listening ports
	OnEngineKeys   func(keys map[string]string) // the server's engine API keys for this host (the full set)
	OnUpdate       func(file, path, sha256 string)
	SpoolPath      string

	mu        sync.Mutex // guards conn, connected, spool file and pending
	conn      *websocket.Conn
	connected bool
	pending   map[string]chan error
	wake      chan struct{}
	grants    map[string]chan Message
}

// New creates a link; call Run to connect.
func New(url, token, spoolPath string) *Link {
	return &Link{URL: url, Token: token, SpoolPath: spoolPath, pending: map[string]chan error{}, wake: make(chan struct{}, 1), grants: map[string]chan Message{}}
}

// Connected reports whether a hello has been accepted and the spool replayed.
func (l *Link) Connected() bool {
	l.mu.Lock()
	defer l.mu.Unlock()
	return l.connected
}

func (l *Link) writeLocked(ctx context.Context, m Message) error {
	if l.conn == nil || (!l.connected && m["type"] != "inventory") {
		return errors.New("not connected")
	}
	ctx, cancel := context.WithTimeout(ctx, 15*time.Second)
	defer cancel()
	return wsjson.Write(ctx, l.conn, m)
}

// Reliable queues results even when online: a socket write does not confirm the server stored them.
func (l *Link) Reliable(ctx context.Context, m Message) {
	l.mu.Lock()
	defer l.mu.Unlock()
	if m["type"] == "heartbeat" || m["type"] == "inventory" {
		_ = l.writeLocked(ctx, m)
	} else if err := l.spoolLocked(m, rand.Text()); err != nil {
		log.Printf("could not save result to the spool: %v", err)
	}
}

// Telemetry sends readings live and drops them when offline.
func (l *Link) Telemetry(ctx context.Context, runID string, pts []telemetry.Point) {
	if len(pts) == 0 {
		return
	}
	m := Message{"type": "telemetry", "samples": pts}
	if runID != "" {
		m["run_id"] = runID
	}
	l.mu.Lock()
	defer l.mu.Unlock()
	_ = l.writeLocked(ctx, m)
}

// StartRun assigns an ID locally so an offline step can run before the server creates its row.
func (l *Link) StartRun(ctx context.Context, jobID string, run Message) (string, error) {
	var b [16]byte
	rand.Read(b[:])
	b[6], b[8] = b[6]&0x0f|0x40, b[8]&0x3f|0x80
	runID := fmt.Sprintf("%x-%x-%x-%x-%x", b[0:4], b[4:6], b[6:8], b[8:10], b[10:])
	m := Message{"type": "run.start", "job_id": jobID, "run": run, "run_id": runID}
	deliveryID := rand.Text()
	l.mu.Lock()
	err := l.spoolLocked(m, deliveryID)
	settings, _ := run["settings"].(Message)
	// Cloud authorisation checks that the run already exists before granting a paid request.
	wait := err == nil && l.connected && settings["cloud"] != nil
	ch := make(chan error, 1)
	if wait {
		l.pending[deliveryID] = ch
	}
	l.mu.Unlock()
	if err != nil {
		return "", err
	}
	if !wait {
		return runID, nil
	}
	defer func() { l.mu.Lock(); delete(l.pending, deliveryID); l.mu.Unlock() }()
	ctx, cancel := context.WithTimeout(ctx, 30*time.Second)
	defer cancel()
	select {
	case err := <-ch:
		return runID, err
	case <-ctx.Done():
		return "", ctx.Err()
	}
}

func (l *Link) spoolLocked(m Message, deliveryID string) error {
	if l.SpoolPath == "" {
		return errors.New("no spool path configured")
	}
	record := make(Message, len(m)+1)
	for key, value := range m {
		record[key] = value
	}
	record["delivery_id"] = deliveryID
	record["ts"] = float64(time.Now().UnixMilli()) / 1000
	b, err := json.Marshal(record)
	if err != nil {
		return err
	}
	dir := filepath.Dir(l.SpoolPath)
	if err := os.MkdirAll(dir, 0o700); err != nil {
		return err
	}
	f, err := os.OpenFile(l.SpoolPath, os.O_APPEND|os.O_CREATE|os.O_RDWR, 0o600)
	if err != nil {
		return err
	}
	defer f.Close()
	info, err := f.Stat()
	if err != nil {
		return err
	}
	if size := info.Size(); size > 0 {
		var tail [1]byte
		if _, err := f.ReadAt(tail[:], size-1); err != nil {
			return err
		}
		if tail[0] != '\n' {
			b = append([]byte{'\n'}, b...) // keep a torn record from swallowing the next one
		}
	}
	if _, err = f.Write(append(b, '\n')); err != nil {
		return err
	}
	if err := f.Sync(); err != nil {
		return err
	}
	if info.Size() == 0 && runtime.GOOS != "windows" {
		d, err := os.Open(dir)
		if err != nil {
			return err
		}
		defer d.Close()
		if err := d.Sync(); err != nil {
			return err
		}
	}
	select {
	case l.wake <- struct{}{}:
	default:
	}
	return nil
}

// Flush a snapshot at a time so the job can append during upload. Keep the whole file
// until all its records have been acknowledged, leaving it intact if the link drops.
func (l *Link) flush(ctx context.Context, conn *websocket.Conn, acks <-chan Message) error {
	var offset int64
	for {
		l.mu.Lock()
		f, err := os.Open(l.SpoolPath)
		if errors.Is(err, os.ErrNotExist) {
			l.mu.Unlock()
			return nil
		}
		if err != nil {
			l.mu.Unlock()
			return err
		}
		info, err := f.Stat()
		if err != nil || info.Size() == offset {
			f.Close()
			if err == nil {
				err = os.Remove(l.SpoolPath)
			}
			l.mu.Unlock()
			return err
		}
		l.mu.Unlock()

		sc := bufio.NewScanner(io.NewSectionReader(f, offset, info.Size()-offset))
		sc.Buffer(make([]byte, 64<<10), 64<<20)
		for sc.Scan() {
			if err := l.sendResult(ctx, conn, acks, sc.Bytes()); err != nil {
				f.Close()
				return err
			}
		}
		f.Close()
		if err := sc.Err(); err != nil {
			return err
		}
		offset = info.Size()
	}
}

func (l *Link) sendResult(ctx context.Context, conn *websocket.Conn, acks <-chan Message, line []byte) error {
	var m map[string]json.RawMessage
	if json.Unmarshal(line, &m) != nil || m == nil {
		log.Printf("skipping a damaged spool record")
		return nil
	}
	var id string
	_ = json.Unmarshal(m["delivery_id"], &id)
	if id == "" {
		id = fmt.Sprintf("%x", sha256.Sum256(line)) // already-spooled records need a stable ID too
		m["delivery_id"], _ = json.Marshal(id)
	}
	ctx, cancel := context.WithTimeout(ctx, 15*time.Second)
	defer cancel()
	if err := wsjson.Write(ctx, conn, m); err != nil {
		return err
	}
	select {
	case ack := <-acks:
		if ack["delivery_id"] != id {
			return errors.New("unexpected result acknowledgement")
		}
		var result error
		if reason, _ := ack["error"].(string); reason != "" {
			result = errors.New(reason)
			log.Printf("server rejected spooled %s: %v", m["type"], result)
		}
		l.mu.Lock()
		if ch := l.pending[id]; ch != nil {
			delete(l.pending, id)
			ch <- result
		}
		l.mu.Unlock()
		return nil
	case <-ctx.Done():
		return ctx.Err()
	}
}

// Run connects, serves messages and reconnects with back-off until ctx ends.
func (l *Link) Run(ctx context.Context) {
	backoff := time.Second
	for ctx.Err() == nil {
		started := time.Now()
		err := l.session(ctx)
		if ctx.Err() != nil {
			return
		}
		log.Printf("connection to the server ended: %v", err)
		if time.Since(started) > time.Minute {
			backoff = time.Second
		}
		select {
		case <-time.After(backoff):
		case <-ctx.Done():
			return
		}
		if backoff < 30*time.Second {
			backoff *= 2
		}
	}
}

func (l *Link) session(ctx context.Context) error {
	conn, _, err := websocket.Dial(ctx, l.URL, &websocket.DialOptions{HTTPHeader: http.Header{"Authorization": []string{"Bearer " + l.Token}}})
	if err != nil {
		return err
	}
	conn.SetReadLimit(16 << 20)
	defer conn.CloseNow()
	hello := l.Hello()
	hello["type"], hello["result_ack"] = "hello", true
	if l.ActiveJob != nil {
		hello["active_job_id"] = l.ActiveJob()
	}
	handshake, stopHandshake := context.WithTimeout(ctx, 30*time.Second)
	defer stopHandshake()
	if err := wsjson.Write(handshake, conn, hello); err != nil {
		return err
	}
	var welcome Message
	if err := wsjson.Read(handshake, conn, &welcome); err != nil {
		return err
	}
	if welcome["type"] != "welcome" {
		return fmt.Errorf("unexpected reply to hello: %v", welcome)
	}
	if welcome["result_ack"] != true {
		return errors.New("the server needs an update to acknowledge results")
	}
	l.mu.Lock()
	l.conn = conn // configuration replies can refresh inventory while results replay
	l.mu.Unlock()

	ctx, cancel := context.WithCancelCause(ctx)
	acks := make(chan Message, 1)
	flushed := make(chan struct{})
	go func() {
		defer close(flushed)
		cancel(l.upload(ctx, conn, acks))
	}()
	defer func() {
		cancel(nil)
		<-flushed
		l.mu.Lock()
		l.connected, l.conn = false, nil
		l.mu.Unlock()
	}()
	log.Printf("connected to the server as %v", welcome["name"])
	for {
		var m Message
		if err := wsjson.Read(ctx, conn, &m); err != nil {
			if cause := context.Cause(ctx); cause != nil {
				return cause
			}
			return err
		}
		if m["type"] == "result.ack" {
			select {
			case acks <- m:
			case <-ctx.Done():
				return context.Cause(ctx)
			}
		} else {
			l.dispatch(m)
		}
	}
}

func (l *Link) upload(ctx context.Context, conn *websocket.Conn, acks <-chan Message) error {
	for {
		if err := l.flush(ctx, conn, acks); err != nil {
			return fmt.Errorf("replaying spooled results: %w", err)
		}
		l.mu.Lock()
		select {
		case <-l.wake:
			l.mu.Unlock()
			continue // a completion queued during replay must precede ready
		default:
		}
		ready := Message{"type": "results.ready"}
		if l.ActiveJob != nil {
			ready["active_job_id"] = l.ActiveJob()
		}
		l.connected = true
		err := l.writeLocked(ctx, ready)
		l.mu.Unlock()
		if err != nil {
			return err
		}
		break
	}
	for {
		select {
		case <-l.wake:
			if err := l.flush(ctx, conn, acks); err != nil {
				return fmt.Errorf("uploading spooled results: %w", err)
			}
		case <-ctx.Done():
			return context.Cause(ctx)
		}
	}
}

func (l *Link) dispatch(m Message) {
	switch m["type"] {
	case "cloud.grant":
		id, _ := m["request_id"].(string)
		l.mu.Lock()
		ch := l.grants[id]
		l.mu.Unlock()
		if ch != nil {
			select {
			case ch <- m:
			default:
			}
		}
	case "job.start":
		id, _ := m["job_id"].(string)
		var steps []Message
		if raw, ok := m["steps"].([]interface{}); ok {
			for _, s := range raw {
				if sm, ok := s.(map[string]interface{}); ok {
					steps = append(steps, sm)
				}
			}
		}
		if l.OnJobStart != nil {
			go l.OnJobStart(id, steps)
		}
	case "engine.config":
		if l.OnEngineConfig != nil {
			raw, _ := json.Marshal(m["engines"])
			var engines []config.Engine
			if json.Unmarshal(raw, &engines) == nil {
				l.OnEngineConfig(engines)
			}
		}
	case "discovery.settings":
		if on, ok := m["probe_listeners"].(bool); ok && l.OnDiscovery != nil {
			l.OnDiscovery(on)
		}
	case "engine.keys":
		if l.OnEngineKeys != nil {
			keys := map[string]string{}
			if raw, ok := m["keys"].(map[string]interface{}); ok {
				for name, v := range raw {
					if key, ok := v.(string); ok && key != "" {
						keys[name] = key
					}
				}
			}
			l.OnEngineKeys(keys)
		}
	case "job.cancel":
		id, _ := m["job_id"].(string)
		if reason, ok := m["reason"].(string); ok && l.OnCancelReason != nil {
			l.OnCancelReason(id, reason)
		} else if l.OnCancel != nil {
			l.OnCancel(id)
		}
	case "error":
		log.Printf("server reported an error for %v: %v", m["for"], m["message"])
	case "agent.update":
		if l.OnUpdate != nil {
			file, _ := m["file"].(string)
			path, _ := m["path"].(string)
			sum, _ := m["sha256"].(string)
			go l.OnUpdate(file, path, sum)
		}
	case "uninstall":
		if l.OnUninstall != nil {
			go l.OnUninstall()
		}
	}
}

// Authorise asks for permission live. Authorisation is never spooled or replayed as a paid call.
func (l *Link) Authorise(ctx context.Context, request Message) error {
	id, _ := request["request_id"].(string)
	ch := make(chan Message, 1)
	l.mu.Lock()
	l.grants[id] = ch
	l.mu.Unlock()
	defer func() { l.mu.Lock(); delete(l.grants, id); l.mu.Unlock() }()
	for {
		l.mu.Lock()
		err := l.writeLocked(ctx, request)
		l.mu.Unlock()
		if err != nil {
			return errors.New("cloud request needs an online server authorisation")
		}
		select {
		case grant := <-ch:
			if grant["allowed"] == true {
				return nil
			}
			if grant["retry"] != true {
				return fmt.Errorf("%v", grant["reason"])
			}
			select {
			case <-time.After(100 * time.Millisecond):
			case <-ctx.Done():
				return context.Cause(ctx)
			}
		case <-ctx.Done():
			return context.Cause(ctx)
		case <-time.After(30 * time.Second):
			return errors.New("the server did not authorise the cloud request")
		}
	}
}
