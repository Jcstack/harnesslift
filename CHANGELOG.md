# Changelog

HarnessLift versions describe this wrapper and documentation, independently of the pinned CLIProxyAPI or Claude Code version.

## Unreleased

### 2026-12-21

- Build the reviewed v8.1.33 origin, Messages translator and TLS gateway from
  verified sources. Keep the stock-only option explicit. Pin Claude Code
  2.1.353 in the fixture and refresh the optional hash-locked wheels.
- Support [Persistent and Ultra](REASONING_MODES.md) as launch modes, enforce
  current account capabilities and preserve ordinary effort levels. Reject
  an Ultra request if its effort changes or Agent or Workflow is missing.
  Warn at the announced auto-review cutoff.
- Recognize a rejected Codex login separately from transient 503 errors,
  provide same-owner renewal, serialize managed account transitions, and
  summarize stream failures without raw log data.
- Rebuild launch settings once if a cold origin adds models before
  publication. Recheck the service, registered owner and chosen model.
  Keep all model requests outside the preparation retry.
- Verify Windows ingress listeners with the native TCP table, report
  [per-hop failures](OPERATIONS.md#local-transport-failures) and check
  background replies and cache keys after replacing a translator.
- Validate a bounded strict-tool subset, preserve deferred tool identity and
  retry advice, and block unsafe calls. Partial tool effects are never a
  reason to start an autonomous bridge retry.
- Publish compatible controllers by selector, add cooperative quota handoff,
  opt-in pinned usage proxy checks, Linux user login support and Windows
  network diagnostics. First migration still requires an idle installation.
- Add seven offline coding tasks and a [per-item acceptance ledger](PLAN_COVERAGE.md).
  [Rollback and session impact](RUNTIME.md#upgrade-and-rollback) depend on
  whether the change affects a controller, translator or listener.

### Earlier changes


- Retry a pinned release download once through GitHub's official asset API
  after HTTP 502/503/504 or a typed network timeout. Use no account credentials,
  enforce HTTPS and a byte limit, and verify the original SHA-256 before
  replacing a cached archive.
  Share the transport with optional desktop bootstrap while retaining its
  stricter archive bound and unchanged executable and window safety checks.
  Include the helper in new immutable MCP source snapshots, preserve complete
  historical snapshots and refuse missing known imported dependencies.
- Add bounded upstream-request trace reporting and credential-free
  mixed-generation/TLS controls. Discard selection metadata, withhold ambiguous
  log-tag associations and distinguish the outer response trace from the inner
  request. Retain header-failure details separately without counting their
  omissions twice. The reviewed source profile includes the observer; existing
  installations require a separately verified managed update.
- Defer empty Responses text starts and empty deltas before native Claude
  delivery, keeping native retry and whole-message fallback available. Preserve
  valid early URL annotations and expose a fixed upstream text-state category
  in the optional observer. Retain the previous stop boundary after unmapped
  native output items; no gateway replay policy is added.
- Default new Codex-backed launches to Claude Code's client-side auto classifier
  using the documented route setting. Preserve operator overrides and permission
  rules; do not claim Anthropic server safeguard results or free eligibility.
- Classify native mid-response notices using fixed metadata categories without
  inventing an HTTP status or returning error text.
- Include observer-only stream endings in the read-only cross-layer timing
  report, even when no separate error log was written. Label the evidence
  source, omit explicit observer cancellations and preserve ambiguous matches.
- Extend credential-free POSIX cancellation acceptance to interrupted file
  tools in the same interactive client. Check retained successful results,
  one effect per target and independent work at two byte-identical client
  paths. Existing user homes and provider-hosted actions remain separate gates.
- Add a source-locked Claude Messages error compatibility patch: preserve the
  status-derived native category for foreign `server_error` and
  `service_unavailable_error` names. This enables the tested Claude client's
  native recovery after opaque-signature stream failures without adding
  gateway replay. Include credential-free baseline/candidate, tool-safety,
  interactive and delayed-reasoning gates. See [STREAMING.md](STREAMING.md#native-claude-error-compatibility-2026-11-07)
  for the verified boundary and remaining limitations.

## v0.1.0-preview.1 — 2026-11-06

First public preview under the HarnessLift name. The project was previously `claude-codex-http-bridge`; Git history and existing compatibility documentation are retained.

- Add the `harnesslift` entry point on POSIX and Windows alongside the compatible `claude-codex` command. Both use the same private installation, account selection, and runtime settings.
- Check both command names for conflicts before installation writes. Preserve exact managed legacy wrappers and the existing Windows wrapper upgrade path.
- Show the selected entry point in newly installed POSIX tmux wrappers, preserving exit status and automatic-rename cleanup.
- Introduce an English project overview, preserve the detailed guide in `USAGE.md`, and add original visual assets, a synthetic client walkthrough, contribution guidance, and privacy-conscious issue templates.
- Update canonical GitHub links and check both installed command names in Linux/Windows installation CI.

This release does not update an existing installation automatically, migrate credentials, restart services, or resolve upstream stream interruptions. Controller source installation is still not an atomic live update. Stream-recovery prototypes remain experimental and are not distributed as a production runtime. See [STREAMING.md](STREAMING.md), [RUNTIME.md](RUNTIME.md), and [PLAN.md](PLAN.md).

The installer continues to download the pinned upstream CLIProxyAPI v8.0.46 archive, verify its SHA-256, and retain its license. Reviewed runtime extensions require separate setup. Optional native tools are also installed separately. No model credentials, provider binaries, user transcripts, or runtime logs are included in this release.
