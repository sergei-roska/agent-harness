# Codex profile lock and systemd scope launcher (M2-03b)

Status: implemented and tested (fake app-server, fake `systemctl`/`systemd-run` scripts and real
transient scopes in the host's systemd user manager). The Codex adapter uses it since M2-03a
part 2 (`3cf53b7`, see [Codex adapter](CODEX_ADAPTER.md)); no Runtime path runs it yet, and it has
not been run against the real `codex` binary.
Implements decisions D5 and D6 of [M2 integration design](M2_INTEGRATION_DESIGN.md). Code:
`src/agent_harness/providers/codex/launch.py`, used by `client.py` (opt-in `LaunchSpec.scope`)
and `quota.py` (opt-in `CodexQuotaSettings.scope`). Tests: `tests/unit/test_codex_scope_launch.py`,
scoped cases in `tests/unit/test_codex_quota.py`, helpers `tests/unit/scope_support.py` and
`tests/scope_runner_process.py`.

## What it guarantees and what it does not

- One profile has at most one execution at a time, across runner crashes: a kernel `flock` whose
  descriptor is inherited by the scoped provider process.
- The provider process tree lives in a systemd user scope (cgroup). The recorded fact "scope cgroup
  empty" is observed from the cgroup, not inferred from process-group signals, so a descendant
  that called `setsid` is still stopped and counted.
- Not claimed: a process inside the scope that reaches the user bus can start a unit outside it
  (residual risk of D6, handled by the Developer authorizer and live verification); nothing proves
  the provider's own behavior; a host without a user manager cannot run live execution at all.

## Profile lock

`try_lock_profile(profiles_root, profile_id) -> ProfileLock | None` creates the profile layout
(`prepare_profile_home`), opens `<profiles_root>/<profile_id>/profile.lock` without following
symlinks (`O_NOFOLLOW`, `O_CLOEXEC`), mode 0600 (a looser mode is repaired, a non-regular or
foreign-owned file is refused with `ProfileLockPathError`, a `CodexProfileHomePathError`), and takes
`flock(LOCK_EX | LOCK_NB)`. The file sits next to `CODEX_HOME`, never inside it. `None` means busy.
`ProfileLock.fd` is the descriptor; `release()` closes it (idempotent).

A flock holder cannot be listed. `find_profile_holder` derives a best-effort `ProfileHolder`
(unit names of the profile from the user manager, plus pids of `FLOCK` entries on the lock file's
`device:inode` in `/proc/locks`). It is diagnostic only and never used to decide anything.

## `acquire_profile`

```python
result = await acquire_profile(settings, profiles_root, profile_id)
# ProfileLock | ProfileBusy(profile_id, holder)
```

1. Take the lock. Busy returns `ProfileBusy` immediately; no unit is touched (a live unit of
   another execution holds the lock through its inherited descriptor).
2. Only with the lock held: list the user manager's scope units owned by the profile, stop each
   (`systemctl --user stop`, then SIGKILL of the whole unit if the cgroup is not empty yet) and
   prove its cgroup empty. A unit that cannot be proven empty releases the lock and raises
   `LeftoverUnitError(units)`. A user manager that cannot be queried raises
   `LaunchBoundaryUnavailableError` with the lock released.

Every `prepare_launch` (config regeneration), live turn and quota observation is meant to run
inside the lock the caller got here; the quota observer does (below).

## Unit names

`agent-harness-<profile_id>-<launch_id>.scope`. Profile ids may contain `-`, so the glob
`agent-harness-<profile>-*` also matches units of a profile whose id starts with `<profile>-`
(for example `agent-harness-home-b-x1` for profile `home`). To keep ownership unambiguous the
launch id part is normalized (`-` becomes `_`) and a unit belongs to the profile that is everything
before its last `-` (`split_unit_name`); cleanup only touches units whose owner equals the profile.
The launch id is the Attempt or observation id (quota observations use `quota<random hex>`).

## Scoped launch

```python
scope = ScopeLaunch(ScopeSettings(), lock, launch_id)
spec = LaunchSpec(argv=..., env=exact_env, cwd=..., scope=scope)  # AppServerClient as before
```

The command is `systemd-run --user --scope --quiet --collect --unit=<unit> -- /usr/bin/env -i
<exact env pairs, sorted> <argv>`. `--quiet` keeps systemd-run's notice out of the provider's
stderr and `--collect` removes a finished scope even if it ended failed (so no stale "failed"
unit is left for the next cleanup). systemd-run itself runs with only `PATH` and
`XDG_RUNTIME_DIR` (`ScopeSettings.launcher_path`, and `/run/user/<uid>` validated to exist, be a
real directory and be owned by the current uid; both come from settings, never `os.environ`).
The provider process sees exactly the allowlisted pairs: no `XDG_RUNTIME_DIR`, no
`INVOCATION_ID`. The locked descriptor is passed through (`pass_fds`) and inherited by the scoped
process, so the lock stays held until its last holder exits even if the runner is SIGKILLed.

`systemd-run --scope` moves itself into the scope and execs in place, so the child pid is the
scoped command and the child still leads its own session and process group. `spawn_scoped` waits
until `/proc/<pid>/cgroup` names the scope before returning; the client sends `initialize` only
after that. A launcher that exits first, or does not join within `join_timeout`, is killed, its
unit is stopped and `LaunchBoundaryUnavailableError` is raised. A provider that dies after the
join is an ordinary `ProcessExitedError`.

## Boundary errors

`LaunchBoundaryUnavailableError` (code `LAUNCH_BOUNDARY_UNAVAILABLE`; `contained` False when the
started launcher could not be proven gone) covers: invalid `XDG_RUNTIME_DIR`, `systemd-run` missing
or exiting before the scope exists, no user manager (systemctl cannot be queried), scope join
timeout. The client raises it as `LaunchBoundaryError`, which is both an `AppServerError` and a
`LaunchBoundaryUnavailableError` and is not a `LaunchError`: it is never a provider failure and
live execution must be refused. The quota observer raises `CodexQuotaBoundaryError` (a
`CodexQuotaProcessError`). The adapter maps boundary, busy and leftover failures to typed
`CodexNonProviderError` exceptions, never to a provider failure.

## Teardown and `process_terminated`

`AppServerClient.close()` keeps the stdin-close, SIGTERM, SIGKILL ladder on the process group,
then stops the unit and verifies its cgroup. `TerminationReport.group_gone` (the field the adapter
maps to `process_terminated`) means exactly "the scope cgroup is empty" when the launch was
scoped (a failed observation is False); `TerminationReport.scope_unit` names the unit. Without a
scope, behavior and meaning are unchanged (process group has no live member).

Empty means: the unit is not loaded, or `ControlGroup` is empty on an inactive unit, or the
cgroup's `cgroup.events` reads `populated 0` (read under `ScopeSettings.cgroup_root`, default
`/sys/fs/cgroup`), or the cgroup directory is gone. `populated` covers descendant cgroups, which
matters: the delegated user subtree lets a process in the scope create a child cgroup and move
into it, so the scope's own `cgroup.procs` can be empty while the tree is populated and must
never be used as proof. An unreadable `cgroup.events`, a missing `populated` key or any other
read error is not proof and reports False. `stop_unit_and_prove_empty` stops the unit
(`systemctl --user stop`, bounded by `stop_timeout`), and if the tree is still populated sends
SIGKILL to the whole unit (`systemctl --user kill --kill-whom=all --signal=SIGKILL`, which also
reaches child cgroups) before giving up. A start cancelled during the spawn still reports
`group_gone` False (unverified) as before.

