# M1 local UI shell

Status: independently accepted M1-06a shell on 2026-10-29, source `476d77d`, using the user-approved M1 visual and navigation direction. This is not full M1-06 acceptance. The UI is served from package-owned static resources at `/ui/`; `/` redirects there. The existing `/health` response and `/docs` OpenAPI interface remain available.

The browser makes same-origin health requests only. The overview reports process liveness without inferring Runtime state. A failed check is shown as unknown or stale. Projects, Tasks, Runs, configuration history and execution controls remain unavailable until their APIs are connected. The instruction editor is explicitly an unscoped local browser draft; it is not saved to a Project, assembled as effective context or sent to an agent.

The shell has semantic light/dark tokens, explicit theme preference persisted in browser storage, system preference as the initial default, keyboard focus, responsive sidebar navigation and real hash routes for browser Back/Forward. The theme preference is applied in the document head before the stylesheet. Storage failures are handled without blocking the UI. The shell contains no remote fonts, imagery, scripts, services or product records.

## Local use

Run `./launcher.sh` and open `http://127.0.0.1:8000/` or `http://127.0.0.1:8000/ui/`. The launcher continues to bind only to loopback. `/health` checks the local service process; it does not start, inspect or stop a product Runtime.

## Verification evidence

`uv sync --locked` passed. Focused checks passed: `uv run --locked pytest -q tests/unit/test_ui_shell.py tests/unit/test_launcher.py` (7 passed); `uv run --locked ruff check .`; `uv run --locked ruff format --check .` (197 files); `uv run --locked mypy src tests`; and `uv run --locked mypy --no-incremental src tests` (117 source files in each mypy run).

Final acceptance rebuilt the wheel and sdist from the frozen source; both contain `control_plane/web/index.html`, `styles.css` and `app.js`. The wheel was installed with the locked runtime pins into a fresh virtual environment outside the source tree and served from an unrelated working directory. The installed HTTP smoke returned 200 for `/ui/`, `/ui/styles.css`, `/ui/app.js`, `/health` and `/docs` with the expected content types, and 307 from `/` and `/ui` to `/ui/`. Served asset bytes matched the reviewed SHA-256 values. Encoded traversal and unlisted asset paths returned 404; only three fixed asset routes exist. The frozen-source full suite passed 1659 tests.

`node /tmp/agent-harness-m1-completion/ui-shell/check.cjs` passed real-browser checks for live and failed health observations, hash Back/Forward, browser-local draft preview, persisted and system-default themes, blocked storage, keyboard focus, mobile navigation and no narrow horizontal overflow. `node /tmp/agent-harness-m1-completion/ui-shell/timeout.cjs` uses Playwright virtual time to stall a health check for the 10-second bound; it verifies stale status with Runtime still unknown, re-enabled Refresh, and a successful retry. Browser requests made no cross-origin requests or non-read methods. Normal-text contrast minima measured 4.59:1 in light mode and 4.76:1 in dark mode across body, muted and inset text, selected navigation, status labels, focus, primary and disabled controls.

Both browser scripts also passed against the installed server. Light, dark and narrow Tasks screenshots were reviewed as local evidence; they are not committed.

This evidence does not establish product Runtime, project persistence, task submission, cancellation, provider integration, quota, authorization or recovery behavior. Independent source review and final acceptance passed. Browser checks used Chromium only; full accessibility conformance is not claimed.
