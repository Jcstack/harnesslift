#!/usr/bin/env python3
"""Build the reviewed translator and TLS ingress in a disposable directory."""

from __future__ import annotations

import argparse
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import zipfile

import pinned_download
import runtime_bundle


SOURCE = Path(__file__).resolve().parent
# Archive tree 2c4ed00c16763873c6ee3f0265b0c5ae5d26a9fd at runtime_bundle.UPSTREAM.
SOURCE_SHA256 = "8c9509251b0e184c7098205256ac58ae89344cef39994b1054b3d196ef7ebc94"
TOOLCHAIN = "1.27.5"
# Official Go archives, verified against https://go.dev/dl/
GO_HASHES = {
    "darwin-amd64": "830cfc7aa9cac957f03908131bee2a0e0e5d5b22f1596e2b5dcdd8740e1ee597",
    "darwin-arm64": "fc3e42ad253316ca380b8c79650e5949a2070035240bcba14020400eef19d2b0",
    "linux-amd64": "174b28eaedab04ef98bf14ee72d24122d14f66fcde618c76028b61d9f88fff91",
    "linux-arm64": "6646f0fca41f88090aef3ebbfc2b93a80b33c329f16f8a140302809eea0ebbdb",
    "windows-amd64": "d32fac0b088b92c35df5c230fd5e8a71f3b68c5196c5c53dd349cbcb989e1847",
    "windows-arm64": "b7e41817ec8dac63a69df507c489b0ea4d958e7fd14fd16e2cf3656b14abf2ef",
}


def extract(archive: Path, output: Path, prefix: str, digest: str) -> None:
    """Extract regular files from one pinned archive. No links or special files."""
    if archive.is_symlink() or not archive.is_file() or archive.stat().st_size > 128 << 20:
        raise RuntimeError("Invalid public source archive")
    if runtime_bundle.file_hash(archive) != digest:
        raise RuntimeError("Public source archive checksum mismatch")
    if output.exists():
        raise RuntimeError("Build directory must be new")
    output.mkdir(mode=0o700)
    total = count = 0

    def copy(name, size, mode, source):
        nonlocal total, count
        path = PurePosixPath(name)
        total += size
        count += 1
        if (not path.parts or path.parts[0] != prefix or len(path.parts) < 2
                or ".." in path.parts or "\\" in name or ":" in name or ".git" in path.parts
                or count > 50000 or size < 0 or total > 1 << 30):
            raise RuntimeError("Unsafe source archive entry")
        target = output.joinpath(*path.parts[1:])
        target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with source, target.open("xb") as handle:
            shutil.copyfileobj(source, handle)
        if target.stat().st_size != size:
            raise RuntimeError("Incomplete source archive entry")
        target.chmod(0o700 if mode & 0o111 else 0o600)

    if archive.suffix == ".zip":
        with zipfile.ZipFile(archive) as z:
            for entry in z.infolist():
                if entry.is_dir():
                    continue
                mode = entry.external_attr >> 16
                if stat.S_IFMT(mode) not in (0, stat.S_IFREG):
                    raise RuntimeError("Expected only regular files")
                copy(entry.filename, entry.file_size, mode, z.open(entry))
    else:
        with tarfile.open(archive, "r:gz") as t:
            for member in t:
                if member.isdir():
                    continue
                if not member.isfile():
                    raise RuntimeError("Expected only regular files")
                copy(member.name, member.size, member.mode, t.extractfile(member))


def build_environment() -> dict[str, str]:
    # Go can use the standard module cache, TLS roots and network proxy. No
    # model-service tokens, alternate source trees, GOFLAGS or Git helpers.
    allowed = ("HOME", "USERPROFILE", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC",
               "LOCALAPPDATA", "APPDATA", "TEMP", "TMP", "TMPDIR", "PATH", "PATHEXT",
               "LANG", "LC_ALL", "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "http_proxy",
               "https_proxy", "no_proxy", "SSL_CERT_FILE", "SSL_CERT_DIR", "GOCACHE",
               "GOMODCACHE", "GOPATH", "SDKROOT", "DEVELOPER_DIR")
    env = {k: os.environ[k] for k in allowed if k in os.environ}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT="0",
               GOWORK="off", GOENV="off", GOTOOLCHAIN="local", GOTELEMETRY="off",
               GOPROXY="https://proxy.golang.org", GOAUTH="off", GOVCS="*:off")
    return env


def compiler(temp: Path, env: dict[str, str]) -> str:
    go = shutil.which("go", path=env["PATH"])
    if go:
        result = subprocess.run([go, "version"], capture_output=True, env=env, cwd=temp, timeout=15)
        match = re.match(rb"go version go(\d+)\.(\d+)\.(\d+)\b", result.stdout)
        if not result.returncode and match and tuple(map(int, match.groups())) >= (1, 26, 10):
            return go
    platform = runtime_bundle.target().replace("x86_64", "amd64")
    digest = GO_HASHES[platform]
    ext = "zip" if os.name == "nt" else "tar.gz"
    archive = temp / f"go{TOOLCHAIN}.{platform}.{ext}"
    print(f"Fetching verified Go {TOOLCHAIN} for this build only.", file=sys.stderr)
    pinned_download.download_release(temp, archive, "https://dl.google.com/go/" + archive.name, digest)
    extract(archive, temp / "go", "go", digest)
    return str(temp / "go" / "bin" / ("go.exe" if os.name == "nt" else "go"))


