"""Disposable runner process for the adapter crash test.

Runs one adapter execute() against the fake Codex binary inside a real scope and waits for
the turn to end (the scenario hangs it), so the test can SIGKILL this process mid-turn.
Arguments: profiles_root codex_binary workspace.
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "unit"))

from test_codex_adapter import (  # noqa: E402
    FAST,
    make_attempt,
    make_request,
    make_snapshot,
)

from agent_harness.providers.codex.adapter import (  # noqa: E402
    CodexAdapterSettings,
    CodexAppServerAdapter,
)
from agent_harness.providers.codex.launch import ScopeSettings  # noqa: E402


async def main() -> int:
    root, binary, workspace = sys.argv[1:4]
    adapter = CodexAppServerAdapter(
        CodexAdapterSettings(
            codex_binary=Path(binary),
            profiles_root=Path(root),
            path="/usr/bin:/bin",
            workspace_resolver=lambda ref: Path(workspace),
            scope=ScopeSettings(),
            client_limits=FAST,
        )
    )
    await adapter.execute(make_request(timeout_seconds=300), make_snapshot(), make_attempt())
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
