# Local owner primitives

Status: independently accepted M1-05c1 implementation, source `2a910b0`. These primitives
provide local lock serialization and bounded Linux process observations only.
They do not implement a Runtime owner process or write the control journal.

## Lock lease

`agent_harness.runtime.LocalOwnerLock(state_root)` is a context manager for an
explicit absolute canonical existing `Path`. It uses exactly
`runtime-owner.lock` relative to that directory. The root must be a directory
owned by the current UID and must not be writable by group or other users. Root
symlinks, noncanonical aliases, missing paths, and invalid lock entries are
rejected without repair.

Entering the context or calling `.acquire()` opens the root and lock with
close-on-exec and no-follow flags. The lock is created only when absent, with
mode 0600. Existing lock bytes and permissions are preserved. The file must be a
regular file owned by the current UID. A nonblocking exclusive `flock` reports
`LocalOwnerLockContended` separately from `LocalOwnerPathError` and
`LocalOwnerUnavailable`. `.validate()` freshly checks the held parent and lock
inodes and the exclusive lock; `.close()` releases descriptors without
unlinking or rewriting the lock file.

The contract assumes a trusted local operator and filesystem. Inode checks
catch path replacement at validation boundaries, but same-UID malicious code,
network filesystems, process descendants, and host-wide ownership across
separate state roots are outside this primitive's guarantees.

## Process identity observations

`read_current_process_identity()` returns the existing strict
`LocalProcessIdentity` after reading the host boot UUID and this PID's Linux
`/proc/<pid>/stat`. Incomplete or invalid current-process evidence raises
`LocalProcessObservationError` with the underlying cause.

`observe_process(identity)` revalidates the supplied strict identity and returns
a frozen schema-version-1 `ProcessObservation` with the request, UTC observation
time, status, and optional observed identity, Linux process state, and sanitized
diagnostic. Status is `MATCH`, `DIFFERENT_IDENTITY`, `ABSENT`, or `UNKNOWN`.
`MATCH` requires an exact boot UUID, PID, and start-time tick identity. A
`DIFFERENT_IDENTITY` result requires a complete distinct observed identity.
`ABSENT` requires a missing `/proc/<pid>/stat` record and valid boot identity.
Permission errors, malformed or oversized records, and other uncertainty are
`UNKNOWN`. A matching zombie retains its observed `Z` state; this does not mean
it has been reaped.

The reader is bounded to 128 bytes for the boot UUID and 8192 bytes for the
stat record before decoding. The stat parser isolates the parenthesized command
name before parsing fields and validates PID, state, and field 22 start time.
There is no public proc-root override. Internal parser/read seams are test-only.

## Limits and checks

A lock acquisition is evidence only of serialization among compliant callers.
An observation describes one read time and is not durable liveness, process
containment, permission to signal, proof of child termination, or takeover
authority. This package does not create generations or owner tokens, mutate
journal records, launch or stop product processes, or discover credentials,
providers, CLI homes, Tasks, or environment configuration.

Focused checks use real local processes for same-root contention, abrupt holder
exit, and permissive exec inheritance, plus actual host `/proc` reads and an
actual zombie observation. Injected metadata and process read cases are labeled
in the tests; they are not claimed as kernel or identity evidence.

```sh
uv sync --locked
uv run --locked ruff check .
uv run --locked ruff format --check .
uv run --locked mypy src tests
uv run --locked mypy --no-incremental src tests
uv run --locked pytest -q tests/unit/test_local_owner.py
```

Independent acceptance: 29 focused and 835 full-suite tests (292.91 s), locked
sync, Ruff lint/format, standard and clean mypy, wheel/sdist, ASCII/local-link/
diff checks and a source-external installed-wheel primitive smoke passed.
The wheel smoke checked real identity/mismatch, schema roundtrip, same-root
contention, stable inode/bytes and a live exec child without a leaked lock.
All 42 existing public schemas and 47 applicable locked runtime dependency
versions matched. UID/read error fixtures remain labeled injected evidence.
The only preexisting source edit is a narrow dynamic TypeAdapter typing cast;
it changes no schema or Runtime behavior.
