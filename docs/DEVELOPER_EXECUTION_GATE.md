# Developer Execution Admission Gate

Status: bounded M2-02a refusal slice independently accepted on 2026-11-05. This is not full
action authorization or M2-02 acceptance.

The Codex runner composition refuses the reserved `role.developer` identity for every Role
revision before returning an adapter. The Codex adapter independently refuses after request
lineage validation and before resolving the workspace, acquiring a profile lock, preparing a
profile, launching a process, or invoking an authorizer. The selected Agent in the validated
snapshot identifies the Role; display names, instructions, revisions, catalog approval, and a
caller-supplied ALLOW authorizer do not enable execution.

The typed `ROLE_ENFORCEMENT_UNAVAILABLE` refusal is a contained non-provider error with fixed
sanitized text and explicit no-execution-process provenance. ProductRunner's adapter-factory
ordering means it creates no Step, Attempt, invocation record, or provider execution thread for
this refusal. A ProductRunner call may already have made a separate read-only quota observation;
that observation can launch its own app-server process before admission is checked. The no-process
claim applies to the execution attempt, not the entire runner call. Other fixture Role identities
retain their existing behavior.

This gate protects the reserved Developer identity only through the composed Codex factory and
direct Codex adapter path. It is not a generic policy sandbox, and it does not enforce actions
inside a running Codex turn. Before activation, M2-02 still requires enforceable mediation for
all sandbox commands and filesystem changes, scoped approvals bound to action identity, current
revocation and restriction checks, Spending Guard behavior including unknown billing, and
evidence that native provider capabilities cannot bypass those controls. Workspace-write
sandboxing and on-request approval callbacks alone do not establish that boundary. Complete
mediation of commands, paths, and privilege changes is a technical requirement; semantic quality
of edits remains a review responsibility and is not mechanically inferred by this admission gate.

## Verification

Frozen implementation `79185f3` passed 174 affected tests across the Codex adapter, composition
and product-runner integration suites. Independent review approved the change and separately
ran 11 selected refusal and existing fake whole-path cases without skips. Tests include the
exact approved Developer definition with disposable stored catalog approval, an ID-preserving
mutation, later revisions, an ALLOW authorizer and a passive unselected Developer definition.

Locked sync, Ruff lint/format, strict mypy, wheel/sdist build, ASCII/local-link/diff checks and
a source-external installed-wheel smoke passed. The smoke matched all 47 applicable locked
runtime dependency pins and verified both factory and direct-adapter refusal with a nonexistent
executable and profile root, without workspace resolution or execution I/O. The full suite was
not rerun for this admission-only change; the earlier combined offline acceptance is separate
evidence. No real provider turn or product Role activation was performed.
