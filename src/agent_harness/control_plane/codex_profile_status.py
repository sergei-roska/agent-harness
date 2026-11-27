"""Codex profile status for the Control Plane (M2-U2).

Reads the catalog profile definitions and each profile's local credential eligibility record
(state, fixed reason code and revision only). It never starts a process, never calls the provider,
never reads auth.json and returns no paths other than the configured profiles root used in the
displayed owner commands. The quota block shows only the latest stored observation (a Check login or
a runner observation, see codex_quota_observation) with its provenance and freshness; without one,
quota and billing are unknown. Profiles that share a catalog account hash are listed by profile ID
only; the hash itself is never returned. The `actions` block states only whether each account
operation is composed here; the operations themselves live in codex_profile_operations.
"""

from __future__ import annotations

import shlex
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from agent_harness.control_plane.codex_quota_observation import (
    FRESHNESS_WINDOW,
    QuotaObservationCorrupt,
    QuotaObservationRecord,
    freshness,
    read_quota_observation,
)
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


def _timestamp(value: datetime | None) -> str | None:
    if value is None:
        return None
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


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
    credential_state: str | None,
) -> dict[str, Any]:
    if profiles_root is None:
        shared: str | None = "PROVIDER_RUNTIME_NOT_CONFIGURED"
    elif item.profiles_root_ref != str(profiles_root):
        shared = "PROFILE_ROOT_MISMATCH"
    else:
        shared = None
    if item.enabled:
        enable_reason = "ALREADY_ENABLED"
    elif credential_state != "ELIGIBLE":
        enable_reason = "CREDENTIAL_NOT_ELIGIBLE"
    else:
        enable_reason = None
    if item.retired:
        retired_reason = "PROFILE_RETIRED"
    else:
        retired_reason = None
    return {
        "observe": _unavailable_action(shared or retired_reason),
        "verify": _unavailable_action(
            shared or retired_reason or (None if verifier_composed else "CHECK_NOT_COMPOSED")
        ),
        "login": _unavailable_action(
            shared
            or retired_reason
            or (None if codex_binary is not None else "CODEX_BINARY_NOT_CONFIGURED")
        ),
        "disable": _unavailable_action(
            shared or retired_reason or (None if item.enabled else "ALREADY_DISABLED")
        ),
        "enable": _unavailable_action(shared or retired_reason or enable_reason),
        "remove": _unavailable_action(shared),
    }


def _quota_unavailable(reason: str) -> dict[str, Any]:
    return {
        "status": "UNKNOWN",
        "reason_code": reason,
        "availability": None,
        "observed_at": None,
        "reset_at": None,
        "source": None,
        "origin": None,
        "freshness": "UNKNOWN",
        "freshness_window_seconds": int(FRESHNESS_WINDOW.total_seconds()),
        "primary": None,
        "secondary": None,
    }


def _window_json(window: Any) -> dict[str, Any] | None:
    if window is None:
        return None
    return {"used_percent": window.used_percent, "window_minutes": window.window_minutes}


def _quota(
    profiles_root: Path | None, profile_id: str, root_ref: str, now: datetime
) -> tuple[dict[str, Any], str]:
    """Quota block and billing class: the stored observation, or an explicit reason."""
    if profiles_root is None:
        return _quota_unavailable("PROVIDER_RUNTIME_NOT_CONFIGURED"), "UNKNOWN"
    if root_ref != str(profiles_root):
        return _quota_unavailable("PROFILE_ROOT_MISMATCH"), "UNKNOWN"
    try:
        record: QuotaObservationRecord | None = read_quota_observation(profiles_root / profile_id)
    except QuotaObservationCorrupt:
        return _quota_unavailable("RECORD_CORRUPT"), "UNKNOWN"
    if record is None:
        return _quota_unavailable("NO_STORED_OBSERVATION"), "UNKNOWN"
    block = {
        "status": "OBSERVED",
        "reason_code": record.reason_code,
        "availability": record.availability,
        "observed_at": _timestamp(record.observed_at),
        "reset_at": _timestamp(record.reset_at),
        "source": record.source,
        "origin": record.origin,
        "freshness": freshness(record.observed_at, now),
        "freshness_window_seconds": int(FRESHNESS_WINDOW.total_seconds()),
        "primary": _window_json(record.primary),
        "secondary": _window_json(record.secondary),
    }
    return block, record.billing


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
    codex_items = [
        item
        for item in resources.catalog.list_profiles()
        if item.profile.provider_id == PROVIDER_ID
    ]
    # Catalog account hash -> profile IDs. Sharing is reported only; buckets are never merged.
    buckets: dict[str, list[str]] = defaultdict(list)
    for item in codex_items:
        if item.account_id_sha256 is not None:
            buckets[item.account_id_sha256].append(item.profile.profile_id)
    now = datetime.now(UTC)
    entries = []
    for item in codex_items:
        profile_id = item.profile.profile_id
        credential = _credential(profiles_root, profile_id, item.profiles_root_ref)
        quota, billing = _quota(profiles_root, profile_id, item.profiles_root_ref, now)
        peers = (
            sorted(peer for peer in buckets[item.account_id_sha256] if peer != profile_id)
            if item.account_id_sha256 is not None
            else []
        )
        entries.append(
            {
                "profile_id": profile_id,
                "display_name": item.profile.name,
                "enabled": item.enabled,
                "retired": item.retired,
                "credential": credential,
                "quota": quota,
                "billing_class": billing,
                "account_bucket": {"shared": bool(peers), "shared_with_profile_ids": peers},
                "credit_use": {
                    "allowed": bool(item.allow_credit_use),
                    "control": "DISABLED",
                    "reason": _CREDIT_REASON,
                },
                "actions": _actions(
                    item,
                    profiles_root,
                    codex_binary,
                    verifier_composed,
                    credential.get("state"),
                ),
            }
        )
    return {
        "state": "AVAILABLE" if profiles_root is not None else "NOT_CONFIGURED",
        "reason_code": None if profiles_root is not None else "PROVIDER_RUNTIME_NOT_CONFIGURED",
        "read_at": _timestamp(now),
        "commands": _commands(profiles_root, codex_binary),
        "profiles": sorted(entries, key=lambda entry: str(entry["profile_id"])),
    }
