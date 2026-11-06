# Developer command and file controls

Status: the offline command/file authorization boundary for the approved Developer v1 was
independently reviewed and accepted on 2026-11-06. This does not complete the Spending Guard or
activate the Role. Catalog activation remains pending, and live account billing remains UNKNOWN.
The default refusal still applies to unbound Developer execution. See the
[handoff](DEVELOPER_CONTROL_HANDOFF.md).

## Boundary

Native provider approval callbacks cover escalations, not every workspace operation. Developer
must receive only Harness-mediated file and command tools. Native handlers that bypass these
controls must be unavailable in the actual dispatcher, or equivalently restricted by a verified
execution boundary. Advertising fewer tools or echoing configuration does not establish this.

Technical verification uses the pinned local Codex binary and a fake loopback Responses
transport in a network namespace, with disposable unauthenticated homes. It must check both
the advertised tool set and injected native tool calls. This is an offline adapter test, not a
live model turn or a Role behavior calibration Task. The earlier live-turn budget remains
exhausted; activation does not authorize paid use, a real Task or another live model turn.

## Delivery sequence and current status

1. Native tool suppression and mediated dynamic callbacks are verified against the pinned Codex
   0.166.0 binary using an offline fake local Responses transport. Injected native command/file
   calls are refused; no live model is used.
2. The provider-neutral workspace file service is implemented with default-deny path policies,
   protected paths, bounded access, no-follow traversal, hardlink/special-file refusal and atomic
   compare-and-swap writes. It controls mechanical access, not edit quality.
3. The fixed command catalog and Linux process sandbox are implemented with controlled command
   IDs, sanitized read-only snapshots, restricted mounts, no network, bounded output and awaited
   descendant teardown. Unsupported operations remain refused.
4. The exact Developer source and Task/Run context are bound to the local authorization ledger.
   Current restrictions are rechecked at action boundaries; only a newly created matching receipt
   may dispatch. Existing native approval DECISION rows retain their wire semantics, and uncertain
   effects remain UNKNOWN.
5. The combined offline boundary passed independent review, the locked source checks, the full
   offline suite, wheel/sdist build and source-external installed-wheel checks. See the
   [handoff](DEVELOPER_CONTROL_HANDOFF.md) for exact evidence. Catalog activation is still
   pending, account billing remains UNKNOWN, and this acceptance does not close M2-02 or M2.

Each step requires its own checkable evidence. A standalone backend is not an active Role, and
an approved definition or catalog row is not permission to bypass incomplete tool controls.

## Sources and limits

The official [configuration reference](https://learn.chatgpt.com/docs/config-file/config-reference)
documents `shell_tool` separately from `unified_exec` and named filesystem permissions. These
current documents guide investigation; local 0.166.0 behavior still needs direct evidence.
Official [command rules](https://learn.chatgpt.com/docs/agent-configuration/rules) concern commands
outside the sandbox and do not establish complete mediation of in-sandbox operations.

The supported threat boundary excludes arbitrary hostile code already running as the Harness
OS user outside these services. Such code can read that user's files and ignore advisory locks.
Within the supported boundary, provider operations must not obtain equivalent uncontrolled
host access through native tools, mutable command arguments or inherited configuration.
