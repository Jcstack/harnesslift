"""Restart the private subscription bridge at login without replaying requests."""

from __future__ import annotations

from contextlib import contextmanager, redirect_stderr, redirect_stdout
import errno
import hashlib
import io
import ipaddress
import json
import os
from pathlib import Path, PureWindowsPath
import platform
import plistlib
import re
import shutil
import socket
import stat
import subprocess
import sys
import time
from urllib.parse import urlsplit

# Isolated Python deliberately does not add the script's directory to sys.path.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import api_profile
import launcher
import rolling_runtime
import runtime_bundle


INTERVAL_SECONDS = 120
PROXY_NAMES = ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy")


class NetworkPolicyError(RuntimeError):
    """The login network policy cannot be applied without changing its scope."""


class OperationBusy(RuntimeError):
    """Another start, stop, or login-recovery operation still owns the lock."""


def macos_proxy_settings() -> tuple[dict, dict]:
    """Read explicit macOS proxy settings, never evaluating a PAC script."""
    try:
        from _scproxy import _get_proxy_settings
        from urllib.request import getproxies_macosx_sysconf
        result = subprocess.run(["/usr/sbin/scutil", "--proxy"], stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
                                timeout=5, check=True)
    except (ImportError, OSError, subprocess.SubprocessError):
        raise NetworkPolicyError("Cannot read macOS system proxy settings") from None
    if re.search(r"(?m)^\s*ProxyAuto(?:Config|Discovery)Enable\s*:\s*1\s*$", result.stdout):
        raise NetworkPolicyError("Automatic system proxy discovery is not supported for login recovery")
    try:
        return getproxies_macosx_sysconf(), _get_proxy_settings()
    except (OSError, RuntimeError, ValueError, TypeError):
        raise NetworkPolicyError("Cannot read macOS system proxy settings") from None


def macos_bypass(settings: dict) -> str:
    """Translate the representable subset of macOS bypass rules to Go NO_PROXY."""
    if settings.get("exclude_simple"):
        raise NetworkPolicyError("Simple-host system proxy bypass needs an explicit NO_PROXY")
    exceptions = settings.get("exceptions", [])
    if not isinstance(exceptions, (list, tuple)):
        raise NetworkPolicyError("Unsupported system proxy bypass")
    result = []
    for value in exceptions:
        if not isinstance(value, str): raise NetworkPolicyError("Unsupported system proxy bypass")
        value = value.strip()
        if value == "*":
            result.append(value)
            continue
        try:
            ipaddress.ip_network(value, strict=False)
        except ValueError:
            # Go treats a bare domain as that domain AND all subdomains;
            # macOS treats a bare domain as an exact match. Do not silently
            # send additional traffic outside the configured proxy.
            if value.lower() != "localhost" and not re.fullmatch(
                    r"\*\.[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)*(?::[0-9]{1,5})?", value):
                raise NetworkPolicyError("Unsupported system proxy bypass") from None
        result.append(value)
    return ",".join(result)


def capture_macos_network_policy() -> dict:
    """Remember the invoking shell's bypass rules, never its proxy URLs."""
    proxies, settings = macos_proxy_settings()
    if not isinstance(proxies, dict) or not isinstance(settings, dict):
        raise NetworkPolicyError("Unsupported system proxy settings")
    explicit = any(name in os.environ for name in PROXY_NAMES)
    if not explicit:
        # Validate now; the dynamic system rules are read again at login.
        if proxies.get("socks") and not proxies.get("https"):
            raise NetworkPolicyError("SOCKS-only system proxy needs an explicit HTTPS_PROXY")
        if proxies.get("http") or proxies.get("https"): macos_bypass(settings)
        return {"format": 1, "source": "system", "schemes": None, "bypass": None}
    if os.environ.get("ALL_PROXY") or os.environ.get("all_proxy"):
        raise NetworkPolicyError("ALL_PROXY cannot be saved for login recovery")
    schemes = []
    for scheme in ("http", "https"):
        configured = os.environ.get(scheme.upper() + "_PROXY") or os.environ.get(scheme + "_proxy")
        if configured:
            if configured != proxies.get(scheme):
                raise NetworkPolicyError("Shell and system proxy settings differ; login recovery cannot reuse them")
            schemes.append(scheme)
    bypass = os.environ.get("NO_PROXY") or os.environ.get("no_proxy") or ""
    if len(bypass) > 8192 or any(c in bypass for c in "\r\n\x00@"):
        raise NetworkPolicyError("Unsupported shell proxy bypass")
    return {"format": 1, "source": "system", "schemes": schemes, "bypass": bypass}


