# Fixture Runtime resource factory

The accepted [e4c1 protocol](FIXTURE_RUNTIME_RESOURCES_PROTOCOL.md) defines the
fixed paths, format identities, validation order, trust boundary and required
evidence for this implementation.

`runtime.fixture_resources` binds the fixed, already initialized SQLite files
under one local state root after explicit `fixture_test_only=True` opt-in. It
returns concrete configuration, control, submission, intent and observation
stores, plus the existing configuration preparer and intent binder wired to
those same objects. The factory adds no package-level exports, database format,
setup command, Runtime process or execution authority.

The root and five primary files must already exist and pass owner, mode, link,
identity and SQLite header checks. All five headers and filesystem entries are
checked before a backend constructor can adopt a file. Constructors then use
their accepted full-format checks with bounded 0.05 second timeouts. The
control store is opened explicitly in `FIXTURE_DISPATCH` mode. The factory
does not call preparation, binding, registration, clock, process, runner,
provider or task APIs. It does not create, repair, migrate or initialize files.

The direct-module entry point is:

```python
from agent_harness.runtime.fixture_resources import open_fixture_runtime_resources

resources = open_fixture_runtime_resources(state_root, "runtime.example", fixture_test_only=True)
resources.validate()
```

The required focused check is `uv run --locked pytest -q
tests/unit/test_fixture_runtime_resources.py`.

The returned in-process handle retains root and primary-file device/inode
identities. `validate()` rechecks canonical root and file identity, safe
metadata, SQLite headers, present SQLite companion metadata and the accepted
control head/runtime guard. In-place valid database updates and companion
turnover are permitted. Read descriptors used for header checks are closed
immediately; stores keep their existing per-operation connection behavior.

New input, missing, path and identity errors have fixed messages that omit
paths and backend diagnostics. Existing backend storage, preparation and
binding errors propagate. Filesystem checks describe a trusted local same-UID
process boundary: they do not provide a cross-store transaction, defend against
hostile concurrent same-UID namespace replacement, or revoke raw store objects
already returned to a caller. No claim of zero I/O is made; accepted backend
constructors retain their normal SQLite validation and recovery behavior.

Acceptance: independently accepted on 2026-10-26. Forty focused tests and
1332 frozen full-suite tests (431.75 seconds), locked sync, Ruff lint/format,
standard and clean mypy over src/tests, wheel/sdist and a source-external
installed-wheel fixed-root preparation/binding/BUSY-report audit at source
revisions 1 and 2 passed. All 47 applicable exact locked runtime pins matched.
Prior 203 package exports, 85 public schema exposures, 118 direct schemas and
all 50 existing production source files are unchanged. Independent real busy
and root-replacement probes, source review and structural checks passed.
The external smoke uses copied development helpers. No Runtime owner or
Task dispatch is enabled.
