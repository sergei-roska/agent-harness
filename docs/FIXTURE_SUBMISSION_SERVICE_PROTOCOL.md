# M1-05e3a validated fixture submission facade protocol

Status: independently accepted e3a decision on 2026-10-25; the
[facade implementation](FIXTURE_SUBMISSION_SERVICE.md) is also independently accepted.
The accepted [e1 envelope](SUBMISSION_CONTRACTS.md) and
[e2 catalog](FIXTURE_SUBMISSION_CATALOG.md) are prerequisites. This approves neither Task preparation nor dispatch.

## Ordered scope

Split e3 into e3a validated registration and e3b per-Task configuration-history
preparation. e3a adds a synchronous local facade over the unchanged e2 catalog
and an explicitly injected ConfigurationStore read port. e3b still requires its
own complete cross-store, owned mapping, partial-root recovery and locking
protocol. No new Task, Run, graph, owner, process or command exists after e3a.

An e2 envelope can contain any canonical JSON object. e3a accepts a new envelope
only after decoding the full FixtureTaskSpec and matching its scope, digest,
Project revision and snapshot to exact retained shared configuration. This is
test-only input validation and retention, not action authorization, provider
eligibility, Task creation, preparation completion or execution permission.

## Explicit API and ownership

Add control_plane/fixture_submissions.py with
FixtureSubmissionService(state_root: Path, runtime_id: str,
configuration: ConfigurationStore). The caller supplies the shared configuration
port explicitly; never discover a source path, native home, credentials or
configuration from environment. The facade calls only get_project_revision and
get_snapshot on that object. It never calls list_projects or any configuration
write. The supplied implementation owns its documented IO, including any lazy
provisioning; this facade cannot promise arbitrary injected Python code is safe
or that legacy exact configuration reads are memory bounded.

Constructor validates strict Runtime ID and an existing canonical absolute
current-UID directory without symlink aliases or group/other write bits, pins
its device/inode, and opens no database or owner lease. Revalidate the root and
identity before every catalog boundary. No parent directory is created.

| Method | Return |
| --- | --- |
| submit(request: FixtureSubmissionRequest) | Exact StoredFixtureSubmission registration result; no Task/preparation status |
| get_submission(submission_id: str) | StoredFixtureSubmission or None; opaque retention inspection |
| list_submissions(*, limit=64, cursor=None) | Existing bounded FixtureSubmissionPage; opaque retention inspection |

The two inspection methods do not validate a full spec or consult shared
configuration. They deliberately expose retained e2 facts, including envelopes
registered directly through the standalone catalog. They do not infer that
these entries passed e3a or are executable. A page never includes spec_json.

Revalidate escaped requests/cursors through dump/validation and apply e2's strict
argument rules before catalog IO. Wrong pinned Runtime is invalid service input.
Do not add or change any accepted public model, schema or storage format.

## Full fixture validation and exact retry

submit first revalidates the complete envelope, decodes spec_json through the
supported FixtureTaskSpec validation boundary, requires the strict fixture flag,
and requires spec.scope == request.scope and spec.digest == request.spec_sha256.
The decoded spec's canonical JSON must be byte-identical to spec_json; decoding
and normalization may not silently change the envelope's claimed spec identity.
This prevents schema defaults, byte encoding or another valid opaque encoding
from changing the spec used by a later consumer.

After pure validation and root/file checks, if the catalog file already exists,
read the exact submission ID through e2. An exact complete normalized request
returns the original StoredFixtureSubmission without querying configuration,
reading any clock or writing any data. A changed existing ID
raises SubmissionConflict before shared configuration reads. A valid unchanged
retry is an acknowledgment of retained facts; it never refreshes eligibility or
authorizes execution. Structural/full-spec validation still precedes this
lookup, but current time eligibility does not invalidate an exact original
receipt after a wall-clock rollback.

For a missing ID, observe UTC time once for new-registration eligibility.
Require requested_at and the same execution-observation timestamps checked by
the existing runner (attached_at, evaluated_at, report_created_at and every
output created_at) to be at or before that observation. Historical requests
remain representable without an expiry. The actor is an audit claim, not
authenticated authority. recorded_at is still the catalog's separate actual
registration observation. e4 must recheck its own live conditions and explicit
fake execution gate before any dispatch.

For a missing ID, read exactly the requested Project revision and scoped snapshot
from the injected source. Missing, malformed escaped returned models or unequal
records fail without registration. Revalidate returned models before comparing
all fields to spec.project and spec.snapshot. Do not select latest configuration,
renumber revisions, assemble a snapshot or infer any live permission.

