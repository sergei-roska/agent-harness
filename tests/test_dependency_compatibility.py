from pathlib import Path
from typing import TypedDict

import httpx
import pytest
from fastapi import FastAPI
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, Field


class CounterInput(BaseModel):
    increment: int = Field(gt=0)


class CounterState(TypedDict, total=False):
    increment: int
    total: int


class CounterResult(BaseModel):
    total: int


async def increment_total(state: CounterState) -> CounterState:
    request = CounterInput.model_validate(state)
    return {"total": state.get("total", 0) + request.increment}


@pytest.mark.asyncio
async def test_async_langgraph_state_survives_sqlite_checkpointer_reopen(
    tmp_path: Path,
) -> None:
    database = tmp_path / "checkpoint.sqlite"
    config: RunnableConfig = {"configurable": {"thread_id": "compatibility-fixture"}}

    async with AsyncSqliteSaver.from_conn_string(str(database)) as checkpointer:
        graph = StateGraph(CounterState)
        graph.add_node("increment", increment_total)
        graph.add_edge(START, "increment")
        graph.add_edge("increment", END)
        app = graph.compile(checkpointer=checkpointer)

        result = await app.ainvoke({"increment": 4}, config)
        assert CounterResult.model_validate(result).total == 4

    async with AsyncSqliteSaver.from_conn_string(str(database)) as reopened:
        graph = StateGraph(CounterState)
        graph.add_node("increment", increment_total)
        graph.add_edge(START, "increment")
        graph.add_edge("increment", END)
        app = graph.compile(checkpointer=reopened)

        recovered = await app.aget_state(config)
        assert recovered.values == {"increment": 4, "total": 4}


@pytest.mark.asyncio
async def test_fastapi_validates_request_response_and_invalid_input_in_process() -> None:
    class Request(BaseModel):
        value: str = Field(min_length=1)

    class Response(BaseModel):
        normalized: str

    app = FastAPI()

    @app.post("/normalize", response_model=Response)
    async def normalize(request: Request) -> Response:
        return Response(normalized=request.value.strip())

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        valid = await client.post("/normalize", json={"value": "  ready  "})
        invalid = await client.post("/normalize", json={"value": ""})

    assert valid.status_code == 200
    assert Response.model_validate(valid.json()).normalized == "ready"
    assert invalid.status_code == 422
