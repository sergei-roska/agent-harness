# Task workspaces (M2-03c)

Status: implemented in `src/agent_harness/core/workspaces.py` and gated before Product runner
recovery can return READY. Project repository settings remain an explicit module-local model and
are not persisted. Design authority: decision D4 of
[M2_INTEGRATION_DESIGN.md](M2_INTEGRATION_DESIGN.md) and the review note in
[MASTER_PLAN.md](MASTER_PLAN.md) about filter and diff drivers.

## Model

- `ProjectRepositorySettings(project_id, repository_path, base_branch)`: an absolute path to a
  local main working tree (or bare repository) and the branch Tasks start from. Configuration, not
  discovered.
- `WorkspaceSettings(path, identity_name, identity_email, command_timeout_seconds,
  inspect_max_bytes)`: the explicit `PATH` for git (nothing is read from the process
  environment), the commit identity (default `Agent Harness <harness@localhost>`), a per-command
  timeout (120 s) and the per-section inspect bound (32 KiB).
- `WorkspaceManager(state_root, project, settings)`: one manager per Project. `state_root` must be
  an existing canonical absolute directory. The manager creates, mode 0700, `workspaces/`,
  `workspace-records/` and `git-home/` (an empty directory used as `HOME`).

## Operations

| Operation | Behavior |
| --- | --- |
| `create(task_id)` | Worktree at `<state_root>/workspaces/<task_id>` (0700) on new branch `harness/<task_id>` from the base branch. Refuses an existing directory or branch that has no record. Re-create of the same recorded workspace verifies it and returns the same record. A record for other project settings, or a removed workspace, is a conflict. |
| `resolve(ref)` | The one resolver from reference `task-workspace:<task_id>` (`workspace_ref(task_id)`) to the absolute workspace path. Has the `Callable[[str], Path]` shape of the Codex adapter `workspace_resolver`. Verifies integrity and repository configuration on every call; any failure raises, which the adapter reports as an unresolved workspace. |
| `checkpoint(task_id, message)` | `git add -A` (never `-f`, so ignored files stay out), then a commit if the index differs from HEAD. Returns the commit id or `"no change"`. |
| `inspect(task_id)` | Status, commits since the recorded base commit and a diff stat against it. Each section is bounded by `inspect_max_bytes` with a truncation flag; the reader keeps at most that much of a command's output. |
| `remove(task_id)` | See "What remove deletes" below. Idempotent once removed. |

Typed errors (all `WorkspaceError`): `WorkspaceInvalidInput`, `WorkspaceConflict`,
`WorkspaceNotFound`, `WorkspaceIntegrityError`, `UnsafeRepositoryConfig`, `WorkspaceDirtyError`,
`GitCommandError`.

## What remove deletes

`remove` is allowed only when all of these hold: `git status` is empty (no modified, staged or
untracked-not-ignored paths), the index holds no embedded-repository gitlink, and a filesystem scan
(symlinks never followed, at most 1,000,000 entries; larger trees count as a hit) finds no `.git`
file or directory anywhere below the workspace root other than the root `.git`, ignored or not.
Otherwise it raises `WorkspaceDirtyError` and deletes nothing.

When allowed, it deletes:
- the entire workspace directory `<state_root>/workspaces/<task_id>`, including ignored files
  (build outputs, caches, `.env`-style files); ignored content is not preserved, a symlink is
  removed as a link and its target is left alone;
- the worktree metadata `<repository git dir>/worktrees/<name>`.

It never deletes, moves or rewrites the branch `harness/<task_id>`, any commit, the base branch or
the user's repository files, and it never pushes or merges. The state record is kept and marked
`REMOVED`, so the Task id cannot be created again.

## Records

`<state_root>/workspace-records/<task_id>.json` (0600, atomic replace, fsync) holds the project id,
repository path, repository git directory, the recorded worktree git directory
(`<repository git dir>/worktrees/<name>`), workspace path, branch, base branch, base commit and a
state (`ACTIVE` or `REMOVED`). Product records also retain bounded device/inode identities for the
workspace, worktree git directory, source repository and source repository git directory. Every
Product operation validates these identities using no-follow path checks, verifies that the
source repository's current `.git` directory or gitfile resolves to the recorded source git
directory, and checks the exact workspace `.git` target. A bare source repository remains valid
when its root is the recorded Git directory and it has no `.git` entry. Legacy Product records
without all four identities fail closed; the non-Product record payload remains byte-compatible.
ProductRunner recovery calls the read-only
`validate_binding(task_id)` gate even on a path that would otherwise return READY. The record is
written only after git created the worktree and is read back with strict key and consistency checks.
It lives outside the workspace; the workspace `.git` file is never trusted. Mutating operations
serialize on a `flock` of `workspace-records/.lock`.

## Hardening of every git invocation

