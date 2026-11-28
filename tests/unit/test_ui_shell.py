import re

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


def test_ui_exposes_product_mode_without_falling_back_to_fixture_data() -> None:
    with TestClient(app) as client:
        html = client.get("/ui/").text
        script = client.get("/ui/app.js").text

    assert 'id="modeLabel"' in html
    assert 'id="modeNote"' in html
    assert "new URLSearchParams(location.search).get('mode') === 'product'" in script
    assert "if (productRequested)" in script
    assert "await api('/status')" in script
    assert "await api('/product/projects')" in script
    product_load = script[
        script.index("async function loadProductProjects()") : script.index(
            "function selectedProductProject()"
        )
    ]
    assert "state.mode = 'product-error'" in product_load
    assert "Fixture data is not substituted." in script
    overview = script[
        script.index("function renderProductOverview()") : script.index(
            "function renderProductTasks()"
        )
    ]
    assert "Task, cancellation and resume requests can be queued." in overview
    assert "Current Task records are read-only" in overview
    assert "Task, cancellation and resume requests can be queued from Board" in overview
    assert "Runtime start and stop controls are unavailable" in overview
    assert "Eligible Tasks can be reviewed after opening the current report" in overview
    assert "rejection closes the Task as failed" in overview
    assert "Task actions, Runtime controls" not in overview
    assert script.count("setNotice('Connected to the Product Control Plane.', 'connected')") == 2


def test_product_runtime_navigation_is_separate_and_never_uses_fixture_status() -> None:
    with TestClient(app) as client:
        html = client.get("/ui/").text
        script = client.get("/ui/app.js").text
        stylesheet = client.get("/ui/styles.css").text

    assert 'id="productRuntimeNav"' in html
    assert 'href="#runtime" data-route="runtime"' in html
    assert 'id="productRuntimeNav" hidden' in html
    assert (
        "'runtime'" in script[script.index("const pages =") : script.index("const requestTimeout")]
    )
    assert "runtimeNavigation.hidden = state.mode !== 'product';" in script
    route = script[script.index("function renderPage(route)") : script.index("function heading(")]
    assert route.index("if (route === 'runtime')") < route.index(
        "if (state.mode === 'product-error')"
    )
    assert "renderProductRuntimeUnavailable();" in route
    assert "renderProductRuntimePage();" in route
    unavailable = script[
        script.index("function renderProductRuntimeUnavailable()") : script.index(
            "function renderProductRuntimeReviewNotice()"
        )
    ]
    assert "Fixture observations are not substituted." in unavailable
    assert "No Product Runtime journal status shown" in unavailable
    assert "Checking the local data source before reading Product Runtime status." in unavailable
    assert "href: '?mode=product#runtime'" in unavailable
    assert "await readRuntime()" not in unavailable
    assert ".nav a[hidden] { display: none; }" in stylesheet


def test_product_runtime_status_response_is_strictly_validated() -> None:
    with TestClient(app) as client:
        script = client.get("/ui/app.js").text

    validator = script[
        script.index("function validateProductRuntimeStatus(value)") : script.index(
            "function renderProductRuntimeUnavailable()"
        )
    ]
    assert "hasExactProductKeys(value, productRuntimeStatusKeys)" in validator
    assert "validOpaqueProductId(value.runtime_id)" in validator
    assert "Number.isSafeInteger(value.journal_revision)" in validator
    assert "Number.isSafeInteger(value.last_generation)" in validator
    assert "typeof value.recovery_only !== 'boolean'" in validator
    assert "productRuntimeTimestamp(value.observed_at) === null" in validator
    assert "hasExactProductKeys(owner, productRuntimeOwnerKeys)" in validator
    assert "!productRuntimeStates.includes(owner.state)" in validator
    assert "owner.generation !== value.last_generation" in validator
    assert "created > updated" in validator
    assert (
        "terminal && (finished === null || finished < created || finished > updated)" in validator
    )
    assert "(!terminal && owner.finished_at !== null)" in validator
    assert "recordedOwner = null" in validator
    assert "recorded_owner: recordedOwner" in validator


def test_product_runtime_page_uses_honest_recorded_state_and_explicit_controls() -> None:
    with TestClient(app) as client:
        script = client.get("/ui/app.js").text

    page = script[
        script.index("function renderProductRuntimePage()") : script.index(
            "function productRuntimeContextIsCurrent(request)"
        )
    ]
    controls = script[
        script.index("function renderProductRuntimeControls()") : script.index(
            "function renderProductRuntimeReviewNotice()"
        )
    ]
    assert "Recorded Runtime state" in page
    assert "No owner recorded" in page
    assert "Journal read time" in page
    assert "Owner last updated" in page
    assert "Owner finished at" in page
    assert "The journal read time is not a heartbeat." in page
    assert "Recorded state may differ from current process state." in page
    assert "owner_condition" not in page
    assert "ownerView(" not in page
    assert "process.status" not in page
    assert "PRESENT" not in page
    assert "ABSENT" not in page
    assert "renderProductRuntimeControls()" in page
    assert "Fixed fake (offline)" in controls
    assert "Codex (live)" in controls
    assert "prepareProductRuntimeCommand('START')" in controls
    assert "prepareProductRuntimeCommand('STOP')" in controls
    assert "Retry exact command" in controls
    assert "Codex live START may dispatch queued Tasks and consume provider quota." in controls
    assert "command.ui." in controls
    assert "renderProductReviewDecisionPanel" not in page
    assert "loadProductRuntimeStatus" in page
    assert "role: 'alert'" in page


def test_product_runtime_reads_are_explicit_only_and_race_guarded() -> None:
    with TestClient(app) as client:
        script = client.get("/ui/app.js").text

    route = script[
        script.index("function renderRoute()") : script.index("function updateSelector()")
    ]
    # The Runtime loader ends where the Codex profile block begins; profile actions post by design.
    loader = script[
        script.index("function productRuntimeContextIsCurrent(request)") : script.index(
            "const profileCredentialLabels = {"
        )
    ]
    poll = script[
        script.index("async function poll()") : script.index(
            "document.getElementById('themeButton')"
        )
    ]
    selector = script[
        script.index("selector.addEventListener('change'") : script.index(
            "document.querySelectorAll('[data-route]')"
        )
    ]
    invalidate = script[
        script.index("function routeFromUrl(value)") : script.index("function navigate(route)")
    ]
    navigation = script[
        script.index("function navigate(route)") : script.index("function renderRoute()")
    ]
    hashchange = script[
        script.index("window.addEventListener('hashchange'") : script.index("setTheme(state.theme)")
    ]
    anchor_navigation = script[
        script.index("document.querySelectorAll('a[href^=\"#\"]')") : script.index(
            "window.addEventListener('hashchange'"
        )
    ]
    assert (
        "enteredProductRuntimePage = onProductRuntimePage && !state.productRuntimePageActive"
        in route
    )
    assert "if (enteredProductRuntimePage) loadProductRuntimeStatus();" in route
    assert "invalidateProductRuntimePageRequest();" in route
    assert "await api('/product/runtime/status')" in loader
    assert "start_command" in loader and "stop_command" in loader
    assert "request === state.productRuntimeRequest" in loader
    assert loader.count("if (!productRuntimeContextIsCurrent(request)) return;") == 2
    assert "if (productRuntimeContextIsCurrent(request)) {" in loader
    assert "state.mode === 'product'" in loader
    assert "activeRoute() === 'runtime'" in loader
    assert "validateProductRuntimeStatus(response)" in loader
    assert "sendRuntimeCommand" not in loader
    assert "method: 'POST'" not in loader
    assert "renderKeepingFocus(app, renderRoute);" in loader
    assert "state.productRuntimeStatus = null;" in loader
    assert "state.productRuntimeError = error && error.status === 503" in loader
    assert "const request = ++state.productRuntimeRequest;" in loader
    assert "function invalidateProductRuntimePageRequest()" in invalidate
    assert "state.productRuntimePageActive = false;" in invalidate
    assert "state.productRuntimeRequest += 1;" in invalidate
    assert "state.productRuntimeStatus = null;" in invalidate
    assert "state.productRuntimeError = null;" in invalidate
    assert "state.productRuntimePageActive && route.split(/[/?]/)[0] !== 'runtime'" in navigation
    assert "routeFromUrl(event.oldURL)" in hashchange
    assert "routeFromUrl(event.newURL)" in hashchange
    assert "oldRoute === 'runtime' && newRoute !== 'runtime'" in hashchange
    assert (
        "oldRoute !== 'runtime' && newRoute === 'runtime' && state.productRuntimePageActive"
        in hashchange
    )
    assert "invalidateProductRuntimePageRequest();" in hashchange
    assert "routeFromUrl(link.href) !== 'runtime'" in anchor_navigation
    assert "invalidateProductRuntimePageRequest();" in anchor_navigation
    assert "loadProductRuntimeStatus" not in poll
    assert "readRuntime()" not in poll or "state.mode === 'fixture'" in poll
    assert "productRuntimeRequest" not in selector
    assert "productRuntimeStatus" not in selector
    assert "productRuntimeError" not in selector


