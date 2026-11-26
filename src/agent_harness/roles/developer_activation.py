"""Explicit activation of approved v1 Roles in a Harness-owned catalog."""

from __future__ import annotations

import argparse
import json
import os
import stat
import sys
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Final, Never

from pydantic import TypeAdapter, ValidationError

from agent_harness.contracts import RoleDefinition
from agent_harness.contracts.common import AwareUtcTimestamp, Name
from agent_harness.roles.developer import (
    DEVELOPER_APPROVED_SOURCE,
    DEVELOPER_REVISION,
    DEVELOPER_ROLE_ID,
    developer_role,
)
from agent_harness.roles.reviewer_tester import (
    REVIEWER_TESTER_APPROVED_SOURCE,
    REVIEWER_TESTER_REVISION,
    REVIEWER_TESTER_ROLE_ID,
    reviewer_tester_role,
)
from agent_harness.state.interfaces import SaveResult
from agent_harness.state.product_catalog import CatalogRole, ProductCatalog
from agent_harness.state.sqlite_product_catalog import SQLiteProductCatalog

_NAME_ADAPTER: Final = TypeAdapter(Name)
_TIME_ADAPTER: Final = TypeAdapter(AwareUtcTimestamp)


class DeveloperActivationError(Exception):
    """A fixed, sanitized refusal to activate an approved Role."""


@dataclass(frozen=True, slots=True)
class DeveloperActivationReceipt:
    role_id: str
    revision: int
    approved_source: str
    implementation_revision: int
    approval_event_sequence: int
    approval_actor: str
    approved_at: datetime
    created: bool


def activate_developer(
    catalog: ProductCatalog,
    actor: str,
    at: datetime,
    expected_events: int = 0,
) -> DeveloperActivationReceipt:
    """Register and approve only the exact source-defined Developer v1 revision."""
    return _activate_role(
        catalog,
        actor,
        at,
        expected_events,
        definition=developer_role(),
        role_id=DEVELOPER_ROLE_ID,
        revision=DEVELOPER_REVISION,
        approved_source=DEVELOPER_APPROVED_SOURCE,
        display_name="Developer",
    )


def activate_reviewer_tester(
    catalog: ProductCatalog,
    actor: str,
    at: datetime,
    expected_events: int = 0,
) -> DeveloperActivationReceipt:
    """Register and approve only the exact source-defined Reviewer/Tester v1 revision."""
    return _activate_role(
        catalog,
        actor,
        at,
        expected_events,
        definition=reviewer_tester_role(),
        role_id=REVIEWER_TESTER_ROLE_ID,
        revision=REVIEWER_TESTER_REVISION,
        approved_source=REVIEWER_TESTER_APPROVED_SOURCE,
        display_name="Reviewer/Tester",
    )


def _activate_role(
    catalog: ProductCatalog,
    actor: str,
    at: datetime,
    expected_events: int,
    *,
    definition: RoleDefinition,
    role_id: str,
    revision: int,
    approved_source: str,
    display_name: str,
) -> DeveloperActivationReceipt:
    normalized_actor, normalized_at = _validate_request(actor, at, expected_events)

    expected_definition = CatalogRole(role=definition, status="PRODUCT")
    created = False
    try:
        stored = catalog.get_role(role_id, revision)
        if stored is None:
            save_result = catalog.put_role(expected_definition, None)
            created = save_result is SaveResult.CREATED
            stored = catalog.get_role(role_id, revision)
        if stored is None or stored.definition != expected_definition:
            raise DeveloperActivationError(
                f"stored {display_name} definition conflicts with approved v1"
            )
        if stored.approval is None:
            if stored.approval_event_count > 0 and expected_events == 0:
                raise DeveloperActivationError(
                    f"{display_name} approval was revoked; an observed event count is required"
                )
            if stored.approval_event_count != expected_events:
                raise DeveloperActivationError(f"{display_name} approval event count is stale")
            catalog.approve_role(
                role_id,
                revision,
                actor=normalized_actor,
                at=normalized_at,
                expected_events=expected_events,
            )
            stored = catalog.get_role(role_id, revision)
        if stored is None or stored.definition != expected_definition or stored.approval is None:
            raise DeveloperActivationError(f"{display_name} approval could not be verified")
        return DeveloperActivationReceipt(
            role_id=role_id,
            revision=revision,
            approved_source=approved_source,
            implementation_revision=1,
            approval_event_sequence=stored.approval.sequence,
            approval_actor=stored.approval.actor,
            approved_at=stored.approval.approved_at,
            created=created,
        )
    except DeveloperActivationError:
        raise
    except Exception:
        raise DeveloperActivationError(
            f"{display_name} activation could not be completed"
        ) from None


