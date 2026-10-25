# Local control service

Status: independently accepted M1-05d1 implementation on 2026-10-25, source `33ed1e4`.

`agent_harness.control_plane.local_service.LocalControlService` is a synchronous, explicit local facade over the accepted configuration SQLite store and the accepted EMPTY_OWNER_ONLY process controller. It owns validation and lazy wiring; it does not add a persistence format, command surface, authorization system, or execution Runtime.

## Construction and state

Construct the service with a canonical absolute state root and a strict Runtime ID. Construction validates and pins the root's device/inode but does not open either database, acquire the Runtime owner lock, or launch a process.

The configuration backend is created only by one of the five configuration methods. Before every configuration operation, the service revalidates the root and the fixed `configuration.sqlite` path. An absent file is created exclusively with close-on-exec, no-follow flags and mode `0600`; an existing or concurrent-winner file must be a regular file owned by the current UID without group or other write access. Unsafe files are refused without repair. The accepted backend is then initialized with its unchanged format and a 50 ms SQLite timeout.

The Runtime controller is created only by `runtime_start`, `runtime_stop`, or `runtime_inspect`, and is cached to retain the process handles it owns. A configuration method never reads the Runtime journal or owner lock. A Runtime method never reads or constructs the configuration backend. Each public method revalidates the root before domain I/O.

## Methods

- `save_project_revision(project, expected_previous_revision)` delegates immutable revision and CAS behavior to `SQLiteConfigurationStore`.
- `get_project_revision(project_id, revision)` and `get_latest_project(project_id)` return an existing Project or `None`.
- `save_snapshot(snapshot)` delegates exact stored-revision linkage and immutable snapshot behavior.
- `get_snapshot(project_id, snapshot_id)` returns a stored snapshot or `None`.
- `runtime_start(command)`, `runtime_stop(command)`, and `runtime_inspect()` preserve the accepted empty-owner API results and errors. Only `runtime_start` can launch the fixed isolated owner process.

Model arguments are revalidated from their dumped data, including models changed through Pydantic escape hatches. Identifiers and revision scalars are validated before backend provisioning. Runtime commands must match the requested operation and the service's pinned Runtime ID. Service input and path errors use `LocalControlServiceError` subtypes with fixed messages; accepted storage and empty-owner errors pass through unchanged.

## Limits

Calls are synchronous. Future asynchronous routes must offload them. The 50 ms SQLite busy timeout limits lock waiting, not arbitrary filesystem stalls or CPU scheduling. Configuration and Runtime remain independent durable domains; no cross-store transaction, rollback, implicit retry, command creation, revision allocation, Role activation, or provider dispatch is provided. Same-UID local replacement and untrusted/network filesystems remain outside this local trust boundary.

This is the M1-05d1 Python service only. The separately accepted [operator commands](LOCAL_OPERATOR.md) now use this facade. HTTP writes, UI, Task execution, product Roles, and live-provider integration remain out of scope.

## Acceptance evidence

Eighteen focused service tests and the final-source 891-test full suite (296.81 s), locked sync, Ruff lint/format, standard and clean mypy (75 files), wheel/sdist and source-external exact-lock service/process smoke passed. Independent review matched all 68 prior public schema exports, 147 prior export names and 58 installed locked package versions. No source changed after final full/build/smoke verification. This acceptance covers the local facade only; M1-05d2 [operator commands](LOCAL_OPERATOR.md) are subsequently independently accepted.
