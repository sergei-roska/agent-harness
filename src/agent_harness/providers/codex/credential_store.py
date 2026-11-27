"""Durable per-profile Codex credential eligibility record (offline, metadata only).

One SQLite file per profile, `<profiles_root>/<profile_id>/credential-eligibility.sqlite3`,
holds the Harness's local knowledge about the profile's native auth file. It stores only the
lifecycle state, a fixed reason code and the auth-file metadata identity (device, inode,
owner, mode, link count, size, timestamps). It never holds credential bytes, file-content
hashes, account identifiers or paths, and it never reads auth.json.

Four states exist in this slice: ABSENT, PRESENT_UNVERIFIED, ELIGIBLE and QUARANTINED
(docs/CODEX_SECRET_PROVISIONING_PROTOCOL.md). Every write is a compare-and-set on a
monotonic revision. ELIGIBLE is reachable only through the private promotion used by the
authentication-verification transition; no public transition targets it.
"""

from __future__ import annotations

import json
import math
import os
import sqlite3
import stat
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Final, Literal

from pydantic import TypeAdapter, ValidationError

from agent_harness.contracts.common import OpaqueId
from agent_harness.providers.codex.profile_home import CodexAuthFileIdentity
from agent_harness.state.interfaces import (
    StorageCorruptionError,
    StorageError,
    StorageUnavailable,
    UnsupportedStorageFormat,
)

STORE_FILE_NAME: Final = "credential-eligibility.sqlite3"

CredentialState = Literal["ABSENT", "PRESENT_UNVERIFIED", "ELIGIBLE", "QUARANTINED"]
CREDENTIAL_STATES: Final[frozenset[str]] = frozenset(
    {"ABSENT", "PRESENT_UNVERIFIED", "ELIGIBLE", "QUARANTINED"}
)

# Fixed, non-secret reason codes. Nothing provider-supplied is ever stored.
REASON_CODES: Final[frozenset[str]] = frozenset(
    {
        "INITIALIZED",
        "AUTH_FILE_OBSERVED",
        "AUTH_FILE_ABSENT_OBSERVED",
        "VERIFICATION_STARTED",
        "AUTH_VERIFIED",
        "AUTH_FILE_CHANGED",
        "AUTH_FILE_MISSING",
        "AUTH_FILE_UNSAFE",
        "VERIFICATION_UNAUTHORIZED",
        "VERIFICATION_MALFORMED",
        "VERIFICATION_BILLING_UNKNOWN",
        "VERIFICATION_AMBIGUOUS",
        "OPERATOR_RECOVERY",
        "PROVIDER_REFRESH_OBSERVED",
        "LOCAL_REMOVAL_REQUESTED",
    }
)