def test_product_runtime_review_notice_hides_record_and_only_returns_to_task() -> None:
    with TestClient(app) as client:
        script = client.get("/ui/app.js").text

    notice = script[
        script.index("function renderProductRuntimeReviewNotice()") : script.index(
            "function renderProductRuntimePage()"
        )
    ]
    assert "record.receipt" not in notice
    assert "record.decision" not in notice
    assert "Return to original Task" in notice
    assert "renderProductReviewDecisionPanel" not in notice
    assert "retryProductReviewDecision" not in notice
    assert "productReviewDecisionRecordError" in notice


def test_product_task_reads_are_project_scoped_bounded_and_stale_guarded() -> None:
    with TestClient(app) as client:
        script = client.get("/ui/app.js").text

    assert (
        "'/product/projects/' + encodeURIComponent(project.project_id) + '/tasks' + query" in script
    )
    assert "'?limit=32'" in script
    assert "'&cursor=' + encodeURIComponent(cursor)" in script
    assert "function productTasksContextIs(projectId, request)" in script
    assert "function productDetailContextIs(projectId, taskId, request)" in script
    assert "state.productListRequest === request" in script
    assert "state.productDetailRequest === request" in script
    assert "No Tasks on this page" in script
    assert "Queued requests without a Task are not listed yet." in script


def test_product_detail_renders_task_and_run_facts_without_claiming_artifact_verification() -> None:
    with TestClient(app) as client:
        script = client.get("/ui/app.js").text

    detail = script[
        script.index("function renderProductTaskDetailBody(target)") : script.index(
            "async function loadProductProjects()"
        )
    ]
    assert "acceptance_criteria" in detail
    assert "detail.current_run" in detail
    assert "The Run stays open until you approve or reject the result below." in detail
    assert "detail.artifacts" in detail
    assert "Metadata alone does not verify artifact bytes." in detail
    assert "The server checks recorded size and SHA-256 before sending a download." in detail
    assert "Cancellation and resume receipts describe requests, not Task state." in detail
    assert "innerHTML" not in detail
    assert (
        "decodeURIComponent" in script
        and "catch (error) { state.selectedSubmission = ''; }" in script
    )


def test_product_review_report_requires_a_fresh_exact_waiting_target() -> None:
    with TestClient(app) as client:
        script = client.get("/ui/app.js").text

    target = script[
        script.index("function productReviewTargetState(detail)") : script.index(
            "function sameProductReviewTarget"
        )
    ]
    panel = script[
        script.index("function renderProductReviewReportPanel(detail)") : script.index(
            "async function loadProductReviewReport(detail)"
        )
    ]
    assert "detail.task.state !== 'WAITING_FOR_APPROVAL'" in target
    assert "detail.review_target === null" in target
    assert "hasExactProductKeys(target, productReviewTargetKeys)" in target
    assert "target.run_id !== run.run_id" in target
    assert "Number.isSafeInteger(detail.task.revision)" in target
    assert "Number.isSafeInteger(target.byte_count)" in target
    assert "target.byte_count > 1_048_576" in target
    assert "target.media_type !== 'application/json'" in target
    assert "state.productDetailInFlight" in panel
    assert "state.productDetailError" in panel
    assert "No current published report is available" in panel
    assert "current review target details are invalid" in panel


def test_product_review_report_request_is_explicit_scoped_get_with_exact_selectors() -> None:
    with TestClient(app) as client:
        script = client.get("/ui/app.js").text

    panel = script[
        script.index("function renderProductReviewReportPanel(detail)") : script.index(
            "async function loadProductReviewReport(detail)"
        )
    ]
    request = script[
        script.index("async function loadProductReviewReport(detail)") : script.index(
            "const productReviewDecisionReceiptKeys"
        )
    ]
    assert "() => loadProductReviewReport(detail)" in panel
    assert "new URLSearchParams({" in request
    assert "run_id: capture.target.run_id" in request
    assert "artifact_id: capture.target.artifact_id" in request
    assert "sha256: capture.target.sha256" in request
    assert "encodeURIComponent(capture.projectId)" in request
    assert "encodeURIComponent(capture.taskId)" in request
    assert "+ '/review-report?' + query" in request
    assert "const response = await api(path);" in request
    assert "method: 'POST'" not in request
    assert script.count("loadProductReviewReport(detail)") == 2
    assert "'product-review-report-view'" in panel
    report_render = script[
        script.index("function renderProductReviewReportState()") : script.index(
            "function renderProductReviewReportPanel(detail)"
        )
    ]
    assert "renderKeepingFocus(target" in report_render


def test_product_review_report_response_is_strict_and_rendered_as_plain_text() -> None:
    with TestClient(app) as client:
        script = client.get("/ui/app.js").text

    validator = script[
        script.index("function validateProductReviewReportResponse(value, capture)") : script.index(
            "function invalidateProductReviewReport()"
        )
    ]
    panel = script[
        script.index("function renderProductReviewReportPanel(detail)") : script.index(
            "async function loadProductReviewReport(detail)"
        )
    ]
    plain_object = script[
        script.index("function isPlainProductObject(value)") : script.index(
            "function hasExactProductKeys"
        )
    ]
    assert "!Array.isArray(value)" in plain_object
    assert "hasExactProductKeys(value, ['report', 'target'])" in validator
    assert "sameProductReviewTarget(value.target, capture.target)" in validator
    assert "hasExactProductKeys(value.report, productReviewReportKeys)" in validator
    assert "report.schema_version !== 1" in validator
    assert "report.report_kind !== 'PRODUCT_CHANGE_REPORT'" in validator
    assert "report.project_id !== capture.projectId" in validator
    assert "report.task_id !== capture.taskId" in validator
    assert "report.branch_name.length > 256" in validator
    assert "report.diff_stat.length > 65_536" in validator
    assert "report.final_message.length > 262_144" in validator
    assert "Published result commit" in panel
    assert (
        "role: 'status', text: 'Published report loaded for this current review target.'" in panel
    )
    assert "The server verified these report bytes against recorded size and SHA-256." in panel
    assert "This does not establish correctness or the current workspace HEAD." in panel
    assert "Diff statistics are not a full file diff." in panel
    assert "el('pre', { className: 'result-text', text: result.report.final_message })" in panel
    assert "innerHTML" not in panel


def test_product_review_report_rejects_late_responses_and_invalidates_on_navigation_refresh() -> (
    None
):
    with TestClient(app) as client:
        script = client.get("/ui/app.js").text

    context = script[
        script.index(
            "function productReviewReportContextIsCurrent(capture, request)"
        ) : script.index("function validateProductReviewReportResponse")
    ]
    request = script[
        script.index("async function loadProductReviewReport(detail)") : script.index(
            "function renderProductCancellationPanel(detail)"
        )
    ]
    navigate = script[
        script.index("function navigate(route)") : script.index("function renderRoute()")
    ]
    detail_refresh = script[
        script.index("async function loadProductTaskDetail()") : script.index(
            "function renderOverview()"
        )
    ]
    project_switch = script[
        script.index("selector.addEventListener('change'") : script.index(
            "window.addEventListener('hashchange'"
        )
    ]
    assert "state.productReviewReportRequest !== request" in context
    assert "state.productReviewReportContext !== capture" in context
    assert "state.productProjectId !== capture.projectId" in context
    assert "state.selectedSubmission !== capture.taskId" in context
    assert "activeRoute() !== 'task-detail'" in context
    assert "state.productDetailInFlight" in context
    assert "detail.task.revision === capture.revision" in context
    assert "sameProductReviewTarget(targetState.target, capture.target)" in context
    assert request.count("if (!productReviewReportContextIsCurrent(capture, request)) return;") >= 2
    assert "invalidateProductReviewReport();" in navigate
    assert "invalidateProductReviewReport();" in detail_refresh
    assert "selectProductProject(selected);" in project_switch
    context_reset = script[
        script.index("function selectProductProject(") : script.index("function updateSelector()")
    ]
    assert "invalidateProductProjectContext();" in context_reset
    assert "invalidateProductDetailContext();" in context_reset
    assert "invalidateProductReviewReport();" in context_reset
    assert "window.addEventListener('hashchange'" in script
    hashchange = script[script.index("window.addEventListener('hashchange'") :]
    assert "invalidateProductReviewReport();" in hashchange


