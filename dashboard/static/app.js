const VIEWS = [
  {id: 'overview', title: 'Minimal dashboard', short: 'Home'},
  {id: 'replay', title: 'Run replay', short: 'Replay'},
  {id: 'compare', title: 'Run comparison', short: 'Compare'},
  {id: 'schedule', title: 'Scheduled runs', short: 'Schedule'},
  {id: 'projects', title: 'Projects', short: 'Projects'},
  {id: 'workflow', title: 'Multi-agent orchestration', short: 'Flow'},
  {id: 'self-iterating', title: 'Self-iterating mode focus', short: 'Auto'},
  {id: 'executive', title: 'Executive command dashboard', short: 'Exec'},
  {id: 'developer', title: 'Developer focused view', short: 'Dev'},
  {id: 'kanban', title: 'Kanban style task board', short: 'Board'},
  {id: 'control-room', title: 'Dark mode control room', short: 'Dark'},
  {id: 'home', title: 'Simple homepage concept', short: 'Site'},
];

const TERMINAL = new Set(['done', 'failed', 'killed']);
const ACTIVE_AGENT_STATUSES = new Set(['running', 'spawning', 'waiting']);
const state = {
  view: 'overview',
  summary: null,
  autonomy: null,
  ideas: null,
  selectedTaskId: null,
  selectedTask: null,
  selectedEvents: [],
  // Replay-view scrubber: 0..selectedEvents.length. null means "show
  // all events" (live tail).
  replayCursor: null,
  // Projects view state.
  projects: [],
  projectsLoaded: false,
  // Compare-view state (Phase 3e).
  compareRunIds: [],         // [taskId_a, taskId_b]
  compareEngines: ['claude', 'codex'],
  compareEvents: {},         // {taskId: [events...]}
  compareTasks: {},          // {taskId: task row}
  compareLaunchedAt: null,
  // Schedules view state (Phase 3f).
  schedules: [],
  config: null,
  projectDir: localStorage.getItem('orchestrator.projectDir') || '',
  engine: localStorage.getItem('orchestrator.engine') || '',
  autoCommit: localStorage.getItem('orchestrator.autoCommit') === '1',
  quality: localStorage.getItem('orchestrator.quality') || '80',
  runStatus: '',
  runStatusKind: '',
  autoStatusMessage: '',
  autoStatusKind: '',
  forceVisible: false,
  force: false,
  taskSearch: '',
  taskStatus: '',
  connected: true,
  refreshTimer: null,
};

function esc(value) {
  return String(value ?? '').replace(/[&<>"']/g, c => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
  })[c]);
}

function safeClass(value) {
  return String(value || 'unknown').toLowerCase().replace(/[^a-z0-9_-]+/g, '-');
}

function apiJSON(url, options) {
  return fetch(url, options).then(async response => {
    const text = await response.text();
    let data = null;
    try { data = text ? JSON.parse(text) : null; } catch { data = text; }
    if (!response.ok) {
      const err = new Error(url + ' -> ' + response.status);
      err.data = data;
      throw err;
    }
    return data;
  });
}

function number(value) {
  const n = Number(value);
  return Number.isFinite(n) ? n : 0;
}

function fmtInt(value) {
  return number(value).toLocaleString();
}

function fmtPct(value) {
  return number(value).toFixed(1).replace(/\.0$/, '') + '%';
}

function fmtTime(ts) {
  if (!ts) return '--:--:--';
  return new Date(ts * 1000).toTimeString().slice(0, 8);
}

function fmtRelative(ts) {
  if (!ts) return 'unknown';
  const s = Math.max(0, Date.now() / 1000 - ts);
  if (s < 5) return 'just now';
  if (s < 60) return Math.floor(s) + 's ago';
  if (s < 3600) return Math.floor(s / 60) + 'm ago';
  if (s < 86400) return Math.floor(s / 3600) + 'h ago';
  return Math.floor(s / 86400) + 'd ago';
}

function fmtDuration(start, end) {
  if (!start) return '0s';
  const s = Math.max(0, (end || Date.now() / 1000) - start);
  if (s < 60) return Math.floor(s) + 's';
  if (s < 3600) return Math.floor(s / 60) + 'm ' + Math.floor(s % 60) + 's';
  return Math.floor(s / 3600) + 'h ' + Math.floor((s % 3600) / 60) + 'm';
}

function difficulty(task) {
  const score = Number.isFinite(Number(task?.complexity_score))
    ? Number(task.complexity_score)
    : Number(task?.initial_complexity);
  if (!Number.isFinite(score)) return {label: 'Medium', cls: 'medium', score: null};
  if (score <= 2.5) return {label: 'Low', cls: 'done', score};
  if (score <= 5) return {label: 'Medium', cls: 'medium', score};
  if (score <= 7.5) return {label: 'High', cls: 'failed', score};
  return {label: 'Expert', cls: 'expert', score};
}

function priority(task) {
  const d = difficulty(task);
  if (d.label === 'Expert' || d.label === 'High') return 'High';
  if (d.label === 'Medium') return 'Medium';
  return 'Low';
}

function taskProgress(task) {
  const status = task?.status || '';
  if (status === 'done') return 100;
  if (status === 'failed' || status === 'killed') return 100;
  const tokenBudget = number(task?.token_budget);
  const tokenUsed = number(task?.tokens_used);
  const slotBudget = number(task?.agent_slot_budget);
  const slotUsed = number(task?.agent_slots_used);
  const tokenPct = tokenBudget ? Math.min(100, tokenUsed / tokenBudget * 100) : 0;
  const slotPct = slotBudget ? Math.min(100, slotUsed / slotBudget * 100) : 0;
  return Math.max(12, Math.round((tokenPct + slotPct) / 2));
}

function parsePayload(event) {
  try { return JSON.parse(event?.payload || '{}'); } catch { return {}; }
}

function eventSummary(event) {
  const payload = parsePayload(event);
  const kind = event.kind || 'event';
  let label = kind.replace(/_/g, ' ');
  let text = '';
  if (kind === 'tool_use') {
    label = payload.name || 'tool use';
    const input = payload.input || {};
    text = input.file_path || input.path || input.pattern || input.command || input.description || '';
  } else if (kind === 'agent_output') {
    label = 'output';
    text = payload.text || '';
  } else if (kind === 'spawn_request') {
    label = 'spawn request';
    text = [payload.role, payload.task].filter(Boolean).join(' - ');
  } else if (kind === 'spawn_batch') {
    label = 'spawn batch';
    text = (payload.roles || []).join(', ');
  } else if (kind === 'agent_started') {
    label = 'agent started';
    text = payload.role || '';
  } else if (kind === 'dispatch_complete') {
    label = 'dispatch complete';
    text = payload.decision || '';
  } else if (kind === 'task_done') {
    label = 'task done';
    text = payload.result || '';
  } else if (kind === 'monitor_advisory') {
    label = 'monitor advisory';
    text = [payload.concern, payload.recommendation].filter(Boolean).join(' - ');
  } else if (kind === 'monitor_healthy') {
    label = 'monitor healthy';
    text = payload.summary || '';
  } else if (Object.keys(payload).length) {
    text = JSON.stringify(payload);
  }
  text = String(text || '').replace(/\s+/g, ' ').trim();
  if (text.length > 220) text = text.slice(0, 217) + '...';
  return {label, text};
}

