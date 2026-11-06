# Offline mediated-tool evidence for Codex 0.166.0

Date: 2026-11-05. Status: independently reviewed technical dispatcher evidence; full Developer
integration and activation are still pending. No real account, remote endpoint, API credential
or model was used.

## Method

The local `codex-cli 0.166.0` app-server and a fake loopback HTTP/SSE Responses endpoint ran
inside the same bubblewrap network namespace. The namespace had loopback addresses and no
external route. The app-server received a minimal environment and disposable unauthenticated
HOME/CODEX_HOME directories. It used an explicit fake model provider with authentication and
fallback disabled. The fake endpoint returned predetermined tool calls and retained their
returned outputs.

The profile began with the Harness-generated configuration and added `shell_tool=false`,
`view_image=false` and `sleep_tool=false`. An initial run also set `unified_exec=false`; a
follow-up left that feature at its true default and reproduced command-tool refusal. Feature
registry output alone was not used to establish handler availability.

## Observed behavior

- The actual Responses tool list omitted `exec_command`, `apply_patch` and `view_image`. Its
  only remaining native tool was `request_user_input`, alongside explicitly registered dynamic
  tools. The Harness can decline user-input requests without exposing file/process access.
- The fake server injected calls for all three omitted tools. Their outputs were exactly
  `unsupported call: exec_command`, `unsupported call: apply_patch` and
  `unsupported call: view_image`. No scratch command marker was created.
- The final reproducible test registered all five fixed Harness tools and injected the native
  `shell_command` and `write_stdin` names as well. They were also rejected as unsupported.
- An initial dynamic `harness_probe` and, in the final test, the fixed `harness_list_files` tool
  reached the client through `item/tool/call`, confirming the connected client controls their
  implementation. The initial client deliberately answered with failure; this was not a file
  service or action-policy test.
- Registering dynamic tools required `initialize.capabilities.experimentalApi=true`; stable
  clients with that capability disabled were refused before registration.
- The final test also retained and asserted the real thread-start response: `on-request`/`user`,
  the exact workspace cwd, and sandbox `{"type":"readOnly","networkAccess":false}`. The pinned
  adapter can therefore check this observed response shape instead of assuming a fake shape.

These observations support a mediated tool surface for this binary/configuration combination.
The product must still bind every offered tool to its reviewed policy, durable action journal,
workspace service and command sandbox before permitting Developer execution.

## Limits

The experiment's outer namespace blocked external networking and made the host filesystem
read-only except for disposable scratch. Initial scratch experiments used a thread sandbox
override to investigate transport separately. The final repository test sends `read-only`
directly and passes; production policy never permits the earlier override. This establishes
the tested dispatcher behavior, not universal native read isolation, live account behavior or
billing enforcement.

Reproduce the final technical test explicitly, without a live account:

```sh
AGENT_HARNESS_OFFLINE_CODEX_BIN=/home/sr/.local/bin/codex uv run --locked pytest -q tests/unit/test_codex_mediated_binary.py
```

The default suite skips this binary-dependent test unless the explicit offline binary path is
provided. Independent review passed the opt-in test and 331 affected protocol/profile/client
tests (with one default opt-in skip), preserved the original configuration bytes exactly and
probed forbidden parameters and per-turn overrides.

The official [configuration reference](https://learn.chatgpt.com/docs/config-file/config-reference)
documents separate `shell_tool` and `unified_exec` controls. The experiment establishes local
dispatcher behavior beyond a configuration echo; it does not establish compatibility with
another binary version or complete operating-system isolation by itself.
