package main

import (
	"context"
	"encoding/binary"
	"errors"
	"net"
	"os"
	"testing"
)

func TestWindowsListenerTableValidation(t *testing.T) {
	const port = 0x1259
	const pid = 0x4567
	row := func(state, address, owner uint32) []byte {
		b := make([]byte, 24)
		binary.LittleEndian.PutUint32(b, state)
		binary.BigEndian.PutUint32(b[4:], address)
		binary.BigEndian.PutUint16(b[8:], port)
		binary.LittleEndian.PutUint32(b[20:], owner)
		return b
	}
	table := func(rows ...[]byte) []byte {
		b := make([]byte, 4)
		binary.LittleEndian.PutUint32(b, uint32(len(rows)))
		for _, r := range rows {
			b = append(b, r...)
		}
		return b
	}
	local := row(2, 0x7f000001, pid)
	other := row(2, 0x7f000001, pid+1)
	unrelated := row(2, 0x7f000002, pid+1)
	wildcard := row(2, 0, pid)
	for _, trial := range []struct {
		b    []byte
		want error
	}{
		{table(unrelated, local), nil},
		{table(), errOwnerMismatch},
		{table(unrelated), errOwnerMismatch},
		{table(wildcard), errOwnerMismatch},
		{table(local, wildcard), errOwnerMismatch},
		{table(local, other), errOwnerMismatch},
		{table(other, local), errOwnerMismatch},
		{table(row(5, 0x7f000001, pid)), errOwnerMismatch},
		{table(local)[:27], errOwnerQuery},
		{nil, errOwnerQuery},
		{[]byte{255, 255, 255, 255}, errOwnerQuery},
	} {
		if err := checkListenerTable(trial.b, port, pid); !errors.Is(err, trial.want) {
			t.Fatalf("unexpected table result (%v instead of %v)", err, trial.want)
		}
	}
	if checkListenerTable(table(local), port+1, pid) == nil {
		t.Fatal("wrong port was accepted")
	}
}

func TestWindowsListenerOwnershipWithoutPath(t *testing.T) {
	l, err := net.Listen("tcp4", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	defer l.Close()
	t.Setenv("PATH", t.TempDir())
	port := l.Addr().(*net.TCPAddr).Port
	ctx := context.Background()
	for i := 0; i < 32; i++ {
		if err := listenerOwner(ctx, port, os.Getpid()); err != nil {
			t.Fatal("owned listener not recognized", i, err)
		}
	}
	if !errors.Is(listenerOwner(ctx, port, os.Getpid()+1), errOwnerMismatch) {
		t.Fatal("wrong owner not refused")
	}
	canceled, cancel := context.WithCancel(ctx)
	cancel()
	if listenerOwner(canceled, port, os.Getpid()) == nil {
		t.Fatal("canceled lookup accepted")
	}
}