def read_macos_network_policy(root: Path) -> dict:
    path = root / "runtime" / "autostart-network.json"
    if not path.exists() and not path.is_symlink():
        return {"format": 1, "source": "system", "schemes": None, "bypass": None}
    runtime_bundle.safe_file(path, limit=16384)
    value = json.loads(path.read_text())
    if (not isinstance(value, dict) or set(value) != {"format", "source", "schemes", "bypass"} or
            value["format"] != 1 or value["source"] != "system" or
            (value["schemes"] is not None and (not isinstance(value["schemes"], list) or
             any(x not in ("http", "https") for x in value["schemes"]) or
             len(value["schemes"]) != len(set(value["schemes"])))) or
            (value["bypass"] is not None and (not isinstance(value["bypass"], str) or
             len(value["bypass"]) > 8192 or any(c in value["bypass"] for c in "\r\n\x00@"))) or
            ((value["schemes"] is None) != (value["bypass"] is None))):
        raise NetworkPolicyError("Invalid login network policy")
    return value


def verify_local_proxy_listener(host: str, port: int) -> None:
    """Check loopback proxy readiness without contacting an external host."""
    try:
        is_loopback = host.lower() == "localhost" or ipaddress.ip_address(host).is_loopback
    except ValueError:
        is_loopback = False
    if not is_loopback: return
    try:
        with socket.create_connection((host, port), timeout=.5): pass
    except OSError:
        raise NetworkPolicyError("Local system proxy is unavailable") from None


@contextmanager
def startup_network_environment(root: Path):
    """Inherit explicit macOS system proxies for login starts when no override exists.

    Values stay in memory and are never written to the login entry or a log.
    Manual launches keep their existing environment and behavior.
    """
    if platform.system() != "Darwin" or any(name in os.environ for name in PROXY_NAMES):
        yield
        return
    proxies, settings = macos_proxy_settings()
    if not isinstance(proxies, dict) or not isinstance(settings, dict):
        raise NetworkPolicyError("Unsupported system proxy settings")
    try:
        policy = read_macos_network_policy(root)
    except (OSError, RuntimeError, ValueError):
        raise NetworkPolicyError("Cannot read the private login network policy") from None
    schemes = policy["schemes"]
    additions = {}
    local_proxies = set()
    for scheme in ("http", "https"):
        if schemes is not None and scheme not in schemes: continue
        value = proxies.get(scheme)
        if not value:
            if schemes is not None: raise NetworkPolicyError("Saved system proxy is unavailable")
            continue
        if not isinstance(value, str) or any(c in value for c in "\r\n\x00"):
            raise NetworkPolicyError("Unsupported system proxy URL")
        try:
            parsed = urlsplit(value)
            if (parsed.scheme not in ("http", "https", "socks5") or not parsed.hostname or
                    parsed.query or parsed.fragment or parsed.path not in ("", "/")):
                raise ValueError
            port = parsed.port or {"http": 80, "https": 443, "socks5": 1080}[parsed.scheme]
        except ValueError:
            raise NetworkPolicyError("Unsupported system proxy URL") from None
        additions[scheme.upper() + "_PROXY"] = value
        additions[scheme + "_proxy"] = value
        local_proxies.add((parsed.hostname, port))
    if schemes is None and proxies.get("socks") and "HTTPS_PROXY" not in additions:
        raise NetworkPolicyError("SOCKS-only system proxy needs an explicit HTTPS_PROXY")
    if additions:
        if "NO_PROXY" in os.environ:
            bypass = os.environ["NO_PROXY"]
        elif "no_proxy" in os.environ:
            bypass = os.environ["no_proxy"]
        else:
            bypass = policy["bypass"] if policy["bypass"] is not None else macos_bypass(settings)
        additions["NO_PROXY"] = additions["no_proxy"] = bypass
        for host, port in local_proxies: verify_local_proxy_listener(host, port)
    previous = {key: os.environ.get(key) for key in additions}
    try:
        os.environ.update(additions)
        yield
    finally:
        for key, value in previous.items():
            if value is None: os.environ.pop(key, None)
            else: os.environ[key] = value


