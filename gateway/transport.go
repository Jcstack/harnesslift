package main

import (
	"context"
	"errors"
	"io"
	"net"
	"sync"
)

var (
	errLocalDial     = errors.New("local connection failed")
	errOwnerQuery    = errors.New("listener verification unavailable")
	errOwnerMismatch = errors.New("listener owner mismatch")
	errIdentityCheck = errors.New("origin identity rejected")
)

// Only these fixed classes and an explicit HTTP response can enter the
// authenticated snapshot. Never retain error text, request data or endpoints.
func transportStage(err error) string {
	var network net.Error
	switch {
	case errors.Is(err, errLocalDial):
		return "dial"
	case errors.Is(err, errOwnerQuery):
		return "owner_query"
	case errors.Is(err, errOwnerMismatch):
		return "owner_mismatch"
	case errors.Is(err, errIdentityCheck):
		return "identity"
	case errors.Is(err, context.Canceled):
		return "canceled"
	case errors.As(err, &network) && network.Timeout():
		return "timeout"
	case errors.Is(err, io.EOF), errors.Is(err, io.ErrUnexpectedEOF):
		return "eof"
	default:
		return "round_trip"
	}
}

// A failure at the origin can also cause a received_502 at the translator.
// These per-hop counts are not a count of distinct inference requests.
type failureCounts struct {
	mu     sync.Mutex
	values map[string]uint64
}

func (c *failureCounts) record(origin bool, stage string) {
	hop := "translator."
	if origin {
		hop = "origin."
	}
	c.mu.Lock()
	defer c.mu.Unlock()
	if c.values == nil {
		c.values = make(map[string]uint64)
	}
	c.values[hop+stage]++
}

func (c *failureCounts) snapshot() map[string]uint64 {
	c.mu.Lock()
	defer c.mu.Unlock()
	out := make(map[string]uint64, len(c.values))
	for key, value := range c.values {
		out[key] = value
	}
	return out
}