Before spawning, `spawn_scoped` refuses (boundary error) when a unit of the same name is already
loaded, so a failed launch never stops a unit it did not create; `systemd-run` and `env` must both
be executable files or the launch is a boundary error rather than an early provider exit.

## Quota observer

`CodexQuotaSettings.scope = ScopeSettings()` opts in: `observe_codex_quota` takes the profile lock
(clearing leftover units), regenerates the config and runs the app-server in a scope, and releases
the lock when it ends, including on cancellation. Busy raises `CodexQuotaProfileBusyError` (with
`holder`) before anything is written or started. `scope=None` keeps the previous direct, unlocked
launch (existing tests).

## Verification notes

- The environment test launches `/usr/bin/env` in a real scope and compares its exact output with
  `build_child_environment`; the descriptor test reads `fstat` and `/proc/self/fd` inside the scope.
- The crash test (`tests/scope_runner_process.py`) SIGKILLs a runner that holds the lock while its
  scoped fake app-server lives: acquisition reports busy with the unit named, then succeeds after
  the unit is stopped and its cgroup proven empty.
- Real-scope tests skip only when no scope can be created in the user manager
  (`tests/unit/scope_support.py`); each uses a unique profile id and stops its units on teardown.
- A TERM-ignoring child that moves into a sub-cgroup of its scope is reported not empty until the
  SIGKILL escalation empties the tree (real scope).
- The `kill` escalation, unprovable leftover and unreadable or incomplete `cgroup.events` paths use
  a fake `systemctl` with an explicit `cgroup_root`.