@contextmanager
def operation_lock(root: Path, *, wait_seconds: float = 60, watcher: bool = False):
    runtime = root / "runtime"
    runtime_bundle.private_dir(runtime)
    path = runtime / ("autostart-watcher.lock" if watcher else "autostart.lock")
    if path.is_symlink(): raise RuntimeError("Autostart lock must not be a symlink")
    descriptor = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    with os.fdopen(descriptor, "r+b", buffering=0) as handle:
        if os.name == "nt":
            import windows_acl
            windows_acl.lock([path])
            import msvcrt
        else:
            import fcntl
        deadline = time.monotonic() + wait_seconds
        while True:
            try:
                if os.name == "nt":
                    handle.seek(0)
                    msvcrt.locking(descriptor, msvcrt.LK_NBLCK, 1)
                else:
                    fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError as error:
                if error.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                    raise
                if time.monotonic() >= deadline:
                    raise OperationBusy("Another bridge start or stop is in progress") from None
                time.sleep(.1)
        try:
            yield
        finally:
            if os.name == "nt":
                handle.seek(0)
                msvcrt.locking(descriptor, msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(descriptor, fcntl.LOCK_UN)


def pause(root: Path) -> None:
    api_profile.write_private(root / "runtime" / "autostart-paused", "paused\n")


def unpause(root: Path) -> None:
    path = root / "runtime" / "autostart-paused"
    if path.is_symlink(): raise RuntimeError("Autostart pause marker must not be a symlink")
    path.unlink(missing_ok=True)


def healthy(root: Path) -> bool:
    """Check only owned loopback listeners and metadata; do not call a model."""
    with launcher.service_lock() as runtime:
        state = launcher.read_state(runtime)
        if state is None or not launcher.state_is_live(runtime, state): return False
        if not (root / "runtime-selected.json").exists(): return True
        managed = rolling_runtime.state(root)
        if managed is None: return False
        rolling_runtime.preflight_routes(root, managed)
        directory = root / "runtime-managed"
        backend = rolling_runtime.read(directory / "backend.json")
        origin = rolling_runtime.read(directory / "origin.json")
        current = managed["generations"][managed["current"]]
        return (backend.get("generation") == managed["current"] and
                backend.get("pid") == current["pid"] and backend.get("port") == current["port"] and
                launcher.listener_pids(current["port"]) == {current["pid"]} and
                origin.get("pid") == state["pid"] and origin.get("port") == state["port"])


def record(root: Path, result: str, reason: str | None = None) -> None:
    if result not in ("healthy", "recovered", "paused", "failed"):
        raise ValueError("Invalid autostart result")
    if reason not in (None, "network_configuration") or (reason and result != "failed"):
        raise ValueError("Invalid autostart reason")
    state = {"result": result, "time": int(time.time())}
    if reason: state["reason"] = reason
    api_profile.write_private(root / "runtime" / "autostart-status.json",
                              json.dumps(state) + "\n")


def previous_quota_monitor_gone(root: Path, quota_recovery) -> bool:
    """Require a private recorded PID to be definitely absent, never signal it."""
    try:
        path = root / "runtime-quota" / "status.json"
        details = path.lstat()
        if (not stat.S_ISREG(details.st_mode) or details.st_uid != os.geteuid()
                or details.st_mode & 0o077):
            return False
        value = json.loads(quota_recovery._private_text(path, 4096),
                           object_pairs_hook=quota_recovery._unique_json_pairs)
        pid = value.get("monitor_pid") if isinstance(value, dict) else None
        status = value.get("status") if isinstance(value, dict) else None
        if (type(pid) is not int or not 1 < pid < 2**31 or not isinstance(status, str)
                or status not in quota_recovery.MONITOR_RESULTS):
            return False
        quota_recovery._probe_time(value.get("checked_at"))
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
    except (OSError, RuntimeError, ValueError, AttributeError, TypeError):
        return False
    return False


def ensure_missing_quota_monitor(root: Path) -> None:
    """Best-effort recovery only with independent missing-process evidence."""
    try:
        import quota_recovery
        observation = quota_recovery.monitor_lock_observation(root / "runtime-quota")
        if observation == "no_conflict" and previous_quota_monitor_gone(root, quota_recovery):
            # A concurrent ordinary start on this same lock inode is serialized
            # by the watcher's own lock. Replaced lock files remain a boundary.
            quota_recovery.ensure_watch(root)
    except (OSError, RuntimeError, ValueError, ImportError, AttributeError, TypeError):
        # Failure to restore quota monitoring must not mark a healthy inference
        # service as failed or expose credentials in the autostart receipt.
        return


def run_once(root: Path, *, enabled=None) -> int:
    """A quiet bounded login/health check; no raw errors or payloads are logged."""
    try:
        # RunAtLoad can start while enable is still publishing the network
        # policy. Wait for that transaction (and manual start/stop) instead
        # of missing the initial check or recording ordinary contention as a
        # failed recovery. The periodic job can try again if it stays busy.
        with operation_lock(root):
            # A Windows watcher can enter this check before disable removes
            # its registry entry, then wait for disable to release the lock.
            if enabled is not None and not enabled():
                return 0
            if (root / "runtime" / "autostart-paused").exists():
                record(root, "paused")
                return 0
            try:
                ready = healthy(root)
            except (OSError, RuntimeError, ValueError, KeyError):
                ready = False
            if ready:
                ensure_missing_quota_monitor(root)
                record(root, "healthy")
                return 0
            with startup_network_environment(root), redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                launcher.helper_output("verify")
                launcher.bridge_start()
            if not healthy(root): raise RuntimeError("Bridge did not become healthy")
            record(root, "recovered")
            return 0
    except OperationBusy:
        return 0
    except NetworkPolicyError:
        try: record(root, "failed", "network_configuration")
        except Exception: pass
        return 1
    except Exception:
        # Do not persist exception text: transports can include private paths
        # or server responses. Manual bridge start gives an actionable error.
        try: record(root, "failed")
        except Exception: pass
        return 1


def label(root: Path) -> str:
    identity = hashlib.sha256(str(root.absolute()).encode()).hexdigest()[:16]
    return "org.claude-codex-http-bridge." + identity


def python_command() -> str:
    candidate = shutil.which("python3")
    if candidate:
        try:
            if Path(candidate).is_absolute() and os.path.samefile(candidate, sys.executable): return candidate
        except OSError:
            pass
    return sys.executable


def agent_definition(root: Path, python: str | None = None) -> bytes:
    python = python or python_command()
    if not Path(python).is_absolute(): raise RuntimeError("Autostart requires an absolute Python path")
    path = os.pathsep.join(dict.fromkeys([str(Path(python).parent), "/opt/homebrew/bin", "/usr/local/bin",
                                         "/usr/bin", "/bin", "/usr/sbin", "/sbin"]))
    return plistlib.dumps({"Label": label(root),
        "ProgramArguments": [python, "-I", "-B", str(root / "autostart.py"), "run", "--root", str(root)],
        "EnvironmentVariables": {"HOME": str(Path.home()), "PATH": path},
        "RunAtLoad": True, "StartInterval": INTERVAL_SECONDS,
        "StandardOutPath": "/dev/null", "StandardErrorPath": "/dev/null"}, sort_keys=True)


def agent_path(root: Path) -> Path:
    return Path.home() / "Library" / "LaunchAgents" / (label(root) + ".plist")


def agent_is_ours(path: Path, root: Path) -> bool:
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 65536: return False
    try:
        data = plistlib.loads(path.read_bytes())
        args = data["ProgramArguments"]
        return (isinstance(args, list) and len(args) == 7 and isinstance(args[0], str) and
                Path(args[0]).is_absolute() and data == plistlib.loads(agent_definition(root, args[0])))
    except (ValueError, TypeError, KeyError, OSError):
        return False


def launchctl(*arguments: str) -> subprocess.CompletedProcess:
    return subprocess.run(["/bin/launchctl", *arguments], stdin=subprocess.DEVNULL,
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15)


def agent_loaded(root: Path) -> bool:
    return launchctl("print", f"gui/{os.getuid()}/{label(root)}").returncode == 0


WINDOWS_RUN = r"Software\Microsoft\Windows\CurrentVersion\Run"


def windows_pythonw() -> str:
    executable = Path(sys.executable)
    candidate = executable if executable.name.lower() == "pythonw.exe" else executable.with_name("pythonw.exe")
    if not candidate.is_absolute() or not candidate.is_file():
        raise RuntimeError("A Python installation with pythonw.exe is required for Windows login recovery")
    return str(candidate)


def windows_command(root: Path, pythonw: str | None = None) -> str:
    return subprocess.list2cmdline([pythonw or windows_pythonw(), "-I", "-B", str(root / "autostart.py"),
                                    "watch", "--root", str(root)])


def windows_is_ours(root: Path, value: object) -> bool:
    if not isinstance(value, str) or not value or any(c in value for c in "\r\n\x00"):
        return False
    if value.startswith('"'):
        end = value.find('"', 1)
        if end < 0: return False
        executable = value[1:end]
    else:
        executable = value.partition(" ")[0]
    candidate = PureWindowsPath(executable)
    return candidate.is_absolute() and candidate.name.lower() == "pythonw.exe" and value == windows_command(root, executable)


def windows_value(root: Path) -> str | None:
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, WINDOWS_RUN, 0, winreg.KEY_QUERY_VALUE) as key:
            value, kind = winreg.QueryValueEx(key, label(root))
    except FileNotFoundError:
        return None
    if kind != winreg.REG_SZ or not isinstance(value, str):
        raise RuntimeError("An unrelated Windows startup value uses this name")
    return value


