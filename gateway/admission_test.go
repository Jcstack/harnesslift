package main

import (
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"sync/atomic"
	"testing"
)

func TestAccountHoldAdmission(t *testing.T) {
	g, key, write := fixture(t)
	origin, originKey, originWrite := fixture(t)
	var requests atomic.Int32
	target := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		requests.Add(1)
		_, _ = io.WriteString(w, "fixture")
	}))
	defer target.Close()
	write("one", target, strings.Repeat("a", 32))
	originWrite("origin", target, strings.Repeat("b", 32))
	s := httptest.NewServer(withOrigin(g, origin))
	defer s.Close()
	// Model a translator that acquired its backend just before the hold.
	first, err := g.acquire()
	if err != nil {
		t.Fatal(err)
	}
	marker := filepath.Join(g.root, "account.hold")
	if err := os.WriteFile(marker, []byte("paused"), 0600); err != nil {
		t.Fatal(err)
	}
	req, _ := http.NewRequest("GET", s.URL+"/bridge/status", nil)
	req.Header.Set("Authorization", "Bearer "+key)
	res, err := http.DefaultClient.Do(req)
	if err != nil {
		t.Fatal(err)
	}
	var status struct {
		Hold   bool           `json:"account_hold"`
		Active map[string]int `json:"active"`
	}
	err = json.NewDecoder(res.Body).Decode(&status)
	res.Body.Close()
	if err != nil || !status.Hold || status.Active["one"] != 1 {
		t.Fatal("incorrect pause acknowledgement")
	}
	for _, path := range []string{"/v1/messages", "/v1/responses", "/v1/images/generations", "/v1/messages/count_tokens"} {
		r := call(t, s.URL, key, path)
		r.Body.Close()
		if r.StatusCode != 503 {
			t.Fatal("request admitted during account change")
		}
	}
	if requests.Load() != 0 {
		t.Fatal("backend saw a blocked request")
	}
	r := call(t, s.URL, originKey, "/bridge/origin/v1/responses")
	r.Body.Close()
	if r.StatusCode != 200 {
		t.Fatal("origin hop lost for admitted request")
	}
	g.mu.Lock()
	first.active--
	g.mu.Unlock()
	r = call(t, s.URL, originKey, "/bridge/origin/v1/responses")
	r.Body.Close()
	if r.StatusCode != 503 {
		t.Fatal("origin was not isolated after drain")
	}
	if err = os.Remove(marker); err != nil {
		t.Fatal(err)
	}
	r = call(t, s.URL, key, "/v1/messages")
	r.Body.Close()
	if r.StatusCode != 200 || requests.Load() != 2 {
		t.Fatal("admission did not resume")
	}
}

func TestUltraRequiresCurrentEffortAndBothTools(t *testing.T) {
	raw := `{"output_config":{"effort":"xhigh"},"tools":[{"name":"Agent"},{"name":"Workflow"}]}`
	for _, test := range []struct {
		class, request string
		want           bool
	}{
		{"main", raw, true},
		{"main", `{"output_config":{"effort":"xhigh"},"tools":[{"name":"Workflow","defer_loading":true},{"name":"Agent"}]}`, true},
		{"main", `{"output_config":{"effort":"xhigh"},"tools":[{"name":"Agent"}]}`, false},
		{"main", strings.Replace(raw, "Agent", "Read", 1), false},
		{"main", strings.Replace(raw, "Workflow", "Agent", 1), false},
		{"main", strings.Replace(raw, "Workflow", "mcp__fixture__Workflow", 1), false},
		{"main", strings.Replace(raw, "xhigh", "max", 1), false},
		{"main", "{}", false},
		{"", "{}", false},
		{"unknown", raw, false},
		{"auxiliary", "{}", true},
		{"subagent", "{}", true},
	} {
		h := http.Header{}
		h.Set("X-Claude-Code-Request-Class", test.class)
		if !permitsUltra([]byte(test.request), h) {
			t.Fatal("ordinary request changed")
		}
		h.Set("X-HarnessLift-Ultra", "xhigh")
		if permitsUltra([]byte(test.request), h) != test.want {
			t.Fatal(test)
		}
		h.Add("X-HarnessLift-Ultra", "xhigh")
		if permitsUltra([]byte(test.request), h) {
			t.Fatal("duplicate mode accepted")
		}
	}
}

func TestPerGenerationCapabilities(t *testing.T) {
	models := map[string]modelCapability{"text": {}, "rich": {Image: true, Persistent: true, UltraBase: "xhigh"}}
	for _, test := range []struct {
		model, content, kind, persistent, ultra string
		want                                    bool
	}{
		{"text", `"image"`, "main", "", "", true},
		{"missing", `"hello"`, "main", "", "", false},
		{"text", `[{"type":"image"}]`, "main", "", "", false},
		{"text", `[{"type":"tool_result","content":[{"type":"document"}]}]`, "main", "", "", false},
		{"rich", `[{"type":"image"}]`, "main", "", "", true},
		{"rich", `"text"`, "main", "scope", "", true},
		{"text", `"text"`, "main", "scope", "", false},
		{"text", `"text"`, "auxiliary", "scope", "", true},
		{"rich", `"text"`, "main", "", "xhigh", true},
		{"rich", `"text"`, "main", "scope", "xhigh", false},
		{"rich", `"text"`, "main", "", "max", false},
		{"text", `"text"`, "main", "", "xhigh", false},
	} {
		h := http.Header{}
		h.Set("X-Claude-Code-Request-Class", test.kind)
		if test.persistent != "" {
			h.Set("X-HarnessLift-Persistent", test.persistent)
		}
		if test.ultra != "" {
			h.Set("X-HarnessLift-Ultra", test.ultra)
		}
		raw := []byte(`{"model":"` + test.model + `","messages":[{"content":` + test.content + `}]}`)
		if permitsRequest(models, raw, h) != test.want {
			t.Fatal(test)
		}
	}
}
