from collections.abc import Iterator

import pytest


@pytest.fixture(autouse=True)
def disable_external_tracing(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    for name in (
        "LANGCHAIN_TRACING",
        "LANGCHAIN_TRACING_V2",
        "LANGSMITH_TRACING",
        "OTEL_SDK_DISABLED",
    ):
        monkeypatch.setenv(name, "false" if name != "OTEL_SDK_DISABLED" else "true")
    for name in ("LANGCHAIN_API_KEY", "LANGSMITH_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    yield