def test_product_review_report_errors_distinguish_stale_target_from_unavailable_or_invalid() -> (
    None
):
    with TestClient(app) as client:
        script = client.get("/ui/app.js").text

    request = script[
        script.index("async function loadProductReviewReport(detail)") : script.index(
            "function renderProductCancellationPanel(detail)"
        )
    ]
    panel = script[
        script.index("function renderProductReviewReportPanel(detail)") : script.index(
            "async function loadProductReviewReport(detail)"
        )
    ]
    assert "if (error.status === 409)" in request
    assert "kind: 'target_changed'" in request
    assert "The review target changed on the server." in request
    assert "if (error.status === 503)" in request
    assert "kind: 'unavailable'" in request
    assert "kind: 'invalid_response'" in request
    assert "Refresh Task details" in panel
    assert (
        "['target_changed', 'invalid_response'].includes(state.productReviewReportError.kind)"
        in panel
    )
    assert "View report again" in panel
    assert "You can retry this exact read." in request


def test_product_review_decision_requires_the_opened_report_and_exact_fresh_context() -> None:
    with TestClient(app) as client:
        script = client.get("/ui/app.js").text

    ready = script[
        script.index("function reviewDecisionReadyContext(detail)") : script.index(
            "function renderProductReviewDecisionPanel(detail)"
        )
    ]
    request = script[
        script.index(
            "async function requestProductReviewDecision(detail, decision)"
        ) : script.index("async function retryProductReviewDecision()")
    ]
    panel = script[
        script.index("function renderProductReviewDecisionPanel(detail)") : script.index(
            "function retryProductReviewDecisionStorageCheck()"
        )
    ]
    assert "productDetailMatchesSelection()" in ready
    assert "state.productDetail !== detail" in ready
    assert "state.productDetailInFlight" in ready
    assert "state.productDetailError" in ready
    assert "state.productReviewReportInFlight !== null" in ready
    assert "productReviewReportContextIsCurrent(reportContext, reportRequest)" in ready
    assert "state.productReviewDecisionRecord" in ready
    assert "detail.task.revision" in ready
    assert "targetState.target.run_id" in ready
    assert "result.report.head_commit_id" in ready
    assert "This records a decision for the published report you opened." in panel
    assert "Rejection closes the Task as FAILED; it does not request rework." in panel
    assert "Approve published change" in panel
    assert "Reject and close Task as failed" in panel
    assert "state.productReviewDecisionStorageError" in request
    assert "saveProductReviewDecisionRecord(record)" in request
    assert "await sendProductReviewDecisionRecord(state.productReviewDecisionRecord);" in request


def test_product_review_decision_record_has_separate_storage_and_exact_body_roundtrip() -> None:
    with TestClient(app) as client:
        script = client.get("/ui/app.js").text

    validate = script[
        script.index("function validateStoredProductReviewDecision(value)") : script.index(
            "function restoreProductReviewDecisionRecord()"
        )
    ]
    save = script[
        script.index("function saveProductReviewDecisionRecord(record)") : script.index(
            "function clearProductReviewDecisionRecord()"
        )
    ]
    create = script[
        script.index("function createProductReviewDecisionRecord(") : script.index(
            "async function requestProductReviewDecision"
        )
    ]
    assert "harness-ui-product-review-decision-v1" in script
    submission_marker: str = "harness-ui-product-submission-v1"
    assert submission_marker != "harness-ui-product-review-decision-v1"
    assert "status: 'PENDING'" in create
    assert "run_id: ready.run_id" in create
    assert "head_commit_id: ready.head_commit_id" in create
    assert "target: ready.target" in create
    assert "decision," in create
    assert "body_json: bodyJson" in create
    assert "client_request_id" not in create
    assert "confirmedKeys" in validate
    assert (
        "hasExactProductKeys(body, ['decision', 'result_artifact_id', 'result_artifact_sha256'])"
        in validate
    )
    assert "body.decision !== value.decision" in validate
    assert "sessionStorage.setItem(productReviewDecisionStorageKey, serialized)" in save
    assert "sessionStorage.getItem(productReviewDecisionStorageKey) !== serialized" in save
    assert "validateStoredProductReviewDecision(record)" in save


def test_product_review_decision_retry_is_explicit_exact_and_independent_of_detail_state() -> None:
    with TestClient(app) as client:
        script = client.get("/ui/app.js").text

    retry = script[
        script.index("async function retryProductReviewDecision()") : script.index(
            "async function sendProductReviewDecisionRecord(record)"
        )
    ]
    send = script[
        script.index("async function sendProductReviewDecisionRecord(record)") : script.index(
            "function discardPendingProductReviewDecision()"
        )
    ]
    restore = script[
        script.index("function restoreProductReviewDecisionRecord()") : script.index(
            "function saveProductReviewDecisionRecord(record)"
        )
    ]
    panel = script[
        script.index("function renderProductReviewDecisionPanel(detail)") : script.index(
            "function retryProductReviewDecisionStorageCheck()"
        )
    ]
    assert "record.status !== 'PENDING'" in retry
    assert "verifyProductReviewDecisionStorage(record)" in retry
    assert "await sendProductReviewDecisionRecord(record);" in retry
    assert "productDetailMatchesSelection" not in retry
    assert "state.productDetail" not in retry
    assert "method: 'POST'" in send
    assert "rawBody: record.body_json" in send
    assert "productReviewDecisionRequest === request" in send
    assert "loadProductTaskDetail" not in send
    assert "sendProductReviewDecisionRecord" not in restore
    assert "Retry exact decision" in panel
    assert "record.status === 'CONFIRMED'" in panel
    assert "state.productReviewDecisionInFlight !== null" in panel
    assert "The original decision may already be stored" in panel


def test_product_review_decision_receipt_is_exact_and_saved_even_after_navigation() -> None:
    with TestClient(app) as client:
        script = client.get("/ui/app.js").text

    validate = script[
        script.index(
            "function validateProductReviewDecisionReceipt(response, record)"
        ) : script.index("function validateStoredProductReviewDecision")
    ]
    send = script[
        script.index("async function sendProductReviewDecisionRecord(record)") : script.index(
            "function discardPendingProductReviewDecision()"
        )
    ]
    decision_panel = script[
        script.index("function renderProductReviewDecisionPanel(detail)") : script.index(
            "function retryProductReviewDecisionStorageCheck()"
        )
    ]
    assert "hasExactProductKeys(response, ['review'])" in validate
    for field in (
        "project_id",
        "task_id",
        "run_id",
        "decision",
        "result_artifact_id",
        "result_artifact_sha256",
        "head_commit_id",
        "actor_id",
        "task_state",
        "task_revision",
        "decided_at",
    ):
        assert "receipt." + field in validate
    assert "receipt.actor_id !== 'operator.local'" in validate
    assert "record.decision === 'APPROVED' ? 'COMPLETED' : 'FAILED'" in validate
    assert "Number.isSafeInteger(receipt.task_revision)" in validate
    assert "validateProductReviewDecisionReceipt(response, record)" in send
    assert "saveProductReviewDecisionRecord(confirmed)" in send
    assert "state.productReviewDecisionRecord = confirmed" in send
    assert "productReviewDecisionRequest === request" in send
    assert "productReviewDecisionMatchesSelection(confirmed)" in send
    assert "Its details are hidden because the current view changed." in send
    assert "loadProductTaskDetail" not in send
    assert "verified this review decision and closed the Task" in decision_panel
    assert "Refresh Task details to read the current state." in decision_panel
    assert "Retry receipt storage check" in decision_panel
    assert "Close verified receipt" in decision_panel


def test_product_review_decision_errors_conflicts_privacy_and_close_warning() -> None:
    with TestClient(app) as client:
        script = client.get("/ui/app.js").text

    send = script[
        script.index("async function sendProductReviewDecisionRecord(record)") : script.index(
            "function discardPendingProductReviewDecision()"
        )
    ]
    panel = script[
        script.index("function renderProductReviewDecisionPanel(detail)") : script.index(
            "function retryProductReviewDecisionStorageCheck()"
        )
    ]
    discard = script[
        script.index("function discardPendingProductReviewDecision()") : script.index(
            "function discardInvalidProductReviewDecision()"
        )
    ]
    close = script[
        script.index("function closeProductReviewDecisionReceipt()") : script.index(
            "function renderProductCancellationPanel(detail)"
        )
    ]
    assert "error.code === 'review_busy'" in send
    assert "The Task is busy. Retry the exact saved decision" in send
    assert "error.status === 409" in send
    assert "The original decision remains saved" in send
    assert "review_conflict" not in send or "review_busy" in send
    assert "productReviewDecisionMatchesSelection(record)" in panel
    assert "Its details are hidden here." in panel
    assert "Return to original Task" in panel
    assert "The original decision may already be stored" in discard
    assert "does not reverse it" in discard
    assert "state.productReviewDecisionInFlight !== null" in discard
    assert "The server retains this verified review decision" in close
    assert "Closing the local receipt allows a later explicit decision attempt" in close
    assert "loadProductTaskDetail();" in close


