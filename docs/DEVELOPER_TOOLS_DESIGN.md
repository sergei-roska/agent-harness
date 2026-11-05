# Developer command and file controls

Status: quota-paused implementation checkpoint, not accepted as a combined boundary. Developer
v1 is approved. The user requested its command/file controls and activation on 2026-11-05.
Activation remains conditional on accepted technical enforcement; the default admission refusal
is still in effect. See the [handoff](DEVELOPER_CONTROL_HANDOFF.md).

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

## Delivery sequence

1. Verify native tool suppression and dynamic tool callbacks against Codex 0.166.0. The
   `shell_tool` feature and native command dispatcher must be tested together: `unified_exec`
   ignores user opt-outs, which alone does not prove command tools remain callable.
2. Add a standalone provider-neutral workspace byte-access service with default-deny read/write
   prefixes, protected paths, bounded access, no-follow descriptor traversal, hardlink/special-file
   refusal and atomic compare-and-swap writes. It controls mechanical file access, not the
   semantic quality of edits. Projects must classify additional secret paths and protected
   configuration; filename patterns are not a universal secret detector.
3. Add a standalone exact-command catalog and Linux process sandbox. A caller selects only a
   configured command ID; executable, arguments, environment, input, timeout and output bounds
   are Harness-controlled. Initial commands receive a sanitized read-only input tree and
   ephemeral scratch space, with no network, host homes, user bus or Task-write capability.
   Unsupported local-environment commands, dependency installation and broader access remain
   refused. File edits use the separate file service.
4. Bind the reviewed services to the exact Developer source and Task/Run context. Pin the
   effective tool policy before execution, recheck live restrictions at each operation, journal
   intent and commit a separate local authorization receipt before effects, and preserve unknown
   outcomes for reconciliation. Existing native approval DECISION rows retain their exact wire
   answer semantics. Mediated `harness.tool.v1.*` intents use the local authorization ledger and
   remain potentially authorized until a retained known ActionRecord settles them. Atomic receipt
   creation grants dispatch only to its creator; an existing receipt never permits replay.
   Only this mediated mode can replace the existing Developer admission refusal. Existing
   fixture behavior and its stable method policy remain separate and unchanged.
5. Independently review the combined boundary and its cancellation/recovery behavior, run
   concrete escape probes and relevant integration/installed-package checks, then register and
   activate the accepted Developer revision in an explicit Harness-owned catalog. Report catalog
   availability separately from Runtime dispatch, UI integration and live-provider acceptance.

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
