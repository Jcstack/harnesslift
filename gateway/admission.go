package main

import (
	"bytes"
	"encoding/json"
	"errors"
	"net/http"
	"os"
	"path/filepath"
)

// A controller holding the account lock creates this file before changing
// credentials. Checking its presence and admitting a request share the same
// mutex as the status acknowledgement. The ingress never reads the journal.
func (g *gateway) paused() bool {
	_, err := os.Lstat(filepath.Join(g.root, "account.hold"))
	return !os.IsNotExist(err)
}

// The origin hop may belong to a request admitted just before the hold.
// Keep that hop alive and include it in the drain check even if the caller
// disconnects before the origin returns.
func (g *gateway) admitOrigin() bool {
	g.mu.Lock()
	defer g.mu.Unlock()
	if g.paused() {
		allow := false
		for _, b := range g.backends {
			if b.active > 0 {
				allow = true
				break
			}
		}
		if !allow {
			return false
		}
	}
	g.originActive++
	return true
}

type modelCapability struct {
	Image      bool   `json:"image"`
	Persistent bool   `json:"persistent"`
	UltraBase  string `json:"ultra_base"`
}

func loadCatalog(root, generation string) (map[string]modelCapability, error) {
	data, err := privateFile(root, filepath.Join(root, generation, "capabilities.json"), 256<<10)
	if err != nil {
		return nil, errors.New("missing generation capabilities")
	}
	var models map[string]modelCapability
	if json.Unmarshal(data, &models) != nil || len(models) == 0 {
		return nil, errors.New("invalid generation capabilities")
	}
	return models, nil
}

// Only examine declared content blocks. Text resembling JSON and base64 data
// are never interpreted as a tool image. Search nested tool results too.
func acceptsTextOnly(raw json.RawMessage, depth int) bool {
	raw = bytes.TrimSpace(raw)
	if len(raw) == 0 || raw[0] == '"' {
		return true
	}
	if depth > 8 || raw[0] != '[' {
		return false
	}
	var blocks []struct {
		Type    string          `json:"type"`
		Content json.RawMessage `json:"content"`
	}
	if json.Unmarshal(raw, &blocks) != nil {
		return false
	}
	for _, block := range blocks {
		switch block.Type {
		case "image", "document", "input_image", "input_file":
			return false
		case "tool_result":
			if !acceptsTextOnly(block.Content, depth+1) {
				return false
			}
		}
	}
	return true
}

// A workflow policy can leave Agent and the base effort intact. Check both
// tool declarations on the Messages side before translation or tool search.
// Count-only requests have no effort. Child turns keep Claude's own controls.
func permitsUltra(body []byte, h http.Header) bool {
	bases := h.Values("X-HarnessLift-Ultra")
	if len(bases) == 0 {
		return true
	}
	if len(bases) != 1 || len(h.Values("X-HarnessLift-Persistent")) != 0 || len(h.Values("X-Claude-Code-Request-Class")) != 1 {
		return false
	}
	switch h.Get("X-Claude-Code-Request-Class") {
	case "auxiliary", "subagent", "compaction", "classifier", "permission", "permission_check":
		return true
	case "main":
	default:
		return false
	}
	var request struct {
		Output struct{ Effort string } `json:"output_config"`
		Tools  []struct{ Name string } `json:"tools"`
	}
	if json.Unmarshal(body, &request) != nil || bases[0] == "" || request.Output.Effort != bases[0] {
		return false
	}
	var agent, workflow bool
	for _, tool := range request.Tools {
		switch tool.Name {
		case "Agent":
			agent = true
		case "Workflow":
			workflow = true
		}
	}
	return agent && workflow
}

func permitsRequest(models map[string]modelCapability, body []byte, h http.Header) bool {
	var request struct {
		Model    string `json:"model"`
		Messages []struct {
			Content json.RawMessage `json:"content"`
		} `json:"messages"`
	}
	if json.Unmarshal(body, &request) != nil {
		return false
	}
	spec, known := models[request.Model]
	if !known {
		return false
	}
	if h.Get("X-Claude-Code-Request-Class") == "main" {
		persistent := h.Values("X-HarnessLift-Persistent")
		ultra := h.Values("X-HarnessLift-Ultra")
		if len(persistent) > 0 && (!spec.Persistent || len(ultra) != 0) {
			return false
		}
		if len(ultra) > 0 && (len(ultra) != 1 || spec.UltraBase == "" || ultra[0] != spec.UltraBase) {
			return false
		}
	}
	if !spec.Image {
		for _, message := range request.Messages {
			if !acceptsTextOnly(message.Content, 0) {
				return false
			}
		}
	}
	return true
}
