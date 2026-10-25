# Fixture submission request contract

Status: independently accepted M1-05e1 implementation on 2026-10-25.

`agent_harness.contracts.submission.FixtureSubmissionRequest` is a pure,
immutable, bounded envelope for a future fixture submission. Its sequence is
defined in the [accepted M1-05e submission protocol](FIXTURE_SUBMISSION_SEQUENCE.md).
This model adds no catalog, Task creation, persistence, state mapping, owner,
process, command, provider, or dispatch behavior.

## Fields and validation

| Field | Contract |
| --- | --- |
| `schema_version` | Inherited version 1; omitted input defaults to 1. |
| `test_only` | Literal boolean `true`; bool-like integers and strings are rejected. |
| `submission_id` | Strict `OpaqueId` used as a caller-supplied retry identity. |
| `runtime_id` | Strict `OpaqueId` identifying a future explicit owner scope. |
| `actor_ref` | Strict `OpaqueId` claim, not authenticated identity. |
| `requested_at` | `AwareUtcTimestamp`, normalized to UTC without reading the live clock. |
| `scope` | Frozen `RunScope` with explicit Project, Task, and Run IDs. |
| `spec_json` | Strict JSON-object string canonicalized by the existing project encoding, with both input UTF-8 and canonical ASCII limits of 1,048,576 bytes. |
| `spec_sha256` | Strict lowercase SHA-256 of the canonical ASCII `spec_json`. |

Canonical JSON rejects duplicate object keys, non-finite numbers, decimals that
change value when represented as finite Python floats, invalid surrogate
strings, non-object roots, and nesting beyond 256 containers. Whitespace and key
ordering normalize to compact, sorted, ASCII-escaped JSON. This encoding is the
project's existing encoding; it is not RFC 8785 and the digest is not a
signature.

`request_sha256` is a read-only property over the complete normalized model
dump, including `schema_version`, serialized with sorted keys, compact
separators, ASCII escaping, and `allow_nan=False`. It is not a field, generated
ID, receipt, or proof of an effect. Equivalent accepted JSON encodings yield
the same request hash; changing a retained value changes the hash when the
result remains a valid request.

## Opaque payload limitation

The envelope binds caller-provided bytes to caller-provided IDs. It does not
decode or validate a `FixtureTaskSpec`, authenticate the caller, validate a
configuration, authorize an action, reserve a Task, create state, or permit
dispatch. Even `{}` with its matching digest is accepted at this layer. A later
submission/dispatch boundary must decode and fully validate the fixture spec,
match its exact scope and digest, validate configuration, and enforce live
requirements before state or execution actions.

Importing this contract imports no executable fake provider or core graph and
opens no state. Use the supported `model_validate`, `model_validate_json`, and
JSON dump paths for untrusted data; Pydantic construction escape hatches are
not external validation.

## Verification evidence

- `uv sync --locked` passed.
- `uv run --locked pytest -q tests/unit/test_submission_contracts.py`: 8 passed
  after the final test-only changes.
- `uv run --locked ruff check .` and
  `uv run --locked ruff format --check .` passed after the final changes.
- `uv run --locked mypy src tests` and
  `uv run --locked mypy --no-incremental src tests`: 79 files each after the
  final changes.
- `uv run --locked pytest -q`: 923 passed in 287.94s before the final test-only
  ASCII escape and strengthened assertion updates. The implementation source
  did not change afterward. A redundant run was stopped after 51 tests at the
  lead's request; it is not a full-suite result. The focused suite passed after
  the test-only updates.
- `uv build --wheel --sdist --out-dir dist` passed. A source-external isolated
  installed-wheel smoke from `/tmp/harness-operator-20261025/submission-smoke`
  validated both an opaque empty payload and a genuine serialized fixture
  payload, checked JSON round trip and digests, confirmed core/provider/state
  modules were not loaded, and matched 55/55 applicable locked packages.
- Comparison with the provided public baseline preserved all 68 previous
  schemas and 147 previous exports, adding one schema and one export.
- ASCII, local-link, and whitespace checks passed.
