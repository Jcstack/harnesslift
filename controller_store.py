"""Content-addressed controller sources. Only the small selector is mutable.

Installed Python entry points retain their original paths. Each interpreter
reads and verifies a complete generation once, then imports siblings from the
same in-memory bytes. The local OS account remains the trust boundary.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import sys
import threading

ENTRY = b'''# HarnessLift controller entry, format 1
import sys as _sys
from pathlib import Path as _Path
_sys.dont_write_bytecode = True
_root = str(_Path(__file__).resolve().parent)
if not _sys.path or _sys.path[0] != _root:
    _sys.path.insert(0, _root)
import _harnesslift_controller
_harnesslift_controller.execute(globals())
'''
INDEX = "controller-selected.json"
LIMIT = 4 << 20
GENERATION_LIMIT = 8
_loaded: tuple[Path, str, dict] | None = None
_load_lock = threading.RLock()


def _bytes(value) -> bytes:
    return (json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True) + "\n").encode()


def _read(path: Path, maximum: int) -> bytes:
    if (path.is_symlink() or path.parent.is_symlink() or not path.is_file()
            or (os.name != "nt" and (path.stat().st_uid != os.geteuid() or path.stat().st_mode & 0o077))):
        raise RuntimeError("Unsafe controller file")
    with path.open("rb") as src:
        content = src.read(maximum + 1)
    if len(content) > maximum:
        raise RuntimeError("Controller file exceeds its size limit")
    return content


def _write(path: Path, data: bytes, mode: int = 0o600) -> None:
    if path.is_symlink():
        raise RuntimeError("Refusing a symlinked controller path")
    tmp = path.with_name(path.name + "." + secrets.token_hex(12) + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_EXCL | os.O_CREAT, mode)
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _identity(value) -> bool:
    return isinstance(value, str) and re.fullmatch("[a-f0-9]{64}", value) is not None


def _selection(root: Path) -> dict:
    index = json.loads(_read(root / INDEX, 1024))
    if (not isinstance(index, dict) or set(index) != {"current", "previous"}
            or not _identity(index["current"])
            or index["previous"] is not None and not _identity(index["previous"])):
        raise RuntimeError("Invalid controller selection")
    return index


def _read_generation(root: Path, digest: str) -> dict:
    if not _identity(digest):
        raise RuntimeError("Invalid controller identity")
    content = _read(root / "controllers" / (digest + ".json"), LIMIT)
    if hashlib.sha256(content).hexdigest() != digest:
        raise RuntimeError("Controller source integrity check failed")
    snapshot = json.loads(content)
    if (not isinstance(snapshot, dict) or snapshot.get("format") != 1 or
            not isinstance(snapshot.get("files"), dict) or not snapshot["files"]):
        raise RuntimeError("Invalid controller generation")
    return snapshot["files"]


def _reserve_slot(root: Path) -> None:
    """Under the installer locks, retire only verified, unselected archives.

    Readers hold all their source in memory. The current and rollback archives
    remain available even if the caller fails after reserving this slot.
    """
    parent = root / "controllers"
    archives = []
    for path in parent.iterdir():
        if path.suffix == ".json" and _identity(path.stem):
            if path.is_symlink() or not path.is_file():
                raise RuntimeError("Unexpected controller archive type")
            archives.append((path.stat().st_mtime_ns, path))
    if len(archives) < GENERATION_LIMIT:
        return
    index = _selection(root)
    keep = set(index.values()) - {None}
    for digest in keep:
        _read_generation(root, digest)
    count = len(archives)
    for _, path in sorted(archives):
        if path.stem in keep:
            continue
        _read_generation(root, path.stem)
        if _selection(root) != index:
            raise RuntimeError("Controller selection changed during staging")
        try:
            path.unlink()
        except PermissionError:
            # Windows can refuse removal while the old archive is open.
            continue
        count -= 1
        if count < GENERATION_LIMIT:
            return
    raise RuntimeError("No unselected controller archive can be retired safely")


def stage(root: Path, files: dict[str, bytes]) -> str:
    for name, source in files.items():
        if not re.fullmatch(r"[a-z][a-z0-9_]*\.py|runtime-source-lock\.json|requirements-capabilities\.lock", name):
            raise RuntimeError("Unexpected controller source path")
        if name.endswith(".py"):
            compile(source, name, "exec")
    data = _bytes({"format": 1, "files": {name: text.decode("utf-8") for name, text in files.items()}})
    if len(data) > LIMIT:
        raise RuntimeError("Controller snapshot too large")
    digest = hashlib.sha256(data).hexdigest()
    parent = root / "controllers"
    if parent.is_symlink():
        raise RuntimeError("Unsafe controller directory")
    parent.mkdir(mode=0o700, exist_ok=True)
    if os.name != "nt" and parent.stat().st_mode & 0o077:
        raise RuntimeError("Controller directory is not private")
    path = parent / (digest + ".json")
    if not path.exists():
        _reserve_slot(root)
        _write(path, data)
    _read_generation(root, digest)
    return digest


def publish(root: Path, digest: str) -> None:
    """Publish one verified source set. A failed write retains the previous selector."""
    _read_generation(root, digest)
    selected = root / INDEX
    if selected.is_symlink():
        raise RuntimeError("Unsafe controller selection")
    old = _selection(root)["current"] if selected.exists() else None
    if old == digest:
        return
    if old is not None:
        _read_generation(root, old)
    _write(selected, _bytes({"current": digest, "previous": old}))


def switch_compatible(root: Path, files: dict[str, bytes] | None) -> str:
    """Change one selector while keeping the bootstrap, runtime and OS entry points."""
    if root.is_symlink() or (os.name != "nt" and (
            root.stat().st_uid != os.geteuid() or root.stat().st_mode & 0o077)):
        raise RuntimeError("Unsafe installation root")
    if _read(root / "_harnesslift_controller.py", LIMIT) != Path(__file__).read_bytes():
        raise RuntimeError("A loader change requires an idle installation")
    index = _selection(root)
    active = _read_generation(root, index["current"])
    if files is None:
        digest = index["previous"]
        if digest is None:
            raise RuntimeError("No previous controller generation is recorded")
        candidate = _read_generation(root, digest)
    else:
        candidate = {key: value.decode("utf-8") for key, value in files.items()}
    if (active.keys() != candidate.keys() or not active.get("runtime-source-lock.json")
            or active["runtime-source-lock.json"] != candidate["runtime-source-lock.json"]):
        raise RuntimeError("A different runtime or controller layout requires an idle installation")
    for name in active:
        if name.endswith(".py") and _read(root / name, LIMIT) != ENTRY:
            raise RuntimeError("Controller entry changed outside the installer")
    if files is not None:
        digest = stage(root, files)
    if _selection(root) != index:
        raise RuntimeError("Another installer changed the selection")
    publish(root, digest)
    return digest


def install_entries(root: Path, files: dict[str, bytes]) -> None:
    """Install a stable loader and stubs before switching the selector."""
    bootstrap = Path(__file__).read_bytes()
    entries = {"_harnesslift_controller.py": bootstrap}
    entries.update({name: ENTRY for name in files if name.endswith(".py")})
    for name, content in entries.items():
        destination = root / name
        if destination.is_symlink():
            raise RuntimeError("Unsafe controller entry")
        if not destination.exists() or _read(destination, LIMIT) != content:
            _write(destination, content, 0o700)


def installed_bytes(root: Path, name: str) -> bytes:
    with _load_lock:
        return _installed_bytes(root, name)


def _installed_bytes(root: Path, name: str) -> bytes:
    global _loaded
    root = root.resolve()
    if _loaded is None:
        for _ in range(4):
            digest = _selection(root)["current"]
            try:
                files = _read_generation(root, digest)
            except (FileNotFoundError, RuntimeError):
                # A delayed first import can straddle several installations.
                # Never substitute older bytes for a damaged current selection.
                if _selection(root)["current"] == digest:
                    raise
                continue
            _loaded = (root, digest, files)
            break
        else:
            raise RuntimeError("Controller changed repeatedly during startup")
    if _loaded[0] != root or name not in _loaded[2]:
        raise RuntimeError("Controller dependency missing or from another installation")
    return _loaded[2][name].encode()


def loaded_generation(root: Path) -> str:
    if _loaded is None or _loaded[0] != root.resolve():
        raise RuntimeError("The controller is not loaded")
    return _loaded[1]


def current_generation(root: Path) -> str:
    return _selection(root)["current"]


def ensure_current(root: Path) -> None:
    if _loaded is None or _loaded[:2] != (root.resolve(), _selection(root)["current"]):
        raise RuntimeError("The controller changed during startup. Retry with the new launcher.")


def execute(namespace: dict) -> None:
    path = Path(namespace["__file__"]).resolve()
    if path.parent != Path(__file__).resolve().parent:
        raise RuntimeError("Controller entry belongs to another installation")
    source = installed_bytes(path.parent, path.name)
    exec(compile(source, str(path), "exec", dont_inherit=True), namespace)
