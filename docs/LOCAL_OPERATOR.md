# Local operator implementation

Status: independently accepted M1-05d2 local command boundary on 2026-10-25. This module is a synchronous
CLI facade over the accepted [local control service](LOCAL_CONTROL_SERVICE.md)
and [operator protocol](LOCAL_OPERATOR_PROTOCOL.md). It does not execute Tasks,
start a product Runtime, or invoke a provider.

## Invocation

Use the supported Python 3.13 environment and installed package:

```sh
python -I -m agent_harness.control_plane.operator --state-root /absolute/owned/root --runtime-id runtime.main OPERATION --input request.json
```

The eight operations and request fields are defined by the protocol. Each
configuration and command operation takes one complete JSON object through a
regular request file or `--input -`; `runtime-inspect` takes no document. The
CLI does not create or repair the state root and does not modify request files.
It validates the complete input before constructing the service. Import and
`--help` are inert.

Responses are one compact ASCII JSON envelope on stdout. Exit codes preserve
input errors (2), missing reads (3), configuration conflicts (4), local/storage
errors (5), unresolved commands (6), and rejected/failed commands (7). Runtime
responses are explicit allowlist projections; they omit owner tokens, retained
reasons, and process diagnostics. Inspection fields remain separate
non-atomic observations.

Configuration and Runtime storage remain independent. A failed or absent CLI
response does not prove that a write or command did not persist; retry only by
explicitly submitting the same immutable request, subject to the service's
idempotency rules. In particular, an unresolved START can launch an owner
candidate on an explicit retry.

## Verification evidence

The following checks passed on the implementation source:

- `uv sync --locked`
- `uv run --locked pytest -q tests/unit/test_local_operator.py`: 24 passed.
- `uv run --locked ruff check .` and
  `uv run --locked ruff format --check .`.
- `uv run --locked mypy src tests` and
  `uv run --locked mypy --no-incremental src tests`: 77 source files each.
- `uv run --locked pytest -q`: 915 passed.
- `uv build --wheel --sdist --out-dir dist`.
- A source-external installed-wheel smoke from `/tmp` completed inspect, START,
  and STOP with the installed package. All 45 applicable locked runtime
  distributions matched the pins exported from `uv.lock`.
- Public compatibility comparison against the supplied baseline: 68 schemas
  and 147 exports across four modules unchanged.
- ASCII, local-link, and whitespace checks passed.

An earlier full-suite run had one transient failure in the unchanged
`test_sqlite_contention_exits_through_bounded_recovery` test; its isolated rerun
passed, and the final full suite passed. The installed-wheel smoke itself did
not access native homes, credentials, networks, or providers. Existing
service/controller recovery evidence is reused because their sources and
contracts are unchanged.

Independent review verified the concrete protocol, real process composition,
exact retry/output-loss behavior and public projection. A separately reviewed
test-only c2 contention-release stabilization passed 38 c2 tests and deterministic
SQLite probes; no product source changed in that stabilization. Its integration
reuses the final operator full-suite evidence plus those focused test checks.
