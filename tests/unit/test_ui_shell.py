from fastapi.testclient import TestClient

from agent_harness.control_plane.app import app


def test_ui_routes_serve_package_shell_and_assets() -> None:
    with TestClient(app) as client:
        root = client.get("/", follow_redirects=False)
        ui = client.get("/ui/")
        stylesheet = client.get("/ui/styles.css")
        script = client.get("/ui/app.js")
        health = client.get("/health")
        docs = client.get("/docs")

    assert root.status_code == 307
    assert root.headers["location"] == "/ui/"
    assert ui.status_code == 200
    assert ui.headers["content-type"].startswith("text/html")
    assert b'id="app"' in ui.content
    assert b"/ui/styles.css" in ui.content
    assert b"/ui/app.js" in ui.content
    theme_bootstrap = ui.text.index("localStorage.getItem('harness-ui-theme')")
    stylesheet_link = ui.text.index('<link rel="stylesheet" href="/ui/styles.css">')
    assert theme_bootstrap < stylesheet_link
    assert stylesheet.status_code == 200
    assert stylesheet.headers["content-type"].startswith("text/css")
    assert b"--canvas:" in stylesheet.content
    assert script.status_code == 200
    assert script.headers["content-type"].startswith("text/javascript")
    assert b"'/status'" in script.content
    assert health.status_code == 200
    assert health.json()["status"] == "ok"
    assert docs.status_code == 200


def test_ui_shell_connects_only_to_project_scoped_fixture_routes() -> None:
    with TestClient(app) as client:
        html = client.get("/ui/").text
        script = client.get("/ui/app.js").text

    for unsupported_claim in ("TASK-104", "Good morning, Alex", "Project pulse"):
        assert unsupported_claim not in html
    assert "'/api/v1'" in script
    assert "X-Agent-Harness" in script
    assert "stale_revision" in script
    assert "client_request_id" in script
    assert "FINISHED_FIRST" in script
    assert "UNRESOLVED" in script
    assert "innerHTML" not in script
    assert "fetch('http" not in script


def test_ui_uses_saved_preview_revision_and_distinguishes_report_claims() -> None:
    with TestClient(app) as client:
        script = client.get("/ui/app.js").text

    assert "revision: String(project.revision)" in script
    assert "result.revision !== project.revision" in script
    assert "Caller report" in script
    assert "journal-verified" not in script
    assert "outcome may be unknown" in script


def test_ui_routes_do_not_expose_arbitrary_files() -> None:
    with TestClient(app) as client:
        traversal = client.get("/ui/%2e%2e/%2e%2e/README.md")
        arbitrary = client.get("/ui/web/index.html")

    assert traversal.status_code == 404
    assert arbitrary.status_code == 404
