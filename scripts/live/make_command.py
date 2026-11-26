"""Write one immutable Product RuntimeCommand request for product-runtime-start/stop.

Usage: make_command.py START|STOP RUNTIME_ID COMMAND_ID TARGET_GENERATION OUT.json
       [--deadline-min N] [--actor user.owner]

START targets the inspected `last_generation`; STOP targets the current owner generation.
Retry an unresolved command only with the same file (same command ID and timestamps).
"""

from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("operation", choices=("START", "STOP"))
    parser.add_argument("runtime_id")
    parser.add_argument("command_id")
    parser.add_argument("target_generation", type=int)
    parser.add_argument("out")
    parser.add_argument("--deadline-min", type=int, default=60)
    parser.add_argument("--actor", default="user.owner")
    args = parser.parse_args()
    now = datetime.now(UTC).replace(microsecond=0)
    command = {
        "command": {
            "command_id": args.command_id,
            "runtime_id": args.runtime_id,
            "actor_ref": args.actor,
            "operation": args.operation,
            "target_generation": args.target_generation,
            "requested_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "deadline": (now + timedelta(minutes=args.deadline_min)).strftime(
                "%Y-%m-%dT%H:%M:%SZ"
            ),
        }
    }
    out = Path(args.out)
    if out.exists():
        raise SystemExit(f"refusing to overwrite {out}: retry with the existing request")
    out.write_text(json.dumps(command, indent=2) + "\n", encoding="ascii")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