def test_product_artifact_metadata_shows_identity_and_links_to_verified_attachment_route() -> None:
    with TestClient(app) as client:
        script = client.get("/ui/app.js").text

    detail = script[
        script.index("function renderProductTaskDetailBody(target)") : script.index(
            "function renderProductCancellationPanel(detail)"
        )
    ]
    assert "Metadata alone does not verify artifact bytes." in detail
    assert "The server checks recorded size and SHA-256 before sending a download." in detail
    assert "Artifact ID" in detail
    assert "Recorded SHA-256" in detail
    assert "Run reference" in detail
    assert "text: 'Download verified bytes'" in detail
    assert "link.setAttribute('aria-label', 'Download verified bytes for '" in detail
    assert "target: '_blank'" in detail
    assert "rel: 'noopener noreferrer'" in detail
    assert "encodeURIComponent(task.project_id)" in detail
    assert "encodeURIComponent(task.task_id)" in detail
    assert "encodeURIComponent(artifact.artifact_id)" in detail
    assert "'/api/v1/product/projects/'" in detail
    assert "el('code', { text: artifact.sha256 })" in detail
    assert "innerHTML" not in detail


def test_product_detail_serves_reviewer_verdicts() -> None:
    with TestClient(app) as client:
        script = client.get("/ui/app.js").text

    assert "Reviewer/Tester verdicts" in script
    assert "REVIEWER_ROLE_REPORT" in script
    assert "REVIEWER_INVALID_REPORT" in script


def test_product_artifact_metadata_fails_closed_for_invalid_ambiguous_and_oversized_entries() -> (
    None
):
    with TestClient(app) as client:
        script = client.get("/ui/app.js").text

    validator = script[
        script.index("function validateProductArtifactSummaries(value)") : script.index(
            "function setNotice(text, kind)"
        )
    ]
    detail = script[
        script.index("function renderProductTaskDetailBody(target)") : script.index(
            "function renderProductCancellationPanel(detail)"
        )
    ]
    loader = script[
        script.index("async function loadProductTaskDetail()") : script.index(
            "function renderOverview()"
        )
    ]
    assert "if (!Array.isArray(value))" in validator
    assert "value.length > 128" in validator
    assert "validOpaqueProductId(artifact.artifact_id)" in validator
    assert "validOpaqueProductId(artifact.run_id)" in validator
    assert "/^[0-9a-f]{64}$/" in validator
    assert "['RESULT', 'VALIDATION'].includes(artifact.category)" in validator
    assert "Number.isFinite(Date.parse(artifact.created_at))" in validator
    assert "productArtifactDownloadLimit = 16_777_216" in script
    assert "byteCount <= productArtifactDownloadLimit" in validator
    assert "runsByArtifact" in validator
    assert "This artifact ID appears in multiple Runs" in validator
    assert "This artifact exceeds the 16 MiB download limit." in validator
    assert "Some artifact metadata is invalid; download is unavailable." in validator
    assert "Download unavailable" in detail
    assert "artifactSummaries.items" in loader
    assert "artifactSummaries.error" in loader


def test_product_detail_leads_with_state_and_groups_goal_criteria_and_run_facts() -> None:
    with TestClient(app) as client:
        script = client.get("/ui/app.js").text

    detail = script[
        script.index("function renderProductTaskDetailBody(target)") : script.index(
            "async function loadProductProjects()"
        )
    ]
    assert detail.index("card('Goal'") < detail.index("card('Acceptance criteria'")
    assert detail.index("card('Acceptance criteria'") < detail.index("card('Current Run'")
    assert detail.index("productStatusBadge(task.state)") < detail.index("card('Goal'")
    assert "productStatusBadge(run.state)" in detail
    for implementation_label in (
        "Journal revision",
        "Snapshot ID",
        "Storage revision",
        "SHA-256 metadata",
    ):
        assert implementation_label not in detail


def test_product_task_page_replaces_content_on_initial_load_and_repeat_refresh() -> None:
    with TestClient(app) as client:
        script = client.get("/ui/app.js").text

    render = script[
        script.index("function renderProductTasks()") : script.index(
            "function productTaskRow(task, stale)"
        )
    ]
    load = script[
        script.index("async function loadProductTasks()") : script.index(
            "function productDetailMatchesSelection()"
        )
    ]
    assert render.startswith("function renderProductTasks() {\n    app.replaceChildren();")
    assert "renderKeepingFocus(app, () => renderProductTasks());" in load
    assert "renderKeepingFocus(app, renderProductTasks);" in load
    assert "state.productListInFlight === flightKey" in load


def test_product_pagination_invalidates_cursors_and_retries_the_current_page() -> None:
    with TestClient(app) as client:
        script = client.get("/ui/app.js").text

    page = script[
        script.index("function renderProductTasks()") : script.index(
            "function productTaskRow(task, stale)"
        )
    ]
    load = script[
        script.index("async function loadProductTasks()") : script.index(
            "function renderProductTasksAfterRead()"
        )
    ]
    next_page = page[page.index("const next =") : page.index("actions.append(previous, next")]
    previous_page = page[page.index("const previous =") : page.index("const next =")]
    assert "state.productTaskNextCursor = null;" in next_page
    assert "state.productTaskNextCursor = null;" in previous_page
    assert load.index("state.productTaskNextCursor = null;") < load.index("try {")
    assert "const cursor = state.productTaskPageStarts[state.productTaskPageIndex] || null;" in load
    assert "state.productTaskNextCursor = result.next_cursor;" in load
    failure = load[load.index("} catch (error) {") : load.index("} finally {")]
    assert "productTaskNextCursor =" not in failure
    assert "state.productPageFocusKey = 'product-next-page';" in next_page
    assert "state.productPageFocusKey = 'product-previous-page';" in previous_page


def test_product_pagination_preserves_focus_without_focusing_disabled_buttons() -> None:
    with TestClient(app) as client:
        script = client.get("/ui/app.js").text

    assert "'product-previous-page'" in script
    assert "'product-next-page'" in script
    assert (
        "document.activeElement.getAttribute('data-focus-key') === 'product-refresh-tasks'"
        in script
    )
    assert "preferred && !preferred.disabled" in script
    assert "alternate && !alternate.disabled" in script
    assert "if (target && !target.disabled) target.focus({ preventScroll: true });" in script
    assert "filter(node => !node.disabled)" in script
    assert "state.productPageFocusKey = null;" in script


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


def test_ui_restored_draft_keeps_the_revision_it_was_based_on() -> None:
    with TestClient(app) as client:
        script = client.get("/ui/app.js").text

    assert "Object.assign(draft, stored, { dirty: true })" in script
    assert "baseRevision: project ? project.revision : null, dirty: true" not in script
    assert "expected_revision: draft.baseRevision" in script
    assert "{ ...body, expected_revision: project.revision }" not in script


def test_ui_labels_results_verified_only_when_the_api_says_so() -> None:
    with TestClient(app) as client:
        script = client.get("/ui/app.js").text

    assert "result.verified === true" in script
    assert "evaluation.verified === true" in script
    assert "resultVerified ? 'Byte-verified result' : 'Unverified result'" in script
    assert (
        "evaluationVerified ? 'Verified acceptance evidence' : 'Unverified acceptance evidence'"
        in script
    )
    assert "'Byte-verified result', resultBody" not in script
    assert "Unverified: " in script


def test_ui_runtime_poll_is_single_flight_and_fails_closed() -> None:
    with TestClient(app) as client:
        script = client.get("/ui/app.js").text

    assert "setInterval" not in script
    assert "window.setTimeout(poll, 5000)" in script
    assert "if (state.pollInFlight) return;" in script
    assert "await readRuntime();" in script
    assert "if (request !== state.runtimeRequest) return;" in script
    assert "state.runtime = null;" in script


def test_ui_applies_cancellation_responses_only_to_their_task_context() -> None:
    with TestClient(app) as client:
        script = client.get("/ui/app.js").text

    guard = "if (!detailContextIs(project.project_id, submissionId)) return;"
    assert "function detailContextIs(projectId, submissionId)" in script
    assert guard in script
    assert "response.task.submission.submission_id === submissionId" in script
    assert script.index(guard) < script.index("state.detail = response.task;")


def test_ui_disables_cancellation_when_the_api_reports_it_unavailable() -> None:
    with TestClient(app) as client:
        script = client.get("/ui/app.js").text

    assert (
        "state.cancellationUnavailable || detail.status.cancellation_read === 'UNAVAILABLE'"
        in script
    )
    assert "&& !cancellationUnavailable;" in script
    assert "failure.status === 501 || failure.code === 'cancellation_unavailable'" in script


