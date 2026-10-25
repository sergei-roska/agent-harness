# M1-05c local owner process sequence

Status: independently accepted implementation sequence and M1-05c1 primitive contract on 2026-10-25. M1-05c1 is subsequently implemented and independently accepted (`2a910b0`); see [Local Owner Primitives](LOCAL_OWNER_PRIMITIVES.md). M1-05c2 and the combined local EMPTY_OWNER_ONLY ownership/process gate are also independently accepted; see [Empty Owner Process](EMPTY_OWNER_PROCESS.md). Baseline `393cc7e` includes the independently accepted [control journal](RUNTIME_CONTROL_STORAGE.md), not a Runtime owner process. This document refines the accepted [Runtime sequence](RUNTIME_CONTROL_DESIGN.md) and [local lifecycle](LOCAL_RUNTIME_LIFECYCLE.md) without changing product scope.

## Scope and ordered outcomes

The target is one trusted local operator on Linux, an explicitly provisioned local state root and an EMPTY_OWNER_ONLY process. No Task, provider, model request, workspace mutation, untrusted child execution or live containment is enabled. The existing launcher and HTTP routes stay unchanged. A kernel lock and process observations are separate from journal data authority.

| Slice | Outcome and acceptance boundary |
| --- | --- |
| M1-05c1 (complete) | Stable local owner-lock lease and bounded Linux process identity observations, with real lock/process tests. No control-journal mutation, owner loop or process launcher. |
| M1-05c2 (complete) | Separately reviewed empty-owner command coordinator and bounded process entry point over the accepted primitives/journal. Actual concurrent starts, START/STOP/generation/deadline fencing, bounded shutdown and crash/reopen recovery. No Task execution. |
| M1-05c acceptance (complete, EMPTY_OWNER_ONLY) | Independently accepted the combined ownership/process behavior before M1-05d configuration/control operations depend on it. |

This is a smaller delivery boundary inside M1-05c. M1-05c1 can land independently; it does not close M1-05c. The concrete [M1-05c2 protocol](EMPTY_OWNER_PROCESS_PROTOCOL.md) subsequently passed independent decision review; implementation and the combined local EMPTY_OWNER_ONLY process gate are subsequently independently accepted. Task execution and M1-05d-f remain open.

## M1-05c1 lock contract

Implement a new `agent_harness.runtime` package with local ownership primitives, separate from the eager graph/provider imports in `core`. Importing it must not open files, inspect processes, mutate journals or launch a process. The only inputs are an explicit typed state-root path or accepted `LocalProcessIdentity` data; no developer CLI home, environment configuration, plugin or provider discovery occurs.

The API accepts an absolute canonical state-root directory and derives exactly `runtime-owner.lock` inside it; it does not accept an arbitrary lock basename. Every compliant caller for that root must use this one fixed mapping. The root is an existing caller-provisioned local directory. Validate that the directory is owned by the current UID and not writable by group/other; refuse symlink aliases, missing/non-directory roots and symlink/non-regular lock files. Do not create directories, change existing permissions or adopt another user's lock. This assumes a trusted local operator and filesystem; it is not protection against malicious code running as that UID, filesystem replacement or a network filesystem.

Expose a context-managed `LocalOwnerLock`/lease and typed errors that distinguish contention, unavailable IO and invalid/replaced ownership paths. Acquisition is exclusive and nonblocking. Open the fixed `runtime-owner.lock` regular file relative to an opened state-root directory descriptor using `O_CREAT | O_RDWR | O_CLOEXEC | O_NOFOLLOW`, mode 0600 for creation only; never truncate, unlink, replace or write PID data. Retain the opened parent/lock inode identities. Check the named parent and lock still refer to those identities around acquisition, and expose a fresh lease validation operation for future dispatch boundaries. Fail closed on mismatch. The owning descriptor is non-inheritable even if a later caller uses permissive subprocess defaults.

An existing contender never interprets file contents, a PID, a terminal journal row or elapsed time as permission to force the lock. Release/close in a finally path and preserve the inode. A record of acquisition is an observation of compliant local serialization, not process containment or journal transition authority. Each explicitly supplied state root has its own lock; this does not impose a host-global lock across unrelated Harness roots.

