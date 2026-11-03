"""Scriptable fake `codex app-server` for the quota observer tests (stdlib only).

Arguments: --scenario PATH (JSON), --log PATH (append every received line), --pid-file PATH.
Scenario keys: userAgent, account (object or null), requiresOpenaiAuth, rateLimits (response
body), rateLimitsError ({code, message}), hang (method name that never answers), exitOn
(method name that kills the process), config (false: answer config/read with a foreign layer).
The fake ignores the argv codex would receive.
"""

from __future__ import annotations

import json
import os
import sys
import time
import tomllib
from typing import Any


def emit(obj: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(obj) + "\n")
    sys.stdout.flush()


def main() -> None:
    argv = sys.argv[1:]
    options = dict(zip(argv[0::2], argv[1::2], strict=False))
    scenario = json.loads(open(options["--scenario"], encoding="utf-8").read())
    if "--pid-file" in options:
        open(options["--pid-file"], "w", encoding="utf-8").write(str(os.getpid()))
    log = open(options["--log"], "a", encoding="utf-8") if "--log" in options else None
    codex_home = os.environ["CODEX_HOME"]
    for raw in sys.stdin:
        if log is not None:
            log.write(raw)
            log.flush()
        message = json.loads(raw)
        method = message.get("method")
        if method is None or "id" not in message:
            continue
        rid = message["id"]
        if scenario.get("exitOn") == method:
            os._exit(3)
        if scenario.get("hang") == method:
            while True:
                time.sleep(1)
        if method == "initialize":
            emit(
                {
                    "id": rid,
                    "result": {
                        "userAgent": scenario.get("userAgent", "codex_cli_rs/9.9.9 (fake)"),
                        "codexHome": codex_home,
                    },
                }
            )
        elif method == "config/read":
            path = os.path.join(codex_home, "config.toml")
            config = tomllib.loads(open(path, encoding="utf-8").read())
            layers = [{"name": {"type": "user", "file": path, "profile": None}, "config": config}]
            if scenario.get("config") is False:
                layers.append({"name": {"type": "system", "file": "/etc/x"}, "config": {"a": 1}})
            emit({"id": rid, "result": {"config": config, "layers": layers}})
        elif method == "account/read":
            emit(
                {
                    "id": rid,
                    "result": {
                        "account": scenario.get("account"),
                        "requiresOpenaiAuth": scenario.get("requiresOpenaiAuth", False),
                        "workspaceRouting": None,
                    },
                }
            )
        elif method == "account/rateLimits/read":
            if "rateLimitsError" in scenario:
                err = scenario["rateLimitsError"]
                emit({"id": rid, "error": {"code": err["code"], "message": err["message"]}})
            else:
                emit({"id": rid, "result": scenario["rateLimits"]})
        else:
            emit({"id": rid, "error": {"code": -32601, "message": "method not found"}})
    os._exit(0)


if __name__ == "__main__":
    main()
