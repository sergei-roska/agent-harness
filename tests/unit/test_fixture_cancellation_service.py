import hashlib
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from agent_harness.contracts import FixtureSubmissionRequest, RunScope
from agent_harness.control_plane.fixture_cancellations import (
    FixtureCancellationMismatch,
    FixtureCancellationService,
    FixtureCancellationServiceInvalidInput,
    FixtureCancellationSubmissionAbsent,
    cancel_request_id_for,
)
from agent_harness.state.sqlite_cancellations import SQLiteFixtureCancellationStore
from agent_harness.state.sqlite_submissions import SQLiteFixtureSubmissionStore

RUNTIME = "runtime.one"
SCOPE = RunScope(project_id="project.one", task_id="task.one", run_id="run.one")


def submission(submission_id: str = "submission.one", scope: RunScope = SCOPE) -> Any:
    spec_json = "{}"
    return FixtureSubmissionRequest(
        test_only=True,
        submission_id=submission_id,
        runtime_id=RUNTIME,
        actor_ref="actor.submit",
        requested_at=datetime(2026, 10, 29, 9, tzinfo=UTC),
        scope=scope,
        spec_json=spec_json,
        spec_sha256=hashlib.sha256(spec_json.encode("ascii")).hexdigest(),
    )


def listing(root: Path) -> dict[str, bytes]:
    return {path.name: path.read_bytes() for path in sorted(root.iterdir())}


class World:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.submissions = SQLiteFixtureSubmissionStore(root / "submissions.sqlite", RUNTIME)
        self.cancellations = SQLiteFixtureCancellationStore(root / "cancellations.sqlite", RUNTIME)
        self.submissions.register(submission())

    def service(self, runtime_id: str = RUNTIME) -> FixtureCancellationService:
        return FixtureCancellationService(
            self.submissions, self.cancellations, runtime_id, fixture_test_only=True
        )


@pytest.fixture
def world(tmp_path: Path) -> World:
    return World(tmp_path)


def test_opt_in_and_arguments_are_strict(world: World) -> None:
    for flag in (False, 1, "yes", None):
        with pytest.raises(FixtureCancellationServiceInvalidInput):
            FixtureCancellationService(
                world.submissions,
                world.cancellations,
                RUNTIME,
                fixture_test_only=flag,  # type: ignore[arg-type]
            )
    with pytest.raises(FixtureCancellationServiceInvalidInput):
        FixtureCancellationService(world.submissions, world.cancellations, RUNTIME)
    with pytest.raises(FixtureCancellationServiceInvalidInput):
        FixtureCancellationService(
            world.submissions,
            world.cancellations,
            "Bad Runtime",
            fixture_test_only=True,
        )
    with pytest.raises(FixtureCancellationServiceInvalidInput):
        FixtureCancellationService(
            object(),  # type: ignore[arg-type]
            world.cancellations,
            RUNTIME,
            fixture_test_only=True,
        )
    service = world.service()
    with pytest.raises(FixtureCancellationServiceInvalidInput):
        service.request_cancellation("Bad ID", SCOPE, "actor.one")
    with pytest.raises(FixtureCancellationServiceInvalidInput):
        service.request_cancellation("submission.one", SCOPE, "Bad Actor")
    with pytest.raises(FixtureCancellationServiceInvalidInput):
        service.request_cancellation("submission.one", object(), "actor.one")  # type: ignore[arg-type]
    with pytest.raises(FixtureCancellationServiceInvalidInput):
        service.get_request("Bad ID")
    assert world.cancellations.list_requests().summaries == ()


def test_absent_submission_is_refused_without_a_write(world: World) -> None:
    before = listing(world.root)
    with pytest.raises(FixtureCancellationSubmissionAbsent):
        world.service().request_cancellation("submission.missing", SCOPE, "actor.one")
    assert listing(world.root) == before
    assert world.cancellations.list_requests().summaries == ()


@pytest.mark.parametrize(
    "scope",
    [
        RunScope(project_id="project.two", task_id="task.one", run_id="run.one"),
        RunScope(project_id="project.one", task_id="task.two", run_id="run.one"),
        RunScope(project_id="project.one", task_id="task.one", run_id="run.two"),
    ],
)
def test_scope_mismatch_is_refused_without_a_write(world: World, scope: RunScope) -> None:
    before = listing(world.root)
    with pytest.raises(FixtureCancellationMismatch):
        world.service().request_cancellation("submission.one", scope, "actor.one")
    assert listing(world.root) == before


def test_runtime_mismatch_is_refused_without_a_write(world: World) -> None:
    before = listing(world.root)
    with pytest.raises(FixtureCancellationMismatch):
        world.service("runtime.two").request_cancellation("submission.one", SCOPE, "actor.one")
    assert listing(world.root) == before


def test_registration_replays_exactly_and_the_first_request_wins(world: World) -> None:
    service = world.service()
    first = service.request_cancellation("submission.one", SCOPE, "actor.one")
    assert first.created is True
    assert first.stored.request.request_id == cancel_request_id_for(RUNTIME, "submission.one")
    assert first.stored.request.request_id.startswith("cancel-")
    assert first.stored.request.scope == SCOPE
    assert first.stored.request.actor_ref == "actor.one"
    assert first.stored.request.requested_at.tzinfo is not None
    assert service.get_request("submission.one") == first.stored

    replay = service.request_cancellation("submission.one", SCOPE, "actor.one")
    assert replay.created is False and replay.stored == first.stored
    other_actor = service.request_cancellation("submission.one", SCOPE, "actor.two")
    assert other_actor.created is False and other_actor.stored == first.stored
    assert world.cancellations.list_requests().through_sequence == 1


def test_request_id_derivation_is_deterministic_and_scoped() -> None:
    assert cancel_request_id_for(RUNTIME, "submission.one") == cancel_request_id_for(
        RUNTIME, "submission.one"
    )
    assert cancel_request_id_for(RUNTIME, "submission.one") != cancel_request_id_for(
        RUNTIME, "submission.two"
    )
    assert cancel_request_id_for(RUNTIME, "submission.one") != cancel_request_id_for(
        "runtime.two", "submission.one"
    )


def test_only_the_cancellation_store_changes_and_nothing_is_provisioned(
    tmp_path: Path,
) -> None:
    root = tmp_path
    world = World(root)
    before = listing(root)
    assert set(before) == {"submissions.sqlite", "cancellations.sqlite"}
    world.service().request_cancellation("submission.one", SCOPE, "actor.one")
    after = listing(root)
    assert set(after) == set(before)
    assert after["submissions.sqlite"] == before["submissions.sqlite"]
    assert after["cancellations.sqlite"] != before["cancellations.sqlite"]
    assert world.submissions.list_submissions().through_sequence == 1


def test_a_catalog_write_would_be_refused_by_the_facade_shape(world: World) -> None:
    class ReadOnlyCatalog:
        def __init__(self, inner: SQLiteFixtureSubmissionStore) -> None:
            self._inner = inner

        def get_submission(self, submission_id: str) -> Any:
            return self._inner.get_submission(submission_id)

        def register(self, *args: Any, **keywords: Any) -> Any:
            raise AssertionError("the facade must not write the submission catalog")

        def list_submissions(self, *args: Any, **keywords: Any) -> Any:
            raise AssertionError("the facade must only read one exact submission")

    service = FixtureCancellationService(
        ReadOnlyCatalog(world.submissions),
        world.cancellations,
        RUNTIME,
        fixture_test_only=True,
    )
    assert service.request_cancellation("submission.one", SCOPE, "actor.one").created is True