function currentView() {
  const id = location.hash.replace(/^#/, '') || 'overview';
  return VIEWS.some(v => v.id === id) ? id : 'overview';
}

function viewInfo() {
  return VIEWS.find(v => v.id === state.view) || VIEWS[0];
}

function setConnected(value) {
  state.connected = value;
}

function showToast(message) {
  const toast = document.getElementById('toast');
  toast.textContent = message;
  toast.classList.add('show');
  clearTimeout(showToast.timer);
  showToast.timer = setTimeout(() => toast.classList.remove('show'), 3600);
}

function renderRail() {
  const root = document.getElementById('rail');
  root.innerHTML = VIEWS.map((view, index) => `
    <button type="button" class="${view.id === state.view ? 'active' : ''}" data-view="${view.id}" title="${esc(view.title)}">
      <span class="nav-num">${index + 1}</span>
      <span class="nav-label">${esc(view.short)}</span>
    </button>
  `).join('');
}

function renderHeader() {
  const title = document.getElementById('view-title');
  const kpis = document.getElementById('header-kpis');
  const counts = state.summary?.counts || {};
  const auto = state.autonomy || {};
  title.textContent = viewInfo().title;
  kpis.innerHTML = `
    <span class="header-pill ${auto.running ? 'ok' : ''}">Auto-run ${auto.running ? 'on' : 'off'}</span>
    <span class="header-pill">Active ${fmtInt(counts.active_agents || 0)}</span>
    <span class="header-pill ok">Done ${fmtInt(counts.completed_tasks || 0)}</span>
    <span class="header-pill ${counts.blocked_tasks ? 'warn' : ''}">Blocked ${fmtInt(counts.blocked_tasks || 0)}</span>
    <span class="header-pill"><span class="conn-dot ${state.connected ? '' : 'stale'}"></span>${state.connected ? 'live' : 'offline'}</span>
  `;
}

async function refreshData() {
  try {
    const [summary, autonomy, projectsResp, schedulesResp] = await Promise.all([
      apiJSON('/api/dashboard/summary'),
      apiJSON('/api/autonomy/status').catch(() => null),
      apiJSON('/api/projects').catch(() => ({projects: []})),
      apiJSON('/api/schedules').catch(() => ({schedules: []})),
    ]);
    state.summary = summary;
    state.autonomy = autonomy || {};
    state.projects = (projectsResp && projectsResp.projects) || [];
    state.projectsLoaded = true;
    state.schedules = (schedulesResp && schedulesResp.schedules) || [];
    if (!state.selectedTaskId) {
      const first = (summary.active_tasks || [])[0] || (summary.recent_tasks || [])[0];
      if (first) state.selectedTaskId = first.id;
    }
    if (state.selectedTaskId) await loadSelectedTask();
    if (state.view === 'compare' && state.compareRunIds.length > 0) {
      await refreshCompareRuns();
    }
    await refreshIdeas(false);
    setConnected(true);
  } catch (err) {
    setConnected(false);
  }
}

async function refreshIdeas(renderAfter = true) {
  const qs = new URLSearchParams();
  if (state.projectDir) qs.set('project_dir', state.projectDir);
  try {
    state.ideas = await apiJSON('/api/ideas' + (qs.toString() ? '?' + qs.toString() : ''));
  } catch {
    state.ideas = null;
  }
  if (renderAfter) render();
}

async function loadSelectedTask() {
  try {
    const task = await apiJSON('/api/task/' + encodeURIComponent(state.selectedTaskId));
    state.selectedTask = task && task.id ? task : null;
    state.selectedEvents = task && task.id
      ? await apiJSON('/api/task/' + encodeURIComponent(state.selectedTaskId) + '/events?since=0')
      : [];
  } catch {
    state.selectedTask = null;
    state.selectedEvents = [];
  }
}

// ---- Projects (Phase 3c) ----
async function addProject() {
  const pathEl = document.getElementById('project-path');
  const labelEl = document.getElementById('project-label');
  const engineEl = document.getElementById('project-engine');
  const acEl = document.getElementById('project-auto-commit');
  if (!pathEl || !labelEl) return;
  const body = {
    path: pathEl.value.trim(),
    label: labelEl.value.trim(),
    default_engine: engineEl ? engineEl.value : '',
    default_auto_commit: acEl ? acEl.checked : false,
  };
  if (!body.path || !body.label) {
    alert('Path and label are required.');
    return;
  }
  const res = await apiJSON('/api/projects', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify(body),
  });
  if (!res || !res.ok) {
    alert(res && res.error ? res.error : 'failed to add project');
    return;
  }
  pathEl.value = '';
  labelEl.value = '';
  if (acEl) acEl.checked = false;
  await refreshData();
  render();
}

async function deleteProject(projectId) {
  await fetch('/api/projects/' + encodeURIComponent(projectId),
              {method: 'DELETE'});
  await refreshData();
  render();
}

function render() {
  state.view = currentView();
  document.body.dataset.currentView = state.view;
  renderRail();
  renderHeader();
  const root = document.getElementById('view-root');
  if (!state.summary) {
    root.innerHTML = '<div class="empty">Loading dashboard...</div>';
    return;
  }
  const map = {
    overview: renderOverview,
    replay: renderReplay,
    compare: renderCompare,
    schedule: renderSchedule,
    projects: renderProjects,
    workflow: renderWorkflow,
    'self-iterating': renderSelfIterating,
    executive: renderExecutive,
    developer: renderDeveloper,
    kanban: renderKanban,
    'control-room': renderControlRoom,
    home: renderHome,
  };
  root.innerHTML = map[state.view]();
  refreshProjectDirUi();
}

function metric(label, value, delta, cls = '') {
  return `
    <div class="panel metric ${cls}">
      <div class="label">${esc(label)}</div>
      <div class="value">${esc(value)}</div>
      <div class="delta">${esc(delta || '')}</div>
    </div>
  `;
}

function badge(text, cls) {
  return `<span class="badge ${safeClass(cls || text)}">${esc(text || '?')}</span>`;
}

function progress(value) {
  const pct = Math.max(0, Math.min(100, Math.round(number(value))));
  return `<div class="progress" title="${pct}%"><span style="--p:${pct}%"></span></div>`;
}

function taskCard(task, compact = false) {
  const d = difficulty(task);
  const active = task.id === state.selectedTaskId ? ' active' : '';
  const dispatch = task.dispatch_decision ? badge(task.dispatch_decision.replace('_', ' '), task.dispatch_decision) : '';
  return `
    <div class="task-card${active}" data-task-id="${esc(task.id)}">
      <div class="task-title">${esc(task.description || '(no description)')}</div>
      <div class="task-meta">
        ${badge(task.status || 'unknown', task.status)}
        ${badge(d.label, d.cls)}
        ${dispatch}
        <span class="tiny">${esc(fmtRelative(task.updated_at || task.created_at))}</span>
      </div>
      ${compact ? '' : `
        ${progress(taskProgress(task))}
        <div class="task-sub">${fmtInt(task.tokens_used || 0)} / ${fmtInt(task.token_budget || 0)} tokens</div>
      `}
    </div>
  `;
}

function agentCard(agent, task) {
  const status = safeClass(agent.status || 'unknown');
  const ageTs = agent.last_heartbeat || agent.finished_at || agent.created_at || task?.updated_at;
  const pct = task ? taskProgress(task) : Math.min(100, Math.max(18, number(agent.tokens_used) / 10));
  return `
    <div class="agent-card">
      <div class="agent-top">
        <span class="status-dot ${status}"></span>
        <span class="agent-name">${esc(agent.role || 'agent')}</span>
        <span class="spacer"></span>
        ${badge(agent.status || '?', agent.status)}
      </div>
      ${progress(pct)}
      <div class="row-between tiny">
        <span>d${esc(agent.depth || 0)} | ${fmtInt(agent.tokens_used || 0)} tokens</span>
        <span>${esc(fmtRelative(ageTs))}</span>
      </div>
    </div>
  `;
}

function eventRows(events, limit = 12) {
  const rows = (events || []).slice(-limit);
  if (!rows.length) return '<div class="empty">No events yet.</div>';
  return `<div class="event-list">${rows.map(event => {
    const summary = eventSummary(event);
    return `
      <div class="event-row">
        <div class="event-time">${esc(fmtTime(event.ts))}</div>
        <div class="event-kind">${esc(summary.label)}</div>
        <div class="event-text">${esc(summary.text || event.task_description || '')}</div>
      </div>
    `;
  }).join('')}</div>`;
}

function logLines(events, limit = 12) {
  const rows = (events || []).slice(-limit);
  if (!rows.length) return '<div class="log-line">No logs yet.</div>';
  return rows.map(event => {
    const summary = eventSummary(event);
    return `<div class="log-line"><span class="time">${esc(fmtTime(event.ts))}</span> <span class="kind">${esc(summary.label)}</span> ${esc(summary.text)}</div>`;
  }).join('');
}