def windows_write(root: Path, value: str | None) -> None:
    import winreg
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, WINDOWS_RUN, 0, winreg.KEY_SET_VALUE) as key:
        if value is None:
            try: winreg.DeleteValue(key, label(root))
            except FileNotFoundError: pass
        else:
            winreg.SetValueEx(key, label(root), 0, winreg.REG_SZ, value)


def enable_windows(root: Path) -> None:
    command = windows_command(root)
    with operation_lock(root):
        old = windows_value(root)
        if old is not None and not windows_is_ours(root, old):
            raise RuntimeError("An unrelated Windows startup value uses this name")
        was_paused = (root / "runtime" / "autostart-paused").exists()
        unpaused = False
        windows_write(root, command)
        try:
            unpause(root)
            unpaused = True
            executable = windows_pythonw()
            subprocess.Popen([executable, "-I", "-B", str(root / "autostart.py"), "watch", "--root", str(root)],
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             cwd=root, env=rolling_runtime.process_environment(), close_fds=True,
                             creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP)
        except BaseException:
            try:
                if windows_value(root) == command: windows_write(root, old)
            finally:
                if unpaused and was_paused: pause(root)
            raise


def disable_windows(root: Path) -> None:
    value = windows_value(root)
    if value is not None and not windows_is_ours(root, value):
        raise RuntimeError("An unrelated Windows startup value uses this name")
    if value is not None: windows_write(root, None)


