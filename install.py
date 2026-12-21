#!/usr/bin/env python3
"""Install HarnessLift with a pinned proxy and private local configuration."""

from __future__ import annotations

import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import platform
import secrets
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile
import zipfile

import controller_store
import pinned_download
import runtime_bundle
from runtime_bundle import ORIGIN_VERSION as VERSION

COMMAND_NAMES = ("harnesslift", "claude-codex")
ASSETS = {
    ("Darwin", "arm64"): ("darwin_aarch64", "8d492d38b79cd442cdb7898412b11d06fb515985855a6f4707959061728a9038"),
    ("Darwin", "x86_64"): ("darwin_amd64", "501bb69d9a5e07b344b8af2287b963ddcaef9af88f58051df162a02c80d2845d"),
    ("Linux", "aarch64"): ("linux_aarch64", "09468b9fc69985a8beebfcfc3954b891c93c1de52093b3f99b4cd4da0fb70171"),
    ("Linux", "x86_64"): ("linux_amd64", "a996a1489b2feeab76556dc4c18e9dfc138db37e54298fb4e67b726d23c57e2a"),
    ("Windows", "arm64"): ("windows_aarch64", "d24a4fed0da9cd0bbae9e233bf6f46f691ce5785cb302cdff001e9f9391fe012"),
    ("Windows", "x86_64"): ("windows_amd64", "d9215fb4baa2846c875f6ca26f22e6312533a19abbe09e58b59e8fbe992845d5"),
}
# Official asset IDs belong to VERSION; the SHA-256 pins remain authoritative.
ASSET_API_IDS = {
    ("Darwin", "arm64"): 911459586,
    ("Darwin", "x86_64"): 911467375,
    ("Linux", "aarch64"): 911459334,
    ("Linux", "x86_64"): 911459870,
    ("Windows", "arm64"): 911465035,
    ("Windows", "x86_64"): 911459247,
}
SOURCE = Path(__file__).resolve().parent
INSTALL_MARKER = ".claude-codex-http-bridge-install"


def private_dir(path: Path) -> None:
    if path.is_symlink():
        raise RuntimeError(f"Refusing symlinked directory: {path}")
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    path.chmod(0o700)


def check_root(path: Path) -> None:
    marker = path / INSTALL_MARKER
    if path.is_symlink():
        raise RuntimeError(f"Refusing symlinked installation root: {path}")
    if path.exists():
        if not path.is_dir():
            raise RuntimeError(f"Installation root is not a directory: {path}")
        if any(path.iterdir()):
            if marker.is_symlink() or not marker.is_file() or marker.read_text() != "claude-codex-http-bridge\n":
                raise RuntimeError(f"Refusing to change an unrelated nonempty directory: {path}")
    if marker.is_file() and platform.system() != "Windows" and marker.stat().st_mode & 0o777 != 0o600:
        raise RuntimeError("Installation marker must have 0600 permissions")


def install_root(path: Path) -> None:
    check_root(path)
    marker = path / INSTALL_MARKER
    private_dir(path)
    if not marker.exists():
        write_file(marker, b"claude-codex-http-bridge\n", 0o600)


