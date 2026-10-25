# Historical Runtime control facts for fixture integration

Status: independently accepted M1-05e4b3a prerequisite decision on 2026-10-25.
The [additive implementation](RUNTIME_CONTROL_HISTORY.md) is independently accepted. This is a read-only extension of the accepted [control journal](RUNTIME_CONTROL_STORAGE.md),
not a historical Runtime head, live fence or dispatch permission.

## Decision and delivery boundary

The accepted intent records a global control revision, original owner generation
and START command ID. Existing APIs expose current heads and entity ordinals,
which cannot be substituted for that global cutoff. Introduce one optional
historical read port before the separately reviewed e4b3b catalog/configuration/
intent binding and e4b3c report/Task evidence integration. These later slices
remain unimplemented. No fixture process or runner call is part of e4b3a.

Read the selected generation and selected command at an exact retained global
revision in one SQLite read transaction. The result reports selected entity
facts, including terminal old generations, and does not claim the generation
was the active owner at the cutoff. It does not reconstruct STOP bindings,
recovery_only, last_generation or a complete historical control head. Integration
must interpret owner/START relationships and current restrictions separately.

## Exact additive contracts

Add direct-module models to state/runtime_control_history.py. Use frozen
ContractModel, schema_version 1, forbidden extras and existing strict ID rules.
Do not change existing models, package-level exports or the RuntimeControlStore
port. Imports are pure contracts/state only, without IO or clock access.

| Model | Fields and checks |
| --- | --- |
| RuntimeControlOwnerRevision | storage_revision: strict integer 1..2**63-1; record: existing RuntimeOwnerRecord |
| RuntimeControlHistoryObservation | runtime_id: OpaqueId; revision: strict integer 1..2**63-1; owner_generation: strict integer 1..2**63-1; command_id: OpaqueId; receipt: existing RuntimeControlReceipt; owner: RuntimeControlOwnerRevision or None; command: existing RuntimeControlCommandRevision or None |

The observation's receipt.runtime_id and receipt.revision must equal runtime_id
and revision. Each selected storage_revision must be at most revision. A selected
owner must have the exact runtime_id and owner_generation; a selected command
must have the exact runtime_id and command_id. None means that selected entity
has no retained revision at or before the cutoff; it does not prove no process,
Task, provider call or external effect exists. Values are data only, including
invented internally consistent observations. Do not add a digest, timestamp,
authority flag, generated identity or file path.

Add an optional RuntimeControlHistoryStore Protocol in that same direct module:

```python
def get_history_at(
    self, revision: int, *, owner_generation: int, command_id: str
) -> RuntimeControlHistoryObservation | None: ...
```

Implement it on SQLiteRuntimeControlStore. Both explicit journal modes support
the same generic read semantics. This does not make EMPTY_OWNER_ONLY dispatch
capable. Validate strict signed-64-bit positive integers and OpaqueId before
opening a connection; bool, float, numeric strings and invalid IDs raise fixed,
sanitized ValueError. An unretained global revision returns None, including on
a virgin journal or beyond the current history. Never choose a nearby revision
or return a current entity in place of missing historical facts.

## Transaction, selected history and integrity

Each call starts BEGIN, checks the existing complete expected format/Runtime/
mode identity inside that transaction, and performs every subsequent lookup
within the same transaction. No call to the injectable clock, apply(), public
get_head/get_receipt/get_owner_revision/get_command_revision, or another
connection may supply part of the result.

Use the existing unique global-revision index on write_receipts for exact
lookup. Before materializing payloads, check their existing type/byte bounds.
Validate the exact receipt through the existing semantic and reference checks,
including its key, runtime and global revision; require the retained write's
expected_revision + 1 to equal its global revision. Lookup must not materialize
unselected global receipt payloads or scan an unbounded global log.

Load and validate both complete selected entity chains with the accepted
32-revision bound, consecutive entity ordinals, semantic requests, immutable
identity, matching head references and per-payload bounds. Additionally require
strictly increasing global revisions across each selected entity chain, and
require each row's retained request.expected_revision + 1 to equal that row's
global revision, including rows later than the requested cutoff. Missing
entities are allowed only when the existing chain/head checks agree. Refuse a
selected dangling/malformed chain even if its corruption is later than the
requested cutoff. Do not weaken existing validators for this API.

Select the latest retained entity revision at or before the cutoff, ordered by
global revision within the selected generation/command. Preserve that row's
global storage_revision in the result; do not substitute its local ordinal.
Validate selected payload/key/chain agreement before returning. Selected owner
and command are independent facts; an unrelated command ID remains representable
and must not be silently replaced with a START derived from the owner.

Bound new metadata selection to at most 33 rows for each selected entity and
existing bounded receipt/reference traversal. Reuse accepted chain validation;
do not claim a fixed total row budget for existing nested validation or legacy
read APIs, hostile-input memory isolation, or validation of all generations.
The file schema, indexes, application ID 1096111179 and version 1 stay unchanged.
No migration, initialization, repair or new owned format is added by the read.
Construction retains the existing backend's explicit provisioning semantics.

Return existing StorageError subtypes for format, corruption and availability;
new messages are fixed and sanitized. Preserve original exceptions as causes.
Rollback/close must follow the accepted connection error boundary. No source
configuration, catalog, Task, Run, invocation, artifact or graph file is opened.
No normal log or warning may expose tokens, payloads or raw SQLite diagnostics.

## Required acceptance evidence

- Strict pure models, JSON/schema paths, frozen nested data, exact linkage and
  selected-row cutoff rules; invented claims remain data and imports are inert.
- Real SQLite START registration, claim, READY, unrelated registrations,
  BEGIN_STOP/CONFIRM_STOP, abandoned recovery and later generations. Query old
  global cutoffs after newer facts exist; preserve old owner identity and select
  the correct ordinal/global revision pair. Cover pre-creation entity absence,
  missing global revisions, unrelated command selection and both journal modes.
- Compare database bytes and rows before/after successful, missing and refused
  reads on quiescent initialized files. No clock, mutation, graph/provider call
  or new file may be hidden in the method. Installed constructor provisioning
  and legacy hot-journal behavior remain outside this read-only claim.
- Refuse corruption of selected receipt, expected/global revision binding,
  selected owner/command payload/index/head/provenance, nonmonotonic global
  ordering and oversized chains/payloads, including later-than-cutoff corruption.
  Unselected large receipt payloads must not be materialized.
- Deterministic concurrent commit evidence: a reader keeps one transaction
  snapshot across a competing control write. Test post-open mode/identity drift
  and a trace/order hook proving BEGIN precedes format and fact reads. Exercise
  sanitized busy/SQLite failures without changing existing write semantics.
- Locked sync, focused/full pytest, Ruff lint/format, both mypy modes, wheel/sdist,
  source-external exact-lock old-cutoff/reopen/refusal smoke, unchanged prior
  schemas/package exports/formats, ASCII/local-link/diff checks and independent
  persistence-risk acceptance.

The protocol-only decision needs structural and independent decision review,
not application tests or a claim that history lookup or dispatch works.

Independent decision re-review approved the bounded cutoff lookup, selected-chain
provenance rule, exact additive models/port and authority limits. Initial review
required expected/global arithmetic for every selected chain row, including
post-cutoff facts; the revised protocol explicitly requires it. ASCII/local-link/
diff checks passed. No application test or implemented behavior is claimed.