def _validate_request(actor: object, at: object, expected_events: object) -> tuple[str, datetime]:
    if type(expected_events) is not int or expected_events < 0:
        raise DeveloperActivationError("expected event count is invalid")
    if not isinstance(at, datetime):
        raise DeveloperActivationError("actor or timestamp is invalid")
    try:
        normalized_actor = _NAME_ADAPTER.validate_python(actor)
        normalized_at = _TIME_ADAPTER.validate_python(at)
    except (ValidationError, TypeError, ValueError):
        raise DeveloperActivationError("actor or timestamp is invalid") from None
    return normalized_actor, normalized_at


def _validate_catalog_path(value: str) -> Path:
    path = Path(value)
    if not path.is_absolute() or "\x00" in value or os.path.realpath(value) != value:
        raise DeveloperActivationError("catalog path must be absolute and canonical")
    parent = path.parent
    try:
        parent_info = os.lstat(parent)
    except OSError:
        raise DeveloperActivationError("catalog parent is unavailable or unsafe") from None
    if (
        not stat.S_ISDIR(parent_info.st_mode)
        or parent_info.st_uid != os.geteuid()
        or stat.S_IMODE(parent_info.st_mode) != 0o700
        or os.path.realpath(parent) != str(parent)
    ):
        raise DeveloperActivationError("catalog parent is unavailable or unsafe")
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return path
    except OSError:
        raise DeveloperActivationError("catalog file is unavailable or unsafe") from None
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_uid != os.geteuid()
        or stat.S_IMODE(info.st_mode) != 0o600
        or os.path.realpath(path) != str(path)
    ):
        raise DeveloperActivationError("catalog file is unavailable or unsafe")
    return path


class _ArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> Never:
        del message
        raise DeveloperActivationError("invalid command arguments")


def _parse_args(arguments: list[str] | None) -> argparse.Namespace:
    parser = _ArgumentParser(prog="developer-activation")
    parser.add_argument("--catalog", required=True)
    parser.add_argument("--actor", required=True)
    parser.add_argument("--expected-events", type=int, default=0)
    parser.add_argument("--role", choices=("developer", "reviewer-tester"), default="developer")
    return parser.parse_args(arguments)


def main(arguments: list[str] | None = None) -> int:
    display_name = "Developer"
    activate = activate_developer
    try:
        options = _parse_args(arguments)
        if options.role == "reviewer-tester":
            display_name = "Reviewer/Tester"
            activate = activate_reviewer_tester
        activation_time = datetime.now(UTC)
        _validate_request(options.actor, activation_time, options.expected_events)
        catalog_path = _validate_catalog_path(options.catalog)
        old_umask = os.umask(0o077)
        try:
            catalog = SQLiteProductCatalog(catalog_path)
            receipt = activate(
                catalog,
                actor=options.actor,
                at=activation_time,
                expected_events=options.expected_events,
            )
            os.chmod(catalog_path, 0o600)
        finally:
            os.umask(old_umask)
        print(json.dumps(_receipt_dict(receipt), sort_keys=True, separators=(",", ":")))
        return 0
    except DeveloperActivationError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    except Exception:
        print(f"{display_name} activation failed", file=sys.stderr)
        return 2


def _receipt_dict(receipt: DeveloperActivationReceipt) -> dict[str, object]:
    return {
        "role_id": receipt.role_id,
        "revision": receipt.revision,
        "approved_source": receipt.approved_source,
        "implementation_revision": receipt.implementation_revision,
        "approval_event_sequence": receipt.approval_event_sequence,
        "approval_actor": receipt.approval_actor,
        "approved_at": receipt.approved_at.isoformat().replace("+00:00", "Z"),
        "created": receipt.created,
    }


if __name__ == "__main__":
    raise SystemExit(main())
