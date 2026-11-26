# Live operator helpers

Owner-run helpers for operating a live Product root from a terminal. They are not part of the
installed package and change no product behavior. Run them from the repository root with
`uv run --locked python -I scripts/live/<script>`.

| Script | Purpose |
| --- | --- |
| `make_command.py` | Write one immutable START or STOP RuntimeCommand request with fresh timestamps. |
| `api.py` | Send one Product API request (submit, list, read, review, cancel, resume) in-process. |
| `watch.sh` | Wait for a Task or owner change, owner process exit or a heartbeat, whichever comes first. |
| `start_diag.py` | Run the same live START with content-free child diagnostics appended to a log file. |
| `merge_result.py` | Merge the approved (latest, rework-aware) result commit of a COMPLETED Task from the Project clone into the local branch (`--dry-run` first; never pushes). |

Typical sequence (see [MASTER_PLAN section 371](../../docs/MASTER_PLAN.md) for the first live run):

```sh
export ROOT=/home/sr/.local/share/agent-harness/product RUNTIME_ID=runtime.main
export BINDING=project.agent-harness:9:snapshot.agent-harness-8
uv run --locked python -I scripts/live/api.py POST /api/v1/product/projects/project.agent-harness/tasks task.json
uv run --locked python -I -m agent_harness.control_plane.operator --state-root $ROOT --runtime-id $RUNTIME_ID product-runtime-inspect
uv run --locked python -I scripts/live/make_command.py START $RUNTIME_ID command.start-N <last_generation> start.json
uv run --locked python -I -m agent_harness.control_plane.operator --state-root $ROOT --runtime-id $RUNTIME_ID product-runtime-start --live-codex --input start.json
scripts/live/watch.sh <task_id> <owner_pid> 600
uv run --locked python -I scripts/live/merge_result.py <task_id> --dry-run   # after approval
```

Keep request files somewhere durable: an unresolved START or STOP may only be retried with the
exact same file.