function runLauncher(title = 'New task') {
  return `
    <form class="panel pad" id="run-form">
      <div class="row-between">
        <h2 style="margin:0;font-size:14px">${esc(title)}</h2>
        <span class="tiny">Ctrl + Enter</span>
      </div>
      <textarea class="textarea" id="task-input" placeholder="Describe what you want done"></textarea>
      <div class="form-row">
        <input class="field mono" id="project-dir" value="${esc(state.projectDir)}" placeholder="Project dir (blank = sandbox)" spellcheck="false">
        <button class="btn small" type="button" id="use-repo-btn">Use repo</button>
      </div>
      <div class="warning" id="pdir-warn">Agents will have Edit, Write, and Bash access in this directory.</div>
      <div class="form-row wrap">
        <button class="btn primary" id="run-btn" type="submit">Run</button>
        <label class="check">engine
          <select class="select" id="engine-sel" style="width:auto;min-width:108px">
            <option value="" ${state.engine === '' ? 'selected' : ''}>per-role</option>
            <option value="claude" ${state.engine === 'claude' ? 'selected' : ''}>claude</option>
            <option value="codex" ${state.engine === 'codex' ? 'selected' : ''}>codex</option>
          </select>
        </label>
        <label class="check" id="autocommit-wrap">
          <input type="checkbox" id="autocommit-cb" ${state.autoCommit ? 'checked' : ''}>
          auto-commit verifier pass
        </label>
        <label class="check ${state.forceVisible ? '' : 'hidden'}" id="force-wrap">
          <input type="checkbox" id="force-cb" ${state.force ? 'checked' : ''}>
          override safety
        </label>
        <span class="tiny ${state.runStatusKind}">${esc(state.runStatus)}</span>
      </div>
    </form>
  `;
}

function renderOverview() {
  const c = state.summary.counts;
  const activeTasks = state.summary.active_tasks || [];
  const recent = filteredTasks().slice(0, 10);
  const activeAgents = activeTasks.flatMap(task => (task.agents || [])
    .filter(a => ACTIVE_AGENT_STATUSES.has(a.status))
    .map(a => ({agent: a, task}))).slice(0, 6);
  return `
    <section class="view">
      <div class="grid ops-grid">
        <aside class="grid">
          ${runLauncher('New agent task')}
          ${renderTaskFilter()}
          <div class="panel">
            <div class="panel-head"><h2>Task queue</h2><span class="count">${recent.length}</span></div>
            <div class="panel-body grid">${recent.length ? recent.map(t => taskCard(t, true)).join('') : '<div class="empty">No tasks found.</div>'}</div>
          </div>
        </aside>
        <section class="grid">
          <div class="grid cols-4">
            ${metric('Active Agents', fmtInt(c.active_agents), 'live workers', 'ok')}
            ${metric('Tasks in Progress', fmtInt(c.running_tasks), 'active queue', 'blue')}
            ${metric('Completed Today', fmtInt(c.completed_tasks), 'all completed', 'ok')}
            ${metric('Blocked', fmtInt(c.blocked_tasks), 'failed or killed', c.blocked_tasks ? 'bad' : '')}
          </div>
          <div class="panel">
            <div class="panel-head"><h2>Active agents</h2><span class="spacer"></span><button class="btn small" data-view="workflow" type="button">View all</button></div>
            <div class="panel-body grid cols-2">
              ${activeAgents.length ? activeAgents.map(({agent, task}) => agentCard(agent, task)).join('') : '<div class="empty">No active agents.</div>'}
            </div>
          </div>
        </section>
        <section class="grid">
          ${renderRecentHighlights()}
          ${renderIdeasPanel()}
        </section>
      </div>
    </section>
  `;
}

function renderTaskFilter() {
  return `
    <div class="panel pad">
      <div class="form-row" style="margin-top:0">
        <input class="field" id="task-search" value="${esc(state.taskSearch)}" type="search" placeholder="Search tasks">
        <select class="select" id="task-status-filter" style="width:auto;min-width:126px">
          ${['', 'active', 'running', 'done', 'failed', 'killed', 'terminal'].map(v => `<option value="${v}" ${state.taskStatus === v ? 'selected' : ''}>${v || 'all statuses'}</option>`).join('')}
        </select>
      </div>
    </div>
  `;
}

function filteredTasks() {
  const q = state.taskSearch.toLowerCase();
  return (state.summary.recent_tasks || []).filter(task => {
    const status = task.status || '';
    const statusOk =
      !state.taskStatus ||
      status === state.taskStatus ||
      (state.taskStatus === 'active' && !TERMINAL.has(status)) ||
      (state.taskStatus === 'terminal' && TERMINAL.has(status));
    const qOk = !q || [
      task.description, task.id, task.result, task.dispatch_decision, task.status
    ].some(value => String(value || '').toLowerCase().includes(q));
    return statusOk && qOk;
  });
}

function renderRecentHighlights() {
  const tasks = (state.summary.recent_tasks || []).filter(t => TERMINAL.has(t.status)).slice(0, 5);
  return `
    <div class="panel">
      <div class="panel-head"><h2>Recent highlights</h2><span class="count">${tasks.length}</span></div>
      <div class="panel-body grid">
        ${tasks.length ? tasks.map(t => taskCard(t, true)).join('') : '<div class="empty">No completed work yet.</div>'}
      </div>
    </div>
  `;
}

function renderIdeasPanel() {
  const ideas = state.ideas;
  if (!ideas) {
    return '<div class="panel pad"><div class="empty">Ideas log unavailable.</div></div>';
  }
  const upcoming = ideas.upcoming || [];
  const completed = ideas.completed || [];
  return `
    <div class="panel">
      <div class="panel-head">
        <h2>Self-improvement log</h2>
        <span class="count">${ideas.counts?.upcoming || 0} ahead</span>
        <span class="spacer"></span>
        <button class="btn small" id="ideas-generate" type="button">Generate ideas</button>
      </div>
      <div class="panel-body grid">
        ${upcoming.slice(0, 4).map(row => ideaRow(row)).join('') || '<div class="empty">No queued ideas.</div>'}
        ${completed.slice(0, 2).map(row => ideaRow(row)).join('')}
      </div>
    </div>
  `;
}

function ideaRow(row) {
  return `
    <div class="idea-row" style="padding:9px">
      <div class="task-title" style="font-size:12px">${esc(row.text || '(empty idea)')}</div>
      <div class="task-meta">${badge(row.status || 'idea', row.status)}<span class="tiny">line ${esc(row.line || '')}</span></div>
    </div>
  `;
}

function renderWorkflow() {
  const task = selectedOrFirstActive();
  return `
    <section class="view">
      <div class="panel">
        <div class="panel-head">
          <h2>Workflow: ${esc(task?.description || 'No active workflow')}</h2>
          ${task ? badge(task.status, task.status) : ''}
          <span class="spacer"></span>
          <button class="btn small" data-view="overview" type="button">Run</button>
          <button class="btn small" data-view="developer" type="button">Inspect</button>
        </div>
        <div class="panel-body workflow-shell">
          ${workflowGraph(task)}
          <aside class="execution-side">
            ${executionDetails(task)}
            <div class="panel">
              <div class="panel-head"><h2>Live logs</h2></div>
              <div class="panel-body"><div class="log-box">${logLines(state.selectedEvents, 10)}</div></div>
            </div>
          </aside>
        </div>
      </div>
    </section>
  `;
}

function selectedOrFirstActive() {
  return state.selectedTask || (state.summary.active_tasks || [])[0] || (state.summary.recent_tasks || [])[0] || null;
}

function workflowGraph(task) {
  if (!task) return '<div class="workflow-canvas"><div class="empty">No workflow selected.</div></div>';
  let agents = task.agents || [];
  if (!agents.length && state.selectedTask?.id === task.id) agents = state.selectedTask.agents || [];
  const levels = {};
  if (!agents.length) {
    agents = [{role: task.dispatch_decision || 'dispatcher', status: task.status || 'pending', depth: 0, tokens_used: task.tokens_used || 0}];
  }
  for (const agent of agents) {
    const depth = number(agent.depth);
    if (!levels[depth]) levels[depth] = [];
    levels[depth].push(agent);
  }
  return `
    <div class="workflow-canvas">
      ${Object.keys(levels).sort((a, b) => Number(a) - Number(b)).map(depth => `
        <div class="workflow-level">
          ${levels[depth].slice(0, 5).map(agent => `
            <div class="flow-node">
              <div class="row-between">
                <span class="role">${esc(agent.role || 'agent')}</span>
                <span class="status-dot ${safeClass(agent.status)}"></span>
              </div>
              <div class="work">${esc(agent.status || 'unknown')} | d${esc(agent.depth || 0)}</div>
              ${progress(agent.status === 'done' ? 100 : taskProgress(task))}
            </div>
          `).join('')}
        </div>
      `).join('')}
    </div>
  `;
}

