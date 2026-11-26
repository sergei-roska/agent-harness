"""Fixed fake-only child entrypoint for one Product Runtime generation."""

from __future__ import annotations

import argparse
import asyncio
import re
import sys
from collections.abc import Sequence
from pathlib import Path

from pydantic import TypeAdapter, ValidationError

from agent_harness.contracts.common import OpaqueId
from agent_harness.contracts.runtime import RuntimeExecutionBasis
from agent_harness.runtime.product_launch_binding import ProductRuntimeLaunchBinding
from agent_harness.runtime.product_owner import ProductRuntimeOwnerLoop, ProductRuntimeOwnerResult
from agent_harness.runtime.product_startup import start_product_runtime

_ID = TypeAdapter(OpaqueId)
_DIAGNOSTIC_MAX_LINES = 20
_DIAGNOSTIC_MAX_CHARS = 300
_SECRET_PATTERN = re.compile(
    r"(?i)(bearer\s+\S+|sk-[a-z0-9_-]+|(token|secret|password|api[_-]?key)\s*[=:]\s*\S+)"
)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m agent_harness.runtime.product_owner_process",
        allow_abbrev=False,
        add_help=False,
        description="Run one fake-only Product Runtime child generation.",
    )
    parser.add_argument("--state-root", action="append", required=True)
    parser.add_argument("--runtime-id", action="append", required=True)
    parser.add_argument("--start-command-id", action="append", required=True)
    parser.add_argument("--root-device", action="append", type=_identity_value, required=True)
    parser.add_argument("--root-inode", action="append", type=_identity_value, required=True)
    parser.add_argument("--manifest-device", action="append", type=_identity_value, required=True)
    parser.add_argument("--manifest-inode", action="append", type=_identity_value, required=True)
    parser.add_argument("--manifest-sha256", action="append", required=True)
    parser.add_argument("--control-device", action="append", type=_identity_value, required=True)
    parser.add_argument("--control-inode", action="append", type=_identity_value, required=True)
    parser.add_argument("--resource-digest", action="append", type=_digest_value, required=True)
    parser.add_argument(
        "--provider-runtime-digest",
        action="append",
        type=_provider_runtime_digest_value,
        required=True,
    )
    parser.add_argument(
        "--execution-basis",
        action="append",
        type=_execution_basis_value,
        required=True,
    )
    return parser


def _identity_value(value: str) -> int:
    if (
        not value.isascii()
        or not value.isdecimal()
        or not value
        or len(value) > 20
        or (len(value) > 1 and value.startswith("0"))
    ):
        raise argparse.ArgumentTypeError("filesystem identity is invalid")
    parsed = int(value)
    if parsed > 2**64 - 1:
        raise argparse.ArgumentTypeError("filesystem identity is invalid")
    return parsed


def _digest_value(value: str) -> str:
    if (
        not value.isascii()
        or len(value) != 64
        or any(character not in "0123456789abcdef" for character in value)
    ):
        raise argparse.ArgumentTypeError("fixed resource digest is invalid")
    return value


def _provider_runtime_digest_value(value: str) -> str:
    if value == "ABSENT":
        return value
    try:
        return _digest_value(value)
    except argparse.ArgumentTypeError as error:
        raise argparse.ArgumentTypeError("provider-runtime digest is invalid") from error


def _execution_basis_value(value: str) -> RuntimeExecutionBasis:
    if value not in (
        "FIXED_FAKE_V1",
        "CODEX_PROCESS_BOUND_V1",
        "CODEX_PROCESS_BOUND_SYSTEMD_TEST_V1",
    ):
        raise argparse.ArgumentTypeError("execution basis is invalid")
    return value  # type: ignore[return-value]


def _canonical_state_root(value: str) -> Path:
    if len(value) > 4096:
        raise ValueError("state root exceeds the supported bound")
    root = Path(value)
    if not root.is_absolute() or root.resolve(strict=True) != root or not root.is_dir():
        raise ValueError("state root is not a canonical directory")
    return root