def windows_watch(root: Path) -> int:
    try:
        with operation_lock(root, wait_seconds=0, watcher=True):
            while windows_is_ours(root, windows_value(root)):
                run_once(root, enabled=lambda: windows_is_ours(root, windows_value(root)))
                time.sleep(INTERVAL_SECONDS)
    except RuntimeError:
        # Another watcher already owns this installation, or the startup
        # setting became invalid. In neither case should we replace a process.
        return 0
    return 0


def windows_proxy_category(*, automatic: bool, pac: bool, proxy: str, bypass: str) -> str:
    """Report only the policy class. Never resolve or print a PAC URL."""
    if pac:
        return "pac_requires_manual_configuration"
    if automatic:
        return "auto_detection_requires_manual_configuration"
    if not proxy.strip():
        return "no_explicit_system_proxy"
    if bypass.strip():
        return "system_bypass_requires_manual_configuration"
    entries = [part.strip().lower() for part in proxy.split(";") if part.strip()]
    if entries and all(item.startswith(("socks=", "socks4=", "socks5=", "socks://", "socks5://")) for item in entries):
        return "socks_only_requires_manual_configuration"
    return "system_proxy_not_inherited"


def windows_login_network() -> str:
    if os.name != "nt":
        return "unavailable"
    import ctypes
    from ctypes import wintypes

    class ProxyConfig(ctypes.Structure):
        _fields_ = [("detect", wintypes.BOOL), ("pac", ctypes.c_void_p),
                    ("proxy", ctypes.c_void_p), ("bypass", ctypes.c_void_p)]

    try:
        get = ctypes.WinDLL("winhttp").WinHttpGetIEProxyConfigForCurrentUser
        get.argtypes = (ctypes.POINTER(ProxyConfig),)
        get.restype = wintypes.BOOL
        free = ctypes.WinDLL("kernel32").GlobalFree
        free.argtypes = (ctypes.c_void_p,)
        free.restype = ctypes.c_void_p
        value = ProxyConfig()
        if not get(ctypes.byref(value)):
            return "unavailable"
        try:
            return windows_proxy_category(automatic=bool(value.detect), pac=bool(value.pac),
                proxy=ctypes.wstring_at(value.proxy) if value.proxy else "",
                bypass=ctypes.wstring_at(value.bypass) if value.bypass else "")
        finally:
            for pointer in (value.pac, value.proxy, value.bypass):
                if pointer:
                    free(pointer)
    except (OSError, AttributeError, ValueError):
        return "unavailable"