function executionDetails(task) {
  if (!task) return '<div class="panel pad"><div class="empty">No execution details.</div></div>';
  return `
    <div class="panel">
      <div class="panel-head"><h2>Execution details</h2></div>
      <div class="panel-body grid">
        <div class="row-between"><span class="muted">Workflow ID</span><span class="mono">${esc(task.id)}</span></div>
        <div class="row-between"><span class="muted">Started</span><span>${esc(fmtRelative(task.created_at))}</span></div>
        <div class="row-between"><span class="muted">Status</span>${badge(task.status, task.status)}</div>
        <div class="row-between"><span class="muted">Progress</span><span>${taskProgress(task)}%</span></div>
        ${progress(taskProgress(task))}
      </div>
    </div>
  `;
}

function renderSelfIterating() {
  const auto = state.autonomy || {};
  const activeTasks = state.summary.active_tasks || [];
  const autoAgents = activeTasks.flatMap(task => (task.agents || []).map(agent => ({agent, task}))).slice(0, 3);
  const autoMessage = state.autoStatusMessage || auto.last_error || (
    state.projectDir ? 'Ready to start self-iteration.' : 'No project directory selected.'
  );
  const autoMessageClass = state.autoStatusKind === 'ok' ? 'ok-text'
    : (state.autoStatusKind === 'bad' || auto.last_error ? 'bad-text' : 'muted');
  return `
    <section class="view">
      <div class="grid self-grid">
        <section class="grid">
          <div class="panel self-hero">
            <div class="row-between">
              <div>
                <h2 style="margin:0 0 6px;font-size:21px">Self Iterating Mode</h2>
                <div class="muted">Agents scout, run, verify, and log self-improvement tasks.</div>
              </div>
              <button class="toggle-switch ${auto.running ? 'on' : ''}" id="${auto.running ? 'auto-stop-toggle' : 'auto-start-toggle'}" type="button" aria-label="Toggle autonomy"></button>
            </div>
            <div class="grid cols-3">
              <label class="grid" style="gap:5px"><span class="tiny">Quality threshold</span><select class="select" id="quality-threshold"><option value="70">70%</option><option value="80" ${state.quality === '80' ? 'selected' : ''}>80%</option><option value="90" ${state.quality === '90' ? 'selected' : ''}>90%</option></select></label>
              <label class="grid" style="gap:5px"><span class="tiny">Max iterations</span><input class="field" id="auto-iter" type="number" min="1" max="50" value="${esc(auto.max_iterations || 5)}"></label>
              <label class="grid" style="gap:5px"><span class="tiny">Seconds gap</span><input class="field" id="auto-interval" type="number" min="10" max="600" value="${esc(auto.interval_seconds || 30)}"></label>
            </div>
            <div class="panel soft pad">
              <div class="row-between">
                <strong>Target project</strong>
                <button class="btn small" id="self-use-repo-btn" type="button">Use repo</button>
              </div>
              <div class="mono tiny" style="margin-top:8px;overflow-wrap:anywhere">${esc(state.projectDir || 'No project directory selected')}</div>
              <div class="tiny" style="margin-top:7px">Self-iteration gives agents write and shell access in this directory.</div>
            </div>
            <div class="row-between">
              <span>${badge(auto.running ? 'Running' : 'Idle', auto.running ? 'running' : 'pending')}</span>
              <span class="tiny">${esc(auto.completed || 0)} / ${esc(auto.max_iterations || 0)} iterations ${auto.last_status ? '| last: ' + esc(auto.last_status) : ''}</span>
            </div>
            <div class="tiny ${autoMessageClass}" style="overflow-wrap:anywhere">${esc(autoMessage)}</div>
          </div>
          <div class="panel">
            <div class="panel-head"><h2>Active agents in self iteration</h2></div>
            <div class="panel-body grid cols-3">
              ${autoAgents.length ? autoAgents.map(({agent, task}) => agentCard(agent, task)).join('') : '<div class="empty">No active self-iteration agents.</div>'}
            </div>
          </div>
        </section>
        <aside class="grid">
          ${runLauncher('Seed improvement task')}
          ${renderIdeasPanel()}
        </aside>
      </div>
    </section>
  `;
}

function renderExecutive() {
  const c = state.summary.counts;
  return `
    <section class="view">
      <div class="grid cols-4">
        ${metric('Active Agents', fmtInt(c.active_agents), 'current load', 'blue')}
        ${metric('Tasks Completed', fmtInt(c.completed_tasks), 'terminal success', 'ok')}
        ${metric('Blocked Tasks', fmtInt(c.blocked_tasks), 'needs attention', c.blocked_tasks ? 'bad' : '')}
        ${metric('Success Rate', fmtPct(c.success_rate), 'done / terminal', 'ok')}
      </div>
      <div class="grid cols-2">
        <div class="panel chart-panel">
          <div class="panel-head"><h2>Performance over time</h2></div>
          <div class="panel-body">${trendChart()}</div>
        </div>
        <div class="panel chart-panel">
          <div class="panel-head"><h2>Tasks by status</h2></div>
          <div class="panel-body">${statusDonut()}</div>
        </div>
      </div>
      <div class="panel">
        <div class="panel-head"><h2>Agent overview</h2></div>
        <div class="panel-body">${agentOverviewTable()}</div>
      </div>
    </section>
  `;
}

function trendChart() {
  const trend = state.summary.trend || [];
  const max = Math.max(1, ...trend.map(r => number(r.completed) + number(r.failed)));
  return `
    <div class="bar-chart">
      ${trend.map(row => {
        const total = number(row.completed) + number(row.failed);
        return `
          <div class="bar-col ${row.failed ? 'fail' : ''}">
            <div class="bar-stack" style="--h:${Math.max(4, total / max * 100)}"></div>
            <div class="bar-label">${esc(row.label)}</div>
          </div>
        `;
      }).join('')}
    </div>
  `;
}

function statusDonut() {
  const counts = state.summary.status_counts || {};
  const done = number(counts.done);
  const active = Object.entries(counts).filter(([k]) => !TERMINAL.has(k)).reduce((sum, [, v]) => sum + number(v), 0);
  const blocked = number(counts.failed) + number(counts.killed);
  const other = Object.values(counts).reduce((sum, v) => sum + number(v), 0) - done - active - blocked;
  const total = Math.max(1, done + active + blocked + other);
  const donePct = done / total * 100;
  const activePct = donePct + active / total * 100;
  const blockedPct = activePct + blocked / total * 100;
  return `
    <div class="donut-wrap">
      <div class="donut" data-total="${done + active + blocked + other}" style="--done:${donePct}%;--active:${activePct}%;--blocked:${blockedPct}%"></div>
      <div class="legend">
        ${legendRow('Completed', done, 'var(--green)')}
        ${legendRow('In progress', active, 'var(--blue)')}
        ${legendRow('Blocked', blocked, 'var(--red)')}
        ${legendRow('Other', other, '#94a3b8')}
      </div>
    </div>
  `;
}

function legendRow(label, value, color) {
  return `<div class="legend-row"><span class="legend-color" style="background:${color}"></span><span>${esc(label)}</span><strong>${fmtInt(value)}</strong></div>`;
}

function agentOverviewTable() {
  const rows = (state.summary.active_tasks || []).flatMap(task => (task.agents || []).map(agent => ({task, agent}))).slice(0, 8);
  if (!rows.length) return '<div class="empty">No active agent rows.</div>';
  return `
    <div class="table">
      <div class="table-head"><span>Agent</span><span>Owner</span><span>Task</span><span>Status</span><span>Priority</span></div>
      ${rows.map(({task, agent}) => `
        <div class="table-row" data-task-id="${esc(task.id)}">
          <strong>${esc(agent.role || 'agent')}</strong>
          <span>${esc(agent.id ? agent.id.slice(-6) : 'system')}</span>
          <span>${esc(task.description || '')}</span>
          <span>${badge(agent.status || task.status, agent.status || task.status)}</span>
          <span>${badge(priority(task), priority(task))}</span>
        </div>
      `).join('')}
    </div>
  `;
}

