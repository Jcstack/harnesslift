package main

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
)

func TestTransportFailureClassification(t *testing.T) {
	for err, want := range map[error]string{
		errLocalDial: "dial", errOwnerQuery: "owner_query", errOwnerMismatch: "owner_mismatch",
		errIdentityCheck: "identity", context.Canceled: "canceled", context.DeadlineExceeded: "timeout",
		io.ErrUnexpectedEOF: "eof", io.EOF: "eof", errors.New("private text"): "round_trip",
	} {
		if got := transportStage(fmt.Errorf("sensitive context: %w", err)); got != want {
			t.Fatalf("got stage %s instead of %s", got, want)
		}
	}
}

func TestAuthenticatedFailureCounts(t *testing.T) {
	g, key, write := fixture(t)
	var attempts atomic.Int32
	target := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		attempts.Add(1)
		w.WriteHeader(http.StatusBadGateway)
	}))
	defer target.Close()
	write("one", target, strings.Repeat("z", 32))
	var check atomic.Int32
	g.checkOwner = func(context.Context, int, int) error {
		switch check.Add(1) {
		case 1:
			return errors.New("sensitive context")
		case 2:
			return errOwnerMismatch
		}
		return nil
	}
	s := httptest.NewServer(g)
	defer s.Close()
	for i := 0; i < 3; i++ {
		res := call(t, s.URL, key, "/v1/messages")
		body, _ := io.ReadAll(res.Body)
		res.Body.Close()
		if res.StatusCode != http.StatusBadGateway || strings.Contains(string(body), "sensitive") {
			t.Fatal("unexpected error response")
		}
	}
	if attempts.Load() != 1 || check.Load() != 3 {
		t.Fatal("rejected request forwarded or request replayed")
	}
	for _, authorized := range []bool{false, true} {
		req, _ := http.NewRequest("GET", s.URL+"/bridge/status", nil)
		if authorized {
			req.Header.Set("Authorization", "Bearer "+key)
		}
		resp, err := http.DefaultClient.Do(req)
		if err != nil {
			t.Fatal(err)
		}
		body, _ := io.ReadAll(resp.Body)
		resp.Body.Close()
		var status struct {
			Failures map[string]uint64 `json:"transport_failures"`
		}
		if json.Unmarshal(body, &status) != nil || strings.Contains(string(body), "sensitive") || strings.Contains(string(body), key) {
			t.Fatal("private details in status")
		}
		if !authorized {
			if resp.StatusCode != http.StatusUnauthorized || status.Failures != nil {
				t.Fatal("public failure counts")
			}
			continue
		}
		if resp.StatusCode != http.StatusOK || len(status.Failures) != 3 || status.Failures["translator.owner_query"] != 1 ||
			status.Failures["translator.owner_mismatch"] != 1 || status.Failures["translator.received_502"] != 1 {
			t.Fatal("status did not separate local verification and received HTTP failures")
		}
	}
}

func TestConcurrentFailureSnapshots(t *testing.T) {
	var stats failureCounts
	var pending sync.WaitGroup
	for i := 0; i < 4; i++ {
		pending.Add(1)
		go func(origin bool) {
			defer pending.Done()
			for j := 0; j < 100; j++ {
				stats.record(origin, "dial")
				delete(stats.snapshot(), "origin.dial")
			}
		}(i%2 == 0)
	}
	pending.Wait()
	out := stats.snapshot()
	if out["origin.dial"] != 200 || out["translator.dial"] != 200 {
		t.Fatal("counts lost")
	}
}