def test_ui_renders_only_the_detail_of_the_selected_task() -> None:
    with TestClient(app) as client:
        script = client.get("/ui/app.js").text

    assert "function detailMatchesSelection()" in script
    assert "const detail = detailMatchesSelection() ? state.detail : null;" in script
    assert "detail.submission.project_id === state.projectId" in script


def test_ui_queues_route_driven_task_reads_instead_of_dropping_them() -> None:
    with TestClient(app) as client:
        script = client.get("/ui/app.js").text

    assert "if (!project || state.busy || state.polling) return;" not in script
    assert "if (!project || !submissionId || state.busy || state.polling) return;" not in script
    assert script.count("{ state.taskReadQueued = true; return; }") == 2
    assert "function drainTaskRead()" in script
    assert "} finally { state.polling = false; drainTaskRead(); }" in script


def test_ui_poll_refresh_keeps_keyboard_focus_and_skips_unchanged_renders() -> None:
    with TestClient(app) as client:
        script = client.get("/ui/app.js").text
        stylesheet = client.get("/ui/styles.css").text

    assert "function renderKeepingFocus(region, render)" in script
    assert "renderKeepingFocus(app, renderRoute)" in script
    assert "renderKeepingFocus(rows, renderTaskRows)" in script
    assert "renderKeepingFocus(target, () => renderDetailBody(target))" in script
    assert "data-focus-key" in script
    assert "if (changed && activeRoute() === 'overview')" in script
    assert "if (rows && changed)" in script
    assert "tabIndex = -1" in script
    assert '[tabindex="-1"]:focus-visible' in stylesheet


def test_ui_late_save_and_submit_responses_keep_the_selected_project() -> None:
    with TestClient(app) as client:
        script = client.get("/ui/app.js").text

    assert "const origin = state.projectId;" in script
    assert "if (state.projectId === origin) {" in script
    assert "await refreshProjectList();" in script
    assert "function configContextIs(projectId)" in script
    assert "function tasksContextIs(projectId)" in script
    guard = "if (!tasksContextIs(project.project_id)) {"
    assert guard in script
    selection = "state.selectedSubmission = response.submission.submission_id;"
    assert script.index(guard) < script.index(selection)
    assert script.index("if (state.projectId === origin) {") < script.index(
        "state.currentProject = saved;"
    )


def test_ui_keeps_stale_task_rows_marked_and_their_actions_disabled() -> None:
    with TestClient(app) as client:
        script = client.get("/ui/app.js").text

    assert "state.taskRowsStale = true;" in script
    assert "Last known status: the latest Task list read failed" in script
    assert "state.taskRowsStale), 'open:' + task.submission_id" in script
    assert "state.taskRowsStale || JSON.stringify(result.tasks)" in script


def test_ui_poll_rerender_keeps_the_mobile_navigation_state() -> None:
    with TestClient(app) as client:
        script = client.get("/ui/app.js").text

    render_route = script[
        script.index("function renderRoute() {") : script.index("function updateSelector() {")
    ]
    assert "closeMenu" not in render_route
    navigate_route = script[
        script.index("function navigate(route) {") : script.index("function renderRoute() {")
    ]
    assert "    closeMenu(false);\n" in navigate_route
    hashchange = script[
        script.index("window.addEventListener('hashchange'") : script.index("setTheme(state.theme)")
    ]
    assert "window.addEventListener('hashchange', event => {" in hashchange
    assert "closeMenu(false);" in hashchange
    assert "routeFromUrl(event.oldURL)" in hashchange
    assert "invalidateProductRuntimePageRequest();" in hashchange
    assert "renderRoute();" in hashchange


def test_open_mobile_sidebar_has_a_visible_close_control_and_returns_focus() -> None:
    with TestClient(app) as client:
        html = client.get("/ui/").text
        script = client.get("/ui/app.js").text
        stylesheet = client.get("/ui/styles.css").text

    sidebar = html[html.index('<aside class="sidebar"') : html.index("</aside>")]
    assert 'id="sidebarCloseButton"' in sidebar
    assert 'aria-label="Close menu (navigation)"' in sidebar
    assert sidebar.index('id="sidebarCloseButton"') < sidebar.index('<nav class="nav"')
    assert "sidebarCloseButton.addEventListener('click', () => closeMenu(true));" in script
    assert "if (open) sidebarCloseButton.focus();" in script
    default_close = stylesheet[
        stylesheet.index(".sidebar-close {") : stylesheet.index("@media(max-width:1000px)")
    ]
    mobile = stylesheet[
        stylesheet.index("@media(max-width:700px)") : stylesheet.index("@media(max-width:390px)")
    ]
    assert "display: none;" in default_close
    assert ".sidebar-close {\n    display: inline-flex;" in mobile


def test_ui_detail_read_failure_keeps_focus_and_does_not_repeat_the_render() -> None:
    with TestClient(app) as client:
        script = client.get("/ui/app.js").text

    assert "const failure = describeError(error);" in script
    assert "const changed = state.detail !== null || state.detailError !== failure;" in script
    assert "state.detailError = failure;" in script
    assert "renderKeepingFocus(target, () => panelMessage(target, failure, 'error'));" in script
    detail_route = script[
        script.index("function renderDetail() {") : script.index(
            "function renderDetailBody(target) {"
        )
    ]
    assert "state.detailError = null;" in detail_route


def test_ui_committed_save_reports_a_failed_project_list_refresh_separately() -> None:
    with TestClient(app) as client:
        script = client.get("/ui/app.js").text

    save = script[
        script.index("async function saveProject(") : script.index("async function loadPreview(")
    ]
    assert "loadProjects(false)" not in save
    assert save.index("savedProject = saved;") < save.index("await refreshProjectList();")
    assert "refreshFailure = describeError(refreshError);" in save
    assert "The save is committed, but the follow-up Project list refresh failed: " in save


def test_ui_never_infers_a_running_owner_from_the_control_head_alone() -> None:
    with TestClient(app) as client:
        script = client.get("/ui/app.js").text

    assert "function ownerView(runtime)" in script
    assert "runtime.owner_condition" in script
    assert "runtime.recovery_available === true" in script
    # Only an observed owner shows the head state; a lost or unconfirmed owner shows its own badge.
    assert "condition === 'PRESENT'" in script
    assert "badge: 'OWNER_LOST'" in script
    assert "head + '_UNCONFIRMED'" in script
    assert "statusBadge(state.runtime.state)" not in script
    assert "state.runtime.state === 'RUNNING'" not in script


def test_ui_offers_recovery_only_for_a_lost_owner_with_text() -> None:
    with TestClient(app) as client:
        script = client.get("/ui/app.js").text

    lost = script[script.index("condition === 'LOST'") :]
    lost = lost[: lost.index("return { badge: head + '_UNCONFIRMED'")]
    assert "Owner process lost; START recovers to a new generation." in lost
    assert "startBlocked: false, stopBlocked: true" in lost
    assert "nothing to stop" in lost
    unconfirmed = script[script.index("return { badge: head + '_UNCONFIRMED'") :]
    unconfirmed = unconfirmed[: unconfirmed.index("\n")]
    assert "startBlocked: true, stopBlocked: true" in unconfirmed
    assert "owner process is not confirmed" in unconfirmed
    assert "'OWNER_LOST'" in script[script.index("function statusBadge") :]


def test_ui_renders_evaluation_criteria_as_readable_lines_with_text_nodes() -> None:
    with TestClient(app) as client:
        script = client.get("/ui/app.js").text
        stylesheet = client.get("/ui/styles.css").text

    criterion = script[script.index("function criterionView(item)") :]
    criterion = criterion[: criterion.index("\n  }\n")]
    assert "'Criterion ' + item.criterion_index" in criterion
    assert "item.passed ? 'PASS' : 'FAIL'" in criterion
    assert "' bytes, actual '" in criterion
    assert "'SHA-256 match: ' + (match ? 'yes' : 'no')" in criterion
    assert "item.expected_sha256" in criterion and "item.actual_sha256" in criterion
    assert "innerHTML" not in criterion
    assert "key === 'criteria' && Array.isArray(value)" in script
    assert ".criterion-line" in stylesheet and ".criterion-hash code" in stylesheet


def test_ui_dispatch_evidence_badges_keep_their_inline_width() -> None:
    with TestClient(app) as client:
        script = client.get("/ui/app.js").text
        stylesheet = client.get("/ui/styles.css").text

    assert "className: 'report-line'" in script
    assert ".report-line > .status { flex: 0 0 auto; }" in stylesheet
    assert ".fact-row > .status { justify-self: start; }" in stylesheet


def _css_tokens(block: str) -> dict[str, str]:
    return dict(re.findall(r"(--[a-z-]+):\s*(#[0-9a-fA-F]{6})\s*;", block))


