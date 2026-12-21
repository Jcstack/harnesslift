//go:build !windows

package main

import (
	"context"
	"fmt"
	"os/exec"
	"strconv"
	"strings"
	"time"
)

func listenerOwner(ctx context.Context, port, pid int) error {
	ctx, cancel := context.WithTimeout(ctx, 3*time.Second)
	defer cancel()
	data, err := exec.CommandContext(ctx, "lsof", "-nP", fmt.Sprintf("-tiTCP:%d", port), "-sTCP:LISTEN").Output()
	if err != nil {
		return errOwnerQuery
	}
	owners := strings.Fields(string(data))
	if len(owners) == 0 {
		return errOwnerMismatch
	}
	for _, field := range owners {
		if field != strconv.Itoa(pid) {
			return errOwnerMismatch
		}
	}
	return nil
}
