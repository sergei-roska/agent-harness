# Fixture submission service

Status: independently accepted e3a facade on 2026-10-25, source `9f099b6`.

`FixtureSubmissionService` is a synchronous, explicit facade for retaining a
validated fixture submission. It requires an existing canonical absolute state
root, a Runtime ID, and an injected shared `ConfigurationStore`:

```python
from pathlib import Path

from agent_harness.control_plane.fixture_submissions import FixtureSubmissionService

service = FixtureSubmissionService(
    Path("/absolute/existing/state-root"), "runtime.local", configuration_store
)
stored = service.submit(request)
```

For a new submission, the service revalidates the request, decodes the complete
`FixtureTaskSpec`, checks its canonical bytes, scope and digest, applies the
existing fixture timestamp eligibility rules, and reads the exact selected
Project revision and snapshot. It then registers the unchanged request in the
e2 catalog at `<state_root>/submissions.sqlite`. A receipt records catalog
retention after these checks; it is not a Task, preparation result,
authorization or dispatch permission.

An exact retained request returns its original request and receipt before any
clock or configuration read. This also applies to an entry inserted directly
through e2 after structural spec validation. Direct catalog registration does
not receive a durable e3a validation marker, so e3b must independently validate
the full spec and source prerequisites before preparation.

The facade's `get_submission` and `list_submissions` methods inspect opaque e2
records without reading configuration. They may provision an empty catalog.
The constructor is lazy and creates no catalog. Failed validation for a new ID
leaves an absent catalog absent.

The fixed catalog file is created exclusively with mode 0600 and is checked for
type, owner, write permissions and stable device/inode identity at each service
boundary. The explicit root is similarly checked and pinned. Path failures use
`FixtureSubmissionServicePathError`; invalid input and unavailable or unequal
configuration records have separate typed errors. Existing catalog and source
`StorageError` subtypes pass through unchanged.

This e3a facade does not create or inspect Tasks, prepare per-Task configuration
history, run a graph, dispatch work or invoke a provider. See the accepted
[e3a protocol](FIXTURE_SUBMISSION_SERVICE_PROTOCOL.md) and
[submission sequence](FIXTURE_SUBMISSION_SEQUENCE.md) for boundaries and
remaining gates.

Acceptance evidence: 37 focused service tests and 992 final-source full-suite
tests passed, with locked sync, Ruff lint/format, standard and non-incremental
mypy, wheel/sdist and isolated source-external wheel validation at selected
configuration revisions 1 and 2. All 47 applicable runtime pins matched the
lock; all 196 prior exports and 83 schemas were preserved. Independent review
accepted the path/retry/source boundaries and the warning-free defensive dump
fix. ASCII/local-link/diff checks passed. The separate [e3b preparation context](FIXTURE_TASK_PREPARATION.md) is independently accepted; e4/e5 remain open.