def write_file(path: Path, content: bytes, mode: int) -> None:
    temporary = path.with_name(f"{path.name}.{os.getpid()}.{secrets.token_hex(4)}.tmp")
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temporary, mode)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def file_hash(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def verified_archive(root: Path, offline: Path | None) -> Path:
    system = platform.system()
    machine = runtime_bundle.host_machine()
    if machine == "amd64":
        machine = "x86_64"
    if system == "Windows" and machine == "aarch64":
        machine = "arm64"
    asset = ASSETS.get((system, machine))
    if asset is None:
        raise RuntimeError("Supported platforms: macOS, Linux, and Windows on ARM64 or x64")
    suffix, expected = asset
    extension = "zip" if system == "Windows" else "tar.gz"
    filename = f"CLIProxyAPI_{VERSION}_{suffix}.{extension}"
    if offline is not None:
        archive = offline
    else:
        archive = root / filename
        if archive.is_symlink():
            raise RuntimeError("Pinned archive cache must not be symlinked")
        if not archive.is_file() or file_hash(archive) != expected:
            url = f"https://github.com/router-for-me/CLIProxyAPI/releases/download/v{VERSION}/{filename}"
            asset_id = ASSET_API_IDS.get((system, machine))
            api_url = (f"https://api.github.com/repos/router-for-me/CLIProxyAPI/releases/assets/{asset_id}"
                       if type(asset_id) is int and asset_id > 0 else None)
            pinned_download.download_with_api_fallback(root, archive, url, api_url, expected)
    if file_hash(archive) != expected:
        raise RuntimeError("CLIProxyAPI archive SHA-256 does not match its pinned GitHub release digest")
    return archive


def install_proxy(root: Path, offline: Path | None) -> None:
    windows = platform.system() == "Windows"
    binary_name = "cli-proxy-api.exe" if windows else "cli-proxy-api"
    proxy = root / "bin" / binary_name
    checksum = root / "proxy.sha256"
    if proxy.is_symlink() or checksum.is_symlink():
        raise RuntimeError("Refusing symlinked proxy binary or checksum")
    version_file = root / "origin-version.json"
    if version_file.is_symlink():
        raise RuntimeError("Refusing a symlinked origin version record")
    if proxy.is_file() and checksum.is_file() and version_file.is_file() and offline is None:
        current = file_hash(proxy)
        try:
            saved = json.loads(version_file.read_bytes()) if version_file.stat().st_size <= 2048 else None
        except ValueError:
            saved = None
        if saved == {"version": VERSION, "sha256": current} and current == checksum.read_text().strip():
            return
    archive = verified_archive(root, offline)
    if windows:
        with zipfile.ZipFile(archive) as package:
            member = package.getinfo(binary_name)
            if member.is_dir() or not 0 < member.file_size <= 100 * 1024 * 1024:
                raise RuntimeError("Unexpected CLIProxyAPI binary in release archive")
            binary = package.read(member)
            write_file(root / "UPSTREAM-LICENSE", package.read("LICENSE"), 0o600)
    else:
        with tarfile.open(archive, "r:gz") as package:
            member = package.getmember(binary_name)
            if not member.isfile() or not 0 < member.size <= 100 * 1024 * 1024:
                raise RuntimeError("Unexpected CLIProxyAPI binary in release archive")
            stream = package.extractfile(member)
            if stream is None:
                raise RuntimeError("CLIProxyAPI binary is missing from release archive")
            with stream:
                binary = stream.read()
            license_stream = package.extractfile("LICENSE")
            if license_stream is not None:
                with license_stream:
                    write_file(root / "UPSTREAM-LICENSE", license_stream.read(), 0o600)
    write_file(proxy, binary, 0o700)
    digest = hashlib.sha256(binary).hexdigest()
    write_file(checksum, (digest + "\n").encode(), 0o600)
    write_file(version_file, (json.dumps({"version": VERSION, "sha256": digest}) + "\n").encode(), 0o600)


def stage_reviewed_origin(root: Path, bundle: Path) -> None:
    """Use the same verified binary for the isolated origin and translator."""
    manifest, _ = runtime_bundle.verify(bundle)
    spec = manifest["binaries"]["proxy"]
    content = (bundle / spec["file"]).read_bytes()
    if hashlib.sha256(content).hexdigest() != spec["sha256"]:
        raise RuntimeError("The reviewed origin changed while staging it")
    write_file(root / "bin" / spec["file"], content, 0o700)
    write_file(root / "UPSTREAM-LICENSE", (SOURCE / "upstream" / "CLIProxyAPI-LICENSE").read_bytes(), 0o600)
    write_file(root / "proxy.sha256", (spec["sha256"] + "\n").encode(), 0o600)
    write_file(root / "origin-version.json", runtime_bundle.canonical(
        {"version": VERSION, "sha256": spec["sha256"]}), 0o600)


def install_config(root: Path) -> None:
    config = root / "config.yaml"
    if config.exists():
        if config.is_symlink() or not config.is_file() or (
            platform.system() != "Windows" and config.stat().st_mode & 0o777 != 0o600
        ):
            raise RuntimeError("Existing config.yaml must be a private regular file (0600)")
        return
    template = (SOURCE / "config.example.yaml").read_text()
    for marker in ("__LOCAL_KEY__", "__MANAGEMENT_KEY__", "__AUTH_DIR__"):
        if template.count(marker) != 1:
            raise RuntimeError(f"Expected one {marker} marker in config template")
    text = template.replace("__LOCAL_KEY__", "sk-local-" + secrets.token_hex(32))
    text = text.replace("__MANAGEMENT_KEY__", secrets.token_hex(32))
    text = text.replace("__AUTH_DIR__", json.dumps(str(root / "auth")))
    write_file(config, text.encode(), 0o600)


def command_spec(root: Path, bin_dir: Path, *, name: str = "claude-codex",
                 legacy_windows: bool = False) -> tuple[Path, bytes]:
    """Build the command bytes without changing either installation path."""
    if name not in COMMAND_NAMES:
        raise ValueError("Unsupported command name")
    if bin_dir.is_symlink():
        raise RuntimeError(f"Refusing symlinked command directory: {bin_dir}")
    if bin_dir.exists() and not bin_dir.is_dir():
        raise RuntimeError(f"Command directory is not a directory: {bin_dir}")
    if platform.system() == "Windows":
        command = bin_dir / (name + ".cmd")
        for path in (root, Path(sys.executable)):
            if any(character in str(path) for character in ('\r', '\n', '"', '^')):
                raise RuntimeError("Installation paths contain unsupported CMD characters")
        home = str(root).replace("%", "%%")
        python = str(Path(sys.executable)).replace("%", "%%")
        launcher = str(root / "launcher.py").replace("%", "%%")
        python_flags = "" if legacy_windows else " -E -s -X utf8"
        brand_env = 'set "CLAUDE_CODEX_COMMAND_NAME=harnesslift"\r\n' if name == "harnesslift" else ""
        wrapper = (
            "@echo off\r\n"
            "setlocal DisableDelayedExpansion\r\n"
            f'set "CLAUDE_CODEX_BRIDGE_HOME={home}"\r\n'
            f"{brand_env}"
            f'"{python}"{python_flags} "{launcher}" %*\r\n'
            "exit /b %ERRORLEVEL%\r\n"
        ).encode()
    else:
        command = bin_dir / name
        brand_env = "export CLAUDE_CODEX_COMMAND_NAME=harnesslift\n" if name == "harnesslift" else ""
        wrapper = (
            "#!/usr/bin/env bash\n"
            "# managed by claude-codex-http-bridge\n"
            f"export CLAUDE_CODEX_BRIDGE_HOME={shlex.quote(str(root))}\n"
            f"{brand_env}"
            f"exec {shlex.quote(str(root / 'run-claude-codex.sh'))} \"$@\"\n"
        ).encode()
    return command, wrapper


def preflight_command(root: Path, bin_dir: Path, replace: bool, *,
                      name: str = "claude-codex") -> tuple[Path, bytes, bool]:
    """Reject an unrelated command before writing installation files."""
    command, wrapper = command_spec(root, bin_dir, name=name)
    same = command.is_file() and not command.is_symlink() and command.read_bytes() == wrapper
    legacy = (name == "claude-codex" and platform.system() == "Windows" and
              command.is_file() and not command.is_symlink() and
              command.read_bytes() == command_spec(root, bin_dir, name=name, legacy_windows=True)[1])
    if (command.exists() or command.is_symlink()) and not same and not legacy and not replace:
        raise RuntimeError(f"Existing {command} was not changed; rerun with --replace-command to replace it")
    return command, wrapper, same


def install_command(root: Path, bin_dir: Path, replace: bool, *, name: str = "claude-codex") -> None:
    command, wrapper, same = preflight_command(root, bin_dir, replace, name=name)
    bin_dir.mkdir(parents=True, exist_ok=True)
    # Recheck after creating the directory to catch a command installed since
    # the earlier preflight. This is not a multi-file transaction.
    command, wrapper, same = preflight_command(root, bin_dir, replace, name=name)
    if same:
        command.chmod(0o755)
        return
    write_file(command, wrapper, 0o755)


def preflight_commands(root: Path, bin_dir: Path, replace: bool) -> None:
    """Check both names before any installation write, including upgrades."""
    for name in COMMAND_NAMES:
        preflight_command(root, bin_dir, replace, name=name)


def install_commands(root: Path, bin_dir: Path, replace: bool) -> None:
    # Recheck the complete set before replacing either entry point. The source
    # installer is still not a multi-file atomic update; do not use it live.
    preflight_commands(root, bin_dir, replace)
    for name in COMMAND_NAMES:
        install_command(root, bin_dir, replace, name=name)


def add_windows_user_path(bin_dir: Path) -> None:
    import ctypes
    import winreg

    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_READ | winreg.KEY_WRITE) as key:
        try:
            value, value_type = winreg.QueryValueEx(key, "Path")
        except FileNotFoundError:
            value, value_type = "", winreg.REG_EXPAND_SZ
        if value_type not in (winreg.REG_SZ, winreg.REG_EXPAND_SZ):
            raise RuntimeError("Windows user PATH has an unsupported registry value type")
        entries = [entry for entry in value.split(";") if entry]
        normalized = {os.path.normcase(os.path.expandvars(entry)) for entry in entries}
        if os.path.normcase(str(bin_dir)) not in normalized:
            winreg.SetValueEx(key, "Path", 0, value_type, ";".join([*entries, str(bin_dir)]))
    result = ctypes.c_ulong()
    ctypes.windll.user32.SendMessageTimeoutW(0xFFFF, 0x001A, 0, "Environment", 0x0002, 1000, ctypes.byref(result))


