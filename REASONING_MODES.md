# Persistent and Ultra in HarnessLift

Both modes are explicit launch options on the **Codex subscription** route.
They require the [reviewed installation](RUNTIME.md#build-and-install), a
matching origin, the current ingress and Claude Code 2.1.316 or newer.
The native-client checks use 2.1.316 and 2.1.353 on macOS, with a synthetic
inference endpoint. Model access and actual provider behavior still depend on
your account. A running session keeps its original launcher and endpoint.

```text
harnesslift models
harnesslift --persistent
harnesslift --model gpt-6.3-astra --effort persistence
harnesslift --ultra
harnesslift --model gpt-6.3-astra --effort ultra
harnesslift --model gpt-6.2-sol --effort max
```

| Choice at startup | What Claude Code does | What reaches the local Responses origin |
| --- | --- | --- |
| `low`, `medium`, `high`, `xhigh`, `max` | Uses its usual effort controls | The chosen fixed effort |
| `--persistent`, `--persistence`, `--effort persistent`, `--effort persistence` | Selects GPT-6.3 Astra by default, disables the saved ultracode toggle for this launch | Main turns use a 24-hour Persistent budget and the hosted clock, without a fixed effort |
| `--ultra`, `--effort ultra` | Enables Claude Code's ultracode workflows and selects the model's advertised multi-agent base | The supported value of `multi_agent_reasoning_effort`, currently `xhigh` on the tested Astra and Sol rows |

The equals forms of `--effort` work too. A plain `--effort ultracode`
remains Claude Code's own option. The launcher's mode flags do not add items
to the native slash-command menu. To leave a mode, relaunch without its flag.
Keep the original mode and model explicit when resuming. A remembered model
must qualify, and an unknown resume model requires an explicit choice.

## Persistent

[OpenAI's Persistent guide](https://developers.openai.com/api/docs/guides/persistent-reasoning)
describes an extended budget for a task. The bridge requires both the exact
model ID `gpt-6.3-astra` and the advertised `persistent` capability. A Sol
launch cannot request this mode. The local Messages translator recognizes
the main request using Claude Code's gateway hints, omits
`reasoning.effort`, sets `reasoning.experimental.persistent.deadline` to
`24h` and includes a hosted tool of type `clock`. A local function called
`clock` stays separate. A random per-launch scope connects follow-up calls.
The [OAuth conversion in CLIProxyAPI](https://github.com/router-for-me/CLIProxyAPI/pull/9187)
then renders the provider template and deadline, removes SDK-only controls and
uses the provider's `disabled` effort representation. Inspecting only one hop
can give a misleading picture of the conversion.

Auxiliary requests, classifier checks, compaction and subagent turns keep
their own policy. Changing a fixed effort in the UI cannot replace the main
turn's budget. A new process gets a new scope. Quota, disconnections,
interruptions, client limits and permission prompts can end a task earlier.
The bridge does not keep a task running after the client exits or replay a
partially delivered tool call.

## Ultra

[Codex describes Ultra](https://learn.chatgpt.com/docs/models?surface=cli)
as proactive delegation. Its [effort resolver](https://github.com/openai/codex/blob/rust-v0.179.0/codex-rs/protocol/src/openai_models/reasoning_effort.rs)
uses a model-specific base for inference. HarnessLift requires a concrete,
advertised base and an eligible model. It deliberately refuses to guess a
fallback. Neither `ultra` nor `persistent` is sent as a fixed effort string.

[Claude Code workflows](https://code.claude.com/docs/en/model-config#adjust-effort-level)
provide the local orchestration. Claude controls whether agents run and
applies its permissions, hooks, tool selection and administrator policies.
The bridge never launches the Codex agent. Delegation frequency, latency,
quota consumption and results can differ from native Codex Ultra.

The main Messages request must declare **both Agent and Workflow** and use
the selected base. Checking just Agent and effort can miss a disabled
workflow setting. The launcher checks explicit conflicts and the gateway
checks the actual tool declarations before translation. A deferred declaration
counts. A mention of a tool in a prompt does not. This check cannot prove
that Claude will delegate or that a user keeps the Ultracode toggle on.

With [workflows disabled](https://code.claude.com/docs/en/workflows)
through `disableWorkflows`, `CLAUDE_CODE_DISABLE_WORKFLOWS=1`, or a policy
that removes either tool, choose a regular effort. The default
[`--restricted` tool set](https://code.claude.com/docs/en/cli-reference)
on the tested clients also omits Workflow. The bridge never adds a missing
tool, enables permissions or changes a stored workflow policy. A model
change or a manual effort change that conflicts with the base also stops
the request.

## Checks and troubleshooting

Two short, isolated subscription requests on 2026-12-21 through the reviewed
TLS endpoint returned their exact synthetic markers and ended normally.
The Persistent request used GPT-6.3 Astra. The Ultra backend check used
GPT-6.2 Sol at its advertised base with a non-executing Agent definition.
This preceded the stricter ingress check. An Agent-only request now fails
locally. The final ingress and the native Claude launch were checked with
synthetic inference, including the normal tool list and explicit workflow
restrictions. No long-running task, real delegation, throughput or cost
comparison was performed.

- Select one mode per launch. Remove a second `--effort`, conflicting custom
  `effortLevel`, `ultracode` or `CLAUDE_CODE_EFFORT_LEVEL` setting. Preserve
  gateway hints. The separate Project API and stock-only installations reject
  these mode flags.
- A translator upgrade can leave an older local listener running. Mode
  launches verify that the installed listener for the active endpoint matches
  the selected ingress binary. If the listener differs, finish existing work
  before the [idle upgrade](RUNTIME.md#upgrade-and-rollback). A change to just
  the translator can retain an identical listener.
- The [client probe](tests/probe_reasoning_modes.py) runs a real Claude client,
  the catalog handler, TLS ingress and translator with a fake origin. It checks
  main payloads, advertised capabilities, ordinary launches after a mode,
  separate scopes and unsupported combinations. The [executor tests](upstream/patches/v8.1.33-modes.patch)
  exercise the subsequent OAuth conversion locally for both HTTP response
  formats. A simulated clock advances 30 minutes between turns to verify that
  tool results and mid-task instructions preserve the deadline. A separate
  launch or a new user task after a final answer gets a fresh budget.
  The [admission tests](gateway/admission_test.go)
  cover account changes, request classes, tools, effort and modality.
- With a trusted test client in `CLAUDE_CODEX_TEST_BIN`, run
  `python tests/probe_installed_modes.py runtime-bundle` for a [full command
  check](tests/probe_installed_modes.py). It creates a temporary installation,
  generates the settings through the installed helper and checks five launches,
  six launcher refusals and three workflow policy refusals with an owned,
  synthetic account registry.
  It also adds a catalog row between discovery and publication, then checks
  the first launch and subsequent backend reuse.
- A catalog row proves local registration only. If the bridge reports a rejected
  Codex login, use the [same-account recovery procedure](ACCOUNTS.md#renew-the-current-login).
  Claude's own login screen manages a different credential.