def build(output: Path, *, source_archive: Path | None = None, check: bool = False,
          all_executors: bool = False) -> None:
    check = check or all_executors
    env = build_environment()
    git = shutil.which("git", path=env["PATH"])
    if not git:
        raise RuntimeError("Git is required to apply the reviewed patches. A verified local bundle also works.")
    lock = runtime_bundle.source_lock()
    if not runtime_bundle.supports_modes(lock):
        raise RuntimeError("Use a complete checkout of the matching release")
    with tempfile.TemporaryDirectory(prefix="harnesslift-build-") as tmp:
        temp = Path(tmp).resolve()
        upstream = temp / "source"
        if source_archive is None:
            source_archive = temp / "upstream.tar.gz"
            url = ("https://codeload.github.com/router-for-me/CLIProxyAPI/tar.gz/refs/tags/v"
                   + runtime_bundle.ORIGIN_VERSION)
            pinned_download.download_release(temp, source_archive, url, SOURCE_SHA256)
        extract(source_archive, upstream, "CLIProxyAPI-" + runtime_bundle.ORIGIN_VERSION, SOURCE_SHA256)
        go = compiler(temp, env)
        for patch in runtime_bundle.PATCHES:
            file = SOURCE / "upstream" / "patches" / patch
            subprocess.run([git, "apply", "--whitespace=error", str(file)],
                           env=env, cwd=upstream, check=True, timeout=60)
        gateway = temp / "gateway"
        gateway.mkdir()
        for filename in lock["files"]:
            if filename.startswith("gateway/"):
                shutil.copyfile(SOURCE / filename, gateway / Path(filename).name)
        if check:
            for file in (SOURCE / "gateway").glob("*_test.go"):
                shutil.copyfile(file, gateway / file.name)
        suffix = ".exe" if os.name == "nt" else ""
        proxy = temp / ("reviewed" + suffix)
        ingress = temp / ("ingress" + suffix)
        for project, binary, target in ((upstream, proxy, "./cmd/server"), (gateway, ingress, ".")):
            build_env = dict(env)
            if project == upstream:
                build_env["CGO_ENABLED"] = "0"
            subprocess.run([go, "build", "-trimpath", "-buildvcs=false", "-ldflags=-s -w", "-mod=readonly", "-o", binary, target],
                           cwd=project, env=build_env, check=True, timeout=2400)
            subprocess.run([go, "mod", "verify"], cwd=project, env=build_env, check=True, timeout=240)
            if check:
                tests = (["./internal/translator/codex/claude", "./sdk/api/handlers/claude",
                          "./internal/runtime/executor/helps"]
                         if project == upstream else ["./..."])
                subprocess.run([go, "test", "-mod=readonly", "-timeout", "180s", *tests],
                               cwd=project, env=build_env, check=True, timeout=1200)
        if check:
            # Match the deployed executors on each platform. Use the separate
            # full run to investigate other upstream providers and races.
            selector = [] if all_executors else ["-run", "^(TestBridge|TestCodex|TestOpenAICompat)"]
            subprocess.run([go, "test", "-mod=readonly", "-timeout", "240s", *selector,
                            "./internal/runtime/executor"], cwd=upstream, env={**env, "CGO_ENABLED": "0"},
                           check=True, timeout=1200)
            subprocess.run([go, "test", "-mod=readonly", "-timeout", "120s", "-run",
                            "^(TestBridge|TestServiceStartModelCatalogUpdatersStartsAntigravity|TestCodexClientModelsResponse)",
                            "./internal/util", "./sdk/api/handlers", "./internal/client/codex/models", "./sdk/cliproxy"], cwd=upstream, env={**env, "CGO_ENABLED": "0"}, check=True, timeout=900)
        subprocess.run([ingress, "--check-origin-identity"], check=True, env=env, cwd=temp, timeout=15)
        if lock != runtime_bundle.source_lock():
            raise RuntimeError("Sources changed during the build. No bundle published.")
        runtime_bundle.pack(proxy, ingress, output)
        print("Verified the reviewed translator and TLS ingress bundle.", file=sys.stderr)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--source-archive", type=Path)
    parser.add_argument("--check", action="store_true", help="Test bridge, Codex, Claude and gateway contracts")
    parser.add_argument("--all-executors", action="store_true", help="Include all third-party executor tests")
    args = parser.parse_args()
    try:
        build(args.output.absolute(), source_archive=args.source_archive, check=args.check, all_executors=args.all_executors)
    except (OSError, RuntimeError, subprocess.SubprocessError, tarfile.TarError, zipfile.BadZipFile) as exc:
        raise SystemExit(f"Reviewed build failed ({type(exc).__name__}): {exc}") from None
