"""Codex profile status for the Control Plane (M2-U2).

Reads the catalog profile definitions and each profile's local credential eligibility record
(state, fixed reason code and revision only). It never starts a process, never calls the provider,
never reads auth.json and returns no paths other than the configured profiles root used in the
displayed owner commands. Quota observations are not persisted by the Harness yet, so quota and
billing are reported as unknown instead of being inferred. The `actions` block states only whether
each account operation is composed here; the operations themselves live in codex_profile_operations.
"""

from __future__ import annotations

import shlex
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from agent_harness.providers.codex.credential_store import (
    CodexCredentialStore,
    CredentialRecordMissingError,
)
from agent_harness.providers.codex.identity import PROVIDER_ID
from agent_harness.state.interfaces import StorageCorruptionError, UnsupportedStorageFormat

_OPERATOR = "python -m agent_harness.control_plane.operator codex-profile"
_BINARY_PLACEHOLDER = "<pinned-codex-binary>"
_ROOT_PLACEHOLDER = "<profiles-root>"
_CREDIT_REASON = (
    "Credit use stays off. Enabling it needs the spending guard, which is not implemented."
)


def login_command(profiles_root: Path, codex_binary: Path, profile_id: str) -> str:
    """The exact terminal command that logs one profile in; the Harness never runs it."""
    home = shlex.quote(f"{profiles_root}/{profile_id}/codex")
    return f"env -i CODEX_HOME={home} {shlex.quote(str(codex_binary))} login"


def _commands(profiles_root: Path | None, codex_binary: Path | None) -> dict[str, str]:
    root = str(profiles_root) if profiles_root is not None else _ROOT_PLACEHOLDER
    binary = str(codex_binary) if codex_binary is not None else _BINARY_PLACEHOLDER
    quoted_root = root if profiles_root is None else shlex.quote(root)
    quoted_binary = binary if codex_binary is None else shlex.quote(binary)
    return {
        "login": f"env -i CODEX_HOME={quoted_root}/<profile>/codex {quoted_binary} login",
        "observe": f"{_OPERATOR} observe <profile> --profiles-root {quoted_root}",
        "verify": f"{_OPERATOR} verify <profile> --profiles-root {quoted_root}",
    }


def _unavailable_action(reason: str | None) -> dict[str, Any]:
    return {"available": reason is None, "reason_code": reason}


def _actions(
    item: Any,
    profiles_root: Path | None,
    codex_binary: Path | None,
    verifier_composed: bool,
) -> dict[str, Any]:
    if profiles_root is None:
        shared: str | None = "PROVIDER_RUNTIME_NOT_CONFIGURED"
    elif item.profiles_root_ref != str(profiles_root):
        shared = "PROFILE_ROOT_MISMATCH"
    else:
        shared = None
    return {
        "observe": _unavailable_action(shared),
        "verify": _unavailable_action(
            shared or (None if verifier_composed else "CHECK_NOT_COMPOSED")
        ),
        "login": _unavailable_action(
            shared or (None if codex_binary is not None else "CODEX_BINARY_NOT_CONFIGURED")
        ),
        "disable": _unavailable_action(shared or (None if item.enabled else "ALREADY_DISABLED")),
    }


def _unavailable(reason: str) -> dict[str, Any]:
    return {
        "available": False,
        "state": None,
        "reason_code": reason,
        "revision": None,
        "updated_at": None,
    }


def _credential(profiles_root: Path | None, profile_id: str, root_ref: str) -> dict[str, Any]:
    if profiles_root is None:
        return _unavailable("PROVIDER_RUNTIME_NOT_CONFIGURED")
    if root_ref != str(profiles_root):
        return _unavailable("PROFILE_ROOT_MISMATCH")
    try:
        store = CodexCredentialStore.open_existing(profiles_root / profile_id, profile_id)
        record = store.read()
    except CredentialRecordMissingError:
        return _unavailable("RECORD_MISSING")
    except (StorageCorruptionError, UnsupportedStorageFormat):
        return _unavailable("RECORD_CORRUPT")
    except Exception:
        return _unavailable("STORE_UNAVAILABLE")
    return {
        "available": True,
        "state": record.state,
        "reason_code": record.reason_code,
        "revision": record.revision,
        "updated_at": record.updated_at,
    }


def read_codex_profiles(resources: Any, *, verifier_composed: bool = False) -> dict[str, Any]:
    """Return the Codex profile status document for the Product API."""
    observation = getattr(resources, "provider_runtime_observation", None)
    settings = getattr(observation, "settings", None)
    profiles_root: Path | None = getattr(settings, "profiles_root", None)
    codex_binary: Path | None = getattr(settings, "codex_binary", None)
    entries = []
    for item in resources.catalog.list_profiles():
        if item.profile.provider_id != PROVIDER_ID:
            continue
        profile_id = item.profile.profile_id
        entries.append(
            {
                "profile_id": profile_id,
                "display_name": item.profile.name,
                "enabled": item.enabled,
                "credential": _credential(profiles_root, profile_id, item.profiles_root_ref),
                "quota": {
                    "status": "UNKNOWN",
                    "reason_code": "NO_STORED_OBSERVATION",
                    "availability": None,
                    "observed_at": None,
                    "reset_at": None,
                    "source": None,
                    "freshness": "UNKNOWN",
                },
                "billing_class": "UNKNOWN",
                "credit_use": {
                    "allowed": bool(item.allow_credit_use),
                    "control": "DISABLED",
                    "reason": _CREDIT_REASON,
                },
                "actions": _actions(item, profiles_root, codex_binary, verifier_composed),
            }
        )
    return {
        "state": "AVAILABLE" if profiles_root is not None else "NOT_CONFIGURED",
        "reason_code": None if profiles_root is not None else "PROVIDER_RUNTIME_NOT_CONFIGURED",
        "read_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "commands": _commands(profiles_root, codex_binary),
        "profiles": sorted(entries, key=lambda entry: str(entry["profile_id"])),
    }
