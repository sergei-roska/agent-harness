# M1-05d independent local configuration/control service

Status: independently accepted M1-05d1 service contract on 2026-10-25; the [standalone implementation](LOCAL_CONTROL_SERVICE.md) is subsequently independently accepted. Baseline `892ddb9` has the accepted [empty-owner process](EMPTY_OWNER_PROCESS.md) and standalone [configuration store](STORAGE.md). M1-05c is accepted only for local EMPTY_OWNER_ONLY ownership/process control, not Task execution.

## Ordered scope

M1-05d1 adds one synchronous Python service over the existing accepted APIs. M1-05d2 subsequently passed separate [protocol review](LOCAL_OPERATOR_PROTOCOL.md) and [implementation acceptance](LOCAL_OPERATOR.md) for local operator commands, input/output bounds and command retry semantics. This document does not approve a command surface, HTTP writes, UI or product Role. M1-05d stays partial after d1. Existing launcher/health/docs behavior stays unchanged.

The service owns explicit local wiring and validation, not a new persistence engine or authorization system. No provider, Task/Run, graph, profile, quota, credential or extension operation is exposed. All state is disposable/offline in default tests. No native home, environment configuration or repository instructions are discovered.

## API and provisioning

Implement `agent_harness.control_plane.local_service.LocalControlService(state_root, runtime_id)`. The constructor accepts an explicit Path and strict Runtime OpaqueId. It validates the existing canonical local root, current-UID ownership and absence of group/other write permissions, then pins its device/inode. Every public operation revalidates that root and identity before IO. Relevant stat/resolve/lstat errors have typed sanitized service errors with original causes. Constructor and module import open no database, acquire no owner lock and launch nothing.

Fixed paths under that root are configuration.sqlite for the accepted configuration format, and the existing runtime-control.sqlite/runtime-owner.lock mapping for c2. Before configuration-store construction and each configuration operation, refuse an existing symlink, nonregular, other-UID or group/other-writable configuration file without repair/adoption. If absent, explicitly create exactly the fixed file with O_CREAT | O_EXCL | O_RDWR | O_CLOEXEC | O_NOFOLLOW and creation mode 0600, without truncation. Ambient umask may only remove permissions; do not rely on it to remove unsafe write access. Close the non-inherited descriptor in a finally path and recheck the named regular file, UID and safe write bits before backend initialization. A concurrent FileExistsError requires the same metadata validation of the winner; no unlink, chmod, replacement or unbounded retry is allowed. The accepted backend may initialize this explicitly provisioned empty file in its unchanged format. A failed initialization preserves the owned file for a later explicit retry. This precheck is needed because SQLiteConfigurationStore resolves its caller-selected path. It is not protection against malicious same-UID replacement or an untrusted/network filesystem; the existing local trust boundary remains in force.

Lazily create/cache the configuration backend only for a configuration operation, with its existing supported timeout set to 50 ms. Lazily create/cache an EmptyOwnerController only for a Runtime operation, retaining its owned-child handles. Failures during one store's construction do not initialize or poison the other store. Configuration reads may provision/validate configuration.sqlite through the existing constructor's write-lock transaction; Runtime inspection may provision its own journal through c2. Do not claim these explicit operations are filesystem-side-effect-free.

Exact synchronous methods:

| Method | Return and authority |
| --- | --- |
| save_project_revision(project, expected_previous_revision) | Existing SaveResult; exact immutable retry, initial None and consecutive CAS semantics stay unchanged |
| get_project_revision(project_id, revision) | Existing ProjectDefinition or None |
| get_latest_project(project_id) | Existing ProjectDefinition or None |
| save_snapshot(snapshot) | Existing SaveResult; exact stored Project revision and immutable scoped snapshot semantics stay unchanged |
| get_snapshot(project_id, snapshot_id) | Existing ConfigurationSnapshot or None |
| runtime_start(command) | Existing EmptyOwnerCommandResult from c2; only this operation may launch the fixed empty owner |
| runtime_stop(command) | Existing EmptyOwnerCommandResult from c2; no signal/kill or caller cleanup |
| runtime_inspect() | Existing EmptyOwnerInspection, preserving non-atomic command/process/lock observation semantics |