def linux_unit(root: Path) -> Path:
    home = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    if not home.is_absolute() or home.is_symlink() or (home / "systemd").is_symlink():
        raise RuntimeError("Unsafe user configuration directory")
    folder = home / "systemd" / "user"
    if folder.is_symlink():
        raise RuntimeError("User unit directory must not be a symlink")
    return folder / (label(root) + ".service")


def linux_definition(root: Path, python: str | None = None) -> bytes:
    def quote(value):
        if not value or any(ord(c) < 32 or ord(c) == 127 for c in value):
            raise RuntimeError("Unsupported character in a user service path")
        return '"' + value.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%").replace("$", "$$") + '"'

    python = python or python_command()
    if not root.is_absolute() or not Path(python).is_absolute():
        raise RuntimeError("Autostart requires absolute paths")
    command = " ".join(quote(v) for v in (python, "-I", "-B", str(root / "autostart.py"),
                                           "watch-user", "--root", str(root)))
    # ExitType=cgroup keeps long-lived bridge children managed if their
    # watcher exits. Disabling login recovery never stops the service unit.
    return ("[Unit]\nDescription=HarnessLift user login recovery\n\n"
            "[Service]\nType=exec\nExitType=cgroup\nUMask=0077\n"
            "StandardInput=null\nStandardOutput=null\nStandardError=null\n"
            f"ExecStart={command}\n\n[Install]\nWantedBy=default.target\n").encode()


def linux_is_ours(root: Path) -> bool:
    path = linux_unit(root)
    if not path.is_file() or path.is_symlink() or path.stat().st_size > 65536:
        return False
    if path.stat().st_uid != os.geteuid() or path.stat().st_mode & 0o022:
        return False
    content = path.read_bytes()
    # Match every byte apart from the absolute interpreter chosen at enable.
    line = re.search(rb'^ExecStart="((?:[^"\\]|\\.)*)"', content, re.M)
    if not line:
        return False
    try:
        python = re.sub(r'\\(["\\\\])', r'\1', line[1].decode()).replace("%%", "%").replace("$$", "$")
        return content == linux_definition(root, python)
    except (UnicodeError, RuntimeError):
        return False


def systemctl(*args: str) -> subprocess.CompletedProcess:
    executable = next((path for path in ("/usr/bin/systemctl", "/bin/systemctl") if Path(path).is_file()), None)
    if not executable:
        raise RuntimeError("Linux login recovery requires systemd 250+ and a user manager")
    env = {name: os.environ[name] for name in ("HOME", "XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS",
                                               "XDG_CONFIG_HOME", "LANG") if name in os.environ}
    env.update(PATH="/usr/bin:/bin", LC_ALL="C", SYSTEMD_PAGER="cat")
    try:
        return subprocess.run([executable, "--user", "--no-pager", "--no-ask-password", *args],
            env=env, cwd="/", stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            timeout=20)
    except (OSError, subprocess.SubprocessError):
        raise RuntimeError("The systemd user manager did not respond") from None