CONTROLLER_SOURCES = (
    "accounts", "api_profile", "autostart", "bridge_models", "cache_observation", "capabilities",
    "codex_usage", "desktop_adapter", "desktop_scope", "desktop_windows", "diagnostics", "launcher",
    "mcp_definition_audit", "mcp_name_audit", "model_helper", "native_client", "native_services",
    "native_tools", "pinned_download", "process_identity", "quota_recovery", "quota_transition", "reasoning_modes",
    "rolling_runtime", "runtime_bundle", "session_audit", "session_models", "statusline_adapter",
    "upstream_links", "webfetch_pdf_guard", "windows_acl",
)


def controller_files() -> dict[str, bytes]:
    files = {name + ".py": (SOURCE / (name + ".py")).read_bytes() for name in CONTROLLER_SOURCES}
    files["runtime-source-lock.json"] = runtime_bundle.canonical(runtime_bundle.source_lock())
    files["requirements-capabilities.lock"] = (SOURCE / "requirements-capabilities.lock").read_bytes()
    return files


def require_idle(root: Path) -> None:
    """An installer never stops, restarts, or assumes ownership of a listener."""
    for path in (root / "accounts" / "switch.pending", root / "runtime-managed" / "account.hold"):
        if path.is_symlink() or path.exists():
            raise RuntimeError("An account change is pending. Recover it before installing")
    for name in ("runtime", "runtime-api", "runtime-managed"):
        directory = root / name
        state = directory / "service.json"
        if directory.is_symlink() or state.is_symlink() or state.exists():
            raise RuntimeError("Recorded service state found. Finish sessions and stop the bridge before installing")


