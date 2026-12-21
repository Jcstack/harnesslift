"""Explicit modes for the Claude harness. Never treat a UI mode as a wire effort."""

from __future__ import annotations

from datetime import datetime, timezone
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys


PERSISTENT_MODEL = "gpt-6.3-astra"
BASE_EFFORTS = ("low", "medium", "high", "xhigh", "max")
HEADER = "X-HarnessLift-Persistent"
ULTRA_HEADER = "X-HarnessLift-Ultra"
AUTO_CUTOFF = datetime(2027, 2, 16, 18, tzinfo=timezone.utc)
FLAGS = {"--persistent": "persistent", "--persistence": "persistent", "--ultra": "ultra"}


def extract(arguments: list[str]) -> tuple[str | None, list[str]]:
    """Consume only explicit bridge selectors. Leave normal Claude levels alone."""
    result = []
    choice = None
    fixed = False
    i = 0
    while i < len(arguments):
        arg = arguments[i]
        if arg == "--":
            result.extend(arguments[i:])
            break
        consumed = 1
        mode = FLAGS.get(arg)
        if arg == "--effort" or arg.startswith("--effort="):
            if arg == "--effort":
                if i + 1 >= len(arguments) or arguments[i + 1].startswith("-"):
                    raise ValueError("Missing value after --effort")
                value = arguments[i + 1]
                consumed = 2
            else:
                value = arg.partition("=")[2]
            mode = FLAGS.get("--" + value)
            if mode is None:
                fixed = True
        if mode:
            if choice is not None:
                raise ValueError("Choose a single --persistent or --ultra mode")
            choice = mode
        else:
            result.extend(arguments[i:i + consumed])
        i += consumed
    if choice and fixed:
        raise ValueError("Do not combine a bridge mode with another --effort")
    return choice, result


def check_controls(mode: str, route: str, settings: dict | None, args: list[str]) -> None:
    """Reject conflicting explicit controls before starting a local service."""
    if route != "subscription":
        raise ValueError("Bridge reasoning modes currently require the Codex subscription route")
    custom = settings or {}
    if ("effortLevel" in custom or "ultracode" in custom
            or os.environ.get("CLAUDE_CODE_EFFORT_LEVEL", "").strip()
            or any(k.upper() == "CLAUDE_CODE_EFFORT_LEVEL" for k in custom.get("env", {}))):
        raise ValueError("Remove explicit effortLevel, ultracode or CLAUDE_CODE_EFFORT_LEVEL before selecting a mode")
    before_end = args[:args.index("--")] if "--" in args else args
    if os.environ.get("CLAUDE_CODE_GATEWAY_HINT_HEADERS", "1") != "1":
        raise ValueError("Bridge modes require Claude gateway hint headers")
    if mode == "ultra":
        disabled = any(
            key.upper() in {"CLAUDE_CODE_DISABLE_WORKFLOWS", "CLAUDE_CODE_SIMPLE"}
            and str(value).strip().lower() in {"1", "true", "yes", "on"}
            for source in (os.environ, custom.get("env", {}))
            for key, value in source.items()
        )
        if "--bare" in before_end or custom.get("disableWorkflows") is True or disabled:
            raise ValueError("Ultra requires Claude Code workflows. Use a regular effort when workflows are disabled")
        for i, arg in enumerate(before_end):
            option, equals, value = arg.partition("=")
            if option not in ("--tools", "--disallowedTools", "--disallowed-tools"):
                continue
            if not equals:
                values = []
                for item in before_end[i + 1:]:
                    if item.startswith("-"):
                        break
                    values.append(item)
                value = " ".join(values)
            tools = set(re.split(r"[,\s]+", value))
            if option == "--tools":
                incompatible = "default" not in tools and (
                    "Workflow" not in tools or not tools.intersection({"Agent", "Task"}))
            else:
                incompatible = bool(tools.intersection({"Agent", "Task", "Workflow", "*"}))
            if incompatible:
                raise ValueError("Ultra needs both Agent and Workflow. Use a regular effort with restricted tools")
    elif mode != "persistent":
        raise ValueError("Unknown bridge mode")


def require_client(claude: str) -> None:
    # Use a bounded version query. Do not send a user prompt or inspect login data.
    allowed = ("PATH", "HOME", "USERPROFILE", "SYSTEMROOT", "WINDIR", "PATHEXT", "TEMP",
               "TMP", "TMPDIR", "LANG", "LOCALAPPDATA", "APPDATA")
    environment = {key: os.environ[key] for key in allowed if key in os.environ}
    environment["CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"] = "1"
    try:
        result = subprocess.run([claude, "--version"], stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=environment, timeout=10)
        version = re.match(rb"^(\d+)\.(\d+)\.(\d+)\b", result.stdout)
        if result.returncode or version is None or tuple(int(n) for n in version.groups()) < (2, 1, 316):
            raise ValueError
    except (OSError, ValueError, subprocess.SubprocessError):
        raise RuntimeError("These modes require a verifiable Claude Code version 2.1.316 or newer") from None


