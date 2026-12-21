package main

import (
	"context"
	"encoding/binary"
	"path/filepath"
	"runtime"
	"sync"
	"syscall"
	"time"
	"unsafe"
)

// Load IP Helper from the system directory, independent of PATH and cwd.
var tcpTableProc = sync.OnceValues(func() (*syscall.LazyProc, error) {
	getDirectory := kernel.NewProc("GetSystemDirectoryW")
	if getDirectory.Find() != nil {
		return nil, errOwnerQuery
	}
	dir := make([]uint16, 32768)
	n, _, _ := getDirectory.Call(uintptr(unsafe.Pointer(&dir[0])), uintptr(len(dir)))
	runtime.KeepAlive(dir)
	if n == 0 || n >= uintptr(len(dir)) {
		return nil, errOwnerQuery
	}
	path := filepath.Join(syscall.UTF16ToString(dir[:n]), "iphlpapi.dll")
	if !filepath.IsAbs(path) {
		return nil, errOwnerQuery
	}
	proc := syscall.NewLazyDLL(path).NewProc("GetExtendedTcpTable")
	if proc.Find() != nil {
		return nil, errOwnerQuery
	}
	return proc, nil
})

func listenerOwner(ctx context.Context, port, pid int) error {
	ctx, cancel := context.WithTimeout(ctx, 3*time.Second)
	defer cancel()
	proc, err := tcpTableProc()
	if err != nil {
		return err
	}
	// AF_INET and TCP_TABLE_OWNER_PID_LISTENER restrict the OS snapshot to
	// IPv4 listeners. Only resize for an explicitly undersized output buffer.
	const ownerPIDListener = 3
	buf := make([]byte, 16<<10)
	for attempt := 0; attempt < 3 && ctx.Err() == nil; attempt++ {
		size := uint32(len(buf))
		code, _, _ := proc.Call(uintptr(unsafe.Pointer(&buf[0])), uintptr(unsafe.Pointer(&size)),
			0, syscall.AF_INET, ownerPIDListener, 0)
		runtime.KeepAlive(buf)
		if code == 0 && size <= uint32(len(buf)) && ctx.Err() == nil {
			return checkListenerTable(buf[:size], port, pid)
		}
		if code != uintptr(syscall.ERROR_INSUFFICIENT_BUFFER) || size <= uint32(len(buf)) || size > 4<<20 {
			return errOwnerQuery
		}
		buf = make([]byte, size)
	}
	return errOwnerQuery
}

// MIB_TCPTABLE_OWNER_PID on Windows x64 and ARM64 begins with a DWORD
// count. Each IPv4 row is six DWORDs. Address and port use network order.
func checkListenerTable(buf []byte, port, pid int) error {
	const rowSize = 24
	const listen = 2
	if len(buf) < 4 || port < 1 || port > 65535 || pid < 1 || uint64(pid) > 1<<32-1 {
		return errOwnerQuery
	}
	count := binary.LittleEndian.Uint32(buf[:4])
	if uint64(count) > uint64((len(buf)-4)/rowSize) {
		return errOwnerQuery
	}
	found := false
	for pos := 4; pos < 4+int(count)*rowSize; pos += rowSize {
		row := buf[pos : pos+rowSize]
		if binary.LittleEndian.Uint32(row[:4]) != listen || int(binary.BigEndian.Uint16(row[8:10])) != port {
			continue
		}
		switch binary.BigEndian.Uint32(row[4:8]) {
		case 0: // A wildcard listener can also accept this loopback connection.
			return errOwnerMismatch
		case 0x7f000001:
			if binary.LittleEndian.Uint32(row[20:]) != uint32(pid) {
				return errOwnerMismatch
			}
			found = true
		}
	}
	if !found {
		return errOwnerMismatch
	}
	return nil
}
