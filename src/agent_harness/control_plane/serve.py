"""Loopback entry point for the local Control Plane, optionally with a fixture Runtime root."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import uvicorn

from agent_harness.control_plane.app import create_app
from agent_harness.control_plane.fixture_root import FixtureRootError
from agent_harness.core.fixture_scenario import FIXTURE_SCENARIOS

LOOPBACK_HOST = "127.0.0.1"


def _port(value: str) -> int:
    if not value.isascii() or not value.isdigit() or not 1 <= int(value) <= 65535:
        raise argparse.ArgumentTypeError("port must be an integer from 1 to 65535")
    return int(value)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m agent_harness.control_plane.serve",
        description="Serve the local Agent Harness Control Plane on 127.0.0.1.",
    )
    parser.add_argument("--port", type=_port, default=8000)
    parser.add_argument(
        "--fixture-root",
        default=None,
        help="absolute path of the offline fixture Runtime root; created when absent",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    arguments = build_parser().parse_args(argv)
    root: Path | None = None
    if arguments.fixture_root is not None:
        root = Path(arguments.fixture_root)
        if not root.is_absolute():
            print("Error: --fixture-root must be an absolute path.", file=sys.stderr)
            return 2
    try:
        enabled_scenarios = FIXTURE_SCENARIOS if root is not None else ("SUCCESS",)
        application = create_app(root, port=arguments.port, enabled_scenarios=enabled_scenarios)
    except FixtureRootError as error:
        print(f"Error: {error}.", file=sys.stderr)
        return 2
    uvicorn.run(
        application,
        host=LOOPBACK_HOST,
        port=arguments.port,
        proxy_headers=False,
        server_header=False,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
