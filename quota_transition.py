"""Cooperative monitor replacement for generation-aware controllers only.

The current owner makes the decision between completed checks. It keeps its
lock until an isolated successor has loaded the requested source generation.
No process is signalled, including a legacy monitor without this protocol.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import queue
import re
import secrets
import subprocess
import sys
import threading
import time

import accounts
import process_identity
import runtime_bundle


def _controller(root: Path):
    loader = sys.modules.get("_harnesslift_controller")
    if loader is None or Path(loader.__file__).resolve().parent != root.resolve():
        raise RuntimeError("Monitor handoff requires a versioned installation")
    return loader


def _read(path: Path) -> dict:
    runtime_bundle.safe_file(path, limit=4096)
    value = json.loads(path.read_bytes())
    if not isinstance(value, dict):
        raise RuntimeError("Invalid monitor record")
    return value


def _record(path: Path, value: dict) -> None:
    runtime_bundle.write_file(path, runtime_bundle.canonical(value), 0o600)
    if os.name == "nt":
        import windows_acl
        windows_acl.lock([path])


def identity(root: Path) -> dict:
    loader = _controller(root)
    return {"controller": loader.loaded_generation(root),
            "instance": process_identity.stamp(os.getpid()), "cooperative": 1}


def _fresh(value: dict, name: str) -> bool:
    when = value.get(name)
    return type(when) in (int, float) and 0 <= time.time() - when < 120


def request(root: Path, *, timeout: float = 95) -> bool:
    """Queue a one-use request and wait for the new owner's lock receipt."""
    loader = _controller(root)
    directory = root / "runtime-quota"
    target = directory / "handoff.json"
    nonce = secrets.token_hex(16)
    with accounts.switch_lock(root, wait_seconds=35):
        loader.ensure_current(root)
        status = _read(directory / "status.json")
        pid = status.get("monitor_pid")
        if (status.get("cooperative") != 1 or not _fresh(status, "checked_at")
                or not runtime_bundle.valid_identity(status.get("controller"))
                or type(pid) is not int or not 1 < pid < 2**31
                or not process_identity.matches(pid, status.get("instance"))):
            raise RuntimeError("No recent cooperative monitor is available. Existing processes were left alone")
        if target.exists() and _fresh(_read(target), "requested_at"):
            raise RuntimeError("A monitor handoff is pending")
        _record(target, {"nonce": nonce, "old": status["instance"], "new": loader.loaded_generation(root),
                         "requested_at": time.time()})
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            ack = _read(directory / "handoff-result.json")
            if ack.get("nonce") == nonce and not target.exists():
                if ack.get("result") == "retained":
                    return False
                if (ack.get("result") == "acquired" and ack.get("controller") == loader.loaded_generation(root)
                        and type(ack.get("pid")) is int and 1 < ack["pid"] < 2**31
                        and runtime_bundle.valid_identity(ack.get("instance"))):
                    return True
        except (OSError, RuntimeError, ValueError):
            pass
        time.sleep(.2)
    raise RuntimeError("Monitor handoff has not been confirmed. Inspect quota status before retrying")


def _ready(child: subprocess.Popen, expected: bytes, *, timeout: float = 10) -> bool:
    messages = queue.Queue(maxsize=1)
    def read():
        try:
            messages.put(child.stdout.readline(96))
        except (OSError, ValueError):
            messages.put(b"")
    worker = threading.Thread(target=read, daemon=True)
    worker.start()
    try:
        # v1 peers using text stdout on Windows add CR before LF. Accept only
        # that exact framing change, never strip a prefix, space or extra CR.
        frame = messages.get(timeout=timeout)
        return frame in (expected, expected.removesuffix(b"\n") + b"\r\n") and child.poll() is None
    except queue.Empty:
        return False


def _valid(root: Path, proposal: dict) -> bool:
    return (runtime_bundle.valid_identity(proposal.get("new")) and _fresh(proposal, "requested_at")
            and isinstance(proposal.get("nonce"), str) and re.fullmatch("[0-9a-f]{32}", proposal["nonce"]) is not None
            and proposal.get("old") == process_identity.stamp(os.getpid())
            and _controller(root).current_generation(root) == proposal["new"])


def yield_if_ready(root: Path, environment: dict, options: dict) -> bool:
    """Called only by the incumbent holding monitor.lock, after a check."""
    directory = root / "runtime-quota"
    target = directory / "handoff.json"
    if not target.exists():
        return False
    child = None
    accepted = False
    proposal = _read(target)
    if not _valid(root, proposal):
        return False
    try:
        child = subprocess.Popen([sys.executable, "-I", "-B", str(root / "quota_recovery.py"),
                                  "watch-successor", "--root", str(root)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, cwd=root,
            close_fds=True, env=environment, **options)
        expected = (proposal["new"] + "\n").encode()
        if not _ready(child, expected):
            return False
        with accounts.switch_lock(root, wait_seconds=15):
            if proposal != _read(target) or not _valid(root, proposal):
                return False
            child.stdin.write((proposal["nonce"] + "\n").encode())
            child.stdin.flush()
            accepted = _ready(child, b"waiting\n")
            return accepted
    finally:
        if child is not None:
            child.stdin.close()
            if not accepted:
                try:
                    child.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    pass
            if child.poll() is not None or accepted:
                child.stdout.close()
        if not accepted:
            _record(directory / "handoff-result.json", {"nonce": proposal["nonce"], "result": "retained"})
            if target.exists() and _read(target) == proposal:
                target.unlink()


def successor(root: Path, monitor_lock, watch_owned) -> int:
    """Wait for the same monitor lock and retain the private probe ledger."""
    directory = root / "runtime-quota"
    target = directory / "handoff.json"
    loader = _controller(root)
    loader.ensure_current(root)
    proposal = _read(target)
    if not _fresh(proposal, "requested_at") or proposal.get("new") != loader.loaded_generation(root):
        return 1
    if not isinstance(proposal.get("nonce"), str) or not re.fullmatch("[0-9a-f]{32}", proposal["nonce"]):
        return 1
    # Both ends of this private pipe use binary LF frames, independent of the
    # platform's console codec and newline conversion.
    sys.stdout.buffer.write((proposal["new"] + "\n").encode("ascii"))
    sys.stdout.buffer.flush()
    if sys.stdin.buffer.readline(40) != (proposal["nonce"] + "\n").encode("ascii"):
        return 1
    loader.ensure_current(root)
    if _read(target) != proposal:
        return 1
    sys.stdout.buffer.write(b"waiting\n")
    sys.stdout.buffer.flush()
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        with monitor_lock(directory) as acquired:
            if acquired:
                with accounts.switch_lock(root, wait_seconds=15):
                    loader.ensure_current(root)
                    if _read(target) != proposal:
                        return 1
                    _record(directory / "handoff-result.json", {
                        "nonce": proposal["nonce"], "result": "acquired",
                        "pid": os.getpid(), **identity(root)})
                    target.unlink()
                return watch_owned(root, directory, threading.Event().wait)
        time.sleep(.1)
    return 1
