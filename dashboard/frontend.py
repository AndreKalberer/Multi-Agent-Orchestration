"""Static frontend HTML for the orchestrator dashboard."""

INDEX_HTML = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>orchestrator dashboard</title>
<style>
  :root {
    --bg: #f5f7fb;
    --panel: #ffffff;
    --panel-2: #f8fafc;
    --panel-3: #eef4fb;
    --field: #ffffff;
    --fg: #101827;
    --fg-mid: #4b5870;
    --fg-dim: #7c8798;
    --border: #dce4ef;
    --border-soft: #edf1f7;
    --blue: #2563eb;
    --blue-soft: #dbeafe;
    --green: #16a34a;
    --green-soft: #dcfce7;
    --amber: #d97706;
    --amber-soft: #fef3c7;
    --red: #dc2626;
    --red-soft: #fee2e2;
    --purple: #7c3aed;
    --purple-soft: #ede9fe;
    --radius: 8px;
    --shadow: 0 14px 34px rgba(15, 23, 42, .08);
    --ui-font: -apple-system, BlinkMacSystemFont, "Segoe UI", system-ui, Arial, sans-serif;
    --mono: ui-monospace, "SFMono-Regular", Menlo, Consolas, monospace;
  }

  * { box-sizing: border-box; }
  html, body { margin: 0; height: 100%; }
  body {
    background: var(--bg);
    color: var(--fg);
    font: 13px/1.45 var(--ui-font);
    letter-spacing: 0;
    -webkit-font-smoothing: antialiased;
    overflow: hidden;
  }
  button, input, select, textarea {
    font: inherit;
    letter-spacing: 0;
  }
  button { cursor: pointer; }
  button:disabled { cursor: not-allowed; opacity: .55; }
  ::-webkit-scrollbar { width: 10px; height: 10px; }
  ::-webkit-scrollbar-track { background: transparent; }
  ::-webkit-scrollbar-thumb {
    background: #c7d2df;
    border: 3px solid transparent;
    border-radius: 7px;
    background-clip: content-box;
  }

  header {
    height: 54px;
    display: flex;
    align-items: center;
    gap: 14px;
    padding: 0 18px;
    border-bottom: 1px solid var(--border);
    background: rgba(255, 255, 255, .95);
    backdrop-filter: blur(14px);
    flex-shrink: 0;
  }
  .brand {
    display: inline-flex;
    align-items: center;
    gap: 9px;
    font-weight: 750;
    color: var(--fg);
  }
  .brand-dot {
    width: 9px;
    height: 9px;
    border-radius: 50%;
    background: var(--blue);
  }
  .view-title {
    border-left: 1px solid var(--border);
    padding-left: 14px;
    color: var(--fg-mid);
    font-size: 12px;
  }
  .header-spacer { flex: 1; }
  .header-kpis {
    display: flex;
    align-items: center;
    gap: 8px;
  }
  .header-pill {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    min-height: 28px;
    padding: 4px 9px;
    border: 1px solid var(--border);
    border-radius: 999px;
    background: #f8fafc;
    color: var(--fg-mid);
    white-space: nowrap;
  }
  .header-pill.ok { color: var(--green); background: #edf9f1; border-color: #bde8ca; }
  .header-pill.warn { color: var(--amber); background: #fff7e6; border-color: #f5d99c; }
  .conn-dot {
    width: 7px;
    height: 7px;
    border-radius: 50%;
    background: var(--green);
  }
  .conn-dot.stale { background: var(--red); }

  .app {
    height: calc(100vh - 54px);
    display: grid;
    grid-template-columns: 72px minmax(0, 1fr);
    min-height: 0;
  }
  .rail {
    background: #111827;
    color: #cbd5e1;
    padding: 10px 8px;
    border-right: 1px solid #1f2937;
    display: flex;
    flex-direction: column;
    gap: 8px;
    min-height: 0;
  }
  .rail button {
    width: 56px;
    min-height: 48px;
    border: 1px solid transparent;
    border-radius: var(--radius);
    background: transparent;
    color: #cbd5e1;
    display: grid;
    place-items: center;
    gap: 2px;
    padding: 6px 4px;
  }
  .rail button:hover,
  .rail button.active {
    color: #fff;
    background: #1f2937;
    border-color: #334155;
  }
  .rail .nav-num {
    width: 22px;
    height: 22px;
    display: grid;
    place-items: center;
    border-radius: 6px;
    background: rgba(255, 255, 255, .08);
    font-weight: 750;
  }
  .rail button.active .nav-num {
    background: var(--blue);
  }
  .rail .nav-label {
    max-width: 48px;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    font-size: 10px;
  }

  #view-root {
    min-width: 0;
    min-height: 0;
    overflow: auto;
    padding: 12px;
  }
  .view {
    min-height: 100%;
    display: flex;
    flex-direction: column;
    gap: 12px;
  }
  .grid { display: grid; gap: 12px; }
  .cols-2 { grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); }
  .cols-3 { grid-template-columns: repeat(3, minmax(0, 1fr)); }
  .cols-4 { grid-template-columns: repeat(4, minmax(0, 1fr)); }
  .ops-grid { grid-template-columns: minmax(300px, 370px) minmax(0, 1fr) minmax(280px, 360px); align-items: stretch; }
  .wide-grid { grid-template-columns: minmax(0, 1fr) minmax(300px, 360px); align-items: stretch; }
  .dev-grid { grid-template-columns: minmax(0, 1.2fr) minmax(280px, .8fr); }
  .self-grid { grid-template-columns: minmax(0, 1fr) minmax(300px, 380px); }

  .panel {
    background: var(--panel);
    border: 1px solid var(--border);
    border-radius: var(--radius);
    box-shadow: 0 1px 2px rgba(15, 23, 42, .04);
    min-width: 0;
  }
  .panel.soft { background: var(--panel-2); }
  .panel.pad { padding: 14px; }
  .panel-head {
    min-height: 44px;
    display: flex;
    align-items: center;
    gap: 10px;
    padding: 0 14px;
    border-bottom: 1px solid var(--border-soft);
  }
  .panel-head h2 {
    margin: 0;
    font-size: 14px;
    line-height: 1.2;
  }
  .panel-head .count {
    border-radius: 999px;
    background: #eef2f7;
    color: var(--fg-mid);
    padding: 2px 7px;
    font: 700 11px/1.4 var(--mono);
  }
  .panel-body { padding: 14px; }
  .scroll-panel {
    min-height: 0;
    overflow: auto;
  }
  .muted { color: var(--fg-dim); }
  .tiny { font-size: 11px; color: var(--fg-dim); }
  .ok-text { color: var(--green); }
  .bad-text { color: var(--red); }
  .warn-text { color: var(--amber); }
  .mono { font-family: var(--mono); }
  .spacer { flex: 1; }

  .btn {
    min-height: 32px;
    padding: 6px 11px;
    border: 1px solid var(--border);
    border-radius: 6px;
    background: #fff;
    color: var(--fg);
    font-weight: 650;
    box-shadow: 0 1px 1px rgba(15, 23, 42, .04);
  }
  .btn:hover { background: #f8fbff; border-color: #b8c7da; }
  .btn.primary { background: var(--blue); border-color: var(--blue); color: #fff; }
  .btn.primary:hover { background: #1d56d8; }
  .btn.danger { color: var(--red); border-color: #f0b7b7; background: #fff7f7; }
  .btn.ghost { background: transparent; box-shadow: none; }
  .btn.small { min-height: 28px; padding: 4px 8px; font-size: 12px; }

  .field,
  .select,
  .textarea {
    width: 100%;
    min-width: 0;
    border: 1px solid var(--border);
    border-radius: 6px;
    background: var(--field);
    color: var(--fg);
    padding: 8px 9px;
    outline: none;
  }
  .textarea {
    min-height: 86px;
    resize: vertical;
    line-height: 1.45;
  }
  .field:focus,
  .select:focus,
  .textarea:focus {
    border-color: #8fb5ff;
    box-shadow: 0 0 0 3px rgba(37, 99, 235, .13);
  }
  .form-row { display: flex; align-items: center; gap: 8px; margin-top: 9px; }
  .form-row.wrap { flex-wrap: wrap; }
  .check {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    min-height: 28px;
    color: var(--fg-mid);
    font-size: 12px;
  }
  .warning {
    margin-top: 7px;
    color: var(--amber);
    font-size: 11px;
    display: none;
  }
  .warning.show { display: block; }
  .hidden { display: none !important; }

  .metric {
    padding: 14px;
    min-height: 104px;
    display: flex;
    flex-direction: column;
    justify-content: space-between;
  }
  .metric .label { color: var(--fg-mid); font-size: 12px; }
  .metric .value {
    font-size: 25px;
    line-height: 1;
    font-weight: 800;
    font-variant-numeric: tabular-nums;
  }
  .metric .delta { font-size: 11px; color: var(--fg-dim); }
  .metric.ok .value, .metric.ok .delta { color: var(--green); }
  .metric.warn .value, .metric.warn .delta { color: var(--amber); }
  .metric.bad .value, .metric.bad .delta { color: var(--red); }
  .metric.blue .value, .metric.blue .delta { color: var(--blue); }

  .badge {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    max-width: 100%;
    min-height: 22px;
    border: 1px solid var(--border);
    border-radius: 999px;
    background: #f3f6fa;
    color: var(--fg-mid);
    padding: 2px 7px;
    font-size: 11px;
    font-weight: 700;
    white-space: nowrap;
  }
  .badge.done, .badge.completed, .badge.online, .badge.healthy {
    color: var(--green); background: var(--green-soft); border-color: #bde8ca;
  }
  .badge.running, .badge.dispatching, .badge.spawning, .badge.in-progress {
    color: var(--blue); background: var(--blue-soft); border-color: #bcd4ff;
  }
  .badge.failed, .badge.killed, .badge.blocked {
    color: var(--red); background: var(--red-soft); border-color: #f3cccc;
  }
  .badge.medium, .badge.pending, .badge.reviewing {
    color: var(--amber); background: var(--amber-soft); border-color: #f5d99c;
  }
  .badge.team, .badge.single_agent, .badge.fast_path, .badge.expert {
    color: var(--purple); background: var(--purple-soft); border-color: #d8b4fe;
  }

  .progress {
    height: 6px;
    border-radius: 999px;
    background: #e8eef7;
    overflow: hidden;
  }
  .progress span {
    display: block;
    height: 100%;
    width: var(--p, 0%);
    background: linear-gradient(90deg, var(--blue), #22c55e);
  }

  .task-card,
  .agent-card,
  .event-row,
  .idea-row,
  .table-row {
    background: #fff;
    border: 1px solid var(--border-soft);
    border-radius: 6px;
  }
  .task-card {
    padding: 11px;
    display: grid;
    gap: 9px;
    cursor: pointer;
  }
  .task-card:hover { border-color: #c6d4e4; background: #fbfdff; }
  .task-card.active { border-color: #9cc0ff; background: #eef5ff; }
  .task-title {
    min-width: 0;
    color: var(--fg);
    font-weight: 700;
    line-height: 1.35;
    overflow-wrap: anywhere;
  }
  .task-meta { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; }
  .task-sub { color: var(--fg-dim); font-size: 11px; overflow-wrap: anywhere; }

  .agent-card {
    padding: 12px;
    display: grid;
    gap: 10px;
  }
  .agent-top,
  .event-top,
  .row-between {
    display: flex;
    gap: 8px;
    align-items: center;
    min-width: 0;
  }
  .agent-name {
    font-weight: 750;
    color: var(--fg);
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .status-dot {
    width: 8px;
    height: 8px;
    border-radius: 50%;
    background: var(--fg-dim);
    flex: 0 0 auto;
  }
  .status-dot.running, .status-dot.spawning, .status-dot.dispatching { background: var(--blue); }
  .status-dot.done { background: var(--green); }
  .status-dot.failed, .status-dot.killed { background: var(--red); }
  .status-dot.waiting, .status-dot.pending { background: var(--amber); }

  .event-list { display: grid; gap: 7px; }
  .event-row {
    display: grid;
    grid-template-columns: 76px minmax(90px, 150px) minmax(0, 1fr);
    gap: 10px;
    padding: 9px;
    align-items: start;
  }
  .event-time {
    color: var(--fg-dim);
    font: 11px/1.4 var(--mono);
  }
  .event-kind {
    color: var(--fg);
    font-weight: 700;
    overflow-wrap: anywhere;
  }
  .event-text {
    color: var(--fg-mid);
    overflow-wrap: anywhere;
  }
  .log-box {
    background: #09111f;
    color: #c9d7e5;
    border-radius: 6px;
    padding: 12px;
    min-height: 180px;
    font: 12px/1.55 var(--mono);
    overflow: auto;
  }
  .log-line { white-space: pre-wrap; overflow-wrap: anywhere; }
  .log-line .time { color: #7aa2c7; }
  .log-line .kind { color: #a7f3d0; }

  .table {
    display: grid;
    gap: 7px;
  }
  .table-head,
  .table-row {
    display: grid;
    grid-template-columns: 1.2fr .9fr 1.4fr .75fr .75fr;
    gap: 10px;
    align-items: center;
    padding: 9px 10px;
  }
  .table-head {
    color: var(--fg-dim);
    font-size: 11px;
    font-weight: 750;
  }

  .chart-panel {
    min-height: 250px;
  }
  .bar-chart {
    height: 184px;
    display: grid;
    grid-template-columns: repeat(7, minmax(28px, 1fr));
    align-items: end;
    gap: 12px;
    padding: 8px 4px 0;
  }
  .bar-col {
    height: 100%;
    display: flex;
    flex-direction: column;
    justify-content: end;
    align-items: center;
    gap: 7px;
  }
  .bar-stack {
    width: 100%;
    max-width: 34px;
    height: calc(var(--h, 0) * 1%);
    min-height: 4px;
    border-radius: 6px 6px 2px 2px;
    background: linear-gradient(180deg, #22c55e, #2563eb);
  }
  .bar-col.fail .bar-stack { background: linear-gradient(180deg, #f59e0b, #ef4444); }
  .bar-label { color: var(--fg-dim); font-size: 11px; }
  .donut-wrap {
    display: grid;
    grid-template-columns: 150px minmax(0, 1fr);
    gap: 18px;
    align-items: center;
  }
  .donut {
    width: 138px;
    height: 138px;
    border-radius: 50%;
    background: conic-gradient(var(--green) 0 var(--done), var(--blue) var(--done) var(--active), var(--red) var(--active) var(--blocked), #e5e7eb var(--blocked) 100%);
    display: grid;
    place-items: center;
  }
  .donut::before {
    content: attr(data-total);
    width: 82px;
    height: 82px;
    border-radius: 50%;
    background: #fff;
    display: grid;
    place-items: center;
    color: var(--fg);
    font-weight: 850;
    font-size: 22px;
  }
  .legend { display: grid; gap: 8px; }
  .legend-row { display: grid; grid-template-columns: 10px minmax(0, 1fr) auto; gap: 8px; align-items: center; }
  .legend-color { width: 10px; height: 10px; border-radius: 3px; background: var(--fg-dim); }

  .workflow-shell {
    display: grid;
    grid-template-columns: minmax(0, 1fr) 270px;
    gap: 12px;
  }
  .workflow-canvas {
    position: relative;
    min-height: 520px;
    padding: 22px;
    background:
      linear-gradient(#edf2f7 1px, transparent 1px),
      linear-gradient(90deg, #edf2f7 1px, transparent 1px);
    background-size: 28px 28px;
    border-radius: var(--radius);
    border: 1px solid var(--border-soft);
    overflow: auto;
  }
  .workflow-level {
    display: flex;
    justify-content: center;
    gap: 18px;
    margin-bottom: 52px;
    position: relative;
  }
  .workflow-level:not(:last-child)::after {
    content: "";
    position: absolute;
    left: 50%;
    bottom: -42px;
    width: 1px;
    height: 32px;
    background: #9ab7e5;
  }
  .flow-node {
    width: 178px;
    min-height: 86px;
    padding: 11px;
    background: #fff;
    border: 1px solid var(--border);
    border-radius: var(--radius);
    box-shadow: 0 9px 20px rgba(15, 23, 42, .08);
    display: grid;
    gap: 8px;
  }
  .flow-node .role { font-weight: 800; }
  .flow-node .work { color: var(--fg-dim); font-size: 11px; overflow-wrap: anywhere; }
  .execution-side {
    display: grid;
    gap: 12px;
  }

  .self-hero {
    border: 1px solid #bde8ca;
    background: linear-gradient(135deg, #f0fdf4, #ffffff);
    padding: 18px;
    display: grid;
    gap: 16px;
  }
  .toggle-switch {
    width: 48px;
    height: 28px;
    border-radius: 999px;
    border: 0;
    background: #cbd5e1;
    position: relative;
  }
  .toggle-switch::after {
    content: "";
    position: absolute;
    top: 4px;
    left: 4px;
    width: 20px;
    height: 20px;
    border-radius: 50%;
    background: #fff;
    transition: transform .15s;
  }
  .toggle-switch.on { background: #22c55e; }
  .toggle-switch.on::after { transform: translateX(20px); }

  .kanban {
    display: grid;
    grid-template-columns: repeat(6, minmax(180px, 1fr));
    gap: 10px;
    min-height: calc(100vh - 104px);
  }
  .kanban-col {
    background: #f8fafc;
    border: 1px solid var(--border);
    border-radius: var(--radius);
    min-width: 0;
    display: flex;
    flex-direction: column;
  }
  .kanban-head {
    display: flex;
    align-items: center;
    gap: 8px;
    padding: 11px;
    border-bottom: 1px solid var(--border-soft);
    font-weight: 800;
  }
  .kanban-list {
    display: grid;
    align-content: start;
    gap: 9px;
    padding: 10px;
    overflow: auto;
  }
  .kanban-card {
    min-height: 116px;
    padding: 10px;
    background: #fff;
    border: 1px solid var(--border-soft);
    border-radius: 6px;
    display: grid;
    gap: 8px;
    cursor: pointer;
  }
  .kanban-card:hover { border-color: #b8c7da; }

  .developer-steps {
    counter-reset: step;
    display: grid;
    gap: 8px;
  }
  .step-row {
    counter-increment: step;
    display: grid;
    grid-template-columns: 24px minmax(0, 1fr) auto;
    gap: 9px;
    align-items: center;
    padding: 9px;
    border: 1px solid var(--border-soft);
    border-radius: 6px;
    background: #fff;
  }
  .step-row::before {
    content: counter(step);
    width: 22px;
    height: 22px;
    border-radius: 50%;
    background: #eef5ff;
    color: var(--blue);
    display: grid;
    place-items: center;
    font-weight: 850;
    font-size: 11px;
  }

  .home-view {
    background: #fff;
    border: 1px solid var(--border);
    border-radius: var(--radius);
    min-height: calc(100vh - 78px);
    overflow: hidden;
  }
  .home-hero {
    min-height: 430px;
    display: grid;
    place-items: center;
    text-align: center;
    padding: 56px 20px 36px;
    background:
      radial-gradient(circle at 18% 20%, rgba(37, 99, 235, .13), transparent 26%),
      radial-gradient(circle at 84% 12%, rgba(22, 163, 74, .12), transparent 25%),
      linear-gradient(180deg, #ffffff, #f8fbff);
  }
  .home-hero h1 {
    margin: 0;
    max-width: 640px;
    font-size: clamp(34px, 5vw, 58px);
    line-height: 1.05;
  }
  .home-hero p {
    max-width: 540px;
    margin: 16px auto 0;
    color: var(--fg-mid);
    font-size: 15px;
  }
  .home-actions {
    margin-top: 24px;
    display: flex;
    gap: 10px;
    justify-content: center;
    flex-wrap: wrap;
  }
  .feature-grid {
    display: grid;
    grid-template-columns: repeat(3, minmax(0, 1fr));
    gap: 12px;
    padding: 0 28px 28px;
  }
  .feature-card {
    border: 1px solid var(--border);
    border-radius: var(--radius);
    padding: 18px;
    display: grid;
    gap: 10px;
    background: #fff;
  }
  .feature-card .mark {
    width: 36px;
    height: 36px;
    display: grid;
    place-items: center;
    border-radius: 8px;
    background: var(--blue-soft);
    color: var(--blue);
    font-weight: 850;
  }

  .control-room {
    --panel: #0f172a;
    --panel-2: #111c30;
    --panel-3: #17243a;
    --field: #111c30;
    --fg: #e5edf7;
    --fg-mid: #b8c4d3;
    --fg-dim: #74839a;
    --border: #26364f;
    --border-soft: #203149;
    --blue-soft: rgba(37, 99, 235, .2);
    --green-soft: rgba(22, 163, 74, .16);
    --amber-soft: rgba(217, 119, 6, .17);
    --red-soft: rgba(220, 38, 38, .17);
    background: #07111f;
    color: var(--fg);
    border-radius: var(--radius);
    padding: 12px;
    min-height: 100%;
  }
  .control-room .panel,
  .control-room .task-card,
  .control-room .agent-card,
  .control-room .event-row,
  .control-room .table-row,
  .control-room .flow-node {
    background: var(--panel);
    border-color: var(--border);
    color: var(--fg);
  }
  .control-room .workflow-canvas {
    background:
      linear-gradient(#17243a 1px, transparent 1px),
      linear-gradient(90deg, #17243a 1px, transparent 1px);
    background-size: 28px 28px;
    border-color: var(--border);
  }
  .control-room .donut::before { background: #07111f; color: var(--fg); }
  .control-room .btn { background: #13233a; color: var(--fg); border-color: var(--border); }

  .empty {
    min-height: 160px;
    display: grid;
    place-items: center;
    padding: 24px;
    border: 1px dashed #c9d5e5;
    border-radius: var(--radius);
    color: var(--fg-dim);
    text-align: center;
  }
  .toast {
    position: fixed;
    right: 16px;
    bottom: 16px;
    max-width: min(420px, calc(100vw - 32px));
    padding: 10px 12px;
    border: 1px solid var(--border);
    border-radius: var(--radius);
    background: #111827;
    color: #fff;
    box-shadow: var(--shadow);
    opacity: 0;
    transform: translateY(10px);
    pointer-events: none;
    transition: opacity .15s, transform .15s;
    z-index: 20;
  }
  .toast.show { opacity: 1; transform: translateY(0); }

  @media (max-width: 1280px) {
    .ops-grid,
    .wide-grid,
    .self-grid,
    .dev-grid,
    .workflow-shell {
      grid-template-columns: 1fr;
    }
    .kanban { grid-template-columns: repeat(3, minmax(200px, 1fr)); }
  }
  @media (max-width: 860px) {
    body { overflow: auto; }
    .app {
      height: auto;
      min-height: calc(100vh - 54px);
      grid-template-columns: 1fr;
    }
    .rail {
      position: sticky;
      top: 0;
      z-index: 10;
      flex-direction: row;
      overflow-x: auto;
      border-right: 0;
      border-bottom: 1px solid #1f2937;
    }
    .rail button { min-width: 56px; }
    header { flex-wrap: wrap; height: auto; min-height: 54px; padding: 10px 12px; }
    .header-kpis { width: 100%; overflow-x: auto; padding-bottom: 2px; }
    #view-root { overflow: visible; padding: 8px; }
    .cols-2, .cols-3, .cols-4, .feature-grid { grid-template-columns: 1fr; }
    .kanban { grid-template-columns: 1fr; min-height: 0; }
    .event-row { grid-template-columns: 72px minmax(0, 1fr); }
    .event-text { grid-column: 1 / -1; }
    .table-head { display: none; }
    .table-row { grid-template-columns: 1fr; gap: 6px; }
    .donut-wrap { grid-template-columns: 1fr; justify-items: center; }
  }
</style>
</head>
<body>
<header>
  <span class="brand"><span class="brand-dot"></span>Agent Manager</span>
  <span class="view-title" id="view-title">Overview</span>
  <span class="header-spacer"></span>
  <div class="header-kpis" id="header-kpis"></div>
</header>
<div class="app">
  <nav class="rail" id="rail" aria-label="Dashboard views"></nav>
  <main id="view-root">
    <div class="empty">Loading dashboard...</div>
  </main>
</div>
<div class="toast" id="toast"></div>

<script>
const VIEWS = [
  {id: 'overview', title: 'Minimal dashboard', short: 'Home'},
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
    const [summary, autonomy] = await Promise.all([
      apiJSON('/api/dashboard/summary'),
      apiJSON('/api/autonomy/status').catch(() => null),
    ]);
    state.summary = summary;
    state.autonomy = autonomy || {};
    if (!state.selectedTaskId) {
      const first = (summary.active_tasks || [])[0] || (summary.recent_tasks || [])[0];
      if (first) state.selectedTaskId = first.id;
    }
    if (state.selectedTaskId) await loadSelectedTask();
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
</script>
</body>
</html>
"""
