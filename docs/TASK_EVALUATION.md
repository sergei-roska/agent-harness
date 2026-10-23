# Deterministic fixture Task evaluation

Status: M1-04e passed independent acceptance; source commit `207952e`. It adds an explicitly opted-in offline byte-comparison evaluator.
It creates an immutable report from exact execution-history metadata and
independently verified artifact bytes. It does not transition or persist Task
state, publish report artifacts, or decide product acceptance.

## Public API

`ArtifactExpectation` identifies one zero-based acceptance criterion and its
scope-qualified `ArtifactReference`, expected lowercase SHA-256, and expected
byte count. The index is a strict integer from 0 through 63; expected size is a
strict integer from 0 through 16 MiB.

`FixtureEvaluationPlan` is a frozen schema-v1 model with a strict literal
`test_only=true`, the canonical Task-input digest, and one to 64 ordered,
contiguous expectations. `plan_sha256` is a computed property over the complete
serialized plan and is not an accepted input field.

`task_evaluation_input_sha256(task)` validates a fresh `TaskRecord` through its
supported JSON boundary and hashes the ordered immutable inputs: schema
version, Project/Task/snapshot IDs, creation time, goal, constraints,
acceptance criteria, and ordered result references. It excludes state,
`updated_at`, `finished_at`, and validation references. Serialization is compact
JSON with sorted object keys and ASCII escapes; timestamps use the schema's
normalized UTC ISO 8601 representation, array order and Unicode code points are
preserved. The Task and complete-plan digests are SHA-256 over the UTF-8 bytes
of this project encoding. This encoding is not RFC 8785.

`evaluate_fixture_task(task, plan, history, content_store, *, evaluated_at,
fixture_test_only=False)` requires the exact boolean opt-in before calling
either port. It accepts only RUNNING or RECOVERING Tasks with acceptance
criteria and result references. The plan must pin the exact immutable Task
inputs, contain one check per criterion, refer only to declared result
artifacts, and cover every distinct result reference. Duplicate Task result
references are rejected. Earlier Runs of the same Project and Task are allowed.

`ArtifactCriterionResult` retains each full expectation and the observed digest
and byte count. Its `passed` property compares actual values to expected values.
`TaskEvaluationReport` pins evaluator ID/version, Project/Task/snapshot IDs,
Task-input digest, complete plan, ordered results, and aware `evaluated_at`.
Its `passed`, `outcome`, and `plan_sha256` are computed properties, excluded from
serialized input. A wrong expected digest or size produces a FAILED criterion;
missing or unverifiable actual evidence raises the existing portable history or
storage error. Serialized reports remain data and are not authenticated.

## Bounds and verification

The evaluator supports at most 64 checks and at most 16 MiB total actual bytes
across distinct Task result artifacts. It first resolves each exact result
record once, validates its full ID/scope/metadata, pins those immutable records,
and sums their declared actual byte counts. An over-budget result set is
rejected before any content read. It then calls `read_verified_artifact` once
per distinct reference, retains only digest/count observations, and discards
raw bytes. That helper independently checks byte type, locator, size, and
SHA-256. Evaluation time cannot precede the Task update or a resolved artifact
creation time.

The core depends on `ExecutionHistory` and `ArtifactContentStore` ports, not
SQLite or provider adapters. The focused suite includes actual prior-Run
`SQLiteExecutionStore` and `SQLiteArtifactContentStore` integration.

## Evidence and limits

Focused command: `uv run --locked pytest -q tests/unit/test_fixture_evaluation.py`
(14 passed).
The repository-wide test, typing, lint, format, and build results are maintained
in the [M1-04e master plan entry](MASTER_PLAN.md#24-m1-04e-deterministic-fixture-evaluation).

This fixture implementation does not infer tests from natural-language
criteria, call a provider or model, establish a user's expected result, mutate
Task state, implement lifecycle or global current-Task authority, publish an
evaluation artifact, or provide a product Role/evaluation policy. It does not
dereference locators or read files, URLs, environment, instructions, or native
CLI state. Ports are trusted in-process capabilities, not a security sandbox.
A passing report is a deterministic byte-comparison observation only; it does
not prove result truth, user acceptance, authorization, or Task completion.
