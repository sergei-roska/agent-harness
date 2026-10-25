# Historical Runtime control facts

Status: independently accepted M1-05e4b3a implementation on 2026-10-25.
This is an additive read API for the standalone SQLite Runtime control journal. It is not a historical Runtime head, live fence or dispatch permission.

`agent_harness.state.runtime_control_history` defines frozen schema-version-1
models and an optional `RuntimeControlHistoryStore` protocol. The module is
data-only and is not re-exported from the state package. Its observations link
one retained global write receipt to independently selected owner-generation
and command facts.

`SQLiteRuntimeControlStore.get_history_at(revision, owner_generation=...,
command_id=...)` returns facts at an exact retained global receipt revision.
Each lookup uses one read transaction, checks format, Runtime and explicit
journal mode identity after `BEGIN`, and validates the complete selected owner
and command chains. It returns `None` only when the global receipt is absent;
either selected entity may be `None` when no entity revision exists by that
cutoff. The result preserves each selected entity's global storage revision.

The read does not reconstruct a complete historical control head, STOP
bindings, recovery flags or generation ordering. It does not prove that an
owner was active at the cutoff or authorize process, Task, provider or external
effects. The file schema, indexes, application ID and version are unchanged.

## Verification

84 combined focused and 1212 frozen full-suite tests (380.81 s), locked sync, Ruff lint/format, both mypy modes (101 files), wheel/sdist, source-external two-mode history/lifecycle/refusal/reopen smoke with 47 exact runtime pins, unchanged 196 package exports/83 public schemas plus prior direct-module schemas, structural checks and independent persistence-risk acceptance passed.
The final source/test hashes stayed unchanged during the full run. Real WAL
concurrent-commit snapshots, START/STOP/recovery/later-generation cutoffs,
post-cutoff corruption, expected/global provenance, monotonic order, strict
before-IO inputs, forbidden clock and quiescent unchanged-byte reads have evidence.
No catalog/configuration binding, report verification, owner process or dispatch
is accepted by this read API.