function renderDeveloper() {
  const task = selectedOrFirstActive();
  return `
    <section class="view">
      <div class="grid dev-grid">
        <section class="grid">
          <div class="panel">
            <div class="panel-head">
              <h2>Code agent run</h2>
              ${task ? badge(task.status, task.status) : ''}
              <span class="spacer"></span>
              ${task ? `<span class="mono tiny">${esc(task.id)}</span>` : ''}
            </div>
            <div class="panel-body grid">
              ${task ? developerSummary(task) : '<div class="empty">Select a task to inspect.</div>'}
            </div>
          </div>
          <div class="panel">
            <div class="panel-head"><h2>Logs</h2><span class="spacer"></span><button class="btn small" type="button" id="refresh-btn">Refresh</button></div>
            <div class="panel-body"><div class="log-box">${logLines(state.selectedEvents, 18)}</div></div>
          </div>
        </section>
        <aside class="grid">
          <div class="panel">
            <div class="panel-head"><h2>Execution steps</h2></div>
            <div class="panel-body">${developerSteps()}</div>
          </div>
          <div class="panel">
            <div class="panel-head"><h2>Tool calls</h2></div>
            <div class="panel-body">${eventRows((state.selectedEvents || []).filter(e => e.kind === 'tool_use'), 8)}</div>
          </div>
        </aside>
      </div>
    </section>
  `;
}

function developerSummary(task) {
  return `
    <div class="grid cols-4">
      ${metric('Steps', fmtInt((state.selectedEvents || []).length), 'events logged', 'blue')}
      ${metric('Tools Used', fmtInt((state.selectedEvents || []).filter(e => e.kind === 'tool_use').length), 'tool calls')}
      ${metric('Tests', fmtInt((state.selectedEvents || []).filter(e => /test|verify|lint/i.test(e.kind + e.payload)).length), 'signals')}
      ${metric('Duration', fmtDuration(task.created_at, task.updated_at), 'elapsed')}
    </div>
    <div class="panel soft pad">
      <div class="task-title">${esc(task.description || '')}</div>
      <div class="task-meta" style="margin-top:9px">
        ${badge(task.status, task.status)}
        ${badge(task.dispatch_decision || 'unknown', task.dispatch_decision)}
        ${badge(priority(task), priority(task))}
      </div>
    </div>
    ${task.result ? `<div class="panel soft pad"><strong>Final result</strong><div class="muted" style="margin-top:8px;white-space:pre-wrap">${esc(task.result)}</div></div>` : ''}
  `;
}

function developerSteps() {
  const events = state.selectedEvents || [];
  const important = events.filter(e => !['agent_output'].includes(e.kind)).slice(0, 9);
  if (!important.length) return '<div class="empty">No execution steps yet.</div>';
  return `<div class="developer-steps">${important.map(event => {
    const s = eventSummary(event);
    return `<div class="step-row"><span>${esc(s.label)}</span><span>${badge(stepStatus(event), stepStatus(event))}</span></div>`;
  }).join('')}</div>`;
}

function stepStatus(event) {
  if (/done|complete|passed/.test(event.kind)) return 'completed';
  if (/error|failed|denied|hard_stop/.test(event.kind)) return 'blocked';
  if (/started|request|tool|spawn|running/.test(event.kind)) return 'in-progress';
  return 'pending';
}

function renderKanban() {
  const columns = kanbanColumns();
  return `
    <section class="view">
      <div class="row-between">
        <h2 style="margin:0">Agent Tasks</h2>
        <div class="form-row" style="margin-top:0">
          <select class="select" id="task-status-filter" style="width:auto;min-width:130px">
            ${['', 'active', 'running', 'done', 'failed', 'killed', 'terminal'].map(v => `<option value="${v}" ${state.taskStatus === v ? 'selected' : ''}>${v || 'all statuses'}</option>`).join('')}
          </select>
          <button class="btn primary" data-view="overview" type="button">New Task</button>
        </div>
      </div>
      <div class="kanban">
        ${columns.map(col => `
          <div class="kanban-col">
            <div class="kanban-head"><span>${esc(col.title)}</span><span class="count">${col.tasks.length}</span></div>
            <div class="kanban-list">${col.tasks.map(kanbanCard).join('') || '<div class="empty">No tasks.</div>'}</div>
          </div>
        `).join('')}
      </div>
    </section>
  `;
}

function kanbanColumns() {
  const tasks = filteredTasks();
  const cols = [
    {id: 'backlog', title: 'Backlog', tasks: []},
    {id: 'planning', title: 'Planning', tasks: []},
    {id: 'progress', title: 'In Progress', tasks: []},
    {id: 'reviewing', title: 'Reviewing', tasks: []},
    {id: 'completed', title: 'Completed', tasks: []},
    {id: 'failed', title: 'Failed', tasks: []},
  ];
  const byId = Object.fromEntries(cols.map(c => [c.id, c]));
  for (const task of tasks) {
    const status = task.status || '';
    const text = `${task.description || ''} ${task.result || ''}`.toLowerCase();
    if (status === 'done') byId.completed.tasks.push(task);
    else if (status === 'failed' || status === 'killed') byId.failed.tasks.push(task);
    else if (text.includes('review') || text.includes('verify') || text.includes('test')) byId.reviewing.tasks.push(task);
    else if (status === 'pending' || status === 'dispatching') byId.planning.tasks.push(task);
    else if (status === 'running' || status === 'spawning') byId.progress.tasks.push(task);
    else byId.backlog.tasks.push(task);
  }
  return cols;
}

function kanbanCard(task) {
  const d = difficulty(task);
  return `
    <div class="kanban-card" data-task-id="${esc(task.id)}">
      <div class="task-title">${esc(task.description || '(no description)')}</div>
      <div class="task-meta">${badge(task.status, task.status)}${badge(priority(task), priority(task))}</div>
      ${progress(taskProgress(task))}
      <div class="tiny">${esc(task.dispatch_decision || 'unassigned')} | ${esc(fmtRelative(task.updated_at || task.created_at))}</div>
    </div>
  `;
}

function renderControlRoom() {
  const c = state.summary.counts;
  const task = selectedOrFirstActive();
  return `
    <section class="control-room view">
      <div class="row-between">
        <h2 style="margin:0">Agent Control Room</h2>
        <div class="form-row" style="margin-top:0">
          <button class="btn small" data-view="workflow" type="button">All workflows</button>
          <button class="btn small" id="refresh-btn" type="button">Last 24h</button>
        </div>
      </div>
      <div class="grid cols-4">
        ${metric('Active Agents', fmtInt(c.active_agents), 'live', 'blue')}
        ${metric('Workflows Running', fmtInt(c.running_tasks), 'active', 'ok')}
        ${metric('Tasks Completed', fmtInt(c.completed_tasks), 'done', 'ok')}
        ${metric('Success Rate', fmtPct(c.success_rate), 'system health', 'ok')}
      </div>
      <div class="grid wide-grid">
        <div class="panel">
          <div class="panel-head"><h2>Workflow overview</h2></div>
          <div class="panel-body">${workflowGraph(task)}</div>
        </div>
        <aside class="grid">
          <div class="panel">
            <div class="panel-head"><h2>Live activity</h2></div>
            <div class="panel-body">${eventRows(state.summary.recent_events || [], 8)}</div>
          </div>
          <div class="panel">
            <div class="panel-head"><h2>System health</h2></div>
            <div class="panel-body grid">
              ${healthRow('CPU usage', Math.min(96, 18 + c.active_agents * 7))}
              ${healthRow('Memory usage', Math.min(92, 24 + c.running_tasks * 8))}
              ${healthRow('Disk usage', Math.min(88, 21 + c.blocked_tasks * 3))}
              ${healthRow('Network', Math.min(95, 20 + c.tokens_used / 1000))}
            </div>
          </div>
        </aside>
      </div>
      <div class="panel">
        <div class="panel-head"><h2>Recent logs</h2></div>
        <div class="panel-body"><div class="log-box">${logLines(state.summary.recent_events || [], 12)}</div></div>
      </div>
    </section>
  `;
}

function healthRow(label, pct) {
  const n = Math.round(Math.max(0, Math.min(100, pct)));
  return `<div><div class="row-between tiny"><span>${esc(label)}</span><span>${n}%</span></div>${progress(n)}</div>`;
}

function renderHome() {
  return `
    <section class="home-view">
      <div class="home-hero">
        <div>
          <h1>Manage Your AI Agents in One Place</h1>
          <p>Orchestrate, monitor, and optimize agent workflows from a focused local control surface.</p>
          <div class="home-actions">
            <button class="btn primary" data-view="overview" type="button">Launch Agent Manager</button>
            <button class="btn" data-view="executive" type="button">View executive dashboard</button>
          </div>
        </div>
      </div>
      <div class="feature-grid">
        ${featureCard('O', 'Orchestrate Agents', 'Connect roles, tasks, and workflow state in one operational view.', 'workflow')}
        ${featureCard('M', 'Monitor Progress', 'Track real-time progress, logs, verification, and performance.', 'developer')}
        ${featureCard('S', 'Enable Self Iteration', 'Let the system generate ideas and run improvement loops.', 'self-iterating')}
      </div>
    </section>
  `;
}