def _relative_luminance(hex_color: str) -> float:
    channels = []
    for index in (1, 3, 5):
        value = int(hex_color[index : index + 2], 16) / 255
        channels.append(value / 12.92 if value <= 0.03928 else ((value + 0.055) / 1.055) ** 2.4)
    red, green, blue = channels
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def _contrast(foreground: str, background: str) -> float:
    lighter, darker = sorted(
        (_relative_luminance(foreground), _relative_luminance(background)), reverse=True
    )
    return (lighter + 0.05) / (darker + 0.05)


def test_ui_disabled_buttons_read_as_disabled_in_every_variant_and_theme() -> None:
    with TestClient(app) as client:
        css = client.get("/ui/styles.css").text

    light = css[css.index(":root {") : css.index(':root[data-theme="dark"] {')]
    dark = css[css.index(':root[data-theme="dark"] {') : css.index("* {")]
    light_tokens = _css_tokens(light)
    dark_tokens = _css_tokens(dark)
    for tokens in (light_tokens, dark_tokens):
        assert _contrast(tokens["--disabled-ink"], tokens["--disabled-surface"]) >= 4.5
    assert _contrast("#ffffff", light_tokens["--accent"]) >= 4.5
    assert _contrast("#162039", dark_tokens["--accent"]) >= 4.5

    start = css.index("button:disabled {")
    disabled_rule = css[start : css.index("}", start)]
    assert "background: var(--disabled-surface);" in disabled_rule
    assert "border: 1px dashed var(--disabled-line);" in disabled_rule
    assert "box-shadow: var(--shadow-inset);" in disabled_rule
    assert "cursor: not-allowed;" in disabled_rule
    assert ".button.primary {" not in css
    assert ':root[data-theme="dark"] .button.primary {' not in css
    assert ".button.primary:not(:disabled) {" in css


def test_ui_replaces_a_command_notice_that_a_later_runtime_read_made_stale() -> None:
    with TestClient(app) as client:
        script = client.get("/ui/app.js").text

    read_runtime = script[
        script.index("async function readRuntime() {") : script.index(
            "async function sendRuntimeCommand("
        )
    ]
    assert "reviewCommandNotice(null);" in read_runtime
    assert "reviewCommandNotice(failure);" in read_runtime
    assert (
        "if (failure === null && runtimeCondition(state.runtime) === notice.key) return;" in script
    )
    assert "state.commandNotice = { text, key: runtimeCondition(state.runtime) };" in script
    assert "setNotice(operation.toUpperCase() + ' completed.'" not in script
    assert "setCommandNotice(operation.toUpperCase() + ' completed.'" in script


def test_ui_shows_the_failure_cause_only_from_the_verified_detail_fields() -> None:
    with TestClient(app) as client:
        script = client.get("/ui/app.js").text

    detail_body = script[
        script.index("function renderDetailBody(target) {") : script.index(
            "// A response may be applied only while"
        )
    ]
    assert "detail.task.run_state" in detail_body
    assert "detail.task.invocation_phase" in detail_body
    assert "detail.status.basis" in detail_body
    assert "causeCard(detail)" in detail_body
    cause = script[script.index("function causeCard(detail)") :]
    cause = cause[: cause.index("\n  function criterionView")]
    # Only the API's verified fields feed the card; each value is inserted as text.
    for field in (
        "detail.failure",
        "detail.actions",
        "failure.verified === true",
        "failure.error_kind",
        "failure.outcome",
        "item.operation",
        "item.state",
        "'Failed action: '",
        "'Not dispatched: '",
    ):
        assert field in cause
    assert "innerHTML" not in cause
    assert "The failure cause is not available" in cause
    assert "a verified closure" in cause
    assert "UNSAFE_ACTION" not in cause and "PROVIDER_AUTH_ERROR" not in cause
    assert "detail.spec.scenario" not in cause


def test_product_task_submission_is_bound_to_selected_revision_and_queue_only() -> None:
    with TestClient(app) as client:
        script = client.get("/ui/app.js").text

    panel = script[
        script.index("function renderProductSubmissionPanel(project)") : script.index(
            "function productSubmissionPayload("
        )
    ]
    assert "project.config_revision" in panel
    assert "Task goal" in panel
    assert "Acceptance criteria" in panel
    assert "Constraints (optional)" in panel
    assert "request is queued for Runtime" in panel
    assert "may not appear in Tasks until a Task record is created" in panel
    assert "state.mode === 'product'" in script
    assert "if (!project || !state.productAuthoringOpen) return null;" in panel


def test_product_submission_persists_identity_before_post_and_retries_exact_body() -> None:
    with TestClient(app) as client:
        script = client.get("/ui/app.js").text

    submit = script[
        script.index("async function submitProductTask(") : script.index(
            "async function retryProductSubmission()"
        )
    ]
    send = script[
        script.index("async function sendProductSubmissionRecord(") : script.index(
            "function discardPendingProductSubmission()"
        )
    ]
    assert "window.crypto.getRandomValues(bytes)" in script
    assert "sessionStorage.setItem(productSubmissionStorageKey, JSON.stringify(record))" in script
    assert submit.index("saveProductSubmissionRecord(record)") < submit.index(
        "sendProductSubmissionRecord(state.productSubmissionRecord)"
    )
    assert "rawBody: record.body_json" in send
    assert "The exact request and ID remain saved" in send
    assert "Retry sends the exact saved request and ID." in script
    assert "The request was not sent." in submit
    assert "A receipt arrived, but tab storage could not confirm it." in send
    save = script[
        script.index("function saveProductSubmissionRecord(record)") : script.index(
            "function clearProductSubmissionRecord()"
        )
    ]
    assert save.index("validateStoredProductSubmission(record)") < save.index(
        "sessionStorage.setItem(productSubmissionStorageKey"
    )
    assert "sessionStorage.getItem(productSubmissionStorageKey) !== JSON.stringify(record)" in save
    assert "The saved request could not be confirmed in this tab." in save
    assert "was not sent" not in save


def test_product_submission_rejects_over_limit_lists_before_persisting() -> None:
    with TestClient(app) as client:
        script = client.get("/ui/app.js").text

    payload = script[
        script.index("function productSubmissionPayload(") : script.index(
            "function createProductRequestId()"
        )
    ]
    submit = script[
        script.index("async function submitProductTask(") : script.index(
            "async function retryProductSubmission()"
        )
    ]
    save = script[
        script.index("function saveProductSubmissionRecord(record)") : script.index(
            "function clearProductSubmissionRecord()"
        )
    ]
    assert "if (accepted.length > 500)" in payload
    assert "if (constraintItems.length > 500)" in payload
    assert submit.index("productSubmissionPayload(") < submit.index("createProductRequestId()")
    assert submit.index("if (!saveProductSubmissionRecord(record))") < submit.index(
        "sendProductSubmissionRecord(state.productSubmissionRecord)"
    )
    assert save.index("validateStoredProductSubmission(record)") < save.index(
        "sessionStorage.setItem(productSubmissionStorageKey"
    )
    assert "The saved request failed local validation." in save
    assert "was not sent" not in save


def test_product_submission_validates_receipt_and_requires_explicit_warned_abandon() -> None:
    with TestClient(app) as client:
        script = client.get("/ui/app.js").text

    receipt = script[
        script.index("function validateProductReceipt(") : script.index(
            "function validateStoredProductSubmission("
        )
    ]
    abandon = script[
        script.index("function discardPendingProductSubmission()") : script.index(
            "function discardInvalidProductSubmission()"
        )
    ]
    assert "receipt.project_id !== record.project_id" in receipt
    assert "receipt.client_request_id !== record.client_request_id" in receipt
    assert "['QUEUED', 'RECONCILED']" in receipt
    assert "receipt.task_state !== null" in receipt
    assert "window.confirm(" in abandon
    assert "original request may still be queued" in abandon
    assert "new request that could duplicate work" in abandon
    assert "function startAnotherProductSubmission()" in script


def test_product_submission_details_stay_hidden_under_another_project_selection() -> None:
    with TestClient(app) as client:
        script = client.get("/ui/app.js").text

    hidden_context = script[
        script.index(
            "if (record && (!project || record.project_id !== project.project_id))"
        ) : script.index("if (record && record.status === 'PENDING')")
    ]
    assert "A saved request for another Project needs attention." in hidden_context
    assert "Request details are hidden in this Project view." in hidden_context
    assert "record.parsed_body.goal" not in hidden_context
    assert "receipt.task_id" not in hidden_context
    assert "productProjectLabel(record.project_id" not in hidden_context
    assert (
        "state.productProjects.some(item => item.project_id === record.project_id)"
        in hidden_context
    )
    assert "selector.value = record.project_id" in hidden_context
    assert "selector.dispatchEvent(new Event('change'))" in hidden_context
    assert "Retry protection remains active" in hidden_context


