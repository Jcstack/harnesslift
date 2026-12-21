# Reviewed runtime rollout

**2026-12-21 profile** — [Build, migrate and roll back](#build-and-install)
with the pinned v8.1.33 source and versioned controllers. The dated operator
records below describe earlier installations. They establish only the version
and scope named in each record.

The launcher can keep a fixed, authenticated TLS endpoint for new Claude Code
sessions while replacing translator processes behind it. Existing sessions on
the original direct service keep their listener and tasks. The original service
also supplies the authenticated Codex model route; neither OAuth nor an OpenAI
project key is copied into the new translator.

```text
Claude Code -> stable TLS ingress -> reviewed translator
                         ^                  |
                         |-- TLS origin guard
                                  |
                          existing Codex HTTP service -> OpenAI
```

The extra localhost hops are a migration arrangement. They do not start another
agent or change which application owns permissions, tools and conversation.
Only `/v1/messages` and `/v1/messages/count_tokens` use the compatibility
translator. Native Responses, model discovery, image/media and other `/v1/`
routes pass through the guarded origin with their bytes intact. This preserves
the origin's API surface; it does not establish model/account entitlement to
every hosted tool. Native requests participate in the active-request stop guard.
Retiring the original service requires its dependent sessions to finish. Moving
an already-running client from its old endpoint is not implemented by editing
its environment or settings files.

New managed ingress and translator processes, including TLS initialization,
receive a small system-environment allowlist rather than inheriting every shell
variable. Unrelated API keys, tokens and proxy credentials are not passed to
these loopback-only processes; explicit system CA-file and CA-directory paths
are retained. This does not sandbox them from files accessible to the user, and
does not change the environment of Claude Code, the original origin or any
already-running process.

On 2026-11-02, after the [three-platform candidate gate](https://github.com/Jcstack/harnesslift/actions/runs/41352045323)
passed, the installed helper was updated and the managed translator was
replaced through the rolling reload. The selected account, original service,
TLS ingress and selected binary bundle retained their identities; one old
stream was still draining when the reload returned. The new translator has the
restricted environment. After the old stream ended, its idle generation was
retired under the service lock; the current generation stayed unchanged. The
existing TLS ingress and original service were not restarted, so their earlier
process environments are unaffected. Historical
sessions connected directly to the original service also remain on its older
translator, outside the new incomplete-tool guard.

Later on 2026-11-02, the [credential-free three-platform candidate gate](https://github.com/Jcstack/harnesslift/actions/runs/41425623062)
passed for the effort-rejection guard and mid-conversation effort mapping. Its
source-locked macOS ARM64 bundle was verified and selected using `bridge upgrade`.
The original account, origin process, managed TLS port, and ingress were not
replaced; the selected backend executable and both local model-list routes were
checked afterward. The status snapshots immediately before and after the change
showed no active managed request; they do not prove the state at every instant.
No model inference was run as part of this activation. Legacy sessions connected
directly to the original endpoint do not receive these managed-runtime patches.
The separate experimental system-message fidelity patch was not selected.

On 2026-11-07 the [Claude error compatibility patch](upstream/patches/claude-error-compat.patch)
was selected for the managed translator after its
[three-platform native-client recovery gate](https://github.com/Jcstack/harnesslift/actions/runs/42268092997)
passed. It restores native error categories for two foreign server-error
names, allowing the tested Claude client to make its own retry decision. No
gateway replay loop was enabled. An installed-source overlay, 68 checks and
persistent-client handoff passed locally before upgrade. Original state/process,
ingress process/port, client key and account were preserved. A short synthetic
subscription control through the installed endpoint completed as nonstream
JSON with the expected marker, `end_turn` and a completion observation. New
managed requests receive the patch; already admitted requests and direct legacy
sessions retain their original translator. The physical upstream failure and
broader unattended-recovery limits remain open; see [STREAMING.md](STREAMING.md#native-claude-error-compatibility-2026-11-07).

The separate [retry-advice candidate](upstream/patches/retry-advice-candidate.patch)
is intentionally excluded from `runtime_bundle.PATCHES`. Two-hop negative
controls show that an old credential owner discards retry advice before an
upgraded outer translator can preserve it. Its test workflow builds disposable
binaries only; it does not create an installable bundle or migrate live OAuth
ownership. That retry-advice candidate does not change the selected profile or
the running credential owner.

The source profile now additionally includes
[HTTP call/decoder phase observation](upstream/patches/codex-http-observation.patch),
using the same finite diagnostic opt-in. It changes metadata only and remains
separate from the excluded retry-advice candidate. After its
[dedicated three-platform run](https://github.com/Jcstack/harnesslift/actions/runs/42336373490),
all eleven [source/install jobs](https://github.com/Jcstack/harnesslift/actions/runs/42336315848),
source reconstruction and installed-source handoff checks passed, the observer
was selected on the local Mac through a draining backend upgrade. Origin and
ingress processes, port, key and selected account were preserved. The installed
diagnostic/controller files match the tested overlay, and a short subscription
control produced the new phase records and a complete response. No original
credential-owner or ingress migration was performed. [Limits and evidence](STREAMING.md#http-request-phases-2026-11-07).

The source profile also includes the [empty-text boundary patch](upstream/patches/empty-text-boundary.patch).
It preserves native recovery before actual answer text, whole-message fallback
and early citations, while adding fixed upstream text-state metadata. Unmapped
native output retains the previous stop boundary. Linux/macOS recovery and a
focused Windows run passed, together with all eleven implementation source/install
jobs. The first Windows run failed during TLS bootstrap before handoff; the
later pass does not establish why. Independent private/unsafe TLS controls
passed on all three platforms without weakening ACL checks.

On 2026-11-08, a 130-check installed-source overlay with one optional skip and
an owned persistent-client handoff passed before the source-locked bundle was
selected through the managed upgrade. Only the compatible bundle controller,
read-only diagnostics and cached source lock were updated. Original
state/process, TLS ingress identity/port, frontend key and account remained
unchanged. A short real subscription stream returned its exact synthetic marker
and native stop events. New managed requests receive the patch; admitted old
requests and direct legacy clients retain their original translator. This does
not add gateway replay, migrate the credential owner or establish complete
live-installer atomicity.
[Scope and recovery boundaries](STREAMING.md#empty-text-and-native-recovery-2026-11-07).

The reviewed source profile includes a bounded immediate-upstream request-link
observer and read-only reporting. It discards the trace's credential-selection
prefix and labels a unique short-log-tag match as a candidate association.
It never authorizes retry or account changes. Three-platform mixed-generation,
TLS, native-recovery and persistent-client draining checks passed, followed by
all eleven source/install jobs. The source-locked managed backend and bounded
reporting were selected locally on 2026-11-08, preserving the original service,
ingress, key and account. A short real subscription stream and private-ID
redaction checks passed. This does not establish the historical failure's
physical cause or enable gateway replay.
[Evidence and boundaries](STREAMING.md#candidate-upstream-request-links-2026-11-08).

An isolated Claude Code 2.1.316 probe found a possible future migration path:
when its user settings file changed, an ordinary long-running client completed
an already-started fake HTTP stream, then used a new authenticated fake HTTPS
gateway on the next turn with its earlier conversation intact. Adding the
temporary CA in the changed settings worked in this native-client sample; a
negative case without that CA did not reach the HTTPS server. A higher-priority
`--settings` environment kept the original route, changing the `--settings`
file itself did not change it, and `--restricted` ignored user settings. The
probe uses only synthetic credentials, a disposable CA and local endpoints;
it does not establish cross-platform or live-session migration by itself.

In particular, user settings are shared by multiple sessions, `ConfigChange`
hooks may block an edit, and removing an environment key does not clear it from
a running client. A safe implementation still needs per-session scope, an
authenticated and verified target, atomic update and rollback, in-flight and
background-task checks, and validation against the actual settings precedence.
No live user's settings were changed to run this probe. [Claude settings and
reload](https://code.claude.com/docs/en/settings#when-edits-take-effect),
[environment updates](https://code.claude.com/docs/en/env-vars#set-variables-in-settings-files),
and [configuration hooks](https://code.claude.com/docs/en/hooks#configchange).

Claude's built-in [gateway model discovery](https://code.claude.com/docs/en/llm-gateway-protocol#model-discovery)
is also a startup snapshot: it filters model IDs without `claude` or
`anthropic`, and a replacing `modelPicker` hides discovered rows. It therefore
cannot on its own keep existing GPT model pickers current. This launcher builds
its picker from the selected account's discovered catalog at session launch;
updating existing sessions safely remains open.

A separate [POSIX interactive fixture](tests/probe_picker_reload.py) reopens
`/model` in the same Claude Code 2.1.316 process after adding a synthetic model.
The new row appears when the picker comes from the disposable user settings,
but not when its source is the changed `--settings` file used at startup. This
suggests a future per-session settings design, but a shared user settings file
would affect other sessions, including plain Claude. Preserving the user's
plugins, hooks, trust decisions, session history and private configuration in
an isolated per-session design remains unverified. Moreover, Claude documents
[`modelSettings` as startup-only](https://code.claude.com/docs/en/settings#when-edits-take-effect):
adding a picker row alone does not safely update that model's configured
compaction window. The fixture does not cover the Windows interactive console.

The pinned origin's [internal execution API](https://github.com/router-for-me/CLIProxyAPI/blob/9717e325ba6ab2c7483ea93ccb5f2047eb2e7dd5/sdk/api/handlers/model_execution.go)
accepts a specific `AuthID` for both stream and non-stream calls. Its own
credential-free tests verify propagation in both modes and, for non-stream
execution, selection of the requested active credential without falling back
when an ID is missing or disabled. Those targeted tests also passed against a
clean copy of the pinned source. A separate synthetic manager test establishes
an old account's session affinity, then verifies that an explicit streaming
pin selects the other active account despite lower priority. Missing or
disabled pins and a synthetic rate limit with retries do not fall back to a
different account in that test. These are internal Go interfaces, not a
verified client-controlled HTTP route or an implemented account handoff.
Turning on two credentials in the existing origin could change selection for
direct sessions, and duplicating a rotating refresh token across processes is
unsafe. Any use of pinned dispatch still needs authenticated scope, account
and model-catalog consistency, single-owner refresh, streaming/cancellation,
crash recovery, cache isolation and a safe migration for the existing origin.

## Build and install

### Current source profile

A normal `./install.sh` or `py -3 install.py` builds this profile. To run
the contract checks first, use a fresh, private output directory.

```text
python build_runtime.py --output runtime-bundle --check
python install.py --runtime-bundle runtime-bundle
harnesslift bridge status
harnesslift models
```

Use `python3` or `py -3` where appropriate. A first login uses
`harnesslift codex-login`. Consult [the mode guide](REASONING_MODES.md)
before using `--persistent` or `--ultra`.

[CLIProxyAPI v8.1.33](https://github.com/router-for-me/CLIProxyAPI/tree/eaa493953b0e41801e6db03d7deda2367e3f0bab)
is pinned to commit `eaa493953b0e41801e6db03d7deda2367e3f0bab`.
[build_runtime.py](build_runtime.py) checks the tag tarball's SHA-256 before
extracting regular files into a private directory. It needs Git and Go 1.26.10+
or downloads a hash-pinned Go 1.27.5 from the official distribution for this
build. macOS needs the Command Line Tools. Go modules come from the public
Go module proxy or an existing cache. Both builds use read-only module files
and run `go mod verify`. The [upstream MIT notice](upstream/CLIProxyAPI-LICENSE)
ships with the installation.

The reviewed source lock covers four patches and the gateway sources.

| Component | Contract |
| --- | --- |
| [Messages](upstream/patches/v8.1.33-messages.patch) | Deferred definitions, model-visible names, search and citation replay, strict tool validation, stream boundaries |
| [Executors](upstream/patches/v8.1.33-executor.patch) | Loopback TLS, effort, compaction, stream and request observations, retry advice and error fidelity |
| [Modes](upstream/patches/v8.1.33-modes.patch) | Main-turn Persistent conversion and isolation tests |
| [Handlers](upstream/patches/v8.1.33-handlers.patch) | Auth rejection, cancellation, request scope and unused provider checks |
| [Ingress](gateway/) | Model and modality admission, account holds, process identity, backend switch and drain |

`--check` covers the relevant Claude, Codex, OpenAI-compatible, gateway and
helper packages. Add `--all-executors` for every executor, including unrelated
third-party providers. [The current CI workflow](.github/workflows/candidate-proxy.yml)
builds from source and uses [disposable two-hop fixtures](tests/reviewed_install.py).
Earlier patch series and explicitly historical workflows reproduce older
experiments. Applying them on top of this stack would change the source lock.

- `--source-archive PATH` accepts the pinned tag tarball. The module cache and
  compiler are still required for a fully offline build.
- `--runtime-bundle PATH` selects a trusted local build. The manifest checks
  platform, source digests and both binary hashes. It cannot authenticate
  the builder. Never pack arbitrary executables as reviewed code.
- By default the same reviewed proxy runs as origin and translator.
  `--archive PATH` selects the matching, checksum-verified stock origin
  explicitly. Direct calls to that origin lack the added guards.
  `--upstream-only` opts out of the managed runtime and its two mode flags.
  An existing managed selection cannot be silently downgraded.

### Upgrade and rollback

A full install replaces the origin executable and bootstraps versioned
controllers. Finish foreground sessions, resumable jobs still running,
background tasks and direct clients. Stop each running service using
`harnesslift bridge stop` and, if in use, `harnesslift api bridge stop`.
Do not delete state files to bypass an idle check. A public Git push never
updates a private installation. The first migration and changes to the
bootstrap, module layout, origin or listener require this idle procedure.

```text
python install.py --controllers-only
python install.py --rollback-controller
```

These are **alternative** operations on a versioned install. Specify the
original `--root` for a custom installation. The bootstrap loads one verified
source archive into each interpreter. Late imports in that interpreter use
the same bytes. Publication checks the bootstrap, entry points, file set and
runtime source lock under the service and account locks. One atomic selector
records the current and previous generations. The installer keeps at most
eight verified archives of up to 4 MiB each, retaining both selected entries.
It refuses to retire unverifiable content. Already-running processes
keep their loaded bytes for late imports. Controller rollback changes neither listener nor
account. The first cold install also modifies wrappers and binaries and
restores owned files on handled failures. It cannot guarantee atomic recovery
of every file after abrupt power loss. Keep a private backup before migration.

A compatible `harnesslift bridge upgrade BUNDLE` switches the translator behind
the existing ingress. It does not replace the origin, listener, Python loader
or account grant. Verify `harnesslift bridge status` before and after.

A previously selected bundle remains usable when launcher source is updated:
its private selection must still match the entire immutable manifest and both
binary hashes. This does not admit an old or unknown bundle as a new upgrade.
New activation always requires the current reviewed source lock. Changing a
selected manifest, even to the new source hash, fails its recorded identity.

`claude-codex bridge rollback` selects the most recently recorded previous
installed bundle and uses the normal managed-backend handoff. The previous
bundle's private manifest identity, platform and binary hashes are verified
again; it may have a different source lock because it was selected before a
launcher update. The command does not install an arbitrary old bundle. The
current source lock remains in place for future upgrades. A second rollback
switches back to the version replaced by the first, provided the recorded
identity and files still validate. Reverting a runtime also reverts its fixes.

New distinct upgrades record the former selection before publishing a new
backend. First-time installs have no prior runtime; installations upgraded
before this history mechanism was added do not automatically acquire one.
History is private, contains only bundle identities, and is bound to the
current selection. A missing, inconsistent or modified history or bundle
fails closed. A handled prepublication failure restores the selection and
history without overwriting a concurrent different writer. An abrupt process
or computer failure between file updates can leave a mismatch requiring
inspection; this is not a crash-atomic multi-file transaction.

A credential-free [rollback probe](tests/probe_runtime_rollback.py) uses real
gateway/translator binaries, a fake origin, and the same isolated Claude Code
process across a rollback. It checks an old in-flight stream, new requests,
stable TLS identity, a changed source lock, and a synthetic retirement failure
after publication. It does not establish every plugin's behavior, real model
acceptance, or real provider cache reuse after a rollback.

Once installed, ordinary new `claude-codex` launches use the managed endpoint.
The model catalog and HUD still come from the authenticated subscription route.
No OpenAI API project route is enabled. `claude-codex bridge reload` starts and
checks a replacement, atomically changes new-request routing, and stops retired
backends only after their admitted request count reaches zero. A request is never
replayed after partial output. Replacement failure restores the previous
manifest and state. Pending drain work can be completed by another reload.
On a handled `bridge upgrade` failure, the runtime selection is also restored
if it still names the candidate; a concurrent different selection is never
overwritten. A process crash or power loss during selection and publication is
not covered by this in-process rollback.

`bridge stop` refuses while managed requests are active. As with the original
service, wait for background tasks before stopping; a task can be between model
requests even when the instantaneous request count is zero.

The reviewed stack also includes [native V2 compaction](NATIVE_COMPACTION.md).
Enable it per launch with `--native-compaction`; older selected bundles remain
usable but cannot accept that option without the reviewed patch. Replay uses
the stable private origin-guard key, preserving signed state across translator
replacement without copying rotating OAuth credentials.

An experimental candidate adds a reviewed upstream gateway MCP-name backport
and an instance-prefix follow-up, described in [the community
review](COMMUNITY_REVIEW.md#follow-up-review-v8051-and-gateway-tool-names-2026-11-02).
These patches change some names seen by the model and can invalidate a cached
prefix in an existing conversation. A synthetic old-to-new tool loop preserves
the selected tool and result; it does not prove every live plugin or transcript
can be switched without impact. Those optional patches are not in the packaged
safety candidate. Building a candidate does not replace the running translator,
origin or ingress.

## Native URL citations

The [URL annotation patch](upstream/patches/url-citations.patch) maps OpenAI
`url_citation` annotations into Claude text citations, including incremental
`citations_delta` events. It preserves the answer text, URL, title and native
offsets. Repeated annotation/part/item/terminal events are deduplicated; a
non-streaming response and a real Claude resume are also covered by the fixture.

`encrypted_index` carries a namespaced bridge continuation envelope, not an
Anthropic encrypted index. It includes the native annotation and an already
emitted text-prefix hash. The request translator restores annotations only in
assistant text with matching prefix, URL and title; edited or merged text does
not receive stale offsets. This hash checks consistency, not authenticity.
Envelopes are bounded to 64 KiB per annotation. The citation-count bound is
1,024 per streaming response, or per text part in a non-streaming response.

OpenAI's [URL annotation](https://developers.openai.com/api/docs/guides/tools-web-search#output-and-citations)
locates a citation in generated output; it does not supply a quoted source
excerpt. The [Claude citation format](https://platform.claude.com/docs/en/agents-and-tools/tool-use/web-search-tool#citations)
also has `cited_text`, which this bridge leaves empty. Link display and replay
must not be described as verified quotation accuracy. File/container citations,
commentary annotations and complete native citation UI equivalence remain open.

## Local identity and credentials

The ingress binds only `127.0.0.1`. It generates a private local CA and a server
certificate limited to loopback. Claude trusts this CA through the documented
[`NODE_EXTRA_CA_CERTS` setting](https://code.claude.com/docs/en/network-config#custom-ca-certificates),
preserving any existing extra CA file. The CA is not added to the operating
system trust store. A fixed TLS identity prevents a different local listener
from receiving a client's bearer key after reclaiming the port. Leaf renewal
keeps the CA and running endpoint; the server retains the last valid key pair
while two certificate files are being replaced.

The translator trusts this CA only for one exact HTTPS loopback authority and
does not follow its redirects. Public-provider TLS roots and certificate
verification remain enabled. The origin guard uses a separate local key and
checks the legacy listener PID after connecting, before sending the legacy key.
Frontend credentials cannot use the guard route, and neither route exposes the
upstream management API.

The selected runtime also contains an ingress that checks the original
process's creation time and executable identity before each new origin
connection receives any HTTP bytes. The controller writes a private,
generation-scoped identity record before publishing the unchanged origin
manifest, so an old ingress can continue to use that manifest. A macOS build
without cgo refuses the identity-capable configuration instead of silently
skipping the check. Existing ingresses keep their original behavior until the
ingress process itself is replaced; updating the controller or translator
alone does not enable this protection. The installed Mac is still running its
earlier ingress, so that ingress does not yet perform the creation-identity
check. The selected runtime passed a [three-platform candidate gate](https://github.com/Jcstack/harnesslift/actions/runs/41445355599)
with isolated synthetic recovery and stream tests, not an actual machine reboot
or PID reuse.
Process and listener checks narrow risk but are not a proof against every
same-user race or socket inheritance scenario.

Runtime keys, certificates, configs and logs stay under the private installation
root, with POSIX private modes or current-user NTFS ACLs. Per-launch settings
carry the gateway and CA configuration so detached sessions can load them;
the user's global settings are not rewritten. The separate compatibility
translator has no OAuth files. Its retries are disabled because the existing
Codex service handles upstream retries. Its transient-error cooldown is disabled
so a recovered localhost fault does not create another minute of 503 responses;
quota/429 behavior is retained.

Proxy processes start in their own private runtime directories so they do not
automatically load a user's project `.env`. Claude Code still starts in the
requested project. Background fixtures use a separate `CLAUDE_CONFIG_DIR`
[supervisor instance](https://code.claude.com/docs/en/agent-view#where-state-is-stored).
The installation suite starts its own supervisor with a deliberately wrong
gateway, then dispatches with the private per-session profile. A real Claude
client must reach the fake origin with the second prompt and record its
assistant reply in that specific session. A ready status or an unrelated
request alone cannot pass the check. See the
[Windows test controls](OPERATIONS.md#windows-test-controls).

## Acceptance scope

The credential-free full-path probe verifies stable TLS routing, old-stream
drain, startup rollback, active-stop refusal, PID rejection before credentials,
immediate recovery after a restored origin, and two turns in the same real
Claude process separated by a backend reload. It uses a disposable fake model
and configuration. Live subscription checks and native Windows execution are
reported separately in [OPERATIONS.md](OPERATIONS.md).

This arrangement does not by itself repair upstream TLS failures, make every
cache lookup hit, change an existing client's startup compaction setting, or
certify every Claude plugin. Those require their own measured checks.

## Pinned installer download fallback

Two native Windows installation attempts at the same runtime revision stopped
with HTTP 504 while downloading the pinned upstream release. The offline tests
passed before that boundary; installation, ACL and wrapper checks had not run.
These are installer download failures, not Codex inference failures.

The installer now permits one alternate request after HTTP 502, 503 or 504
or a typed connection/read timeout,
using GitHub's documented [release asset API](https://docs.github.com/en/rest/releases/assets#get-a-release-asset)
with `Accept: application/octet-stream`. The version-specific asset IDs were
checked against the official release metadata and existing digest pins. Both
requests use the same immutable SHA-256 requirement. The fallback does not use
GitHub, Codex or model credentials, an ambient global authentication/cookie
handler, or a third-party mirror. Configured network proxies remain effective.

A fresh verifying TLS context suppresses TLS key logging. Redirects must retain
HTTPS without embedded user credentials, and each download is capped at 128 MiB.
Changed or oversized bytes never replace the cache; temporary files are removed.
Authentication/rate-limit refusals, other HTTP statuses, TLS failures and
unclassified transport errors do not trigger this alternate request. A timeout
is recognized by its exception type, including urllib's typed cause, rather
than its message. A timeout on the alternate request never triggers another
attempt. A cached valid archive or the existing
`--archive` option does not require a network request.

Synthetic controls cover those boundaries and unchanged pins. One real public
Windows archive was also fetched through the official API without account
credentials and matched its existing digest. The final
[source/install gate](https://github.com/Jcstack/harnesslift/actions/runs/42473963595)
passed all eleven jobs, including native Windows installation, ACLs and both
command wrappers. Earlier download failures remain recorded below.

The following Windows run passed the main installation/ACL/transport controls,
then the optional desktop bootstrap independently returned HTTP 504 while
downloading its pinned runtime. The owned desktop input fixture had not started.
The same transport is therefore shared by both bootstrap paths in
[`pinned_download.py`](pinned_download.py). The desktop archive retains its
original 32 MiB bound, archive digest, per-platform executable digests and
window/permission checks. Its alternate asset ID was checked against the
official release digest; no desktop runtime version was changed. The final
Windows capability job also passed real keyboard, Unicode and button effects
inside the owned desktop fixture. This is separate from authenticated Windows
model inference and login acceptance.

The full dependency gate exposed a missing local import in the optional MCP
server's immutable source snapshot. New snapshots now include the shared
download module. Complete historical source sets remain readable without
modification; a snapshot that imports a known helper without carrying its
reviewed source is rejected. The check examines every declared source rather
than permitting an import to fall through to the working directory or
`PYTHONPATH`. Real stdio MCP/PDF controls run with the locked dependency
environment and an untrusted workspace import fixture.

Local acceptance passed 467 tests with 12 platform/fixture skips in the locked
environment. A separate 93-check installed-source overlay and a real frozen
stdio MCP/PDF exchange passed; neither the workspace's helper nor its
`sitecustomize` fixture executed. The existing selected capability snapshot
remained readable and unchanged. Cross-platform source/install acceptance then
passed before the managed rollout; the live selected capability snapshot also
remained readable after the controller update.

The next three-platform capability jobs passed, including real Windows desktop
input against the owned fixture. The separate Linux and Windows fresh-install
jobs both stopped while reading the public archive, before installation, with a
typed read timeout. This exposed the missing timeout branch above. Synthetic
controls cover a partial body followed by a timeout, temporary-file cleanup,
unchanged cached bytes, certificate-error refusal and the two-request limit.
A typed-timeout fixture followed by real, credential-free official API bytes
also matched the existing Linux archive digest; the binary was not executed.