function featureCard(mark, title, text, view) {
  return `
    <div class="feature-card">
      <div class="mark">${esc(mark)}</div>
      <h2 style="margin:0;font-size:15px">${esc(title)}</h2>
      <p class="muted" style="margin:0">${esc(text)}</p>
      <button class="btn small" data-view="${esc(view)}" type="button">Open</button>
    </div>
  `;
}

// ============================================================
// Replay view (Phase 3d)
// ============================================================

function renderReplay() {
  const tasks = (state.summary && state.summary.tasks) || [];
  const projectsById = {};
  for (const p of (state.projects || [])) projectsById[p.id] = p;

  const taskList = tasks.length === 0
    ? '<div class="empty">No tasks yet. Submit a task to see it here.</div>'
    : `<div class="replay-task-list">${
        tasks.map(t => {
          const sel = t.id === state.selectedTaskId ? ' selected' : '';
          const proj = (t.project_id && projectsById[t.project_id])
            ? projectsById[t.project_id].label : '';
          const projTag = proj ? `<span class="badge muted">${esc(proj)}</span>` : '';
          return `<button class="replay-task-row${sel}" data-replay-task="${esc(t.id)}" type="button">
            <span class="kind">${badge(t.status || 'unknown', safeClass(t.status))}</span>
            <span class="desc">${esc((t.description || '').slice(0, 80))}</span>
            ${projTag}
            <span class="muted small">${fmtInt(t.event_count || 0)} events</span>
          </button>`;
        }).join('')
      }</div>`;

  const events = state.selectedEvents || [];
  const cursor = state.replayCursor == null ? events.length : state.replayCursor;
  const shown = events.slice(0, cursor);

  let timeline = '';
  if (!state.selectedTaskId) {
    timeline = '<div class="empty">Pick a task on the left to replay it.</div>';
  } else if (events.length === 0) {
    timeline = '<div class="empty">No events recorded for this task yet.</div>';
  } else {
    const firstTs = events[0].ts;
    const lastTs = events[events.length - 1].ts;
    const span = Math.max(0.001, lastTs - firstTs);
    timeline = `
      <div class="replay-scrubber">
        <input type="range" id="replay-scrub" min="0" max="${events.length}" value="${cursor}" step="1">
        <div class="replay-scrub-readout">
          <span>Event ${fmtInt(cursor)} of ${fmtInt(events.length)}</span>
          <span class="muted">${
            cursor > 0 ? `+${(events[Math.min(cursor - 1, events.length - 1)].ts - firstTs).toFixed(1)}s` : '0s'
          }</span>
        </div>
      </div>
      <div class="replay-events">
        ${shown.map(e => {
          const dt = (e.ts - firstTs).toFixed(2);
          const agent = e.agent_id ? `<span class="muted small">${esc(e.agent_id.slice(-6))}</span>` : '';
          return `<div class="replay-event">
            <span class="muted small mono">+${dt}s</span>
            <span class="kind">${badge(e.kind, safeClass(e.kind))}</span>
            ${agent}
            <span class="payload">${esc((e.payload || '').slice(0, 200))}</span>
          </div>`;
        }).join('')}
      </div>
    `;
  }

  return `
    <section class="replay-grid">
      <aside class="panel">
        <div class="panel-head"><h2>Past runs</h2></div>
        <div class="panel-body">${taskList}</div>
      </aside>
      <main class="panel">
        <div class="panel-head">
          <h2>${state.selectedTask
            ? esc((state.selectedTask.description || '').slice(0, 80))
            : 'Run replay'}</h2>
          ${state.selectedTask ? `<span class="muted small">${esc(state.selectedTask.status || '')}</span>` : ''}
        </div>
        <div class="panel-body">${timeline}</div>
      </main>
    </section>
  `;
}

// ============================================================
// Compare view (Phase 3e) — fire the same task on two engines
// side-by-side. The form posts to /api/run with `engines: [a, b]`,
// which the server fans out into two launch_run calls and returns
// both task IDs. The columns then poll each task's events.
// ============================================================

function renderCompare() {
  const runs = state.compareRunIds || [];
  const engines = state.compareEngines || ['claude', 'codex'];

  let columns = '';
  if (runs.length === 0) {
    columns = `
      <div class="empty">
        Fill in a task description and click <strong>Compare</strong>.
        The same task will run once per selected engine, side by side.
      </div>
    `;
  } else {
    columns = `<div class="compare-cols">${
      runs.map((tid, i) => {
        const events = state.compareEvents[tid] || [];
        const task = state.compareTasks[tid];
        const engine = engines[i] || '?';
        const status = task ? task.status : 'launching';
        return `
          <div class="compare-col">
            <div class="compare-col-head">
              <span class="kind">${badge(engine, 'engine-' + safeClass(engine))}</span>
              <span class="muted small">${esc(status)}</span>
            </div>
            <div class="compare-col-events">
              ${events.length === 0
                ? '<div class="muted small">no events yet…</div>'
                : events.slice(-200).map(e =>
                    `<div class="replay-event">
                      <span class="kind">${badge(e.kind, safeClass(e.kind))}</span>
                      <span class="payload">${esc((e.payload || '').slice(0, 200))}</span>
                    </div>`
                  ).join('')}
            </div>
            ${task && task.result
              ? `<div class="compare-result"><pre>${esc(task.result.slice(0, 2000))}</pre></div>`
              : ''}
          </div>
        `;
      }).join('')
    }</div>`;
  }

  return `
    <section class="compare-grid">
      <div class="panel">
        <div class="panel-head"><h2>Compare engines on the same task</h2></div>
        <div class="panel-body">
          <div class="form-row" style="grid-template-columns: 90px 1fr;">
            <label>Task</label>
            <textarea id="compare-desc" rows="3" placeholder="Describe a task that both engines will attempt"></textarea>
          </div>
          <div class="form-row">
            <label>Engine A</label>
            <select id="compare-engine-a">
              <option value="claude" ${engines[0]==='claude'?'selected':''}>claude</option>
              <option value="codex" ${engines[0]==='codex'?'selected':''}>codex</option>
            </select>
          </div>
          <div class="form-row">
            <label>Engine B</label>
            <select id="compare-engine-b">
              <option value="claude" ${engines[1]==='claude'?'selected':''}>claude</option>
              <option value="codex" ${engines[1]==='codex'?'selected':''}>codex</option>
            </select>
          </div>
          <button class="btn" id="compare-submit" type="button">Compare</button>
        </div>
      </div>
      ${columns}
    </section>
  `;
}

async function submitCompare() {
  const descEl = document.getElementById('compare-desc');
  const aEl = document.getElementById('compare-engine-a');
  const bEl = document.getElementById('compare-engine-b');
  if (!descEl || !descEl.value.trim()) {
    alert('Enter a task description.');
    return;
  }
  const engines = [
    (aEl ? aEl.value : 'claude'),
    (bEl ? bEl.value : 'codex'),
  ];
  state.compareEngines = engines;
  const body = {
    description: descEl.value.trim(),
    project_dir: state.projectDir || '',
    force: false,
    auto_commit: state.autoCommit || false,
    engines: engines,
  };
  const res = await apiJSON('/api/run', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify(body),
  });
  if (!res || !res.ok) {
    alert((res && res.runs && res.runs[0] && res.runs[0].error)
          || 'compare failed; check logs');
    return;
  }
  // Compare backend returns task_id per run if launched successfully.
  // The actual ID gets assigned when run.py writes its first row; the
  // polling tick will reconcile by description+launch_id heuristic.
  // For the MVP we just remember launch_ids and try to find tasks by
  // a recent-window match on the next refresh.
  state.compareLaunchedAt = Date.now();
  state.compareLaunchIds = res.runs.map(r => r.launch_id).filter(Boolean);
  state.compareRunIds = [];
  state.compareEvents = {};
  state.compareTasks = {};
  await refreshCompareRuns();
  render();
}

