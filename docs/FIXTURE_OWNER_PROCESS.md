# Fixture owner process

Status: independently accepted on 2026-10-27; control-only fixture ownership.
Task dispatch, execution recovery and product Runtime remain open.

The implementation follows the accepted [fixture owner process protocol](FIXTURE_OWNER_PROCESS_PROTOCOL.md).
It provides control-only ownership for an explicitly enabled, preprovisioned
fixture Runtime. It does not dispatch Tasks or invoke execution, provider, or
model code.

Import the API from its implementation module:

```python
from pathlib import Path

from agent_harness.runtime.fixture_owner import FixtureOwnerController

controller = FixtureOwnerController(
    Path("/path/to/existing/fixture-state"),
    "runtime.fixture",
    fixture_test_only=True,
)
inspection = controller.inspect()
```

The root must already contain the five accepted fixture databases for that
Runtime. The controller does not provision or repair them. `inspect()` returns
the sampled control head, retained owner process observation, and a
nonblocking owner-lock probe. Samples are not atomic. A lock probe may create
the fixed `runtime-owner.lock` file.

To submit a command, construct an accepted `RuntimeCommand` and pass it to
`controller.start(command)` or `controller.stop(command)`. Both methods return
the latest command record, the original registration receipt for that call,
and a fresh inspection. `start()` may launch the fixed installed owner module
for an eligible unbound START. `stop()` only registers and observes; the owner
process performs the control transition. A timed-out result leaves the durable
command state authoritative and does not prove that no later acknowledgment
will occur.

Run the focused implementation checks with:

```sh
uv run --locked pytest -q tests/unit/test_fixture_owner.py
```

The owner refuses a new generation when an earlier owner remains nonterminal,
even if its process is definitely absent. A terminal owner still needs a fresh
ABSENT or DIFFERENT_IDENTITY observation; MATCH, zombie and UNKNOWN observations
block a new claim. Retained dispatch intents or observation reports also block
START. This control-only process has no abandoned recovery or repair API.

Configuration history and pending submissions remain available before, during
and after ownership. This process never consumes them or invokes the preparer,
binder, graph, provider or model. The only new file it may create is the fixed
owner lock; the five databases must already exist. Standalone fixture APIs are
outside this owner's fence. Dispatch and execution draining require e4c3.

STOP retains the real owner lease through the durable BEGIN_STOP/CONFIRM_STOP
sequence and synchronous cleanup. A retained eligible BEGIN_STOP proof permits
late confirmation of already settled control work after the command deadline.
A signal or uncertain cleanup attempts REQUIRE_RECOVERY while identity and
resources remain valid, then exits without claiming successful settlement.
A durable STOPPED receipt and observed process/lock release are separate facts.

The internal child entry uses installed Python 3.13 on the supported Linux local
ownership boundary with isolated imports, an empty environment and closed
inherited descriptors. It is not a supported operator command. Parent exit does
not terminate the child. The ephemeral SHA-256 fingerprint checks continuity of
the canonical root and five primary file identities; checkpointed validation
does not eliminate hostile same-UID namespace races.

Acceptance passed 39 focused and 1371 frozen full-suite tests (360.72 s), locked
sync, Ruff lint/format, standard and clean mypy over 110 files, wheel/sdist and
an isolated source-external installed-wheel lifecycle/replay/restart/refusal
smoke with 47 exact locked runtime pins. Prior 203 package exports, 85 public
schema exposures, 118 direct schemas and all 51 existing source files remain
unchanged. Independent review also verified early STOP before READY and
malformed escaped commands rejected before clocks or IO. Structural checks and
independent process/lifetime/authority acceptance passed.
