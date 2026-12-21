# Independent Codex accounts

Claude Code remains the harness. Account selection changes the credential used
by its existing local HTTP gateway. It does not start a Codex agent, replace
Claude's conversation, or change the native Codex CLI/app login.

## Renew the current login

If a managed request reports that its Codex grant has been rejected, finish any
active work. On an installed current controller with the original service
running, use the following commands.

```text
harnesslift diagnostics --summary --hours 1
harnesslift account status
harnesslift account reauth
harnesslift account list
```

`account status` reads only the existing loopback owner's registration and
pending-transaction indicators. It makes no model request, browser login or
service start. `login_rejected` indicates a specific local authorization
failure. `quota_limited` and `unavailable` lead to different diagnostics.
`locally_active` cannot establish upstream access. The JSON report omits
filenames, account aliases, error strings and identity fields.

On a legacy installation that lacks these commands, you can use a trusted
checkout for just this operation while the existing service stays running.
In a POSIX shell, set the installation root for the command only.

```bash
CLAUDE_CODEX_BRIDGE_HOME=/path/to/existing-install python3 -E -s -B launcher.py account status
CLAUDE_CODEX_BRIDGE_HOME=/path/to/existing-install python3 -E -s -B launcher.py account reauth
```

Use the same command prefix for `account recover` if a checkpoint needs
reconciliation. This does not install new source or enable reasoning modes.

Complete the browser flow for the **same user and workspace**. The controller
verifies a single active credential before and after the browser step. It
refuses a different identity, a concurrent credential change, an active managed
request or a pending account transaction. It updates only the selected file
through the verified local management listener and checks the resulting grant.
It does not import native Codex tokens, switch to a different account or
restart a service. The active-request check is a snapshot. Avoid concurrent
requests, including direct legacy traffic, until renewal finishes.

A callback confirms receipt only. Wait for controller verification. If local
publication is ambiguous, a private checkpoint is retained. Inspect the
selected account and run `harnesslift account recover` before another attempt.
Do not paste the browser URL, callback, credential or private record into logs
or issue reports. Claude Code's own `/login` manages another login.

## Switch an already-running bridge

On the reviewed ingress an account change takes the account lock, pauses new
managed admissions, verifies that the origin and backend counters are idle,
and reconciles the catalog before reopening. Existing work must finish first.
A pending journal or hold after a crash requires `account recover`. A legacy
ingress cannot acknowledge this hold. Migrate while idle before switching.
Finish direct legacy clients separately. A startup picker and its context
settings can still be stale after a switch. Relaunch to refresh them.


These commands work in macOS/Linux terminals and native Windows PowerShell:

```text
claude-codex account login work
claude-codex account check work
claude-codex account use work
claude-codex account list
```

Choose the other ChatGPT account in the browser. `login` only stages its
credentials privately; current requests keep their original account. `check`
uses a disposable private validator for staged/inactive credentials and a small
synthetic inference request. Checking the already-selected account reuses its
existing route so there is no second refresh owner for those credentials.
An installed inactive account also retains its original refresh owner:
CLIProxyAPI continues refreshing disabled credentials. Its validator receives
only an access-token snapshot, with outer and nested refresh grants excluded,
and cannot write changed credentials back. Only a new, uninstalled staged grant
can refresh inside the validator. An expired/revoked access snapshot can fail
validation; it is not repaired by racing another refresh owner.
`use` repeats that check if no recent successful check exists. It enables and
publishes the validated target before disabling other Codex credentials.
It never deletes credentials, stops a proxy, or restarts a Claude process.

The selection applies to all sessions sharing this bridge, including older
sessions still connected directly to its original localhost port. Already
admitted generation streams finish using their old account; subsequent
requests use the selected account. An already-open native Realtime/WebSocket
connection retains its upstream account until that connection ends.

To return to an old account, run `account list` and pass its retained alias to
`account use`. Aliases generated for older installations contain a truncated
SHA-256 identity, never an email address. A failed switch restores the previous
enabled/disabled selection. If that restoration is interrupted or fails, the
private transaction journal remains; run:

```text
claude-codex account recover
```

Earlier validators could rotate an inactive record's refresh token. Recovery
support for those private refresh checkpoints remains: an alias with a pending
checkpoint is blocked until `account recover` succeeds. Recovery preserves
enabled/disabled selection and refuses to overwrite a newer generation. New
installed-account checks avoid this competing refresh path entirely. Checks,
switches and recovery share the same local lock.

## Security and quota

Authorization uses PKCE, a random callback state, a loopback-only
`127.0.0.1:1455` listener, and fixed OpenAI authorization/token endpoints. An
occupied callback port is not killed. Tokens and callback URLs are not printed.
New credentials stay under the private installation directory, outside the
source repository. On Unix, directories use 0700 and credential files use 0600;
Windows uses the installation's restricted NTFS ACLs. The source allowlist does
not admit runtime account data. `codex-login` uses this same login flow for the
first account; with existing credentials it stages a new alias and preserves
the current selection.