def mode_settings(mode: str, model: str, row: dict, settings: dict | None) -> tuple[dict, list[str]]:
    """Compute the local controls from the selected account's catalog row."""
    entries = row.get("supported_reasoning_levels")
    if not isinstance(entries, list):
        raise ValueError("No model reasoning capabilities in this catalog")
    levels = {entry["effort"] for entry in entries if isinstance(entry, dict)
              and isinstance(entry.get("effort"), str)}
    result = dict(settings or {})
    if mode not in levels:
        raise ValueError(f"{model} does not advertise {mode} in this account catalog")
    if mode == "persistent" and model == PERSISTENT_MODEL:
        # Suppress a previously saved workflow toggle. The translator sets
        # the time budget only for main requests, never for a classifier.
        result["ultracode"] = False
        return result, []
    if mode == "ultra":
        base = row.get("multi_agent_reasoning_effort")
        if not isinstance(base, str) or base not in BASE_EFFORTS or base not in levels:
            raise ValueError("Ultra requires a verified multi-agent base effort for the chosen model")
        result["ultracode"] = True
        return result, ["--effort", base]
    raise ValueError(f"Persistent mode is currently verified only for {PERSISTENT_MODEL}")


def require_mode_runtime(root: Path, manifest: dict | None) -> None:
    """Never send mode intent through an older translator or older OAuth proxy."""
    import runtime_bundle
    source = (manifest or {}).get("source")
    if not source or source != runtime_bundle.source_lock() or not runtime_bundle.supports_modes(source):
        raise RuntimeError("Reasoning modes require the current reviewed runtime. See RUNTIME.md")
    marker = root / "origin-version.json"
    try:
        import json
        runtime_bundle.safe_file(marker, limit=2048)
        version = json.loads(marker.read_bytes())
        proxy = root / "bin" / ("cli-proxy-api.exe" if os.name == "nt" else "cli-proxy-api")
        runtime_bundle.safe_file(proxy)
        if (not isinstance(version, dict) or version.get("version") != runtime_bundle.ORIGIN_VERSION
                or version.get("sha256") != runtime_bundle.file_hash(proxy)):
            raise ValueError
    except (OSError, ValueError, RuntimeError):
        raise RuntimeError("Reasoning modes need a verified matching OAuth origin. Upgrade when idle") from None


def require_mode_ingress(root: Path, running: str, selection: tuple[Path, dict, str]) -> None:
    """A translator handoff can retain a listener with older mode checks."""
    if running == selection[2]:
        return
    import runtime_bundle
    _, active, _ = runtime_bundle.installed(root, running)
    if active["binaries"]["ingress"] != selection[1]["binaries"]["ingress"]:
        raise RuntimeError("The running ingress differs from the reviewed mode build. Upgrade when idle")


def apply_headers(environment: dict, mode: str | None, base: str | None = None) -> None:
    """A mode belongs to this launch. Do not inherit a prior launch's marker."""
    headers = [line for line in environment.get("ANTHROPIC_CUSTOM_HEADERS", "").splitlines()
               if line.partition(":")[0].strip().lower() not in (HEADER.lower(), ULTRA_HEADER.lower())]
    if mode == "persistent":
        headers.append(f"{HEADER}: v1-{secrets.token_hex(16)}")
    elif mode == "ultra":
        if base not in BASE_EFFORTS:
            raise ValueError("A verified Ultra base effort is required")
        headers.append(f"{ULTRA_HEADER}: {base}")
    if headers or "ANTHROPIC_CUSTOM_HEADERS" in environment:
        environment["ANTHROPIC_CUSTOM_HEADERS"] = "\n".join(headers)


def auto_review(environment: dict, now: datetime | None = None) -> None:
    """Retain explicit enterprise controls and never synthesize an approval."""
    now = now or datetime.now(timezone.utc)
    if now < AUTO_CUTOFF:
        environment.setdefault("CLAUDE_CODE_AUTO_MODE_SERVER", "0")
    else:
        print("Claude Code client-side auto review has reached its announced cutoff. "
              "Actions requiring server review may prompt or be denied on this route.",
              file=sys.stderr)
