# Empty owner process

Status: independently accepted standalone M1-05c2 implementation on 2026-10-25. This is an empty local Runtime
owner only. It stores Runtime control facts and observations; it does not run
Tasks, providers, plugins, skills or child work.

## API

`agent_harness.runtime.EmptyOwnerController(state_root, runtime_id)` validates
an existing canonical state root and opens its `runtime-control.sqlite` file.
Construction does not launch a process. `start(command)` and `stop(command)`
accept strict `RuntimeCommand` values with the matching Runtime and operation.
They register the command before any launch and return a frozen schema-version
1 `EmptyOwnerCommandResult` with the current command, this call's registration
receipt, an inspection, `RESOLVED` or `TIMED_OUT`, and a candidate-spawn flag.
`inspect()` reads the control head, observes its retained owner process if any,
and probes the fixed owner lock. These separate samples are not atomic.

Registration has a separate one-second budget. The command wait/launch budget
is capped at five seconds and the request deadline. After that budget ends, the
controller takes one read-only final sample with a separate budget of up to 500
ms. A final non-PENDING command is `RESOLVED`, even if it completed after the
wait ended; a fresh PENDING record is `TIMED_OUT`. A failed final read raises a
typed storage error. The final sample does not register, retry, launch, or
change a command.

```python
from pathlib import Path

from agent_harness.runtime import EmptyOwnerController

controller = EmptyOwnerController(Path("/var/lib/my-harness"), "runtime.main")
inspection = controller.inspect()
```

Only a START call launches the fixed installed Python module. It uses the
current supported interpreter with isolated mode, an empty environment,
DEVNULL streams, closed descriptors, a new session, and the state root as its
working directory. A parent timeout does not kill or mark the owner. STOP only
registers and waits; the owner discovers it from the journal, settles its
empty-owner work, confirms it, then releases the fixed lock.

The process requires the supported Python 3.13 environment and an installed
package. The state root must already exist, be canonical, owned by the current
user and not group/other writable. The journal remains pinned to one Runtime
and `EMPTY_OWNER_ONLY`. No bootstrap route or launcher command is added.

## Boundaries and limits

The controller has a one-second command-registration budget and a separate
command wait/launch budget capped at five seconds and the command deadline.
Writes use a 50 ms SQLite busy timeout and at most 16 CAS attempts. Owner
discovery reads at most one page of 64 command revisions per loop iteration.
Signals set a flag; the owner attempts bounded recovery and does not send
signals to recorded PIDs. An abandoned generation is recoverable only after a
fresh ABSENT or DIFFERENT_IDENTITY observation while holding the real lock.
MATCH, including a zombie, and UNKNOWN refuse takeover.

This code does not prove process-tree containment, safe arbitrary child
execution, external-effect recovery, host-wide ownership across roots, or
protection from malicious same-UID code or filesystem replacement. Recovery
rules must not be reused for Tasks, providers or child effects.

## Checks

The process-focused tests use disposable state roots and real local subprocesses:

```sh
uv sync --locked
uv run --locked pytest -q tests/unit/test_empty_owner.py
uv run --locked ruff check .
uv run --locked ruff format --check .
uv run --locked mypy src tests
uv run --locked mypy --no-incremental src tests
uv run --locked pytest -q
uv build --wheel --sdist --out-dir dist
```

The isolated-entry test starts Python with `-I` and an empty environment and
checks that importing the control entry does not load the executable fake
provider or graph module. This is local package import evidence; it does not
validate a live provider or product Runtime.

## Acceptance evidence

Independent acceptance covers local EMPTY_OWNER_ONLY ownership/process control,
including composition with unchanged accepted c1 primitives. Thirty-eight final
focused tests passed, with three extra runs of the discovery-page STOP case.
The 872-test full run (307.96 s) preceded the final narrow constructor OSError
wrapper. That error-only delta passed its disappearing-root regression, the
focused suite, Ruff lint/format, standard and clean mypy, rebuilt wheel/sdist and
source-external installed-wheel process smoke. The later test-only STOP assertion
fix waits for the durable outcome and samples a fresh non-atomic inspection.
No full suite was run on the final source/test pair; independent review accepted
this bounded reuse of unchanged behavior evidence.

The installed-wheel smoke checked real START/STOP, empty child environment,
explicitly inheritable pipe exclusion and lock release after acknowledgment.
Independent checks matched all 58 installed dependency versions to uv.lock,
all 66 prior public schema exports and all 138 prior export names. Final source
checks and limitations are recorded in [Master Plan](MASTER_PLAN.md#41-m1-05c2-empty-owner-process-implementation).
No Task execution, provider isolation or arbitrary child containment is accepted.
