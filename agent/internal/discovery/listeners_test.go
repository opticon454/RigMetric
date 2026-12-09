package discovery

import (
	"context"
	"net/http"
	"net/http/httptest"
	"net/url"
	"strconv"
	"testing"
)

func TestListenerProbingSwitchAndDenylist(t *testing.T) {
	var hits int
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) { hits++; http.NotFound(w, r) }))
	defer srv.Close()
	u, _ := url.Parse(srv.URL)
	port, _ := strconv.Atoi(u.Port())
	defer SetListenerProbing(true)
	SetListenerProbing(false)
	ProbeEngines(context.Background(), nil, []int{port})
	if hits != 0 {
		t.Fatalf("probing off still made %d requests", hits)
	}
	SetListenerProbing(true)
	ProbeEngines(context.Background(), nil, []int{port})
	if hits == 0 {
		t.Fatal("probing on made no request")
	}
	if !neverProbe[445] {
		t.Fatal("445 must never be probed")
	}
}