def linux_enabled(root: Path) -> bool:
    marker = root / "runtime" / "user-login.enabled"
    return (marker.is_file() and not marker.is_symlink() and marker.stat().st_size < 256
            and marker.read_bytes() == (label(root) + "\n").encode() and linux_is_ours(root))


def enable_linux(root: Path) -> None:
    version = systemctl("--version")
    match = re.match(rb"systemd (\d+)\b", version.stdout)
    if version.returncode or not match or int(match[1]) < 250:
        raise RuntimeError("Linux login recovery requires systemd 250+")
    with operation_lock(root):
        path = linux_unit(root)
        marker = root / "runtime" / "user-login.enabled"
        if marker.is_symlink() or (path.exists() or path.is_symlink()) and not linux_is_ours(root):
            raise RuntimeError("An unrelated entry uses the user service path")
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        created = not path.exists()
        if created:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as handle:
                handle.write(linux_definition(root))
        try:
            if systemctl("daemon-reload").returncode:
                raise RuntimeError("No active systemd user manager. Run from the login session")
            location = systemctl("show", "--property=FragmentPath", "--value", path.name)
            overrides = systemctl("show", "--property=DropInPaths", "--value", path.name)
            if (location.returncode or location.stdout.strip() != os.fsencode(path)
                    or overrides.returncode or overrides.stdout.strip()):
                raise RuntimeError("An unexpected systemd fragment or override changes this user service")
            if systemctl("enable", "--now", path.name).returncode:
                raise RuntimeError("Could not enable the user service")
            api_profile.write_private(marker, label(root) + "\n")
            unpause(root)
        except BaseException:
            if created:
                marker.unlink(missing_ok=True)
                path.unlink(missing_ok=True)
            raise


def disable_linux(root: Path) -> None:
    path = linux_unit(root)
    if not path.exists() and not path.is_symlink():
        return
    if not linux_is_ours(root):
        raise RuntimeError("Unrelated systemd user service")
    if systemctl("disable", path.name).returncode:
        raise RuntimeError("Could not disable the systemd user service")
    (root / "runtime" / "user-login.enabled").unlink(missing_ok=True)
    path.unlink()
    if systemctl("daemon-reload").returncode:
        raise RuntimeError("Recovery is disabled. The systemd user manager needs a reload")


def linux_watch(root: Path) -> int:
    try:
        with operation_lock(root, wait_seconds=0, watcher=True):
            while True:
                with operation_lock(root):
                    enabled = linux_enabled(root)
                if enabled:
                    run_once(root, enabled=lambda: linux_enabled(root))
                else:
                    # Never stop admitted streams on disable. Keep the watcher
                    # dormant until the last owned child exits or re-enable.
                    try:
                        while os.waitpid(-1, os.WNOHANG)[0]:
                            pass
                    except ChildProcessError:
                        return 0
                time.sleep(INTERVAL_SECONDS)
    except OperationBusy:
        return 0