_FORMAT_ID = "agent-harness-codex-credential-eligibility"
_APPLICATION_ID = 1_096_111_459
_FORMAT_VERSION = 1
_MAX_SIGNED_64 = 2**63 - 1
_OPAQUE_ID = TypeAdapter(OpaqueId)
_IDENTITY_FIELDS: Final = (
    "device",
    "inode",
    "owner_uid",
    "mode",
    "link_count",
    "size",
    "modified_ns",
    "changed_ns",
)
_STATE_SQL = "('ABSENT','PRESENT_UNVERIFIED','ELIGIBLE','QUARANTINED')"
_SCHEMA = {
    "metadata": (
        "CREATE TABLE metadata (key TEXT PRIMARY KEY CHECK(length(CAST(key AS BLOB)) <= 64), "
        "value TEXT NOT NULL CHECK(length(CAST(value AS BLOB)) <= 128))"
    ),
    "state": (
        "CREATE TABLE state (singleton INTEGER PRIMARY KEY CHECK(singleton=1), "
        "profile_id TEXT NOT NULL CHECK(length(CAST(profile_id AS BLOB)) BETWEEN 1 AND 64), "
        "revision INTEGER NOT NULL CHECK(revision >= 1), "
        f"state TEXT NOT NULL CHECK(state IN {_STATE_SQL}), "
        "reason_code TEXT NOT NULL CHECK(length(CAST(reason_code AS BLOB)) BETWEEN 1 AND 64), "
        "auth_identity TEXT CHECK(auth_identity IS NULL OR "
        "length(CAST(auth_identity AS BLOB)) BETWEEN 2 AND 512), "
        "updated_at TEXT NOT NULL CHECK(length(CAST(updated_at AS BLOB)) BETWEEN 1 AND 64), "
        "CHECK((state='ABSENT' AND auth_identity IS NULL) OR "
        "(state IN ('PRESENT_UNVERIFIED','ELIGIBLE') AND auth_identity IS NOT NULL) OR "
        "state='QUARANTINED'))"
    ),
    "history": (
        "CREATE TABLE history (revision INTEGER PRIMARY KEY CHECK(revision >= 1), "
        f"state TEXT NOT NULL CHECK(state IN {_STATE_SQL}), "
        "reason_code TEXT NOT NULL CHECK(length(CAST(reason_code AS BLOB)) BETWEEN 1 AND 64), "
        "updated_at TEXT NOT NULL CHECK(length(CAST(updated_at AS BLOB)) BETWEEN 1 AND 64))"
    ),
}
_TRIGGERS = {
    "state_revision_monotonic": (
        "CREATE TRIGGER state_revision_monotonic BEFORE UPDATE ON state "
        "WHEN NEW.revision != OLD.revision + 1 OR NEW.profile_id != OLD.profile_id "
        "BEGIN SELECT RAISE(ABORT, 'credential eligibility revision must advance by one'); END"
    ),
    "state_no_delete": (
        "CREATE TRIGGER state_no_delete BEFORE DELETE ON state "
        "BEGIN SELECT RAISE(ABORT, 'credential eligibility record is retained'); END"
    ),
    "history_no_update": (
        "CREATE TRIGGER history_no_update BEFORE UPDATE ON history "
        "BEGIN SELECT RAISE(ABORT, 'credential eligibility history is immutable'); END"
    ),
    "history_no_delete": (
        "CREATE TRIGGER history_no_delete BEFORE DELETE ON history "
        "BEGIN SELECT RAISE(ABORT, 'credential eligibility history is retained'); END"
    ),
}
_OBJECTS = {
    **{("table", name): ddl for name, ddl in _SCHEMA.items()},
    **{("trigger", name): ddl for name, ddl in _TRIGGERS.items()},
}

# Public transitions. ELIGIBLE is deliberately absent as a target: only the private
# promotion used by the authentication-verification transition may set it.
_PUBLIC_TRANSITIONS: Final[dict[str, frozenset[str]]] = {
    "ABSENT": frozenset({"PRESENT_UNVERIFIED", "QUARANTINED"}),
    "PRESENT_UNVERIFIED": frozenset({"PRESENT_UNVERIFIED", "ABSENT", "QUARANTINED"}),
    "ELIGIBLE": frozenset({"PRESENT_UNVERIFIED", "QUARANTINED"}),
    "QUARANTINED": frozenset({"ABSENT", "PRESENT_UNVERIFIED"}),
}


class CredentialRecordMissingError(StorageError):
    """No eligibility record exists for the profile (never created)."""


class CredentialProfileMismatchError(StorageError):
    """The stored record is bound to a different profile than the one requested."""


class CredentialRevisionConflict(StorageError):
    """The compare-and-set revision no longer matches the stored record."""


class CredentialTransitionError(Exception):
    """A requested transition is not permitted by the lifecycle protocol."""


@dataclass(frozen=True)
class CredentialEligibilityRecord:
    """Current local knowledge about one profile's auth file. Metadata only."""

    profile_id: str
    revision: int
    state: CredentialState
    reason_code: str
    auth_file_identity: CodexAuthFileIdentity | None
    updated_at: str


def _normalize_sql(sql: str) -> str:
    return " ".join(sql.split()).rstrip(";").lower()


def _identity_text(identity: CodexAuthFileIdentity | None) -> str | None:
    if identity is None:
        return None
    return json.dumps(asdict(identity), ensure_ascii=True, separators=(",", ":"), sort_keys=True)