Linux flock locks attach to open file descriptions, can survive exec when a descriptor survives, and can be released by closing every associated descriptor. Descriptor inheritance must therefore be tested at the actual process boundary, not inferred from a Python property. [Linux flock manual](https://man7.org/linux/man-pages/man2/flock.2.html).

## M1-05c1 process observations

Expose a bounded current-process identity reader and a read-only observer for one accepted `LocalProcessIdentity`. Revalidate inputs through the accepted strict model. Use the actual host `/proc/sys/kernel/random/boot_id` and `/proc/<pid>/stat`; arbitrary proc roots are not a public production option. Internal injected read seams or disposable fixtures may support parsing tests.

Read at most 128 bytes for boot ID and 8192 bytes for a stat record before decoding; reject oversized/malformed data. Validate canonical boot UUID, the requested PID, the closing parenthesis around comm, the process-state field and the nonnegative start-time tick field. Do not split the whole record on whitespace before isolating comm: it may contain spaces or parentheses. The Linux stat format defines starttime as field 22, measured in clock ticks since boot. [Linux proc_pid_stat manual](https://man7.org/linux/man-pages/man5/proc_pid_stat.5.html).

A versioned immutable observation contains requested identity, UTC observation time, a bounded status and optional observed identity/diagnostic. Statuses distinguish MATCH, DIFFERENT_IDENTITY, ABSENT and UNKNOWN. MATCH requires an exact boot/PID/start-tick match; DIFFERENT_IDENTITY requires a definite observed mismatch, including an old boot; ABSENT requires an actual missing PID record; unreadable, permission-limited, malformed or otherwise uncertain evidence is UNKNOWN. A zombie may still have a matching process identity and is reported with its observed state; this primitive does not classify it as reaped, signal it or claim cleanup.

The current-process reader requires complete valid evidence and raises a typed unavailable/observation error if it cannot construct identity. An observation is fresh only at its recorded read time and is never a durable liveness guarantee or permission to signal a PID. No kill, pidfd, containment, process tree, journal update, token generation, model call or automatic takeover is part of c1.

## M1-05c1 implementation evidence

Use the supported locked Python toolchain and disposable local files/processes. Required focused evidence:

- Two actual processes contend on the same inode; exactly one acquires until it releases. Repeated acquire/release preserves inode and preexisting file bytes. The public API cannot choose a second lock basename for the same root. Separate explicitly owned roots do not contend.
- Abrupt owner-process exit releases the kernel lock. A benign exec child remains alive after the parent releases, while another process acquires the same lock, proving the descriptor did not leak across exec. No product process launcher or arbitrary descendant-containment claim follows.
- Missing, noncanonical, wrong-owner, writable, symlink, directory, replaced-parent and replaced-lock paths fail closed without deletion, truncation or permission repair; real contention and relevant OS errors retain sanitized typed causes.
- Current-process identity agrees with actual /proc evidence. Space/parenthesis comm, PID/start-tick/boot mismatches, zombie state, missing PID, permission error, malformed UUID/stat and byte-bound cases are distinguished. Malformed or uncertain evidence never yields MATCH/ABSENT.
- Imported module has no discovery/execution side effect. Existing pure model schemas, journal formats and supported launcher behavior remain unchanged.

Run locked sync, Ruff lint/format, mypy, focused and full pytest, wheel/sdist and source-external exact-lock installed-wheel lock/identity smoke, ASCII/local-link/diff checks and independent concurrency/identity review. A challenger is useful only for a concrete remaining failure hypothesis after review.

## M1-05c2 review constraints

The next protocol must preserve durable START intent before launching a known bounded Harness module, child-side stable lock acquisition before generation allocation, and journal STARTING before readiness. READY must commit while eligible before acknowledging START. A crash before claim may leave multiple empty candidates, but only one lock/CAS winner may own a generation. No inherited native provider settings or CLI homes enter the process environment.

STOP must commit BEGIN_STOP before cleanup and CONFIRM_STOP before releasing the owner lease. Timeout reports unresolved facts. Separate original receipts from current command reads; delayed callbacks and commands cannot mutate a later generation. The loop must discover commands with the accepted composite cursor and explicit bounded scan/retry behavior. Starting/stopping the Control Plane remains a separate lifecycle.

A new lock holder must reconcile a prior nonterminal generation with its own process identity and RECOVER_ABANDONED, without impersonating the old owner or clearing UNKNOWN effects. A free lock alone is insufficient proof of process death. Under EMPTY_OWNER_ONLY there are no Tasks, providers or owned child effects, but uncertain process observations still block takeover. Terminal journal state alone is insufficient proof the lock is already released. No signal is sent based on a stored numeric PID.

A fixed executable/module, shell=False, close_fds=True, explicit cwd and allowlisted env are starting launch constraints, not verified isolation. Python supports replacing inherited environment through an explicit env mapping; the installed supported runtime must be tested. [Python subprocess documentation](https://docs.python.org/3.13/library/subprocess.html).

The separately accepted [empty-owner protocol](EMPTY_OWNER_PROCESS_PROTOCOL.md) now specifies the c2 API, isolated module launch, journal readiness transport, bounded command discovery/retries and signal/recovery ordering. It adds no implementation evidence. M1-05d service/commands, M1-05e submission/dispatch and M1-05f cancellation remain separate gates.
