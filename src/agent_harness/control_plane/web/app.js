(function () {
  'use strict';

  const root = document.documentElement;
  const app = document.getElementById('app');
  const sidebar = document.getElementById('sidebar');
  const menuButton = document.getElementById('menuButton');
  const sidebarCloseButton = document.getElementById('sidebarCloseButton');
  const productWorkspaceNav = document.getElementById('productWorkspaceNav');
  const selector = document.getElementById('projectSelector');
  const pages = ['overview', 'configuration', 'tasks', 'task-detail', 'runtime', 'profiles', 'history'];
  const requestTimeout = 10000;
  let focusPageHeadingAfterRouteChange = false;
  const productRequested = new URLSearchParams(location.search).get('mode') === 'product';
  const productSubmissionStorageKey = 'harness-ui-product-submission-v1';
  const productCancellationStorageKey = 'harness-ui-product-cancellation-v1';
  const productResumeStorageKey = 'harness-ui-product-resume-v1';
  const productReviewDecisionStorageKey = 'harness-ui-product-review-decision-v1';
  const productRuntimeCommandStorageKey = 'harness-ui-product-runtime-command-v1';
  const productArtifactDownloadLimit = 16_777_216;
  const state = {
    theme: root.dataset.theme,
    mode: productRequested ? 'product-loading' : 'detecting',
    configured: false,
    scenarios: ['SUCCESS'],
    runtime: null,
    runtimeError: null,
    projects: [],
    projectId: localStorageValue('harness-ui-project'),
    productProjects: [],
    productProjectId: localStorageValue('harness-ui-product-project'),
    productProjectContext: null,
    productProjectContextRequest: 0,
    productTaskScopeError: null,
    productProjectsError: null,
    productTasks: null,
    productTasksError: null,
    productTasksStale: false,
    productTasksLoading: false,
    productBoardSearch: '',
    productAuthoringOpen: false,
    productTaskPageStarts: [null],
    productTaskPageIndex: 0,
    productTaskNextCursor: null,
    productPageFocusKey: null,
    productListRequest: 0,
    productDetailRequest: 0,
    productListInFlight: false,
    productDetailInFlight: false,
    productDetail: null,
    productDetailError: null,
    productReviewReportRequest: 0,
    productReviewReportInFlight: null,
    productReviewReportContext: null,
    productReviewReportResult: null,
    productReviewReportError: null,
    drupalRolloutOpen: false,
    drupalRolloutTarget: '',
    drupalRolloutRequest: 0,
    drupalRolloutInFlight: false,
    drupalRolloutResult: null,
    drupalRolloutError: null,
    productReviewDecisionRecord: null,
    productReviewDecisionRecordError: null,
    productReviewDecisionStorageError: null,
    productReviewDecisionError: null,
    productReviewDecisionInFlight: null,
    productReviewDecisionRequest: 0,
    productSubmissionRecord: null,
    productSubmissionRecordError: null,
    productSubmissionStorageError: null,
    productSubmissionDrafts: new Map(),
    productSubmissionInFlight: false,
    productSubmissionRequest: 0,
    productSubmissionError: null,
    productCancellationRecord: null,
    productCancellationRecordError: null,
    productCancellationStorageError: null,
    productCancellationInFlight: false,
    productCancellationRequest: 0,
    productCancellationError: null,
    productResumeRecord: null,
    productResumeRecordError: null,
    productResumeStorageError: null,
    productResumeInFlight: false,
    productResumeRequest: 0,
    productResumeError: null,
    currentProject: null,
    drafts: new Map(),
    taskRows: [],
    selectedSubmission: null,
    detail: null,
    requestIds: new Map(),
    busy: false,
    polling: false,
    pollInFlight: false,
    timer: null,
    runtimeRequest: 0,
    productRuntimeRequest: 0,
    productRuntimeStatus: null,
    productRuntimeError: null,
    productRuntimeLoading: false,
    productRuntimePageActive: false,
    productRuntimeExecutionBasis: localStorageValue('harness-ui-product-runtime-basis') || 'FIXED_FAKE_V1',
    productRuntimeCommandRecord: null,
    productRuntimeCommandRecordError: null,
    productRuntimeCommandStorageError: null,
    productRuntimeCommandError: null,
    productRuntimeCommandInFlight: false,
    profilesRequest: 0,
    profilesRoute: false,
    profilesData: null,
    profilesError: null,
    profilesLoading: false,
    profileBusy: null,
    profileNotice: null,
    profileCreateOpen: false,
    profileCreateDraft: { profileId: '', displayName: '' },
    profileCreateError: null,
    detailRequest: 0,
    taskReadQueued: false,
    taskRowsStale: false,
    detailError: null,
    commandNotice: null,
    cancellationUnavailable: false,
  };

  function localStorageValue(key) {
    try { return localStorage.getItem(key) || ''; } catch (error) { return ''; }
  }

  function el(tag, attributes, children) {
    const node = document.createElement(tag);
    Object.entries(attributes || {}).forEach(([key, value]) => {
      if (key === 'className') node.className = value;
      else if (key === 'text') node.textContent = value;
      else if (key === 'checked' || key === 'disabled' || key === 'selected') node[key] = Boolean(value);
      else if (key.startsWith('on') && typeof value === 'function') node.addEventListener(key.slice(2).toLowerCase(), value);
      else if (value !== null && value !== undefined) node.setAttribute(key, String(value));
    });
    (children || []).forEach(child => node.append(child instanceof Node ? child : document.createTextNode(String(child))));
    return node;
  }

  function card(title, eyebrow, body, extraClass) {
    const section = el('section', { className: 'card ' + (extraClass || '') });
    section.append(el('div', { className: 'eyebrow', text: eyebrow }), el('h2', { text: title }));
    section.append(body);
    return section;
  }

  function field(label, name, value, multiline, helpText, options) {
    const wrapper = el('div', { className: 'field' });
    const control = el(multiline ? 'textarea' : 'input', { id: name, name, maxlength: options && options.maxlength || 4000 });
    if (multiline) control.rows = 5;
    else control.type = 'text';
    control.value = value || '';
    wrapper.append(el('label', { for: name, text: label }), control);
    if (helpText) wrapper.append(el('span', { className: 'help', text: helpText }));
    return { wrapper, control };
  }

  function button(label, action, style, disabled) {
    return el('button', { type: 'button', className: 'button ' + (style || ''), disabled, text: label, onclick: action });
  }

  // Stable key for an element, so keyboard focus can return to the same logical target after a re-render.
  function keyed(node, key) {
    node.setAttribute('data-focus-key', key);
    return node;
  }

  // Re-renders a region without moving keyboard focus. If focus was inside the region it returns to the
  // element with the same key, else to the region's first enabled control, else to the page heading.
  // Focus is not moved when it was outside the region.
  function renderKeepingFocus(region, render) {
    const focused = document.activeElement;
    const inside = Boolean(focused) && region.contains(focused);
    const key = inside ? focused.getAttribute('data-focus-key') : null;
    const selection = inside && typeof focused.selectionStart === 'number' ?
      [focused.selectionStart, focused.selectionEnd, focused.selectionDirection] : null;
    render();
    if (!inside) return;
    const enabled = Array.from(region.querySelectorAll('button, a[href], input, select, textarea')).filter(node => !node.disabled);
    const keyedTarget = key === null ? null : Array.from(region.querySelectorAll('[data-focus-key]'))
      .find(node => node.getAttribute('data-focus-key') === key && !node.disabled);
    let target = keyedTarget || enabled[0];
    if (!target) {
      target = app.querySelector('h1');
      if (target) target.tabIndex = -1;
    }
    if (target) {
      target.focus({ preventScroll: true });
      if (selection && target === keyedTarget && typeof target.setSelectionRange === 'function') {
        target.setSelectionRange(...selection);
      }
    }
  }

  function panelMessage(target, text, kind) {
    target.replaceChildren(el('p', { className: 'inline-message ' + (kind || ''), role: 'status', text }));
  }

  // The control head keeps the last recorded state even after the owner process died, so the
  // head state alone never proves a running owner: the API's owner_condition decides.
  function ownerView(runtime) {
    const head = runtime.state;
    const active = ['STARTING', 'RUNNING', 'STOPPING'].includes(head);
    const condition = runtime.owner_condition;
    if (!active) return { badge: head, basis: null, message: null, startBlocked: false, stopBlocked: true, startReason: '', stopReason: 'The Runtime is not confirmed active.' };
    if (condition === 'PRESENT') {
      const stoppable = ['RUNNING', 'STARTING'].includes(head);
      return { badge: head, basis: 'Owner process observed.', message: null, startBlocked: true, stopBlocked: !stoppable, startReason: 'The Runtime is already active or starting.', stopReason: 'The Runtime is stopping.' };
    }
    if (condition === 'LOST' && runtime.recovery_available === true) {
      return { badge: 'OWNER_LOST', basis: 'Control state ' + head + '; the owner process is absent and its lock is available.', message: 'Owner process lost; START recovers to a new generation.', startBlocked: false, stopBlocked: true, startReason: '', stopReason: 'The owner process is lost; there is nothing to stop. START recovers.' };
    }
    return { badge: head + '_UNCONFIRMED', basis: 'The owner process could not be confirmed.', message: 'The owner process is not confirmed. Start and Stop stay disabled until it is observed.', startBlocked: true, stopBlocked: true, startReason: 'The owner process is not confirmed, so recovery is not offered.', stopReason: 'The owner process is not confirmed.' };
  }

  // Why a Task did not succeed, from the API's verified receipt and action facts only.
  // Without them nothing is guessed: the card says the cause is not available.
  function causeCard(detail) {
    const failure = detail.failure;
    const actions = detail.actions;
    if (!failure || !actions) return null;
    const items = actions.read === 'OK' && Array.isArray(actions.items) ? actions.items : [];
    const terminalFailure = ['FAILED', 'CANCELLED'].includes(detail.status.status);
    const verified = failure.read === 'OK' && failure.verified === true;
    const unsuccessful = items.filter(item => item.state !== 'SUCCEEDED');
    if (!terminalFailure && !(verified && (failure.error_kind || unsuccessful.length))) return null;
    const body = el('div', { className: 'fact-list' });
    if (!verified) {
      body.append(el('p', { className: 'inline-message warning', role: 'status', text: 'The failure cause is not available: it is shown only for a closed Task with a verified closure.' }));
      return card('Failure cause', 'Not verified', body);
    }
    [['Receipt outcome', failure.outcome], ['Error kind', failure.error_kind || 'none'], ['Error message', failure.error_message || 'none'], ['Effects', failure.effects], ['Provider started', failure.started ? 'yes' : 'no']].forEach(([label, value]) => body.append(el('div', { className: 'fact-row' }, [el('strong', { text: label }), el('span', { text: String(value) })])));
    if (actions.read === 'OK') {
      const describe = (list) => list.map(item => item.operation + ' (' + item.state + ')').join(', ');
      const failed = items.filter(item => item.state === 'FAILED');
      const notDispatched = items.filter(item => item.state === 'PLANNED');
      const other = items.filter(item => !['FAILED', 'PLANNED'].includes(item.state));
      const parts = [];
      if (failed.length) parts.push('Failed action: ' + describe(failed));
      if (notDispatched.length) parts.push('Not dispatched: ' + describe(notDispatched));
      if (other.length) parts.push('Other actions: ' + describe(other));
      body.append(el('p', { className: 'help', text: parts.length ? parts.join('; ') + '.' : 'No Action records were retained.' }));
      items.forEach(item => body.append(el('div', { className: 'fact-row' }, [el('strong', { text: item.operation }), el('span', { text: item.state + ' / target ' + item.target })])));
    } else {
      body.append(el('p', { className: 'help', text: 'The Action states are not available.' }));
    }
    return card('Failure cause', 'Verified receipt and Actions', body);
  }

  function criterionView(item) {
    const match = item.expected_sha256 === item.actual_sha256;
    const block = el('div', { className: 'criterion' });
    block.append(el('div', { className: 'criterion-line' }, [
      el('strong', { text: 'Criterion ' + item.criterion_index }),
      statusBadge(item.passed ? 'PASS' : 'FAIL'),
      el('span', { text: 'Expected ' + item.expected_byte_count + ' bytes, actual ' + item.actual_byte_count + ' bytes' }),
      el('span', { text: 'SHA-256 match: ' + (match ? 'yes' : 'no') }),
    ]));
    block.append(el('div', { className: 'criterion-hash' }, [el('span', { text: 'expected ' }), el('code', { text: String(item.expected_sha256) })]));
    block.append(el('div', { className: 'criterion-hash' }, [el('span', { text: 'actual ' }), el('code', { text: String(item.actual_sha256) })]));
    return block;
  }

  function statusBadge(value, basis) {
    const status = value || 'UNKNOWN';
    const tone = ['COMPLETED', 'RUNNING', 'SUCCEEDED', 'PASS', 'CANCELLED'].includes(status) ? 'connected' :
      ['FAILED', 'CONFLICT', 'FAIL', 'UNRESOLVED', 'OWNER_LOST'].includes(status) ? 'unavailable' :
      ['QUEUED', 'PENDING', 'STARTING', 'STOPPING', 'REQUESTED', 'NOT_DISPATCHED'].includes(status) ? 'unknown' : 'local';
    const badge = el('span', { className: 'status ' + tone, text: status.replaceAll('_', ' ') });
    if (basis) badge.setAttribute('title', basis);
    return badge;
  }

  function productStatusBadge(value) {
    const labels = {
      PENDING: 'Queued',
      RUNNING: 'In progress',
      WAITING_FOR_QUOTA: 'Waiting for quota',
      WAITING_FOR_APPROVAL: 'Waiting for approval',
      RECOVERING: 'Recovering',
      COMPLETED: 'Completed',
      FAILED: 'Failed',
      CANCELLED: 'Canceled',
      RESULT: 'Result',
      VALIDATION: 'Validation',
    };
    const raw = String(value || 'UNKNOWN');
    const readable = labels[raw] || raw.toLowerCase().replaceAll('_', ' ').replace(/\b\w/g, letter => letter.toUpperCase());
    const badge = statusBadge(raw);
    badge.textContent = readable;
    return badge;
  }

  function productArtifactLabel(value) {
    return value === 'VALIDATION' ? 'Validation artifact' : 'Result artifact';
  }

  function validateProductArtifactSummaries(value) {
    if (!Array.isArray(value)) {
      return {
        items: [],
        error: 'Artifact metadata is unavailable because the response is invalid.',
      };
    }
    if (value.length > 128) {
      return {
        items: [{ metadata_error: 'Artifact metadata exceeds the supported limit.' }],
        error: 'Artifact metadata exceeds the supported limit.',
      };
    }
    const items = value.map(candidate => {
      const artifact = candidate && typeof candidate === 'object' && !Array.isArray(candidate) ? candidate : {};
      const artifactId = validOpaqueProductId(artifact.artifact_id) ? artifact.artifact_id : null;
      const runId = validOpaqueProductId(artifact.run_id) ? artifact.run_id : null;
      const sha256 = typeof artifact.sha256 === 'string' && /^[0-9a-f]{64}$/.test(artifact.sha256) ? artifact.sha256 : null;
      const byteCountValid = Number.isSafeInteger(artifact.byte_count) && artifact.byte_count >= 0;
      const byteCount = byteCountValid ? artifact.byte_count : null;
      const mediaTypeValid = artifact.media_type === null || artifact.media_type === undefined ||
        (typeof artifact.media_type === 'string' && /^[A-Za-z0-9!#$%&'+.^_`|~-]{1,64}\/[A-Za-z0-9!#$%&'+.^_`|~-]{1,64}$/.test(artifact.media_type));
      const mediaType = mediaTypeValid ? (artifact.media_type || null) : null;
      const category = ['RESULT', 'VALIDATION'].includes(artifact.category) ? artifact.category : null;
      const createdAtValid = typeof artifact.created_at === 'string' && artifact.created_at.length <= 64 &&
        /^\d{4}-\d{2}-\d{2}T.+(?:Z|[+-]\d{2}:\d{2})$/.test(artifact.created_at) &&
        Number.isFinite(Date.parse(artifact.created_at));
      const createdAt = createdAtValid ? artifact.created_at : null;
      const metadataValid = Boolean(artifactId && runId && sha256 && byteCountValid && mediaTypeValid && category && createdAtValid);
      return {
        artifact_id: artifactId,
        run_id: runId,
        sha256,
        byte_count: byteCount,
        media_type: mediaType,
        category,
        created_at: createdAt,
        metadata_valid: metadataValid,
        ambiguous: false,
        download_allowed: metadataValid && byteCount <= productArtifactDownloadLimit,
        metadata_error: metadataValid ? '' : 'Some artifact metadata is invalid; download is unavailable.',
        download_error: byteCountValid && byteCount > productArtifactDownloadLimit ?
          'This artifact exceeds the 16 MiB download limit.' : '',
      };
    });
    const runsByArtifact = new Map();
    items.forEach(item => {
      if (!item.artifact_id || !item.run_id) return;
      if (!runsByArtifact.has(item.artifact_id)) runsByArtifact.set(item.artifact_id, new Set());
      runsByArtifact.get(item.artifact_id).add(item.run_id);
    });
    items.forEach(item => {
      const runs = item.artifact_id ? runsByArtifact.get(item.artifact_id) : null;
      item.ambiguous = Boolean(runs && runs.size > 1);
      if (item.ambiguous) {
        item.download_allowed = false;
        item.download_error = 'This artifact ID appears in multiple Runs; the server cannot select one copy.';
      }
    });
    return { items, error: '' };
  }

  function setNotice(text, kind) {
    document.getElementById('globalNoticeText').textContent = text;
    document.getElementById('globalNotice').className = 'notice' + (kind ? ' ' + kind : '');
  }

  // The Runtime facts a command result depends on. A later read that differs makes the result stale.
  function runtimeCondition(runtime) {
    if (!runtime) return 'UNKNOWN';
    return JSON.stringify([runtime.state, runtime.owner_condition, runtime.generation, runtime.process, runtime.lock,
      runtime.recovery_only, runtime.recovery_available, (runtime.start_command || {}).outcome || null,
      (runtime.stop_command || {}).outcome || null]);
  }

  // A command result is shown with the Runtime condition it was read under.
  function setCommandNotice(text, kind) {
    setNotice(text, kind);
    state.commandNotice = { text, key: runtimeCondition(state.runtime) };
  }

  // Replaces a command notice that a later Runtime read made stale (a different condition, or a failed read).
  // A notice that was already replaced by another message is left alone.
  function reviewCommandNotice(failure) {
    const notice = state.commandNotice;
    if (!notice) return;
    if (failure === null && runtimeCondition(state.runtime) === notice.key) return;
    state.commandNotice = null;
    const shown = document.getElementById('globalNoticeText');
    if (!shown || shown.textContent !== notice.text) return;
    if (failure !== null) setNotice('The Runtime status could not be read: ' + failure + ' Start and Stop stay disabled until it is read again.', 'error');
    else setNotice('The Runtime now shows ' + ownerView(state.runtime).badge.replaceAll('_', ' ') + '. The earlier command result no longer applies.', 'subtle');
  }

  async function api(path, options) {
    const controller = new AbortController();
    const timeout = window.setTimeout(() => controller.abort(), requestTimeout);
    const method = (options && options.method) || 'GET';
    const headers = { Accept: 'application/json' };
    if (method !== 'GET') {
      headers['Content-Type'] = 'application/json';
      headers['X-Agent-Harness'] = '1';
    }
    try {
      const response = await fetch('/api/v1' + path, {
        method,
        headers,
        cache: 'no-store',
        signal: controller.signal,
        body: options && options.rawBody !== undefined ? options.rawBody :
          (options && options.body ? JSON.stringify(options.body) : undefined),
      });
      let body = {};
      try { body = await response.json(); } catch (error) {}
      if (!response.ok) {
        const detail = body && body.error ? body.error : {};
        const failure = new Error(detail.message || 'The local API returned HTTP ' + response.status + '.');
        failure.status = response.status;
        failure.code = detail.code || 'http_error';
        failure.extra = detail;
        throw failure;
      }
      return body;
    } catch (error) {
      if (controller.signal.aborted) throw new Error('The request timed out. Its outcome may be unknown.');
      throw error;
    } finally {
      window.clearTimeout(timeout);
    }
  }

  function describeError(error) {
    if (error.code === 'stale_revision') return 'This project changed on the server. Your draft is preserved. Reload the saved revision before deciding how to continue.';
    if (error.code === 'scenario_unavailable') return 'That scenario is not enabled by this API build.';
    if (error.code === 'cancellation_unavailable') return 'Cancellation is unavailable in this API build.';
    if (error.status === 503) return error.message + ' No empty or stopped state was inferred.';
    if (error.status === 409) return error.message + ' Current data was not overwritten.';
    return error.message || 'The request failed. The current server state is unknown.';
  }

  function setTheme(value) {
    state.theme = value;
    root.dataset.theme = value;
    try { localStorage.setItem('harness-ui-theme', value); } catch (error) {}
    const control = document.getElementById('themeButton');
    control.textContent = value === 'light' ? 'Dark theme' : 'Light theme';
    control.setAttribute('aria-label', 'Switch to ' + (value === 'light' ? 'dark' : 'light') + ' theme');
  }

  function closeMenu(returnFocus) {
    sidebar.classList.remove('open');
    menuButton.setAttribute('aria-expanded', 'false');
    menuButton.setAttribute('aria-label', 'Menu (open navigation)');
    if (returnFocus) menuButton.focus();
  }

  function activeRoute() {
    const route = (location.hash || '#overview').slice(1);
    const name = route.split(/[/?]/)[0];
    return pages.includes(name) ? name : 'overview';
  }

  function productRouteScope() {
    const queryIndex = location.hash.indexOf('?');
    if (queryIndex < 0) return null;
    const projects = new URLSearchParams(location.hash.slice(queryIndex + 1)).getAll('project');
    if (!projects.length) return null;
    if (projects.length !== 1 || !validOpaqueProductId(projects[0])) {
      return { error: 'This link has an invalid or ambiguous Project scope.' };
    }
    return { projectId: projects[0] };
  }

  function routeFromUrl(value) {
    try {
      const hash = new URL(value, location.href).hash || '#overview';
      const name = hash.slice(1).split(/[/?]/)[0];
      return pages.includes(name) ? name : 'overview';
    } catch (error) {
      return 'overview';
    }
  }

  function focusCurrentPageHeading() {
    const heading = app.querySelector('h1');
    if (!heading) return;
    heading.tabIndex = -1;
    heading.focus();
  }

  function invalidateProductRuntimePageRequest() {
    state.productRuntimeRequest += 1;
    state.productRuntimePageActive = false;
    state.productRuntimeStatus = null;
    state.productRuntimeError = null;
    state.productRuntimeLoading = false;
  }

  function navigate(route) {
    if (state.mode === 'product' && route === 'tasks' && state.productProjectId) {
      route += '?project=' + encodeURIComponent(state.productProjectId);
    }
    const shouldFocusPageHeading =
      app.contains(document.activeElement) || sidebar.contains(document.activeElement) ||
      productWorkspaceNav.contains(document.activeElement);
    if (shouldFocusPageHeading) focusPageHeadingAfterRouteChange = true;
    closeMenu(false);
    invalidateProductReviewReport();
    if (state.productRuntimePageActive && route.split(/[/?]/)[0] !== 'runtime') {
      invalidateProductRuntimePageRequest();
    }
    if (location.hash !== '#' + route) location.hash = route;
    else {
      renderRoute();
      if (shouldFocusPageHeading) {
        focusPageHeadingAfterRouteChange = false;
        focusCurrentPageHeading();
      }
    }
  }

  function renderRoute() {
    const route = activeRoute();
    if (state.mode === 'product' && route !== 'tasks') {
      invalidateProductProjectContextPreview();
    }
    root.dataset.mode = state.mode;
    productWorkspaceNav.hidden = state.mode !== 'product';
    const onProductRuntimePage = state.mode === 'product' && route === 'runtime';
    if (state.productRuntimePageActive && !onProductRuntimePage) {
      invalidateProductRuntimePageRequest();
    }
    const enteredProductRuntimePage = onProductRuntimePage && !state.productRuntimePageActive;
    state.productRuntimePageActive = onProductRuntimePage;
    const runtimeNavigation = document.getElementById('productRuntimeNav');
    runtimeNavigation.hidden = state.mode !== 'product';
    document.getElementById('profilesNav').hidden = state.mode !== 'product';
    if (route === 'task-detail') {
      try {
        const taskPath = location.hash.split('?')[0].split('/');
        const taskId = decodeURIComponent(taskPath[1] || '');
        state.selectedSubmission = state.mode !== 'product' ||
          (taskPath.length === 2 && validOpaqueProductId(taskId)) ? taskId : '';
      } catch (error) { state.selectedSubmission = ''; }
    }
    if (state.mode === 'product' && ['tasks', 'task-detail'].includes(route)) {
      applyProductRouteScope(route);
    }
    document.querySelectorAll('[data-route]').forEach(link => {
      if (link.dataset.route === (route === 'task-detail' ? 'tasks' : route)) link.setAttribute('aria-current', 'page');
      else link.removeAttribute('aria-current');
    });
    const breadcrumbRoute = state.mode === 'product' && (route === 'tasks' || route === 'task-detail') ?
      (route === 'task-detail' ? 'Board / Task details' : 'Board') :
      route.replaceAll('-', ' ').replace(/\b\w/g, letter => letter.toUpperCase());
    document.getElementById('breadcrumb').textContent = 'Workspace / ' + breadcrumbRoute;
    const onProfilesPage = state.mode === 'product' && route === 'profiles';
    if (!onProfilesPage && state.profilesRoute) {
      state.profilesRequest += 1;
      state.profilesRoute = false;
      state.profilesData = null;
      state.profilesError = null;
      state.profilesLoading = false;
      state.profileNotice = null;
      state.profileCreateError = null;
    }
    const enteredProfilesPage = onProfilesPage && !state.profilesRoute;
    state.profilesRoute = onProfilesPage;
    renderPage(route);
    if (enteredProductRuntimePage) loadProductRuntimeStatus();
    if (enteredProfilesPage) loadCodexProfiles();
    if (state.mode === 'fixture') {
      if (route === 'tasks' && state.projectId) loadTasks();
      if (route === 'task-detail' && state.projectId && state.selectedSubmission) loadDetail();
    } else if (state.mode === 'product') {
      if (route === 'tasks' && !state.productTaskScopeError && state.productProjectId) loadProductTasks();
      if (route === 'task-detail' && !state.productTaskScopeError && state.productProjectId && state.selectedSubmission) loadProductTaskDetail();
    }
  }

  function applyProductRouteScope(route) {
    const scope = productRouteScope();
    state.productTaskScopeError = route === 'task-detail' && !state.selectedSubmission ?
      'This Task link has an invalid Task ID.' : (scope?.error || null);
    if (!state.productTaskScopeError && scope &&
        !state.productProjects.some(item => item.project_id === scope.projectId)) {
      state.productTaskScopeError = 'The Product Project named by this link is unavailable.';
    }
    if (state.productTaskScopeError) {
      invalidateProductDetailContext();
      return;
    }
    if (scope && state.productProjectId !== scope.projectId) {
      selectProductProject(scope.projectId);
    } else if (!scope && route === 'tasks' && state.productProjectId) {
      history.replaceState(null, '', '#tasks?project=' + encodeURIComponent(state.productProjectId));
    }
  }

  function selectProductProject(projectId) {
    if (state.productProjectId !== projectId) invalidateProductProjectContextPreview();
    selector.value = projectId;
    state.productProjectId = projectId;
    invalidateProductProjectContext();
    try { if (projectId) localStorage.setItem('harness-ui-product-project', projectId); } catch (error) {}
  }

  function productTaskRoute(projectId, taskId) {
    return 'task-detail/' + encodeURIComponent(taskId) + '?project=' + encodeURIComponent(projectId);
  }

  function navigateToProductTask(projectId, taskId) {
    navigate(productTaskRoute(projectId, taskId));
  }

  function invalidateProductProjectContext() {
    state.productListRequest += 1;
    state.productListInFlight = null;
    state.productTasks = null;
    state.productTasksError = null;
    state.productTasksStale = false;
    state.productTasksLoading = false;
    state.productBoardSearch = '';
    state.productAuthoringOpen = false;
    state.productTaskPageStarts = [null];
    state.productTaskPageIndex = 0;
    state.productTaskNextCursor = null;
    state.productPageFocusKey = null;
    invalidateProductDetailContext();
  }

  function invalidateProductDetailContext() {
    state.productDetailRequest += 1;
    state.productDetailInFlight = null;
    state.productDetail = null;
    state.productDetailError = null;
    invalidateProductReviewReport();
  }

  function invalidateProductProjectContextPreview() {
    const context = state.productProjectContext;
    if (!context || !context.loading) return;
    state.productProjectContextRequest += 1;
    state.productProjectContext = null;
  }

  function updateSelector() {
    selector.replaceChildren();
    if (state.mode === 'product' || state.mode === 'product-loading' || state.mode === 'product-error') {
      selector.append(el('option', { value: '', text: state.productProjects.length ? 'Choose a Product Project' : 'No Product Project available' }));
      state.productProjects.forEach(project => selector.append(el('option', {
        value: project.project_id,
        selected: project.project_id === state.productProjectId,
        text: project.name + ' (r' + project.config_revision + ')',
      })));
      selector.disabled = state.mode !== 'product' || !state.productProjects.length;
      document.getElementById('projectUnavailable').textContent = state.productProjectsError ||
        (state.mode === 'product' ? 'Project selection stays active across pages.' : 'Project data is unavailable.');
      document.getElementById('modeLabel').textContent = state.mode === 'product' ? 'Product data' : 'Product data unavailable';
      document.getElementById('modeNote').textContent = state.mode === 'product' ?
        'Use Runtime to see the last recorded owner state.' :
        'Product data could not be confirmed. Fixture data is not substituted.';
      return;
    }
    selector.append(el('option', { value: '', text: state.projects.length ? 'Choose a project' : 'No project available' }));
    state.projects.forEach(project => selector.append(el('option', {
      value: project.project_id,
      selected: project.project_id === state.projectId,
      text: project.name + ' (r' + project.revision + ')',
    })));
    selector.disabled = !state.configured || !state.projects.length;
    document.getElementById('projectUnavailable').textContent = state.configured ?
      (state.projects.length ? 'Selection stays active across pages.' : 'Create a project to begin.') :
      'The fixture Runtime is not configured. Start the local server with an explicit fixture root.';
    document.getElementById('modeLabel').textContent = 'Fixture data';
    document.getElementById('modeNote').textContent = 'Offline fixture Runtime only. Provider quota is unknown.';
  }

  function draftFor(project) {
    const key = project ? project.project_id : 'new';
    if (state.drafts.has(key)) return state.drafts.get(key);
    const saved = project ? project : { name: '', instructions: '', project_role_instructions: '', agent_instructions: '' };
    const draft = {
      name: saved.name || '', instructions: saved.instructions || '',
      project_role_instructions: saved.project_role_instructions || '', agent_instructions: saved.agent_instructions || '',
      baseRevision: project ? project.revision : null,
      dirty: false,
    };
    try {
      const serialized = localStorage.getItem('harness-ui-draft:' + key);
      const stored = serialized ? JSON.parse(serialized) : null;
      const storedBase = stored ? stored.baseRevision : undefined;
      // A restored draft keeps the saved revision it was based on; a draft without a valid base is not restored.
      const usable = project ? Number.isInteger(storedBase) && storedBase >= 1 : storedBase === null;
      if (stored && usable) Object.assign(draft, stored, { dirty: true });
    } catch (error) {}
    state.drafts.set(key, draft);
    return draft;
  }

  function saveDraft(key, draft) {
    draft.dirty = true;
    state.drafts.set(key, draft);
    try { localStorage.setItem('harness-ui-draft:' + key, JSON.stringify(draft)); } catch (error) {}
  }

  function clearDraft(projectId) {
    state.drafts.delete(projectId || 'new');
    try { localStorage.removeItem('harness-ui-draft:' + (projectId || 'new')); } catch (error) {}
  }

  function renderPage(route) {
    app.replaceChildren();
    if (route === 'profiles') {
      renderProfilesPage();
      return;
    }
    if (route === 'runtime') {
      if (state.mode === 'product') renderProductRuntimePage();
      else renderProductRuntimeUnavailable();
      return;
    }
    if (state.mode === 'detecting' || state.mode === 'product-loading') {
      app.append(heading('Local workspace', 'Connecting', 'Checking the explicitly selected local data source.'));
      app.append(el('article', { className: 'card empty-state' }, [el('h2', { text: 'Loading local records' }), el('p', { text: 'No Task or Runtime state is inferred while the connection is pending.' })]));
      return;
    }
    if (state.mode === 'product-error') {
      renderProductUnavailable();
      return;
    }
    if (state.mode === 'product') {
      renderProductPage(route);
      return;
    }
    if (!state.configured) {
      renderUnavailable(route);
      return;
    }
    if (route === 'overview') renderOverview();
    else if (route === 'configuration') renderConfiguration();
    else if (route === 'tasks') renderTasks();
    else if (route === 'task-detail') renderDetail();
    else if (route === 'history') renderHistory();
  }

  function heading(eyebrow, title, description, actions) {
    const wrap = el('div', { className: 'page-heading' });
    const copy = el('div');
    const titleHeading = keyed(el('h1', { text: title }), 'page-heading');
    titleHeading.tabIndex = -1;
    copy.append(el('div', { className: 'eyebrow', text: eyebrow }), titleHeading, el('p', { text: description }));
    wrap.append(copy);
    if (actions) wrap.append(actions);
    return wrap;
  }

  function renderUnavailable(route) {
    const titles = { overview: 'Control Plane overview', configuration: 'Project configuration', tasks: 'Tasks', 'task-detail': 'Task details', history: 'Configuration history' };
    app.append(heading('Local fixture workspace', titles[route], 'The API cannot confirm that fixture data is available.', button('Retry connection', boot, '', state.busy)));
    const panel = el('article', { className: 'card empty-state' });
    panel.append(el('h2', { text: 'Fixture Runtime is not configured' }), el('p', { text: 'No projects, tasks or Runtime state can be read. Configure a fixture root when starting the local server, then retry.' }));
    app.append(panel);
  }

  function renderProductUnavailable() {
    app.append(heading('Product data', 'Projects unavailable', state.productProjectsError || 'The Product API could not be confirmed.', button('Retry connection', boot, '', state.busy)));
    app.append(el('article', { className: 'card empty-state' }, [
      el('h2', { text: 'Project records are unavailable' }),
      el('p', { text: 'The Project list could not be read. Fixture data is not substituted.' }),
      el('p', { className: 'help', text: 'This view is read-only and does not start Runtime or invoke a provider.' }),
    ]));
  }

  function renderProductPage(route) {
    if (route === 'overview') { renderProductOverview(); return; }
    if (route === 'tasks') { renderProductTasks(); return; }
    if (route === 'task-detail') { renderProductTaskDetail(); return; }
    const title = route === 'configuration' ? 'Project configuration' : 'Configuration history';
    app.append(heading('Project', title, 'This view is read-only and does not expose configuration changes.'));
    app.append(el('article', { className: 'card empty-state' }, [
      el('h2', { text: 'Unavailable in this read-only view' }),
      el('p', { text: 'Project configuration editing and history are unavailable here.' }),
      button('Open Board', () => navigate('tasks'), '', !state.productProjectId),
    ]));
    const reviewDecisionPanel = renderProductReviewDecisionPanel(null);
    if (reviewDecisionPanel) app.append(reviewDecisionPanel);
  }

  const productRuntimeStates = [
    'STARTING', 'RUNNING', 'STOPPING', 'RECOVERY_REQUIRED', 'STOPPED', 'FAILED',
  ];
  const productRuntimeStatusKeys = [
    'journal_revision', 'last_generation', 'observed_at', 'recorded_owner', 'recovery_only', 'runtime_id',
    'start_command', 'stop_command',
  ];
  const productRuntimeOwnerKeys = [
    'created_at', 'execution_basis', 'finished_at', 'generation', 'state', 'updated_at',
  ];
  const productRuntimeCommandKeys = [
    'command_id', 'execution_basis', 'operation', 'outcome', 'target_generation',
  ];

  function validateProductRuntimeCommandSummary(value, operation) {
    if (value === null) return null;
    if (!hasExactProductKeys(value, productRuntimeCommandKeys) ||
        !validOpaqueProductId(value.command_id) || value.operation !== operation ||
        !['PENDING', 'SUCCEEDED', 'REJECTED', 'FAILED', 'UNKNOWN'].includes(value.outcome) ||
        !Number.isSafeInteger(value.target_generation) ||
        value.target_generation < (operation === 'START' ? 0 : 1) ||
        ![null, 'FIXED_FAKE_V1', 'CODEX_PROCESS_BOUND_V1', 'CODEX_PROCESS_BOUND_SYSTEMD_TEST_V1'].includes(value.execution_basis)) {
      throw new Error('The Product Runtime command status is invalid.');
    }
    return { ...value };
  }

  function productRuntimeTimestamp(value) {
    if (typeof value !== 'string' || value.length > 64 ||
        !/^\d{4}-\d{2}-\d{2}T.+(?:Z|[+-]\d{2}:\d{2})$/.test(value)) return null;
    const timestamp = Date.parse(value);
    return Number.isFinite(timestamp) ? timestamp : null;
  }

  function validateProductRuntimeStatus(value) {
    if (!hasExactProductKeys(value, productRuntimeStatusKeys) ||
        !validOpaqueProductId(value.runtime_id) ||
        !Number.isSafeInteger(value.journal_revision) || value.journal_revision < 0 ||
        !Number.isSafeInteger(value.last_generation) || value.last_generation < 0 ||
        typeof value.recovery_only !== 'boolean' || productRuntimeTimestamp(value.observed_at) === null) {
      throw new Error('The Product Runtime status response is invalid.');
    }
    let recordedOwner = null;
    if (value.recorded_owner !== null) {
      const owner = value.recorded_owner;
      const created = isPlainProductObject(owner) ? productRuntimeTimestamp(owner.created_at) : null;
      const updated = isPlainProductObject(owner) ? productRuntimeTimestamp(owner.updated_at) : null;
      const finished = isPlainProductObject(owner) && owner.finished_at !== null ?
        productRuntimeTimestamp(owner.finished_at) : null;
      const terminal = isPlainProductObject(owner) && ['STOPPED', 'FAILED'].includes(owner.state);
      if (!hasExactProductKeys(owner, productRuntimeOwnerKeys) ||
          !productRuntimeStates.includes(owner.state) ||
          !Number.isSafeInteger(owner.generation) || owner.generation < 1 ||
          ![null, 'FIXED_FAKE_V1', 'CODEX_PROCESS_BOUND_V1', 'CODEX_PROCESS_BOUND_SYSTEMD_TEST_V1'].includes(owner.execution_basis) ||
          owner.generation !== value.last_generation || created === null || updated === null ||
          created > updated || (owner.finished_at !== null && finished === null) ||
          (terminal && (finished === null || finished < created || finished > updated)) ||
          (!terminal && owner.finished_at !== null)) {
        throw new Error('The Product Runtime status response is invalid.');
      }
      recordedOwner = {
        state: owner.state,
        generation: owner.generation,
        execution_basis: owner.execution_basis,
        created_at: owner.created_at,
        updated_at: owner.updated_at,
        finished_at: owner.finished_at,
      };
    }
    return {
      runtime_id: value.runtime_id,
      observed_at: value.observed_at,
      journal_revision: value.journal_revision,
      last_generation: value.last_generation,
      recovery_only: value.recovery_only,
      recorded_owner: recordedOwner,
      start_command: validateProductRuntimeCommandSummary(value.start_command, 'START'),
      stop_command: validateProductRuntimeCommandSummary(value.stop_command, 'STOP'),
    };
  }

  function renderProductRuntimeUnavailable() {
    const modePending = state.mode === 'detecting' || state.mode === 'product-loading';
    const productModeRequested = productRequested || state.mode === 'product-error';
    const description = modePending ?
      'Checking the local data source before reading Product Runtime status.' :
      productModeRequested ?
        'Product Runtime status is unavailable because Product data could not be confirmed.' :
        'Product Runtime status is unavailable in fixture mode. Fixture observations are not substituted.';
    const actions = modePending ? null : productModeRequested ?
      button('Retry Product connection', boot, '', state.busy) :
      el('a', { className: 'button primary', href: '?mode=product#runtime', text: 'Open Product Runtime status' });
    app.append(heading('Runtime', 'Product Runtime status unavailable', description, actions));
    app.append(el('article', { className: 'card empty-state' }, [
      el('h2', { text: 'No Product Runtime journal status shown' }),
      el('p', { text: 'This page never substitutes fixture Runtime facts or infers a stopped state.' }),
    ]));
    app.append(renderProductRuntimeControls());
  }

  function renderProductRuntimeControls() {
    const body = el('div', { className: 'runtime-summary' });
    const controls = el('div', { className: 'actions product-runtime-controls' });
    const mode = el('select', { id: 'product-runtime-execution-basis', 'aria-describedby': 'product-runtime-command-reason' });
    mode.append(
      el('option', { value: 'FIXED_FAKE_V1', text: 'Fixed fake (offline)' }),
      el('option', { value: 'CODEX_PROCESS_BOUND_V1', text: 'Codex (live)' }),
    );
    mode.value = state.productRuntimeExecutionBasis;
    mode.disabled = state.productRuntimeCommandInFlight || Boolean(state.productRuntimeCommandRecord);
    mode.addEventListener('change', () => {
      if (!['FIXED_FAKE_V1', 'CODEX_PROCESS_BOUND_V1'].includes(mode.value)) return;
      state.productRuntimeExecutionBasis = mode.value;
      try { localStorage.setItem('harness-ui-product-runtime-basis', mode.value); } catch (error) {}
      renderKeepingFocus(app, renderRoute);
    });
    const unavailable = !state.productRuntimeStatus || Boolean(state.productRuntimeError) ||
      state.productRuntimeLoading || state.productRuntimeCommandInFlight ||
      Boolean(state.productRuntimeCommandRecord) || Boolean(state.productRuntimeCommandRecordError) ||
      Boolean(state.productRuntimeCommandStorageError);
    const start = keyed(button('Start Runtime', () => prepareProductRuntimeCommand('START'), 'primary', unavailable), 'product-runtime-start');
    const owner = state.productRuntimeStatus && state.productRuntimeStatus.recorded_owner;
    const stopAllowed = Boolean(owner && ['FIXED_FAKE_V1', 'CODEX_PROCESS_BOUND_V1'].includes(owner.execution_basis) &&
      ['STARTING', 'RUNNING', 'STOPPING', 'RECOVERY_REQUIRED'].includes(owner.state));
    const stop = keyed(button('Stop Runtime', () => prepareProductRuntimeCommand('STOP'), '', unavailable || !stopAllowed), 'product-runtime-stop');
    body.append(el('label', { for: 'product-runtime-execution-basis', text: 'Execution mode for START' }));
    controls.append(mode, start, stop);
    body.append(controls);
    body.append(el('p', {
      id: 'product-runtime-command-reason',
      className: 'help',
      text: state.productRuntimeExecutionBasis === 'CODEX_PROCESS_BOUND_V1' ?
        'Codex live START may dispatch queued Tasks and consume provider quota. Selecting it is explicit; no live command is sent until Start Runtime is activated and confirmed.' :
        'Fixed fake START is offline and may dispatch queued Tasks through the fake provider. STOP uses the existing owner command path. Journal status is recorded evidence, not process liveness.',
    }));
    if (state.productRuntimeCommandRecordError) body.append(el('p', {
      className: 'inline-message error', role: 'alert', text: state.productRuntimeCommandRecordError,
    }));
    if (state.productRuntimeCommandStorageError) body.append(el('p', {
      className: 'inline-message error', role: 'alert', text: state.productRuntimeCommandStorageError,
    }));
    if (state.productRuntimeCommandError) body.append(el('p', {
      className: 'inline-message warning', role: 'status', text: state.productRuntimeCommandError,
    }));
    const record = state.productRuntimeCommandRecord;
    if (record) {
      const outcome = record.outcome || 'UNKNOWN';
      body.append(el('p', {
        className: 'inline-message ' + (record.state === 'FAILED' ? 'error' : 'warning'),
        role: record.state === 'FAILED' ? 'alert' : 'status',
        text: record.operation + ' command ' + outcome.toLowerCase().replaceAll('_', ' ') +
          (record.state === 'PENDING' ? '. Retry uses the exact saved command and selection.' : '.'),
      }));
      const receiptActions = [];
      if (record.state === 'PENDING') receiptActions.push(
        keyed(button('Retry exact command', () => sendProductRuntimeCommand(record)), 'product-runtime-command-retry'),
      );
      if (record.state !== 'PENDING') receiptActions.push(
        keyed(button('Close command receipt', clearProductRuntimeCommandRecord, '', state.productRuntimeCommandInFlight), 'product-runtime-command-close'),
      );
      body.append(el('div', { className: 'actions' }, receiptActions));
    }
    return card('Runtime controls', 'Explicit Product command', body);
  }

  function prepareProductRuntimeCommand(operation) {
    if (state.productRuntimeCommandRecord || state.productRuntimeCommandInFlight ||
        state.productRuntimeCommandRecordError || state.productRuntimeCommandStorageError ||
        !state.productRuntimeStatus || state.productRuntimeError) return;
    const owner = state.productRuntimeStatus.recorded_owner;
    const executionBasis = operation === 'START' ? state.productRuntimeExecutionBasis :
      (owner && owner.execution_basis) || state.productRuntimeExecutionBasis;
    if (operation === 'START' && executionBasis === 'CODEX_PROCESS_BOUND_V1' &&
        !window.confirm('Start Product Runtime with pinned live Codex? This may dispatch queued Tasks and consume provider quota.')) return;
    if (operation === 'STOP' &&
        !window.confirm('Stop the recorded Product Runtime generation? The owner will interrupt and drain active work.')) return;
    if (!window.crypto || typeof window.crypto.randomUUID !== 'function') {
      state.productRuntimeCommandError = 'This browser cannot create a safe Runtime command ID.';
      renderKeepingFocus(app, renderRoute);
      return;
    }
    const now = new Date();
    const command = {
      command_id: 'command.ui.' + window.crypto.randomUUID().replaceAll('-', ''),
      runtime_id: state.productRuntimeStatus.runtime_id,
      actor_ref: 'actor.local-ui',
      operation,
      target_generation: state.productRuntimeStatus.last_generation,
      requested_at: now.toISOString(),
      deadline: new Date(now.getTime() + 30000).toISOString(),
    };
    if (operation === 'START') command.execution_basis = executionBasis;
    const record = { command, execution_basis: executionBasis, operation, outcome: null, state: 'PENDING' };
    if (saveProductRuntimeCommandRecord(record)) sendProductRuntimeCommand(state.productRuntimeCommandRecord);
  }

  function validateStoredProductRuntimeCommand(value) {
    if (!isPlainProductObject(value) || !['START', 'STOP'].includes(value.operation) ||
        !['FIXED_FAKE_V1', 'CODEX_PROCESS_BOUND_V1'].includes(value.execution_basis) ||
        !['PENDING', 'CONFIRMED', 'FAILED'].includes(value.state) ||
        !(value.outcome === null || ['PENDING', 'SUCCEEDED', 'REJECTED', 'FAILED', 'UNKNOWN'].includes(value.outcome)) ||
        !isPlainProductObject(value.command) || !validOpaqueProductId(value.command.command_id) ||
        !validOpaqueProductId(value.command.runtime_id) || !validOpaqueProductId(value.command.actor_ref) ||
        value.command.operation !== value.operation || !Number.isSafeInteger(value.command.target_generation) ||
        value.command.target_generation < (value.operation === 'START' ? 0 : 1) ||
        productRuntimeTimestamp(value.command.requested_at) === null ||
        productRuntimeTimestamp(value.command.deadline) === null ||
        (value.operation === 'START' && value.command.execution_basis !== value.execution_basis) ||
        (value.operation === 'STOP' && Object.prototype.hasOwnProperty.call(value.command, 'execution_basis'))) {
      throw new Error('Saved Runtime command is invalid.');
    }
    return { ...value, command: { ...value.command } };
  }

  function restoreProductRuntimeCommandRecord() {
    state.productRuntimeCommandRecordError = null;
    state.productRuntimeCommandStorageError = null;
    try {
      const serialized = sessionStorage.getItem(productRuntimeCommandStorageKey);
      state.productRuntimeCommandRecord = serialized === null ? null :
        validateStoredProductRuntimeCommand(JSON.parse(serialized));
    } catch (error) {
      state.productRuntimeCommandRecordError = 'Saved Runtime command data is invalid. New commands are disabled to protect its identity.';
      state.productRuntimeCommandRecord = null;
    }
  }

  function saveProductRuntimeCommandRecord(record) {
    try {
      const validated = validateStoredProductRuntimeCommand(record);
      const serialized = JSON.stringify(validated);
      sessionStorage.setItem(productRuntimeCommandStorageKey, serialized);
      if (sessionStorage.getItem(productRuntimeCommandStorageKey) !== serialized) throw new Error('storage mismatch');
      state.productRuntimeCommandRecord = validated;
      state.productRuntimeCommandRecordError = null;
      state.productRuntimeCommandStorageError = null;
      renderKeepingFocus(app, renderRoute);
      return true;
    } catch (error) {
      state.productRuntimeCommandStorageError = 'The exact Runtime command could not be confirmed in this tab. No command was sent.';
      return false;
    }
  }

  function clearProductRuntimeCommandRecord() {
    try {
      sessionStorage.removeItem(productRuntimeCommandStorageKey);
      state.productRuntimeCommandRecord = null;
      state.productRuntimeCommandRecordError = null;
      state.productRuntimeCommandStorageError = null;
      state.productRuntimeCommandError = null;
      renderKeepingFocus(app, renderRoute);
      return true;
    } catch (error) {
      state.productRuntimeCommandStorageError = 'Tab storage could not clear the Runtime command receipt.';
      return false;
    }
  }

  function applyProductRuntimeCommandOutcome(record, outcome) {
    if (!record || !['PENDING', 'SUCCEEDED', 'REJECTED', 'FAILED', 'UNKNOWN'].includes(outcome)) return;
    const next = { ...record, outcome, state: outcome === 'SUCCEEDED' ? 'CONFIRMED' :
      ['REJECTED', 'FAILED'].includes(outcome) ? 'FAILED' : 'PENDING' };
    saveProductRuntimeCommandRecord(next);
  }

  async function sendProductRuntimeCommand(record) {
    if (state.productRuntimeCommandInFlight || !record) return;
    try {
      validateStoredProductRuntimeCommand(record);
      if (sessionStorage.getItem(productRuntimeCommandStorageKey) !== JSON.stringify(record)) {
        state.productRuntimeCommandStorageError = 'The exact Runtime command is not saved in this tab. No retry was sent.';
        renderKeepingFocus(app, renderRoute);
        return;
      }
    } catch (error) {
      state.productRuntimeCommandStorageError = 'Tab storage could not verify the exact Runtime command. No retry was sent.';
      renderKeepingFocus(app, renderRoute);
      return;
    }
    state.productRuntimeCommandInFlight = true;
    state.productRuntimeCommandError = null;
    renderKeepingFocus(app, renderRoute);
    try {
      const response = await api('/product/runtime/' + record.operation.toLowerCase(), {
        method: 'POST',
        body: { command: record.command, execution_basis: record.execution_basis },
      });
      const summary = validateProductRuntimeCommandSummary(response.command, record.operation);
      if (summary && (summary.command_id !== record.command.command_id ||
          summary.target_generation !== record.command.target_generation ||
          summary.execution_basis !== (record.operation === 'START' ? record.execution_basis : null) ||
          response.execution_basis !== record.execution_basis)) {
        throw new Error('The Runtime command response did not match the saved request.');
      }
      applyProductRuntimeCommandOutcome(record, summary ? summary.outcome : 'UNKNOWN');
      state.productRuntimeCommandError = response.wait_status === 'TIMED_OUT' ?
        'The controller wait timed out. Refresh status or retry the exact command; do not create a replacement.' : null;
      await loadProductRuntimeStatus();
    } catch (error) {
      if (Number.isInteger(error.status) && error.status >= 400 && error.status < 500) {
        state.productRuntimeCommandError = 'The Runtime command was refused: ' + describeError(error);
        applyProductRuntimeCommandOutcome(record, 'REJECTED');
      } else {
        state.productRuntimeCommandError = 'The command response is unavailable. Its outcome may be unknown; retry keeps the exact saved command.';
        applyProductRuntimeCommandOutcome(record, 'UNKNOWN');
      }
    } finally {
      state.productRuntimeCommandInFlight = false;
      renderKeepingFocus(app, renderRoute);
    }
  }

  function renderProductRuntimeReviewNotice() {
    const record = state.productReviewDecisionRecord;
    if (!record && !state.productReviewDecisionRecordError && !state.productReviewDecisionStorageError) return null;
    const message = state.productReviewDecisionRecordError || state.productReviewDecisionStorageError ?
      'A saved review decision needs attention. Its details are hidden on this page.' :
      record.status === 'CONFIRMED' ?
        'A review decision receipt is saved for a Task. Its details are hidden on this page.' :
        'A saved review decision may need confirmation. Its details are hidden on this page.';
    const body = el('div', { className: 'runtime-summary' }, [
      el('p', { className: 'inline-message warning', role: 'status', text: message }),
    ]);
    if (record && state.productProjects.some(item => item.project_id === record.project_id)) {
      body.append(keyed(button(
        'Return to original Task',
        () => returnToProductReviewDecisionTask(record.project_id, record.task_id),
      ), 'product-runtime-review-return'));
    } else if (record) {
      body.append(el('p', { className: 'help', text: 'The original Task is not available in the current Product Project list.' }));
    }
    return card('Saved review decision', 'Task details hidden', body);
  }

  function renderProductRuntimePage() {
    const refresh = keyed(button('Refresh status', loadProductRuntimeStatus, '', false), 'product-runtime-refresh');
    app.append(heading(
      'Runtime',
      'Recorded Runtime state',
      'This page reads recorded Product Runtime facts and can issue the explicitly selected START or STOP command.',
      refresh,
    ));
    const region = el('section', {
      className: 'product-runtime-status-region',
      'aria-busy': state.productRuntimeLoading,
      'aria-live': 'polite',
    });
    if (state.productRuntimeLoading) {
      region.append(el('p', { className: 'inline-message subtle', role: 'status', text: 'Reading the recorded Runtime state...' }));
    } else if (state.productRuntimeError) {
      region.append(el('p', { className: 'inline-message error', role: 'alert', text: state.productRuntimeError }));
      region.append(keyed(button('Retry status read', loadProductRuntimeStatus), 'product-runtime-retry'));
    } else if (state.productRuntimeStatus) {
      const status = state.productRuntimeStatus;
      const body = el('div', { className: 'runtime-summary' });
      const fact = (label, value) => body.append(el('div', { className: 'fact-row' }, [
        el('strong', { text: label }),
        value instanceof Node ? value : el('span', { text: String(value) }),
      ]));
      fact('Recorded Runtime state', el('span', {
        className: 'runtime-recorded-state',
        text: status.recorded_owner ? status.recorded_owner.state.toLowerCase().replaceAll('_', ' ') : 'No owner recorded',
      }));
      fact('Runtime ID', el('code', { text: status.runtime_id }));
      fact('Journal read time', status.observed_at);
      fact('Journal revision', status.journal_revision);
      fact('Last generation', status.last_generation);
      fact('Recovery-only journal flag', status.recovery_only ? 'Yes' : 'No');
      if (status.recorded_owner) {
        fact('Recorded owner generation', status.recorded_owner.generation);
        fact('Recorded execution basis', status.recorded_owner.execution_basis || 'Unknown');
        fact('Owner recorded at', status.recorded_owner.created_at);
        fact('Owner last updated', status.recorded_owner.updated_at);
        fact('Owner finished at', status.recorded_owner.finished_at || 'Not finished in the journal');
      }
      if (status.start_command) fact('Latest START command', status.start_command.outcome.toLowerCase());
      if (status.stop_command) fact('Latest STOP command', status.stop_command.outcome.toLowerCase());
      body.append(el('p', { className: 'inline-message warning', role: 'note', text: 'The journal read time is not a heartbeat. Recorded state may differ from current process state.' }));
      region.append(card('Product Runtime journal', 'Recorded facts', body));
    } else {
      region.append(el('p', { className: 'inline-message warning', role: 'status', text: 'No recorded Runtime status is available. Refresh to read the journal.' }));
    }
    app.append(region);
    app.append(renderProductRuntimeControls());
    const reviewNotice = renderProductRuntimeReviewNotice();
    if (reviewNotice) app.append(reviewNotice);
  }

  function productRuntimeContextIsCurrent(request) {
    return request === state.productRuntimeRequest && state.mode === 'product' &&
      state.productRuntimePageActive && activeRoute() === 'runtime';
  }

  async function loadProductRuntimeStatus() {
    if (state.mode !== 'product' || !state.productRuntimePageActive || activeRoute() !== 'runtime') return;
    const request = ++state.productRuntimeRequest;
    state.productRuntimeStatus = null;
    state.productRuntimeError = null;
    state.productRuntimeLoading = true;
    renderKeepingFocus(app, renderRoute);
    try {
      const response = await api('/product/runtime/status');
      const status = validateProductRuntimeStatus(response);
      if (!productRuntimeContextIsCurrent(request)) return;
      state.productRuntimeStatus = status;
      const record = state.productRuntimeCommandRecord;
      if (record) {
        const currentCommand = record.operation === 'START' ? status.start_command : status.stop_command;
        if (currentCommand && currentCommand.command_id === record.command.command_id &&
            currentCommand.target_generation === record.command.target_generation &&
            currentCommand.execution_basis === (record.operation === 'START' ? record.execution_basis : null)) {
          applyProductRuntimeCommandOutcome(record, currentCommand.outcome);
        }
      }
    } catch (error) {
      if (!productRuntimeContextIsCurrent(request)) return;
      state.productRuntimeError = error && error.status === 503 ?
        'The Product Runtime journal is unavailable. No state is inferred.' :
        'The Product Runtime status could not be read. No state is inferred.';
    } finally {
      if (productRuntimeContextIsCurrent(request)) {
        state.productRuntimeLoading = false;
        renderKeepingFocus(app, renderRoute);
      }
    }
  }

  const profileCredentialLabels = {
    ELIGIBLE: ['Eligible', 'connected', 'Verified; Tasks may use this profile.'],
    PRESENT_UNVERIFIED: ['Present, unverified', 'unknown', 'Login file seen; run verify before use.'],
    QUARANTINED: ['Quarantined', 'unavailable', 'Blocked until observe and verify are run again.'],
    ABSENT: ['Absent', 'local', 'No login file; run the login command.'],
  };
  const profileReasonText = {
    RECORD_MISSING: 'No credential record yet. Run observe.',
    RECORD_CORRUPT: 'The credential record cannot be read.',
    STORE_UNAVAILABLE: 'The credential record store is unavailable.',
    PROFILE_ROOT_MISMATCH: 'The profile is bound to a different profiles root.',
    PROVIDER_RUNTIME_NOT_CONFIGURED: 'The provider runtime is not configured.',
    CHECK_NOT_COMPOSED: 'The login check is not composed in this runtime.',
    CODEX_BINARY_NOT_CONFIGURED: 'The pinned Codex binary is not configured.',
    ALREADY_DISABLED: 'The profile is already disabled.',
    ALREADY_ENABLED: 'The profile is already enabled.',
    CREDENTIAL_NOT_ELIGIBLE: 'Enabling needs an ELIGIBLE credential. Read the login file and check the login first.',
    PROFILE_RETIRED: 'This profile is retired and Product dispatch is permanently disabled.',
  };
  const profileQuotaReasonText = {
    NO_STORED_OBSERVATION: 'No stored observation yet. A Task run or Check login records one.',
    RECORD_CORRUPT: 'The stored observation cannot be read. The next Task run or Check login replaces it.',
    PROVIDER_RUNTIME_NOT_CONFIGURED: 'The provider runtime is not configured.',
    PROFILE_ROOT_MISMATCH: 'The profile is bound to a different profiles root.',
  };
  const profileQuotaOriginLabels = {
    CHECK_LOGIN: 'Check login read-only snapshot',
    RUNNER_OBSERVATION: 'Runner observation (read-only snapshot taken before a Task)',
  };
  const profileAvailabilityLabels = {
    AVAILABLE: ['Available', 'connected', 'The last stored read reported ordinary usage allowed.'],
    EXHAUSTED: ['Exhausted', 'unavailable', 'The last stored read reported the limit reached.'],
    UNKNOWN: ['Unknown', 'unknown', 'The last stored read could not establish availability.'],
  };
  const profileActionNames = [
    ['observe', 'Read login file'],
    ['verify', 'Check login'],
    ['login', 'Show login command'],
    ['disable', 'Disable profile'],
    ['enable', 'Enable profile'],
    ['remove', 'Remove profile'],
  ];

  function profileTimestamp(value) {
    return typeof value === 'string' && value.length <= 64 ? value : 'unknown';
  }

  function validateCodexProfiles(value) {
    if (!isPlainProductObject(value) || !Array.isArray(value.profiles) || !isPlainProductObject(value.commands) ||
        !['AVAILABLE', 'NOT_CONFIGURED'].includes(value.state)) {
      throw new Error('The Codex profile response is invalid.');
    }
    value.profiles.forEach(item => {
      if (!isPlainProductObject(item) || typeof item.profile_id !== 'string' ||
          !isPlainProductObject(item.credential) || !isPlainProductObject(item.quota) ||
          !isPlainProductObject(item.credit_use)) {
        throw new Error('The Codex profile response is invalid.');
      }
    });
    return value;
  }

  function profileBadge(label, tone, basis) {
    const badge = el('span', { className: 'status ' + tone, text: label });
    if (basis) badge.setAttribute('title', basis);
    return badge;
  }

  function renderProfileCard(item) {
    const body = el('div', { className: 'runtime-summary' });
    const fact = (label, value) => body.append(el('div', { className: 'fact-row' }, [
      el('strong', { text: label }),
      value instanceof Node ? value : el('span', { text: String(value) }),
    ]));
    const credential = item.credential;
    const known = credential.available === true && profileCredentialLabels[credential.state];
    const label = known ? profileCredentialLabels[credential.state] : ['Not readable', 'unknown', ''];
    const note = known ? label[2] : (profileReasonText[credential.reason_code] || 'The credential state could not be read.');
    fact('Catalog', item.retired === true ? 'Retired - Product dispatch permanently disabled' :
      item.enabled === true ? 'Enabled' : item.enabled === false ? 'Disabled' : 'Unknown');
    fact('Credential state', el('span', { className: 'profile-state' }, [profileBadge(label[0], label[1], label[2]), el('span', { text: note })]));
    if (known) {
      fact('Record', 'Reason ' + String(credential.reason_code) + ', revision ' + String(credential.revision) +
        ', updated ' + profileTimestamp(credential.updated_at));
    }
    const quota = item.quota;
    const observed = quota.status === 'OBSERVED' && typeof quota.observed_at === 'string';
    const availability = profileAvailabilityLabels[quota.availability] || profileAvailabilityLabels.UNKNOWN;
    const freshness = quota.freshness === 'FRESH' || quota.freshness === 'STALE' ? quota.freshness.toLowerCase() : 'unknown';
    const windows = observed ? [['Primary window', quota.primary], ['Secondary window', quota.secondary]]
      .filter(([, window]) => isPlainProductObject(window) && Number.isFinite(window.used_percent) &&
        window.used_percent >= 0 && window.used_percent <= 100) : [];
    const originLabel = profileQuotaOriginLabels[quota.origin] || 'Stored observation';
    const quotaNote = observed ?
      originLabel + ' at ' + profileTimestamp(quota.observed_at) + ', freshness ' + freshness +
        (freshness === 'stale' ? ' (older than ' + Math.round(quota.freshness_window_seconds / 60) + ' minutes)' : '') +
        '. A past observation, never exact remaining quota or a confirmed reset.' :
      (profileQuotaReasonText[quota.reason_code] || 'No stored observation. Quota is unknown, not zero and not available.');
    const quotaBody = [el('span', { text: quotaNote })];
    windows.forEach(([name, window]) => quotaBody.push(el('span', { className: 'help',
      text: name + ': ' + String(window.used_percent) + '% used' +
        (typeof window.window_minutes === 'number' ? ' of a ' + String(window.window_minutes) + ' minute window' : '') + '.' })));
    if (observed && typeof quota.reset_at === 'string') {
      quotaBody.push(el('span', { className: 'help', text: 'Reset hint: ' + profileTimestamp(quota.reset_at) + '.' }));
    }
    if (observed && typeof quota.reason_code === 'string') {
      quotaBody.push(el('span', { className: 'help', text: 'Not established: ' + quota.reason_code.replaceAll('_', ' ').toLowerCase() + '.' }));
    }
    let quotaLabel = 'Unknown';
    if (observed) {
      const freshnessLabel = freshness === 'stale' ? 'Stale' : 'Freshness unknown';
      quotaLabel = freshness === 'fresh' ? availability[0] : freshnessLabel + ' - last reported ' + availability[0].toLowerCase();
    }
    fact('Quota', el('span', { className: 'profile-state' }, [
      profileBadge(quotaLabel, observed && freshness === 'fresh' ? availability[1] : 'unknown',
        observed ? availability[2] : ''),
      el('span', { className: 'profile-quota' }, quotaBody),
    ]));
    const billingClass = item.billing_class;
    fact('Billing class', billingClass === 'SUBSCRIPTION_INCLUDED' || billingClass === 'METERED' ?
      billingClass.replaceAll('_', ' ').toLowerCase() : 'unknown');
    const bucketPeers = isPlainProductObject(item.account_bucket) && Array.isArray(item.account_bucket.shared_with_profile_ids) ?
      item.account_bucket.shared_with_profile_ids.filter(id => typeof id === 'string') : [];
    fact('Account bucket', bucketPeers.length ?
      'Shares an account bucket with: ' + bucketPeers.join(', ') + '. Their quota is one shared quota; nothing is merged or added.' :
      'No shared account bucket is recorded for this profile.');
    const credit = item.credit_use;
    const creditOn = credit.allowed === true;
    // Enabling is never offered: the Spending Guard that would enforce it is not built. A flag set
    // elsewhere can only be switched off here.
    const creditButton = keyed(button(creditOn ? 'Turn off credit use' : 'Allow credit use',
      () => runProfileAction(item, 'credit-use', { allowed: false }), '', profileActionBusy() || !creditOn), 'profile-' + item.profile_id + '-credit');
    creditButton.setAttribute('aria-describedby', 'profile-credit-reason-' + item.profile_id);
    fact('Credit use', el('span', { className: 'profile-credit' }, [
      el('span', { text: creditOn ? 'On in catalog; not enforced here' : 'Off' }),
      creditButton,
      el('span', { className: 'help', id: 'profile-credit-reason-' + item.profile_id, text: String(credit.reason || 'Credit use is unavailable.') }),
    ]));
    body.append(renderProfileActions(item));
    const notice = renderProfileNotice(item);
    if (notice) body.append(notice);
    const title = (typeof item.display_name === 'string' && item.display_name ? item.display_name : item.profile_id);
    return card(title, 'Codex profile ' + item.profile_id, body, 'profile-card');
  }

  function profileActionBusy() {
    return state.profileBusy !== null;
  }

  function renderProfileActions(item) {
    const actions = item.actions || {};
    const busy = profileActionBusy();
    const group = el('div', { className: 'actions profile-actions' });
    const reasons = [];
    profileActionNames.forEach(([name, label]) => {
      const entry = actions[name] || {};
      const available = entry.available === true;
      const reasonId = 'profile-' + item.profile_id + '-' + name + '-reason';
      const isRemoval = name === 'remove';
      const removalBusy = isRemoval && state.profileBusy === item.profile_id + ':remove';
      const actionLabel = isRemoval ? (removalBusy ? 'Removing profile...' :
        item.retired === true ? 'Check local auth cleanup' : label) : label;
      const control = keyed(button(actionLabel, () => runProfileAction(item, name), '', busy || !available),
        'profile-' + item.profile_id + '-' + name);
      if (!available) {
        control.setAttribute('aria-describedby', reasonId);
        reasons.push(el('span', { className: 'help', id: reasonId,
          text: label + ': ' + (profileReasonText[entry.reason_code] || 'not available here.') }));
      }
      group.append(control);
    });
    return el('div', { className: 'profile-action-block' }, [group, ...reasons]);
  }

  function renderProfileNotice(item) {
    const notice = state.profileNotice;
    if (!notice || notice.profileId !== item.profile_id) return null;
    const children = [el('p', { className: 'inline-message ' + notice.tone,
      role: notice.tone === 'error' ? 'alert' : 'status', text: notice.text })];
    if (notice.command) {
      children.push(el('pre', { className: 'result-text', tabindex: 0, 'aria-label': 'Login command for ' + item.profile_id, text: notice.command }));
    }
    return el('div', { className: 'profile-notice runtime-summary' }, children);
  }

  function describeProfileResult(action, result) {
    if (action === 'observe') {
      const label = profileCredentialLabels[result.credential.state];
      return { tone: 'success', text: 'Login file read. State: ' + (label ? label[0] : 'unknown') + '; reason ' + String(result.credential.reason_code) + '.' };
    }
    if (action === 'verify') {
      const label = profileCredentialLabels[result.credential.state];
      if (result.outcome === 'SUCCESS') {
        return { tone: 'success', text: 'Login check passed. The profile is now eligible.' +
          (result.quota_observation_recorded === true ? ' The rate-limit snapshot was recorded as its quota observation.' : '') };
      }
      return { tone: 'warning', text: 'Login check ended with ' + String(result.outcome).replaceAll('_', ' ').toLowerCase() + '. State: ' + (label ? label[0] : 'unknown') + '.' };
    }
    if (action === 'login') {
      return { tone: 'subtle', text: 'Run this command in a terminal to log in. This page did not start it.', command: String(result.command) };
    }
    if (action === 'disable') {
      return { tone: 'success', text: result.outcome === 'OK' ? 'Profile disabled. Tasks will not select it.' : 'Profile was already disabled.' };
    }
    if (action === 'enable') {
      return { tone: 'success', text: result.outcome === 'OK' ? 'Profile enabled. Credit use is unchanged.' : 'Profile was already enabled.' };
    }
    if (action === 'remove') {
      if (result.outcome === 'REMOVED') {
        return { tone: 'success', text: 'Profile retired. Product dispatch is permanently disabled. The local auth.json file is absent. The provider account/session was not remotely revoked.' };
      }
      if (result.outcome === 'INCOMPLETE') {
        return { tone: 'warning', text: 'Profile retired and Product dispatch is permanently disabled, but local auth.json removal is incomplete. Its state is unknown; fix the local file or profile issue, then retry local auth removal. The provider account/session was not remotely revoked.' };
      }
      return { tone: 'warning', text: 'Profile removal returned an unrecognized outcome. Product dispatch state and local auth.json state need a fresh status read.' };
    }
    return { tone: 'success', text: result.outcome === 'OK' ? 'Credit use is off.' : 'Credit use was already off.' };
  }

  function renderProfileCommands(commands) {
    const body = el('div', { className: 'runtime-summary' });
    [['Login (terminal, interactive)', 'login'], ['Observe', 'observe'], ['Verify (live provider call, no model turn)', 'verify']].forEach(entry => {
      const id = 'profile-command-' + entry[1];
      body.append(el('div', { className: 'profile-command' }, [
        el('strong', { id, text: entry[0] }),
        el('pre', { className: 'result-text', tabindex: 0, 'aria-labelledby': id, text: String(commands[entry[1]] || '') }),
      ]));
    });
    body.append(el('p', { className: 'help', text: 'Run these yourself in a terminal; this page never runs them. Replace <profile> with a profile ID. A change to the auth file made outside the Harness quarantines the profile; run observe and check again.' }));
    return card('Terminal commands', 'Display only', body);
  }

  // Adds one disabled profile. The form never sends an account, a credential or an enabled flag.
  function renderProfileCreateForm() {
    const draft = state.profileCreateDraft;
    const busy = profileActionBusy();
    const available = Boolean(state.profilesData) && state.profilesData.state === 'AVAILABLE';
    const form = el('form', { className: 'profile-create-form' });
    const idField = field('Profile ID', 'profileCreateId', draft.profileId, false,
      'Lowercase letters and digits, with single ".", "_" or "-" between them. Up to 64 characters. It cannot be renamed later.', { maxlength: 64 });
    const nameField = field('Display name', 'profileCreateName', draft.displayName, false,
      'Shown on this page. Up to 128 characters.', { maxlength: 128 });
    keyed(idField.control, 'profile-create-id');
    keyed(nameField.control, 'profile-create-name');
    idField.control.addEventListener('input', () => { state.profileCreateDraft.profileId = idField.control.value; });
    nameField.control.addEventListener('input', () => { state.profileCreateDraft.displayName = nameField.control.value; });
    const submit = el('button', { type: 'submit', className: 'button primary', disabled: busy || !available,
      text: busy ? 'Adding profile...' : 'Add profile' });
    keyed(submit, 'profile-create-submit');
    const message = el('div', { className: 'form-message' });
    if (state.profileCreateError) panelMessage(message, state.profileCreateError, 'error');
    form.addEventListener('submit', event => {
      event.preventDefault();
      submitProfileCreate();
    });
    form.append(idField.wrapper, nameField.wrapper, el('div', { className: 'actions' }, [submit]));
    const body = el('div', { className: 'runtime-summary' });
    body.append(el('p', { text: 'This adds a disabled profile with credit use off and an empty Harness-owned home. It does not log in and does not start Codex. After it is created, run the login command shown in your terminal, then use Read login file and Check login on the profile.' }));
    if (!available) body.append(el('p', { className: 'help', text: 'Profiles cannot be added until the provider runtime and profiles root are configured.' }));
    body.append(form);
    const disclosure = el('details', { className: 'card profile-create' });
    disclosure.open = state.profileCreateOpen || Boolean(state.profileCreateError);
    disclosure.addEventListener('toggle', () => { state.profileCreateOpen = disclosure.open; });
    disclosure.append(keyed(el('summary', { text: 'Add profile' }), 'profile-create-disclosure'), body);
    return el('div', { className: 'profile-create-section' }, [disclosure, message]);
  }

  async function submitProfileCreate() {
    if (profileActionBusy() || !state.profilesRoute || activeRoute() !== 'profiles') return;
    const draft = state.profileCreateDraft;
    const request = state.profilesRequest;
    state.profileBusy = 'create';
    state.profileCreateError = null;
    state.profileNotice = null;
    renderKeepingFocus(app, renderRoute);
    let created = null;
    try {
      created = await api('/product/codex/profiles', {
        method: 'POST',
        body: { profile_id: draft.profileId, display_name: draft.displayName },
      });
    } catch (error) {
      state.profileCreateError = describeError(error);
    }
    state.profileBusy = null;
    if (!profilesContextIsCurrent(request)) return;
    if (created) {
      state.profileCreateDraft = { profileId: '', displayName: '' };
      state.profileNotice = {
        profileId: String(created.profile_id),
        tone: 'success',
        text: 'Profile created as disabled, with an empty home. Run the login command in your terminal. Then use Read login file and Check login on the profile.',
        command: String(created.command),
      };
    }
    renderKeepingFocus(app, renderRoute);
    await loadCodexProfiles({ quiet: true });
  }

  function renderProfilesPage() {
    const refresh = state.mode === 'product' ? keyed(button('Refresh profiles', loadCodexProfiles, '', state.profilesLoading), 'profiles-refresh') : null;
    app.append(heading('Accounts', 'Connections',
      'Codex profiles are the only supported connections. Login runs in your terminal, a check makes no model turn, and credit use cannot be enabled here.', refresh));
    if (state.mode !== 'product') {
      app.append(el('article', { className: 'card empty-state' }, [
        el('h2', { text: 'Profiles unavailable' }),
        el('p', { text: state.mode === 'detecting' || state.mode === 'product-loading' ?
          'Checking the local data source.' : 'Profile state is read from Product data. Open the Product view to see it.' }),
        el('a', { className: 'button primary', href: '?mode=product#profiles', text: 'Open Product profiles' }),
      ]));
      return;
    }
    const region = el('section', { 'aria-busy': state.profilesLoading, 'aria-live': 'polite', className: 'profiles-region' });
    if (state.profilesLoading) {
      region.append(el('p', { className: 'inline-message subtle', role: 'status', text: 'Reading profile records...' }));
    } else if (state.profilesError) {
      region.append(el('p', { className: 'inline-message error', role: 'alert', text: state.profilesError }));
    } else if (state.profilesData) {
      const data = state.profilesData;
      if (data.state === 'NOT_CONFIGURED') {
        region.append(el('p', { className: 'inline-message warning', role: 'status', text: 'The provider runtime and profiles root are not configured, so credential state cannot be read.' }));
      }
      region.append(renderProfileCreateForm());
      if (!data.profiles.length) {
        region.append(el('article', { className: 'card empty-state' }, [
          el('h2', { text: 'No Codex profile configured' }),
          el('p', { text: 'The catalog has no Codex profile. Nothing is inferred.' }),
        ]));
      }
      const list = el('div', { className: 'profile-list' });
      data.profiles.forEach(item => list.append(renderProfileCard(item)));
      region.append(list);
      region.append(renderProfileCommands(data.commands));
    }
    app.append(region);
  }

  function profilesContextIsCurrent(request) {
    return request === state.profilesRequest && state.mode === 'product' && state.profilesRoute && activeRoute() === 'profiles';
  }

  // A quiet reload keeps the current cards on screen, so focus and the last action notice survive it.
  async function loadCodexProfiles(options) {
    if (state.mode !== 'product' || !state.profilesRoute || activeRoute() !== 'profiles') return;
    const quiet = Boolean(options && options.quiet === true);
    const request = ++state.profilesRequest;
    if (!quiet) {
      state.profilesData = null;
      state.profilesError = null;
      state.profilesLoading = true;
      renderKeepingFocus(app, renderRoute);
    }
    try {
      const data = validateCodexProfiles(await api('/product/codex/profiles'));
      if (!profilesContextIsCurrent(request)) return;
      state.profilesData = data;
      state.profilesError = null;
    } catch (error) {
      if (!profilesContextIsCurrent(request)) return;
      state.profilesError = error && error.status === 503 ?
        'The profile records are unavailable. No state is inferred.' :
        'The profile status could not be read. No state is inferred.';
    } finally {
      if (profilesContextIsCurrent(request)) {
        state.profilesLoading = false;
        renderKeepingFocus(app, renderRoute);
      }
    }
  }

  // Runs one account operation for one profile. Only one operation runs at a time; the server
  // refuses anything unsafe, and its refusal text is shown next to the profile.
  async function runProfileAction(item, action, requestBody) {
    if (profileActionBusy() || !state.profilesRoute || activeRoute() !== 'profiles') return;
    if (action === 'remove') {
      const confirmed = window.confirm('Remove profile ' + item.profile_id + '? Product dispatch will be permanently disabled. The local auth.json file will be removed when safe. The provider account/session will not be remotely revoked. Continue?');
      if (!confirmed) return;
    }
    const request = state.profilesRequest;
    state.profileBusy = item.profile_id + ':' + action;
    state.profileNotice = null;
    renderKeepingFocus(app, renderRoute);
    let outcome;
    try {
      const result = await api('/product/codex/profiles/' + encodeURIComponent(item.profile_id) + '/' + action,
        { method: 'POST', body: requestBody || {} });
      outcome = describeProfileResult(action, result);
    } catch (error) {
      outcome = { tone: 'error', text: describeError(error) };
    }
    state.profileBusy = null;
    if (!profilesContextIsCurrent(request)) return;
    state.profileNotice = { profileId: item.profile_id, ...outcome };
    renderKeepingFocus(app, renderRoute);
    await loadCodexProfiles({ quiet: true });
  }

  function renderProductOverview() {
    const project = selectedProductProject();
    app.append(heading('Projects', 'Project overview', project ? 'Read-only Task records for ' + project.name + '.' : 'Select an existing Project to inspect its Task records.'));
    const body = el('div', { className: 'runtime-summary' });
    if (project) {
      body.append(el('div', { className: 'revision-line' }, [statusBadge('PRODUCT'), el('span', { text: project.project_id + ' / revision ' + project.config_revision })]));
      body.append(el('p', { text: 'Project details and current Task records are read-only. Task, cancellation and resume requests can be queued from Board. Use Runtime in the sidebar for Start and Stop; controls depend on the Runtime journal and recorded owner state, and commands may be refused. Eligible Tasks can be reviewed after opening the current report; rejection closes the Task as failed.' }));
      body.append(keyed(button('Open Board', () => navigate('tasks'), 'primary', false), 'product-open-tasks'));
    } else {
      body.append(el('p', { className: 'inline-message warning', role: 'status', text: state.productProjects.length ? 'Choose a Project from the selector.' : 'No Project is available.' }));
    }
    app.append(card('Product Project', 'Existing resources', body));
    app.append(el('p', { className: 'inline-message subtle', role: 'status', text: 'Task, cancellation and resume requests can be queued. Current Task records are read-only. Use Runtime in the sidebar for Start and Stop; controls depend on the Runtime journal and recorded owner state, and commands may be refused. Eligible Tasks can be reviewed after opening the current report; rejection closes the Task as failed.' }));
    const reviewDecisionPanel = renderProductReviewDecisionPanel(null);
    if (reviewDecisionPanel) app.append(reviewDecisionPanel);
  }

  function renderProductTasks() {
    app.replaceChildren();
    if (state.productTaskScopeError) {
      app.append(heading('Product workspace', 'Board', 'The Project scope in this link is unavailable.'));
      app.append(el('article', { className: 'card empty-state' }, [
        el('h2', { text: 'Project scope unavailable' }),
        el('p', { className: 'inline-message error', role: 'alert', text: state.productTaskScopeError }),
      ]));
      return;
    }
    const project = selectedProductProject();
    const canAuthor = Boolean(project) && !state.productSubmissionRecord &&
      !state.productSubmissionRecordError && !state.productSubmissionStorageError;
    const authoringVisible = canAuthor && state.productAuthoringOpen;
    const newTicket = keyed(button(authoringVisible ? 'Close New Ticket' : 'New Ticket', () => {
      state.productAuthoringOpen = !state.productAuthoringOpen;
      renderKeepingFocus(app, renderProductTasks);
      if (state.productAuthoringOpen) {
        const title = document.getElementById('productTaskTitle');
        if (title) title.focus();
      }
    }, 'primary product-board-new-ticket', !canAuthor), 'product-new-ticket');
    newTicket.setAttribute('aria-expanded', String(authoringVisible));
    app.append(heading('Product workspace', 'Board', project ? 'Tasks for ' + project.name + '. Counts and search apply to this page.' : 'Choose a Project to view its current Tasks.', newTicket));
    const submissionPanel = renderProductSubmissionPanel(project);
    if (submissionPanel) app.append(submissionPanel);
    const reviewDecisionPanel = renderProductReviewDecisionPanel(null);
    if (reviewDecisionPanel) app.append(reviewDecisionPanel);
    if (!project) {
      app.append(el('article', { className: 'card empty-state' }, [
        el('h2', { text: 'No Project selected' }),
        el('p', { text: state.productProjects.length ? 'Select a Project above.' : 'No Project is available.' }),
      ]));
      return;
    }
    const body = el('div', { className: 'task-list-wrap' });
    const actions = el('div', { className: 'actions product-board-toolbar' });
    const search = keyed(el('input', { type: 'search', id: 'productBoardSearch', 'aria-label': 'Search Task titles and IDs on this page', placeholder: 'Search Task titles and IDs' }), 'product-board-search');
    search.value = state.productBoardSearch;
    actions.append(search);
    actions.append(keyed(button(state.productTasksLoading ? 'Loading page...' : state.productTasksError ? 'Retry page' : 'Refresh Tasks', () => {
      state.productPageFocusKey = 'product-refresh-tasks';
      loadProductTasks();
    }, '', false), 'product-refresh-tasks'));
    const previous = keyed(button('Previous page', () => {
      if (state.productTaskPageIndex <= 0 || state.productTasksLoading) return;
      state.productPageFocusKey = 'product-previous-page';
      state.productTaskPageIndex -= 1;
      state.productTasks = null;
      state.productTasksError = null;
      state.productTaskNextCursor = null;
      loadProductTasks();
    }, '', state.productTaskPageIndex <= 0 || state.productTasksLoading), 'product-previous-page');
    const next = keyed(button('Next page', () => {
      if (!state.productTaskNextCursor || state.productTasksLoading) return;
      state.productPageFocusKey = 'product-next-page';
      state.productTaskPageStarts = state.productTaskPageStarts.slice(0, state.productTaskPageIndex + 1);
      state.productTaskPageStarts.push(state.productTaskNextCursor);
      state.productTaskPageIndex += 1;
      state.productTasks = null;
      state.productTasksError = null;
      state.productTaskNextCursor = null;
      loadProductTasks();
    }, '', !state.productTaskNextCursor || state.productTasksLoading), 'product-next-page');
    actions.append(previous, next, el('span', { className: 'help', text: 'Page ' + (state.productTaskPageIndex + 1) + ' / up to 32 Tasks' }));
    body.append(actions);
    if (state.productTasksLoading) {
      body.append(el('p', { className: 'inline-message pending', role: 'status', text: state.productTasks === null ? 'Loading this bounded Product Task page...' : 'Refreshing this bounded page. Visible rows are from the last successful read.' }));
    } else if (state.productTasksError && state.productTasks === null) {
      body.append(el('p', { className: 'inline-message error', role: 'alert', text: state.productTasksError }));
    } else if (state.productTasksError && state.productTasksStale) {
      body.append(el('p', { className: 'inline-message warning', role: 'status', text: 'The latest page read failed. The visible Task page is stale and must not be treated as current: ' + state.productTasksError }));
    }
    const board = el('div', { className: 'product-board-grid' });
    const renderBoard = () => renderProductBoard(board);
    search.addEventListener('input', () => {
      state.productBoardSearch = search.value;
      renderBoard();
    });
    renderBoard();
    body.append(board);
    app.append(body);
  }

  function productSubmissionDraft(project) {
    const key = project.project_id + '\u0000' + project.config_revision;
    if (!state.productSubmissionDrafts.has(key)) {
      state.productSubmissionDrafts.set(key, { title: '', goal: '', criteria: '', constraints: '' });
    }
    return state.productSubmissionDrafts.get(key);
  }

  function productProjectLabel(projectId, revision) {
    const project = state.productProjects.find(item => item.project_id === projectId);
    return (project ? project.name : projectId) + ' / revision ' + revision;
  }

  function renderProductSubmissionPanel(project) {
    if (state.productSubmissionRecordError) {
      const body = el('div', { className: 'runtime-summary' }, [
        el('p', { className: 'inline-message error', role: 'alert', text: state.productSubmissionRecordError }),
        el('p', { className: 'inline-message warning', role: 'note', text: 'The original request may still be queued. Clearing this saved retry could allow duplicate work.' }),
        button('Discard saved retry state', discardInvalidProductSubmission),
      ]);
      return card('Saved request needs attention', 'Retry protection', body);
    }
    const record = state.productSubmissionRecord;
    if (record && (!project || record.project_id !== project.project_id)) {
      const body = el('div', { className: 'runtime-summary' }, [
        el('p', { className: 'inline-message warning', role: 'status', text: 'A saved request for another Project needs attention. Request details are hidden in this Project view.' }),
      ]);
      const originalProjectAvailable = state.productProjects.some(item => item.project_id === record.project_id);
      if (originalProjectAvailable) {
        body.append(button('Return to original Project', () => {
          selector.value = record.project_id;
          selector.dispatchEvent(new Event('change'));
        }));
      } else {
        body.append(el('p', { className: 'help', text: 'The original Project is unavailable. Retry protection remains active, and new requests are disabled.' }));
      }
      return card('Another Project request needs attention', 'Request details hidden', body);
    }
    if (record && record.status === 'PENDING') {
      const body = el('div', { className: 'runtime-summary' });
      body.append(el('p', { text: 'Project: ' + productProjectLabel(record.project_id, record.project_revision) }));
      body.append(el('p', { className: 'inline-message warning', role: 'status', text: 'No receipt is confirmed yet. The original request may already be queued. Retry sends the exact saved request and ID.' }));
      if (record.parsed_body && record.parsed_body.goal) body.append(el('p', { className: 'product-goal', text: record.parsed_body.goal }));
      if (state.productSubmissionError) body.append(el('p', { className: 'inline-message error', role: 'alert', text: state.productSubmissionError }));
      if (state.productSubmissionStorageError) body.append(el('p', { className: 'inline-message error', role: 'alert', text: state.productSubmissionStorageError }));
      const controls = el('div', { className: 'actions' });
      controls.append(keyed(button(state.productSubmissionInFlight ? 'Sending exact request...' : 'Retry exact request', retryProductSubmission, 'primary', state.productSubmissionInFlight), 'product-submit-retry'));
      controls.append(button('Discard retry', discardPendingProductSubmission, '', state.productSubmissionInFlight));
      body.append(controls);
      body.append(el('p', { className: 'help', text: 'Discarding only removes the local retry record; the original request may remain queued, and a new request could duplicate work.' }));
      return card('Submission awaiting confirmation', 'Exact retry retained', body);
    }
    if (record && record.status === 'CONFIRMED') {
      const receipt = record.receipt;
      const body = el('div', { className: 'runtime-summary' });
      body.append(el('p', { text: 'Project: ' + productProjectLabel(record.project_id, record.project_revision) }));
      body.append(el('div', { className: 'detail-status' }, [productStatusBadge(receipt.delivery_state)]));
      body.append(el('p', { text: receipt.delivery_state === 'QUEUED' ?
        'The request is queued. It may not appear in Tasks until a Task record is created.' :
        'A Task record was created. This receipt does not report whether work is running or finished.' }));
      body.append(el('p', { className: 'help', text: 'Task state: not reported. If Runtime is stopped or stopping, a queued request waits until a later START.' }));
      body.append(el('div', { className: 'fact-row' }, [el('strong', { text: 'Task reference' }), el('span', { text: receipt.task_id })]));
      body.append(el('div', { className: 'fact-row' }, [el('strong', { text: 'Request recorded' }), el('span', { text: receipt.recorded_at })]));
      if (state.productSubmissionStorageError) body.append(el('p', { className: 'inline-message error', role: 'alert', text: state.productSubmissionStorageError }));
      body.append(button('Start another Task request', startAnotherProductSubmission, 'primary', false));
      return card('Queue receipt confirmed', 'Delivery is not execution', body);
    }
    if (state.productSubmissionStorageError) {
      const body = el('div', { className: 'runtime-summary' }, [
        el('p', { className: 'inline-message error', role: 'alert', text: state.productSubmissionStorageError }),
        button('Retry tab storage check', () => {
          restoreProductSubmissionRecord();
          renderProductSubmissionState();
        }),
      ]);
      return card('Task request unavailable', 'Retry protection', body);
    }
    if (!project || !state.productAuthoringOpen) return null;

    const draft = productSubmissionDraft(project);
    const form = el('form', { className: 'product-submit-form' });
    form.addEventListener('submit', event => {
      event.preventDefault();
      draft.goal = goal.control.value;
      draft.title = title.control.value;
      draft.criteria = criteria.control.value;
      draft.constraints = constraints.control.value;
      state.productSubmissionDrafts.set(project.project_id + '\u0000' + project.config_revision, draft);
      submitProductTask(project, title.control, goal.control, criteria.control, constraints.control);
    });
    form.append(el('div', { className: 'eyebrow', text: 'Project revision r' + project.config_revision }));
    form.append(el('p', { className: 'help', text: 'Your request is queued for Runtime. It may not appear in Tasks until a Task record is created. If Runtime is stopped or stopping, delivery waits until it starts again.' }));
    const contextKey = project.project_id + '\u0000' + project.config_revision;
    const context = state.productProjectContext && state.productProjectContext.key === contextKey ? state.productProjectContext : null;
    const contextPanel = el('section', { className: 'preview-pane', 'aria-label': 'Current submission context' });
    if (context && context.loading) contextPanel.setAttribute('aria-busy', 'true');
    contextPanel.append(el('div', { className: 'eyebrow', text: 'Current submission context' }));
    if (context && context.loading) {
      contextPanel.append(el('p', { className: 'help', role: 'status', text: 'Reading the current server-selected snapshot...' }));
    } else if (context && context.error) {
      contextPanel.append(el('p', { className: 'inline-message error', role: 'alert', text: context.error }));
    } else if (context && context.value) {
      const value = context.value;
      contextPanel.append(el('p', { className: 'help', text: value.project_name + ' / revision ' + value.project_revision + ' / snapshot ' + value.snapshot_id }));
      contextPanel.append(el('p', { className: 'inline-message warning', role: 'note', text: value.notice }));
      contextPanel.append(el('p', { className: 'help', text: 'Bound Role: ' + value.role.name + ' (r' + value.role.revision + '). Agent entries are candidates retained in this snapshot; current live eligibility and Runtime selection are not checked here.' }));
      value.instruction_layers.forEach(layer => {
        contextPanel.append(el('h3', { text: layer.name }), el('pre', { className: 'draft-preview', text: layer.text || 'Empty layer.' }));
      });
      value.agent_candidates.forEach(agent => {
        contextPanel.append(el('h3', { text: 'Snapshot Agent candidate: ' + agent.name + ' (r' + agent.revision + ')' }));
        agent.instruction_layers.forEach(layer => {
          contextPanel.append(el('h4', { text: layer.name }), el('pre', { className: 'draft-preview', text: layer.text || 'Empty layer.' }));
        });
      });
    }
    contextPanel.append(keyed(button(context && context.loading ? 'Loading context...' : 'Preview current context', () => loadProductProjectContext(project), '', false), 'product-context-preview'));
    form.append(contextPanel);
    const title = field('Title (optional)', 'productTaskTitle', draft.title, false, 'Optional Board title, up to 120 printable characters on one line.');
    const goal = field('Task goal', 'productTaskGoal', draft.goal, true, 'Describe the work to request.', { maxlength: 5000 });
    const criteria = field('Acceptance criteria', 'productTaskCriteria', draft.criteria, true, 'Enter at least one criterion, one per line. Blank lines are ignored.', { maxlength: 8000 });
    const constraints = field('Constraints (optional)', 'productTaskConstraints', draft.constraints, true, 'Enter one constraint per line. Blank lines are ignored.', { maxlength: 4000 });
    keyed(goal.control, 'product-task-goal');
    keyed(title.control, 'product-task-title');
    keyed(criteria.control, 'product-task-criteria');
    keyed(constraints.control, 'product-task-constraints');
    const message = el('div', { className: 'form-message', id: 'productSubmitMessage', role: 'status', 'aria-live': 'polite' });
    if (state.productSubmissionError) panelMessage(message, state.productSubmissionError, 'error');
    const saveDraft = () => {
      draft.title = title.control.value;
      draft.goal = goal.control.value;
      draft.criteria = criteria.control.value;
      draft.constraints = constraints.control.value;
      state.productSubmissionDrafts.set(project.project_id + '\u0000' + project.config_revision, draft);
    };
    [title.control, goal.control, criteria.control, constraints.control].forEach(control => control.addEventListener('input', saveDraft));
    const submit = el('button', { type: 'submit', className: 'button primary', disabled: state.productSubmissionInFlight, text: state.productSubmissionInFlight ? 'Saving request...' : 'Queue Task request' });
    keyed(submit, 'product-task-submit');
    form.append(title.wrapper, goal.wrapper, criteria.wrapper, constraints.wrapper, el('div', { className: 'actions' }, [submit]), message);
    return card('New Task request', 'Queue only', form);
  }

  async function loadProductProjectContext(project) {
    const key = project.project_id + '\u0000' + project.config_revision;
    if (state.productProjectContext && state.productProjectContext.key === key && state.productProjectContext.loading) return;
    const request = ++state.productProjectContextRequest;
    state.productProjectContext = { key, loading: true, error: null, value: null };
    renderProductSubmissionState();
    try {
      const value = await api('/product/projects/' + encodeURIComponent(project.project_id) + '/context?revision=' + encodeURIComponent(String(project.config_revision)));
      if (request !== state.productProjectContextRequest) return;
      if (state.productProjectId !== project.project_id || activeRoute() !== 'tasks') {
        settleStaleProductProjectContext(request, key);
        return;
      }
      if (!isLoadingProductProjectContext(request, key)) return;
      if (value.project_id !== project.project_id || value.project_revision !== project.config_revision) {
        throw new Error('The Product API returned a different Project revision. Refresh the Project list before queueing a request.');
      }
      state.productProjectContext = { key, loading: false, error: null, value };
    } catch (error) {
      if (request !== state.productProjectContextRequest) return;
      if (state.productProjectId !== project.project_id || activeRoute() !== 'tasks') {
        settleStaleProductProjectContext(request, key);
        return;
      }
      if (!isLoadingProductProjectContext(request, key)) return;
      state.productProjectContext = { key, loading: false, error: describeError(error), value: null };
    }
    renderProductSubmissionState();
  }

  function isLoadingProductProjectContext(request, key) {
    const context = state.productProjectContext;
    return request === state.productProjectContextRequest && Boolean(
      context && context.key === key && context.loading
    );
  }

  function settleStaleProductProjectContext(request, key) {
    if (isLoadingProductProjectContext(request, key)) state.productProjectContext = null;
  }

  function productSubmissionPayload(title, goal, criteria, constraints) {
    if (!goal.trim()) throw new Error('Enter a Task goal.');
    const accepted = criteria.split(/\r?\n/).map(item => item.trim()).filter(Boolean);
    if (!accepted.length) throw new Error('Enter at least one acceptance criterion.');
    if (accepted.length > 500) throw new Error('Use no more than 500 acceptance criteria.');
    const constraintItems = constraints.split(/\r?\n/).map(item => item.trim()).filter(Boolean);
    if (constraintItems.length > 500) throw new Error('Use no more than 500 constraints.');
    const limits = /[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]/;
    if ([goal, ...accepted, ...constraintItems].some(item => limits.test(item))) {
      throw new Error('Remove control characters from the request text.');
    }
    const trimmedTitle = title.trim();
    if (trimmedTitle && !validProductDisplayTitle(trimmedTitle)) {
      throw new Error('Use a printable, single-line title of no more than 120 characters.');
    }
    return { acceptance_criteria: accepted, constraints: constraintItems, goal, display_title: trimmedTitle || null };
  }

  function validProductDisplayTitle(value) {
    if (typeof value !== 'string' || !value || value !== value.trim() || Array.from(value).length > 120) return false;
    return Array.from(value).every(character => character === ' ' || !/[\p{Cc}\p{Cf}\p{Cs}\p{Co}\p{Z}\p{Noncharacter_Code_Point}]/u.test(character));
  }

  function createProductRequestId() {
    if (!window.crypto || typeof window.crypto.getRandomValues !== 'function') {
      throw new Error('Secure request ID generation is unavailable. No request was sent.');
    }
    const bytes = new Uint8Array(16);
    window.crypto.getRandomValues(bytes);
    return 'ui.' + Array.from(bytes, item => item.toString(16).padStart(2, '0')).join('');
  }

  function renderProductSubmissionState() {
    if (state.mode === 'product' && activeRoute() === 'tasks') {
      renderKeepingFocus(app, () => renderProductTasks());
    }
  }

  async function submitProductTask(project, titleInput, goalInput, criteriaInput, constraintsInput) {
    if (state.productSubmissionInFlight || state.productSubmissionRecord ||
        state.productSubmissionRecordError || state.productSubmissionStorageError) return;
    let payload;
    try {
      payload = productSubmissionPayload(titleInput.value, goalInput.value, criteriaInput.value, constraintsInput.value);
    } catch (error) {
      state.productSubmissionError = error.message;
      renderProductSubmissionState();
      return;
    }
    let requestId;
    try {
      requestId = createProductRequestId();
    } catch (error) {
      state.productSubmissionError = error.message;
      renderProductSubmissionState();
      return;
    }
    const body = {
      expected_project_revision: project.config_revision,
      goal: payload.goal,
      acceptance_criteria: payload.acceptance_criteria,
      constraints: payload.constraints,
      client_request_id: requestId,
    };
    if (payload.display_title) body.display_title = payload.display_title;
    const bodyJson = JSON.stringify(body);
    if (bodyJson.length > 20000) {
      state.productSubmissionError = 'This request is too large. Shorten the goal, criteria or constraints before queueing it.';
      renderProductSubmissionState();
      return;
    }
    const record = {
      version: 1,
      status: 'PENDING',
      project_id: project.project_id,
      project_revision: project.config_revision,
      client_request_id: requestId,
      body_json: bodyJson,
    };
    if (!saveProductSubmissionRecord(record)) {
      const failure = state.productSubmissionStorageError || state.productSubmissionError ||
        'The request could not be saved.';
      state.productSubmissionError = failure + ' The request was not sent.';
      renderProductSubmissionState();
      return;
    }
    await sendProductSubmissionRecord(state.productSubmissionRecord);
  }

  async function retryProductSubmission() {
    if (state.productSubmissionInFlight || !state.productSubmissionRecord ||
        state.productSubmissionRecord.status !== 'PENDING') return;
    await sendProductSubmissionRecord(state.productSubmissionRecord);
  }

  async function sendProductSubmissionRecord(record) {
    if (!record || record.status !== 'PENDING' || state.productSubmissionInFlight) return;
    const request = ++state.productSubmissionRequest;
    state.productSubmissionInFlight = true;
    state.productSubmissionError = null;
    renderProductSubmissionState();
    try {
      const response = await api('/product/projects/' + encodeURIComponent(record.project_id) + '/tasks', {
        method: 'POST',
        rawBody: record.body_json,
      });
      const receipt = validateProductReceipt(response, record);
      const confirmed = {
        version: 1,
        status: 'CONFIRMED',
        project_id: record.project_id,
        project_revision: record.project_revision,
        client_request_id: record.client_request_id,
        body_json: record.body_json,
        receipt,
      };
      if (!saveProductSubmissionRecord(confirmed)) {
        state.productSubmissionError = 'A receipt arrived, but tab storage could not confirm it. The exact request and ID remain available here; retry resends the same request.';
      } else {
        state.productSubmissionError = null;
        const delivery = receipt.delivery_state === 'QUEUED' ?
          'The request is queued and may not appear in Tasks yet.' :
          'A Task record was created; execution state is not reported.';
        const sameView = state.mode === 'product' &&
          state.productProjectId === receipt.project_id && activeRoute() === 'tasks';
        setNotice(sameView ?
          'Task request receipt confirmed for the selected Project. ' + delivery :
          'Task request receipt confirmed. Details are hidden because the current view changed.', 'subtle');
      }
    } catch (error) {
      state.productSubmissionError = describeError(error) + ' The exact request and ID remain saved. Retry it or explicitly discard the local retry; the original may still be queued.';
    } finally {
      if (state.productSubmissionRequest === request) {
        state.productSubmissionInFlight = false;
        renderProductSubmissionState();
      }
    }
  }

  function discardPendingProductSubmission() {
    if (state.productSubmissionInFlight) return;
    const accepted = window.confirm('The original request may still be queued. Discarding the local retry allows a new request that could duplicate work. Discard it?');
    if (!accepted) return;
    const record = state.productSubmissionRecord;
    if (record && record.status === 'PENDING' && record.parsed_body) {
      const key = record.project_id + '\u0000' + record.project_revision;
      state.productSubmissionDrafts.set(key, {
        title: record.parsed_body.display_title || '',
        goal: record.parsed_body.goal,
        criteria: record.parsed_body.acceptance_criteria.join('\n'),
        constraints: record.parsed_body.constraints.join('\n'),
      });
    }
    if (!clearProductSubmissionRecord()) {
      renderProductSubmissionState();
      return;
    }
    setNotice('Local retry cleared. The original request may still be queued; a new request could duplicate it.', 'error');
    renderProductSubmissionState();
  }

  function discardInvalidProductSubmission() {
    if (state.productSubmissionInFlight) return;
    const accepted = window.confirm('The saved request could not be validated. Its original may still be queued. Clearing it could allow duplicate work. Clear the local record?');
    if (!accepted || !clearProductSubmissionRecord()) return;
    setNotice('Local retry state cleared. The original request may still be queued; a new request could duplicate it.', 'error');
    renderProductSubmissionState();
  }

  function startAnotherProductSubmission() {
    if (state.productSubmissionInFlight || !state.productSubmissionRecord ||
        state.productSubmissionRecord.status !== 'CONFIRMED') return;
    const record = state.productSubmissionRecord;
    if (!clearProductSubmissionRecord()) {
      renderProductSubmissionState();
      return;
    }
    state.productSubmissionDrafts.set(record.project_id + '\u0000' + record.project_revision, {
      title: '', goal: '', criteria: '', constraints: '',
    });
    state.productAuthoringOpen = true;
    setNotice('The previous queue receipt is retained by the server. A new request will receive a different request ID.', 'subtle');
    renderProductSubmissionState();
  }

  function productCancellationMatchesSelection(record) {
    return Boolean(record && state.mode === 'product' && !state.productTaskScopeError && activeRoute() === 'task-detail' &&
      record.project_id === state.productProjectId && record.task_id === state.selectedSubmission);
  }

  function returnToProductCancellationTask(projectId, taskId) {
    if (state.mode !== 'product' ||
        !state.productProjects.some(item => item.project_id === projectId) ||
        !validOpaqueProductId(taskId)) return;
    navigateToProductTask(projectId, taskId);
  }

  function renderProductCancellationState() {
    if (state.mode === 'product' && activeRoute() === 'task-detail') {
      const target = document.getElementById('productDetailBody');
      if (target) renderKeepingFocus(target, () => renderProductTaskDetailBody(target));
    }
  }

  async function requestProductCancellation(detail) {
    if (state.productCancellationInFlight || state.productCancellationRecord ||
        state.productCancellationRecordError || state.productCancellationStorageError ||
        !productDetailMatchesSelection() || state.productDetail !== detail ||
        state.productDetailInFlight || state.productDetailError ||
        !['PENDING', 'RUNNING', 'WAITING_FOR_QUOTA', 'WAITING_FOR_APPROVAL', 'RECOVERING'].includes(detail.task.state)) return;
    let requestId;
    try {
      requestId = createProductRequestId();
    } catch (error) {
      state.productCancellationError = error.message;
      renderProductCancellationState();
      return;
    }
    const bodyJson = JSON.stringify({ client_request_id: requestId });
    const record = {
      version: 1,
      status: 'PENDING',
      project_id: detail.task.project_id,
      task_id: detail.task.task_id,
      client_request_id: requestId,
      body_json: bodyJson,
    };
    if (!saveProductCancellationRecord(record)) {
      const failure = state.productCancellationStorageError || state.productCancellationError ||
        'The cancellation request could not be saved.';
      state.productCancellationError = failure + ' The request was not sent.';
      renderProductCancellationState();
      return;
    }
    await sendProductCancellationRecord(state.productCancellationRecord);
  }

  async function retryProductCancellation() {
    if (state.productCancellationInFlight || !state.productCancellationRecord ||
        state.productCancellationRecord.status !== 'PENDING') return;
    await sendProductCancellationRecord(state.productCancellationRecord);
  }

  async function sendProductCancellationRecord(record) {
    if (!record || record.status !== 'PENDING' || state.productCancellationInFlight) return;
    const request = ++state.productCancellationRequest;
    state.productCancellationInFlight = true;
    state.productCancellationError = null;
    renderProductCancellationState();
    try {
      const response = await api('/product/projects/' + encodeURIComponent(record.project_id) +
        '/tasks/' + encodeURIComponent(record.task_id) + '/cancel', {
          method: 'POST',
          rawBody: record.body_json,
        });
      const receipt = validateProductCancellationReceipt(response, record);
      const confirmed = {
        version: 1,
        status: 'CONFIRMED',
        project_id: record.project_id,
        task_id: record.task_id,
        client_request_id: record.client_request_id,
        body_json: record.body_json,
        receipt,
      };
      if (!saveProductCancellationRecord(confirmed)) {
        state.productCancellationError = 'A cancellation receipt arrived, but tab storage could not confirm it. The exact request and ID remain available here; retry resends the same request.';
      } else {
        state.productCancellationError = null;
        const sameContext = productCancellationMatchesSelection(receipt);
        setNotice(sameContext ?
          'Cancellation request recorded for the selected Task. This confirms intent only.' :
          'A cancellation request receipt was recorded. Details are hidden because the current view changed.', 'subtle');
        if (sameContext) await loadProductTaskDetail();
      }
    } catch (error) {
      state.productCancellationError = describeError(error) + ' The outcome may be unknown. The exact request and ID remain saved for retry.';
    } finally {
      if (state.productCancellationRequest === request) {
        state.productCancellationInFlight = false;
        renderProductCancellationState();
      }
    }
  }

  function discardPendingProductCancellation() {
    if (state.productCancellationInFlight) return;
    const accepted = window.confirm('The original cancellation request may already be retained. Discarding removes only this tab retry record; it does not withdraw the original request. Continue?');
    if (!accepted || !clearProductCancellationRecord()) return;
    setNotice('Local cancellation retry cleared. The original request may still be retained.', 'error');
    renderProductCancellationState();
  }

  function discardInvalidProductCancellation() {
    if (state.productCancellationInFlight) return;
    const accepted = window.confirm('The saved cancellation request could not be validated. Its original may still be retained. Clearing local data does not withdraw it. Clear the local record?');
    if (!accepted || !clearProductCancellationRecord()) return;
    renderProductCancellationState();
  }

  function closeProductCancellationReceipt() {
    if (state.productCancellationInFlight) return;
    const accepted = window.confirm('The server retains the accepted cancellation request. Closing this receipt does not remove it. Another request could add duplicate intent. Close the local receipt?');
    if (!accepted || !clearProductCancellationRecord()) return;
    renderProductCancellationState();
  }

  function productResumeMatchesSelection(record) {
    return Boolean(record && state.mode === 'product' && !state.productTaskScopeError && activeRoute() === 'task-detail' &&
      record.project_id === state.productProjectId && record.task_id === state.selectedSubmission);
  }

  function returnToProductResumeTask(projectId, taskId) {
    if (state.mode !== 'product' ||
        !state.productProjects.some(item => item.project_id === projectId) ||
        !validOpaqueProductId(taskId)) return;
    navigateToProductTask(projectId, taskId);
  }

  function renderProductResumeState() {
    if (state.mode === 'product' && activeRoute() === 'task-detail') {
      const target = document.getElementById('productDetailBody');
      if (target) renderKeepingFocus(target, () => renderProductTaskDetailBody(target));
    }
  }

  async function requestProductResume(detail) {
    if (state.productResumeInFlight || state.productResumeRecord || state.productResumeRecordError ||
        state.productResumeStorageError || !productDetailMatchesSelection() ||
        state.productDetail !== detail || state.productDetailInFlight || state.productDetailError ||
        !['PENDING', 'RUNNING', 'WAITING_FOR_QUOTA', 'RECOVERING'].includes(detail.task.state)) return;
    let requestId;
    try {
      requestId = createProductRequestId();
    } catch (error) {
      state.productResumeError = error.message;
      renderProductResumeState();
      return;
    }
    const bodyJson = JSON.stringify({ client_request_id: requestId });
    const record = {
      version: 1,
      status: 'PENDING',
      project_id: detail.task.project_id,
      task_id: detail.task.task_id,
      client_request_id: requestId,
      body_json: bodyJson,
    };
    if (!saveProductResumeRecord(record)) {
      const failure = state.productResumeStorageError || state.productResumeError ||
        'The resume request could not be saved.';
      state.productResumeError = failure + ' The request was not sent.';
      renderProductResumeState();
      return;
    }
    await sendProductResumeRecord(state.productResumeRecord);
  }

  async function retryProductResume() {
    const record = state.productResumeRecord;
    if (state.productResumeInFlight || !record ||
        !(record.status === 'PENDING' ||
          (record.status === 'CONFIRMED' && record.receipt.delivery_state === 'QUEUED'))) return;
    await sendProductResumeRecord(record);
  }

  async function sendProductResumeRecord(record) {
    if (!record || state.productResumeInFlight ||
        !(record.status === 'PENDING' ||
          (record.status === 'CONFIRMED' && record.receipt.delivery_state === 'QUEUED'))) return;
    const request = ++state.productResumeRequest;
    state.productResumeInFlight = true;
    state.productResumeError = null;
    renderProductResumeState();
    try {
      const response = await api('/product/projects/' + encodeURIComponent(record.project_id) +
        '/tasks/' + encodeURIComponent(record.task_id) + '/resume', {
          method: 'POST',
          rawBody: record.body_json,
        });
      const receipt = validateProductResumeReceipt(response, record);
      const confirmed = {
        version: 1,
        status: 'CONFIRMED',
        project_id: record.project_id,
        task_id: record.task_id,
        client_request_id: record.client_request_id,
        body_json: record.body_json,
        receipt,
      };
      if (!saveProductResumeRecord(confirmed)) {
        // Keep the validated receipt authoritative for this page even if storage failed.
        // A reload can still replay only the already-saved request ID.
        state.productResumeRecord = confirmed;
        state.productResumeError = 'A resume receipt arrived, but tab storage could not confirm it. The exact request and ID remain available for recovery.';
      } else {
        state.productResumeError = null;
        const sameContext = productResumeMatchesSelection(receipt);
        setNotice(sameContext ?
          'Resume request receipt confirmed for the selected Task. Task state remains separate.' :
          'A resume request receipt was recorded. Details are hidden because the current view changed.', 'subtle');
        if (sameContext) await loadProductTaskDetail();
      }
    } catch (error) {
      state.productResumeError = describeError(error) +
        ' The exact request and ID remain saved. Only a pending request or a confirmed queued request can be replayed.';
    } finally {
      if (state.productResumeRequest === request) {
        state.productResumeInFlight = false;
        renderProductResumeState();
      }
    }
  }

  function discardPendingProductResume() {
    if (state.productResumeInFlight) return;
    const accepted = window.confirm('The original resume request may already be queued or delivered. Discarding removes only this tab retry record; it does not withdraw the original request. A new request could repeat work. Continue?');
    if (!accepted || !clearProductResumeRecord()) return;
    setNotice('Local resume retry cleared. The original request may still be retained.', 'error');
    renderProductResumeState();
  }

  function discardInvalidProductResume() {
    if (state.productResumeInFlight) return;
    const accepted = window.confirm('The saved resume request could not be validated. Its original may still be retained. Clearing local data does not withdraw it and another request could repeat work. Clear the local record?');
    if (!accepted || !clearProductResumeRecord()) return;
    renderProductResumeState();
  }

  function closeProductResumeReceipt() {
    const record = state.productResumeRecord;
    if (state.productResumeInFlight || !record || record.status !== 'CONFIRMED' ||
        record.receipt.delivery_state !== 'DELIVERED') return;
    const accepted = window.confirm('The server retains this delivered resume request. Closing the local receipt does not change it. A later explicit request gets a new ID and may repeat work. Continue?');
    if (!accepted || !clearProductResumeRecord()) return;
    renderProductResumeState();
  }

  function renderProductBoard(target) {
    target.replaceChildren();
    if (!Array.isArray(state.productTasks)) return;
    const lanes = [
      { key: 'pending', label: 'Pending', states: ['PENDING', 'WAITING_FOR_QUOTA'] },
      { key: 'progress', label: 'In Progress', states: ['RUNNING'] },
      { key: 'attention', label: 'Needs Attention', states: ['WAITING_FOR_APPROVAL', 'RECOVERING'] },
      { key: 'closed', label: 'Closed', states: ['COMPLETED', 'FAILED', 'CANCELLED'] },
    ];
    const known = new Set(lanes.flatMap(lane => lane.states));
    if (state.productTasks.some(task => !known.has(task.task_state))) {
      lanes.push({ key: 'other', label: 'Other states', states: [] });
    }
    const query = state.productBoardSearch.trim().toLowerCase();
    const visible = state.productTasks.filter(task => task.task_id.toLowerCase().includes(query) ||
      (validProductDisplayTitle(task.display_title) && task.display_title.toLowerCase().includes(query)));
    if (!state.productTasks.length || !visible.length) {
      target.append(el('p', { className: 'product-board-empty', role: 'status', text: !state.productTasks.length ?
        'No Tasks on this page. Queued requests without a Task are not listed yet.' :
        'No Task titles or IDs match this search on the current page.' }));
    }
    lanes.forEach(lane => {
      const tasks = visible.filter(task => lane.key === 'other' ? !known.has(task.task_state) : lane.states.includes(task.task_state));
      const column = el('section', { className: 'product-board-column', 'data-lane': lane.key });
      const header = el('div', { className: 'product-board-column-header' });
      header.append(el('h2', { text: lane.label }), el('span', { className: 'product-board-count', 'aria-label': tasks.length + ' Tasks on this page', text: String(tasks.length) }));
      const cards = el('div', { className: 'product-board-cards' });
      if (!tasks.length) cards.append(el('p', { className: 'product-board-empty', text: 'No matching Tasks' }));
      tasks.forEach(task => cards.append(productTaskRow(task, state.productTasksStale)));
      column.append(header, cards);
      target.append(column);
    });
  }

  function productTaskRow(task, stale) {
    const attributes = { className: 'product-board-card' };
    if (!stale) attributes.href = '#' + productTaskRoute(task.project_id, task.task_id);
    const item = keyed(el(stale ? 'article' : 'a', attributes), 'product-open:' + task.task_id);
    const badge = task.task_state === 'PENDING' ? statusBadge(task.task_state) : productStatusBadge(task.task_state);
    if (validProductDisplayTitle(task.display_title)) {
      item.append(el('strong', { className: 'product-board-title', text: task.display_title }));
    }
    item.append(el('strong', { className: 'product-board-ticket-id', text: task.task_id }), badge);
    const updated = Date.parse(task.updated_at);
    if (Number.isFinite(updated)) {
      item.append(el('time', {
        className: 'product-board-card-meta',
        datetime: task.updated_at,
        title: task.updated_at,
        text: 'Updated ' + new Date(updated).toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' }),
      }));
    }
    return item;
  }

  function renderProductTaskDetail() {
    const project = selectedProductProject();
    const taskId = state.selectedSubmission;
    if (state.productTaskScopeError) {
      app.append(heading('Board / Details', 'Task details', 'The Project or Task in this link is unavailable.', keyed(button('Back to Board', () => navigate('tasks')), 'product-back-tasks')));
      app.append(el('article', { className: 'card empty-state' }, [
        el('h2', { text: 'Task link unavailable' }),
        el('p', { className: 'inline-message error', role: 'alert', text: state.productTaskScopeError }),
      ]));
      return;
    }
    app.append(heading('Board / Details', 'Task details', project && taskId ? 'Inspect the Task, its Run, and published results.' : 'Choose a Task from the current Project page.', keyed(button('Back to Board', () => navigate('tasks'), '', !project), 'product-back-tasks')));
    if (!project || !taskId) {
      const cancellationPanel = renderProductCancellationPanel(null);
      if (cancellationPanel) app.append(cancellationPanel);
      const resumePanel = renderProductResumePanel(null);
      if (resumePanel) app.append(resumePanel);
      const reviewDecisionPanel = renderProductReviewDecisionPanel(null);
      if (reviewDecisionPanel) app.append(reviewDecisionPanel);
      app.append(el('article', { className: 'card empty-state' }, [
        el('h2', { text: 'No Task selected' }),
        el('p', { text: 'Open a card from the selected Project Board.' }),
        button('Back to Board', () => navigate('tasks'), '', !project),
      ]));
      return;
    }
    const body = el('div', { id: 'productDetailBody' });
    app.append(body);
    renderProductTaskDetailBody(body);
  }

  function renderProductTaskDetailBody(target) {
    target.replaceChildren();
    const detail = productDetailMatchesSelection() ? state.productDetail : null;
    const cancellationPanel = renderProductCancellationPanel(detail);
    const resumePanel = renderProductResumePanel(detail);
    const reportPanel = renderProductReviewReportPanel(detail);
    const reviewDecisionPanel = renderProductReviewDecisionPanel(detail);
    if (!detail) {
      if (cancellationPanel) target.append(cancellationPanel);
      if (resumePanel) target.append(resumePanel);
      if (reportPanel) target.append(reportPanel);
      if (reviewDecisionPanel) target.append(reviewDecisionPanel);
      if (state.productDetailError) {
        target.append(el('article', { className: 'card empty-state' }, [
          el('h2', { text: 'Task details unavailable' }),
          el('p', { className: 'inline-message error', role: 'alert', text: state.productDetailError }),
          keyed(button('Retry Task detail', loadProductTaskDetail, '', state.productDetailInFlight), 'product-retry-detail'),
        ]));
      } else {
        target.append(el('article', { className: 'card' }, [el('p', { className: 'inline-message pending', role: 'status', text: 'Loading Task details...' })]));
      }
      return;
    }
    const task = detail.task;
    const overviewHeading = el('h2', { id: 'product-detail-overview', tabindex: '-1', text: 'Overview' });
    const executionHeading = el('h2', { id: 'product-detail-execution', tabindex: '-1', text: 'Recorded execution' });
    const resultsHeading = el('h2', { id: 'product-detail-results', tabindex: '-1', text: 'Results and review' });
    const requestsHeading = el('h2', { id: 'product-detail-requests', tabindex: '-1', text: 'Task requests' });
    const jumpTo = heading => {
      heading.scrollIntoView({ block: 'start' });
      heading.focus({ preventScroll: true });
    };
    const navigation = el('nav', { className: 'product-detail-navigation', 'aria-label': 'Task detail sections' }, [
      keyed(button('Overview', () => jumpTo(overviewHeading)), 'product-detail-jump-overview'),
      keyed(button('Recorded execution', () => jumpTo(executionHeading)), 'product-detail-jump-execution'),
      keyed(button('Results and review', () => jumpTo(resultsHeading), task.state === 'WAITING_FOR_APPROVAL' ? 'primary' : ''), 'product-detail-jump-results'),
      keyed(button('Task requests', () => jumpTo(requestsHeading)), 'product-detail-jump-requests'),
    ]);
    const identity = el('div', { className: 'product-detail-identity' }, [
      el('div', { className: 'detail-status' }, [el('strong', { text: 'Task state' }), productStatusBadge(task.state)]),
      el('p', {}, [el('strong', { text: 'Project: ' }), selectedProductProject().name]),
      el('p', {}, [el('strong', { text: 'Task reference: ' }), el('code', { text: task.task_id })]),
    ]);
    if (validProductDisplayTitle(task.display_title)) {
      identity.insertBefore(el('p', { className: 'product-detail-title', text: task.display_title }), identity.firstChild);
    }
    target.append(el('div', { className: 'card product-detail-header' }, [identity, navigation]));

    const goal = el('div', { className: 'product-detail-copy' }, [el('p', { className: 'product-goal', text: task.goal })]);
    if (task.constraints.length) {
      goal.append(el('h3', { text: 'Constraints' }));
      task.constraints.forEach(item => goal.append(el('p', { text: item })));
    }
    const criteria = el('div', { className: 'criteria-list' });
    task.acceptance_criteria.forEach((criterion, index) => criteria.append(el('div', { className: 'criterion' }, [el('strong', { text: 'Criterion ' + (index + 1) }), el('span', { text: criterion })])));
    if (!task.acceptance_criteria.length) criteria.append(el('p', { className: 'help', text: 'No acceptance criteria specified.' }));

    const taskFacts = el('div', { className: 'fact-list' });
    [['Created', task.created_at], ['Updated', task.updated_at], ['Finished', task.finished_at || 'Not finished']].forEach(([label, value]) => taskFacts.append(el('div', { className: 'fact-row' }, [el('strong', { text: label }), el('span', { text: value })])));
    const run = detail.current_run;
    const runBody = el('div', { className: 'fact-list' });
    if (run) {
      runBody.append(el('div', { className: 'detail-status' }, [el('strong', { text: 'State' }), productStatusBadge(run.state)]));
      if (task.state === 'WAITING_FOR_APPROVAL' && run.state === 'RUNNING') {
        runBody.append(el('p', { className: 'help', text: 'The Run stays open until you approve or reject the result below.' }));
      }
      [['Run reference', run.run_id], ['Created', run.created_at], ['Updated', run.updated_at], ['Finished', run.finished_at || 'Not finished']].forEach(([label, value]) => runBody.append(el('div', { className: 'fact-row' }, [el('strong', { text: label }), el('span', { text: value })])));
    } else {
      runBody.append(el('p', { className: 'help', text: 'No current Run is retained for this Task.' }));
    }
    target.append(el('section', { className: 'product-detail-section', 'aria-labelledby': 'product-detail-overview' }, [
      overviewHeading,
      el('div', { className: 'product-detail-overview' }, [
        card('Goal', 'Task request', goal),
        card('Acceptance criteria', task.acceptance_criteria.length + ' criteria', criteria),
        card('Current Run', 'Run summary', runBody),
        card('Task dates', 'Recorded timestamps', taskFacts),
      ]),
    ]));

    target.append(renderProductRecordedExecution(detail, executionHeading));

    const artifacts = el('div', { className: 'fact-list' });
    artifacts.append(el('p', { className: 'inline-message warning', role: 'note', text: 'Metadata alone does not verify artifact bytes. The server checks recorded size and SHA-256 before sending a download.' }));
    if (detail.artifact_metadata_error) {
      artifacts.append(el('p', { className: 'inline-message warning', role: 'status', text: detail.artifact_metadata_error }));
    }
    if (detail.artifacts.length) {
      detail.artifacts.forEach((artifact, index) => {
        const item = el('article', { className: 'task-row' });
        const label = artifact.category ? productArtifactLabel(artifact.category) : 'Artifact metadata unavailable';
        item.append(el('div', { className: 'task-row-summary' }, [el('strong', { text: label }), ...(artifact.category ? [productStatusBadge(artifact.category)] : [])]));
        if (artifact.artifact_id) item.append(el('div', { className: 'fact-row' }, [el('strong', { text: 'Artifact ID' }), el('code', { text: artifact.artifact_id })]));
        if (artifact.sha256) item.append(el('div', { className: 'fact-row' }, [el('strong', { text: 'Recorded SHA-256' }), el('code', { text: artifact.sha256 })]));
        if (artifact.run_id) item.append(el('div', { className: 'fact-row' }, [el('strong', { text: 'Run reference' }), el('code', { text: artifact.run_id })]));
        if (artifact.metadata_valid) {
          [['Size', artifact.byte_count + ' bytes'], ['File type', artifact.media_type || 'Unspecified'], ['Added', artifact.created_at]].forEach(([fact, value]) => item.append(el('div', { className: 'fact-row' }, [el('strong', { text: fact }), el('span', { text: value })])));
        }
        if (artifact.download_allowed) {
          const link = el('a', {
            className: 'button',
            href: productArtifactDownloadUrl(task, artifact),
            target: '_blank',
            rel: 'noopener noreferrer',
            text: 'Download verified bytes',
          });
          link.setAttribute('aria-label', 'Download verified bytes for ' + label.toLowerCase() + ' ' + artifact.artifact_id);
          item.append(keyed(link, 'product-artifact-download:' + artifact.artifact_id + ':' + artifact.run_id));
        } else {
          const reason = artifact.download_error || artifact.metadata_error || 'Artifact metadata is invalid; download is unavailable.';
          const reasonId = 'product-artifact-unavailable:' + index;
          const disabled = button('Download unavailable', () => {}, '', true);
          disabled.setAttribute('aria-describedby', reasonId);
          item.append(disabled, el('p', { id: reasonId, className: 'help', text: reason }));
        }
        artifacts.append(item);
      });
    } else {
      artifacts.append(el('p', { className: 'help', text: 'No Task-declared artifact metadata is available.' }));
    }
    const results = el('section', { className: 'product-detail-section', 'aria-labelledby': 'product-detail-results' }, [resultsHeading]);
    if (reportPanel) results.append(reportPanel);
    if (reviewDecisionPanel) results.append(reviewDecisionPanel);
    const verdicts = renderProductReviewerVerdicts(task, detail.artifacts);
    if (verdicts) results.append(verdicts);
    results.append(card('Declared artifact metadata', 'Byte check on download', artifacts));
    target.append(results);
    const requests = el('section', { className: 'product-detail-section product-detail-requests', 'aria-labelledby': 'product-detail-requests' }, [
      requestsHeading,
      el('p', { className: 'help', text: 'Cancellation and resume receipts describe requests, not Task state.' }),
    ]);
    if (cancellationPanel) requests.append(cancellationPanel);
    if (resumePanel) requests.append(resumePanel);
    target.append(requests);
  }

  function validProductRunProgress(progress, run) {
    const optionalName = value => value === null ||
      (typeof value === 'string' && value.length <= 128 && value.trim().length > 0);
    const count = value => Number.isSafeInteger(value) && value >= 0;
    const optionalTimestamp = value => value === null || productRuntimeTimestamp(value) !== null;
    const states = ['PENDING', 'RUNNING', 'WAITING_FOR_QUOTA', 'WAITING_FOR_APPROVAL', 'RECOVERING', 'COMPLETED', 'FAILED', 'CANCELLED'];
    const outcomes = ['PENDING', 'RUNNING', 'SUCCEEDED', 'FAILED', 'CANCELLED', 'UNKNOWN'];
    if (!isPlainProductObject(progress) || !isPlainProductObject(run) || !validOpaqueProductId(run.run_id) || progress.run_id !== run.run_id ||
        !Number.isSafeInteger(run.storage_revision) || run.storage_revision <= 0 ||
        progress.storage_revision !== run.storage_revision || !count(progress.step_count) ||
        !Array.isArray(progress.steps) || progress.steps.length !== Math.min(progress.step_count, 32)) return false;
    const stepIds = new Set();
    return progress.steps.every(step => {
      if (!isPlainProductObject(step) || !validOpaqueProductId(step.step_id) || stepIds.has(step.step_id) || !states.includes(step.state) ||
          ![null, 'QUOTA', 'LIMIT_REACHED'].includes(step.end_reason) || !optionalName(step.role) ||
          !optionalName(step.agent) || productRuntimeTimestamp(step.updated_at) === null || !count(step.attempt_count) ||
          !Array.isArray(step.attempts) || step.attempts.length !== Math.min(step.attempt_count, 8)) return false;
      stepIds.add(step.step_id);
      let previous = 0;
      return step.attempts.every(attempt => {
        if (!isPlainProductObject(attempt) || !Number.isSafeInteger(attempt.attempt_number) || attempt.attempt_number <= previous ||
            (attempt.attempt_id !== undefined && !validOpaqueProductId(attempt.attempt_id)) ||
            !outcomes.includes(attempt.outcome) || !validOpaqueProductId(attempt.provider_id) ||
            !validOpaqueProductId(attempt.profile_id) ||
            !optionalTimestamp(attempt.started_at) || !optionalTimestamp(attempt.finished_at)) return false;
        previous = attempt.attempt_number;
        return true;
      });
    });
  }

  function renderProductRecordedExecution(detail, heading) {
    const section = el('section', { className: 'product-detail-section', 'aria-labelledby': 'product-detail-execution' }, [heading]);
    const body = el('div', { className: 'product-execution-list' });
    const progress = detail.current_run_progress;
    if (!detail.current_run) {
      body.append(el('p', { className: 'help', text: 'No current Run is retained for this Task.' }));
    } else if (!validProductRunProgress(progress, detail.current_run)) {
      body.append(el('p', { className: 'help', text: 'Recorded execution for the current Run is unavailable.' }));
    } else if (!progress.steps.length) {
      body.append(el('p', { className: 'help', text: 'No Steps are recorded for the current Run.' }));
    } else {
      if (progress.step_count > progress.steps.length) body.append(el('p', { className: 'help', text: 'Showing the most recent ' + progress.steps.length + ' of ' + progress.step_count + ' Steps.' }));
      const steps = el('ol', { className: 'product-execution-steps' });
      progress.steps.forEach(step => {
        const item = el('li', { className: 'product-execution-step' });
        item.append(el('div', { className: 'task-row-summary' }, [el('strong', { text: 'Step ' + step.step_id }), productStatusBadge(step.state)]));
        const facts = el('div', { className: 'fact-list' });
        const rows = [['Role', step.role || 'Not recorded'], ['Agent', step.agent || 'Not recorded'], ['Updated', step.updated_at]];
        if (step.end_reason) rows.push(['End reason', step.end_reason.replaceAll('_', ' ')]);
        rows.forEach(([label, value]) => facts.append(el('div', { className: 'fact-row' }, [el('strong', { text: label }), el('span', { text: value })])));
        item.append(facts);
        if (!step.attempts.length) item.append(el('p', { className: 'help', text: 'No Attempts recorded for this Step.' }));
        else {
          if (step.attempt_count > step.attempts.length) item.append(el('p', { className: 'help', text: 'Showing the most recent ' + step.attempts.length + ' of ' + step.attempt_count + ' Attempts.' }));
          const attempts = el('ol', { className: 'product-execution-attempts' });
          step.attempts.forEach(attempt => {
            const attemptItem = el('li', { className: 'product-execution-attempt' });
            attemptItem.append(el('div', { className: 'task-row-summary' }, [el('strong', { text: 'Attempt ' + attempt.attempt_number }), statusBadge(attempt.outcome)]));
            const attemptFacts = el('div', { className: 'fact-list' });
            const fields = [['Assigned provider', attempt.provider_id], ['Assigned profile', attempt.profile_id]];
            if (attempt.attempt_id) fields.unshift(['Attempt ID', attempt.attempt_id]);
            if (attempt.started_at) fields.push(['Started', attempt.started_at]);
            if (attempt.finished_at) fields.push(['Finished', attempt.finished_at]);
            fields.forEach(([label, value]) => attemptFacts.append(el('div', { className: 'fact-row' }, [el('strong', { text: label }), el('span', { text: value })])));
            attemptItem.append(attemptFacts);
            if (detail.task.state === 'RECOVERING' && attempt.outcome === 'UNKNOWN') {
              attemptItem.append(el('p', { className: 'help', text: 'Reconciliation records FAILED while effects remain UNKNOWN. Stop the Product Runtime first; this does not establish that retrying is safe.' }));
              if (attempt.attempt_id) {
                const reason = field('Reason for reconciliation', 'reconcile-' + attempt.attempt_id, '', true, 'Explain your decision.', { maxlength: 1024 });
                const feedback = el('p', { className: 'help', role: 'status', 'aria-live': 'polite' });
                const action = button('Reconcile Attempt', async () => {
                  if (!reason.control.value.trim()) { feedback.textContent = 'Enter a reason before reconciling.'; reason.control.focus(); return; }
                  if (!productDetailMatchesSelection() || state.productDetail !== detail || state.productDetailInFlight || state.productDetailError) {
                    feedback.textContent = 'Task details changed. Refresh before deciding.'; return;
                  }
                  if (!window.confirm('Record this UNKNOWN Attempt as FAILED? Its effects remain UNKNOWN. The Task stays in recovery.')) return;
                  action.disabled = true;
                  feedback.textContent = 'Recording decision...';
                  try {
                    const result = await api('/product/projects/' + encodeURIComponent(detail.task.project_id) +
                      '/tasks/' + encodeURIComponent(detail.task.task_id) + '/attempts/' + encodeURIComponent(attempt.attempt_id) + '/reconcile',
                    { method: 'POST', body: { run_id: detail.current_run.run_id, reason: reason.control.value } });
                    if (!result || result.attempt_id !== attempt.attempt_id || result.outcome !== 'FAILED' || result.effects !== 'UNKNOWN') throw new Error('The decision outcome is unresolved. Refresh Task details.');
                    if (productDetailMatchesSelection() && state.productDetail === detail) {
                      setNotice('Attempt reconciled as FAILED. Effects remain UNKNOWN; the Task remains in recovery.', 'subtle');
                      await loadProductTaskDetail();
                    }
                  } catch (error) {
                    feedback.textContent = (error.message || 'The decision outcome is unresolved.') + ' Refresh Task details before another decision.';
                    action.disabled = true;
                  }
                });
                attemptItem.append(reason.wrapper, action, feedback);
              } else {
                attemptItem.append(el('p', { className: 'help', text: 'The Attempt ID is unavailable; reconciliation cannot be requested here.' }));
              }
            }
            attempts.append(attemptItem);
          });
          item.append(attempts);
        }
        steps.append(item);
      });
      body.append(steps);
    }
    section.append(card('Steps and Attempts', 'Current Run', body));
    return section;
  }

  function productArtifactDownloadUrl(task, artifact) {
    return '/api/v1/product/projects/' + encodeURIComponent(task.project_id) +
      '/tasks/' + encodeURIComponent(task.task_id) + '/artifacts/' + encodeURIComponent(artifact.artifact_id);
  }

  function renderProductReviewerVerdicts(task, artifacts) {
    const entries = artifacts.flatMap(artifact => {
      if (!artifact.download_allowed) return [];
      const match = /^artifact\.reviewer_(report|diagnostic)\.(.+)$/.exec(artifact.artifact_id);
      if (!match) return [];
      const round = /^[1-9]\d*$/.test(match[2]) ? Number(match[2]) : NaN;
      return [{ artifact, diagnostic: match[1] === 'diagnostic', round: Number.isSafeInteger(round) ? round : Infinity }];
    }).sort((left, right) => left.round - right.round);
    if (!entries.length) return null;

    const body = el('div', { className: 'fact-list' });
    entries.forEach(({ artifact, diagnostic, round }) => {
      const label = diagnostic ? 'Invalid report diagnostic' : 'Reviewer report';
      const title = Number.isFinite(round) ? 'Round ' + round + ' - ' + label : artifact.artifact_id;
      const result = el('div', { className: 'fact-list' });
      const status = el('p', { className: 'help', role: 'status' });
      const show = keyed(button('Show verdict', async () => {
        if (show.getAttribute('aria-disabled') === 'true') return;
        show.setAttribute('aria-disabled', 'true');
        status.textContent = 'Loading verdict...';
        result.replaceChildren();
        try {
          const report = await readProductReviewerArtifact(task, artifact);
          result.append(renderProductReviewerDocument(report, diagnostic));
          status.textContent = diagnostic ? 'Diagnostic loaded.' : 'Verdict loaded.';
        } catch (error) {
          status.textContent = '';
          result.append(el('p', { className: 'inline-message error', role: 'alert', text: error.message }));
        } finally {
          show.removeAttribute('aria-disabled');
        }
      }), 'product-reviewer-verdict:' + artifact.artifact_id + ':' + artifact.run_id);
      show.setAttribute('aria-label', 'Show verdict for ' + title);
      body.append(el('article', { className: 'task-row' }, [
        el('h3', { text: title }), show, status, result,
      ]));
    });
    return card('Reviewer/Tester verdicts', 'Review rounds', body);
  }

  async function readProductReviewerArtifact(task, artifact) {
    const limit = Math.min(artifact.byte_count, 1_048_576);
    const controller = new AbortController();
    const timeout = window.setTimeout(() => controller.abort(), requestTimeout);
    try {
      const response = await fetch(productArtifactDownloadUrl(task, artifact), {
        cache: 'no-store',
        signal: controller.signal,
      });
      if (!response.ok) throw new Error('The verdict download returned HTTP ' + response.status + '.');
      const tooLarge = 'The verdict download exceeds the recorded size or 1 MiB.';
      if (Number(response.headers.get('Content-Length')) > limit) throw new Error(tooLarge);
      if (!response.body) throw new Error('The verdict download has no response body.');

      const reader = response.body.getReader();
      const bytes = new Uint8Array(limit);
      let size = 0;
      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        if (value.byteLength > limit - size) throw new Error(tooLarge);
        bytes.set(value, size);
        size += value.byteLength;
      }
      try {
        return JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(bytes.subarray(0, size)));
      } catch (error) {
        throw new Error('The verdict download is not valid JSON.');
      }
    } catch (error) {
      if (controller.signal.aborted) throw new Error('The verdict download timed out.');
      throw error;
    } finally {
      window.clearTimeout(timeout);
      controller.abort();
    }
  }

  function renderProductReviewerDocument(report, diagnostic) {
    const kind = diagnostic ? 'REVIEWER_INVALID_REPORT' : 'REVIEWER_ROLE_REPORT';
    if (!isPlainProductObject(report) || report.document_kind !== kind) {
      throw new Error('The verdict download has an unexpected document kind.');
    }
    const invalid = 'The verdict document has invalid fields.';
    if (!Number.isSafeInteger(report.round_number) || report.round_number < 1) throw new Error(invalid);

    const facts = el('div', { className: 'fact-list' });
    const fact = (label, value) => el('div', { className: 'fact-row' }, [
      el('strong', { text: label }), el('span', { text: value }),
    ]);
    facts.append(fact('Round', report.round_number));
    if (diagnostic) {
      if (![report.reason, report.detail, report.output_excerpt].every(value => typeof value === 'string')) {
        throw new Error(invalid);
      }
      facts.append(fact('Reason', report.reason), fact('Detail', report.detail),
        el('h4', { text: 'Output excerpt' }),
        el('pre', { className: 'result-text' }, [el('code', { text: report.output_excerpt })]));
      return facts;
    }

    if (!['APPROVE', 'REJECT'].includes(report.verdict)) throw new Error(invalid);
    facts.append(el('div', { className: 'fact-row' }, [
      el('span', { text: 'Verdict' }), el('strong', { text: report.verdict }),
    ]));
    const sections = [
      ['Findings', report.findings, [['severity', 'Severity'], ['criterion', 'Criterion'], ['reason', 'Reason'], ['evidence', 'Evidence']]],
      ['Checks reviewed', report.checks_reviewed],
      ['Criterion evidence', report.criterion_evidence, [['criterion', 'Criterion'], ['evidence', 'Evidence']]],
      ['Limits', report.limits],
    ];
    sections.forEach(([label, entries, fields]) => {
      if (!Array.isArray(entries)) throw new Error(invalid);
      const items = entries.map(entry => {
        if (!fields && typeof entry === 'string') return el('li', { text: entry });
        if (!fields || !isPlainProductObject(entry) || fields.some(([key]) => typeof entry[key] !== 'string')) {
          throw new Error(invalid);
        }
        return el('li', {}, fields.map(([key, name]) => fact(name, entry[key])));
      });
      facts.append(el('h4', { text: label }), items.length ?
        el('ul', {}, items) : el('p', { className: 'help', text: 'None recorded.' }));
    });
    return facts;
  }

  const productReviewTargetKeys = ['artifact_id', 'byte_count', 'media_type', 'run_id', 'sha256'];
  const productReviewReportKeys = [
    'base_commit_id', 'branch_name', 'diff_stat', 'final_message', 'head_commit_id',
    'project_id', 'report_kind', 'schema_version', 'task_id',
  ];

  function isPlainProductObject(value) {
    return value !== null && typeof value === 'object' && !Array.isArray(value);
  }

  function hasExactProductKeys(value, keys) {
    return isPlainProductObject(value) &&
      Object.keys(value).sort().join('|') === keys.slice().sort().join('|');
  }

  function productReviewTargetState(detail) {
    if (!detail || !detail.task || detail.task.state !== 'WAITING_FOR_APPROVAL') {
      return { kind: 'not_waiting' };
    }
    if (detail.review_target === null) return { kind: 'none' };
    const target = detail.review_target;
    const run = detail.current_run;
    if (!hasExactProductKeys(target, productReviewTargetKeys) || !isPlainProductObject(run) ||
        !validOpaqueProductId(detail.task.project_id) || !validOpaqueProductId(detail.task.task_id) ||
        !Number.isSafeInteger(detail.task.revision) || detail.task.revision < 1 ||
        !validOpaqueProductId(run.run_id) || target.run_id !== run.run_id ||
        !validOpaqueProductId(target.artifact_id) ||
        typeof target.sha256 !== 'string' || !/^[0-9a-f]{64}$/.test(target.sha256) ||
        !Number.isSafeInteger(target.byte_count) || target.byte_count < 0 ||
        target.byte_count > 1_048_576 || target.media_type !== 'application/json') {
      return { kind: 'invalid' };
    }
    return {
      kind: 'valid',
      target: {
        run_id: target.run_id,
        artifact_id: target.artifact_id,
        sha256: target.sha256,
        byte_count: target.byte_count,
        media_type: target.media_type,
      },
    };
  }

  function sameProductReviewTarget(left, right) {
    return hasExactProductKeys(left, productReviewTargetKeys) &&
      hasExactProductKeys(right, productReviewTargetKeys) &&
      productReviewTargetKeys.every(key => left[key] === right[key]);
  }

  function captureProductReviewReportContext(detail, target) {
    return {
      projectId: detail.task.project_id,
      taskId: detail.task.task_id,
      revision: detail.task.revision,
      target: { ...target },
    };
  }

  function productReviewReportContextIsCurrent(capture, request) {
    if (!capture || state.productReviewReportRequest !== request ||
        state.productReviewReportContext !== capture || state.mode !== 'product' ||
        activeRoute() !== 'task-detail' || state.productProjectId !== capture.projectId ||
        state.selectedSubmission !== capture.taskId || state.productDetailInFlight ||
        state.productDetailError || !productDetailMatchesSelection()) return false;
    const detail = state.productDetail;
    const targetState = productReviewTargetState(detail);
    return targetState.kind === 'valid' && detail.task.revision === capture.revision &&
      sameProductReviewTarget(targetState.target, capture.target);
  }

  function validateProductReviewReportResponse(value, capture) {
    if (!hasExactProductKeys(value, ['report', 'target']) ||
        !sameProductReviewTarget(value.target, capture.target) ||
        !hasExactProductKeys(value.report, productReviewReportKeys)) {
      throw new Error('The published report response is invalid.');
    }
    const report = value.report;
    if (report.schema_version !== 1 || report.report_kind !== 'PRODUCT_CHANGE_REPORT' ||
        report.project_id !== capture.projectId || report.task_id !== capture.taskId ||
        typeof report.branch_name !== 'string' || report.branch_name.length < 1 ||
        report.branch_name.length > 256 ||
        typeof report.base_commit_id !== 'string' ||
        !/^(?:[0-9a-f]{40}|[0-9a-f]{64})$/.test(report.base_commit_id) ||
        typeof report.head_commit_id !== 'string' ||
        !/^(?:[0-9a-f]{40}|[0-9a-f]{64})$/.test(report.head_commit_id) ||
        typeof report.diff_stat !== 'string' || report.diff_stat.length > 65_536 ||
        typeof report.final_message !== 'string' || report.final_message.length > 262_144) {
      throw new Error('The published report response is invalid.');
    }
    return {
      target: { ...value.target },
      report: {
        schema_version: report.schema_version,
        report_kind: report.report_kind,
        project_id: report.project_id,
        task_id: report.task_id,
        branch_name: report.branch_name,
        base_commit_id: report.base_commit_id,
        head_commit_id: report.head_commit_id,
        diff_stat: report.diff_stat,
        final_message: report.final_message,
      },
    };
  }

  function invalidateProductReviewReport() {
    invalidateDrupalRollout();
    state.productReviewReportRequest += 1;
    state.productReviewReportInFlight = null;
    state.productReviewReportContext = null;
    state.productReviewReportResult = null;
    state.productReviewReportError = null;
  }

  function invalidateDrupalRollout() {
    state.drupalRolloutRequest += 1;
    state.drupalRolloutOpen = false;
    state.drupalRolloutTarget = '';
    state.drupalRolloutInFlight = false;
    state.drupalRolloutResult = null;
    state.drupalRolloutError = null;
  }

  function renderProductReviewReportState() {
    if (state.mode !== 'product' || activeRoute() !== 'task-detail') return;
    const target = document.getElementById('productDetailBody');
    if (target) renderKeepingFocus(target, () => renderProductTaskDetailBody(target));
  }

  function validateDrupalRolloutResponse(value, capture, candidate, targetCommit) {
    if (!hasExactProductKeys(value, ['review_target', 'result', 'requires_deployment_review',
      'active_site_checked', 'php_checks_run', 'sonar_checked']) ||
        !sameProductReviewTarget(value.review_target, capture.target) ||
        value.active_site_checked !== false || value.php_checks_run !== false || value.sonar_checked !== false ||
        !hasExactProductKeys(value.result, ['task_id', 'target_commit', 'candidate_commit', 'merge_base_commit', 'deleted_plugins'])) {
      throw new Error('Invalid Drupal check response.');
    }
    const result = value.result;
    if (result.task_id !== capture.taskId || result.target_commit !== targetCommit ||
        result.candidate_commit !== candidate || !validGitCommitId(result.merge_base_commit) ||
        !Array.isArray(result.deleted_plugins) || result.deleted_plugins.length > 100 ||
        typeof value.requires_deployment_review !== 'boolean' ||
        value.requires_deployment_review !== (result.deleted_plugins.length > 0) ||
        result.deleted_plugins.some(plugin =>
          !hasExactProductKeys(plugin, ['path', 'plugin_id', 'deleted_resource_configs']) ||
          typeof plugin.path !== 'string' || !plugin.path ||
          (plugin.plugin_id !== null && typeof plugin.plugin_id !== 'string') ||
          !Array.isArray(plugin.deleted_resource_configs) ||
          plugin.deleted_resource_configs.some(path => typeof path !== 'string' || !path))) {
      throw new Error('Invalid Drupal check response.');
    }
    return result;
  }

  function renderDrupalRollout(body, report, capture) {
    if (!state.drupalRolloutOpen) {
      body.append(keyed(button('Check Drupal REST rollout', () => {
        state.drupalRolloutOpen = true;
        renderProductReviewReportState();
      }, '', false), 'drupal-rollout-open'));
      return;
    }
    const section = el('section', { className: 'runtime-summary', 'aria-label': 'Drupal REST rollout check' });
    section.append(el('h3', { text: 'Drupal REST rollout check' }));
    const targetField = field('Pull request destination commit', 'drupal-rollout-target', state.drupalRolloutTarget,
      false, 'Enter the full commit ID of the actual PR destination.', { maxlength: 64 });
    keyed(targetField.control, 'drupal-rollout-target');
    targetField.control.disabled = state.drupalRolloutInFlight;
    targetField.control.addEventListener('input', event => {
      state.drupalRolloutTarget = event.target.value;
      state.drupalRolloutResult = null;
      state.drupalRolloutError = null;
      renderProductReviewReportState();
    });
    section.append(targetField.wrapper);
    if (state.drupalRolloutError) {
      section.append(el('p', { className: 'inline-message error', role: 'alert', text: state.drupalRolloutError }));
      if (state.drupalRolloutError.includes('review target changed')) {
        section.append(keyed(button('Refresh Task details', loadProductTaskDetail, '', false), 'drupal-rollout-refresh'));
      }
    }
    if (state.drupalRolloutInFlight) {
      section.append(el('p', { className: 'inline-message pending', role: 'status', text: 'Checking committed REST removals...' }));
    }
    const result = state.drupalRolloutResult;
    if (result) {
      section.append(el('p', { role: 'status', text: result.deleted_plugins.length ?
        'REST plugin removals need deployment review.' : 'No REST plugin file removals were found in the compared commits.' }));
      if (result.deleted_plugins.length) section.append(el('p', { className: 'help', text: 'Hold plugin removal until active configuration is verified on each target site.' }));
      section.append(el('p', { className: 'help', text: 'Compared destination ' + result.target_commit + ' to published result ' + result.candidate_commit + '; merge base ' + result.merge_base_commit + '.' }));
      result.deleted_plugins.forEach(plugin => {
        section.append(el('p', { text: 'Removed plugin: ' + plugin.path + ' (ID: ' + (plugin.plugin_id || 'unknown') + ')' }));
        plugin.deleted_resource_configs.forEach(path => section.append(el('p', { text: 'Deleted resource config: ' + path + '. Import its deletion while the plugin is still present.' })));
      });
    }
    section.append(el('p', { className: 'help', text: 'This check does not inspect active site configuration, run PHP checks, or query Sonar. Results are not saved.' }));
    section.append(keyed(button(state.drupalRolloutInFlight ? 'Checking...' : 'Run REST check',
      () => runDrupalRollout(capture, report), 'primary', state.drupalRolloutInFlight), 'drupal-rollout-run'));
    body.append(section);
  }

  async function runDrupalRollout(capture, report) {
    if (state.drupalRolloutInFlight || state.productReviewReportResult !== report ||
        !productReviewReportContextIsCurrent(capture, state.productReviewReportRequest)) return;
    const targetCommit = state.drupalRolloutTarget.trim();
    if (!validGitCommitId(targetCommit)) {
      state.drupalRolloutError = 'Enter a full 40- or 64-character lowercase commit ID.';
      state.drupalRolloutResult = null;
      renderProductReviewReportState();
      return;
    }
    const request = ++state.drupalRolloutRequest;
    const reportRequest = state.productReviewReportRequest;
    state.drupalRolloutInFlight = true;
    state.drupalRolloutResult = null;
    state.drupalRolloutError = null;
    renderProductReviewReportState();
    const isCurrent = () => state.drupalRolloutRequest === request &&
      state.productReviewReportResult === report && productReviewReportContextIsCurrent(capture, reportRequest);
    const path = '/product/projects/' + encodeURIComponent(capture.projectId) + '/tasks/' +
      encodeURIComponent(capture.taskId) + '/drupal-rest-rollout';
    try {
      const response = await api(path, { method: 'POST', body: {
        run_id: capture.target.run_id, artifact_id: capture.target.artifact_id,
        sha256: capture.target.sha256, target_commit: targetCommit,
      } });
      if (!isCurrent()) return;
      state.drupalRolloutResult = validateDrupalRolloutResponse(response, capture, report.report.head_commit_id, targetCommit);
    } catch (error) {
      if (!isCurrent()) return;
      state.drupalRolloutError = error.status === 409 ?
        'The review target changed. Refresh Task details and load the report again.' :
        'The REST check is unavailable or returned an invalid response. No result was recorded.';
    } finally {
      if (isCurrent()) {
        state.drupalRolloutInFlight = false;
        renderProductReviewReportState();
      }
    }
  }

  function renderProductReviewReportPanel(detail) {
    if (!detail || detail.task.state !== 'WAITING_FOR_APPROVAL' ||
        state.productDetailInFlight || state.productDetailError || !productDetailMatchesSelection()) return null;
    const targetState = productReviewTargetState(detail);
    const body = el('div', { className: 'runtime-summary' });
    if (targetState.kind === 'none') {
      body.append(el('p', { className: 'inline-message warning', role: 'status', text: 'No current published report is available for review.' }));
      return card('Published change report', 'No current report', body);
    }
    if (targetState.kind !== 'valid') {
      body.append(el('p', { className: 'inline-message error', role: 'alert', text: 'The current review target details are invalid. Refresh Task details before viewing a report.' }));
      body.append(keyed(button('Refresh Task details', loadProductTaskDetail, '', Boolean(state.productDetailInFlight)), 'product-review-report-refresh'));
      return card('Published change report', 'Target unavailable', body);
    }
    const capture = captureProductReviewReportContext(detail, targetState.target);
    const matchingContext = state.productReviewReportContext &&
      state.productReviewReportContext.projectId === capture.projectId &&
      state.productReviewReportContext.taskId === capture.taskId &&
      state.productReviewReportContext.revision === capture.revision &&
      sameProductReviewTarget(state.productReviewReportContext.target, capture.target);
    if (matchingContext && state.productReviewReportInFlight !== null) {
      body.append(el('p', { className: 'inline-message pending', role: 'status', text: 'Loading the published report for this exact review target...' }));
    }
    if (matchingContext && state.productReviewReportError) {
      body.append(el('p', {
        className: 'inline-message ' + (state.productReviewReportError.kind === 'unavailable' ? 'warning' : 'error'),
        role: 'alert',
        text: state.productReviewReportError.message,
      }));
      if (['target_changed', 'invalid_response'].includes(state.productReviewReportError.kind)) {
        body.append(keyed(button('Refresh Task details', loadProductTaskDetail, '', Boolean(state.productDetailInFlight)), 'product-review-report-refresh'));
      }
    }
    const result = matchingContext ? state.productReviewReportResult : null;
    if (result) {
      const facts = el('div', { className: 'fact-list' });
      [
        ['Branch', result.report.branch_name],
        ['Base commit', result.report.base_commit_id],
        ['Published result commit', result.report.head_commit_id],
      ].forEach(([label, value]) => facts.append(el('div', { className: 'fact-row' }, [
        el('strong', { text: label }), el('code', { text: value }),
      ])));
      body.append(el('p', { className: 'inline-message success', role: 'status', text: 'Published report loaded for this current review target.' }));
      facts.append(el('h3', { text: 'Diff statistics' }));
      facts.append(el('pre', { className: 'result-text', text: result.report.diff_stat }));
      facts.append(el('h3', { text: 'Final message' }));
      facts.append(el('pre', { className: 'result-text', text: result.report.final_message }));
      body.append(facts);
      body.append(el('p', { className: 'inline-message subtle', role: 'note', text: 'The server verified these report bytes against recorded size and SHA-256. This does not establish correctness or the current workspace HEAD. Diff statistics are not a full file diff.' }));
      renderDrupalRollout(body, result, state.productReviewReportContext);
    }
    const inFlight = matchingContext && state.productReviewReportInFlight !== null;
    const targetChanged = matchingContext && state.productReviewReportError &&
      state.productReviewReportError.kind === 'target_changed';
    if (!targetChanged) {
      const viewButton = keyed(button(
        inFlight ? 'Loading published report...' : (result ? 'View report again' : 'View published report'),
        () => loadProductReviewReport(detail),
        result ? '' : 'primary',
        false,
      ), 'product-review-report-view');
      if (inFlight) viewButton.setAttribute('aria-disabled', 'true');
      body.append(viewButton);
    }
    return card('Published change report', 'Exact current review target', body);
  }

  async function loadProductReviewReport(detail) {
    if (state.productReviewReportInFlight !== null || !productDetailMatchesSelection() ||
        state.productDetail !== detail || state.productDetailInFlight || state.productDetailError) return;
    const targetState = productReviewTargetState(detail);
    if (targetState.kind !== 'valid') return;
    invalidateDrupalRollout();
    const capture = captureProductReviewReportContext(detail, targetState.target);
    const request = ++state.productReviewReportRequest;
    state.productReviewReportContext = capture;
    state.productReviewReportInFlight = request;
    state.productReviewReportResult = null;
    state.productReviewReportError = null;
    renderProductReviewReportState();
    const query = new URLSearchParams({
      run_id: capture.target.run_id,
      artifact_id: capture.target.artifact_id,
      sha256: capture.target.sha256,
    }).toString();
    const path = '/product/projects/' + encodeURIComponent(capture.projectId) +
      '/tasks/' + encodeURIComponent(capture.taskId) + '/review-report?' + query;
    try {
      const response = await api(path);
      if (!productReviewReportContextIsCurrent(capture, request)) return;
      try {
        state.productReviewReportResult = validateProductReviewReportResponse(response, capture);
      } catch (error) {
        state.productReviewReportError = {
          kind: 'invalid_response',
          message: 'The report response did not match the current Task target. Refresh Task details before trying again.',
        };
      }
    } catch (error) {
      if (!productReviewReportContextIsCurrent(capture, request)) return;
      if (error.status === 409) {
        state.productReviewReportError = {
          kind: 'target_changed',
          message: 'The review target changed on the server. Refresh Task details before viewing a report.',
        };
      } else if (error.status === 503) {
        state.productReviewReportError = {
          kind: 'unavailable',
          message: 'The published report is unavailable. You can retry this exact read.',
        };
      } else {
        state.productReviewReportError = {
          kind: 'request_failed',
          message: describeError(error),
        };
      }
    } finally {
      if (productReviewReportContextIsCurrent(capture, request)) {
        state.productReviewReportInFlight = null;
        renderProductReviewReportState();
      }
    }
  }

  const productReviewDecisionReceiptKeys = [
    'actor_id', 'decided_at', 'decision', 'head_commit_id', 'project_id', 'result_artifact_id',
    'result_artifact_sha256', 'run_id', 'task_id', 'task_revision', 'task_state',
  ];

  function validateProductReviewDecisionReceipt(response, record) {
    if (!hasExactProductKeys(response, ['review']) ||
        !hasExactProductKeys(response.review, productReviewDecisionReceiptKeys)) {
      throw new Error('The review receipt could not be matched to the saved decision.');
    }
    const receipt = response.review;
    const expectedState = record.decision === 'APPROVED' ? 'COMPLETED' : 'FAILED';
    if (receipt.project_id !== record.project_id || receipt.task_id !== record.task_id ||
        receipt.run_id !== record.run_id || receipt.decision !== record.decision ||
        receipt.result_artifact_id !== record.result_artifact_id ||
        receipt.result_artifact_sha256 !== record.result_artifact_sha256 ||
        receipt.head_commit_id !== record.head_commit_id ||
        receipt.actor_id !== 'operator.local' || receipt.task_state !== expectedState ||
        !Number.isSafeInteger(receipt.task_revision) || receipt.task_revision < 1 ||
        typeof receipt.decided_at !== 'string' || receipt.decided_at.length > 64 ||
        !Number.isFinite(Date.parse(receipt.decided_at))) {
      throw new Error('The review receipt could not be matched to the saved decision.');
    }
    return {
      project_id: receipt.project_id,
      task_id: receipt.task_id,
      run_id: receipt.run_id,
      decision: receipt.decision,
      task_state: receipt.task_state,
      task_revision: receipt.task_revision,
      result_artifact_id: receipt.result_artifact_id,
      result_artifact_sha256: receipt.result_artifact_sha256,
      head_commit_id: receipt.head_commit_id,
      actor_id: receipt.actor_id,
      decided_at: receipt.decided_at,
    };
  }

  function validateStoredProductReviewDecision(value) {
    const pendingKeys = [
      'body_json', 'decision', 'head_commit_id', 'project_id', 'result_artifact_id',
      'result_artifact_sha256', 'run_id', 'status', 'target', 'task_id', 'task_revision', 'version',
    ];
    const confirmedKeys = pendingKeys.concat('receipt');
    if (!isPlainProductObject(value) || value.version !== 1 ||
        !['PENDING', 'CONFIRMED'].includes(value.status) ||
        !hasExactProductKeys(value, value.status === 'CONFIRMED' ? confirmedKeys : pendingKeys) ||
        !validOpaqueProductId(value.project_id) || !validOpaqueProductId(value.task_id) ||
        !validOpaqueProductId(value.run_id) || !validOpaqueProductId(value.result_artifact_id) ||
        typeof value.result_artifact_sha256 !== 'string' ||
        !/^[0-9a-f]{64}$/.test(value.result_artifact_sha256) ||
        typeof value.head_commit_id !== 'string' ||
        !/^(?:[0-9a-f]{40}|[0-9a-f]{64})$/.test(value.head_commit_id) ||
        !['APPROVED', 'REJECTED'].includes(value.decision) ||
        !Number.isSafeInteger(value.task_revision) || value.task_revision < 1 ||
        typeof value.body_json !== 'string' || value.body_json.length > 1024 ||
        !hasExactProductKeys(value.target, productReviewTargetKeys) ||
        value.target.run_id !== value.run_id ||
        value.target.artifact_id !== value.result_artifact_id ||
        value.target.sha256 !== value.result_artifact_sha256 ||
        !Number.isSafeInteger(value.target.byte_count) || value.target.byte_count < 0 ||
        value.target.byte_count > 1_048_576 || value.target.media_type !== 'application/json') {
      throw new Error('The saved review decision identity is invalid.');
    }
    const body = JSON.parse(value.body_json);
    if (!hasExactProductKeys(body, ['decision', 'result_artifact_id', 'result_artifact_sha256']) ||
        body.decision !== value.decision || body.result_artifact_id !== value.result_artifact_id ||
        body.result_artifact_sha256 !== value.result_artifact_sha256) {
      throw new Error('The saved review decision body is invalid.');
    }
    if (value.status === 'CONFIRMED') {
      return {
        ...value,
        receipt: validateProductReviewDecisionReceipt({ review: value.receipt }, value),
      };
    }
    return { ...value };
  }

  function restoreProductReviewDecisionRecord() {
    state.productReviewDecisionRecordError = null;
    state.productReviewDecisionStorageError = null;
    state.productReviewDecisionError = null;
    let serialized;
    try {
      serialized = sessionStorage.getItem(productReviewDecisionStorageKey);
    } catch (error) {
      state.productReviewDecisionStorageError = 'Tab storage is unavailable. New review decisions are disabled until saved state can be read.';
      state.productReviewDecisionRecord = null;
      return;
    }
    if (serialized === null) {
      state.productReviewDecisionRecord = null;
      return;
    }
    try {
      state.productReviewDecisionRecord = validateStoredProductReviewDecision(JSON.parse(serialized));
    } catch (error) {
      state.productReviewDecisionRecordError = 'Saved review decision data is invalid. New decisions are disabled to protect its identity.';
      state.productReviewDecisionRecord = null;
    }
  }

  function saveProductReviewDecisionRecord(record) {
    let validated;
    try {
      validated = validateStoredProductReviewDecision(record);
    } catch (error) {
      state.productReviewDecisionError = 'The saved review decision failed local validation.';
      return false;
    }
    try {
      const serialized = JSON.stringify(record);
      sessionStorage.setItem(productReviewDecisionStorageKey, serialized);
      if (sessionStorage.getItem(productReviewDecisionStorageKey) !== serialized) {
        throw new Error('tab storage did not preserve the review decision');
      }
      state.productReviewDecisionRecord = validated;
      state.productReviewDecisionRecordError = null;
      state.productReviewDecisionStorageError = null;
      return true;
    } catch (error) {
      state.productReviewDecisionStorageError = 'The saved review decision could not be confirmed in this tab.';
      return false;
    }
  }

  function clearProductReviewDecisionRecord() {
    try {
      sessionStorage.removeItem(productReviewDecisionStorageKey);
      state.productReviewDecisionRecord = null;
      state.productReviewDecisionRecordError = null;
      state.productReviewDecisionStorageError = null;
      state.productReviewDecisionError = null;
      return true;
    } catch (error) {
      state.productReviewDecisionStorageError = 'Tab storage could not clear the review decision record.';
      return false;
    }
  }

  function verifyProductReviewDecisionStorage(record) {
    try {
      if (sessionStorage.getItem(productReviewDecisionStorageKey) === JSON.stringify(record)) return true;
      state.productReviewDecisionStorageError = 'Tab storage does not contain the exact saved review decision. No retry was sent.';
      return false;
    } catch (error) {
      state.productReviewDecisionStorageError = 'Tab storage could not confirm the exact saved review decision.';
      return false;
    }
  }

  function productReviewDecisionMatchesSelection(record) {
    return Boolean(record && state.mode === 'product' && !state.productTaskScopeError && activeRoute() === 'task-detail' &&
      record.project_id === state.productProjectId && record.task_id === state.selectedSubmission);
  }

  function returnToProductReviewDecisionTask(projectId, taskId) {
    if (state.mode !== 'product' ||
        !state.productProjects.some(item => item.project_id === projectId) ||
        !validOpaqueProductId(taskId)) return;
    navigateToProductTask(projectId, taskId);
  }

  function renderProductReviewDecisionState() {
    if (state.mode !== 'product') return;
    if (activeRoute() === 'task-detail') {
      const target = document.getElementById('productDetailBody');
      if (target) renderKeepingFocus(target, () => renderProductTaskDetailBody(target));
    } else if (activeRoute() === 'tasks') {
      renderKeepingFocus(app, renderProductTasks);
    } else if (activeRoute() === 'overview') {
      renderKeepingFocus(app, () => {
        app.replaceChildren();
        renderProductOverview();
      });
    } else if (activeRoute() === 'runtime') {
      renderKeepingFocus(app, () => {
        app.replaceChildren();
        renderProductRuntimePage();
      });
    }
  }

  function reviewDecisionReadyContext(detail) {
    if (!detail || !productDetailMatchesSelection() || state.productDetail !== detail ||
        state.productDetailInFlight || state.productDetailError ||
        state.productReviewDecisionRecord || state.productReviewDecisionRecordError ||
        state.productReviewDecisionStorageError ||
        (state.productReviewDecisionError && !state.productReviewDecisionRecord) ||
        state.productReviewDecisionInFlight !== null) return null;
    const targetState = productReviewTargetState(detail);
    const reportContext = state.productReviewReportContext;
    const reportRequest = state.productReviewReportRequest;
    const result = state.productReviewReportResult;
    if (targetState.kind !== 'valid' || !result || state.productReviewReportInFlight !== null ||
        !reportContext || !productReviewReportContextIsCurrent(reportContext, reportRequest) ||
        result.report.project_id !== detail.task.project_id ||
        result.report.task_id !== detail.task.task_id ||
        !validGitCommitId(result.report.head_commit_id) ||
        !sameProductReviewTarget(result.target, targetState.target)) return null;
    return {
      project_id: detail.task.project_id,
      task_id: detail.task.task_id,
      task_revision: detail.task.revision,
      run_id: targetState.target.run_id,
      target: { ...targetState.target },
      head_commit_id: result.report.head_commit_id,
    };
  }

  function renderProductReviewDecisionPanel(detail) {
    const record = state.productReviewDecisionRecord;
    const error = state.productReviewDecisionError;
    const matching = productReviewDecisionMatchesSelection(record);
    if (state.productReviewDecisionRecordError) {
      const body = el('div', { className: 'runtime-summary' }, [
        el('p', { className: 'inline-message error', role: 'alert', text: state.productReviewDecisionRecordError }),
        el('p', { className: 'inline-message warning', role: 'note', text: 'The original decision may already be stored. Discarding local data does not reverse it.' }),
        keyed(button('Discard invalid local decision', discardInvalidProductReviewDecision), 'product-review-discard-invalid'),
      ]);
      return card('Review decision needs attention', 'Retry protection', body);
    }
    if (state.productReviewDecisionStorageError && !record) {
      return card('Review decisions unavailable', 'Tab storage check required', el('div', { className: 'runtime-summary' }, [
        el('p', { className: 'inline-message error', role: 'alert', text: state.productReviewDecisionStorageError }),
        keyed(button('Retry tab storage check', () => {
          restoreProductReviewDecisionRecord();
          renderProductReviewDecisionState();
        }), 'product-review-storage-retry'),
      ]));
    }
    if (record && !matching) {
      const body = el('div', { className: 'runtime-summary' }, [
        el('p', { className: 'inline-message warning', role: 'status', text: record.status === 'CONFIRMED' ?
          'A verified review decision receipt for another Task needs attention. Its details are hidden here.' :
          'A review decision request for another Task needs attention. Its details are hidden here.' }),
      ]);
      if (record.status === 'PENDING') {
        body.append(keyed(button(state.productReviewDecisionInFlight !== null ? 'Sending exact decision...' : 'Retry exact decision', retryProductReviewDecision, 'primary', state.productReviewDecisionInFlight !== null || Boolean(state.productReviewDecisionStorageError)), 'product-review-retry'));
        if (state.productReviewDecisionStorageError) {
          body.append(keyed(button('Retry tab storage check', retryProductReviewDecisionStorageCheck, '', state.productReviewDecisionInFlight !== null), 'product-review-storage-retry'));
          body.append(el('p', { className: 'inline-message warning', role: 'status', text: 'The exact retry is paused until its saved record can be verified.' }));
        }
        if (state.productReviewDecisionError) body.append(el('p', { className: 'inline-message warning', role: 'alert', text: 'The saved decision for another Task needs attention. Its exact retry remains available.' }));
      } else if (state.productReviewDecisionStorageError) {
        body.append(el('p', { className: 'inline-message error', role: 'alert', text: 'A verified review receipt could not be saved in this tab. Its details are hidden here.' }));
        body.append(keyed(button('Retry receipt storage check', retryProductReviewDecisionStorageCheck), 'product-review-storage-retry'));
      }
      if (state.productProjects.some(item => item.project_id === record.project_id)) {
        body.append(keyed(button('Return to original Task', () => returnToProductReviewDecisionTask(record.project_id, record.task_id)), 'product-review-return'));
      } else {
        body.append(el('p', { className: 'help', text: 'The original Project is unavailable. Retry protection remains active.' }));
      }
      return card('Another Task review decision needs attention', 'Decision details hidden', body);
    }
    if (record && record.status === 'PENDING') {
      const body = el('div', { className: 'runtime-summary' });
      body.append(el('p', { className: 'inline-message warning', role: 'status', text: 'The decision outcome is not confirmed. The original decision may already be stored. Retry sends the exact saved decision and body.' }));
      body.append(el('div', { className: 'fact-row' }, [el('strong', { text: 'Decision' }), el('span', { text: record.decision })]));
      body.append(el('div', { className: 'fact-row' }, [el('strong', { text: 'Published result' }), el('code', { text: record.result_artifact_id })]));
      if (state.productReviewDecisionError) body.append(el('p', { className: 'inline-message error', role: 'alert', text: state.productReviewDecisionError }));
      if (state.productReviewDecisionStorageError) body.append(el('p', { className: 'inline-message error', role: 'alert', text: state.productReviewDecisionStorageError }));
      const controls = el('div', { className: 'actions' });
      controls.append(keyed(button(state.productReviewDecisionInFlight !== null ? 'Sending exact decision...' : 'Retry exact decision', retryProductReviewDecision, 'primary', state.productReviewDecisionInFlight !== null || Boolean(state.productReviewDecisionStorageError)), 'product-review-retry'));
      if (state.productReviewDecisionStorageError) {
        controls.append(keyed(button('Retry tab storage check', retryProductReviewDecisionStorageCheck, '', state.productReviewDecisionInFlight !== null), 'product-review-storage-retry'));
      }
      controls.append(keyed(button('Refresh Task details', loadProductTaskDetail, '', Boolean(state.productDetailInFlight)), 'product-review-refresh'));
      controls.append(keyed(button('Discard local retry', discardPendingProductReviewDecision, '', state.productReviewDecisionInFlight !== null), 'product-review-discard'));
      body.append(controls);
      body.append(el('p', { className: 'help', text: 'Discarding this tab retry does not reverse a decision that the server may already have stored.' }));
      return card('Review decision awaiting confirmation', 'Exact retry retained', body);
    }
    if (record && record.status === 'CONFIRMED') {
      const body = el('div', { className: 'runtime-summary' });
      body.append(el('div', { className: 'detail-status' }, [
        el('strong', { text: 'Verified closure receipt' }), productStatusBadge(record.receipt.task_state),
      ]));
      body.append(el('p', { text: 'The server verified this review decision and closed the Task. Refresh Task details to read the current state.' }));
      body.append(el('div', { className: 'fact-row' }, [el('strong', { text: 'Decision' }), el('span', { text: record.receipt.decision })]));
      body.append(el('div', { className: 'fact-row' }, [el('strong', { text: 'Published result commit' }), el('code', { text: record.receipt.head_commit_id })]));
      body.append(el('div', { className: 'fact-row' }, [el('strong', { text: 'Receipt recorded' }), el('span', { text: record.receipt.decided_at })]));
      if (state.productReviewDecisionStorageError) body.append(el('p', { className: 'inline-message error', role: 'alert', text: state.productReviewDecisionStorageError }));
      if (error) body.append(el('p', { className: 'inline-message error', role: 'alert', text: error }));
      const controls = el('div', { className: 'actions' });
      controls.append(keyed(button('Refresh Task details', loadProductTaskDetail, '', Boolean(state.productDetailInFlight)), 'product-review-refresh'));
      if (state.productReviewDecisionStorageError) {
        controls.append(keyed(button('Retry receipt storage check', retryProductReviewDecisionStorageCheck), 'product-review-storage-retry'));
      }
      if (!state.productReviewDecisionStorageError) {
        controls.append(keyed(button('Close verified receipt', closeProductReviewDecisionReceipt), 'product-review-close'));
      }
      body.append(controls);
      return card('Review decision recorded', 'Verified closure', body);
    }
    if (state.productReviewDecisionStorageError) {
      return card('Review decisions unavailable', 'Tab storage check required', el('div', { className: 'runtime-summary' }, [
        el('p', { className: 'inline-message error', role: 'alert', text: state.productReviewDecisionStorageError }),
        keyed(button('Retry tab storage check', () => {
          restoreProductReviewDecisionRecord();
          renderProductReviewDecisionState();
        }), 'product-review-storage-retry'),
      ]));
    }
    if (state.productReviewDecisionError && !record) {
      return card('Review decision could not be prepared', 'No request was sent', el('div', { className: 'runtime-summary' }, [
        el('p', { className: 'inline-message error', role: 'alert', text: state.productReviewDecisionError }),
        keyed(button('Refresh Task details', loadProductTaskDetail, '', Boolean(state.productDetailInFlight)), 'product-review-refresh'),
      ]));
    }
    const ready = reviewDecisionReadyContext(detail);
    if (!ready) return null;
    const body = el('div', { className: 'runtime-summary' }, [
      el('p', { className: 'help', text: 'This records a decision for the published report you opened. Rejection closes the Task as FAILED; it does not request rework.' }),
      keyed(button('Approve published change', () => requestProductReviewDecision(detail, 'APPROVED'), 'primary'), 'product-review-approve'),
      keyed(button('Reject and close Task as failed', () => requestProductReviewDecision(detail, 'REJECTED'), 'danger'), 'product-review-reject'),
    ]);
    return card('Record review decision', 'Exact published report', body);
  }

  function retryProductReviewDecisionStorageCheck() {
    const record = state.productReviewDecisionRecord;
    if (record && record.status === 'CONFIRMED') {
      if (!saveProductReviewDecisionRecord(record)) {
        renderProductReviewDecisionState();
        return;
      }
    } else if (record && record.status === 'PENDING') {
      if (verifyProductReviewDecisionStorage(record)) state.productReviewDecisionStorageError = null;
    } else {
      restoreProductReviewDecisionRecord();
    }
    renderProductReviewDecisionState();
  }

  function createProductReviewDecisionRecord(detail, decision, ready) {
    const bodyJson = JSON.stringify({
      decision,
      result_artifact_id: ready.target.artifact_id,
      result_artifact_sha256: ready.target.sha256,
    });
    return {
      version: 1,
      status: 'PENDING',
      project_id: ready.project_id,
      task_id: ready.task_id,
      task_revision: ready.task_revision,
      run_id: ready.run_id,
      target: ready.target,
      head_commit_id: ready.head_commit_id,
      decision,
      result_artifact_id: ready.target.artifact_id,
      result_artifact_sha256: ready.target.sha256,
      body_json: bodyJson,
    };
  }

  async function requestProductReviewDecision(detail, decision) {
    if (!['APPROVED', 'REJECTED'].includes(decision) ||
        state.productReviewDecisionInFlight !== null || state.productReviewDecisionRecord ||
        state.productReviewDecisionRecordError || state.productReviewDecisionStorageError ||
        state.productReviewDecisionError) return;
    const ready = reviewDecisionReadyContext(detail);
    if (!ready) return;
    const record = createProductReviewDecisionRecord(detail, decision, ready);
    if (!saveProductReviewDecisionRecord(record)) {
      renderProductReviewDecisionState();
      return;
    }
    await sendProductReviewDecisionRecord(state.productReviewDecisionRecord);
  }

  async function retryProductReviewDecision() {
    const record = state.productReviewDecisionRecord;
    if (state.productReviewDecisionInFlight !== null || !record || record.status !== 'PENDING') return;
    if (!verifyProductReviewDecisionStorage(record)) {
      renderProductReviewDecisionState();
      return;
    }
    state.productReviewDecisionStorageError = null;
    await sendProductReviewDecisionRecord(record);
  }

  async function sendProductReviewDecisionRecord(record) {
    if (!record || record.status !== 'PENDING' || state.productReviewDecisionInFlight !== null) return;
    const request = ++state.productReviewDecisionRequest;
    state.productReviewDecisionInFlight = request;
    state.productReviewDecisionError = null;
    renderProductReviewDecisionState();
    try {
      const response = await api('/product/projects/' + encodeURIComponent(record.project_id) +
        '/tasks/' + encodeURIComponent(record.task_id) + '/review', {
          method: 'POST',
          rawBody: record.body_json,
        });
      const receipt = validateProductReviewDecisionReceipt(response, record);
      const confirmed = validateStoredProductReviewDecision({
        ...record,
        status: 'CONFIRMED',
        receipt,
      });
      if (!saveProductReviewDecisionRecord(confirmed)) {
        state.productReviewDecisionRecord = confirmed;
        state.productReviewDecisionStorageError = 'The server verified the closure receipt, but this tab could not confirm saving it. The receipt remains authoritative in memory; after reload only the exact pending decision may remain.';
      }
      const sameContext = productReviewDecisionMatchesSelection(confirmed);
      setNotice(sameContext ?
        'The server verified a review decision and Task closure. Refresh Task details separately to read the current Task record.' :
        'A review decision receipt was verified for another Task. Its details are hidden because the current view changed.', 'subtle');
    } catch (error) {
      if (error.status === 409 && error.code === 'review_busy') {
        state.productReviewDecisionError = 'The Task is busy. Retry the exact saved decision when ready.';
      } else if (error.status === 409) {
        state.productReviewDecisionError = 'The review request conflicts with current server state. The original decision remains saved; refresh Task details and retry only the exact request.';
      } else {
        state.productReviewDecisionError = 'The review outcome is not confirmed. The exact saved decision remains available for retry.';
      }
    } finally {
      if (state.productReviewDecisionRequest === request) {
        state.productReviewDecisionInFlight = null;
        renderProductReviewDecisionState();
      }
    }
  }

  function discardPendingProductReviewDecision() {
    if (state.productReviewDecisionInFlight !== null ||
        !state.productReviewDecisionRecord || state.productReviewDecisionRecord.status !== 'PENDING') return;
    const accepted = window.confirm('The original decision may already be stored. Discarding this tab retry does not reverse it, and the server may reject an opposite decision. Continue?');
    if (!accepted || !clearProductReviewDecisionRecord()) return;
    if (state.mode === 'product' && activeRoute() === 'task-detail' && state.selectedSubmission) {
      loadProductTaskDetail();
    } else {
      renderProductReviewDecisionState();
    }
  }

  function discardInvalidProductReviewDecision() {
    if (state.productReviewDecisionInFlight !== null) return;
    const accepted = window.confirm('The saved decision could not be validated. Its original may already be stored. Discarding local data does not reverse it. Clear the local record?');
    if (!accepted || !clearProductReviewDecisionRecord()) return;
    if (state.mode === 'product' && activeRoute() === 'task-detail' && state.selectedSubmission) {
      loadProductTaskDetail();
    } else {
      renderProductReviewDecisionState();
    }
  }

  function closeProductReviewDecisionReceipt() {
    const record = state.productReviewDecisionRecord;
    if (state.productReviewDecisionInFlight !== null || !record || record.status !== 'CONFIRMED') return;
    const accepted = window.confirm('The server retains this verified review decision and closed Task. Closing the local receipt allows a later explicit decision attempt, which the server may reject. Continue?');
    if (!accepted || !clearProductReviewDecisionRecord()) return;
    if (productDetailMatchesSelection()) loadProductTaskDetail();
    else renderProductReviewDecisionState();
  }

  function renderProductCancellationPanel(detail) {
    if (state.productCancellationRecordError) {
      return card('Cancellation request needs attention', 'Retry protection', el('div', { className: 'runtime-summary' }, [
        el('p', { className: 'inline-message error', role: 'alert', text: state.productCancellationRecordError }),
        el('p', { className: 'inline-message warning', role: 'note', text: 'The original request may still be retained. Clearing local data does not cancel it.' }),
        keyed(button('Discard invalid local record', discardInvalidProductCancellation), 'product-cancel-discard-invalid'),
      ]));
    }
    const record = state.productCancellationRecord;
    if (record && !productCancellationMatchesSelection(record)) {
      const body = el('div', { className: 'runtime-summary' }, [
        el('p', { className: 'inline-message warning', role: 'status', text: 'A cancellation request for another Task needs attention. Its details are hidden here.' }),
      ]);
      if (state.productProjects.some(item => item.project_id === record.project_id)) {
        body.append(keyed(button('Return to original Task', () => returnToProductCancellationTask(record.project_id, record.task_id)), 'product-cancel-return'));
      } else {
        body.append(el('p', { className: 'help', text: 'The original Project is unavailable. Retry protection remains active.' }));
      }
      return card('Another Task request needs attention', 'Request details hidden', body);
    }
    if (record && record.status === 'PENDING') {
      const body = el('div', { className: 'runtime-summary' });
      body.append(el('p', { className: 'inline-message warning', role: 'status', text: 'No receipt is confirmed. The original request may already be retained. Retry sends the exact saved request and ID.' }));
      body.append(el('p', { className: 'help', text: 'A recorded request is intent only. If Runtime is stopped or stopping, it remains queued until a later START.' }));
      if (state.productCancellationError) body.append(el('p', { className: 'inline-message error', role: 'alert', text: state.productCancellationError }));
      if (state.productCancellationStorageError) body.append(el('p', { className: 'inline-message error', role: 'alert', text: state.productCancellationStorageError }));
      const controls = el('div', { className: 'actions' });
      controls.append(keyed(button(state.productCancellationInFlight ? 'Sending exact request...' : 'Retry exact request', retryProductCancellation, 'primary', state.productCancellationInFlight), 'product-cancel-retry'));
      controls.append(keyed(button('Refresh Task details', loadProductTaskDetail, '', state.productDetailInFlight), 'product-cancel-refresh'));
      controls.append(keyed(button('Discard local retry', discardPendingProductCancellation, '', state.productCancellationInFlight), 'product-cancel-discard'));
      body.append(controls);
      body.append(el('p', { className: 'help', text: 'Discarding removes only this tab retry record; it does not withdraw the original request.' }));
      return card('Cancellation request awaiting confirmation', 'Exact retry retained', body);
    }
    if (record && record.status === 'CONFIRMED') {
      const body = el('div', { className: 'runtime-summary' });
      body.append(el('div', { className: 'detail-status' }, [statusBadge(record.receipt.request_status)]));
      body.append(el('p', { text: 'The cancellation request was recorded. This does not confirm that the Task was canceled or that a provider stopped.' }));
      body.append(el('p', { className: 'help', text: 'If Runtime is stopped or stopping, the request remains queued until a later START. Task state comes from the current detail read.' }));
      body.append(el('div', { className: 'fact-row' }, [el('strong', { text: 'Request recorded' }), el('span', { text: record.receipt.recorded_at })]));
      if (state.productCancellationStorageError) body.append(el('p', { className: 'inline-message error', role: 'alert', text: state.productCancellationStorageError }));
      const controls = el('div', { className: 'actions' });
      controls.append(keyed(button('Refresh Task details', loadProductTaskDetail, '', state.productDetailInFlight), 'product-cancel-refresh'));
      controls.append(keyed(button('Close receipt and continue', closeProductCancellationReceipt, '', state.productCancellationInFlight), 'product-cancel-close'));
      body.append(controls);
      return card('Cancellation request recorded', 'REQUESTED is not Task status', body);
    }
    if (state.productCancellationStorageError) {
      const body = el('div', { className: 'runtime-summary' }, [
        el('p', { className: 'inline-message error', role: 'alert', text: state.productCancellationStorageError }),
      ]);
      if (state.productCancellationError) body.append(el('p', { className: 'inline-message error', role: 'alert', text: state.productCancellationError }));
      body.append(keyed(button('Retry tab storage check', () => {
        restoreProductCancellationRecord();
        renderProductCancellationState();
      }), 'product-cancel-storage-retry'));
      return card('Cancellation request unavailable', 'Retry protection', body);
    }
    if (!detail) return null;
    const task = detail.task;
    const terminal = ['COMPLETED', 'FAILED', 'CANCELLED'].includes(task.state);
    const knownState = ['PENDING', 'RUNNING', 'WAITING_FOR_QUOTA', 'WAITING_FOR_APPROVAL', 'RECOVERING', 'COMPLETED', 'FAILED', 'CANCELLED'].includes(task.state);
    const unavailable = !knownState || terminal || state.productDetailInFlight || state.productDetailError || !productDetailMatchesSelection();
    const body = el('div', { className: 'runtime-summary' }, [
      el('p', { className: 'help', text: 'This requests cancellation of the selected Task. It does not reverse work already completed.' }),
    ]);
    if (state.productCancellationError) body.append(el('p', { className: 'inline-message error', role: 'alert', text: state.productCancellationError }));
    if (terminal) {
      body.append(el('p', { className: 'inline-message subtle', role: 'status', text: 'This Task is already in a terminal state. A new cancellation request is unavailable.' }));
    } else if (!knownState || state.productDetailError) {
      body.append(el('p', { className: 'inline-message warning', role: 'status', text: 'The current Task state could not be verified. Refresh details before requesting cancellation.' }));
    } else if (state.productDetailInFlight) {
      body.append(el('p', { className: 'inline-message pending', role: 'status', text: 'Refreshing Task details. Cancellation is disabled until that read finishes.' }));
    } else {
      body.append(el('p', { className: 'help', text: 'If Runtime is stopped or stopping, the request waits until it starts again.' }));
    }
    body.append(keyed(button('Request cancellation', () => requestProductCancellation(detail), '', unavailable), 'product-request-cancel'));
    return card('Request Task cancellation', 'Cancellation request', body);
  }

  function renderProductResumePanel(detail) {
    if (state.productResumeRecordError) {
      return card('Resume request needs attention', 'Retry protection', el('div', { className: 'runtime-summary' }, [
        el('p', { className: 'inline-message error', role: 'alert', text: state.productResumeRecordError }),
        el('p', { className: 'inline-message warning', role: 'note', text: 'The original request may still be retained. Clearing local data does not withdraw it.' }),
        keyed(button('Discard invalid local record', discardInvalidProductResume), 'product-resume-discard-invalid'),
      ]));
    }
    const record = state.productResumeRecord;
    if (record && !productResumeMatchesSelection(record)) {
      const body = el('div', { className: 'runtime-summary' }, [
        el('p', { className: 'inline-message warning', role: 'status', text: 'A resume request for another Task needs attention. Its details are hidden here.' }),
      ]);
      if (state.productProjects.some(item => item.project_id === record.project_id)) {
        body.append(keyed(button('Return to original Task', () => returnToProductResumeTask(record.project_id, record.task_id)), 'product-resume-return'));
      } else {
        body.append(el('p', { className: 'help', text: 'The original Project is unavailable. Retry protection remains active.' }));
      }
      return card('Another Task resume needs attention', 'Request details hidden', body);
    }
    if (record && record.status === 'PENDING') {
      const body = el('div', { className: 'runtime-summary' });
      body.append(el('p', { className: 'inline-message warning', role: 'status', text: 'No receipt is confirmed. The request may already be retained. Retry sends the exact saved request and ID.' }));
      body.append(el('p', { className: 'help', text: 'A resume request asks the owner to recover or continue the Task. It does not confirm that work started. If Runtime is stopped or stopping, it waits until a later START.' }));
      if (state.productResumeError) body.append(el('p', { className: 'inline-message error', role: 'alert', text: state.productResumeError }));
      if (state.productResumeStorageError) body.append(el('p', { className: 'inline-message error', role: 'alert', text: state.productResumeStorageError }));
      const controls = el('div', { className: 'actions' });
      controls.append(keyed(button(state.productResumeInFlight ? 'Sending exact request...' : 'Retry exact request', retryProductResume, 'primary', state.productResumeInFlight), 'product-resume-retry'));
      controls.append(keyed(button('Refresh Task details', loadProductTaskDetail, '', state.productDetailInFlight), 'product-resume-refresh'));
      controls.append(keyed(button('Discard local retry', discardPendingProductResume, '', state.productResumeInFlight), 'product-resume-discard'));
      body.append(controls);
      body.append(el('p', { className: 'help', text: 'Discarding removes only this tab retry record; it does not withdraw the original request.' }));
      return card('Resume request awaiting confirmation', 'Exact retry retained', body);
    }
    if (record && record.status === 'CONFIRMED' && record.receipt.delivery_state === 'UNRESOLVED') {
      const body = el('div', { className: 'runtime-summary' }, [
        el('div', { className: 'detail-status' }, [statusBadge('UNRESOLVED')]),
        el('p', { className: 'inline-message warning', role: 'status', text: 'The owner could not safely determine whether this resume request was delivered. Do not retry it or create another resume request until the Task has been reconciled.' }),
        el('p', { className: 'help', text: 'This receipt is not Task state. Task state comes only from the current Task detail read.' }),
        el('div', { className: 'fact-row' }, [el('strong', { text: 'Request recorded' }), el('span', { text: record.receipt.recorded_at })]),
        keyed(button('Refresh Task details', loadProductTaskDetail, '', state.productDetailInFlight), 'product-resume-refresh'),
      ]);
      if (state.productResumeStorageError) body.append(el('p', { className: 'inline-message error', role: 'alert', text: state.productResumeStorageError }));
      if (state.productResumeError) body.append(el('p', { className: 'inline-message error', role: 'alert', text: state.productResumeError }));
      return card('Resume request unresolved', 'No safe retry', body);
    }
    if (record && record.status === 'CONFIRMED' && record.receipt.delivery_state === 'QUEUED') {
      const body = el('div', { className: 'runtime-summary' });
      body.append(el('div', { className: 'detail-status' }, [statusBadge('QUEUED')]));
      body.append(el('p', { text: 'The request is queued for the owner. This does not mean that the Task is running.' }));
      body.append(el('p', { className: 'help', text: 'If Runtime is stopped or stopping, the request waits until a later START. Check status by replaying the exact saved request and ID.' }));
      body.append(el('div', { className: 'fact-row' }, [el('strong', { text: 'Request recorded' }), el('span', { text: record.receipt.recorded_at })]));
      if (state.productResumeError) body.append(el('p', { className: 'inline-message error', role: 'alert', text: state.productResumeError }));
      if (state.productResumeStorageError) body.append(el('p', { className: 'inline-message error', role: 'alert', text: state.productResumeStorageError }));
      const controls = el('div', { className: 'actions' });
      controls.append(keyed(button(state.productResumeInFlight ? 'Checking request status...' : 'Check request status', retryProductResume, '', state.productResumeInFlight), 'product-resume-status'));
      controls.append(keyed(button('Refresh Task details', loadProductTaskDetail, '', state.productDetailInFlight), 'product-resume-refresh'));
      body.append(controls);
      return card('Resume request queued', 'Delivery is not Task state', body);
    }
    if (record && record.status === 'CONFIRMED' && record.receipt.delivery_state === 'DELIVERED') {
      const body = el('div', { className: 'runtime-summary' }, [
        el('div', { className: 'detail-status' }, [statusBadge('DELIVERED')]),
        el('p', { text: 'The owner delivered this resume request. This receipt does not report whether the Task is running or finished.' }),
        el('p', { className: 'help', text: 'Task state comes only from the current detail read.' }),
        el('div', { className: 'fact-row' }, [el('strong', { text: 'Request recorded' }), el('span', { text: record.receipt.recorded_at })]),
        keyed(button('Refresh Task details', loadProductTaskDetail, '', state.productDetailInFlight), 'product-resume-refresh'),
        keyed(button('Close receipt and continue', closeProductResumeReceipt), 'product-resume-close'),
      ]);
      if (state.productResumeStorageError) body.append(el('p', { className: 'inline-message error', role: 'alert', text: state.productResumeStorageError }));
      if (state.productResumeError) body.append(el('p', { className: 'inline-message error', role: 'alert', text: state.productResumeError }));
      return card('Resume request delivered', 'Delivery is not Task outcome', body);
    }
    if (state.productResumeStorageError) {
      const body = el('div', { className: 'runtime-summary' }, [
        el('p', { className: 'inline-message error', role: 'alert', text: state.productResumeStorageError }),
      ]);
      if (state.productResumeError) body.append(el('p', { className: 'inline-message error', role: 'alert', text: state.productResumeError }));
      body.append(keyed(button('Retry tab storage check', () => {
        restoreProductResumeRecord();
        renderProductResumeState();
      }), 'product-resume-storage-retry'));
      return card('Resume request unavailable', 'Retry protection', body);
    }
    if (!detail) return null;
    const task = detail.task;
    const eligibleStates = ['PENDING', 'RUNNING', 'WAITING_FOR_QUOTA', 'RECOVERING'];
    const terminal = ['COMPLETED', 'FAILED', 'CANCELLED'].includes(task.state);
    const eligible = eligibleStates.includes(task.state);
    const unavailable = !eligible || terminal || state.productDetailInFlight || state.productDetailError ||
      !productDetailMatchesSelection();
    const body = el('div', { className: 'runtime-summary' }, [
      el('p', { className: 'help', text: 'This asks the Product owner to recover or continue this exact Task. It does not start Runtime or guarantee that work begins.' }),
    ]);
    if (state.productResumeError) body.append(el('p', { className: 'inline-message error', role: 'alert', text: state.productResumeError }));
    if (terminal) {
      body.append(el('p', { className: 'inline-message subtle', role: 'status', text: 'This Task is already in a terminal state. A resume request is unavailable.' }));
    } else if (task.state === 'WAITING_FOR_APPROVAL') {
      body.append(el('p', { className: 'inline-message subtle', role: 'status', text: 'Resume requests are unavailable while this Task is waiting for approval.' }));
    } else if (!eligible || state.productDetailError) {
      body.append(el('p', { className: 'inline-message warning', role: 'status', text: 'The current Task state could not be verified. Refresh details before requesting resume.' }));
    } else if (state.productDetailInFlight) {
      body.append(el('p', { className: 'inline-message pending', role: 'status', text: 'Refreshing Task details. Resume is disabled until that read finishes.' }));
    } else {
      body.append(el('p', { className: 'help', text: 'If Runtime is stopped or stopping, the request remains queued until a later START. This view does not infer Runtime state.' }));
    }
    body.append(keyed(button('Request resume', () => requestProductResume(detail), '', unavailable), 'product-request-resume'));
    return card('Request Task resume', 'Queue intent only', body);
  }

  function validateProductProjects(projects) {
    if (!Array.isArray(projects) || projects.length > 16) throw new Error('The Product Project response is invalid.');
    const ids = new Set();
    projects.forEach(project => {
      if (!project || typeof project.project_id !== 'string' || !project.project_id ||
          typeof project.name !== 'string' || !Number.isInteger(project.config_revision) ||
          project.config_revision < 1 || ids.has(project.project_id)) {
        throw new Error('The Product Project response is invalid.');
      }
      ids.add(project.project_id);
    });
    return projects;
  }

  function validOpaqueProductId(value) {
    return typeof value === 'string' && value.length <= 64 &&
      /^[a-z][a-z0-9]*(?:[._-][a-z0-9]+)*$/.test(value);
  }

  function validGitCommitId(value) {
    return typeof value === 'string' && /^(?:[0-9a-f]{40}|[0-9a-f]{64})$/.test(value);
  }

  function validateProductReceipt(response, record) {
    const receipt = response && response.task;
    if (!receipt || receipt.project_id !== record.project_id ||
        receipt.client_request_id !== record.client_request_id ||
        !validOpaqueProductId(receipt.task_id) || !validOpaqueProductId(receipt.snapshot_id) ||
        !['QUEUED', 'RECONCILED'].includes(receipt.delivery_state) ||
        receipt.task_state !== null || typeof receipt.recorded_at !== 'string' ||
        !Number.isFinite(Date.parse(receipt.recorded_at))) {
      throw new Error('The submission receipt could not be matched to this request.');
    }
    if (receipt.delivery_state === 'QUEUED' &&
        (receipt.task_revision !== null || receipt.initial_run_id !== null)) {
      throw new Error('The queued submission receipt is inconsistent.');
    }
    if (receipt.delivery_state === 'RECONCILED' &&
        (!Number.isInteger(receipt.task_revision) || receipt.task_revision < 1 ||
         !validOpaqueProductId(receipt.initial_run_id))) {
      throw new Error('The reconciled submission receipt is inconsistent.');
    }
    return {
      project_id: receipt.project_id,
      client_request_id: receipt.client_request_id,
      task_id: receipt.task_id,
      snapshot_id: receipt.snapshot_id,
      delivery_state: receipt.delivery_state,
      task_state: null,
      task_revision: receipt.task_revision,
      initial_run_id: receipt.initial_run_id,
      recorded_at: receipt.recorded_at,
    };
  }

  function validateStoredProductSubmission(value) {
    if (!value || value.version !== 1 || !['PENDING', 'CONFIRMED'].includes(value.status) ||
        !validOpaqueProductId(value.project_id) || !Number.isInteger(value.project_revision) ||
        value.project_revision < 1 || !validOpaqueProductId(value.client_request_id) ||
        typeof value.body_json !== 'string' || value.body_json.length > 20000) {
      throw new Error('saved submission identity is invalid');
    }
    const body = JSON.parse(value.body_json);
    const bodyKeys = body && Object.keys(body).sort().join(',');
    const legacyBodyKeys = 'acceptance_criteria,client_request_id,constraints,expected_project_revision,goal';
    const titledBodyKeys = 'acceptance_criteria,client_request_id,constraints,display_title,expected_project_revision,goal';
    if (!body || (bodyKeys !== legacyBodyKeys && bodyKeys !== titledBodyKeys) ||
        (bodyKeys === titledBodyKeys && !validProductDisplayTitle(body.display_title)) ||
        body.expected_project_revision !== value.project_revision ||
        body.client_request_id !== value.client_request_id || typeof body.goal !== 'string' ||
        !body.goal.trim() || body.goal.length > 5000 ||
        !Array.isArray(body.acceptance_criteria) || body.acceptance_criteria.length < 1 ||
        body.acceptance_criteria.length > 500 ||
        !body.acceptance_criteria.every(item => typeof item === 'string' && item.trim() && item.length <= 8000) ||
        body.acceptance_criteria.reduce((total, item) => total + item.length, 0) > 8000 ||
        !Array.isArray(body.constraints) ||
        body.constraints.length > 500 ||
        !body.constraints.every(item => typeof item === 'string' && item.trim() && item.length <= 4000) ||
        body.constraints.reduce((total, item) => total + item.length, 0) > 4000) {
      throw new Error('saved submission body is invalid');
    }
    if (value.status === 'CONFIRMED') {
      const receipt = validateProductReceipt({ task: value.receipt }, value);
      return { ...value, receipt, parsed_body: body };
    }
    return { ...value, parsed_body: body };
  }

  function restoreProductSubmissionRecord() {
    state.productSubmissionRecordError = null;
    state.productSubmissionStorageError = null;
    let serialized;
    try {
      serialized = sessionStorage.getItem(productSubmissionStorageKey);
    } catch (error) {
      state.productSubmissionStorageError = 'Tab storage is unavailable. New requests are disabled until saved retry state can be read.';
      state.productSubmissionRecord = null;
      return;
    }
    if (serialized === null) {
      state.productSubmissionRecord = null;
      return;
    }
    try {
      state.productSubmissionRecord = validateStoredProductSubmission(JSON.parse(serialized));
    } catch (error) {
      state.productSubmissionRecordError = 'Saved retry data is invalid. New requests are disabled to avoid losing its identity.';
      state.productSubmissionRecord = null;
    }
  }

  function saveProductSubmissionRecord(record) {
    let validated;
    try {
      validated = validateStoredProductSubmission(record);
    } catch (error) {
      state.productSubmissionError = 'The saved request failed local validation.';
      return false;
    }
    try {
      sessionStorage.setItem(productSubmissionStorageKey, JSON.stringify(record));
      if (sessionStorage.getItem(productSubmissionStorageKey) !== JSON.stringify(record)) {
        throw new Error('tab storage did not preserve the saved request');
      }
      state.productSubmissionRecord = validated;
      state.productSubmissionRecordError = null;
      state.productSubmissionStorageError = null;
      return true;
    } catch (error) {
      state.productSubmissionStorageError = 'The saved request could not be confirmed in this tab.';
      return false;
    }
  }

  function clearProductSubmissionRecord() {
    try {
      sessionStorage.removeItem(productSubmissionStorageKey);
      state.productSubmissionRecord = null;
      state.productSubmissionRecordError = null;
      state.productSubmissionStorageError = null;
      state.productSubmissionError = null;
      return true;
    } catch (error) {
      state.productSubmissionStorageError = 'Tab storage could not clear the saved request. It remains locked to prevent a duplicate.';
      return false;
    }
  }

  function validateProductCancellationReceipt(response, record) {
    const receipt = response && response.cancellation;
    if (!receipt || receipt.project_id !== record.project_id || receipt.task_id !== record.task_id ||
        receipt.client_request_id !== record.client_request_id ||
        !Number.isInteger(receipt.sequence) || receipt.sequence < 1 ||
        receipt.request_status !== 'REQUESTED' || typeof receipt.recorded_at !== 'string' ||
        !Number.isFinite(Date.parse(receipt.recorded_at))) {
      throw new Error('The cancellation receipt could not be matched to this request.');
    }
    return {
      project_id: receipt.project_id,
      task_id: receipt.task_id,
      client_request_id: receipt.client_request_id,
      sequence: receipt.sequence,
      request_status: 'REQUESTED',
      recorded_at: receipt.recorded_at,
    };
  }

  function validateStoredProductCancellation(value) {
    const expectedKeys = value && value.status === 'CONFIRMED' ?
      'body_json,client_request_id,project_id,receipt,status,task_id,version' :
      'body_json,client_request_id,project_id,status,task_id,version';
    if (!value || Object.keys(value).sort().join(',') !== expectedKeys || value.version !== 1 ||
        !['PENDING', 'CONFIRMED'].includes(value.status) ||
        !validOpaqueProductId(value.project_id) || !validOpaqueProductId(value.task_id) ||
        !validOpaqueProductId(value.client_request_id) || typeof value.body_json !== 'string' ||
        value.body_json.length > 256) {
      throw new Error('saved cancellation identity is invalid');
    }
    const body = JSON.parse(value.body_json);
    if (!body || Object.keys(body).sort().join(',') !== 'client_request_id' ||
        body.client_request_id !== value.client_request_id) {
      throw new Error('saved cancellation body is invalid');
    }
    if (value.status === 'CONFIRMED') {
      return { ...value, receipt: validateProductCancellationReceipt({ cancellation: value.receipt }, value) };
    }
    return value;
  }

  function restoreProductCancellationRecord() {
    state.productCancellationRecordError = null;
    state.productCancellationStorageError = null;
    state.productCancellationError = null;
    let serialized;
    try {
      serialized = sessionStorage.getItem(productCancellationStorageKey);
    } catch (error) {
      state.productCancellationStorageError = 'Tab storage is unavailable. Cancellation retry is disabled until saved state can be read.';
      state.productCancellationRecord = null;
      return;
    }
    if (serialized === null) {
      state.productCancellationRecord = null;
      return;
    }
    try {
      state.productCancellationRecord = validateStoredProductCancellation(JSON.parse(serialized));
    } catch (error) {
      state.productCancellationRecordError = 'Saved cancellation data is invalid. New cancellation requests are disabled to protect its identity.';
      state.productCancellationRecord = null;
    }
  }

  function saveProductCancellationRecord(record) {
    let validated;
    try {
      validated = validateStoredProductCancellation(record);
    } catch (error) {
      state.productCancellationError = 'The saved cancellation request failed local validation.';
      return false;
    }
    try {
      const serialized = JSON.stringify(record);
      sessionStorage.setItem(productCancellationStorageKey, serialized);
      if (sessionStorage.getItem(productCancellationStorageKey) !== serialized) {
        throw new Error('tab storage did not preserve the cancellation request');
      }
      state.productCancellationRecord = validated;
      state.productCancellationRecordError = null;
      state.productCancellationStorageError = null;
      return true;
    } catch (error) {
      state.productCancellationStorageError = 'The saved cancellation request could not be confirmed in this tab.';
      return false;
    }
  }

  function clearProductCancellationRecord() {
    try {
      sessionStorage.removeItem(productCancellationStorageKey);
      state.productCancellationRecord = null;
      state.productCancellationRecordError = null;
      state.productCancellationStorageError = null;
      state.productCancellationError = null;
      return true;
    } catch (error) {
      state.productCancellationStorageError = 'Tab storage could not clear the local cancellation record.';
      return false;
    }
  }

  function validateProductResumeReceipt(response, record) {
    const receipt = response && response.resume;
    if (!receipt || receipt.project_id !== record.project_id || receipt.task_id !== record.task_id ||
        receipt.client_request_id !== record.client_request_id ||
        !Number.isInteger(receipt.sequence) || receipt.sequence < 1 ||
        !['QUEUED', 'DELIVERED', 'UNRESOLVED'].includes(receipt.delivery_state) ||
        typeof receipt.recorded_at !== 'string' || !Number.isFinite(Date.parse(receipt.recorded_at))) {
      throw new Error('The resume receipt could not be matched to this request.');
    }
    return {
      project_id: receipt.project_id,
      task_id: receipt.task_id,
      client_request_id: receipt.client_request_id,
      sequence: receipt.sequence,
      delivery_state: receipt.delivery_state,
      recorded_at: receipt.recorded_at,
    };
  }

  function validateStoredProductResume(value) {
    const expectedKeys = value && value.status === 'CONFIRMED' ?
      'body_json,client_request_id,project_id,receipt,status,task_id,version' :
      'body_json,client_request_id,project_id,status,task_id,version';
    if (!value || Object.keys(value).sort().join(',') !== expectedKeys || value.version !== 1 ||
        !['PENDING', 'CONFIRMED'].includes(value.status) ||
        !validOpaqueProductId(value.project_id) || !validOpaqueProductId(value.task_id) ||
        !validOpaqueProductId(value.client_request_id) || typeof value.body_json !== 'string' ||
        value.body_json.length > 256) {
      throw new Error('saved resume identity is invalid');
    }
    const body = JSON.parse(value.body_json);
    if (!body || Object.keys(body).sort().join(',') !== 'client_request_id' ||
        body.client_request_id !== value.client_request_id) {
      throw new Error('saved resume body is invalid');
    }
    if (value.status === 'CONFIRMED') {
      return { ...value, receipt: validateProductResumeReceipt({ resume: value.receipt }, value) };
    }
    return value;
  }

  function restoreProductResumeRecord() {
    state.productResumeRecordError = null;
    state.productResumeStorageError = null;
    state.productResumeError = null;
    let serialized;
    try {
      serialized = sessionStorage.getItem(productResumeStorageKey);
    } catch (error) {
      state.productResumeStorageError = 'Tab storage is unavailable. Resume retry is disabled until saved state can be read.';
      state.productResumeRecord = null;
      return;
    }
    if (serialized === null) {
      state.productResumeRecord = null;
      return;
    }
    try {
      state.productResumeRecord = validateStoredProductResume(JSON.parse(serialized));
    } catch (error) {
      state.productResumeRecordError = 'Saved resume data is invalid. New resume requests are disabled to protect its identity.';
      state.productResumeRecord = null;
    }
  }

  function saveProductResumeRecord(record) {
    let validated;
    try {
      validated = validateStoredProductResume(record);
    } catch (error) {
      state.productResumeError = 'The saved resume request failed local validation.';
      return false;
    }
    try {
      const serialized = JSON.stringify(record);
      sessionStorage.setItem(productResumeStorageKey, serialized);
      if (sessionStorage.getItem(productResumeStorageKey) !== serialized) {
        throw new Error('tab storage did not preserve the resume request');
      }
      state.productResumeRecord = validated;
      state.productResumeRecordError = null;
      state.productResumeStorageError = null;
      return true;
    } catch (error) {
      state.productResumeStorageError = 'The saved resume request could not be confirmed in this tab.';
      return false;
    }
  }

  function clearProductResumeRecord() {
    try {
      sessionStorage.removeItem(productResumeStorageKey);
      state.productResumeRecord = null;
      state.productResumeRecordError = null;
      state.productResumeStorageError = null;
      state.productResumeError = null;
      return true;
    } catch (error) {
      state.productResumeStorageError = 'Tab storage could not clear the local resume record.';
      return false;
    }
  }

  async function loadProductProjects() {
    state.mode = 'product-loading';
    state.productProjectsError = null;
    updateSelector();
    try {
      const result = await api('/product/projects');
      state.productProjects = validateProductProjects(result.projects);
      restoreProductSubmissionRecord();
      restoreProductCancellationRecord();
      restoreProductResumeRecord();
      restoreProductReviewDecisionRecord();
      restoreProductRuntimeCommandRecord();
      if (!state.productProjects.some(item => item.project_id === state.productProjectId)) {
        state.productProjectId = state.productProjects[0] ? state.productProjects[0].project_id : '';
      }
      try { if (state.productProjectId) localStorage.setItem('harness-ui-product-project', state.productProjectId); } catch (error) {}
      state.mode = 'product';
      updateSelector();
      return true;
    } catch (error) {
      state.mode = 'product-error';
      state.productProjects = [];
      state.productProjectId = '';
      state.productProjectsError = describeError(error);
      updateSelector();
      return false;
    }
  }

  function selectedProductProject() {
    return state.productProjects.find(item => item.project_id === state.productProjectId) || null;
  }

  function productTasksContextIs(projectId, request) {
    return state.mode === 'product' && !state.productTaskScopeError && state.productProjectId === projectId &&
      state.productListRequest === request && activeRoute() === 'tasks';
  }

  async function loadProductTasks() {
    const project = selectedProductProject();
    if (state.mode !== 'product' || state.productTaskScopeError || !project || activeRoute() !== 'tasks') return;
    const cursor = state.productTaskPageStarts[state.productTaskPageIndex] || null;
    const flightKey = project.project_id + '|' + state.productTaskPageIndex + '|' + (cursor || 'first');
    if (state.productListInFlight === flightKey) return;
    const request = ++state.productListRequest;
    state.productListInFlight = flightKey;
    state.productTasksLoading = true;
    state.productTasksError = null;
    state.productTaskNextCursor = null;
    const focusedKey = document.activeElement.getAttribute('data-focus-key');
    renderKeepingFocus(app, renderProductTasks);
    if (focusedKey === 'product-previous-page' || focusedKey === 'product-next-page') {
      app.querySelector('[data-focus-key="product-refresh-tasks"]').focus({ preventScroll: true });
    }
    const query = '?limit=32' + (cursor ? '&cursor=' + encodeURIComponent(cursor) : '');
    try {
      const result = await api('/product/projects/' + encodeURIComponent(project.project_id) + '/tasks' + query);
      if (!productTasksContextIs(project.project_id, request)) return;
      if (!result || !Array.isArray(result.tasks) || result.tasks.length > 32 ||
          !(result.next_cursor === null || typeof result.next_cursor === 'string')) {
        throw new Error('The Product Task page response is invalid.');
      }
      if (result.tasks.some(task => !task || task.project_id !== project.project_id ||
          typeof task.task_id !== 'string' || typeof task.task_state !== 'string')) {
        throw new Error('The Product Task page response is invalid.');
      }
      state.productTasks = result.tasks;
      state.productTaskNextCursor = result.next_cursor;
      state.productTasksStale = false;
      state.productTasksError = null;
    } catch (error) {
      if (!productTasksContextIs(project.project_id, request)) return;
      state.productTasksError = describeError(error);
      state.productTasksStale = state.productTasks !== null;
    } finally {
      if (state.productListRequest === request) {
        state.productTasksLoading = false;
        state.productListInFlight = null;
        if (state.mode === 'product' && state.productProjectId === project.project_id && activeRoute() === 'tasks') {
          renderProductTasksAfterRead();
        }
      }
    }
  }

  function renderProductTasksAfterRead() {
    const focusWasRefresh = app.contains(document.activeElement) &&
      document.activeElement.getAttribute('data-focus-key') === 'product-refresh-tasks';
    const preferredKey = state.productPageFocusKey;
    renderKeepingFocus(app, () => renderProductTasks());
    if (focusWasRefresh && preferredKey) {
      const alternateKey = preferredKey === 'product-next-page' ? 'product-previous-page' :
        preferredKey === 'product-previous-page' ? 'product-next-page' : 'product-refresh-tasks';
      const preferred = app.querySelector('[data-focus-key="' + preferredKey + '"]');
      const alternate = app.querySelector('[data-focus-key="' + alternateKey + '"]');
      const refresh = app.querySelector('[data-focus-key="product-refresh-tasks"]');
      const target = preferred && !preferred.disabled ? preferred :
        alternate && !alternate.disabled ? alternate : refresh;
      if (target && !target.disabled) target.focus({ preventScroll: true });
    }
    state.productPageFocusKey = null;
  }

  function productDetailMatchesSelection() {
    return Boolean(!state.productTaskScopeError && state.productDetail && state.productDetail.task &&
      state.productDetail.task.project_id === state.productProjectId &&
      state.productDetail.task.task_id === state.selectedSubmission);
  }

  function productDetailContextIs(projectId, taskId, request) {
    return state.mode === 'product' && !state.productTaskScopeError && state.productProjectId === projectId &&
      state.selectedSubmission === taskId && state.productDetailRequest === request &&
      activeRoute() === 'task-detail';
  }

  async function loadProductTaskDetail() {
    const project = selectedProductProject();
    const taskId = state.selectedSubmission;
    if (state.mode !== 'product' || state.productTaskScopeError || !project ||
        !validOpaqueProductId(taskId) || activeRoute() !== 'task-detail') return;
    const flightKey = project.project_id + '|' + taskId;
    if (state.productDetailInFlight === flightKey) return;
    const request = ++state.productDetailRequest;
    invalidateProductReviewReport();
    if (!state.productReviewDecisionRecord) state.productReviewDecisionError = null;
    state.productDetailInFlight = flightKey;
    state.productDetailError = null;
    const detailTarget = document.getElementById('productDetailBody');
    if (detailTarget) renderKeepingFocus(detailTarget, () => renderProductTaskDetailBody(detailTarget));
    try {
      const result = await api('/product/projects/' + encodeURIComponent(project.project_id) +
        '/tasks/' + encodeURIComponent(taskId));
      if (!productDetailContextIs(project.project_id, taskId, request)) return;
      if (!result || !result.task || result.task.project_id !== project.project_id ||
          result.task.task_id !== taskId || !Array.isArray(result.task.acceptance_criteria) ||
          !Array.isArray(result.task.constraints) || !Array.isArray(result.artifacts) ||
          !['PENDING', 'RUNNING', 'WAITING_FOR_QUOTA', 'WAITING_FOR_APPROVAL', 'RECOVERING', 'COMPLETED', 'FAILED', 'CANCELLED'].includes(result.task.state) ||
          !(result.current_run === null || typeof result.current_run === 'object')) {
        throw new Error('The Product Task detail response is invalid.');
      }
      const artifactSummaries = validateProductArtifactSummaries(result.artifacts);
      state.productDetail = {
        ...result,
        artifacts: artifactSummaries.items,
        artifact_metadata_error: artifactSummaries.error,
      };
      state.productDetailError = null;
    } catch (error) {
      if (!productDetailContextIs(project.project_id, taskId, request)) return;
      state.productDetail = null;
      state.productDetailError = describeError(error);
    } finally {
      if (state.productDetailRequest === request) {
        state.productDetailInFlight = null;
        const target = document.getElementById('productDetailBody');
        if (target) renderKeepingFocus(target, () => renderProductTaskDetailBody(target));
      }
    }
  }

  function renderOverview() {
    app.append(heading('Workspace', 'Control Plane overview', 'Review local Runtime state and move into a project-scoped workflow.', keyed(button('Refresh status', readRuntime, '', state.busy), 'refresh')));
    const grid = el('div', { className: 'grid overview-grid' });
    const runtimeBody = el('div', { className: 'runtime-summary' });
    if (state.runtime) {
      const stateLine = el('div', { className: 'runtime-state' });
      const owner = ownerView(state.runtime);
      stateLine.append(statusBadge(owner.badge, owner.basis), el('span', { className: 'muted', text: 'Generation ' + (state.runtime.generation === null ? 'unknown' : state.runtime.generation) }));
      runtimeBody.append(stateLine);
      if (owner.message) runtimeBody.append(el('p', { className: 'inline-message warning', role: 'status', text: owner.message }));
      runtimeBody.append(el('p', { className: 'help', text: 'Process observation: ' + (state.runtime.process || 'unknown') + '. Owner lock: ' + (state.runtime.lock || 'unknown') + '.' }));
      if (state.runtime.recovery_only) runtimeBody.append(el('p', { className: 'inline-message warning', text: 'Recovery-only mode is active. New work may be refused.' }));
      if (state.runtime.start_command && state.runtime.start_command.outcome === 'PENDING') runtimeBody.append(el('p', { className: 'inline-message warning', text: 'START is pending. The outcome remains pending until a later status read confirms it.' }));
      if (state.runtime.stop_command && state.runtime.stop_command.outcome === 'PENDING') runtimeBody.append(el('p', { className: 'inline-message warning', text: 'STOP is pending. The outcome remains pending until a later status read confirms it.' }));
    } else {
      runtimeBody.append(el('p', { className: 'inline-message warning', text: state.runtimeError || 'Runtime status is unknown.' }));
    }
    const commands = el('div', { className: 'actions' });
    const commandPending = ['PENDING'].includes((state.runtime && state.runtime.start_command && state.runtime.start_command.outcome) || '') || ['PENDING'].includes((state.runtime && state.runtime.stop_command && state.runtime.stop_command.outcome) || '');
    const owner = state.runtime ? ownerView(state.runtime) : null;
    const startBlocked = !owner || owner.startBlocked;
    const stopBlocked = !owner || owner.stopBlocked;
    const start = button('Start Runtime', () => sendRuntimeCommand('start'), 'primary', state.busy || commandPending || startBlocked);
    const stop = button('Stop Runtime', () => sendRuntimeCommand('stop'), '', state.busy || commandPending || stopBlocked);
    keyed(start, 'start');
    keyed(stop, 'stop');
    const startControl = el('div', { className: 'command-control' }, [start]);
    const stopControl = el('div', { className: 'command-control' }, [stop]);
    if (commandPending || startBlocked) startControl.append(el('span', { className: 'help', text: commandPending ? 'A Runtime command is pending.' : !owner ? 'Runtime status is unknown.' : owner.startReason }));
    if (commandPending || stopBlocked) stopControl.append(el('span', { className: 'help', text: commandPending ? 'A Runtime command is pending.' : !owner ? 'Runtime status is unknown.' : owner.stopReason }));
    commands.append(startControl, stopControl);
    runtimeBody.append(commands, el('p', { className: 'help', text: 'Runtime lifecycle is separate from Task submission. Provider quota and reset time are unknown.' }));
    grid.append(card('Fixture Runtime', 'Offline execution', runtimeBody));

    const projectBody = el('div', { className: 'project-summary' });
    projectBody.append(el('p', { text: state.projects.length + ' project record' + (state.projects.length === 1 ? '' : 's') + ' available in this fixture root.' }));
    projectBody.append(keyed(button('Configure project', () => navigate('configuration'), 'primary', false), 'configure'));
    grid.append(card('Projects', 'Configuration', projectBody));
    app.append(grid);

    const taskCard = el('article', { className: 'card domain-card' });
    taskCard.append(el('div', { className: 'eyebrow', text: 'Tasks' }), el('h2', { text: 'Project-scoped task history' }), el('p', { text: state.projectId ? 'Inspect verified results, evaluation reports and cancellation status for the selected project.' : 'Choose or create a project before viewing its Tasks.' }));
    taskCard.append(keyed(button('Open Board', () => navigate('tasks'), '', !state.projectId), 'open-tasks'));
    app.append(el('div', { className: 'grid domain-grid' }, [taskCard]));
  }

  function renderConfiguration() {
    const project = state.currentProject;
    const draft = draftFor(project);
    const actions = el('div', { className: 'actions' });
    if (project) actions.append(button('New project', () => { state.projectId = ''; state.currentProject = null; selector.value = ''; navigate('configuration'); }, '', false));
    app.append(heading('Projects / Instructions', project ? project.name : 'Create a project', project ? 'Edit the selected project. Saved revision r' + project.revision + ' is the source for preview and submission.' : 'Create a fixture project with project, Role and Agent instruction layers.', actions));
    if (project) app.append(el('div', { className: 'revision-line' }, [statusBadge('SAVED'), el('span', { text: project.project_id + ' / revision ' + project.revision })]));

    const grid = el('div', { className: 'grid config-grid' });
    const form = el('form', { className: 'card config-form' });
    form.addEventListener('submit', event => event.preventDefault());
    form.append(el('div', { className: 'eyebrow', text: project ? 'Saved Project revision' : 'New Project' }), el('h2', { text: 'Project instructions' }));
    const fields = [
      field('Project name', 'projectName', draft.name, false, 'Required. Maximum 128 characters.', { maxlength: 128 }),
      field('Project instructions', 'projectInstructions', draft.instructions, true, 'Maximum 4000 characters.'),
      field('Project-Role instructions', 'roleInstructions', draft.project_role_instructions, true, 'Override for the fixture Role. Maximum 4000 characters.'),
      field('Agent instructions', 'agentInstructions', draft.agent_instructions, true, 'Optional override for the fixture Agent. Maximum 4000 characters.'),
    ];
    fields.forEach(item => form.append(item.wrapper));
    const message = el('div', { className: 'form-message', id: 'projectMessage', role: 'status', 'aria-live': 'polite' });
    const actionsRow = el('div', { className: 'actions' });
    const save = button(project ? 'Save new revision' : 'Create project', () => saveProject(project, fields, message, draft), 'primary', state.busy);
    save.type = 'button';
    actionsRow.append(save, el('span', { className: 'save-state', text: draft.dirty ? 'Unsaved draft' : 'No unsaved changes' }));
    form.append(message, actionsRow);
    fields.forEach((item, index) => item.control.addEventListener('input', () => {
      const names = ['name', 'instructions', 'project_role_instructions', 'agent_instructions'];
      draft[names[index]] = item.control.value;
      saveDraft(project ? project.project_id : 'new', draft);
      actionsRow.lastChild.textContent = 'Unsaved draft';
    }));
    grid.append(form);

    const previewBody = el('div', { className: 'preview-pane' });
    previewBody.append(el('p', { className: 'help', text: project ? 'Preview uses saved revision r' + project.revision + '. Unsaved draft text is not included.' : 'Save a project before requesting an effective-context preview.' }));
    const goal = field('Task goal for preview', 'previewGoal', '', true, 'This text is preview input only; it does not submit a Task.', { maxlength: 2000 });
    previewBody.append(goal.wrapper);
    const previewMessage = el('div', { className: 'form-message', id: 'previewMessage', role: 'status', 'aria-live': 'polite' });
    const previewOutput = el('div', { className: 'preview-output', id: 'previewOutput' });
    const previewButton = button('Preview saved revision', () => loadPreview(project, goal.control.value, previewMessage, previewOutput), '', !project || state.busy);
    previewBody.append(el('div', { className: 'actions' }, [previewButton]), previewMessage, previewOutput);
    grid.append(card('Effective context', 'Saved revision preview', previewBody, 'inset-card'));
    app.append(grid);
  }

  function currentProjectPayload(fields) {
    return {
      name: fields[0].control.value,
      instructions: fields[1].control.value,
      project_role_instructions: fields[2].control.value || null,
      agent_instructions: fields[3].control.value || null,
    };
  }

  async function saveProject(project, fields, message, draft) {
    if (state.busy) return;
    state.busy = true;
    // The Project selection when the save was issued. A late response changes the selection, or renders,
    // only while that selection and the configuration route are still current.
    const origin = state.projectId;
    let savedProject = null;
    let refreshFailure = null;
    try {
      const body = currentProjectPayload(fields);
      // The CAS base is the revision the draft was written against, not the revision currently rendered.
      const saved = project ? await api('/projects/' + encodeURIComponent(project.project_id) + '/revisions', { method: 'POST', body: { ...body, expected_revision: draft.baseRevision } }) : await api('/projects', { method: 'POST', body });
      // The save is committed from here on. Later failures are reported apart from the save outcome.
      savedProject = saved;
      clearDraft(project ? project.project_id : 'new');
      state.projects = state.projects.some(item => item.project_id === saved.project_id) ? state.projects.map(item => item.project_id === saved.project_id ? saved : item) : state.projects.concat([saved]);
      if (state.projectId === origin) {
        state.projectId = saved.project_id;
        try { localStorage.setItem('harness-ui-project', state.projectId); } catch (error) {}
        state.currentProject = saved;
      }
      updateSelector();
      try {
        await refreshProjectList();
      } catch (refreshError) {
        refreshFailure = describeError(refreshError);
      }
    } catch (error) {
      const extra = error.extra || {};
      const text = describeError(error) + (extra.current_revision ? ' Current saved revision: ' + extra.current_revision + '.' : '');
      if (!configContextIs(origin)) {
        setNotice('Saving ' + (project ? project.name : 'the new project') + ' did not complete on the current view. ' + text, 'error');
      } else {
        panelMessage(message, text, 'error');
        if (error.code === 'stale_revision' && project) {
          message.append(button('Reload saved project', async () => {
            try {
              const latest = await api('/projects/' + encodeURIComponent(project.project_id));
              if (!configContextIs(project.project_id)) {
                setNotice('The reload of ' + project.name + ' finished after the view changed. Its draft was not changed.', '');
                return;
              }
              state.currentProject = latest;
              state.projects = state.projects.map(item => item.project_id === latest.project_id ? latest : item);
              updateSelector();
              const draft = draftFor(project);
              draft.baseRevision = latest.revision;
              state.drafts.set(project.project_id, draft);
              renderRoute();
              const note = document.getElementById('projectMessage');
              if (note) panelMessage(note, 'Loaded saved revision ' + latest.revision + '. Your draft is still visible and has not been saved.', 'pending');
            } catch (reloadError) {
              if (configContextIs(project.project_id)) panelMessage(message, describeError(reloadError), 'error');
              else setNotice(describeError(reloadError), 'error');
            }
          }, '', false));
        }
      }
    } finally {
      state.busy = false;
      if (savedProject) {
        if (configContextIs(savedProject.project_id)) {
          renderRoute();
          const target = document.getElementById('projectMessage');
          if (target) panelMessage(target, 'Saved project revision ' + savedProject.revision + '.', 'success');
          if (refreshFailure) setNotice('The save is committed, but the follow-up Project list refresh failed: ' + refreshFailure, 'error');
        } else {
          setNotice('Saved project ' + savedProject.name + ' revision ' + savedProject.revision + '. Select it to review the saved configuration.' + (refreshFailure ? ' The follow-up Project list refresh failed: ' + refreshFailure : ''), refreshFailure ? 'error' : '');
        }
      }
      drainTaskRead();
    }
  }

  async function loadPreview(project, goal, message, output) {
    if (!project || state.busy) return;
    state.busy = true;
    output.replaceChildren();
    panelMessage(message, 'Loading saved revision r' + project.revision + '...', 'pending');
    try {
      const params = new URLSearchParams({ revision: String(project.revision), goal });
      const result = await api('/projects/' + encodeURIComponent(project.project_id) + '/preview?' + params.toString());
      if (result.revision !== project.revision) throw new Error('The API returned a different project revision than requested.');
      message.replaceChildren(statusBadge(result.preflight_passed ? 'PREFLIGHT PASS' : 'PREFLIGHT FAIL'), el('span', { className: 'help', text: 'Saved revision r' + result.revision }));
      const preview = result.preview;
      output.append(el('p', { className: 'help', text: preview.ordering_notice }), el('p', { className: 'inline-message warning', text: preview.enforcement_notice }));
      const layers = el('div', { className: 'layer-list' });
      preview.layers.forEach(layer => {
        const section = el('section', { className: 'layer-item' });
        const title = el('div', { className: 'layer-title' });
        title.append(el('strong', { text: layer.position + '. ' + layer.title }), statusBadge(layer.empty ? 'EMPTY' : 'PRESENT'));
        section.append(title, el('div', { className: 'help', text: layer.source + (layer.source_revision === null ? '' : ' / revision ' + layer.source_revision) }), el('pre', { className: 'draft-preview', text: layer.text || 'Empty layer.' }));
        layers.append(section);
      });
      output.append(layers);
      const checks = el('div', { className: 'check-list' });
      preview.preflight.checks.forEach(check => checks.append(el('div', { className: 'check-row' }, [statusBadge(check.status), el('span', { text: check.check_id.replaceAll('_', ' ') + ': ' + check.reason })])));
      output.append(el('h3', { text: 'Preflight checks' }), checks);
    } catch (error) { panelMessage(message, describeError(error), 'error'); }
    finally { state.busy = false; }
  }

  function renderTasks() {
    const project = selectedProject();
    app.append(heading('Workspace / Tasks', 'Tasks', project ? 'Submissions, status and results scoped to ' + project.name + '.' : 'Choose a project to view or submit Tasks.'));
    if (!project) {
      app.append(el('article', { className: 'card empty-state' }, [el('h2', { text: 'No project selected' }), el('p', { text: 'Select or create a project before viewing its Tasks.' }), button('Configure projects', () => navigate('configuration'))]));
      return;
    }
    const grid = el('div', { className: 'grid tasks-grid' });
    const form = el('form', { className: 'card task-form' });
    form.addEventListener('submit', event => event.preventDefault());
    form.append(el('div', { className: 'eyebrow', text: 'Saved revision r' + project.revision }), el('h2', { text: 'Submit a Task' }));
    const goal = field('Task goal', 'taskGoal', '', true, 'Required. Maximum 2000 characters.', { maxlength: 2000 });
    const scenario = el('select', { id: 'taskScenario', name: 'scenario' });
    state.scenarios.forEach(value => scenario.append(el('option', { value, text: value.replaceAll('_', ' ') })));
    const scenarioWrap = el('div', { className: 'field' });
    scenarioWrap.append(el('label', { for: 'taskScenario', text: 'Scenario' }), scenario, el('span', { className: 'help', text: 'Only scenarios enabled by this API build can be submitted.' }));
    const message = el('div', { className: 'form-message', id: 'submitMessage', role: 'status', 'aria-live': 'polite' });
    const controls = el('div', { className: 'actions' });
    const submit = button('Submit Task', () => submitTask(project, goal.control, scenario, message), 'primary', !state.scenarios.length);
    if (!state.scenarios.length) form.append(el('p', { className: 'help', text: 'Task submission is unavailable because this API build enables no scenarios.' }));
    controls.append(submit, button('Preview saved revision', () => navigate('configuration'), '', false));
    form.append(goal.wrapper, scenarioWrap, controls, message);
    goal.control.addEventListener('input', () => state.requestIds.delete(submissionKey(project.project_id, project.revision, goal.control.value, scenario.value)));
    scenario.addEventListener('change', () => state.requestIds.delete(submissionKey(project.project_id, project.revision, goal.control.value, scenario.value)));
    grid.append(form);
    const listBody = el('div', { className: 'task-list-wrap' });
    const listMessage = el('div', { className: 'form-message', id: 'taskListMessage', role: 'status', 'aria-live': 'polite' });
    const rows = el('div', { className: 'task-list', id: 'taskRows' });
    listBody.append(el('div', { className: 'actions' }, [button('Refresh Tasks', loadTasks, '', state.busy)]), listMessage, rows);
    grid.append(card('Project Tasks', 'Task history', listBody));
    app.append(grid);
    renderTaskRows();
    loadTasks();
  }

  function submissionKey(projectId, revision, goal, scenario) {
    return [projectId, revision, goal, scenario].join('\u0000');
  }

  function requestIdFor(key) {
    if (!state.requestIds.has(key)) {
      const bytes = new Uint8Array(16);
      crypto.getRandomValues(bytes);
      state.requestIds.set(key, 'ui.' + Array.from(bytes, item => item.toString(16).padStart(2, '0')).join(''));
    }
    return state.requestIds.get(key);
  }

  async function submitTask(project, goalInput, scenarioInput, message) {
    const goal = goalInput.value;
    if (!goal.trim()) { panelMessage(message, 'Enter a Task goal before submitting.', 'error'); goalInput.focus(); return; }
    if (state.busy) return;
    const scenario = scenarioInput.value;
    const key = submissionKey(project.project_id, project.revision, goal, scenario);
    const body = { expected_revision: project.revision, goal, scenario, client_request_id: requestIdFor(key) };
    state.busy = true;
    panelMessage(message, 'Submitting with a stable request ID. If the response is lost, retry the same form to resolve the original request.', 'pending');
    try {
      const response = await api('/projects/' + encodeURIComponent(project.project_id) + '/tasks', { method: 'POST', body });
      const text = (response.created ? 'Task submitted.' : 'Existing submission confirmed.') + ' Submission ' + response.submission.submission_id + '.';
      // A late response after a Project switch is reported without selecting or showing that Task here.
      if (!tasksContextIs(project.project_id)) {
        setNotice(text + ' It belongs to ' + project.name + '. Select that Project to view it.', '');
        return;
      }
      panelMessage(message, text, 'success');
      state.selectedSubmission = response.submission.submission_id;
      state.taskRows = [];
      state.taskRowsStale = false;
      navigate('task-detail/' + encodeURIComponent(state.selectedSubmission));
    } catch (error) {
      const uncertain = error.status === undefined;
      const text = describeError(error) + (uncertain ? ' The submission outcome may be unknown. Retry without changing the goal or scenario to reuse the same request ID.' : '');
      if (tasksContextIs(project.project_id)) panelMessage(message, text, 'error');
      else setNotice('Task submission for ' + project.name + ' outcome: ' + text, 'error');
    }
    finally { state.busy = false; drainTaskRead(); }
  }

  async function loadTasks() {
    const project = selectedProject();
    if (!project) return;
    // A route-driven read that finds a read or write in flight is queued and runs when it clears.
    if (state.busy || state.polling) { state.taskReadQueued = true; return; }
    state.polling = true;
    try {
      const result = await api('/projects/' + encodeURIComponent(project.project_id) + '/tasks?limit=32');
      if (state.projectId !== project.project_id || activeRoute() !== 'tasks') return;
      const changed = state.taskRowsStale || JSON.stringify(result.tasks) !== JSON.stringify(state.taskRows);
      state.taskRows = result.tasks;
      state.taskRowsStale = false;
      const rows = document.getElementById('taskRows');
      if (rows && changed) renderKeepingFocus(rows, renderTaskRows);
      const message = document.getElementById('taskListMessage');
      if (message) message.replaceChildren();
    } catch (error) {
      if (state.projectId !== project.project_id || activeRoute() !== 'tasks') return;
      const message = document.getElementById('taskListMessage');
      if (message) panelMessage(message, describeError(error), 'error');
      // Rows from the last good read stay visible, marked as last known rather than current.
      if (state.taskRows.length && !state.taskRowsStale) {
        state.taskRowsStale = true;
        const rows = document.getElementById('taskRows');
        if (rows) renderKeepingFocus(rows, renderTaskRows);
      }
    } finally { state.polling = false; drainTaskRead(); }
  }

  function renderTaskRows() {
    const target = document.getElementById('taskRows');
    if (!target) return;
    target.replaceChildren();
    if (!state.taskRows.length) {
      target.append(el('p', { className: 'empty-copy', text: 'No Task rows were returned. If the read failed, an error is shown above; an unavailable read is not treated as an empty history.' }));
      return;
    }
    state.taskRows.forEach(task => {
      const row = el('article', { className: 'task-row' });
      const summary = el('div', { className: 'task-row-summary' });
      summary.append(el('strong', { text: task.goal }), statusBadge(task.status, task.status_basis));
      row.append(summary, el('div', { className: 'help', text: task.submission_id + ' / revision ' + task.project_revision + ' / ' + task.requested_at }));
      if (task.cancellation) row.append(el('div', { className: 'help', text: 'Cancellation: ' + task.cancellation.replaceAll('_', ' ').toLowerCase() }));
      if (state.taskRowsStale) row.append(el('div', { className: 'help', text: 'Last known status: the latest Task list read failed, so this status is not current. Open details is unavailable until the list is read again.' }));
      row.append(keyed(button('Open details', () => navigate('task-detail/' + encodeURIComponent(task.submission_id)), '', state.taskRowsStale), 'open:' + task.submission_id));
      target.append(row);
    });
  }

  function renderDetail() {
    const id = state.selectedSubmission;
    // A failure shown for an earlier Task is not carried over to this one.
    state.detailError = null;
    app.append(heading('Tasks / Details', 'Task and Run details', id ? 'Project-scoped verified facts for submission ' + id + '.' : 'Choose a Task from the project list to inspect its details.', button('Back to Tasks', () => navigate('tasks'), '', !state.projectId)));
    if (!id || !selectedProject()) {
      app.append(el('article', { className: 'card empty-state' }, [el('h2', { text: 'No Task selected' }), el('p', { text: 'Task details require a submission selected within the current project.' })]));
      return;
    }
    const body = el('div', { id: 'detailBody' });
    app.append(body);
    renderDetailBody(body);
    loadDetail();
  }

  function renderDetailBody(target) {
    target.replaceChildren();
    // A detail cached for another Task or Project is never shown; the loading state stays until its own read lands.
    const detail = detailMatchesSelection() ? state.detail : null;
    if (!detail) {
      target.append(el('article', { className: 'card' }, [el('p', { className: 'help', text: 'Loading verified Task detail...' })]));
      return;
    }
    const project = selectedProject();
    const headingRow = el('div', { className: 'detail-status' });
    headingRow.append(statusBadge(detail.status.status, detail.status.basis), el('span', { className: 'help', text: detail.status.basis }));
    const cancelState = detail.status.cancellation;
    const cancellationUnavailable = state.cancellationUnavailable || detail.status.cancellation_read === 'UNAVAILABLE';
    const canCancel = ['QUEUED', 'DISPATCHED'].includes(detail.status.status) && !cancelState && !cancellationUnavailable;
    const cancelBox = el('div', { className: 'actions' });
    const cancelButton = keyed(button('Request cancellation', () => cancelTask(project, detail.submission.submission_id), '', !canCancel || state.busy), 'cancel');
    cancelBox.append(cancelButton);
    if (cancelState) cancelBox.append(statusBadge(cancelState));
    if (cancelState === 'UNRESOLVED') cancelBox.append(el('span', { className: 'help', text: 'Cancellation was requested, but this Task remains unresolved.' }));
    if (cancelState === 'FINISHED_FIRST') cancelBox.append(el('span', { className: 'help', text: 'The Task finished before cancellation took effect.' }));
    if (cancellationUnavailable) cancelBox.append(el('span', { className: 'help', text: 'Cancellation is unavailable in this API build.' }));
    if (!canCancel && !cancellationUnavailable && !cancelState) {
      const reason = ['COMPLETED', 'FAILED', 'CANCELLED'].includes(detail.status.status) ? 'This Task is already terminal.' : 'Cancellation is disabled while the Task status is ' + detail.status.status.replaceAll('_', ' ').toLowerCase() + '.';
      cancelBox.append(el('span', { className: 'help', text: reason }));
    }

    const summary = el('div', { className: 'grid detail-grid' });
    const taskFacts = el('div', { className: 'fact-list' });
    [['Goal', detail.spec.goal], ['Scenario', detail.spec.scenario], ['Project revision', String(detail.spec.project_revision)], ['Snapshot', detail.spec.snapshot_id], ['Task ID', detail.spec.task_id], ['Run ID', detail.spec.run_id], ['Task read', detail.task.read], ['Task state', detail.task.task_state || 'unknown'], ['Run state', detail.task.run_state || 'unknown'], ['Provider invocation', detail.task.invocation_phase || 'unknown']].forEach(([label, value]) => taskFacts.append(el('div', { className: 'fact-row' }, [el('strong', { text: label }), el('span', { text: value })])));
    const statusBody = el('div', { className: 'detail-status-block' });
    statusBody.append(headingRow, cancelBox);
    summary.append(card('Task facts', 'Submission ' + detail.submission.submission_id, taskFacts), card('Status and cancellation', 'Verified projection', statusBody));
    target.append(summary);
    const cause = causeCard(detail);
    if (cause) target.append(cause);

    const resultBody = el('div', { className: 'result-body' });
    const result = detail.result;
    const resultVerified = Boolean(result && result.verified === true);
    if (resultVerified) {
      resultBody.append(el('pre', { className: 'result-text', text: result.text || 'The verified result is empty.' }));
      resultBody.append(el('div', { className: 'fact-row' }, [el('strong', { text: 'SHA-256' }), el('code', { text: result.sha256 })]));
      resultBody.append(el('div', { className: 'fact-row' }, [el('strong', { text: 'Verified bytes' }), el('span', { text: String(result.byte_count) })]));
    } else if (result) resultBody.append(el('p', { className: 'inline-message warning', role: 'status', text: 'Unverified: ' + (result.message || 'the result artifact could not be verified.') }));
    else resultBody.append(el('p', { className: 'help', text: 'No verified result artifact is available in this detail response.' }));
    const evaluationBody = el('div', { className: 'fact-list' });
    const evaluation = detail.evaluation;
    const evaluationVerified = Boolean(evaluation && evaluation.verified === true);
    if (evaluationVerified) Object.entries(evaluation).forEach(([key, value]) => {
      if (key === 'verified') return;
      if (key === 'criteria' && Array.isArray(value)) {
        const list = el('div', { className: 'criteria-list' });
        value.forEach(item => list.append(criterionView(item)));
        evaluationBody.append(el('div', { className: 'fact-row' }, [el('strong', { text: 'criteria' }), list]));
        return;
      }
      evaluationBody.append(el('div', { className: 'fact-row' }, [el('strong', { text: key.replaceAll('_', ' ') }), el('span', { text: typeof value === 'string' ? value : JSON.stringify(value) })]));
    });
    else if (evaluation) evaluationBody.append(el('p', { className: 'inline-message warning', role: 'status', text: 'Unverified: ' + (evaluation.message || 'the evaluation report could not be verified.') }));
    else evaluationBody.append(el('p', { className: 'help', text: 'No verified evaluation report is available.' }));
    target.append(el('div', { className: 'grid detail-grid' }, [
      card('Result artifact', resultVerified ? 'Byte-verified result' : 'Unverified result', resultBody),
      card('Evaluation report', evaluationVerified ? 'Verified acceptance evidence' : 'Unverified acceptance evidence', evaluationBody),
    ]));

    const reportBody = el('div', { className: 'report-list' });
    if (detail.dispatch.reports.length) detail.dispatch.reports.forEach(report => {
      const row = el('div', { className: 'report-line' });
      row.append(statusBadge(report.claimed_status), el('span', { text: 'Caller report' + (report.claimed_task_state ? ' / claimed Task state ' + report.claimed_task_state : '') }));
      if (report.audited_support) row.append(statusBadge(report.audited_support));
      else row.append(el('span', { className: 'help', text: report.audit_failed ? 'Audit failed.' : 'No audit support was returned.' }));
      reportBody.append(row);
    });
    else reportBody.append(el('p', { className: 'help', text: 'No dispatch observation reports are available.' }));
    reportBody.append(el('p', { className: 'help', text: detail.dispatch.reports_note }));
    target.append(card('Dispatch evidence', 'Observation audit', reportBody));
  }

  // A response may be applied only while the same Project and Task are selected on the detail route.
  function detailContextIs(projectId, submissionId) {
    return state.projectId === projectId && state.selectedSubmission === submissionId && activeRoute() === 'task-detail';
  }

  // Cached detail is shown only when it belongs to the selected Project and Task.
  function detailMatchesSelection() {
    const detail = state.detail;
    return Boolean(detail && detail.submission && detail.submission.submission_id === state.selectedSubmission && detail.submission.project_id === state.projectId);
  }

  function configContextIs(projectId) {
    return state.projectId === projectId && activeRoute() === 'configuration';
  }

  function tasksContextIs(projectId) {
    return state.projectId === projectId && activeRoute() === 'tasks';
  }

  // Runs a Task read that was queued while another read or a write was in flight, for the current route.
  function drainTaskRead() {
    if (!state.taskReadQueued || state.busy || state.polling || !state.configured) return;
    state.taskReadQueued = false;
    if (activeRoute() === 'tasks') loadTasks();
    else if (activeRoute() === 'task-detail') loadDetail();
  }

  async function loadDetail() {
    const project = selectedProject();
    const submissionId = state.selectedSubmission;
    if (!project || !submissionId) return;
    if (state.busy || state.polling) { state.taskReadQueued = true; return; }
    const request = ++state.detailRequest;
    state.polling = true;
    try {
      const result = await api('/projects/' + encodeURIComponent(project.project_id) + '/tasks/' + encodeURIComponent(submissionId));
      if (request !== state.detailRequest || !detailContextIs(project.project_id, submissionId)) return;
      const changed = state.detailError !== null || JSON.stringify(result) !== JSON.stringify(state.detail);
      state.detail = result;
      state.detailError = null;
      const target = document.getElementById('detailBody');
      if (target && changed) renderKeepingFocus(target, () => renderDetailBody(target));
    } catch (error) {
      if (request !== state.detailRequest || !detailContextIs(project.project_id, submissionId)) return;
      const failure = describeError(error);
      // A repeated identical failure is not re-rendered, so focus is not moved on every poll.
      const changed = state.detail !== null || state.detailError !== failure;
      state.detail = null;
      state.detailError = failure;
      const target = document.getElementById('detailBody');
      if (target && changed) renderKeepingFocus(target, () => panelMessage(target, failure, 'error'));
    } finally { state.polling = false; drainTaskRead(); }
  }

  async function cancelTask(project, submissionId) {
    if (state.busy) return;
    state.busy = true;
    let response = null;
    let failure = null;
    try {
      response = await api('/projects/' + encodeURIComponent(project.project_id) + '/tasks/' + encodeURIComponent(submissionId) + '/cancel', { method: 'POST', body: {} });
    } catch (error) {
      failure = error;
    } finally { state.busy = false; drainTaskRead(); }
    // Unavailability is a build-wide fact and is kept even when the response itself is discarded.
    if (failure && (failure.status === 501 || failure.code === 'cancellation_unavailable')) state.cancellationUnavailable = true;
    // A late response for another Project or Task is discarded; reads started before it are superseded.
    if (!detailContextIs(project.project_id, submissionId)) return;
    if (response && response.task && response.task.submission && response.task.submission.submission_id === submissionId) {
      state.detailRequest += 1;
      state.detail = response.task;
    }
    const target = document.getElementById('detailBody');
    if (!target) return;
    renderKeepingFocus(target, () => renderDetailBody(target));
    if (failure) {
      const note = el('div', { className: 'form-message' });
      panelMessage(note, describeError(failure), 'error');
      target.prepend(note);
    } else if (response && !response.task) {
      // The request is committed but the status read after it failed; the next poll shows it.
      const note = el('div', { className: 'form-message' });
      panelMessage(note, 'The cancellation request was recorded, but the Task status could not be read yet. It will refresh on the next poll.', 'warning');
      target.prepend(note);
    }
  }

  function renderHistory() {
    const project = selectedProject();
    app.append(heading('Projects / History', 'Configuration history', project ? 'Read any saved revision of ' + project.name + '. Preview remains tied to the selected saved revision.' : 'Choose a project to inspect saved revisions.'));
    if (!project) {
      app.append(el('article', { className: 'card empty-state' }, [el('h2', { text: 'No project selected' }), el('p', { text: 'Project history is scoped to the selected project.' })]));
      return;
    }
    const number = el('input', { id: 'historyRevision', type: 'number', min: '1', max: String(project.revision), value: String(project.revision) });
    const wrapper = el('div', { className: 'field' });
    wrapper.append(el('label', { for: 'historyRevision', text: 'Saved revision number' }), number, el('span', { className: 'help', text: 'The API reads a specific revision. It does not provide a revision index.' }));
    const message = el('div', { className: 'form-message', role: 'status', 'aria-live': 'polite' });
    const output = el('div', { className: 'history-output' });
    const load = button('Load revision', async () => {
      load.disabled = true;
      const revision = Number(number.value);
      if (!Number.isInteger(revision) || revision < 1 || revision > project.revision) { panelMessage(message, 'Enter a saved revision from 1 through ' + project.revision + '.', 'error'); return; }
      try {
        const saved = await api('/projects/' + encodeURIComponent(project.project_id) + '/revisions/' + revision);
        output.replaceChildren(el('div', { className: 'revision-line' }, [statusBadge('SAVED'), el('span', { text: saved.project_id + ' / revision ' + saved.revision })]));
        [['Project name', saved.name], ['Project instructions', saved.instructions], ['Project-Role instructions', saved.project_role_instructions || 'Empty'], ['Agent instructions', saved.agent_instructions || 'Empty']].forEach(([label, text]) => output.append(card(label, 'Revision ' + saved.revision, el('pre', { className: 'draft-preview', text }))));
        message.replaceChildren();
      } catch (error) { panelMessage(message, describeError(error), 'error'); }
      finally { load.disabled = false; }
    }, '', false);
    app.append(el('div', { className: 'grid history-grid' }, [card('Saved project revision', 'Read-only history', el('div', {}, [wrapper, el('div', { className: 'actions' }, [load]), message])), card('Revision contents', 'Project-scoped', output)]));
  }

  async function loadProjects(showErrors) {
    try {
      const result = await api('/projects');
      state.projects = result.projects;
      state.configured = true;
      if (!state.projects.some(item => item.project_id === state.projectId)) state.projectId = state.projects[0] ? state.projects[0].project_id : '';
      try { if (state.projectId) localStorage.setItem('harness-ui-project', state.projectId); } catch (error) {}
      updateSelector();
      await loadCurrentProject();
      if (showErrors) setNotice('Project configuration is connected to the local fixture API. Only fixture data is available.', '');
    } catch (error) {
      state.configured = false;
      state.projects = [];
      updateSelector();
      if (showErrors) setNotice(describeError(error), 'error');
      throw error;
    }
  }

  // Refreshes the Project list only: the selection, the configured state and the selected Project's data are
  // left unchanged. A failure is thrown to the caller, which reports it.
  async function refreshProjectList() {
    const result = await api('/projects');
    state.projects = result.projects;
    updateSelector();
  }

  async function loadCurrentProject() {
    if (!state.projectId) { state.currentProject = null; return; }
    const projectId = state.projectId;
    try {
      const project = await api('/projects/' + encodeURIComponent(projectId));
      if (state.projectId === projectId) state.currentProject = project;
    }
    catch (error) {
      if (state.projectId === projectId) state.currentProject = null;
      throw error;
    }
  }

  function selectedProject() {
    if (state.mode === 'product' || state.mode === 'product-loading' || state.mode === 'product-error') {
      return selectedProductProject();
    }
    return state.projects.find(item => item.project_id === state.projectId) || null;
  }

  // Runtime reads are ordered: only the newest read or command result may update the Runtime state.
  // A failed read clears the previous Runtime state, which disables the state-dependent controls.
  async function readRuntime() {
    const request = ++state.runtimeRequest;
    let changed = false;
    try {
      const runtime = await api('/runtime');
      if (request !== state.runtimeRequest) return;
      changed = state.runtimeError !== null || JSON.stringify(runtime) !== JSON.stringify(state.runtime);
      state.runtime = runtime;
      state.runtimeError = null;
      reviewCommandNotice(null);
    } catch (error) {
      if (request !== state.runtimeRequest) return;
      const failure = describeError(error);
      changed = state.runtime !== null || state.runtimeError !== failure;
      state.runtime = null;
      state.runtimeError = failure;
      reviewCommandNotice(failure);
    }
    // An unchanged read does not re-render; a changed one keeps keyboard focus on the same control.
    if (changed && activeRoute() === 'overview') renderKeepingFocus(app, renderRoute);
  }

  async function sendRuntimeCommand(operation) {
    if (state.busy) return;
    state.busy = true;
    state.commandNotice = null;
    setNotice(operation.toUpperCase() + ' command requested. Waiting for a durable Runtime result...', '');
    try {
      const result = await api('/runtime/' + operation, { method: 'POST', body: {} });
      state.runtimeRequest += 1;
      state.runtime = result.runtime;
      state.runtimeError = null;
      if (result.outcome === 'PENDING') setCommandNotice(operation.toUpperCase() + ' is pending. The UI will poll for a later result.', 'subtle');
      else if (result.outcome === 'SUCCEEDED') setCommandNotice(operation.toUpperCase() + ' completed.', '');
      else setCommandNotice(operation.toUpperCase() + ' outcome: ' + (result.outcome || 'unknown') + (result.reason ? ' (' + result.reason + ')' : ''), 'error');
    } catch (error) {
      state.runtimeRequest += 1;
      if (error.status === 409 && error.code) setCommandNotice('Runtime command was refused: ' + describeError(error), 'error');
      else {
        // The outcome is unknown, so the previous Runtime state no longer justifies enabled controls.
        state.runtime = null;
        state.runtimeError = describeError(error);
        setCommandNotice('Runtime command outcome is unknown: ' + describeError(error), 'error');
      }
    } finally { state.busy = false; renderKeepingFocus(app, renderRoute); }
  }

  async function boot() {
    if (state.busy) return;
    state.busy = true;
    state.commandNotice = null;
    setNotice(productRequested ? 'Connecting to the Product API...' : 'Connecting to the local workspace...', '');
    try {
      if (productRequested) {
        const connected = await loadProductProjects();
        if (!connected) throw new Error(state.productProjectsError || 'The Product API is unavailable.');
        setNotice('Connected to the Product Control Plane.', 'connected');
        return;
      }
      const status = await api('/status');
      if (status.status !== 'ok' || status.service !== 'agent-harness-control-plane') throw new Error('The API status response did not match the Control Plane contract.');
      if (status.fixture_runtime_configured === true) {
        state.mode = 'fixture';
        state.configured = true;
        state.scenarios = Array.isArray(status.enabled_scenarios) ? status.enabled_scenarios : [];
        state.runtimeRequest += 1;
        state.runtime = status.runtime || null;
        state.runtimeError = status.runtime_error ? status.runtime_error.message : null;
        await loadProjects(false);
        setNotice('Connected to the local fixture API. Project, Task and Runtime data are fixture-only.', '');
      } else {
        const connected = await loadProductProjects();
        if (!connected) throw new Error(state.productProjectsError || 'The Product API is unavailable.');
        setNotice('Connected to the Product Control Plane.', 'connected');
      }
    } catch (error) {
      if (state.mode === 'fixture') state.configured = false;
      else {
        state.mode = 'product-error';
        state.productProjects = [];
        state.productProjectId = '';
        state.productProjectsError = describeError(error);
        updateSelector();
      }
      setNotice(describeError(error), 'error');
    } finally {
      state.busy = false;
      if (!location.hash) {
        if (state.mode === 'product') history.replaceState(null, '', '#tasks');
        else if (state.mode === 'fixture') history.replaceState(null, '', '#overview');
      }
      renderRoute();
      schedulePoll();
    }
  }

  function schedulePoll() {
    if (state.mode === 'fixture' && !state.timer) state.timer = window.setTimeout(poll, 5000);
  }

  // Self-scheduling poll: the next tick is armed only after this one finishes, so at most one poll is in flight.
  async function poll() {
    state.timer = null;
    if (state.pollInFlight) return;
    state.pollInFlight = true;
    try {
      if (state.busy || state.polling) return;
      if (state.mode === 'fixture') {
        if (!state.configured) return;
        if (activeRoute() === 'overview') await readRuntime();
        else if (activeRoute() === 'tasks') await loadTasks();
        else if (activeRoute() === 'task-detail' && state.selectedSubmission) await loadDetail();
      }
    } finally {
      state.pollInFlight = false;
      schedulePoll();
    }
  }

  document.getElementById('themeButton').addEventListener('click', () => setTheme(state.theme === 'light' ? 'dark' : 'light'));
  menuButton.addEventListener('click', () => {
    const open = sidebar.classList.toggle('open');
    menuButton.setAttribute('aria-expanded', String(open));
    menuButton.setAttribute('aria-label', open ? 'Menu (close navigation)' : 'Menu (open navigation)');
    if (open) sidebarCloseButton.focus();
  });
  sidebarCloseButton.addEventListener('click', () => closeMenu(true));
  document.addEventListener('keydown', event => { if (event.key === 'Escape' && sidebar.classList.contains('open')) closeMenu(true); });
  selector.addEventListener('change', async () => {
    if (state.mode === 'product') {
      const selected = state.productProjects.some(item => item.project_id === selector.value) ? selector.value : '';
      selectProductProject(selected);
      if (['task-detail', 'tasks'].includes(activeRoute())) navigate('tasks');
      else renderRoute();
      return;
    }
    state.projectId = selector.value;
    state.selectedSubmission = null;
    state.taskRows = [];
    state.taskRowsStale = false;
    state.detail = null;
    try { localStorage.setItem('harness-ui-project', state.projectId); } catch (error) {}
    try {
      await loadCurrentProject();
      if (activeRoute() === 'task-detail') navigate('tasks');
      else renderRoute();
    } catch (error) { setNotice(describeError(error), 'error'); }
  });
  document.querySelectorAll('a[href^="#"]').forEach(link => link.addEventListener('click', event => {
    if (link.hasAttribute('data-route') || link.classList.contains('brand')) {
      event.preventDefault();
      navigate(routeFromUrl(link.href));
      return;
    }
    if (state.productRuntimePageActive && routeFromUrl(link.href) !== 'runtime') {
      invalidateProductRuntimePageRequest();
    }
  }));
  window.addEventListener('hashchange', event => {
    const shouldFocusPageHeading = focusPageHeadingAfterRouteChange ||
      app.contains(document.activeElement) || sidebar.contains(document.activeElement) ||
      productWorkspaceNav.contains(document.activeElement);
    focusPageHeadingAfterRouteChange = false;
    closeMenu(false);
    invalidateProductReviewReport();
    const oldRoute = routeFromUrl(event.oldURL);
    const newRoute = routeFromUrl(event.newURL);
    if (oldRoute === 'runtime' && newRoute !== 'runtime') {
      invalidateProductRuntimePageRequest();
    } else if (oldRoute !== 'runtime' && newRoute === 'runtime' && state.productRuntimePageActive) {
      invalidateProductRuntimePageRequest();
    }
    renderRoute();
    if (shouldFocusPageHeading) focusCurrentPageHeading();
  });
  setTheme(state.theme);
  renderRoute();
  boot();
})();