def _identity_from_text(text: object) -> CodexAuthFileIdentity | None:
    if text is None:
        return None
    if type(text) is not str:
        raise StorageCorruptionError("credential eligibility identity is malformed")
    try:
        data = json.loads(text)
    except ValueError as error:
        raise StorageCorruptionError("credential eligibility identity is malformed") from error
    if (
        type(data) is not dict
        or set(data) != set(_IDENTITY_FIELDS)
        or any(type(value) is not int or value < 0 for value in data.values())
    ):
        raise StorageCorruptionError("credential eligibility identity is malformed")
    return CodexAuthFileIdentity(**data)


def _validate_identity(identity: object) -> CodexAuthFileIdentity | None:
    if identity is None:
        return None
    if type(identity) is not CodexAuthFileIdentity:
        raise CredentialTransitionError("auth-file identity has an unsupported type")
    values = asdict(identity)
    if any(type(value) is not int or value < 0 for value in values.values()):
        raise CredentialTransitionError("auth-file identity fields must be non-negative integers")
    return identity


def _timestamp() -> str:
    return datetime.now(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")


class CodexCredentialStore:
    """Existing-only SQLite eligibility store for one profile, with explicit initialization."""

    def __init__(self, profile_dir: Path, profile_id: str, *, timeout: float = 0.25) -> None:
        self._set_options(profile_dir, profile_id, timeout)
        self._check_file()
        with self._transaction():
            pass

    @classmethod
    def initialize(
        cls, profile_dir: Path, profile_id: str, *, timeout: float = 0.25
    ) -> CodexCredentialStore:
        """Explicitly create an ABSENT record or validate an existing supported store."""
        store = cls.__new__(cls)
        store._set_options(profile_dir, profile_id, timeout)
        if not store._path.exists() and not store._path.is_symlink():
            try:
                fd = os.open(
                    store._path,
                    os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
                    0o600,
                )
            except OSError as error:
                raise StorageUnavailable(
                    "credential eligibility store cannot be created"
                ) from error
            os.close(fd)
        store._check_file()
        try:
            with store._connection() as connection:
                connection.execute("BEGIN IMMEDIATE")
                app_id = connection.execute("PRAGMA application_id").fetchone()[0]
                version = connection.execute("PRAGMA user_version").fetchone()[0]
                objects = store._objects(connection)
                if app_id == _APPLICATION_ID and version == _FORMAT_VERSION:
                    store._validate_schema(objects, connection)
                    store._validate_metadata(connection)
                    store._read(connection)
                    connection.rollback()
                    return cls(profile_dir, profile_id, timeout=timeout)
                if app_id != 0 or version != 0 or objects:
                    raise UnsupportedStorageFormat("credential eligibility format is unsupported")
                for ddl in _SCHEMA.values():
                    connection.execute(ddl)
                for ddl in _TRIGGERS.values():
                    connection.execute(ddl)
                connection.executemany(
                    "INSERT INTO metadata(key, value) VALUES (?, ?)",
                    (("format_id", _FORMAT_ID), ("format_version", str(_FORMAT_VERSION))),
                )
                stamp = _timestamp()
                connection.execute(
                    "INSERT INTO state(singleton, profile_id, revision, state, reason_code, "
                    "auth_identity, updated_at) VALUES (1, ?, 1, 'ABSENT', 'INITIALIZED', NULL, ?)",
                    (store._profile_id, stamp),
                )
                connection.execute(
                    "INSERT INTO history(revision, state, reason_code, updated_at) "
                    "VALUES (1, 'ABSENT', 'INITIALIZED', ?)",
                    (stamp,),
                )
                connection.execute(f"PRAGMA application_id={_APPLICATION_ID}")
                connection.execute(f"PRAGMA user_version={_FORMAT_VERSION}")
                connection.commit()
        except sqlite3.OperationalError as error:
            store._raise_database_error(error)
        except sqlite3.DatabaseError as error:
            raise StorageCorruptionError("could not initialize credential eligibility") from error
        return cls(profile_dir, profile_id, timeout=timeout)

    @classmethod
    def open_existing(
        cls, profile_dir: Path, profile_id: str, *, timeout: float = 0.25
    ) -> CodexCredentialStore:
        """Open an existing store; a missing file is CredentialRecordMissingError."""
        candidate = profile_dir / STORE_FILE_NAME
        try:
            os.lstat(candidate)
        except FileNotFoundError:
            raise CredentialRecordMissingError("credential eligibility record is missing") from None
        except OSError as error:
            raise StorageUnavailable("credential eligibility store cannot be inspected") from error
        return cls(profile_dir, profile_id, timeout=timeout)

    def read(self) -> CredentialEligibilityRecord:
        with self._transaction() as connection:
            return self._read(connection)

    def transition(
        self,
        *,
        expected_revision: int,
        to_state: CredentialState,
        reason_code: str,
        auth_file_identity: CodexAuthFileIdentity | None,
    ) -> CredentialEligibilityRecord:
        """Compare-and-set one permitted public transition. ELIGIBLE is never a target."""
        return self._apply(expected_revision, to_state, reason_code, auth_file_identity, False)

    def _promote_to_eligible(
        self,
        *,
        expected_revision: int,
        auth_file_identity: CodexAuthFileIdentity,
    ) -> CredentialEligibilityRecord:
        """Private: set ELIGIBLE after verified evidence bound to the recorded identity."""
        return self._apply(expected_revision, "ELIGIBLE", "AUTH_VERIFIED", auth_file_identity, True)

    def _refresh_to_eligible(
        self,
        *,
        expected_revision: int,
        auth_file_identity: CodexAuthFileIdentity,
    ) -> CredentialEligibilityRecord:
        """Private: rebind ELIGIBLE (or a just-verified PRESENT_UNVERIFIED) to a refreshed file.

        Only the Harness's own use of the profile, under the held profile lock, may call this,
        after it re-inspected a safe file and kept the account-hash check.
        """
        return self._apply(
            expected_revision,
            "ELIGIBLE",
            "PROVIDER_REFRESH_OBSERVED",
            auth_file_identity,
            True,
            refresh=True,
        )

    def _apply(
        self,
        expected_revision: int,
        to_state: str,
        reason_code: str,
        identity: CodexAuthFileIdentity | None,
        promotion: bool,
        *,
        refresh: bool = False,
    ) -> CredentialEligibilityRecord:
        if type(expected_revision) is not int or expected_revision < 1:
            raise CredentialTransitionError("expected revision is invalid")
        if to_state not in CREDENTIAL_STATES:
            raise CredentialTransitionError("target state is invalid")
        if reason_code not in REASON_CODES:
            raise CredentialTransitionError("reason code is not allowed")
        validated = _validate_identity(identity)
        if to_state == "ELIGIBLE" and not promotion:
            raise CredentialTransitionError("ELIGIBLE is reachable only through verification")
        with self._transaction(write=True) as connection:
            current = self._read(connection)
            if current.revision != expected_revision:
                raise CredentialRevisionConflict("credential eligibility revision changed")
            self._check_transition(current, to_state, validated, promotion, refresh)
            if current.revision >= _MAX_SIGNED_64:
                raise StorageCorruptionError("credential eligibility revision is exhausted")
            revision = current.revision + 1
            stamp = _timestamp()
            connection.execute(
                "UPDATE state SET revision=?, state=?, reason_code=?, auth_identity=?, "
                "updated_at=? WHERE singleton=1 AND revision=?",
                (
                    revision,
                    to_state,
                    reason_code,
                    _identity_text(validated),
                    stamp,
                    current.revision,
                ),
            )
            if connection.execute("SELECT changes()").fetchone()[0] != 1:
                raise CredentialRevisionConflict("credential eligibility revision changed")
            connection.execute(
                "INSERT INTO history(revision, state, reason_code, updated_at) VALUES (?, ?, ?, ?)",
                (revision, to_state, reason_code, stamp),
            )
            return CredentialEligibilityRecord(
                profile_id=current.profile_id,
                revision=revision,
                state=to_state,  # type: ignore[arg-type]
                reason_code=reason_code,
                auth_file_identity=validated,
                updated_at=stamp,
            )

    @staticmethod
    def _check_transition(
        current: CredentialEligibilityRecord,
        to_state: str,
        identity: CodexAuthFileIdentity | None,
        promotion: bool,
        refresh: bool = False,
    ) -> None:
        if refresh:
            if current.state not in ("ELIGIBLE", "PRESENT_UNVERIFIED") or identity is None:
                raise CredentialTransitionError(
                    "a refresh rebinds only ELIGIBLE or PRESENT_UNVERIFIED to a file identity"
                )
            return
        if promotion:
            if (
                current.state != "PRESENT_UNVERIFIED"
                or identity is None
                or identity != current.auth_file_identity
            ):
                raise CredentialTransitionError(
                    "ELIGIBLE requires PRESENT_UNVERIFIED bound to the same auth-file identity"
                )
            return
        if to_state not in _PUBLIC_TRANSITIONS[current.state]:
            raise CredentialTransitionError(
                f"transition {current.state} -> {to_state} is not permitted"
            )
        if to_state == "ABSENT" and identity is not None:
            raise CredentialTransitionError("ABSENT cannot carry an auth-file identity")
        if to_state == "PRESENT_UNVERIFIED" and identity is None:
            raise CredentialTransitionError("PRESENT_UNVERIFIED requires an auth-file identity")
        if current.state == "ELIGIBLE" and to_state == "PRESENT_UNVERIFIED":
            if identity != current.auth_file_identity:
                raise CredentialTransitionError(
                    "invalidating ELIGIBLE must keep the recorded auth-file identity"
                )

    # ---- storage plumbing ---------------------------------------------------------------

    def _set_options(self, profile_dir: Path, profile_id: str, timeout: float) -> None:
        if not isinstance(profile_dir, Path) or not profile_dir.is_absolute():
            raise CredentialTransitionError("profile directory must be an absolute Path")
        try:
            self._profile_id = _OPAQUE_ID.validate_python(profile_id)
        except ValidationError:
            raise CredentialTransitionError("profile_id is not a valid OpaqueId") from None
        if type(timeout) not in (int, float) or not 0 < timeout <= 30 or not math.isfinite(timeout):
            raise CredentialTransitionError("timeout is outside the supported range")
        if not profile_dir.is_dir():
            raise StorageUnavailable("credential eligibility parent directory is unavailable")
        self._path = profile_dir / STORE_FILE_NAME
        self._timeout = float(timeout)

    def _check_file(self) -> None:
        """Refuse a store that is not a private, owned, single-link regular file."""
        try:
            info = os.lstat(self._path)
        except FileNotFoundError:
            raise CredentialRecordMissingError("credential eligibility record is missing") from None
        except OSError as error:
            raise StorageUnavailable("credential eligibility store cannot be inspected") from error
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.geteuid()
            or stat.S_IMODE(info.st_mode) & 0o077
            or info.st_nlink != 1
        ):
            raise StorageCorruptionError("credential eligibility store file is unsafe")

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        connection: sqlite3.Connection | None = None
        try:
            connection = sqlite3.connect(
                f"{self._path.as_uri()}?mode=rw",
                uri=True,
                timeout=self._timeout,
                isolation_level=None,
            )
            connection.row_factory = sqlite3.Row
            connection.execute(f"PRAGMA busy_timeout={int(self._timeout * 1000)}")
            connection.execute("PRAGMA synchronous=FULL")
            yield connection
        except sqlite3.OperationalError as error:
            self._raise_database_error(error)
        except sqlite3.DatabaseError as error:
            if "not a database" in str(error).lower():
                raise UnsupportedStorageFormat(
                    "file is not a credential eligibility database"
                ) from error
            raise StorageCorruptionError("credential eligibility operation failed") from error
        finally:
            if connection is not None:
                connection.close()

    @contextmanager
    def _transaction(self, *, write: bool = False) -> Iterator[sqlite3.Connection]:
        with self._connection() as connection:
            try:
                connection.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                self._check_state(connection)
                yield connection
                connection.commit()
            except sqlite3.OperationalError as error:
                if connection.in_transaction:
                    connection.rollback()
                self._raise_database_error(error)
            except sqlite3.DatabaseError as error:
                if connection.in_transaction:
                    connection.rollback()
                raise StorageCorruptionError("credential eligibility transaction failed") from error
            except BaseException:
                if connection.in_transaction:
                    connection.rollback()
                raise

    def _check_state(self, connection: sqlite3.Connection) -> None:
        app_id = connection.execute("PRAGMA application_id").fetchone()[0]
        version = connection.execute("PRAGMA user_version").fetchone()[0]
        if app_id != _APPLICATION_ID or version != _FORMAT_VERSION:
            raise UnsupportedStorageFormat("credential eligibility identity or version changed")
        self._validate_schema(self._objects(connection), connection)
        self._validate_metadata(connection)
        self._read(connection)

    @staticmethod
    def _objects(connection: sqlite3.Connection) -> set[tuple[str, str]]:
        return {
            (row[0], row[1])
            for row in connection.execute(
                "SELECT type, name FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'"
            )
        }

    @staticmethod
    def _validate_schema(objects: set[tuple[str, str]], connection: sqlite3.Connection) -> None:
        if objects != set(_OBJECTS):
            raise UnsupportedStorageFormat("credential eligibility schema has unexpected objects")
        for (kind, name), ddl in _OBJECTS.items():
            row = connection.execute(
                "SELECT sql FROM sqlite_master WHERE type=? AND name=?", (kind, name)
            ).fetchone()
            if (
                row is None
                or not isinstance(row[0], str)
                or _normalize_sql(row[0]) != _normalize_sql(ddl)
            ):
                raise UnsupportedStorageFormat("credential eligibility schema is unsupported")

    @staticmethod
    def _validate_metadata(connection: sqlite3.Connection) -> None:
        try:
            metadata = {row[0]: row[1] for row in connection.execute("SELECT * FROM metadata")}
        except sqlite3.DatabaseError as error:
            raise StorageCorruptionError("credential eligibility metadata is unreadable") from error
        if metadata != {"format_id": _FORMAT_ID, "format_version": str(_FORMAT_VERSION)}:
            raise UnsupportedStorageFormat("credential eligibility metadata is unsupported")

    def _read(self, connection: sqlite3.Connection) -> CredentialEligibilityRecord:
        rows = connection.execute(
            "SELECT typeof(singleton), singleton, typeof(profile_id), profile_id, "
            "typeof(revision), revision, typeof(state), state, typeof(reason_code), "
            "reason_code, auth_identity, typeof(updated_at), updated_at FROM state LIMIT 2"
        ).fetchall()
        if len(rows) != 1:
            raise StorageCorruptionError("credential eligibility record is malformed")
        row = rows[0]
        if (
            row[0] != "integer"
            or row[1] != 1
            or row[2] != "text"
            or row[4] != "integer"
            or type(row[5]) is not int
            or row[5] < 1
            or row[6] != "text"
            or row[8] != "text"
            or row[11] != "text"
            or row[7] not in CREDENTIAL_STATES
            or row[9] not in REASON_CODES
        ):
            raise StorageCorruptionError("credential eligibility record is malformed")
        if row[3] != self._profile_id:
            raise CredentialProfileMismatchError(
                "credential eligibility record is for another profile"
            )
        identity = _identity_from_text(row[10])
        last = connection.execute(
            "SELECT revision, state, reason_code FROM history ORDER BY revision DESC LIMIT 1"
        ).fetchone()
        count = connection.execute("SELECT count(*) FROM history").fetchone()[0]
        if (
            last is None
            or last[0] != row[5]
            or last[1] != row[7]
            or last[2] != row[9]
            or count != row[5]
        ):
            raise StorageCorruptionError("credential eligibility history is inconsistent")
        return CredentialEligibilityRecord(
            profile_id=row[3],
            revision=row[5],
            state=row[7],
            reason_code=row[9],
            auth_file_identity=identity,
            updated_at=row[12],
        )

    @staticmethod
    def _raise_database_error(error: sqlite3.OperationalError) -> None:
        detail = str(error).lower()
        if "locked" in detail or "busy" in detail:
            raise StorageUnavailable("credential eligibility database is busy") from error
        raise StorageCorruptionError("credential eligibility database operation failed") from error


__all__ = [
    "CREDENTIAL_STATES",
    "REASON_CODES",
    "STORE_FILE_NAME",
    "CodexCredentialStore",
    "CredentialEligibilityRecord",
    "CredentialProfileMismatchError",
    "CredentialRecordMissingError",
    "CredentialRevisionConflict",
    "CredentialState",
    "CredentialTransitionError",
]