Account identities include the user as well as the workspace, so different
people in the same organization cannot share an alias or a quota cache.
Quota caching follows exactly one enabled bridge account. Disabled backups do
not make it ambiguous. A cached result from a different account is rejected.
When native Codex uses the same account, its `account/rateLimits/read` RPC is
available. Otherwise the helper reads the selected account's fixed ChatGPT
usage endpoint directly over verified HTTPS, without ambient proxies or
redirects. It does not overwrite native Codex auth to make the accounts match.
Only actual five-hour/weekly windows are shown; missing windows are not
invented. The cache stores reported percentages, reset times and an account
fingerprint, never a token or the raw usage response.

Prompt caches may need to warm again. Model access, available quota and
service latency depend on the selected account and upstream. Existing Claude
startup model/context settings are unchanged; account switching cannot add a
model entitlement or change those startup settings. Long-lived native
connections, every possible encrypted native item, and every future upstream
protocol are not certified by the handoff tests.

The managed translator's model list is a snapshot taken when its backend
generation starts. During `account use`, the launcher checks that exactly one
selected account owns the corresponding local proxy registration and compares
its registered model IDs with the proxy's available model metadata. In the
pinned proxy source, subscription IDs may come from a plan-based catalog rather
than a live OpenAI entitlement query. The check does not establish account
access to each listed model or independently verify context and effort limits.
The installed controller compares the fingerprint of eligible model IDs,
context windows, effort levels, input modalities, the search flag and the
effective compact window. When that snapshot differs, it prepares and checks a
replacement backend, verifies the snapshot again before publication, and keeps
the existing TLS ingress and admitted streams. New managed launches also check
their prepared context and compact windows against the selected snapshot. The
generated backend model rows still do not encode input modalities; detecting a change does
not by itself update an existing client's capability display or establish image
support on the new account. The snapshot covers the fields listed above, not
unknown metadata that a future provider version may introduce.
Account changes and managed launcher preparation use the same
local lock. Failed reconciliation restores the previous selection and attempts
to restore its catalog; an unverified recovery leaves the private journal for
`account recover`.

This is not an atomic switch for every request: a new request can arrive after
the credential selection changes but before a different backend catalog is
published. Also, a running Claude process retains the model-picker and context
settings loaded at its startup; synchronizing the backend cannot rewrite those
settings. Client preparation reads the eligible catalog in the selected
account's local proxy registration at that moment; a later switch can still
occur before or during the client's lifetime. Model IDs without sufficient
metadata are excluded. Neither eligibility nor account-specific capability
metadata beyond what the local service reports is independently certified.
Claude Code's documented [gateway model discovery](https://code.claude.com/docs/en/llm-gateway-protocol#model-discovery)
runs at startup, and a `modelPicker` with `replaceBuiltInOptions` hides its
discovered rows. Turning that flag on alone therefore does not refresh the
picker of an existing session.

## Verification

The credential-free account tests cover isolated OAuth staging, callback state,
private files, alias traversal, rollback ordering, disabled backups, stale quota
caches, and fixed-host usage requests. The pinned upstream test
`tests/auth_handoff_fixture.go` verifies that disabling an account does not call
its execution-session closer, mutate an admitted request's credential snapshot,
cancel its context, or re-enable it when an old stream finishes.

An isolated local endpoint also exercises unchanged catalogs, changes to only
input modalities or the effective compact window, a catalog changing during
preparation, rollback, and a stream spanning several backend handoffs. The
account lock is exercised concurrently. These use synthetic accounts and a fake
provider; they do not establish atomic admission during a live account switch,
new-account image support, or dynamic updates to an existing Claude model picker.

A local account handoff also completed while a synthetic generation stream was
still running. That stream spanned the switch and finished cleanly after about
70 seconds. Origin PID/port, managed TLS state and native Codex auth remained
unchanged. New-account inference, tool-result continuation and replay of two
native hosted-search state items passed. Separate encrypted reasoning blocks
were not observed in those trials; their cross-account replay is unverified.
These live checks used synthetic content. Account files, response bodies and
private logs are not published, and CI receives no real account credentials.

A later live check of the retained inactive account completed inference in
3.354 seconds with no outer or nested refresh grant supplied to its validator.
The currently selected account and origin service stayed unchanged. The
access-only rule follows the pinned upstream's
[disabled-credential refresh tests](https://github.com/router-for-me/CLIProxyAPI/blob/9717e325ba6ab2c7483ea93ccb5f2047eb2e7dd5/sdk/cliproxy/auth/conductor_refresh_disabled_test.go),
not an assumption that disabled credentials cannot refresh.
