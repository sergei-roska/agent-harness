# Offline fake provider

Status: independently accepted M1-03 offline fixture boundary.

`agent_harness.providers.FakeProviderAdapter` is a deterministic, in-process
fixture for testing the provider exchange boundary. It is not a live provider,
product Runtime, TaskStore, workflow graph, CLI adapter, sandbox, or spending
control. It does not read files, inspect environment configuration, start
subprocesses, use the network, load credentials, or call a model.

## Explicit opt-in and identity

Construction requires `FakeProviderAdapter(fixture_test_only=True)`. The default
fails closed. Its pinned identity is `provider.fake` / `adapter.fake`, version
`1.0.0-fixture.1`; the normal adapter API identifies this fixture rather than a live Codex/Claude implementation. Its
only advertised capability is `execution.fake_fixture`, backed by `TEST`,
`test_only` evidence. Missing or unsupported required capabilities return the
typed `UNSUPPORTED_CAPABILITY` cause before start. These declarations describe
only the fixture and do not register it, enable a Role, accept a task, or prove
live provider feasibility.
The constructor-validated scenario is a read-only property. Unknown scenario names and duplicate ActionIntent IDs are rejected before
policy evaluation or fake effects.

## Request and result

`ProviderAdapter.execute()` accepts a `ProviderExecutionRequest`, pinned
`ConfigurationSnapshot`, matching `AttemptRecord`, and optional `asyncio.Event`
cancellation, async action authorizer, and tuple of action intents. It runs the
pure request lineage and capability checks before doing work. Each supplied
action is also checked against the exact request scope, Step, Attempt, Agent,
and snapshot before authorization. Instruction and model-selection values are
preserved as opaque request data.

The returned immutable `ProviderAdapterResult` wraps a validated
`ProviderEventBatch`, action records, and bounded policy denial codes. Events
are correlated to the request, sequence numbers are contiguous, and the
terminal event agrees with the result. Provider success does not complete a
Task or mutate a TaskRecord. No retry, fallback, or quota switching is
performed.

## Fixture scenarios

Pass one of these explicit fixture scenario names to select its deterministic
outcome:

| Scenario | Exchange outcome | Fixture behavior |
| --- | --- | --- |
| `SUCCESS` | `SUCCEEDED` | No-action success is allowed; `effects` is `NONE`. |
| `AUTHENTICATION` | `FAILED` / `AUTHENTICATION` | Rejected before a confirmed start. |
| `VERIFIED_QUOTA` | `FAILED` / `VERIFIED_QUOTA` | Exhausted quota has test-only evidence; billing remains independently `UNKNOWN`. |
| `TRANSIENT_FAILURE` | `FAILED` / `TRANSIENT_FAILURE` | Failure after a confirmed start, with no fake effects. |
| `TIMEOUT` | `FAILED` / `TIMEOUT` | Deterministic timeout classification. A closed execution gate also times out after the request bound. |
| `CANCELLATION` | `CANCELLED` / `CANCELLATION` | Deterministic cancellation after start. |
| `UNKNOWN_OUTCOME` | `UNKNOWN` / `UNKNOWN_OUTCOME` | No confirmed finish; process termination and effects remain unknown. |

The optional execution gate provides genuine async waiting. Cancellation is
checked before start and can interrupt a wait; gate and async policy waiting are
bounded by the same `request.timeout_seconds` deadline. Helper wait tasks are
cancelled and awaited. If the caller cancels the `execute()` task, cleanup runs
and `asyncio.CancelledError` propagates to the caller. A preset cancellation
scenario alone does not model in-flight cancellation. Supplying an unset cancel
event without an execution gate does not block execution. Time bounds and cleanup assume cooperative async fixture hooks; arbitrary blocking or cancellation-resistant Python callbacks are not isolated or forcibly terminated by this in-process adapter.

## Simulated actions and policy

Simulated side effects are denied by default. When actions are supplied, the
adapter requires an async authorizer to return a strict `ActionPolicyDecision`
for each exact intent. It calls policy anew for every action. An absent,
denying, malformed, or failing policy stops the action sequence before that
action's fake effect. Cancellation while policy is pending, or immediately
before an approved dispatch, records a cancelled action without invoking the
effect. `ProviderAdapterResult` checks action binding and unique IDs against the
exchange request. `policy_denials` records one of `POLICY_ABSENT`,
`POLICY_DENIED`, `POLICY_MALFORMED`, `POLICY_ERROR`, or `POLICY_CANCELLED`.
Approved actions increment only an internal fake counter and yield `ActionRecord`
receipts; they do not touch files, tools, or remote systems. Snapshot permission
IDs remain declarations, not authorization grants.

This only demonstrates the in-process fixture boundary. It does not prove
mediation of native CLIs, sandboxing, live spending enforcement, durable
recovery, or exactly-once external effects. Unknown or partial effects do not
authorize replay.

## Verification

Run with the repository's locked Python 3.13.12 toolchain:

```sh
uv sync --locked
uv run --locked ruff check .
uv run --locked ruff format --check .
uv run --locked mypy src tests
uv run --locked pytest -q tests/unit/test_fake_provider.py
uv run --locked pytest -q
uv build --wheel --sdist --out-dir dist
git diff --check
```

The focused suite covers request and capability rejection, exchange
round-tripping and chronology, every listed failure scenario, separate quota
and billing evidence, default denial before effects, per-action reauthorization,
revocation, approved internal simulation, malformed and failing policy,
pre-start and in-flight cancellation, request-bounded gate and policy timeouts,
caller task cancellation, and helper-task cleanup. These checks are offline
fixture evidence only.

Accepted verification: 25 focused tests and the combined 173-test suite passed after merging configuration storage and execution interfaces. Locked sync, Ruff lint/format, strict typing, wheel/sdist, diff and installed-wheel offline execution checks passed. Independent review confirmed the repaired cancellation cases and immutable scenario selection.