@contextmanager
def rollback_files(paths: list[Path], temporary: Path):
    """Restore owned flat files after a failed cold migration or publication."""
    saved = []
    for index, path in enumerate(dict.fromkeys(paths)):
        if path.is_symlink() or path.exists() and not path.is_file():
            raise RuntimeError("Unsafe installation file. Move the conflicting entry first")
        backup = None
        if path.is_file():
            backup = temporary / ("backup-" + str(index))
            shutil.copyfile(path, backup)
            backup.chmod(0o600)
        saved.append((path, backup, path.stat().st_mode & 0o777 if backup else 0))
    try:
        yield
    except BaseException:
        for path, backup, mode in reversed(saved):
            if backup is None:
                path.unlink(missing_ok=True)
            elif not path.is_file() or file_hash(path) != file_hash(backup):
                write_file(path, backup.read_bytes(), mode)
        raise


def publish_install(root: Path, bin_dir: Path, replace: bool, bundle: Path | None, temporary: Path) -> None:
    import accounts
    import autostart
    import launcher
    import windows_acl

    install_root(root)
    if os.name == "nt":
        windows_acl.lock([root])
    with autostart.operation_lock(root), accounts.switch_lock(root), \
            launcher.service_lock(root=root), launcher.service_lock("api", root=root):
        require_idle(root)
        preflight_commands(root, bin_dir, replace)
        previous = runtime_bundle.selected(root)
        if bundle is None and previous:
            raise RuntimeError("A managed runtime is already selected")
        for name in ("auth", "bin"):
            runtime_bundle.private_dir(root / name)
        files = controller_files()
        generation = controller_store.stage(root, files)
        binary = "bin/cli-proxy-api" + (".exe" if os.name == "nt" else "")
        stock = (binary, "UPSTREAM-LICENSE", "proxy.sha256", "origin-version.json")
        mutable = [root / name for name in (*files, *stock, "run-claude-codex.sh", "_harnesslift_controller.py",
                   controller_store.INDEX, "runtime-selected.json", "runtime-previous.json")]
        if not (root / "config.yaml").exists():
            mutable.append(root / "config.yaml")
        mutable.extend(command_spec(root, bin_dir, name=name)[0] for name in COMMAND_NAMES)
        with rollback_files(mutable, temporary):
            install_config(root)
            if bundle is not None:
                identity = runtime_bundle.activate(root, bundle)
                prior = previous[2] if previous else None
                if identity != prior:
                    runtime_bundle.write_history(root, runtime_bundle.history_transition(identity, prior))
            for name in stock:
                write_file(root / name, (temporary / name).read_bytes(), 0o700 if name == binary else 0o600)
            for name, data in files.items():
                if not name.endswith(".py"):
                    write_file(root / name, data, 0o600)
            write_file(root / "run-claude-codex.sh", (SOURCE / "run-claude-codex.sh").read_bytes(), 0o700)
            controller_store.install_entries(root, files)
            controller_store.publish(root, generation)
            install_commands(root, bin_dir, replace)
            if os.name == "nt":
                paths = [root, *root.rglob("*")]
                if any(path.is_symlink() for path in paths):
                    raise RuntimeError("Refusing symlink inside the Windows installation root")
                windows_acl.lock(paths)


