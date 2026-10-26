# Fixture observation audit

Status: independently accepted on 2026-10-26.

`control_plane.fixture_observation_audit` reads one retained fixture runner
report inside an open `BoundFixtureDispatchIntent`. It verifies the report's
original intent, prepared fixture digest, and exact historical observer START
fact. BUSY returns caller-only support without reading Task, Run, or invocation
ports. Other claims require exact Task and Run revisions and the retained
invocation for the fixture Attempt.

The direct-module entry point is:

```python
audit_fixture_dispatch_observation(
    bound, observation_id, *, observations, control, tasks=None, runs=None,
    invocations=None, fixture_test_only=False,
) -> FixtureObservationAudit
```

Callers must pass the boolean `True`, an open bound handle, a strict opaque
observation ID, a FIXTURE_DISPATCH `SQLiteRuntimeControlStore`, and a retained
observation read port. BUSY may omit all execution ports. Other statuses need
an existing `SQLiteTaskStore` configured with closure verification ports, an
exact `ExecutionRunHistory`, and a `ProviderInvocationHistory`; the audit does
not construct stores or export this API from the package root.

`WAITING_RECONCILIATION` and `CANCELLED_BEFORE_DISPATCH` receive scoped-revision
support. Those labels remain caller reports; the audit does not infer the
historical signal or phase from current state. CLOSED receives journal-closure
support only after the configured `SQLiteTaskStore` validates its closure on
read, and the audit checks its exact pinned Run and invocation fingerprint.
The claimed Run revision may be later than the closure pin when its immutable
fixture bundle identity is unchanged.

The direct-module API adds no package exports or persistence format. It is
synchronous and read-only, samples no clock, and does not start execution,
evaluate, close Tasks, retry, or grant dispatch authority. Bound validation and
existing Task closure reads retain their normal configured filesystem and
history access. Injected ports are trusted in-process objects; shared roots are
not established by this module.

The fixed errors are `FixtureObservationAuditError`,
`FixtureObservationAuditInvalidInput`, `FixtureObservationAuditMissing`, and
`FixtureObservationAuditConflict`. Binding, preparation, and existing storage
errors propagate unchanged. A TaskStore closure read without its required
verification ports propagates `TaskClosurePortsMissing`; closure report or
history corruption propagates the existing storage error. New audit refusals
use fixed sanitized messages and retain the underlying cause.
