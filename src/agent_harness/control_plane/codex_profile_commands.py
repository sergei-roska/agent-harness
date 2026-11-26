"""Owner commands `codex-profile observe|verify` (dispatched by the operator module).

`observe` reconciles the credential record of one profile with its auth file under the
profile lock. `verify` runs the non-turn authentication verification under the same lock. Both
print one JSON line with fixed codes only. `verify` starts the owner-configured Codex App Server
(`--codex-binary`): it is a live provider call that only the owner runs.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any, NoReturn

from agent_harness.control_plane.codex_quota_observation import (
    observed_billing_of,
    observed_version_of,
    record_check_observation,
)
from agent_harness.providers.codex.credential_eligibility import (
    CredentialRefusal,
    CredentialVerifier,
    observe_auth_file,
    verify_authentication,
)
from agent_harness.providers.codex.credential_store import (
    CodexCredentialStore,
    CredentialRecordMissingError,
)
from agent_harness.providers.codex.launch import (
    ProfileBusy,
    ProfileLock,
    ScopeSettings,
    acquire_profile_lock_only,
)
from agent_harness.providers.codex.profile_home import CodexProfileHomeError, prepare_profile_home
from agent_harness.runtime.product_live_composition import resolve_codex_binary
from agent_harness.state.interfaces import StorageError

VerifierFactory = Callable[[Path, str, ProfileLock], CredentialVerifier]

_EPILOG = """\
Provisioning (the Harness never logs in; run this yourself in a terminal):
  1. env -i CODEX_HOME=<profiles-root>/<profile>/codex <codex-binary> login
     (only CODEX_HOME in the environment; the codex directory is the profile's Harness-owned
     home; <codex-binary> is the owner-configured absolute path, see --codex-binary)
  2. codex-profile observe <profile>   (QUARANTINED/ABSENT -> PRESENT_UNVERIFIED)
  3. codex-profile verify <profile> --codex-binary <codex-binary>
                                       (PRESENT_UNVERIFIED -> ELIGIBLE; live provider call, no turn)
A token refresh made by the Harness's own use under the profile lock keeps the profile ELIGIBLE
(reason PROVIDER_REFRESH_OBSERVED); a foreign or unsafe change quarantines it.
"""


class _ArgumentFailure(Exception):
    pass


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        del message
        raise _ArgumentFailure


def _parser() -> _Parser:
    parser = _Parser(
        prog="python -m agent_harness.control_plane.operator codex-profile",
        description="Observe or verify the Codex credential of one profile.",
        epilog=_EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        allow_abbrev=False,
    )
    parser.add_argument("command", choices=("observe", "verify"))
    parser.add_argument("profile_id")
    parser.add_argument("--profiles-root", required=True)
    parser.add_argument(
        "--codex-binary",
        help="absolute path of the owner-configured Codex binary (required for verify)",
    )
    return parser


def make_verifier_factory(codex_binary: Path) -> VerifierFactory:
    """Build the live verifier factory; the binary is resolved and validated when it is used."""

    def factory(profiles_root: Path, profile_id: str, lock: ProfileLock) -> Any:
        del profile_id
        from agent_harness.providers.codex.credential_verifier import (
            CodexAppServerCredentialVerifier,
        )

        return CodexAppServerCredentialVerifier(
            codex_binary=resolve_codex_binary(codex_binary),
            profiles_root=profiles_root,
            lock=lock,
            scope=ScopeSettings(),
        )

    return factory


def _emit(command: str, status: str, data: dict[str, Any]) -> None:
    payload = {"schema_version": 1, "operation": f"codex-profile-{command}", "status": status}
    payload["data"] = data
    sys.stdout.write(json.dumps(payload, ensure_ascii=True, separators=(",", ":")) + "\n")
    sys.stdout.flush()


def _record_data(record: Any) -> dict[str, Any]:
    return {"state": record.state, "revision": record.revision, "reason_code": record.reason_code}


def ensure_credential_record(profiles_root: Path, profile_id: str) -> None:
    """Create the Harness-owned home and the ABSENT credential record when they are missing."""
    layout = prepare_profile_home(profiles_root, profile_id)
    try:
        CodexCredentialStore.open_existing(layout.profile_dir, profile_id)
    except CredentialRecordMissingError:
        CodexCredentialStore.initialize(layout.profile_dir, profile_id)


def run(argv: list[str], verifier_factory: VerifierFactory | None = None) -> int:
    """Run one codex-profile command; exit codes 0 done, 2 usage, 7 refused, 5 failure."""
    try:
        args = _parser().parse_args(argv)
    except _ArgumentFailure:
        _parser().print_help(sys.stderr)
        return 2
    command: str = args.command
    profiles_root = Path(args.profiles_root)
    profile_id: str = args.profile_id
    if command == "verify" and args.codex_binary is None:
        _parser().print_help(sys.stderr)
        return 2
    try:
        lock = acquire_profile_lock_only(profiles_root, profile_id)
        if isinstance(lock, ProfileBusy):
            _emit(command, "REFUSED", {"code": "PROFILE_BUSY"})
            return 7
        try:
            if command == "observe":
                ensure_credential_record(profiles_root, profile_id)
                record = observe_auth_file(profiles_root, profile_id, lock)
                _emit(command, "OK", _record_data(record))
                return 0
            factory = verifier_factory or make_verifier_factory(Path(args.codex_binary))
            verifier = factory(profiles_root, profile_id, lock)
            result = asyncio.run(verify_authentication(profiles_root, profile_id, lock, verifier))
            record_check_observation(profiles_root / profile_id, verifier)
            data = {"outcome": result.outcome, "state": result.state, "revision": result.revision}
            data["reason_code"] = result.reason_code
            data["observed_cli_version"] = observed_version_of(verifier)
            data["observed_billing"] = observed_billing_of(verifier)
            _emit(command, "OK", data)
            return 0
        finally:
            lock.release()
    except CredentialRefusal as refusal:
        _emit(command, "REFUSED", {"code": refusal.code, "state": refusal.state})
        return 7
    except (CodexProfileHomeError, StorageError, OSError, ValueError) as error:
        _emit(command, "ERROR", {"code": type(error).__name__})
        return 5