def enable(root: Path) -> None:
    if platform.system() == "Linux":
        enable_linux(root)
        return
    if platform.system() == "Windows":
        category = windows_login_network()
        if category != "no_explicit_system_proxy":
            print("Windows login network policy is " + category + ". Check OPERATIONS.md before relying on recovery.",
                  file=sys.stderr)
        enable_windows(root)
        return
    if platform.system() != "Darwin":
        raise RuntimeError("Automatic login startup is available on macOS, Linux with systemd, and Windows")
    network_policy = capture_macos_network_policy()
    with operation_lock(root):
        path = agent_path(root)
        if path.parent.is_symlink(): raise RuntimeError("LaunchAgents directory must not be a symlink")
        path.parent.mkdir(parents=True, exist_ok=True)
        created = False
        if path.exists() or path.is_symlink():
            if not agent_is_ours(path, root): raise RuntimeError("An unrelated login agent uses this path")
        else:
            descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(descriptor, "wb") as handle: handle.write(agent_definition(root))
            created = True
        attempted_bootstrap = False
        try:
            # A bootstrap may start the job before launchctl returns, or may
            # report failure after partially loading it. Keep recovery paused
            # until both the policy and the login entry have been published.
            pause(root)
            runtime_bundle.write_file(root / "runtime" / "autostart-network.json",
                                      runtime_bundle.canonical(network_policy), 0o600)
            if not agent_loaded(root):
                attempted_bootstrap = True
                if launchctl("bootstrap", f"gui/{os.getuid()}", str(path)).returncode != 0 or not agent_loaded(root):
                    raise RuntimeError("Could not load the user login agent; check that a graphical macOS login is active")
            unpause(root)
        except BaseException:
            # A failed or timed-out bootstrap can still have loaded the job.
            # Retain its owned entry and pause marker so it can be inspected,
            # disabled, or retried without starting under a stale policy.
            if created and not attempted_bootstrap: path.unlink(missing_ok=True)
            raise


def disable(root: Path) -> None:
    if platform.system() == "Linux":
        disable_linux(root)
        return
    if platform.system() == "Windows":
        disable_windows(root)
        return
    if platform.system() != "Darwin": raise RuntimeError("Automatic login startup is not installed on this platform")
    path = agent_path(root)
    if path.exists() or path.is_symlink():
        if not agent_is_ours(path, root): raise RuntimeError("An unrelated login agent uses this path")
        if agent_loaded(root) and launchctl("bootout", f"gui/{os.getuid()}/{label(root)}").returncode != 0:
            raise RuntimeError("Could not unload the user login agent")
        path.unlink()


def main(arguments: list[str], *, root: Path) -> int:
    if len(arguments) != 1 or arguments[0] not in ("enable", "disable", "status"):
        raise ValueError("Usage: claude-codex autostart enable | status | disable")
    action = arguments[0]
    if action == "enable":
        enable(root)
        print("Login recovery enabled for this user; a stopped bridge stays paused until started again")
    elif action == "disable":
        with operation_lock(root): disable(root)
        print("Login recovery disabled; running bridge sessions were left untouched")
    else:
        system = platform.system()
        path = agent_path(root) if system == "Darwin" else None
        installed = (windows_is_ours(root, windows_value(root)) if system == "Windows"
                     else bool(path and agent_is_ours(path, root)))
        last = root / "runtime" / "autostart-status.json"
        result = {"installed": installed, "loaded": (agent_loaded(root) if installed and system == "Darwin"
                                                      else None if installed and system == "Windows" else False),
                  "paused": (root / "runtime" / "autostart-paused").exists()}
        if last.is_file() and not last.is_symlink():
            runtime_bundle.safe_file(last, limit=4096)
            state = json.loads(last.read_text())
            if (isinstance(state, dict) and state.get("result") in ("healthy", "recovered", "paused", "failed")
                    and type(state.get("time")) is int):
                result["last"] = {"result": state["result"], "time": state["time"]}
                if state.get("reason") == "network_configuration":
                    result["last"]["reason"] = "network_configuration"
        if system == "Windows":
            result["login_network"] = windows_login_network()
        if system == "Linux":
            result["installed"] = linux_enabled(root)
            result["loaded"] = bool(result["installed"] and systemctl("is-active", "--quiet", linux_unit(root).name).returncode == 0)
        print(json.dumps(result))
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 4 or sys.argv[1] not in ("run", "watch", "watch-user") or sys.argv[2] != "--root":
        raise SystemExit(2)
    root = Path(sys.argv[3]).expanduser().absolute()
    if root.resolve() != Path(__file__).resolve().parent:
        raise SystemExit(2)
    launcher.ROOT = root
    if sys.argv[1] == "watch-user":
        if platform.system() != "Linux": raise SystemExit(2)
        raise SystemExit(linux_watch(root))
    if sys.argv[1] == "watch":
        if platform.system() != "Windows": raise SystemExit(2)
        raise SystemExit(windows_watch(root))
    raise SystemExit(run_once(root))
