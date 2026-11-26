"""Send one Product API request through the in-process app (same composition as serve).

Usage: api.py METHOD PATH [BODY.json]
Environment: ROOT (Product state root), RUNTIME_ID, BINDING=project_id:revision:snapshot_id
No socket is opened; submissions are only queued until an owner START.
A review POST is retried (6 tries, 20 s apart) on 409 review_busy or 503 product_review_unavailable:
for about a minute after a Task reaches WAITING_FOR_APPROVAL the live owner still holds its Run.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

import httpx

from agent_harness.control_plane.app import create_app
from agent_harness.control_plane.product_api import (
    PinnedProductTaskSnapshotSelector,
    ProductTaskSnapshotBinding,
    open_existing_product_task_submission_service,
)


async def _send(method: str, path: str, body: object) -> None:
    project_id, revision, snapshot_id = os.environ["BINDING"].split(":")
    selector = PinnedProductTaskSnapshotSelector(
        (
            ProductTaskSnapshotBinding(
                project_id=project_id, project_revision=int(revision), snapshot_id=snapshot_id
            ),
        )
    )
    service = open_existing_product_task_submission_service(
        Path(os.environ["ROOT"]), os.environ["RUNTIME_ID"], snapshot_selector=selector
    )
    app = create_app(
        None, port=8000, enabled_scenarios=("SUCCESS",), product_task_submission_service=service
    )
    transport = httpx.ASGITransport(app=app)
    headers = {"X-Agent-Harness": "1", "Content-Type": "application/json"}
    retry_codes = {"review_busy", "product_review_unavailable"}
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8000") as client:
        for attempt in range(6):
            response = await client.request(method, path, json=body, headers=headers)
            try:
                code = (response.json().get("error") or {}).get("code")
            except (ValueError, AttributeError):
                code = None
            if not (method == "POST" and path.endswith("/review") and code in retry_codes):
                break
            print(f"retry {attempt + 1}: {response.status_code} {code}", file=sys.stderr)
            await asyncio.sleep(20)
    print(response.status_code)
    try:
        print(json.dumps(response.json(), indent=1))
    except ValueError:
        print(response.text)


def main() -> int:
    method, path = sys.argv[1], sys.argv[2]
    body = json.loads(Path(sys.argv[3]).read_text()) if len(sys.argv) > 3 else None
    asyncio.run(_send(method, path, body))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
