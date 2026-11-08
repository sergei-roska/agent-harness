"""Disposable runner process for the scope crash test.

Takes the profile lock, starts the fake app-server in a scope, tells the parent which unit and
pid it got and then idles until it is killed. Arguments: profiles_root profile_id launch_id
fake_server ready_file.
"""

from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path

from agent_harness.providers.codex.client import (
    AppServerClient,
    LaunchSpec,
    OutgoingVerdict,
    TerminationReport,
)
from agent_harness.providers.codex.launch import (
    ProfileBusy,
    ScopeLaunch,
    ScopeSettings,
    acquire_profile,
)


async def main() -> int:
    root, profile, launch_id, fake, ready = sys.argv[1:6]
    settings = ScopeSettings()
    lock = await acquire_profile(settings, Path(root), profile)
    if isinstance(lock, ProfileBusy):
        return 3
    scope = ScopeLaunch(settings, lock, launch_id)
    spec = LaunchSpec(
        argv=(sys.executable, "-I", fake, "app-server"), env={}, cwd=root, scope=scope
    )
    client: AppServerClient[TerminationReport] = AppServerClient(
        spec, check_outgoing=lambda m, p: OutgoingVerdict(True)
    )
    await client.start()
    await client.call("test/ignoreStdinClose")
    payload = {"unit": scope.unit_full, "pid": client.pid}
    Path(ready).write_text(json.dumps(payload))
    while True:
        time.sleep(1)


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
