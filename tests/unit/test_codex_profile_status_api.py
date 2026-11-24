"""Read-only Codex profile status endpoint: states and redaction (no provider call)."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from codex_credential_support import AUTH_MARKER, seed_eligible
from product_catalog_fixtures import profile as catalog_profile
from test_product_task_submission_api import make_app, make_service, request

from agent_harness.providers.codex.credential_store import CodexCredentialStore
from agent_harness.providers.codex.profile_home import prepare_profile_home

CODEX = "provider.codex"
SECRET = "SYNTHETIC-SECRET-MARKER-9137"


class _Catalog:
    def __init__(self, items: list[Any]) -> None:
        self._items = tuple(items)

    def list_profiles(self) -> tuple[Any, ...]:
        return self._items


def _profile(root: Path, profile_id: str, provider: str = CODEX) -> Any:
    item = catalog_profile(profile_id, provider_id=provider)
    return item.model_copy(update={"profiles_root_ref": str(root)})


def test_codex_profiles_report_states_and_never_expose_secret_bytes(tmp_path: Path) -> None:
    root = tmp_path / "profiles"
    root.mkdir(mode=0o700)
    seed_eligible(root, "profile.ready")
    absent = prepare_profile_home(root, "profile.absent")
    CodexCredentialStore.initialize(absent.profile_dir, "profile.absent")
    (absent.codex_home / "auth.json").write_text(SECRET, encoding="ascii")
    items = [
        _profile(root, "profile.ready"),
        _profile(root, "profile.absent"),
        _profile(root, "profile.norecord"),
        _profile(root, "profile.fake", provider="provider.fake"),
    ]
    service, resources, _ = make_service()
    resources.catalog = _Catalog(items)  # type: ignore[assignment]
    resources.provider_runtime_observation = SimpleNamespace(  # type: ignore[attr-defined]
        settings=SimpleNamespace(profiles_root=root, codex_binary=Path("/pinned/codex"))
    )

    response = request(make_app(service), "GET", "/api/v1/product/codex/profiles")

    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    text = json.dumps(response.json())
    assert SECRET not in text and AUTH_MARKER not in text
    body = response.json()
    assert body["state"] == "AVAILABLE"
    by_id = {entry["profile_id"]: entry for entry in body["profiles"]}
    assert set(by_id) == {"profile.ready", "profile.absent", "profile.norecord"}
    assert by_id["profile.ready"]["credential"]["state"] == "ELIGIBLE"
    assert by_id["profile.ready"]["credential"]["reason_code"] == "AUTH_VERIFIED"
    assert by_id["profile.absent"]["credential"]["state"] == "ABSENT"
    assert by_id["profile.norecord"]["credential"]["state"] is None
    assert by_id["profile.norecord"]["credential"]["reason_code"] == "RECORD_MISSING"
    ready = by_id["profile.ready"]
    assert ready["quota"]["status"] == "UNKNOWN" and ready["quota"]["freshness"] == "UNKNOWN"
    assert ready["billing_class"] == "UNKNOWN"
    assert ready["credit_use"]["control"] == "DISABLED" and ready["credit_use"]["allowed"] is False
    assert body["commands"]["verify"].endswith(f"--profiles-root {root}")


def test_codex_profiles_without_provider_runtime_are_explicitly_unavailable() -> None:
    service, resources, _ = make_service()
    resources.catalog = _Catalog([])  # type: ignore[assignment]

    response = request(make_app(service), "GET", "/api/v1/product/codex/profiles")

    assert response.status_code == 200
    body = response.json()
    assert body["state"] == "NOT_CONFIGURED" and body["profiles"] == []
    assert "<profiles-root>" in body["commands"]["observe"]
