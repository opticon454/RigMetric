package update

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"runtime"
	"strings"
	"testing"
)

func serve(t *testing.T, body string, status int, wantAuth string) (*httptest.Server, string) {
	t.Helper()
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if wantAuth != "" && r.Header.Get("Authorization") != wantAuth {
			http.Error(w, "no", http.StatusUnauthorized)
			return
		}
		w.WriteHeader(status)
		_, _ = w.Write([]byte(body))
	}))
	t.Cleanup(srv.Close)
	sum := sha256.Sum256([]byte(body))
	return srv, hex.EncodeToString(sum[:])
}

func exe(t *testing.T, content string) string {
	p := filepath.Join(t.TempDir(), "agent")
	if err := os.WriteFile(p, []byte(content), 0o755); err != nil {
		t.Fatal(err)
	}
	return p
}

func TestApplyReplacesTheExecutableAfterChecksAndSendsTheHostToken(t *testing.T) {
	srv, sum := serve(t, "NEW BUILD", 200, "Bearer tok")
	p := exe(t, "OLD BUILD")
	if err := Apply(context.Background(), nil, srv.URL, "/downloads/rigmetric-agent-linux-amd64", "tok", sum, p); err != nil {
		t.Fatal(err)
	}
	if b, _ := os.ReadFile(p); string(b) != "NEW BUILD" {
		t.Errorf("executable not replaced: %q", b)
	}
	if st, _ := os.Stat(p); runtime.GOOS != "windows" && st.Mode().Perm()&0o111 == 0 {
		t.Errorf("the new file must stay executable: %v", st.Mode())
	}
	if _, err := os.Stat(p + ".new"); err == nil {
		t.Error("the temporary file must not be left behind")
	}
}

func TestApplyChangesNothingWhenAnyCheckFails(t *testing.T) {
	srv, sum := serve(t, "NEW BUILD", 200, "")
	bad, _ := serve(t, "x", 500, "")
	cases := map[string]struct {
		base, path, sum string
		want            string
	}{
		"wrong checksum": {srv.URL, "/downloads/a", strings.Repeat("0", 64), "SHA-256"},
		"no checksum":    {srv.URL, "/downloads/a", "", "valid SHA-256"},
		"http error":     {bad.URL, "/downloads/a", sum, "HTTP 500"},
		"path outside":   {srv.URL, "/api/hosts", sum, "refusing"},
		"path traversal": {srv.URL, "/downloads/../etc/passwd", sum, "refusing"},
	}
	for name, c := range cases {
		p := exe(t, "OLD BUILD")
		err := Apply(context.Background(), nil, c.base, c.path, "", c.sum, p)
		if err == nil || !strings.Contains(err.Error(), c.want) {
			t.Errorf("%s: got %v, want an error containing %q", name, err, c.want)
		}
		if b, _ := os.ReadFile(p); string(b) != "OLD BUILD" {
			t.Errorf("%s: the executable must be untouched, got %q", name, b)
		}
		if _, e := os.Stat(p + ".new"); e == nil {
			t.Errorf("%s: temporary file left behind", name)
		}
	}
}

func TestApplyRefusesWithoutTheRightToken(t *testing.T) {
	srv, sum := serve(t, "NEW BUILD", 200, "Bearer right")
	p := exe(t, "OLD BUILD")
	if err := Apply(context.Background(), nil, srv.URL, "/downloads/a", "wrong", sum, p); err == nil || !strings.Contains(err.Error(), "401") {
		t.Errorf("got %v", err)
	}
	if b, _ := os.ReadFile(p); string(b) != "OLD BUILD" {
		t.Error("untouched")
	}
}

func TestBaseURLAndSHA256File(t *testing.T) {
	for in, want := range map[string]string{"wss://b.example/": "https://b.example", "ws://192.0.2.1:8080": "http://192.0.2.1:8080", "https://x/p/": "https://x/p"} {
		if got, err := BaseURL(in); err != nil || got != want {
			t.Errorf("%s: %q %v", in, got, err)
		}
	}
	if _, err := BaseURL("ftp://x"); err == nil {
		t.Error("ftp must be refused")
	}
	p := exe(t, "abc")
	got, _ := SHA256File(p)
	if got != "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad" {
		t.Errorf("sha256(abc) = %s", got)
	}
}