The workspace is the provider's writable root, so its contents (`.git` file, `.gitattributes`,
nested repositories, file names) are untrusted input to git.

- Environment built from scratch: `PATH` (from settings), `HOME` and `XDG_CONFIG_HOME` set to the
  empty Harness-owned `git-home`, `GIT_CONFIG_NOSYSTEM=1`, `GIT_CONFIG_GLOBAL=/dev/null`,
  `GIT_TERMINAL_PROMPT=0`, `GIT_PAGER=cat`, `GIT_OPTIONAL_LOCKS=0`, `LANG=C`. No inherited variable.
- No shell. Absolute git executable resolved once from the configured `PATH`. Own process group;
  the group is killed on timeout and after every command (no background `gc` or helper survives).
- Workspace commands always pass `--git-dir=<recorded worktree gitdir>` and
  `--work-tree=<workspace>`; git never discovers a repository from the untrusted directory.
- Always `-c core.hooksPath=/dev/null -c core.fsmonitor=false`, plus `core.attributesFile` and
  `core.excludesFile` set to `/dev/null`, `commit.gpgsign=false`, `tag.gpgsign=false`,
  `gc.auto=0`, `maintenance.auto=false`, `protocol.allow=never`, `submodule.recurse=false`,
  `worktree.useRelativePaths=false` (the recorded gitdir must be the absolute form) and an
  explicit `user.name` / `user.email`. Because `-c` travels to child git processes, a nested
  repository's own `core.fsmonitor` or hooks are neutralized too (tested against plain git, which
  does start the nested program).
- `diff` commands use `--no-ext-diff --no-textconv`; status and diff use `--ignore-submodules=all`
  so git never runs inside an embedded repository to compare it.
- Before each operation the workspace `.git` must be a regular file (opened without following
  symlinks) whose content is exactly `gitdir: <recorded gitdir>` in canonical form, and the
  recorded gitdir must exist. Any difference raises `WorkspaceIntegrityError`; no git command runs
  against the changed workspace.

## Filter, diff and merge drivers

A workspace `.gitattributes` can select a `filter`, `diff` or `merge` driver that the repository's
own configuration defines, and git would run that command on `add`, `diff`, checkout and status.
Neutralizing every individual driver is not possible from the command line, so the rule is: at
`create` time and before every operation (`resolve`, `checkpoint`, `inspect`, `remove`) the
effective configuration (repository, worktree and included files; no system or global file) is read
with `git config --list -z` under the hardened environment, and the repository is refused with
`UnsafeRepositoryConfig` if it defines any `filter.*`, `diff.*.command`, `diff.*.textconv` or
`merge.*.driver` key (section and variable names are case-insensitive). Other keys, such as
`diff.<name>.binary` or `merge.<name>.name`, are allowed. `diff.external` is not refused because
`--no-ext-diff` neutralizes it. Consequence: repositories using content filters such as Git LFS are
unsupported until a later decision.

Tests use marker files to prove that driver, hook, fsmonitor, gpg-program and nested-repository
commands never run, each with a control showing that plain git does run them.

## Crash windows and limits

- A crash after the worktree is created and before its record is written leaves a directory (and
  branch) with no record; `create` then refuses (`WorkspaceConflict`) and needs operator cleanup
  (`git worktree remove --force`, `git worktree prune`). This fails closed.
- A crash after `worktree remove` and before the `REMOVED` record: `remove` is re-invoked and
  completes the record.
- `remove` cleanliness is the Harness's own check, because `git worktree remove` would run
  `git status` against the untrusted workspace `.git` file; the removal itself is forced after
  that check. Between the check and the removal the workspace must not be running an agent.
- Embedded repositories are committed as bare gitlinks (their contents are not committed) and,
  like any nested `.git` anywhere in the workspace, block automatic removal.
- A failed `create` rolls back what that call made, after it had verified that neither the
  directory nor the branch existed: it removes the new workspace directory, the new worktree
  metadata entry (found by its back-link to this workspace; other and stale worktrees of the
  repository are left alone) and the new branch (only while it still points at the base commit).
  This is the one place the Harness deletes a branch, and only a branch the same call created.
  Rollback is best effort and the original error is raised. A process crash cannot roll back, see
  the first item.
- An agent-written `.gitmodules` with a command-valued `submodule.<name>.update` (`!cmd`) makes
  `git commit` fail, so `checkpoint` raises `GitCommandError` on every attempt while the file
  exists. Nothing is executed (tested). The runner must treat a `checkpoint` `GitCommandError` as a
  Task block that needs a decision, not retry it blindly.
- Open: the pinned Project `workspace_ref` is one value per Project, while workspaces are per Task.
  A runner must either pass a per-Task reference, or bind the resolver to the current Task, when it
  builds provider requests; this module only provides the per-Task reference format.
- Checks: `uv run --locked pytest tests/unit/test_task_workspaces.py -q`.