async function refreshCompareRuns() {
  // After a compare submit, look up the newest tasks matching our
  // launch_ids. Tasks expose ORCHESTRATOR_LAUNCH_ID in their
  // task_started event payload, so we hit /api/tasks and pick the
  // most recent two that haven't been claimed.
  if (!state.compareLaunchIds || state.compareLaunchIds.length === 0) return;
  const all = await apiJSON('/api/tasks').catch(() => []);
  // For MVP: just take the two most recent tasks created after the
  // compare submit. This is imprecise but fine without a launch_id index.
  const candidates = (all || [])
    .filter(t => t.created_at && state.compareLaunchedAt &&
                 (t.created_at * 1000) >= (state.compareLaunchedAt - 5000))
    .slice(0, 2);
  state.compareRunIds = candidates.map(t => t.id);
  for (const t of candidates) {
    state.compareTasks[t.id] = t;
    state.compareEvents[t.id] = await apiJSON(
      '/api/task/' + encodeURIComponent(t.id) + '/events?since=0'
    ).catch(() => []);
  }
}

// ============================================================
// Schedule view (Phase 3f)
// ============================================================

function fmtNextFire(ts) {
  if (!ts) return '-';
  const dt = new Date(ts * 1000);
  const now = Date.now();
  const delta = dt.getTime() - now;
  const abs = dt.toISOString().replace('T', ' ').slice(0, 19);
  if (Math.abs(delta) < 60_000) return `${abs} (now)`;
  const mins = Math.round(delta / 60_000);
  if (Math.abs(mins) < 60) return `${abs} (${mins > 0 ? 'in ' : ''}${mins}m${mins < 0 ? ' ago' : ''})`;
  const hrs = (delta / 3_600_000).toFixed(1);
  return `${abs} (${hrs > 0 ? 'in ' : ''}${hrs}h${hrs < 0 ? ' ago' : ''})`;
}

function renderSchedule() {
  const schedules = state.schedules || [];
  const projectsById = {};
  for (const p of (state.projects || [])) projectsById[p.id] = p;

  const rows = schedules.length === 0
    ? '<div class="empty">No schedules. Add one below.</div>'
    : `<table class="projects-table"><thead>
        <tr><th>Task</th><th>Project</th><th>Engine</th><th>Interval</th>
            <th>Next fire</th><th>Enabled</th><th></th></tr>
      </thead><tbody>${
        schedules.map(s => {
          const proj = (s.project_id && projectsById[s.project_id])
            ? projectsById[s.project_id].label : '-';
          const intvl = s.interval_seconds > 0
            ? `${s.interval_seconds}s`
            : 'one-shot';
          return `<tr>
            <td>${esc((s.description || '').slice(0, 80))}</td>
            <td>${esc(proj)}</td>
            <td>${esc(s.engine || '(per-role)')}</td>
            <td>${esc(intvl)}</td>
            <td class="mono small">${esc(fmtNextFire(s.next_fire_at))}</td>
            <td>
              <label class="switch">
                <input type="checkbox" data-sched-toggle="${esc(s.id)}"
                       ${s.enabled ? 'checked' : ''}>
              </label>
            </td>
            <td><button class="btn small danger" data-delete-sched="${esc(s.id)}" type="button">Delete</button></td>
          </tr>`;
        }).join('')
      }</tbody></table>`;

  const projectOpts = (state.projects || []).map(p =>
    `<option value="${esc(p.id)}">${esc(p.label)}</option>`).join('');

  return `
    <section class="projects-grid">
      <div class="panel">
        <div class="panel-head"><h2>Scheduled runs</h2></div>
        <div class="panel-body">${rows}</div>
      </div>
      <div class="panel">
        <div class="panel-head"><h2>Add a schedule</h2></div>
        <div class="panel-body">
          <div class="form-row" style="grid-template-columns:90px 1fr">
            <label>Task</label>
            <textarea id="sched-desc" rows="2" placeholder="Task prompt to fire"></textarea>
          </div>
          <div class="form-row">
            <label>Project</label>
            <select id="sched-project">
              <option value="">(no project)</option>
              ${projectOpts}
            </select>
          </div>
          <div class="form-row">
            <label>Engine</label>
            <select id="sched-engine">
              <option value="">(per-role default)</option>
              <option value="claude">claude</option>
              <option value="codex">codex</option>
            </select>
          </div>
          <div class="form-row">
            <label>Interval</label>
            <input type="number" id="sched-interval" min="0" value="3600"
                   placeholder="seconds (0 = one-shot)">
          </div>
          <div class="form-row">
            <label>First fire</label>
            <input type="number" id="sched-first-delay" min="0" value="60"
                   placeholder="seconds from now">
          </div>
          <div class="form-row">
            <label><input type="checkbox" id="sched-auto-commit"> Auto-commit</label>
          </div>
          <button class="btn" id="sched-add" type="button">Add schedule</button>
        </div>
      </div>
    </section>
  `;
}

async function addSchedule() {
  const desc = (document.getElementById('sched-desc') || {}).value || '';
  const project = (document.getElementById('sched-project') || {}).value || '';
  const engine = (document.getElementById('sched-engine') || {}).value || '';
  const interval = parseInt(
    (document.getElementById('sched-interval') || {}).value || '0', 10) || 0;
  const firstDelay = parseInt(
    (document.getElementById('sched-first-delay') || {}).value || '60', 10) || 0;
  const ac = (document.getElementById('sched-auto-commit') || {}).checked;
  if (!desc.trim()) {
    alert('Task description is required.');
    return;
  }
  const body = {
    description: desc.trim(),
    project_id: project || null,
    engine: engine || null,
    interval_seconds: interval,
    next_fire_at: (Date.now() / 1000) + firstDelay,
    auto_commit: !!ac,
    enabled: true,
  };
  const res = await apiJSON('/api/schedules', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify(body),
  });
  if (!res || !res.ok) {
    alert((res && res.error) || 'add schedule failed');
    return;
  }
  await refreshData();
  render();
}

async function toggleSchedule(scheduleId, enabled) {
  await apiJSON('/api/schedules/' + encodeURIComponent(scheduleId), {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({enabled: !!enabled}),
  });
  await refreshData();
  render();
}

async function deleteSchedule(scheduleId) {
  await fetch('/api/schedules/' + encodeURIComponent(scheduleId),
              {method: 'DELETE'});
  await refreshData();
  render();
}

// ============================================================
// Projects view (Phase 3c UI surface)
// ============================================================

function renderProjects() {
  const projects = state.projects || [];
  const rows = projects.length === 0
    ? '<div class="empty">No projects yet. Add one below.</div>'
    : `<table class="projects-table"><thead>
        <tr><th>Label</th><th>Path</th><th>Engine</th><th>Auto-commit</th><th></th></tr>
      </thead><tbody>${
        projects.map(p => `
          <tr>
            <td>${esc(p.label)}</td>
            <td class="mono small">${esc(p.path)}</td>
            <td>${esc(p.default_engine || '(per-role)')}</td>
            <td>${p.default_auto_commit ? 'yes' : 'no'}</td>
            <td><button class="btn small danger" data-delete-project="${esc(p.id)}" type="button">Delete</button></td>
          </tr>
        `).join('')
      }</tbody></table>`;

  return `
    <section class="projects-grid">
      <div class="panel">
        <div class="panel-head"><h2>Registered projects</h2></div>
        <div class="panel-body">${rows}</div>
      </div>
      <div class="panel">
        <div class="panel-head"><h2>Add a project</h2></div>
        <div class="panel-body">
          <div class="form-row">
            <label>Path</label>
            <input type="text" id="project-path" placeholder="/absolute/path/to/repo">
          </div>
          <div class="form-row">
            <label>Label</label>
            <input type="text" id="project-label" placeholder="My project">
          </div>
          <div class="form-row">
            <label>Engine</label>
            <select id="project-engine">
              <option value="">(per-role default)</option>
              <option value="claude">claude</option>
              <option value="codex">codex</option>
            </select>
          </div>
          <div class="form-row">
            <label><input type="checkbox" id="project-auto-commit"> Auto-commit by default</label>
          </div>
          <button class="btn" id="project-add" type="button">Add project</button>
        </div>
      </div>
    </section>
  `;
}

