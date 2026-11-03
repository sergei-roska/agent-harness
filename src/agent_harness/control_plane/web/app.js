(function () {
  'use strict';

  const root = document.documentElement;
  const app = document.getElementById('app');
  const sidebar = document.getElementById('sidebar');
  const menuButton = document.getElementById('menuButton');
  const selector = document.getElementById('projectSelector');
  const pages = ['overview', 'configuration', 'tasks', 'task-detail', 'history'];
  const requestTimeout = 10000;
  const state = {
    theme: root.dataset.theme,
    configured: false,
    scenarios: ['SUCCESS'],
    runtime: null,
    runtimeError: null,
    projects: [],
    projectId: localStorageValue('harness-ui-project'),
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

  // Stable key for a control, so keyboard focus can return to the same logical control after a re-render.
  function keyed(node, key) {
    node.setAttribute('data-focus-key', key);
    return node;
  }

  // Re-renders a region without moving keyboard focus. If focus was inside the region it returns to the
  // control with the same key, else to the region's first enabled control, else to the page heading.
  // Focus is not moved when it was outside the region.
  function renderKeepingFocus(region, render) {
    const focused = document.activeElement;
    const inside = Boolean(focused) && region.contains(focused);
    const key = inside ? focused.getAttribute('data-focus-key') : null;
    render();
    if (!inside) return;
    const enabled = Array.from(region.querySelectorAll('button, a[href], input, select, textarea')).filter(node => !node.disabled);
    let target = enabled.find(node => key !== null && node.getAttribute('data-focus-key') === key) || enabled[0];
    if (!target) {
      target = app.querySelector('h1');
      if (target) target.tabIndex = -1;
    }
    if (target) target.focus({ preventScroll: true });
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
        body: options && options.body ? JSON.stringify(options.body) : undefined,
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
    menuButton.setAttribute('aria-label', 'Open navigation');
    if (returnFocus) menuButton.focus();
  }

  function activeRoute() {
    const route = (location.hash || '#overview').slice(1);
    const name = route.split(/[/?]/)[0];
    return pages.includes(name) ? name : 'overview';
  }

  function navigate(route) {
    closeMenu(false);
    if (location.hash !== '#' + route) location.hash = route;
    else renderRoute();
  }

  function renderRoute() {
    const route = activeRoute();
    state.selectedSubmission = route === 'task-detail' ? decodeURIComponent((location.hash.split('/')[1] || '').split('?')[0]) : state.selectedSubmission;
    document.querySelectorAll('[data-route]').forEach(link => {
      if (link.dataset.route === route) link.setAttribute('aria-current', 'page');
      else link.removeAttribute('aria-current');
    });
    document.getElementById('breadcrumb').textContent = 'Workspace / ' + route.replaceAll('-', ' ').replace(/\b\w/g, letter => letter.toUpperCase());
    renderPage(route);
    if (route === 'tasks' && state.projectId) loadTasks();
    if (route === 'task-detail' && state.projectId && state.selectedSubmission) loadDetail();
  }

  function updateSelector() {
    selector.replaceChildren();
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
    copy.append(el('div', { className: 'eyebrow', text: eyebrow }), el('h1', { text: title }), el('p', { text: description }));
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
    taskCard.append(keyed(button('Open Tasks', () => navigate('tasks'), '', !state.projectId), 'open-tasks'));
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
    setNotice('Connecting to the local fixture API...', '');
    try {
      const status = await api('/status');
      if (status.status !== 'ok' || status.service !== 'agent-harness-control-plane') throw new Error('The API status response did not match the Control Plane contract.');
      state.configured = status.fixture_runtime_configured === true;
      state.scenarios = Array.isArray(status.enabled_scenarios) ? status.enabled_scenarios : [];
      state.runtimeRequest += 1;
      state.runtime = status.runtime || null;
      state.runtimeError = status.runtime_error ? status.runtime_error.message : null;
      if (!state.configured) throw new Error('The fixture Runtime is not configured. Start the local server with an explicit fixture root.');
      await loadProjects(false);
      setNotice('Connected to the local fixture API. Project, Task and Runtime data are fixture-only.', '');
    } catch (error) {
      state.configured = false;
      setNotice(describeError(error), 'error');
    } finally {
      state.busy = false;
      renderRoute();
      schedulePoll();
    }
  }

  function schedulePoll() {
    if (!state.timer) state.timer = window.setTimeout(poll, 5000);
  }

  // Self-scheduling poll: the next tick is armed only after this one finishes, so at most one poll is in flight.
  async function poll() {
    state.timer = null;
    if (state.pollInFlight) return;
    state.pollInFlight = true;
    try {
      if (state.busy || state.polling || !state.configured) return;
      if (activeRoute() === 'overview') await readRuntime();
      else if (activeRoute() === 'tasks') await loadTasks();
      else if (activeRoute() === 'task-detail' && state.selectedSubmission) await loadDetail();
    } finally {
      state.pollInFlight = false;
      schedulePoll();
    }
  }

  document.getElementById('themeButton').addEventListener('click', () => setTheme(state.theme === 'light' ? 'dark' : 'light'));
  menuButton.addEventListener('click', () => {
    const open = sidebar.classList.toggle('open');
    menuButton.setAttribute('aria-expanded', String(open));
    menuButton.setAttribute('aria-label', open ? 'Close navigation' : 'Open navigation');
  });
  document.addEventListener('keydown', event => { if (event.key === 'Escape' && sidebar.classList.contains('open')) closeMenu(true); });
  selector.addEventListener('change', async () => {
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
  document.querySelectorAll('[data-route]').forEach(link => link.addEventListener('click', () => closeMenu(false)));
  if (!location.hash) history.replaceState(null, '', '#overview');
  window.addEventListener('hashchange', () => { closeMenu(false); renderRoute(); });
  setTheme(state.theme);
  renderRoute();
  boot();
})();