def _diagnostic_lines(error: BaseException | None, status: str | None) -> list[str]:
    """Bounded `Type: message` chain, or the final owner status when no exception was raised."""
    lines: list[str] = []
    seen: set[int] = set()
    current = error
    while current is not None and id(current) not in seen:
        if len(lines) >= _DIAGNOSTIC_MAX_LINES:
            break
        seen.add(id(current))
        try:
            message = " ".join(str(current).split())
        except Exception:
            message = "message unavailable"
        line = f"{type(current).__qualname__}: {message}" if message else type(current).__qualname__
        line = _SECRET_PATTERN.sub("[redacted]", line)
        lines.append(line[:_DIAGNOSTIC_MAX_CHARS])
        current = current.__cause__ or (
            None if current.__suppress_context__ else current.__context__
        )
    if error is None and status is not None:
        lines.append(f"Product owner result status: {status}"[:_DIAGNOSTIC_MAX_CHARS])
    return lines


def _emit_failure(error: BaseException | None = None, *, status: str | None = None) -> int:
    try:
        for line in _diagnostic_lines(error, status):
            print(line, file=sys.stderr)
        print(
            "Product Runtime child did not reach a verified STOPPED state",
            file=sys.stderr,
        )
    except OSError:
        pass
    return 2


def main(argv: Sequence[str] | None = None) -> int:
    """Run only the fixed Product child lifecycle; imports perform no work."""
    return _main(argv, offline_composition=None)


def _offline_test_main(argv: Sequence[str] | None = None) -> int:
    """Private fixed child bootstrap for the pinned offline fake composition."""
    from agent_harness.runtime.product_offline_composition import (
        ProductOfflineComposition,
    )

    return _main(argv, offline_composition=ProductOfflineComposition())


def _systemd_test_main(argv: Sequence[str] | None = None) -> int:
    """Private child bootstrap for the real-systemd fake-AppServer test mode."""
    from agent_harness.runtime.product_systemd_fake_composition import (
        ProductSystemdFakeComposition,
    )

    return _main(argv, offline_composition=ProductSystemdFakeComposition())


def _live_main(argv: Sequence[str] | None = None) -> int:
    """Explicit live child bootstrap: pinned real Codex binary, never the default."""
    from agent_harness.runtime.product_live_composition import ProductLiveCodexComposition

    return _main(argv, offline_composition=ProductLiveCodexComposition())


def _main(argv: Sequence[str] | None, *, offline_composition: object | None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    argument_lists = (
        args.state_root,
        args.runtime_id,
        args.start_command_id,
        args.root_device,
        args.root_inode,
        args.manifest_device,
        args.manifest_inode,
        args.manifest_sha256,
        args.control_device,
        args.control_inode,
        args.resource_digest,
        args.provider_runtime_digest,
        args.execution_basis,
    )
    if any(len(values) != 1 for values in argument_lists):
        parser.error("each required option must be supplied exactly once")
    try:
        state_root = _canonical_state_root(args.state_root[0])
        runtime_id = _ID.validate_python(args.runtime_id[0])
        start_command_id = _ID.validate_python(args.start_command_id[0])
        launch_binding = ProductRuntimeLaunchBinding(
            root_device=args.root_device[0],
            root_inode=args.root_inode[0],
            manifest_device=args.manifest_device[0],
            manifest_inode=args.manifest_inode[0],
            manifest_sha256=args.manifest_sha256[0],
            control_device=args.control_device[0],
            control_inode=args.control_inode[0],
            resource_digest=args.resource_digest[0],
            provider_runtime_digest=args.provider_runtime_digest[0],
            execution_basis=args.execution_basis[0],
        )
    except (OSError, RuntimeError, ValueError, TypeError, ValidationError) as error:
        return _emit_failure(error)

    try:
        generation = start_product_runtime(
            state_root,
            runtime_id,
            start_command_id,
            expected_launch_binding=launch_binding,
            _offline_composition=offline_composition,
        )
    except (Exception, KeyboardInterrupt) as error:
        return _emit_failure(error)

    try:
        result: ProductRuntimeOwnerResult = asyncio.run(
            ProductRuntimeOwnerLoop(generation).run_until_stopped()
        )
    except (Exception, asyncio.CancelledError, KeyboardInterrupt) as error:
        return _emit_failure(error)
    return 0 if result.status == "STOPPED" else _emit_failure(status=result.status)


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = ["main"]