def main() -> None:
    if sys.version_info < (3, 10):
        raise RuntimeError("Python 3.10 or newer is required")
    parser = argparse.ArgumentParser(description=__doc__)
    windows = platform.system() == "Windows"
    default_root = (Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
                    if windows else Path.home() / ".local" / "share") / "claude-codex-http-bridge"
    parser.add_argument("--root", type=Path, default=default_root)
    parser.add_argument("--bin-dir", type=Path, help="Windows default: ROOT/bin; POSIX default: ~/.local/bin")
    parser.add_argument("--archive", type=Path, help="Select the pinned stock origin from a local archive instead of the reviewed origin")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--runtime-bundle", type=Path, help="Use a trusted local build for this source revision")
    group.add_argument("--source-archive", type=Path, help="Use the pinned source tarball for the local build")
    group.add_argument("--upstream-only", action="store_true", help="Explicit stock-only install without managed protections")
    group.add_argument("--controllers-only", action="store_true", help="Atomically select compatible Python controller sources")
    group.add_argument("--rollback-controller", action="store_true", help="Return to the prior compatible controller selection")
    parser.add_argument("--replace-command", action="store_true", help="Replace conflicting harnesslift or claude-codex commands")
    args = parser.parse_args()
    root = args.root.expanduser().absolute()
    if args.controllers_only or args.rollback_controller:
        if args.archive or args.replace_command or args.bin_dir:
            parser.error("Controller selection changes only the named installation root")
        check_root(root)
        if not (root / controller_store.INDEX).is_file():
            raise RuntimeError("A versioned installation is required. Install while idle first")
        import accounts
        import autostart
        import launcher
        if os.name == "nt":
            import windows_acl
            windows_acl.verify([root], protected=True)
        with autostart.operation_lock(root), accounts.switch_lock(root), \
                launcher.service_lock(root=root), launcher.service_lock("api", root=root):
            controller_store.switch_compatible(root, None if args.rollback_controller else controller_files())
        print("Controller selected for new processes. Existing clients and listeners were left running.")
        return
    bin_dir = (args.bin_dir.expanduser().absolute() if args.bin_dir else
               root / "bin" if windows else Path.home() / ".local" / "bin")
    if windows and bin_dir != root / "bin":
        raise RuntimeError("On Windows, the command directory must be ROOT/bin so it stays under the private ACL")
    preflight_commands(root, bin_dir, args.replace_command)
    check_root(root)
    require_idle(root)
    if args.upstream_only and runtime_bundle.selection_snapshot(root) is not None:
        raise RuntimeError("An existing managed installation cannot be downgraded implicitly")
    with tempfile.TemporaryDirectory(prefix="harnesslift-install-") as directory:
        temporary = Path(directory).resolve()
        bundle = args.runtime_bundle
        if not args.upstream_only:
            if bundle is None:
                import build_runtime
                bundle = temporary / "reviewed"
                build_runtime.build(bundle, source_archive=args.source_archive)
            runtime_bundle.verify(bundle)
        # Finish external downloads, checksum checks and extraction before
        # entering the local publication locks or touching existing commands.
        private_dir(temporary / "bin")
        if bundle is not None and args.archive is None:
            stage_reviewed_origin(temporary, bundle)
        else:
            install_proxy(temporary, args.archive)
            if bundle:
                print("Using the explicitly selected stock origin. Direct API calls lack reviewed guards.", file=sys.stderr)
        publish_install(root, bin_dir, args.replace_command, bundle, temporary)
    if windows and args.bin_dir is None:
        add_windows_user_path(bin_dir)
    if args.upstream_only:
        print("Stock-only install. Managed stream guards and Persistent are unavailable.", file=sys.stderr)
    else:
        print("Reviewed translator and TLS ingress selected for new subscription sessions.")
    print(f"Installed: {bin_dir / ('harnesslift.cmd' if windows else 'harnesslift')}")
    print("Compatibility command: claude-codex (same installation and accounts)")
    if windows:
        print("Open a new PowerShell or CMD terminal to pick up the user PATH change")
    print("Next: harnesslift codex-login and models, or harnesslift api key set and api models")


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, tarfile.TarError, zipfile.BadZipFile, KeyError, ValueError, subprocess.SubprocessError) as error:
        print(f"Install failed: {error}", file=sys.stderr)
        raise SystemExit(1) from None
