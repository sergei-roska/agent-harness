"""Validated synchronous facade that records a user request to cancel a fixture submission.

The facade reads the submission catalog and writes only the cancellation store. It never
provisions a store and never touches a Task, Run, invocation, intent or observation.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime

from pydantic import TypeAdapter, ValidationError

from agent_harness.contracts.common import OpaqueId
from agent_harness.contracts.execution import RunScope
from agent_harness.state.cancellations import (
    FixtureCancellationRegistration,
    FixtureCancellationRequest,
    FixtureCancellationStore,
    StoredFixtureCancellation,
)
from agent_harness.state.submissions import FixtureSubmissionStore

_ID = TypeAdapter(OpaqueId)
_REQUEST_ID_ENCODING = "agent-harness-fixture-cancel-request-id-v1"


class FixtureCancellationServiceError(Exception):
    """Base class for validated fixture cancellation facade failures."""


class FixtureCancellationServiceInvalidInput(FixtureCancellationServiceError):
    """The opt-in, a store handle or an explicit argument is invalid."""


class FixtureCancellationSubmissionAbsent(FixtureCancellationServiceError):
    """The catalog holds no submission with the requested identity."""


class FixtureCancellationMismatch(FixtureCancellationServiceError):
    """The requested Runtime or scope contradicts the cataloged submission."""


def cancel_request_id_for(runtime_id: str, submission_id: str) -> str:
    """Return the deterministic request ID for the one cancellation of a submission."""
    encoded = json.dumps(
        {
            "encoding": _REQUEST_ID_ENCODING,
            "runtime_id": runtime_id,
            "submission_id": submission_id,
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    ).encode("utf-8")
    return f"cancel-{hashlib.sha256(encoded).hexdigest()[:40]}"


def _validate_id(value: object, message: str) -> str:
    try:
        return _ID.validate_python(value, strict=True)
    except (ValidationError, TypeError) as error:
        raise FixtureCancellationServiceInvalidInput(message) from error


class FixtureCancellationService:
    """Register at most one cancellation request per cataloged submission."""

    def __init__(
        self,
        submissions: FixtureSubmissionStore,
        cancellations: FixtureCancellationStore,
        runtime_id: str,
        *,
        fixture_test_only: bool = False,
    ) -> None:
        if type(fixture_test_only) is not bool or fixture_test_only is not True:
            raise FixtureCancellationServiceInvalidInput("fixture_test_only must be True")
        self._runtime_id = _validate_id(runtime_id, "runtime_id is invalid")
        for name, store, methods in (
            ("submissions", submissions, ("get_submission",)),
            ("cancellations", cancellations, ("register", "get_request")),
        ):
            if any(not callable(getattr(store, method, None)) for method in methods):
                raise FixtureCancellationServiceInvalidInput(f"{name} store is invalid")
        self._submissions = submissions
        self._cancellations = cancellations

    def request_cancellation(
        self, submission_id: str, scope: RunScope, actor_ref: str
    ) -> FixtureCancellationRegistration:
        """Record the first cancellation request for a cataloged submission; replays return it."""
        identifier = _validate_id(submission_id, "submission_id is invalid")
        actor = _validate_id(actor_ref, "actor_ref is invalid")
        if not isinstance(scope, RunScope):
            raise FixtureCancellationServiceInvalidInput("scope is invalid")
        try:
            valid_scope = RunScope.model_validate_json(scope.model_dump_json(warnings=False))
        except (ValidationError, TypeError, ValueError) as error:
            raise FixtureCancellationServiceInvalidInput("scope is invalid") from error
        stored = self._submissions.get_submission(identifier)
        if stored is None:
            raise FixtureCancellationSubmissionAbsent("submission is not in the catalog")
        if stored.request.runtime_id != self._runtime_id or stored.request.scope != valid_scope:
            raise FixtureCancellationMismatch("submission Runtime or scope does not match")
        request = FixtureCancellationRequest(
            request_id=cancel_request_id_for(self._runtime_id, identifier),
            submission_id=identifier,
            runtime_id=self._runtime_id,
            scope=valid_scope,
            actor_ref=actor,
            requested_at=datetime.now(UTC),
        )
        return self._cancellations.register(request)

    def get_request(self, submission_id: str) -> StoredFixtureCancellation | None:
        identifier = _validate_id(submission_id, "submission_id is invalid")
        return self._cancellations.get_request(identifier)


__all__ = [
    "FixtureCancellationMismatch",
    "FixtureCancellationService",
    "FixtureCancellationServiceError",
    "FixtureCancellationServiceInvalidInput",
    "FixtureCancellationSubmissionAbsent",
    "cancel_request_id_for",
]