def test_late_product_submission_receipt_notice_respects_current_view() -> None:
    with TestClient(app) as client:
        script = client.get("/ui/app.js").text

    send = script[
        script.index("async function sendProductSubmissionRecord(") : script.index(
            "function discardPendingProductSubmission()"
        )
    ]
    assert "state.productProjectId === receipt.project_id" in send
    assert "activeRoute() === 'tasks'" in send
    assert "Task request receipt confirmed for the selected Project." in send
    assert "Details are hidden because the current view changed." in send
    assert "state.productProjects.find(item => item.project_id === receipt.project_id)" not in send
    assert "Request receipt confirmed for ' + label" not in send


def test_product_connection_notice_reports_the_confirmed_data_source() -> None:
    with TestClient(app) as client:
        script = client.get("/ui/app.js").text

    assert "setNotice('Connected to the Product Control Plane.', 'connected')" in script
    assert "Runtime start and stop controls are unavailable" in script


def test_product_cancellation_requires_matched_known_nonterminal_task_detail() -> None:
    with TestClient(app) as client:
        script = client.get("/ui/app.js").text

    panel = script[
        script.index("function renderProductCancellationPanel(detail)") : script.index(
            "function validateProductProjects(projects)"
        )
    ]
    request = script[
        script.index("async function requestProductCancellation(detail)") : script.index(
            "async function retryProductCancellation()"
        )
    ]
    detail_read = script[
        script.index("async function loadProductTaskDetail()") : script.index(
            "function renderOverview()"
        )
    ]
    assert "const detail = productDetailMatchesSelection() ? state.productDetail : null;" in script
    assert "if (!detail) return null;" in panel
    assert "['COMPLETED', 'FAILED', 'CANCELLED'].includes(task.state)" in panel
    assert "state.productDetailInFlight" in panel
    assert "!productDetailMatchesSelection()" in panel
    assert "RECOVERING'].includes(detail.task.state)" in request
    assert "This Task is already in a terminal state" in panel
    assert "result.task.state)" in detail_read
    assert "state.productCancellationError" in panel
    assert "role: 'alert'" in panel


def test_product_cancellation_retry_remains_available_when_detail_read_fails() -> None:
    with TestClient(app) as client:
        script = client.get("/ui/app.js").text

    detail_renderer = script[
        script.index("function renderProductTaskDetailBody(target)") : script.index(
            "function renderProductCancellationPanel(detail)"
        )
    ]
    panel = script[
        script.index("function renderProductCancellationPanel(detail)") : script.index(
            "function validateProductProjects(projects)"
        )
    ]
    pending = panel[
        panel.index("if (record && record.status === 'PENDING')") : panel.index(
            "if (record && record.status === 'CONFIRMED')"
        )
    ]
    assert detail_renderer.index("renderProductCancellationPanel(detail)") < detail_renderer.index(
        "if (!detail) {"
    )
    assert detail_renderer.index(
        "if (cancellationPanel) target.append(cancellationPanel);"
    ) < detail_renderer.index("Task details unavailable")
    assert "if (!detail) return null;" not in pending
    assert "Retry exact request" in pending
    assert "Refresh Task details" in pending
    assert panel.index("if (!detail) return null;") < panel.index("Request cancellation")


def test_product_resume_exact_retry_remains_available_when_task_detail_fails() -> None:
    with TestClient(app) as client:
        script = client.get("/ui/app.js").text

    detail_renderer = script[
        script.index("function renderProductTaskDetailBody(target)") : script.index(
            "function renderProductCancellationPanel(detail)"
        )
    ]
    panel = script[
        script.index("function renderProductResumePanel(detail)") : script.index(
            "function validateProductProjects(projects)"
        )
    ]
    pending = panel[
        panel.index("if (record && record.status === 'PENDING')") : panel.index(
            "if (record && record.status === 'CONFIRMED'"
        )
    ]
    assert detail_renderer.index("renderProductResumePanel(detail)") < detail_renderer.index(
        "if (!detail) {"
    )
    assert detail_renderer.index(
        "if (resumePanel) target.append(resumePanel);"
    ) < detail_renderer.index("Task details unavailable")
    assert "Retry exact request" in pending
    assert "Refresh Task details" in pending
    assert "if (!detail) return null;" not in pending
    assert panel.index("if (!detail) return null;") < panel.index("Request resume")


def test_product_resume_requires_fresh_eligible_detail_and_exact_saved_request() -> None:
    with TestClient(app) as client:
        script = client.get("/ui/app.js").text

    panel = script[
        script.index("function renderProductResumePanel(detail)") : script.index(
            "function validateProductProjects(projects)"
        )
    ]
    request = script[
        script.index("async function requestProductResume(detail)") : script.index(
            "async function retryProductResume()"
        )
    ]
    send = script[
        script.index("async function sendProductResumeRecord(record)") : script.index(
            "function discardPendingProductResume()"
        )
    ]
    save = script[
        script.index("function saveProductResumeRecord(record)") : script.index(
            "function clearProductResumeRecord()"
        )
    ]
    assert "['PENDING', 'RUNNING', 'WAITING_FOR_QUOTA', 'RECOVERING']" in panel
    assert "task.state === 'WAITING_FOR_APPROVAL'" in panel
    assert "['COMPLETED', 'FAILED', 'CANCELLED'].includes(task.state)" in panel
    assert "state.productDetailInFlight" in panel
    assert "state.productDetailError" in panel
    assert "!productDetailMatchesSelection()" in panel
    assert "state.productDetail !== detail" in request
    assert "['PENDING', 'RUNNING', 'WAITING_FOR_QUOTA', 'RECOVERING']" in request
    assert "harness-ui-product-resume-v1" in script
    assert "createProductRequestId()" in request
    assert request.index("saveProductResumeRecord(record)") < request.index(
        "sendProductResumeRecord(state.productResumeRecord)"
    )
    assert "'/tasks/' + encodeURIComponent(record.task_id) + '/resume'" in send
    assert "rawBody: record.body_json" in send
    assert save.index("validateStoredProductResume(record)") < save.index(
        "sessionStorage.setItem(productResumeStorageKey"
    )
    assert "sessionStorage.getItem(productResumeStorageKey) !== serialized" in save
    assert "state.productCancellationRecord" not in save
    assert "state.productSubmissionRecord" not in save


def test_product_resume_receipts_are_validated_and_never_project_task_state() -> None:
    with TestClient(app) as client:
        script = client.get("/ui/app.js").text

    receipt = script[
        script.index("function validateProductResumeReceipt(") : script.index(
            "function validateStoredProductResume("
        )
    ]
    send = script[
        script.index("async function sendProductResumeRecord(record)") : script.index(
            "function discardPendingProductResume()"
        )
    ]
    retry = script[
        script.index("async function retryProductResume()") : script.index(
            "async function sendProductResumeRecord(record)"
        )
    ]
    unresolved_start = (
        "if (record && record.status === 'CONFIRMED' && "
        "record.receipt.delivery_state === 'UNRESOLVED')"
    )
    queued_start = (
        "if (record && record.status === 'CONFIRMED' && record.receipt.delivery_state === 'QUEUED')"
    )
    unresolved = script[script.index(unresolved_start) : script.index(queued_start)]
    assert "receipt.project_id !== record.project_id" in receipt
    assert "receipt.task_id !== record.task_id" in receipt
    assert "receipt.client_request_id !== record.client_request_id" in receipt
    assert "receipt.sequence < 1" in receipt
    assert "['QUEUED', 'DELIVERED', 'UNRESOLVED']" in receipt
    assert "Date.parse(receipt.recorded_at)" in receipt
    assert "record.status === 'PENDING'" in retry
    assert "record.receipt.delivery_state === 'QUEUED'" in retry
    assert "record.receipt.delivery_state === 'UNRESOLVED'" not in retry
    assert "record.receipt.delivery_state === 'DELIVERED'" not in retry
    assert "Do not retry it or create another resume request" in unresolved
    assert "Request resume" not in unresolved
    assert "await loadProductTaskDetail()" in send
    assert "state.productDetail.task.state =" not in send
    assert (
        "state.productDetail.task.state ="
        not in script[
            script.index("async function sendProductResumeRecord(record)") : script.index(
                "function productTaskRow(task, stale)"
            )
        ]
    )