No list/discovery operation is added: the existing configuration list port is unbounded and needs a separate decision before a bounded operator/UI discovery claim. No rollback helper, automatic revision allocation, command ID creation, deadline extension, generation retargeting, Role registration/activation or snapshot assembly is added.

## Validation and failure behavior

Before constructing a backend or writing data, revalidate model inputs through the strict existing model's model_validate/model_dump boundary, including model_construct/model_copy escape-hatch values. Strict identifiers and positive revisions use the accepted scalar rules; expected_previous_revision is exactly None or a positive strict int. Revalidate Runtime command data, operation and pinned runtime_id before creating the controller. Configuration inputs are data and do not activate embedded Roles or grant permission.

Expose LocalControlServiceError with LocalControlServiceInvalidInput and LocalControlServicePathError subtypes for service input/root/file failures. Messages are fixed and sanitized; preserve causes without printing input JSON or environment. Existing configuration StorageError subclasses, c2 EmptyOwnerError subclasses and missing-read None values pass through unchanged. No catch may fabricate missing, pending, success, a revision, a command receipt or a terminal owner. No implicit retries, automatic restart or cross-store transaction is introduced.

A configuration operation never constructs/reads the Runtime controller/journal or acquires the Runtime owner lease, regardless of Runtime state, corruption or contention. A Runtime operation never constructs/reads the configuration backend, even if configuration.sqlite is foreign, malformed, busy or absent. Root validation is the shared prerequisite; an unsafe or replaced root blocks both domains. Valid saves before/during/after empty Runtime operation remain independent configuration facts. This service does not pin configuration to a Run or authorize dispatch.

All calls are synchronous. Future asynchronous routes must offload them rather than block an event loop. Existing backend and c2 budgets remain authoritative; no overall hard real-time service deadline is claimed. A 50 ms SQLite busy timeout limits lock waiting, not CPU scheduling or arbitrary local filesystem stalls.

## Ownership and acceptance

Worker scope after protocol acceptance: one new local_service.py, new focused tests and an implementation document. Preserve existing c1/c2, configuration backend, pure schemas, durable formats, lazy exports, launcher and HTTP behavior. Reuse c2's internal canonical-root validator if useful without changing its behavior; any necessary expansion must return to the lead. Lead owns Git/status/design docs. An independent critic checks the path and independence boundaries.

Required evidence: configuration Project revision/snapshot save/read/reopen while Runtime is initially unstarted, RUNNING and cleanly STOPPED; exact historical retry/CAS/conflict and snapshot linkage through the facade; configuration works with deliberately foreign/busy Runtime journal without opening it; Runtime works with foreign/busy configuration without opening it; cached backends never couple those failures. Invalid/escaped models and scalars fail before database creation, and unsafe/replaced/disappearing roots or symlink/nonregular/other-UID/unsafe-mode configuration paths fail typed without outside writes. A controlled permissive-umask provisioning probe must show the new file has no group/other write access; existing unsafe mode and bytes are preserved on refusal. Actual empty-owner process behavior supplies composition evidence; no live provider or Role is substituted.

Run focused tests, locked sync, Ruff lint/format, standard and clean mypy, full pytest, wheel/sdist, source-external exact-lock service/process smoke, prior schema compatibility, ASCII/local-link/diff checks and independent review. Reuse accepted backend/c2 failure evidence for unchanged mechanisms rather than duplicating all crash matrices. Documentation-only decision review proves no service behavior. The separately accepted d2 operator does not complete M1-05e/f, product UI or live feasibility.

Independent decision re-review approved this contract after adding explicit unsafe-mode refusal and exclusive mode-0600 configuration-file provisioning. ASCII/local-link/diff checks passed; no application tests or service behavior are claimed.