Only after those reads succeed, provision/open the catalog and call register
with the exact validated envelope. The catalog rechecks ID/scope/capacity and
owns concurrent winner selection and the original receipt. A concurrent exact
winner is returned; a conflicting winner raises its existing typed conflict.
No transaction spans source and catalog. Immutable source records may gain a
later head without changing the pinned historical revision. A receipt proves
retention after these reads, not that the source is still available or live
restrictions still allow work. Direct e2 registration remains an opaque API;
no durable marker falsely certifies that all entries passed this facade.
In particular, a structurally valid full spec registered directly through e2
may receive an exact original-receipt acknowledgment here without a source
lookup. e3b must validate the full retained spec and all exact source/history
prerequisites on every preparation boundary, regardless of how it was retained.

## Fixed catalog path and local trust boundary

Use exactly state_root/submissions.sqlite, with e2's pinned runtime_id and a
50 ms SQLite timeout. Before catalog construction and every operation, refuse a
symlink, nonregular file, another UID or group/other write permission. Record
and recheck the device/inode of a successfully opened catalog file for this
service instance, so cached use cannot silently switch to a replacement file.
An initially absent file may be exclusively provisioned with O_CREAT | O_EXCL |
O_RDWR | O_CLOEXEC | O_NOFOLLOW and mode 0600. A FileExistsError validates the
winner; never truncate, chmod, unlink, rename over or repair an existing path.
Close descriptors in finally and validate file metadata again before the e2
constructor. Failed initialization leaves the file for an explicit retry.
Inspection may provision an absent empty catalog; document that behavior. The
existing-file retry lookup may initialize a safely owned empty file through e2
before source validation. For a missing file, failed source validation creates
no catalog file; in every case it creates no registration.

An existing empty, safely owned file can be initialized using the unchanged e2
discipline; foreign format/Runtime content is refused. Do not use catalog
metadata to adopt or alter an EMPTY_OWNER_ONLY journal. Extra retained request
data does not give an empty owner dispatch authority; no existing controller,
mode, generation, lease or process behavior changes in e3a. Future e4 must
separately settle compatibility and ownership before execution.

This is a local same-user trust boundary like d1, not protection against hostile
same-UID racing filesystem changes, arbitrary injected source behavior, network
filesystems, power loss or atomicity between separate stores. Preserve causal
exceptions with sanitized fixed public messages and never print payloads.

## Errors and budgets

Expose FixtureSubmissionServiceError with InvalidInput, PathError and
ConfigurationError subtypes using that full service-name prefix. Invalid pure
inputs, scope/digest/fixture/time mismatch use InvalidInput. Missing, malformed
or unequal source records use ConfigurationError. Unsafe, replaced or unavailable
local paths use PathError. Source and catalog StorageError subtypes pass through
unchanged. Do not convert an error into absence, registration or Task status.

No retry loop, polling, owner wait, broad scan or hard real-time deadline is
added. One submit performs at most one existing-ID read, two exact source reads
and one register. Fixed page/index limits and all e2 failure rules remain.
All calls are synchronous; future async callers must offload them. SQLite
timeout bounds lock waits, not filesystem/CPU scheduling or caller source IO.

## Implementation and acceptance

Worker owns one new service module, focused tests and an implementation reference.
Lead owns Git and status/design docs. Existing models, catalog/backend, shared
configuration store, local service/operator/owner, fixture runner, dependencies,
launcher and HTTP/UI behavior remain unchanged. Independent review is required
for the path, pure validation and cross-store authority boundaries.

Required evidence: genuine valid spec registration at selected revisions 1 and
above 1 using retained exact source records; opaque {}, malformed/escaped spec,
wrong scope/digest/fixture/time and missing/mismatched source refusal before new
catalog creation; full canonical-spec identity; exact retry while source is
unavailable and after a wall-clock rollback without clock access; changed-ID
conflict before source reads; source read-only call set;
bounded page/get inspection without source access; unchanged receipt and scope
conflicts; concurrent identical/new-ID calls through the facade; unsafe modes,
symlink/nonregular/other-UID paths, replaced/disappearing root or catalog file,
permissive-umask creation and partial empty-file retry; foreign/busy catalog
refusal; no Task/configuration writes, runner/provider/process call or implicit
native input. Reuse unchanged e2 crash/format evidence rather than duplicate it.

Run focused tests, locked sync, Ruff lint/format, both mypy modes, full pytest,
wheel/sdist, isolated source-external exact-lock facade smoke, old-schema/export
preservation, ASCII/local-link/diff checks and independent risk acceptance.
This protocol alone requires structural checks and decision review; it proves
no new application behavior. e3b and e4/e5 remain separately gated.


Independent decision review approved this bounded facade and e3 delivery split.
The initial retry-clock finding was resolved by checking an exact original
before any clock/source read. The reviewer accepted the explicit direct-e2
acknowledgment limitation and mandatory future preparation revalidation.
Repository consistency, ASCII/local-link/diff checks passed; no application
test or new service behavior is claimed by this documentation slice.