def test_product_resume_terminal_receipt_survives_confirmation_storage_failure_in_memory() -> None:
    with TestClient(app) as client:
        script = client.get("/ui/app.js").text

    send = script[
        script.index("async function sendProductResumeRecord(record)") : script.index(
            "function discardPendingProductResume()"
        )
    ]
    unresolved_start = (
        "if (record && record.status === 'CONFIRMED' && "
        "record.receipt.delivery_state === 'UNRESOLVED')"
    )
    queued_start = (
        "if (record && record.status === 'CONFIRMED' && record.receipt.delivery_state === 'QUEUED')"
    )
    delivered_start = (
        "if (record && record.status === 'CONFIRMED' && "
        "record.receipt.delivery_state === 'DELIVERED')"
    )
    unresolved = script[script.index(unresolved_start) : script.index(queued_start)]
    delivered = script[
        script.index(delivered_start) : script.index("return card('Resume request delivered'")
    ]
    failed_save = send[
        send.index("if (!saveProductResumeRecord(confirmed))") : send.index(
            "} else {", send.index("if (!saveProductResumeRecord(confirmed))")
        )
    ]
    assert "state.productResumeRecord = confirmed" in failed_save
    assert "state.productResumeStorageError" in unresolved
    assert "state.productResumeStorageError" in delivered
    assert "Do not retry it or create another resume request" in unresolved
    assert "retryProductResume" not in unresolved
    assert "retryProductResume" not in delivered
    assert "await loadProductTaskDetail()" in send
    assert "state.productDetail.task.state =" not in send


def test_product_resume_reload_recovery_replays_only_the_saved_request_identity() -> None:
    with TestClient(app) as client:
        script = client.get("/ui/app.js").text

    request = script[
        script.index("async function requestProductResume(detail)") : script.index(
            "async function retryProductResume()"
        )
    ]
    retry = script[
        script.index("async function retryProductResume()") : script.index(
            "async function sendProductResumeRecord(record)"
        )
    ]
    send = script[
        script.index("async function sendProductResumeRecord(record)") : script.index(
            "function discardPendingProductResume()"
        )
    ]
    restore = script[
        script.index("function restoreProductResumeRecord()") : script.index(
            "function saveProductResumeRecord(record)"
        )
    ]
    assert "if (state.productResumeInFlight || state.productResumeRecord" in request
    assert "createProductRequestId()" in request
    assert "const record = state.productResumeRecord" in retry
    assert "sendProductResumeRecord(record)" in retry
    assert "createProductRequestId()" not in retry
    assert "rawBody: record.body_json" in send
    assert "sessionStorage.getItem(productResumeStorageKey)" in restore
    assert "validateStoredProductResume(JSON.parse(serialized))" in restore


def test_product_resume_context_and_other_request_records_remain_separate() -> None:
    with TestClient(app) as client:
        script = client.get("/ui/app.js").text

    context = script[
        script.index("function renderProductResumePanel(detail)") : script.index(
            "function validateProductProjects(projects)"
        )
    ]
    send = script[
        script.index("async function sendProductResumeRecord(record)") : script.index(
            "function discardPendingProductResume()"
        )
    ]
    assert (
        "A resume request for another Task needs attention. Its details are hidden here." in context
    )
    assert "Return to original Task" in context
    other_context = context[
        context.index("if (record && !productResumeMatchesSelection(record))") : context.index(
            "if (record && record.status === 'PENDING')"
        )
    ]
    assert "record.goal" not in other_context
    assert "text: record.task_id" not in other_context
    assert "text: record.project_id" not in other_context
    assert "Details are hidden because the current view changed." in send
    assert "state.productCancellationRecord" not in send
    assert "state.productSubmissionRecord" not in send
    assert "harness-ui-product-submission-v1" in script
    assert "harness-ui-product-cancellation-v1" in script
    assert "harness-ui-product-resume-v1" in script
    assert "function renderTasks()" in script


def test_product_cancellation_saves_exact_request_before_post_and_retries_it() -> None:
    with TestClient(app) as client:
        script = client.get("/ui/app.js").text

    request = script[
        script.index("async function requestProductCancellation(detail)") : script.index(
            "async function retryProductCancellation()"
        )
    ]
    send = script[
        script.index("async function sendProductCancellationRecord(record)") : script.index(
            "function discardPendingProductCancellation()"
        )
    ]
    save = script[
        script.index("function saveProductCancellationRecord(record)") : script.index(
            "function clearProductCancellationRecord()"
        )
    ]
    assert "harness-ui-product-cancellation-v1" in script
    assert "window.confirm(" not in request
    assert "createProductRequestId()" in request
    assert request.index("saveProductCancellationRecord(record)") < request.index(
        "sendProductCancellationRecord(state.productCancellationRecord)"
    )
    assert "The request was not sent." in request
    assert "'/tasks/' + encodeURIComponent(record.task_id) + '/cancel'" in send
    assert "rawBody: record.body_json" in send
    assert save.index("validateStoredProductCancellation(record)") < save.index(
        "sessionStorage.setItem(productCancellationStorageKey"
    )
    assert "sessionStorage.getItem(productCancellationStorageKey) !== serialized" in save


def test_product_cancellation_receipt_is_scoped_request_intent_not_task_outcome() -> None:
    with TestClient(app) as client:
        script = client.get("/ui/app.js").text

    validator = script[
        script.index("function validateProductCancellationReceipt(") : script.index(
            "function validateStoredProductCancellation(value)"
        )
    ]
    panel = script[
        script.index("function renderProductCancellationPanel(detail)") : script.index(
            "function validateProductProjects(projects)"
        )
    ]
    send = script[
        script.index("async function sendProductCancellationRecord(record)") : script.index(
            "function discardPendingProductCancellation()"
        )
    ]
    assert "receipt.project_id !== record.project_id" in validator
    assert "receipt.task_id !== record.task_id" in validator
    assert "receipt.client_request_id !== record.client_request_id" in validator
    assert "receipt.sequence < 1" in validator
    assert "receipt.request_status !== 'REQUESTED'" in validator
    assert "does not confirm that the Task was canceled" in panel
    assert "request remains queued until a later START" in panel
    assert "Task state comes from the current detail read." in panel
    assert "Refresh Task details" in panel
    assert "A cancellation receipt arrived, but tab storage could not confirm it." in send
    assert "The exact request and ID remain available here" in send


def test_product_cancellation_hides_unrelated_task_and_preserves_fixture_route() -> None:
    with TestClient(app) as client:
        script = client.get("/ui/app.js").text

    panel = script[
        script.index("function renderProductCancellationPanel(detail)") : script.index(
            "function validateProductProjects(projects)"
        )
    ]
    hidden = panel[
        panel.index("if (record && !productCancellationMatchesSelection(record))") : panel.index(
            "if (record && record.status === 'PENDING')"
        )
    ]
    send = script[
        script.index("async function sendProductCancellationRecord(record)") : script.index(
            "function discardPendingProductCancellation()"
        )
    ]
    fixture_cancel = script[
        script.index("async function cancelTask(project, submissionId)") : script.index(
            "async function loadProjects(showErrors)"
        )
    ]
    assert "Its details are hidden here." in hidden
    assert "text: record.task_id" not in hidden
    assert "record.client_request_id" not in hidden
    assert "Return to original Task" in hidden
    assert "Details are hidden because the current view changed." in send
    assert "'/tasks/' + encodeURIComponent(record.task_id) + '/cancel'" not in fixture_cancel
    assert "'/projects/' + encodeURIComponent(project.project_id)" in fixture_cancel


def test_product_cancellation_unknown_outcome_keeps_exact_retry_and_warned_discard() -> None:
    with TestClient(app) as client:
        script = client.get("/ui/app.js").text

    send = script[
        script.index("async function sendProductCancellationRecord(record)") : script.index(
            "function discardPendingProductCancellation()"
        )
    ]
    discard = script[
        script.index("function discardPendingProductCancellation()") : script.index(
            "function discardInvalidProductCancellation()"
        )
    ]
    assert "The outcome may be unknown." in send
    assert "The exact request and ID remain saved for retry." in send
    assert "Retry sends the exact saved request and ID." in script
    assert "window.confirm(" in discard
    assert "does not withdraw the original request" in discard
    assert "state.productCancellationInFlight = true;" in send


def test_codex_profile_quota_origin_labels_keep_runner_observations_distinct() -> None:
    with TestClient(app) as client:
        script = client.get("/ui/app.js").text

    assert "CHECK_LOGIN: 'Check login read-only snapshot'" in script
    assert "RUNNER_OBSERVATION: 'Runner observation" in script
    assert "profileQuotaOriginLabels[quota.origin] || 'Stored observation'" in script


def test_product_attempt_reconciliation_control_requires_reason_and_confirmation() -> None:
    with TestClient(app) as client:
        script = client.get("/ui/app.js").text
    assert "detail.task.state === 'RECOVERING' && attempt.outcome === 'UNKNOWN'" in script
    assert "if (attempt.attempt_id)" in script
    assert "if (!reason.control.value.trim())" in script
    assert "window.confirm('Record this UNKNOWN Attempt as FAILED?" in script
    assert "'/attempts/' + encodeURIComponent(attempt.attempt_id) + '/reconcile'" in script
    assert "result.effects !== 'UNKNOWN'" in script
    assert "Refresh Task details before another decision." in script
