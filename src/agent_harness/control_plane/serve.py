"""Loopback entry point for the local Control Plane, optionally with a fixture Runtime root."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import uvicorn
from pydantic import TypeAdapter, ValidationError

from agent_harness.contracts.common import OpaqueId
from agent_harness.control_plane.app import create_app
from agent_harness.control_plane.fixture_root import FixtureRootError
from agent_harness.control_plane.product_api import (
    PinnedProductTaskSnapshotSelector,
    ProductTaskApiCompositionError,
    ProductTaskSnapshotBinding,
    ProductTaskSubmissionService,
    open_existing_product_task_submission_service,
)
from agent_harness.core.fixture_scenario import FIXTURE_SCENARIOS

LOOPBACK_HOST = "127.0.0.1"
_ID = TypeAdapter(OpaqueId)


def _port(value: str) -> int:
    if not value.isascii() or not value.isdigit() or not 1 <= int(value) <= 65535:
        raise argparse.ArgumentTypeError("port must be an integer from 1 to 65535")
    return int(value)


def _product_snapshot_binding(value: str) -> ProductTaskSnapshotBinding:
    parts = value.split(":")
    if len(parts) != 3 or not parts[1].isascii() or not parts[1].isdigit():
        raise argparse.ArgumentTypeError("snapshot binding must be PROJECT_ID:REVISION:SNAPSHOT_ID")
    try:
        return ProductTaskSnapshotBinding(
            project_id=_ID.validate_python(parts[0], strict=True),
            project_revision=int(parts[1]),
            snapshot_id=_ID.validate_python(parts[2], strict=True),
        )
    except (ValidationError, TypeError, ValueError) as error:
        raise argparse.ArgumentTypeError(
            "snapshot binding must be PROJECT_ID:REVISION:SNAPSHOT_ID"
        ) from error


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m agent_harness.control_plane.serve",
        description="Serve the local Agent Harness Control Plane on 127.0.0.1.",
    )
    parser.add_argument("--port", type=_port, default=8000)
    roots = parser.add_mutually_exclusive_group()
    roots.add_argument(
        "--fixture-root",
        default=None,
        help="absolute path of the offline fixture Runtime root; created when absent",
    )
    roots.add_argument(
        "--product-state-root",
        default=None,
        help="existing absolute Product Runtime state root; never created or migrated",
    )
    parser.add_argument("--product-runtime-id", default=None)
    parser.add_argument(
        "--product-snapshot-binding",
        type=_product_snapshot_binding,
        action="append",
        default=[],
        metavar="PROJECT_ID:REVISION:SNAPSHOT_ID",
        help="server-owned existing snapshot selection; repeat for selected Projects",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    arguments = parser.parse_args(argv)
    product_args = arguments.product_runtime_id is not None or bool(
        arguments.product_snapshot_binding
    )
    if arguments.product_state_root is None and product_args:
        parser.error(
            "--product-runtime-id and --product-snapshot-binding require --product-state-root"
        )
    if arguments.product_state_root is not None and (
        arguments.product_runtime_id is None or not arguments.product_snapshot_binding
    ):
        parser.error(
            "--product-state-root requires --product-runtime-id and at least one snapshot binding"
        )

    root: Path | None = None
    product_service: ProductTaskSubmissionService | None = None
    if arguments.product_state_root is not None:
        product_root = Path(arguments.product_state_root)
        if not product_root.is_absolute():
            print("Error: --product-state-root must be an absolute path.", file=sys.stderr)
            return 2
        try:
            selector = PinnedProductTaskSnapshotSelector(tuple(arguments.product_snapshot_binding))
        except ValueError:
            print("Error: Product snapshot bindings are invalid.", file=sys.stderr)
            return 2
        try:
            product_service = open_existing_product_task_submission_service(
                product_root,
                arguments.product_runtime_id,
                snapshot_selector=selector,
            )
        except ProductTaskApiCompositionError:
            print(
                "Error: existing Product API resources are unavailable or changed.", file=sys.stderr
            )
            return 2
    if arguments.fixture_root is not None:
        root = Path(arguments.fixture_root)
        if not root.is_absolute():
            print("Error: --fixture-root must be an absolute path.", file=sys.stderr)
            return 2
    try:
        enabled_scenarios = FIXTURE_SCENARIOS if root is not None else ("SUCCESS",)
        application = create_app(
            root,
            port=arguments.port,
            enabled_scenarios=enabled_scenarios,
            product_task_submission_service=product_service,
        )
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