document.addEventListener('click', async event => {
  const nav = event.target.closest('button[data-view]');
  if (nav) {
    event.preventDefault();
    location.hash = nav.getAttribute('data-view');
    return;
  }
  const taskEl = event.target.closest('[data-task-id]');
  if (taskEl) {
    state.selectedTaskId = taskEl.getAttribute('data-task-id');
    await loadSelectedTask();
    if (state.view === 'kanban' || state.view === 'overview') location.hash = 'developer';
    else render();
    return;
  }
  if (event.target.closest('#use-repo-btn') || event.target.closest('#self-use-repo-btn')) {
    await useRepoDir();
    return;
  }
  if (event.target.closest('#ideas-generate')) {
    await generateIdeas();
    return;
  }
  if (event.target.closest('#auto-start-toggle')) {
    await startAutonomy();
    return;
  }
  if (event.target.closest('#auto-stop-toggle')) {
    await stopAutonomy();
    return;
  }
  if (event.target.closest('#refresh-btn')) {
    await refreshData();
    render();
    return;
  }
  // Phase 3d: replay task picker
  const replayTask = event.target.closest('[data-replay-task]');
  if (replayTask) {
    state.selectedTaskId = replayTask.getAttribute('data-replay-task');
    state.replayCursor = null;
    await loadSelectedTask();
    render();
    return;
  }
  // Phase 3e: compare
  if (event.target.closest('#compare-submit')) {
    await submitCompare();
    return;
  }
  // Phase 3c: projects view
  if (event.target.closest('#project-add')) {
    await addProject();
    return;
  }
  const del = event.target.closest('[data-delete-project]');
  if (del) {
    if (!confirm('Delete this project? Tasks already run against it keep their history.')) return;
    await deleteProject(del.getAttribute('data-delete-project'));
    return;
  }
  // Phase 3f: schedules view
  if (event.target.closest('#sched-add')) {
    await addSchedule();
    return;
  }
  const delSched = event.target.closest('[data-delete-sched]');
  if (delSched) {
    if (!confirm('Delete this schedule?')) return;
    await deleteSchedule(delSched.getAttribute('data-delete-sched'));
    return;
  }
});

document.addEventListener('change', async event => {
  const toggle = event.target.closest('[data-sched-toggle]');
  if (toggle) {
    await toggleSchedule(
      toggle.getAttribute('data-sched-toggle'),
      toggle.checked,
    );
  }
});

document.addEventListener('submit', async event => {
  if (event.target && event.target.id === 'run-form') {
    event.preventDefault();
    await submitTask();
  }
});

document.addEventListener('keydown', event => {
  if ((event.ctrlKey || event.metaKey) && event.key === 'Enter') {
    const form = document.getElementById('run-form');
    if (form) {
      event.preventDefault();
      submitTask();
    }
  }
});

document.addEventListener('input', event => {
  const target = event.target;
  // Phase 3d: replay scrubber. Update the displayed cursor in place
  // without re-fetching; render() rebuilds the event list.
  if (target.id === 'replay-scrub') {
    state.replayCursor = parseInt(target.value, 10);
    render();
    return;
  }
  if (target.id === 'project-dir') {
    state.projectDir = target.value.trim();
    localStorage.setItem('orchestrator.projectDir', state.projectDir);
    refreshProjectDirUi();
    refreshIdeas(false);
  }
  if (target.id === 'task-search') {
    state.taskSearch = target.value.trim();
    render();
  }
});

document.addEventListener('change', event => {
  const target = event.target;
  if (target.id === 'engine-sel') {
    state.engine = target.value;
    localStorage.setItem('orchestrator.engine', state.engine);
  }
  if (target.id === 'autocommit-cb') {
    state.autoCommit = target.checked;
    localStorage.setItem('orchestrator.autoCommit', state.autoCommit ? '1' : '0');
  }
  if (target.id === 'force-cb') state.force = target.checked;
  if (target.id === 'task-status-filter') {
    state.taskStatus = target.value;
    render();
  }
  if (target.id === 'quality-threshold') {
    state.quality = target.value;
    localStorage.setItem('orchestrator.quality', state.quality);
  }
});

function refreshProjectDirUi() {
  const input = document.getElementById('project-dir');
  const warn = document.getElementById('pdir-warn');
  const auto = document.getElementById('autocommit-wrap');
  if (input && document.activeElement !== input) input.value = state.projectDir;
  const has = !!state.projectDir;
  if (warn) warn.classList.toggle('show', has);
  if (auto) auto.classList.toggle('hidden', !has);
}

async function useRepoDir() {
  try {
    state.config = state.config || await apiJSON('/api/config');
    state.projectDir = state.config.repo_dir || '';
    localStorage.setItem('orchestrator.projectDir', state.projectDir);
    refreshProjectDirUi();
    await refreshIdeas(true);
    return true;
  } catch {
    showToast('Could not load repo directory.');
    return false;
  }
}

async function submitTask() {
  const input = document.getElementById('task-input');
  const btn = document.getElementById('run-btn');
  const description = (input?.value || '').trim();
  if (!description) {
    state.runStatus = 'empty';
    state.runStatusKind = 'bad';
    render();
    return;
  }
  if (btn) btn.disabled = true;
  state.runStatus = 'starting...';
  state.runStatusKind = '';
  try {
    const result = await apiJSON('/api/run', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({
        description,
        project_dir: state.projectDir,
        force: state.force,
        auto_commit: state.autoCommit,
        engine: state.engine,
      }),
    });
    if (!result.ok) {
      state.runStatus = result.error || 'failed';
      state.runStatusKind = 'bad';
      if (result.blocking) state.forceVisible = true;
      render();
      return;
    }
    state.runStatus = result.pid ? 'running pid ' + result.pid : 'running';
    state.runStatusKind = 'ok';
    state.forceVisible = false;
    state.force = false;
    if (input) input.value = '';
    await refreshData();
    const newest = (state.summary?.recent_tasks || [])[0];
    if (newest) state.selectedTaskId = newest.id;
    render();
  } catch {
    state.runStatus = 'network error';
    state.runStatusKind = 'bad';
    render();
  } finally {
    if (btn) btn.disabled = false;
  }
}

async function generateIdeas() {
  const btn = document.getElementById('ideas-generate');
  if (btn) btn.disabled = true;
  try {
    const result = await apiJSON('/api/ideas/generate', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({project_dir: state.projectDir, engine: state.engine || 'codex'}),
    });
    if (!result.ok) showToast('Could not generate ideas: ' + (result.error || 'unknown error'));
    else showToast('Idea generation started.');
    await refreshData();
    render();
  } catch {
    showToast('Network error while generating ideas.');
  } finally {
    if (btn) btn.disabled = false;
  }
}

async function startAutonomy() {
  if (!state.projectDir) {
    const loaded = await useRepoDir();
    if (!loaded || !state.projectDir) {
      state.autoStatusMessage = 'Set a project directory before starting autonomy.';
      state.autoStatusKind = 'bad';
      showToast(state.autoStatusMessage);
      render();
      return;
    }
  }
  state.autoStatusMessage = 'Starting self-iteration...';
  state.autoStatusKind = '';
  render();
  const maxIterations = Number(document.getElementById('auto-iter')?.value || 5);
  const intervalSeconds = Number(document.getElementById('auto-interval')?.value || 30);
  try {
    const result = await apiJSON('/api/autonomy/start', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({
        project_dir: state.projectDir,
        max_iterations: maxIterations,
        interval_seconds: intervalSeconds,
        auto_commit: state.autoCommit,
        engine: state.engine,
        quality_threshold: state.quality,
      }),
    });
    if (!result.ok) {
      state.autoStatusMessage = result.error || 'Could not start autonomy.';
      state.autoStatusKind = 'bad';
      showToast('Could not start autonomy: ' + (result.error || 'unknown error'));
    } else {
      state.autoStatusMessage = 'Self-iteration loop started.';
      state.autoStatusKind = 'ok';
    }
    await refreshData();
    render();
    setTimeout(async () => {
      await refreshData();
      render();
    }, 1600);
  } catch {
    state.autoStatusMessage = 'Network error while starting autonomy.';
    state.autoStatusKind = 'bad';
    showToast(state.autoStatusMessage);
    render();
  }
}

async function stopAutonomy() {
  try {
    await apiJSON('/api/autonomy/stop', {method: 'POST'});
    state.autoStatusMessage = 'Stop requested.';
    state.autoStatusKind = '';
    await refreshData();
    render();
  } catch {
    state.autoStatusMessage = 'Network error while stopping autonomy.';
    state.autoStatusKind = 'bad';
    showToast(state.autoStatusMessage);
    render();
  }
}

async function tick() {
  await refreshData();
  render();
  clearTimeout(state.refreshTimer);
  state.refreshTimer = setTimeout(tick, 1600);
}

window.addEventListener('hashchange', () => {
  state.view = currentView();
  render();
});

state.view = currentView();
tick();
