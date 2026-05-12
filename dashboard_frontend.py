"""Static frontend HTML for dashboard.py."""

INDEX_HTML = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>orchestrator â€” viewer</title>
<style>
  :root {
    --bg: #f4f7fb;
    --bg-2: #ffffff;
    --bg-3: #f8fafc;
    --bg-hi: #eef4fb;
    --field: #ffffff;
    --fg: #111827;
    --fg-mid: #4b5563;
    --fg-dim: #8a95a5;
    --accent: #2563eb;
    --accent-soft: #dbeafe;
    --ok: #16a34a;
    --warn: #d97706;
    --err: #dc2626;
    --bord: #dbe3ee;
    --bord-soft: #edf2f7;
    --radius: 8px;
    --space: 14px;
    --ui-font: -apple-system, "Segoe UI", system-ui, "Helvetica Neue", Arial, sans-serif;
    --mono: ui-monospace, "JetBrains Mono", Menlo, Consolas, monospace;
  }
  * { box-sizing: border-box; }
  html, body {
    margin: 0; padding: 0;
    background: var(--bg); color: var(--fg);
    font: 13px/1.55 var(--ui-font);
    height: 100%;
    -webkit-font-smoothing: antialiased;
  }
  body { display: flex; flex-direction: column; height: 100vh; }

  /* scrollbars */
  ::-webkit-scrollbar { width: 10px; height: 10px; }
  ::-webkit-scrollbar-track { background: transparent; }
  ::-webkit-scrollbar-thumb { background: #c9d3df; border-radius: 6px; border: 3px solid transparent; background-clip: content-box; }
  ::-webkit-scrollbar-thumb:hover { background: #aebccc; background-clip: content-box; }

  /* top bar */
  header {
    padding: 0 20px; height: 48px; border-bottom: 1px solid var(--bord);
    display: flex; gap: 14px; align-items: center; background: #141513;
    flex-shrink: 0;
  }
  header .brand {
    font-size: 13px; font-weight: 650; letter-spacing: 0;
    color: var(--fg);
  }
  header .brand .dot {
    display: inline-block; width: 6px; height: 6px; border-radius: 50%;
    background: var(--accent); margin-right: 8px; vertical-align: middle;
  }
  header .conn {
    margin-left: auto; font-size: 12px; color: var(--fg-dim);
    display: flex; align-items: center; gap: 6px;
  }
  header .conn::before {
    content: ""; width: 6px; height: 6px; border-radius: 50%;
    background: var(--ok);
    box-shadow: 0 0 0 3px color-mix(in srgb, var(--ok) 25%, transparent);
  }
  header .conn.stale::before {
    background: var(--err);
    box-shadow: 0 0 0 3px color-mix(in srgb, var(--err) 25%, transparent);
  }

  .layout { display: flex; flex: 1; min-height: 0; }

  /* sidebar */
  aside {
    width: 340px; border-right: 1px solid var(--bord);
    background: var(--bg-2);
    flex-shrink: 0;
    display: flex; flex-direction: column; min-height: 0;
  }
  .launcher {
    padding: 18px var(--space) 16px; border-bottom: 1px solid var(--bord);
    flex-shrink: 0;
  }
  .launcher .label {
    font-size: 12px; letter-spacing: 0;
    color: var(--fg-mid); margin-bottom: 8px; font-weight: 650;
  }
  .launcher textarea {
    width: 100%;
    background: var(--field); color: var(--fg);
    border: 1px solid var(--bord); border-radius: var(--radius);
    padding: 10px 11px; font: 13px/1.5 var(--ui-font);
    resize: vertical; min-height: 78px; max-height: 220px;
    transition: border-color .15s, background .15s;
  }
  .launcher textarea:focus { outline: none; border-color: var(--accent); background: #111214; }
  .launcher .row {
    display: flex; gap: 10px; align-items: center; margin-top: 10px;
  }
  .launcher .pdir {
    margin-top: 10px;
    display: flex; gap: 8px; align-items: center;
  }
  .launcher .pdir input {
    flex: 1; min-width: 0;
    background: var(--field); color: var(--fg);
    border: 1px solid var(--bord); border-radius: var(--radius);
    padding: 7px 9px; font: 12px var(--mono);
    transition: border-color .15s;
  }
  .launcher .pdir input:focus { outline: none; border-color: var(--accent); }
  .launcher .pdir input::placeholder { color: var(--fg-dim); }
  .launcher .pdir .link {
    font-size: 11px; color: var(--accent); cursor: pointer;
    background: none; border: none; padding: 0;
    text-decoration: underline; text-underline-offset: 2px;
  }
  .launcher .pdir .link:hover { filter: brightness(1.15); }
  .launcher .warn {
    font-size: 11px; color: var(--warn); margin-top: 6px;
    display: none;
  }
  .launcher .warn.show { display: block; }
  .launcher button {
    background: var(--accent); color: var(--bg);
    border: none; padding: 7px 16px; border-radius: var(--radius);
    font: 13px/1 var(--ui-font); font-weight: 600;
    cursor: pointer; transition: filter .15s, transform .05s;
  }
  .launcher button:hover { filter: brightness(1.08); }
  .launcher button:active { transform: translateY(1px); }
  .launcher button:disabled { opacity: .4; cursor: not-allowed; }
  .launcher .hint { color: var(--fg-dim); font-size: 11px; }
  .launcher .status { color: var(--fg-dim); font-size: 11px; margin-left: auto; }
  .launcher .status.ok { color: var(--ok); }
  .launcher .status.err { color: var(--err); }

  /* autonomy panel */
  .autonomy {
    padding: 15px var(--space); border-bottom: 1px solid var(--bord);
    background: #151614;
  }
  .autonomy .label {
    font-size: 12px; letter-spacing: 0;
    color: var(--fg-mid); margin-bottom: 10px; font-weight: 650;
    display: flex; align-items: center; gap: 6px;
  }
  .autonomy .label .dot {
    width: 6px; height: 6px; border-radius: 50%;
    background: var(--fg-dim);
  }
  .autonomy.on .label .dot {
    background: var(--ok);
    box-shadow: 0 0 0 3px color-mix(in srgb, var(--ok) 25%, transparent);
    animation: pulse 1.6s ease-in-out infinite;
  }
  @keyframes pulse {
    0%, 100% { opacity: 1; }
    50% { opacity: .5; }
  }
  .autonomy .controls {
    display: flex; gap: 8px; align-items: center; flex-wrap: wrap;
  }
  .autonomy .controls input[type="number"] {
    width: 56px;
    background: var(--field); color: var(--fg);
    border: 1px solid var(--bord); border-radius: var(--radius);
    padding: 6px 7px; font: 12px var(--mono);
  }
  .autonomy .controls input:focus { outline: none; border-color: var(--accent); }
  .autonomy .controls .lbl { color: var(--fg-dim); font-size: 11px; }
  .autonomy .controls button {
    background: var(--bg-3); color: var(--fg); border: 1px solid var(--bord);
    padding: 6px 11px; border-radius: var(--radius);
    font: 12px var(--ui-font); cursor: pointer;
  }
  .autonomy .controls button:hover { background: var(--bg-hi); }
  .autonomy .controls button.go { background: var(--ok); color: var(--bg); border-color: var(--ok); font-weight: 600; }
  .autonomy .controls button.go:hover { filter: brightness(1.08); }
  .autonomy .controls button.go:disabled { opacity: .35; cursor: not-allowed; }
  .autonomy .controls button.stop { color: var(--err); border-color: var(--err); }
  .autonomy .controls button.stop:hover { background: var(--err); color: var(--bg); }
  .autonomy .controls button.stop:disabled { opacity: .35; cursor: not-allowed; }
  .autonomy .stat-line {
    margin-top: 9px;
    color: var(--fg-mid); font-size: 11px; font-family: var(--mono);
  }
  .autonomy .stat-line .err { color: var(--err); }

  .task-log {
    padding: 15px var(--space);
    border-bottom: 1px solid var(--bord);
    background: var(--bg-2);
  }
  .task-log .top {
    display: flex; align-items: center; gap: 8px; margin-bottom: 8px;
  }
  .task-log .title {
    font-size: 12px; letter-spacing: 0;
    color: var(--fg-mid); font-weight: 650;
  }
  .task-log .counts {
    margin-left: auto; color: var(--fg-dim); font: 11px var(--mono);
  }
  .task-log .idea-generate {
    background: var(--bg-3);
    color: var(--fg-mid);
    border: 1px solid var(--bord);
    border-radius: var(--radius);
    padding: 5px 8px;
    font: 11px var(--ui-font);
    cursor: pointer;
    white-space: nowrap;
  }
  .task-log .idea-generate:hover {
    background: var(--bg-hi);
    color: var(--fg);
  }
  .task-log .idea-generate:disabled {
    opacity: .5;
    cursor: not-allowed;
  }
  .task-log .group {
    margin-top: 12px;
  }
  .task-log .group-head {
    display: flex; align-items: center; gap: 6px; margin-bottom: 7px;
    color: var(--fg-dim); font-size: 11px; font-weight: 650;
  }
  .task-log .items {
    display: grid; gap: 6px; max-height: 152px; overflow-y: auto;
  }
  .task-log .item {
    display: grid; gap: 3px;
    padding: 7px 9px; border-left: 2px solid var(--bord);
    background: var(--bg-3); border-radius: var(--radius);
  }
  .task-log .item.ahead { border-left-color: var(--accent); }
  .task-log .item.done { border-left-color: var(--ok); }
  .task-log .item.timeout, .task-log .item.failed { border-left-color: var(--warn); }
  .task-log .item-text {
    color: var(--fg); font-size: 12px; line-height: 1.35;
    overflow: hidden; text-overflow: ellipsis; display: -webkit-box;
    -webkit-line-clamp: 2; -webkit-box-orient: vertical;
  }
  .task-log .item-meta {
    display: flex; align-items: center; gap: 6px;
    color: var(--fg-dim); font: 10px var(--mono);
  }
  .task-log .empty-line {
    color: var(--fg-dim); font-size: 11px; padding: 4px 0;
  }

  .recent-highlights {
    padding: 15px var(--space);
    border-bottom: 1px solid var(--bord);
    background: var(--bg-2);
  }
  .recent-highlights .top {
    display: flex; align-items: center; gap: 8px; margin-bottom: 8px;
  }
  .recent-highlights .title {
    font-size: 12px; letter-spacing: 0;
    color: var(--fg-mid); font-weight: 650;
  }
  .recent-highlights .counts {
    margin-left: auto; color: var(--fg-dim); font: 11px var(--mono);
  }
  .highlight-list {
    display: grid; gap: 6px;
  }
  .difficulty-summary {
    display: flex; gap: 6px; flex-wrap: wrap;
    margin: 0 0 8px;
  }
  .tier-summary {
    display: inline-flex; align-items: center; gap: 5px;
    padding: 2px 7px; border-radius: 999px;
    background: var(--bg-3); border: 1px solid var(--bord-soft);
    color: var(--fg-mid); font: 10px var(--mono);
    white-space: nowrap;
  }
  .tier-summary .tier-name {
    font-family: var(--ui-font); font-weight: 650;
  }
  .highlight {
    display: grid; gap: 5px;
    padding: 8px 9px;
    border: 1px solid var(--bord-soft);
    border-left: 3px solid var(--bord);
    border-radius: var(--radius);
    background: var(--bg-3);
    cursor: pointer;
    transition: background .12s, border-color .12s;
  }
  .highlight:hover {
    background: var(--bg-hi);
    border-color: var(--bord);
  }
  .highlight.done { border-left-color: var(--ok); }
  .highlight.failed, .highlight.killed { border-left-color: var(--err); }
  .highlight .meta {
    display: flex; align-items: center; gap: 6px; flex-wrap: wrap;
    color: var(--fg-dim); font: 10px var(--mono);
  }
  .highlight .snippet {
    color: var(--fg); font-size: 12px; line-height: 1.35;
    overflow: hidden; text-overflow: ellipsis; display: -webkit-box;
    -webkit-line-clamp: 2; -webkit-box-orient: vertical;
  }
  .highlight-empty {
    color: var(--fg-dim); font-size: 11px; padding: 4px 0;
  }

  .agent-activity {
    padding: 15px var(--space);
    border-bottom: 1px solid var(--bord);
    background: #151614;
  }
  .agent-activity .top {
    display: flex; align-items: center; gap: 8px; margin-bottom: 9px;
  }
  .agent-activity .title {
    font-size: 12px; letter-spacing: 0;
    color: var(--fg-mid); font-weight: 650;
  }
  .agent-activity .counts {
    margin-left: auto; color: var(--fg-dim); font: 11px var(--mono);
  }
  .activity-groups {
    display: grid; gap: 8px; max-height: 230px; overflow-y: auto;
  }
  .activity-task {
    border: 1px solid var(--bord-soft);
    border-radius: var(--radius);
    background: var(--bg-3);
    overflow: hidden;
  }
  .activity-task-head {
    display: grid; grid-template-columns: 1fr auto; gap: 8px;
    align-items: center; padding: 8px 9px;
    border-bottom: 1px solid var(--bord-soft);
    cursor: pointer;
  }
  .activity-task-head:hover { background: var(--bg-hi); }
  .activity-task-title {
    color: var(--fg); font-size: 12px; line-height: 1.35;
    overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
  }
  .activity-agent {
    display: grid; grid-template-columns: 10px 1fr auto; gap: 8px;
    align-items: center; padding: 7px 9px;
    border-top: 1px solid color-mix(in srgb, var(--bord-soft) 80%, transparent);
  }
  .activity-task-head + .activity-agent { border-top: 0; }
  .state-dot {
    width: 8px; height: 8px; border-radius: 50%;
    background: var(--fg-dim);
  }
  .state-dot.running, .state-dot.spawning, .state-dot.dispatching {
    background: var(--warn);
    box-shadow: 0 0 0 3px color-mix(in srgb, var(--warn) 18%, transparent);
    animation: pulse 1.6s ease-in-out infinite;
  }
  .state-dot.done { background: var(--ok); }
  .state-dot.failed, .state-dot.killed { background: var(--err); }
  .activity-main {
    min-width: 0;
    display: flex; gap: 7px; align-items: center; flex-wrap: wrap;
  }
  .activity-role {
    color: var(--fg); font-weight: 550; max-width: 118px;
    overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
  }
  .activity-meta {
    color: var(--fg-dim); font: 10px var(--mono);
  }
  .activity-status {
    color: var(--fg-dim); font: 10px var(--mono);
    white-space: nowrap;
  }
  .activity-empty {
    color: var(--fg-dim); font-size: 11px; padding: 4px 0;
  }

  .task-list-header {
    padding: 15px var(--space) 8px;
    font-size: 12px; letter-spacing: 0;
    color: var(--fg-mid); font-weight: 650;
  }
  .task-filter {
    padding: 0 var(--space) 12px;
    display: grid; gap: 8px;
    border-bottom: 1px solid var(--bord);
  }
  .task-filter input, .task-filter select {
    width: 100%;
    background: var(--field); color: var(--fg);
    border: 1px solid var(--bord); border-radius: var(--radius);
    padding: 7px 9px; font: 12px var(--ui-font);
  }
  .task-filter input:focus, .task-filter select:focus {
    outline: none; border-color: var(--accent);
  }
  .task-filter .row {
    display: grid; grid-template-columns: 1fr auto; gap: 7px;
    align-items: center;
  }
  .task-filter .count {
    color: var(--fg-dim); font-size: 11px; font-family: var(--mono);
    white-space: nowrap;
  }
  .task-list-scroll { overflow-y: auto; flex: 1; padding: 8px 0 14px; }
  .task {
    margin: 0 8px 6px; padding: 10px 11px;
    border-radius: var(--radius); cursor: pointer;
    border: 1px solid transparent;
    position: relative;
    transition: background .12s, border-color .12s;
  }
  .task::before {
    content: "";
    position: absolute;
    left: -1px; top: 8px; bottom: 8px;
    width: 3px; border-radius: 3px;
    background: transparent;
  }
  .task:hover { background: #1a1b1d; border-color: var(--bord-soft); }
  .task.active {
    background: #1c211f; border-color: color-mix(in srgb, var(--accent) 42%, var(--bord));
    box-shadow: inset 0 0 0 1px color-mix(in srgb, var(--accent) 12%, transparent);
  }
  .task.active::before {
    background: var(--accent);
  }
  .task .desc {
    color: var(--fg); font-size: 13px;
    overflow: hidden; text-overflow: ellipsis; display: -webkit-box;
    -webkit-line-clamp: 2; -webkit-box-orient: vertical;
    margin-bottom: 6px;
  }
  .task .meta {
    font-size: 11px; color: var(--fg-dim);
    display: flex; gap: 8px; align-items: center; flex-wrap: wrap;
  }

  /* badges */
  .badge {
    padding: 2px 8px; border-radius: 999px; font-size: 11px; font-weight: 550;
    background: #242522; color: var(--fg-mid);
    display: inline-flex; align-items: center; gap: 5px;
    line-height: 1.4; white-space: nowrap;
  }
  .badge::before {
    content: ""; width: 5px; height: 5px; border-radius: 50%;
    background: currentColor; opacity: .9;
  }
  .badge.done { color: var(--ok); }
  .badge.running, .badge.dispatching, .badge.spawning { color: var(--warn); }
  .badge.failed, .badge.killed { color: var(--err); }
  .badge.fast_path, .badge.solo, .badge.team { color: var(--accent); }
  .badge.plain { color: var(--fg-dim); }
  .badge.plain::before { display: none; }
  .difficulty {
    border: 1px solid color-mix(in srgb, currentColor 35%, transparent);
    background: color-mix(in srgb, currentColor 10%, #242522);
  }
  .difficulty.easy, .tier-summary.easy .tier-name { color: var(--ok); }
  .difficulty.medium, .tier-summary.medium .tier-name { color: var(--accent); }
  .difficulty.hard, .tier-summary.hard .tier-name { color: var(--warn); }
  .difficulty.expert, .tier-summary.expert .tier-name { color: var(--err); }

  /* main */
  main { flex: 1; display: flex; flex-direction: column; min-width: 0; background: var(--bg); }
  .empty {
    flex: 1; display: flex; flex-direction: column; align-items: center;
    justify-content: center; color: var(--fg-dim); gap: 8px; padding: 32px;
    text-align: center;
  }
  .empty .big { font-size: 15px; color: var(--fg-mid); }
  .empty .small { font-size: 12px; }

  .task-header {
    padding: 22px 26px 18px; border-bottom: 1px solid var(--bord);
    background: #151613;
  }
  .task-header .desc {
    color: var(--fg); font-size: 15px; line-height: 1.55;
    margin-bottom: 14px; white-space: pre-wrap;
  }
  .task-header .meta {
    color: var(--fg-mid); font-size: 12px;
    display: flex; gap: 8px; align-items: center; flex-wrap: wrap;
  }
  .stat {
    display: inline-flex; gap: 6px; align-items: baseline;
    padding: 2px 10px; border-radius: 999px;
    background: #22231f; color: var(--fg-mid);
  }
  .stat .num { color: var(--fg); font-variant-numeric: tabular-nums; }
  .stat .lbl { font-size: 11px; color: var(--fg-dim); }

  .panes { flex: 1; display: flex; min-height: 0; }
  .pane { display: flex; flex-direction: column; min-width: 0; min-height: 0; }
  .pane.agents { width: 320px; border-right: 1px solid var(--bord); flex-shrink: 0; background: var(--bg-2); }
  .pane.events { flex: 1; }
  .pane-head {
    display: flex; align-items: center; gap: 12px;
    padding: 12px 20px; border-bottom: 1px solid var(--bord); flex-shrink: 0;
    background: #151613;
  }
  .pane-head h2 {
    font-size: 12px; letter-spacing: 0;
    color: var(--fg-mid); margin: 0; font-weight: 650;
  }
  .pane-head .count { font-size: 11px; color: var(--fg-dim); }
  .pane-head .spacer { flex: 1; }
  .pane .body { flex: 1; overflow-y: auto; }

  .toggle {
    display: inline-flex; align-items: center; gap: 6px;
    font-size: 11px; color: var(--fg-dim); cursor: pointer;
    user-select: none;
  }
  .toggle input { accent-color: var(--accent); margin: 0; }
  .toggle:hover { color: var(--fg-mid); }

  /* agent cards */
  .agent {
    padding: 12px 16px; border-bottom: 1px solid var(--bord-soft);
    position: relative;
  }
  .agent::before {
    content: ""; position: absolute; left: 0; top: 0; bottom: 0;
    width: 2px; background: transparent;
  }
  .agent[data-status="running"]::before, .agent[data-status="spawning"]::before { background: var(--warn); }
  .agent[data-status="done"]::before { background: var(--ok); }
  .agent[data-status="killed"]::before, .agent[data-status="failed"]::before { background: var(--err); }
  .agent .top { display: flex; align-items: center; gap: 10px; }
  .agent .role { color: var(--fg); font-weight: 500; }
  .agent .depth-mark { color: var(--fg-dim); font-size: 11px; font-family: var(--mono); }
  .agent .meta {
    font-size: 11px; color: var(--fg-dim); margin-top: 4px;
    display: flex; gap: 10px; flex-wrap: wrap;
  }
  .agent .id-tag { font-family: var(--mono); }

  /* event stream */
  .events-body { padding: 8px 0 14px; }
  .event {
    display: grid; grid-template-columns: 72px 18px 1fr;
    gap: 10px; padding: 7px 20px;
    align-items: baseline;
    font-size: 12px;
    border-left: 2px solid transparent;
    transition: background .1s;
  }
  .event:hover {
    background: #151613;
    border-left-color: color-mix(in srgb, var(--accent) 38%, transparent);
  }
  .event .ts { color: var(--fg-dim); font-family: var(--mono); font-size: 11px; }
  .event .icon { color: var(--fg-dim); text-align: center; font-family: var(--mono); }
  .event .body-row {
    color: var(--fg-mid); min-width: 0;
    overflow-wrap: anywhere; line-height: 1.55;
  }
  .event .kind {
    color: var(--fg-mid); font-weight: 500;
  }
  .event .agent-tag {
    color: var(--fg-dim); font-family: var(--mono); font-size: 11px;
    margin-left: 6px;
  }
  .event .text {
    color: var(--fg); margin-top: 2px;
    background: #171816; padding: 7px 10px; border-radius: var(--radius);
    font-size: 12px; line-height: 1.5;
    border: 1px solid var(--bord-soft);
    max-height: 240px; overflow: auto;
    white-space: pre-wrap;
  }
  /* per-kind accents */
  .event.k-tool .icon { color: var(--accent-2, #c8a2ff); }
  .event.k-tool .icon::before { content: "âš™"; }
  .event.k-tool .kind { color: var(--fg); font-weight: 500; }
  .event.k-tool .target { color: var(--fg-mid); font-family: var(--mono); font-size: 11px; margin-left: 8px; }
  .event.k-spawn .icon, .event.k-spawn .kind { color: var(--accent); }
  .event.k-spawn .icon::before { content: "â†³"; }
  .event.k-spawn-batch .icon::before { content: "â‡‰"; }
  .event.k-output .icon::before { content: "Â·"; }
  .event.k-complete .icon { color: var(--ok); }
  .event.k-complete .icon::before { content: "âœ“"; }
  .event.k-error { border-left-color: var(--err); }
  .event.k-error .icon, .event.k-error .kind { color: var(--err); }
  .event.k-error .icon::before { content: "âœ—"; }
  .event.k-warn { border-left-color: var(--warn); }
  .event.k-warn .icon, .event.k-warn .kind { color: var(--warn); }
  .event.k-warn .icon::before { content: "!"; }
  .event.k-system .icon::before { content: "â—‹"; }
  .event.k-done { border-left-color: var(--ok); }
  .event.k-done .icon, .event.k-done .kind { color: var(--ok); }
  .event.k-done .icon::before { content: "â—"; }
  .event.k-start .icon { color: var(--accent); }
  .event.k-start .icon::before { content: "â–¸"; }

  /* final result */
  .result {
    border-top: 1px solid var(--bord); background: var(--bg-2);
    padding: 16px 22px; max-height: 36vh; overflow-y: auto;
  }
  .result .head {
    display: flex; align-items: center; gap: 10px;
    margin-bottom: 10px;
  }
  .result h2 {
    font-size: 11px; text-transform: uppercase; letter-spacing: .1em;
    color: var(--ok); margin: 0; font-weight: 600;
  }
  .result .body-text {
    color: var(--fg); white-space: pre-wrap;
    font-size: 13px; line-height: 1.6;
  }

  /* second-pass readability / responsive polish */
  aside {
    width: clamp(300px, 31vw, 390px);
    min-width: 280px;
  }
  main {
    min-width: 0;
  }
  .task-list-scroll {
    padding: 10px 0 18px;
  }
  .task {
    margin: 0 10px 8px;
    padding: 10px 12px;
    border-radius: var(--radius);
  }
  .task .desc {
    line-height: 1.45;
    margin-bottom: 7px;
  }
  .task .meta {
    gap: 8px 10px;
    flex-wrap: wrap;
  }
  .task-header {
    padding: 18px 22px 16px;
    border-bottom: 1px solid var(--bord);
  }
  .task-header .desc {
    max-width: 980px;
    font-size: 16px;
    line-height: 1.55;
    margin-bottom: 12px;
  }
  .task-header .meta {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 8px 10px;
  }
  .task-header .meta[style] {
    display: block;
    overflow-wrap: anywhere;
    line-height: 1.55;
  }
  .task-header .badge,
  .task-header .stat {
    min-height: 26px;
    display: inline-flex;
    align-items: center;
  }
  .panes {
    min-height: 0;
  }
  .pane.agents {
    width: clamp(240px, 27vw, 340px);
  }
  .pane-head {
    min-height: 46px;
    padding: 0 14px;
    gap: 10px;
  }
  #agents-body {
    padding: 10px;
  }
  .agent {
    padding: 11px 12px;
    margin-bottom: 9px;
    border: 1px solid var(--bord-soft);
    border-radius: var(--radius);
    background: color-mix(in srgb, var(--bg-2) 86%, var(--bg-hi));
  }
  .agent .top {
    gap: 10px;
  }
  .agent .meta {
    flex-wrap: wrap;
    gap: 7px 9px;
    line-height: 1.45;
  }
  .events-body {
    padding: 12px 12px 18px;
  }
  .event {
    grid-template-columns: max-content 18px minmax(0, 1fr);
    gap: 8px 10px;
    padding: 10px 12px;
    margin: 0 0 8px;
    border-radius: var(--radius);
    background: color-mix(in srgb, var(--bg-2) 72%, transparent);
  }
  .event .body-row {
    min-width: 0;
  }
  .event .kind {
    margin-right: 7px;
  }
  .event .text {
    display: block;
    margin-top: 4px;
    max-width: 96ch;
    line-height: 1.5;
    overflow-wrap: anywhere;
  }
  .result {
    padding: 0;
  }
  .result .head {
    padding: 14px 22px 0;
  }
  .result .body-text {
    max-width: 1000px;
    padding: 14px 22px 22px;
    font-size: 13px;
    line-height: 1.65;
    overflow-wrap: anywhere;
  }

  /* reference-driven light operational layout */
  header {
    height: 56px;
    background: rgba(255, 255, 255, .92);
    backdrop-filter: blur(12px);
    border-bottom-color: var(--bord);
    box-shadow: 0 1px 2px rgba(15, 23, 42, .04);
  }
  header .brand {
    font-size: 14px;
  }
  header .page-title {
    color: var(--fg-dim);
    font-size: 12px;
    border-left: 1px solid var(--bord);
    padding-left: 14px;
  }
  header .conn {
    color: var(--fg-mid);
  }
  .layout {
    display: grid;
    grid-template-columns: 56px clamp(320px, 25vw, 380px) minmax(460px, 1fr) clamp(280px, 23vw, 360px);
    gap: 0;
    min-height: 0;
    background: var(--bg);
  }
  .rail {
    background: #0f172a;
    border-right: 1px solid #1e293b;
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: 10px;
    padding: 12px 8px;
  }
  .rail-mark,
  .rail a {
    width: 34px;
    height: 34px;
    border-radius: 8px;
    display: grid;
    place-items: center;
    text-decoration: none;
    font: 700 12px var(--ui-font);
  }
  .rail-mark {
    background: var(--accent);
    color: #fff;
  }
  .rail a {
    color: #cbd5e1;
    border: 1px solid transparent;
  }
  .rail a:hover {
    color: #fff;
    background: #1e293b;
    border-color: #334155;
  }
  aside,
  main,
  .agent-activity {
    min-height: 0;
  }
  aside {
    width: auto;
    min-width: 0;
    background: #f8fafc;
    border-right: 1px solid var(--bord);
    box-shadow: inset -1px 0 0 rgba(255, 255, 255, .7);
  }
  .launcher,
  .autonomy,
  .task-log,
  .agent-activity,
  .task-header,
  .pane-head,
  .result {
    background: var(--bg-2);
  }
  .launcher {
    padding: 16px;
  }
  .launcher textarea,
  .launcher .pdir input,
  .task-filter input,
  .task-filter select,
  .autonomy .controls input[type="number"] {
    background: var(--field);
    color: var(--fg);
    border-color: #cfd9e6;
    box-shadow: 0 1px 2px rgba(15, 23, 42, .03);
  }
  .launcher textarea:focus,
  .launcher .pdir input:focus,
  .task-filter input:focus,
  .task-filter select:focus,
  .autonomy .controls input:focus {
    background: #fff;
    border-color: var(--accent);
    box-shadow: 0 0 0 3px rgba(37, 99, 235, .12);
  }
  .launcher button,
  .autonomy .controls button.go {
    color: #fff;
  }
  .launcher .pdir .link {
    color: var(--accent);
    text-decoration: none;
    font-weight: 650;
  }
  .launcher .warn {
    color: var(--warn);
  }
  .autonomy {
    padding: 14px 16px;
  }
  .autonomy .controls button {
    background: #fff;
    color: var(--fg-mid);
    border-color: #cfd9e6;
  }
  .autonomy .controls button:hover {
    background: var(--bg-hi);
  }
  .task-log {
    padding: 15px 16px;
  }
  .task-log .items {
    max-height: 170px;
  }
  .task-log .item {
    background: #fff;
    border: 1px solid var(--bord-soft);
    border-left-width: 3px;
    box-shadow: 0 1px 2px rgba(15, 23, 42, .03);
  }
  .recent-highlights {
    padding: 15px 16px;
  }
  .highlight {
    background: #fff;
    border-color: var(--bord-soft);
    box-shadow: 0 1px 2px rgba(15, 23, 42, .03);
  }
  .highlight:hover {
    background: #f8fafc;
    border-color: var(--bord);
  }
  .task-list-header {
    padding: 16px 16px 8px;
  }
  .task-filter {
    padding: 0 16px 14px;
  }
  .task {
    background: transparent;
    border-color: transparent;
  }
  .task:hover {
    background: #fff;
    border-color: var(--bord);
  }
  .task.active {
    background: #fff;
    border-color: rgba(37, 99, 235, .32);
    box-shadow: 0 8px 24px rgba(15, 23, 42, .08);
  }
  .task.active::before {
    background: var(--accent);
  }
  .badge {
    background: #eef2f7;
    color: var(--fg-mid);
  }
  .badge.done {
    color: var(--ok);
    background: #dcfce7;
  }
  .badge.running,
  .badge.dispatching,
  .badge.spawning {
    color: var(--warn);
    background: #fef3c7;
  }
  .badge.failed,
  .badge.killed {
    color: var(--err);
    background: #fee2e2;
  }
  .badge.fast_path,
  .badge.solo,
  .badge.team {
    color: var(--accent);
    background: var(--accent-soft);
  }
  main {
    background: var(--bg);
    padding: 16px;
  }
  main > div:not(.empty) {
    overflow: hidden;
    border: 1px solid var(--bord);
    border-radius: 12px;
    background: var(--bg-2);
    box-shadow: 0 14px 40px rgba(15, 23, 42, .08);
  }
  .empty {
    background: #fff;
    border: 1px dashed #cfd9e6;
    border-radius: 12px;
  }
  .task-header {
    padding: 18px 22px;
  }
  .task-header .desc {
    color: var(--fg);
    max-width: 1100px;
  }
  .stat {
    background: #f1f5f9;
    color: var(--fg-mid);
  }
  .panes {
    background: var(--bg-2);
  }
  .pane.agents {
    width: clamp(230px, 24vw, 320px);
    background: #fbfdff;
  }
  .pane-head {
    background: #fff;
    position: sticky;
    top: 0;
    z-index: 2;
  }
  #agents-body {
    background: #fbfdff;
  }
  .agent {
    background: #fff;
    border-color: var(--bord);
    box-shadow: 0 1px 2px rgba(15, 23, 42, .03);
  }
  .events-body {
    background: #fff;
  }
  .event {
    background: #fff;
    border: 1px solid transparent;
    border-left: 3px solid transparent;
  }
  .event:hover {
    background: #f8fafc;
    border-color: var(--bord-soft);
    border-left-color: rgba(37, 99, 235, .45);
  }
  .event .text {
    background: #f8fafc;
    color: var(--fg);
    border-color: var(--bord-soft);
  }
  .result {
    border-top-color: var(--bord);
  }
  .agent-activity {
    display: flex;
    flex-direction: column;
    border-left: 1px solid var(--bord);
    border-bottom: 0;
    padding: 16px;
    overflow: hidden;
  }
  .agent-activity .top {
    min-height: 34px;
    margin-bottom: 12px;
  }
  .agent-activity .title {
    color: var(--fg);
    font-size: 13px;
  }
  .activity-groups {
    max-height: none;
    min-height: 0;
    overflow-y: auto;
  }
  .activity-task {
    background: #fff;
    border-color: var(--bord);
    box-shadow: 0 1px 2px rgba(15, 23, 42, .03);
  }
  .activity-task-head:hover {
    background: #f8fafc;
  }
  .activity-agent {
    grid-template-columns: 12px minmax(0, 1fr) auto;
  }

  @media (max-width: 1180px) {
    .layout {
      grid-template-columns: 52px minmax(300px, 340px) minmax(420px, 1fr);
    }
    .agent-activity {
      display: none;
    }
    aside {
      width: auto;
    }
    .pane.agents {
      width: clamp(220px, 30vw, 300px);
    }
  }

  @media (max-width: 940px) {
    body {
      overflow: auto;
    }
    .layout {
      min-height: 0;
      height: auto;
      display: grid;
      grid-template-columns: 1fr;
    }
    .rail {
      min-height: 52px;
      flex-direction: row;
      justify-content: flex-start;
      padding: 9px 12px;
      border-right: 0;
      border-bottom: 1px solid #1e293b;
    }
    aside {
      width: 100%;
      min-width: 0;
      max-height: none;
      border-right: 0;
      border-bottom: 1px solid var(--bord);
    }
    .agent-activity {
      display: flex;
      border-left: 0;
      border-top: 1px solid var(--bord);
      max-height: 320px;
    }
    main {
      min-height: 620px;
      padding: 12px;
    }
    .panes {
      flex-direction: column;
    }
    .pane.agents {
      width: 100%;
      max-height: 260px;
      border-right: 0;
      border-bottom: 1px solid var(--bord);
    }
    #agents-body {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(210px, 1fr));
      gap: 9px;
      overflow-y: auto;
    }
    .agent {
      margin-bottom: 0;
    }
  }

  @media (max-width: 640px) {
    header {
      padding: 0 12px;
    }
    .launcher .row,
    .task-filter .row,
    .autonomy .controls {
      gap: 8px;
    }
    .task-header {
      padding: 16px 14px 14px;
    }
    .task-header .desc {
      font-size: 15px;
    }
    .pane-head {
      padding: 0 12px;
    }
    .events-body {
      padding: 10px 8px 14px;
    }
    .event {
      grid-template-columns: 1fr;
      gap: 4px;
    }
    .event .ts,
    .event .icon {
      display: none;
    }
    .result .head,
    .result .body-text {
      padding-left: 14px;
      padding-right: 14px;
    }
  }
  /* Final operator-console pass: keep the dashboard quiet, readable, and consistent. */
  :root {
    --bg: #eef3f8;
    --bg-2: #ffffff;
    --bg-3: #f7f9fc;
    --bg-hi: #edf4ff;
    --field: #ffffff;
    --fg: #172033;
    --fg-mid: #546178;
    --fg-dim: #8a96a8;
    --accent: #2563eb;
    --accent-soft: #dbeafe;
    --ok: #16803f;
    --warn: #b76b12;
    --err: #c53939;
    --bord: #d7e0ea;
    --bord-soft: #e8eef5;
    --radius: 8px;
    --space: 14px;
  }

  * { box-sizing: border-box; }
  html, body { background: var(--bg); color: var(--fg); }
  body {
    font: 13px/1.45 var(--ui-font);
    letter-spacing: 0;
  }

  header {
    height: 54px;
    background: rgba(255,255,255,.96);
    border-bottom: 1px solid var(--bord);
    box-shadow: 0 1px 2px rgba(15, 23, 42, .04);
    padding: 0 18px;
  }
  header .brand {
    color: var(--fg);
    font-weight: 700;
    letter-spacing: 0;
    text-transform: none;
  }
  header .brand .dot {
    width: 8px;
    height: 8px;
    background: var(--ok);
    box-shadow: none;
  }
  header .page-title {
    color: var(--fg-mid);
    font-size: 12px;
  }
  .conn {
    margin-left: auto;
    background: #f2f6fb;
    border: 1px solid var(--bord);
    color: var(--fg-mid);
    border-radius: 999px;
    padding: 4px 10px;
  }
  .conn.live {
    background: #eaf7ef;
    border-color: #bde8ca;
    color: var(--ok);
  }
  .conn.stale {
    background: #fff1f1;
    border-color: #f3cccc;
    color: var(--err);
  }

  .layout {
    grid-template-columns: 56px minmax(320px, 370px) minmax(520px, 1fr) minmax(300px, 350px);
    gap: 12px;
    padding: 12px;
    height: calc(100vh - 54px);
  }

  .rail {
    background: #253042;
    border: 1px solid #303b4f;
    border-radius: var(--radius);
    padding: 10px 6px;
    box-shadow: none;
  }
  .rail-mark {
    background: #ffffff;
    color: #253042;
    border-radius: 6px;
    font-weight: 800;
  }
  .rail a {
    color: #dce5f0;
    border-radius: 6px;
    background: transparent;
  }
  .rail a:hover {
    background: rgba(255,255,255,.12);
    color: #ffffff;
  }

  aside,
  main,
  .agent-activity {
    background: var(--bg-2);
    border: 1px solid var(--bord);
    border-radius: var(--radius);
    box-shadow: 0 10px 24px rgba(15, 23, 42, .06);
  }

  aside {
    padding: 12px;
    gap: 12px;
  }
  main {
    min-width: 0;
    overflow: hidden;
  }
  .agent-activity {
    padding: 12px;
    gap: 10px;
  }

  .launcher,
  .autonomy,
  .task-log,
  .recent-highlights,
  .task-filter,
  .activity-task,
  .task-header,
  .result {
    background: var(--bg-3);
    border: 1px solid var(--bord-soft);
    border-radius: var(--radius);
    box-shadow: none;
  }

  .launcher,
  .autonomy,
  .task-log,
  .recent-highlights {
    padding: 12px;
  }

  .label,
  .title,
  .task-list-header,
  .group-head,
  .pane-head h2 {
    color: var(--fg);
    font-weight: 700;
    letter-spacing: 0;
    text-transform: none;
  }
  .label,
  .group-head,
  .task-list-header {
    font-size: 12px;
  }

  textarea,
  input,
  select {
    background: var(--field) !important;
    border: 1px solid var(--bord) !important;
    color: var(--fg) !important;
    border-radius: 6px !important;
    box-shadow: none !important;
  }
  textarea:focus,
  input:focus,
  select:focus {
    border-color: #8fb5ff !important;
    outline: 3px solid rgba(37, 99, 235, .14) !important;
  }
  .launcher textarea {
    min-height: 92px;
    resize: vertical;
  }
  .pdir { gap: 8px; }
  .warn,
  .hint,
  .status,
  .count,
  .counts,
  .small,
  .activity-meta {
    color: var(--fg-dim);
  }

  button,
  button.link,
  .idea-generate {
    border-radius: 6px;
    border: 1px solid var(--bord);
    background: #ffffff;
    color: var(--fg);
    font-weight: 650;
    box-shadow: 0 1px 1px rgba(15, 23, 42, .04);
  }
  button:hover,
  button.link:hover,
  .idea-generate:hover {
    border-color: #b6c5d8;
    background: #f8fbff;
  }
  button#run-btn,
  button.go {
    background: var(--accent);
    border-color: var(--accent);
    color: #ffffff;
  }
  button#run-btn:hover,
  button.go:hover {
    background: #1d56d8;
  }
  button.stop {
    border-color: #f0c5c5;
    color: var(--err);
    background: #fff7f7;
  }
  button:disabled {
    opacity: .55;
    cursor: not-allowed;
  }

  .task-list-scroll {
    gap: 8px;
    padding-right: 2px;
  }
  .task {
    background: #ffffff;
    border: 1px solid var(--bord-soft);
    border-radius: var(--radius);
    padding: 10px;
    box-shadow: none;
  }
  .task:hover {
    background: #f9fbfe;
    border-color: #c7d4e4;
  }
  .task.active {
    background: #eef5ff;
    border-color: #9cc0ff;
  }
  .task .desc {
    color: var(--fg);
    font-size: 12px;
  }
  .task .meta {
    color: var(--fg-dim);
    gap: 6px;
  }

  .badge,
  .difficulty-badge,
  .task .status,
  .activity-status {
    border-radius: 999px;
    border: 1px solid var(--bord);
    background: #ffffff;
    color: var(--fg-mid);
    font-weight: 700;
    letter-spacing: 0;
    text-transform: none;
  }
  .badge.done,
  .badge.pass,
  .task .status.done,
  .activity-status.done {
    background: #eaf7ef;
    border-color: #bde8ca;
    color: var(--ok);
  }
  .badge.failed,
  .badge.killed,
  .task .status.failed,
  .activity-status.failed {
    background: #fff1f1;
    border-color: #f3cccc;
    color: var(--err);
  }
  .badge.running,
  .task .status.running,
  .activity-status.running {
    background: #eef5ff;
    border-color: #bcd4ff;
    color: var(--accent);
  }
  .badge.parallel,
  .badge.hierarchical,
  .badge.sequential,
  .badge.plain {
    background: #f3f6fa;
    color: var(--fg-mid);
  }

  .difficulty-summary {
    grid-template-columns: repeat(3, minmax(0, 1fr));
    gap: 8px;
  }
  .difficulty-stat,
  .highlight,
  .idea {
    background: #ffffff;
    border: 1px solid var(--bord-soft);
    border-radius: 6px;
  }

  .task-header {
    margin: 12px;
    padding: 14px;
  }
  .task-header .desc {
    color: var(--fg);
    font-size: 16px;
    line-height: 1.35;
    font-weight: 750;
  }
  .task-header .meta {
    gap: 8px;
    align-items: center;
  }
  .stat {
    background: #ffffff;
    border: 1px solid var(--bord-soft);
    border-radius: 6px;
    padding: 5px 8px;
  }
  .stat .num {
    color: var(--fg);
    font-weight: 750;
  }
  .stat .lbl {
    color: var(--fg-dim);
  }

  .panes {
    gap: 12px;
    padding: 0 12px 12px;
  }
  .pane {
    background: var(--bg-3);
    border: 1px solid var(--bord-soft);
    border-radius: var(--radius);
    overflow: hidden;
  }
  .pane-head {
    min-height: 42px;
    background: #ffffff;
    border-bottom: 1px solid var(--bord-soft);
    padding: 0 12px;
  }
  .pane .body,
  .events-body {
    background: var(--bg-3);
  }

  .agent,
  .activity-agent {
    background: #ffffff;
    border: 1px solid var(--bord-soft);
    border-radius: 6px;
  }
  .agent {
    padding: 10px;
    margin: 8px;
  }
  .agent .role,
  .activity-role {
    color: var(--fg);
    font-weight: 700;
  }
  .agent .meta {
    color: var(--fg-dim);
  }
  .agent.monitor-summary,
  .activity-agent.monitor-summary {
    border-style: dashed;
    background: #fbfcff;
  }

  .activity-task {
    padding: 10px;
  }
  .activity-task-head {
    border-bottom: 1px solid var(--bord-soft);
    padding-bottom: 8px;
    margin-bottom: 8px;
  }
  .activity-task-title {
    color: var(--fg);
    font-weight: 750;
  }
  .activity-agent {
    padding: 8px;
    gap: 8px;
  }
  .state-dot {
    box-shadow: none;
  }

  .event {
    grid-template-columns: 92px minmax(80px, 140px) minmax(0, 1fr);
    background: transparent;
    border-bottom: 1px solid var(--bord-soft);
    padding: 9px 12px;
  }
  .event:hover { background: #ffffff; }
  .event .time,
  .event .kind {
    color: var(--fg-dim);
  }
  .event .text {
    background: #ffffff;
    border: 1px solid var(--bord-soft);
    color: var(--fg-mid);
    border-radius: 6px;
  }

  .result {
    margin: 0 12px 12px;
    overflow: hidden;
  }
  .result h2 {
    background: #ffffff;
    border-bottom: 1px solid var(--bord-soft);
    color: var(--fg);
  }
  .result pre,
  .result .body-text {
    background: var(--bg-3);
    color: var(--fg);
  }

  .empty {
    color: var(--fg-mid);
  }
  .empty .big {
    color: var(--fg);
  }

  @media (max-width: 1180px) {
    .layout {
      grid-template-columns: 52px minmax(300px, 360px) minmax(0, 1fr);
    }
    .agent-activity {
      grid-column: 2 / -1;
      max-height: 320px;
    }
  }

  @media (max-width: 760px) {
    header {
      padding: 0 12px;
    }
    .layout {
      display: flex;
      flex-direction: column;
      height: auto;
      min-height: calc(100vh - 54px);
      padding: 8px;
    }
    .rail {
      flex-direction: row;
      width: auto;
      height: 48px;
      justify-content: flex-start;
    }
    aside,
    main,
    .agent-activity {
      width: 100%;
      max-height: none;
    }
    .panes {
      grid-template-columns: 1fr;
    }
    .event {
      grid-template-columns: 76px minmax(70px, 120px) minmax(0, 1fr);
    }
  }
</style>
</head>
<body>
<header>
  <span class="brand"><span class="dot"></span>orchestrator</span>
  <span class="page-title">Operations console</span>
  <span class="conn" id="conn">live</span>
</header>
<div class="layout">
  <nav class="rail" aria-label="Primary">
    <div class="rail-mark">O</div>
    <a href="#task-log" title="Task queue">Q</a>
    <a href="#main" title="Task detail">D</a>
    <a href="#agent-activity" title="Active agents">A</a>
  </nav>
  <aside>
    <div class="launcher">
      <div class="label">New task</div>
      <textarea id="task-input" placeholder="Describe what you want done. e.g. 'write a haiku about ravioli to ravioli.txt'"></textarea>
      <div class="pdir">
        <input id="project-dir" type="text" placeholder="Project dir (blank = sandbox)" spellcheck="false">
        <button class="link" type="button" id="use-repo-btn" title="Run agents on the orchestrator's own code">use repo</button>
      </div>
      <div class="warn" id="pdir-warn">Agents will have full Edit / Write / Bash access in this directory.</div>
      <label class="toggle" id="autocommit-wrap" style="display:none; margin-top: 6px;">
        <input type="checkbox" id="autocommit-cb">
        auto-commit on verifier PASS
      </label>
      <div class="row">
        <button id="run-btn" type="button">Run</button>
        <label class="toggle" title="Override every role's engine for this run. Equivalent reasoning tiers are applied automatically.">
          engine
          <select id="engine-sel" style="background:var(--bg);color:var(--fg);border:1px solid var(--bord);border-radius:3px;padding:2px 4px;font:12px var(--ui-font)">
            <option value="">per-role</option>
            <option value="claude">claude</option>
            <option value="codex">codex</option>
          </select>
        </label>
        <label class="toggle" id="force-wrap" style="display:none">
          <input type="checkbox" id="force-cb">
          override safety
        </label>
        <span class="hint">Ctrl + Enter</span>
        <span class="status" id="run-status"></span>
      </div>
    </div>
    <div class="autonomy" id="autonomy">
      <div class="label"><span class="dot"></span>Autonomy <span id="auto-state-text" style="color: var(--fg-dim); margin-left: auto;"></span></div>
      <div class="controls">
        <input type="number" id="auto-iter" value="5" min="1" max="50" title="max iterations">
        <span class="lbl">iters</span>
        <input type="number" id="auto-interval" value="30" min="10" max="600" title="seconds between tasks">
        <span class="lbl">s gap</span>
        <button id="auto-start" class="go" type="button">Start loop</button>
        <button id="auto-stop" class="stop" type="button" disabled>Stop</button>
      </div>
      <div class="stat-line" id="auto-stat"></div>
    </div>
    <div class="task-log" id="task-log">
      <div class="top">
        <div class="title">Self-improvement log</div>
        <div class="counts" id="idea-counts"></div>
        <button class="idea-generate" id="ideas-generate" type="button" title="Ask the creative task scout to rebuild logs/ideas.md">Generate ideas</button>
      </div>
      <div class="group">
        <div class="group-head">Ahead</div>
        <div class="items" id="ideas-upcoming"></div>
      </div>
      <div class="group">
        <div class="group-head">Completed / attempted</div>
        <div class="items" id="ideas-completed"></div>
      </div>
    </div>
    <div class="recent-highlights" id="recent-highlights">
      <div class="top">
        <div class="title">Recent highlights</div>
        <div class="counts" id="highlight-counts"></div>
      </div>
      <div class="difficulty-summary" id="difficulty-summary"></div>
      <div class="highlight-list" id="highlight-list">
        <div class="highlight-empty">Loading recent work...</div>
      </div>
    </div>
    <div class="task-list-header">Tasks</div>
    <div class="task-filter">
      <input id="task-search" type="search" placeholder="Search descriptions, ids, results" spellcheck="false">
      <div class="row">
        <select id="task-status-filter" title="Filter tasks by status">
          <option value="">all statuses</option>
          <option value="active">active</option>
          <option value="running">running</option>
          <option value="done">done</option>
          <option value="failed">failed</option>
          <option value="killed">killed</option>
          <option value="terminal">terminal</option>
        </select>
        <span class="count" id="task-filter-count"></span>
      </div>
    </div>
    <div class="task-list-scroll" id="task-list"></div>
  </aside>
  <main id="main">
    <div class="empty">
      <div class="big">No task selected</div>
      <div class="small">Pick a run on the left or start a new one above.</div>
    </div>
  </main>
  <section class="agent-activity" id="agent-activity" aria-label="Active agents">
    <div class="top">
      <div class="title">Active agents</div>
      <div class="counts" id="activity-counts"></div>
    </div>
    <div class="activity-groups" id="activity-groups">
      <div class="activity-empty">No active agents.</div>
    </div>
  </section>
</div>

<script>
const state = {
  selected: null,
  lastEventTs: 0,
  rendered: new Set(),  // event ids already in the DOM
  pollHandle: null,
  knownTasks: [],
  ideasLog: null,
  activitySeq: 0,
  taskSearch: '',
  taskStatus: '',
  showOutput: false,    // show agent_output events (very chatty by default)
  totalEvents: 0,
};

function fmtTs(ts) {
  const d = new Date(ts * 1000);
  return d.toTimeString().slice(0, 8);
}
function fmtElapsed(start, end) {
  const s = Math.max(0, (end || Date.now()/1000) - start);
  if (s < 60) return s.toFixed(1) + "s";
  if (s < 3600) return Math.floor(s/60) + "m " + Math.floor(s%60) + "s";
  return Math.floor(s/3600) + "h " + Math.floor((s%3600)/60) + "m";
}
function el(tag, attrs, ...children) {
  const e = document.createElement(tag);
  if (attrs) for (const k in attrs) {
    if (k === 'class') e.className = attrs[k];
    else if (k === 'onclick') e.onclick = attrs[k];
    else e.setAttribute(k, attrs[k]);
  }
  for (const c of children) {
    if (c == null) continue;
    e.append(typeof c === 'string' ? document.createTextNode(c) : c);
  }
  return e;
}

async function fetchJSON(url) {
  const r = await fetch(url);
  if (!r.ok) throw new Error(url + ' -> ' + r.status);
  return await r.json();
}

function fmtRelative(ts) {
  if (!ts) return 'unknown';
  const s = Math.max(0, Date.now()/1000 - ts);
  if (s < 5) return 'just now';
  if (s < 60) return Math.floor(s) + 's ago';
  if (s < 3600) return Math.floor(s/60) + 'm ago';
  if (s < 86400) return Math.floor(s/3600) + 'h ago';
  return Math.floor(s/86400) + 'd ago';
}

function numericValue(v) {
  if (v === null || v === undefined || v === '') return null;
  const n = Number(v);
  return Number.isFinite(n) ? n : null;
}

function scoreToDifficulty(score) {
  if (score <= 2.5) return 'Easy';
  if (score <= 5) return 'Medium';
  if (score <= 7.5) return 'Hard';
  return 'Expert';
}

function derivedDifficulty(task) {
  const description = task.description || '';
  const dispatch = String(task.dispatch_decision || '').toLowerCase();
  const slotsUsed = numericValue(task.agent_slots_used) || 0;
  const slotBudget = numericValue(task.agent_slot_budget) || 0;
  const tokensUsed = numericValue(task.tokens_used) || 0;
  const tokenBudget = numericValue(task.token_budget) || 0;
  let points = 0;

  if (dispatch === 'team') points += 4;
  else if (dispatch === 'solo' || dispatch === 'single_agent') points += 2;
  if (slotsUsed >= 4) points += 2;
  else if (slotsUsed >= 2) points += 1;
  if (slotBudget >= 6) points += 2;
  else if (slotBudget >= 3) points += 1;
  if (tokensUsed >= 150000) points += 3;
  else if (tokensUsed >= 50000) points += 2;
  else if (tokensUsed >= 15000) points += 1;
  if (tokenBudget >= 300000) points += 1;
  if (['failed', 'killed'].includes(task.status)) points += 1;
  if (description.length >= 1500) points += 3;
  else if (description.length >= 600) points += 2;
  else if (description.length >= 220) points += 1;

  if (points >= 7) return 'Expert';
  if (points >= 4) return 'Hard';
  if (points >= 2) return 'Medium';
  return 'Easy';
}

function taskDifficulty(task) {
  const current = numericValue(task.complexity_score);
  const initial = numericValue(task.initial_complexity);
  const score = current !== null ? current : initial;
  const source = current !== null ? 'complexity score'
    : initial !== null ? 'initial complexity'
    : 'derived from metadata';
  const label = score !== null ? scoreToDifficulty(score) : derivedDifficulty(task);
  const key = safeClass(label);
  const suffix = score !== null ? ` (${score})` : '';
  return {label, key, title: `${label}: ${source}${suffix}`};
}

function difficultyBadge(task) {
  const d = taskDifficulty(task);
  return el('span', {class: 'badge difficulty ' + d.key, title: d.title}, d.label);
}

async function refreshTaskList() {
  try {
    const qs = new URLSearchParams();
    if (state.taskSearch) qs.set('q', state.taskSearch);
    if (state.taskStatus) qs.set('status', state.taskStatus);
    const url = '/api/tasks' + (qs.toString() ? '?' + qs.toString() : '');
    const tasks = await fetchJSON(url);
    state.knownTasks = tasks;
    const list = document.getElementById('task-list');
    const count = document.getElementById('task-filter-count');
    list.innerHTML = '';
    if (count) count.textContent = tasks.length + (tasks.length === 1 ? ' task' : ' tasks');
    for (const t of tasks) {
      const div = el('div', {
        class: 'task' + (t.id === state.selected ? ' active' : ''),
        onclick: () => selectTask(t.id),
      },
        el('div', {class: 'desc'}, t.description || '(no description)'),
        el('div', {class: 'meta'},
          difficultyBadge(t),
          el('span', {class: 'badge ' + (t.status||'')}, t.status || '?'),
          t.dispatch_decision ? el('span', {class: 'badge ' + t.dispatch_decision}, t.dispatch_decision.replace('_',' ')) : null,
          el('span', null, fmtRelative(t.created_at)),
        ),
      );
      list.append(div);
    }
    if (!tasks.length) {
      list.append(el('div', {class: 'empty', style: 'padding: 24px 14px; min-height: 0; flex: none'},
        el('div', {class: 'small'}, 'No tasks match the current filter.'),
      ));
    }
    setConn(true);
  } catch (e) {
    setConn(false);
  }
}

function safeClass(s) {
  return String(s || '').toLowerCase().replace(/[^a-z0-9_-]+/g, '-');
}

function renderIdeaList(root, rows, emptyText) {
  root.innerHTML = '';
  if (!rows.length) {
    root.append(el('div', {class: 'empty-line'}, emptyText));
    return;
  }
  for (const row of rows) {
    const status = row.status || 'done';
    root.append(el('div', {class: 'item ' + safeClass(status)},
      el('div', {class: 'item-text', title: row.text}, row.text || '(empty task)'),
      el('div', {class: 'item-meta'},
        el('span', {class: 'badge ' + safeClass(status)}, status),
        el('span', null, 'line ' + row.line),
      ),
    ));
  }
}

function highlightSnippet(task) {
  const source = (task.result || task.description || '').trim();
  if (!source) return '(no result or description yet)';
  const normalized = source.replace(/\s+/g, ' ');
  return normalized.length > 180 ? normalized.slice(0, 177) + '...' : normalized;
}

function renderRecentHighlights(tasks) {
  const list = document.getElementById('highlight-list');
  const counts = document.getElementById('highlight-counts');
  const summary = document.getElementById('difficulty-summary');
  if (!list || !counts) return;
  const terminal = tasks
    .filter(t => ['done', 'failed', 'killed'].includes(t.status))
    .sort((a, b) => (b.updated_at || b.created_at || 0) - (a.updated_at || a.created_at || 0));
  const recent = terminal.slice(0, 25);
  const visible = terminal.slice(0, 5);
  list.innerHTML = '';
  if (summary) renderDifficultySummary(summary, recent);
  counts.textContent = visible.length ? `${visible.length} recent` : 'none';
  if (!visible.length) {
    list.append(el('div', {class: 'highlight-empty'}, 'No completed, failed, or killed tasks yet.'));
    return;
  }
  for (const task of visible) {
    const status = safeClass(task.status || 'unknown');
    const changedAt = task.updated_at || task.created_at;
    list.append(el('div', {
      class: 'highlight ' + status,
      title: task.description || task.id,
      onclick: () => selectTask(task.id),
    },
      el('div', {class: 'meta'},
        difficultyBadge(task),
        el('span', {class: 'badge ' + status}, task.status || '?'),
        el('span', null, fmtRelative(changedAt)),
      ),
      el('div', {class: 'snippet'}, highlightSnippet(task)),
    ));
  }
}

function renderDifficultySummary(root, tasks) {
  root.innerHTML = '';
  if (!tasks.length) return;
  const buckets = {
    Easy: {done: 0, failed: 0, killed: 0, total: 0},
    Medium: {done: 0, failed: 0, killed: 0, total: 0},
    Hard: {done: 0, failed: 0, killed: 0, total: 0},
    Expert: {done: 0, failed: 0, killed: 0, total: 0},
  };
  for (const task of tasks) {
    const d = taskDifficulty(task).label;
    if (!buckets[d]) continue;
    buckets[d].total++;
    if (buckets[d][task.status] !== undefined) buckets[d][task.status]++;
  }
  for (const label of ['Easy', 'Medium', 'Hard', 'Expert']) {
    const b = buckets[label];
    if (!b.total) continue;
    root.append(el('span', {
      class: 'tier-summary ' + safeClass(label),
      title: `${b.done} done, ${b.failed} failed, ${b.killed} killed`,
    },
      el('span', {class: 'tier-name'}, label),
      el('span', null, `${b.done}/${b.total} done`),
    ));
  }
}

async function refreshRecentHighlights() {
  const counts = document.getElementById('highlight-counts');
  try {
    const tasks = await fetchJSON('/api/tasks?status=terminal');
    renderRecentHighlights(tasks);
    setConn(true);
  } catch (e) {
    if (counts) counts.textContent = 'unavailable';
    setConn(false);
  }
}

async function refreshIdeasLog() {
  const upcoming = document.getElementById('ideas-upcoming');
  const completed = document.getElementById('ideas-completed');
  const counts = document.getElementById('idea-counts');
  if (!upcoming || !completed || !counts) return;
  try {
    const qs = new URLSearchParams();
    const projectDir = document.getElementById('project-dir').value.trim();
    if (projectDir) qs.set('project_dir', projectDir);
    const url = '/api/ideas' + (qs.toString() ? '?' + qs.toString() : '');
    const data = await fetchJSON(url);
    state.ideasLog = data;
    counts.textContent = `${data.counts.upcoming} ahead / ${data.counts.completed} done`;
    renderIdeaList(upcoming, data.upcoming || [], data.exists ? 'No queued tasks.' : 'No ideas log found.');
    renderIdeaList(completed, data.completed || [], data.exists ? 'No completed tasks yet.' : 'No ideas log found.');
  } catch (e) {
    counts.textContent = 'unavailable';
  }
}

async function refreshAgentActivity() {
  const groups = document.getElementById('activity-groups');
  const counts = document.getElementById('activity-counts');
  if (!groups || !counts) return;
  const seq = ++state.activitySeq;
  try {
    const active = await fetchJSON('/api/tasks?status=active');
    const details = await Promise.all(active.slice(0, 8).map(async (t) => {
      try { return await fetchJSON('/api/task/' + t.id); }
      catch { return {...t, agents: []}; }
    }));
    if (seq !== state.activitySeq) return;
    renderAgentActivity(details);
    setConn(true);
  } catch (e) {
    counts.textContent = 'unavailable';
    setConn(false);
  }
}

function splitMonitorAgents(agents) {
  const visible = [];
  const monitors = [];
  for (const agent of agents || []) {
    const role = String(agent.role || '').toLowerCase();
    if (role === 'monitor' || role.endsWith('_monitor') || role.includes('monitor')) {
      monitors.push(agent);
    } else {
      visible.push(agent);
    }
  }
  return {visible, monitors};
}

function agentLatestTs(agent, fallbackTs) {
  return agent.last_heartbeat || agent.updated_at || agent.created_at || fallbackTs || 0;
}

function monitorStatus(monitors) {
  const statuses = monitors.map(a => safeClass(a.status || 'unknown'));
  if (statuses.some(s => s === 'failed' || s === 'killed' || s === 'error')) return 'failed';
  if (statuses.some(s => s === 'running' || s === 'active')) return 'running';
  if (statuses.some(s => s === 'done' || s === 'complete')) return 'done';
  return statuses[0] || 'unknown';
}

function buildMonitorActivityRow(monitors, task) {
  const status = monitorStatus(monitors);
  const fallbackTs = task.updated_at || task.created_at;
  const latestTs = monitors.reduce((best, agent) => Math.max(best, agentLatestTs(agent, fallbackTs)), 0);
  return el('div', {class: 'activity-agent monitor-summary'},
    el('span', {class: 'state-dot ' + status, title: status}),
    el('div', {class: 'activity-main'},
      el('span', {class: 'activity-role', title: 'Collapsed monitor agents'}, 'monitor checks'),
      el('span', {class: 'activity-meta'}, monitors.length + ' collapsed'),
      el('span', {class: 'activity-meta'}, fmtRelative(latestTs || fallbackTs)),
    ),
    el('span', {class: 'activity-status ' + status}, status),
  );
}

function renderAgentActivity(tasks) {
  const groups = document.getElementById('activity-groups');
  const counts = document.getElementById('activity-counts');
  groups.innerHTML = '';
  let agentCount = 0;
  let visibleAgentCount = 0;
  const visibleTasks = tasks.filter(t => (t.agents || []).length);
  for (const task of visibleTasks) {
    const agents = task.agents || [];
    const {visible, monitors} = splitMonitorAgents(agents);
    agentCount += agents.length;
    visibleAgentCount += visible.length + (monitors.length ? 1 : 0);
    const box = el('div', {class: 'activity-task'});
    box.append(el('div', {
      class: 'activity-task-head',
      title: task.description || task.id,
      onclick: () => selectTask(task.id),
    },
      el('div', {class: 'activity-task-title'}, task.description || '(no description)'),
      difficultyBadge(task),
      el('span', {class: 'badge ' + safeClass(task.status)}, task.status || '?'),
    ));
    for (const a of visible) {
      const status = safeClass(a.status || 'unknown');
      const ageTs = a.last_heartbeat || a.created_at || task.updated_at || task.created_at;
      box.append(el('div', {class: 'activity-agent'},
        el('span', {class: 'state-dot ' + status, title: a.status || 'unknown'}),
        el('div', {class: 'activity-main'},
          el('span', {class: 'activity-role', title: a.role || 'agent'}, a.role || 'agent'),
          el('span', {class: 'activity-meta'}, 'd' + (a.depth || 0)),
          el('span', {class: 'activity-meta'}, fmtRelative(ageTs)),
        ),
        el('span', {class: 'activity-status ' + status}, a.status || '?'),
      ));
    }
    if (monitors.length) {
      box.append(buildMonitorActivityRow(monitors, task));
    }
    groups.append(box);
  }
  counts.textContent = agentCount
    ? `${visibleAgentCount} shown / ${agentCount} agent${agentCount === 1 ? '' : 's'}`
    : 'idle';
  if (!agentCount) {
    groups.append(el('div', {class: 'activity-empty'}, tasks.length ? 'Active tasks are waiting for agents.' : 'No active agents.'));
  }
}

function setConn(live) {
  const c = document.getElementById('conn');
  c.className = 'conn ' + (live ? 'live' : 'stale');
  c.textContent = live ? 'live' : 'disconnected';
}

async function selectTask(id) {
  state.selected = id;
  state.lastEventTs = 0;
  state.rendered = new Set();
  state.totalEvents = 0;
  refreshTaskList();
  await renderTask(true);
}

async function renderTask(initial) {
  if (!state.selected) return;
  let task;
  try {
    task = await fetchJSON('/api/task/' + state.selected);
    setConn(true);
  } catch (e) {
    setConn(false);
    return;
  }
  if (!task || !task.id) return;
  const main = document.getElementById('main');

  // Header + agents are re-rendered each tick (cheap, low-volume)
  if (initial || !document.getElementById('task-header')) {
    main.innerHTML = '';
    main.append(buildTaskUI(task));
  } else {
    document.getElementById('task-header').replaceWith(buildHeader(task));
    document.getElementById('agents-body').replaceWith(buildAgentsBody(task));
    if (task.status === 'done' || task.status === 'killed' || task.status === 'failed') {
      const cur = document.getElementById('result');
      const next = buildResult(task);
      if (cur) cur.replaceWith(next);
      else if (next) main.append(next);
    }
  }

  // Append new events
  const since = state.lastEventTs;
  let events = [];
  try {
    events = await fetchJSON('/api/task/' + state.selected + '/events?since=' + since);
  } catch {}
  const evBody = document.getElementById('events-body');
  if (evBody) {
    const wasNearBottom = evBody.scrollTop + evBody.clientHeight >= evBody.scrollHeight - 60;
    for (const e of events) {
      if (state.rendered.has(e.id)) continue;
      state.rendered.add(e.id);
      evBody.append(buildEvent(e));
      state.lastEventTs = Math.max(state.lastEventTs, e.ts);
      state.totalEvents++;
    }
    const evCount = document.getElementById('events-count');
    if (evCount) evCount.textContent = state.totalEvents;
    // Auto-scroll only if user was already at the bottom
    if (wasNearBottom) evBody.scrollTop = evBody.scrollHeight;
  }
}

function buildTaskUI(task) {
  const wrap = document.createElement('div');
  wrap.style.display = 'flex';
  wrap.style.flexDirection = 'column';
  wrap.style.flex = '1';
  wrap.style.minHeight = '0';
  wrap.append(buildHeader(task));

  const panes = el('div', {class: 'panes'},
    el('div', {class: 'pane agents'},
      el('div', {class: 'pane-head'},
        el('h2', null, 'Agents'),
        el('span', {class: 'count', id: 'agents-count'}, ''),
      ),
      el('div', {class: 'body'},
        buildAgentsBody(task),
      ),
    ),
    el('div', {class: 'pane events'},
      el('div', {class: 'pane-head'},
        el('h2', null, 'Events'),
        el('span', {class: 'count', id: 'events-count'}, '0'),
        el('span', {class: 'spacer'}),
        (() => {
          const lbl = el('label', {class: 'toggle'},
            (() => {
              const cb = el('input', {type: 'checkbox'});
              cb.checked = state.showOutput;
              cb.addEventListener('change', () => {
                state.showOutput = cb.checked;
                document.querySelectorAll('.event.k-output')
                  .forEach(n => n.style.display = state.showOutput ? '' : 'none');
              });
              return cb;
            })(),
            'show agent output',
          );
          return lbl;
        })(),
      ),
      el('div', {class: 'body events-body', id: 'events-body'}),
    ),
  );
  wrap.append(panes);
  const r = buildResult(task);
  if (r) wrap.append(r);
  return wrap;
}

function buildHeader(task) {
  const elapsed = fmtElapsed(task.created_at, task.updated_at);
  const meta = el('div', {class: 'meta'},
    difficultyBadge(task),
    el('span', {class: 'badge ' + (task.status||'')}, task.status || 'â€”'),
    task.dispatch_decision ? el('span', {class: 'badge ' + task.dispatch_decision}, task.dispatch_decision.replace('_',' ')) : null,
    el('span', {class: 'stat'},
      el('span', {class: 'num'}, (task.tokens_used||0).toLocaleString()),
      el('span', {class: 'lbl'}, '/ ' + (task.token_budget||0).toLocaleString() + ' tokens'),
    ),
    el('span', {class: 'stat'},
      el('span', {class: 'num'}, (task.agent_slots_used||0)),
      el('span', {class: 'lbl'}, '/ ' + (task.agent_slot_budget||0) + ' agents'),
    ),
    el('span', {class: 'stat'},
      el('span', {class: 'num'}, elapsed),
      el('span', {class: 'lbl'}, 'elapsed'),
    ),
    el('span', {class: 'badge plain'}, task.id),
  );
  const wrap = el('div', {class: 'task-header', id: 'task-header'},
    el('div', {class: 'desc'}, task.description || ''),
    meta,
  );
  if (task.project_dir) {
    wrap.append(el('div', {
      class: 'meta',
      style: 'margin-top: 8px; color: var(--warn); font-family: var(--mono); font-size: 11px;',
    },
      el('span', null, 'project_dir: '),
      el('span', {style: 'color: var(--fg-mid)'}, task.project_dir),
    ));
  }
  return wrap;
}

function buildAgentsBody(task) {
  const body = el('div', {id: 'agents-body'});
  const agents = task.agents || [];
  const {visible, monitors} = splitMonitorAgents(agents);
  const ac = document.getElementById('agents-count');
  if (ac) {
    const shown = visible.length + (monitors.length ? 1 : 0);
    ac.textContent = agents.length ? `${shown} shown / ${agents.length}` : '';
  }
  for (const a of visible) {
    body.append(el('div', {class: 'agent', 'data-status': a.status || ''},
      el('div', {class: 'top'},
        el('span', {class: 'role'}, a.role),
        el('span', {class: 'badge ' + (a.status||'')}, a.status || '?'),
      ),
      el('div', {class: 'meta'},
        el('span', {class: 'depth-mark'}, 'depth ' + (a.depth||0)),
        el('span', null, (a.tokens_used||0).toLocaleString() + ' tok'),
        el('span', {class: 'id-tag'}, a.id.slice(-6)),
        a.parent_agent_id ? el('span', {class: 'id-tag'}, 'parent ' + a.parent_agent_id.slice(-6)) : null,
      ),
    ));
  }
  if (monitors.length) {
    const status = monitorStatus(monitors);
    const fallbackTs = task.updated_at || task.created_at;
    const latestTs = monitors.reduce((best, agent) => Math.max(best, agentLatestTs(agent, fallbackTs)), 0);
    body.append(el('div', {class: 'agent monitor-summary', 'data-status': status},
      el('div', {class: 'top'},
        el('span', {class: 'role'}, 'monitor checks'),
        el('span', {class: 'badge ' + status}, status),
      ),
      el('div', {class: 'meta'},
        el('span', {class: 'depth-mark'}, monitors.length + ' collapsed'),
        el('span', null, fmtRelative(latestTs || fallbackTs)),
        el('span', {class: 'id-tag'}, monitors.map(a => String(a.id || '').slice(-6)).filter(Boolean).slice(0, 3).join(', ')),
      ),
    ));
  }
  if (!agents.length) {
    body.append(el('div', {class: 'empty', style: 'padding: 24px; min-height: 0; flex: none'},
      el('div', {class: 'small'}, 'Waiting for first agent...'),
    ));
  }
  return body;
}

// Categorize event kinds into visual buckets for icons / colors
function eventKindClass(k) {
  if (k === 'tool_use') return 'k-tool';
  if (k === 'agent_output') return 'k-output';
  if (k === 'spawn_batch') return 'k-spawn-batch';
  if (k.startsWith('spawn_')) return 'k-spawn';
  if (k === 'agent_started' || k === 'task_started' || k === 'task_created') return 'k-start';
  if (k === 'task_done' || k === 'dispatch_complete' || k === 'lead_synthesis_done') return 'k-done';
  if (k.includes('error') || k === 'monitor_hard_stop' || k === 'spawn_denied') return 'k-error';
  if (k === 'monitor_advisory' || k === 'monitor_hardstop_downgraded' || k === 'escalate_request') return 'k-warn';
  if (k.includes('complete')) return 'k-complete';
  return 'k-system';
}

function summarizeEvent(kind, payload) {
  const out = {label: kind.replace(/_/g, ' '), text: ''};
  switch (kind) {
    case 'tool_use': {
      const name = payload.name || '?';
      const inp = payload.input || {};
      const target = inp.file_path || inp.path || inp.pattern
        || inp.command || inp.description || '';
      out.label = name;
      out.text = String(target).replace(/\n/g, ' ').slice(0, 200);
      break;
    }
    case 'agent_output': {
      const t = (payload.text || '').trim();
      out.text = t;
      out.label = 'output';
      break;
    }
    case 'spawn_approved':
      out.label = 'spawn approved';
      out.text = (payload.role || '') + (payload.depth != null ? '  depth ' + payload.depth : '');
      break;
    case 'spawn_request':
      out.label = 'spawn request';
      out.text = (payload.role || '') + (payload.task ? ' â€” ' + payload.task : '');
      break;
    case 'spawn_batch':
      out.label = 'spawn batch';
      out.text = 'concurrent: ' + (payload.roles || []).join(', ');
      break;
    case 'spawn_denied':
      out.label = 'spawn denied';
      out.text = (payload.requested_role || '') + ' â€” ' + (payload.reason || '');
      break;
    case 'agent_started':
      out.label = 'agent started';
      out.text = payload.role + (payload.depth != null ? '  d' + payload.depth : '');
      break;
    case 'dispatch_complete':
      out.label = 'dispatch complete';
      out.text = payload.decision || '';
      break;
    case 'task_done':
      out.label = 'task done';
      out.text = (payload.result || '').slice(0, 400);
      break;
    case 'monitor_healthy':
      out.label = 'monitor: healthy';
      out.text = payload.summary || '';
      break;
    case 'monitor_advisory':
      out.label = 'monitor advisory';
      out.text = (payload.concern || '') + ' â€” ' + (payload.recommendation || '');
      break;
    case 'monitor_hard_stop':
      out.label = 'monitor: HARD STOP';
      out.text = (payload.reason || '') + ' â€” ' + (payload.evidence || '');
      break;
    case 'task_created':
      out.label = 'task created';
      out.text = (payload.description || '').slice(0, 200);
      break;
    case 'task_started':
      out.label = 'task started';
      break;
    default:
      out.text = Object.keys(payload).length ? JSON.stringify(payload).slice(0, 240) : '';
  }
  return out;
}

function buildEvent(e) {
  let payload = {};
  try { payload = JSON.parse(e.payload || '{}'); } catch {}
  const kclass = eventKindClass(e.kind);
  const {label, text} = summarizeEvent(e.kind, payload);

  const node = el('div', {class: 'event ' + kclass},
    el('span', {class: 'ts'}, fmtTs(e.ts)),
    el('span', {class: 'icon'}),  // ::before sets the symbol
    el('div', {class: 'body-row'},
      el('span', {class: 'kind'}, label),
      e.agent_id ? el('span', {class: 'agent-tag'}, e.agent_id.slice(-6)) : null,
      text ? el('div', {class: 'text'}, text) : null,
    ),
  );

  if (kclass === 'k-output' && !state.showOutput) {
    node.style.display = 'none';
  }
  return node;
}

function buildResult(task) {
  if (!task.result) return null;
  return el('div', {class: 'result', id: 'result'},
    el('div', {class: 'head'},
      el('h2', null, 'Final result'),
    ),
    el('div', {class: 'body-text'}, task.result),
  );
}

async function submitTask() {
  const input = document.getElementById('task-input');
  const pdirInput = document.getElementById('project-dir');
  const forceWrap = document.getElementById('force-wrap');
  const forceCb = document.getElementById('force-cb');
  const autoCb = document.getElementById('autocommit-cb');
  const btn = document.getElementById('run-btn');
  const status = document.getElementById('run-status');
  const description = input.value.trim();
  const project_dir = pdirInput.value.trim();
  const force = !!forceCb.checked;
  const auto_commit = !!autoCb.checked;
  const engine = (document.getElementById('engine-sel') || {}).value || '';
  if (!description) {
    status.className = 'status err';
    status.textContent = 'empty';
    return;
  }
  btn.disabled = true;
  status.className = 'status';
  status.textContent = 'startingâ€¦';
  const before = new Set(state.knownTasks.map(t => t.id));
  try {
    const r = await fetch('/api/run', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({description, project_dir, force, auto_commit, engine}),
    });
    const j = await r.json();
    if (!j.ok) {
      status.className = 'status err';
      status.textContent = j.error || 'failed';
      // If blocked by safety, surface the override option.
      if (j.blocking) {
        forceWrap.style.display = 'inline-flex';
        forceCb.checked = false;
      }
      btn.disabled = false;
      return;
    }
    status.className = 'status ok';
    let msg = 'running (pid ' + j.pid + ')';
    if (j.safety && j.safety.kind === 'dirty') msg += ' â€” overrode dirty git';
    else if (j.safety && j.safety.kind === 'not_git') msg += ' â€” not a git repo';
    status.textContent = msg;
    input.value = '';
    forceWrap.style.display = 'none';
    forceCb.checked = false;
    state.autoSelectAfter = before;
  } catch (e) {
    status.className = 'status err';
    status.textContent = 'network error';
  } finally {
    btn.disabled = false;
  }
}

document.getElementById('run-btn').addEventListener('click', submitTask);
document.getElementById('task-input').addEventListener('keydown', (e) => {
  if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') {
    e.preventDefault();
    submitTask();
  }
});

const pdirInputEl = document.getElementById('project-dir');
const pdirWarn = document.getElementById('pdir-warn');
const autoWrapEl = document.getElementById('autocommit-wrap');
function refreshPdirUi() {
  const has = !!pdirInputEl.value.trim();
  pdirWarn.classList.toggle('show', has);
  autoWrapEl.style.display = has ? 'inline-flex' : 'none';
}
pdirInputEl.addEventListener('input', () => {
  refreshPdirUi();
  refreshIdeasLog();
});

let taskFilterTimer = null;
document.getElementById('task-search').addEventListener('input', (e) => {
  state.taskSearch = e.target.value.trim();
  clearTimeout(taskFilterTimer);
  taskFilterTimer = setTimeout(refreshTaskList, 150);
});
document.getElementById('task-status-filter').addEventListener('change', (e) => {
  state.taskStatus = e.target.value;
  refreshTaskList();
});

document.getElementById('use-repo-btn').addEventListener('click', async () => {
  try {
    const cfg = await fetchJSON('/api/config');
    pdirInputEl.value = cfg.repo_dir || '';
    refreshPdirUi();
    pdirInputEl.focus();
  } catch {}
});

document.getElementById('ideas-generate').addEventListener('click', async () => {
  const btn = document.getElementById('ideas-generate');
  const project_dir = document.getElementById('project-dir').value.trim();
  const engine = (document.getElementById('engine-sel') || {}).value || 'codex';
  btn.disabled = true;
  btn.textContent = 'Generating...';
  try {
    const r = await fetch('/api/ideas/generate', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({project_dir, engine}),
    });
    const j = await r.json();
    if (!j.ok) alert('Could not generate ideas: ' + (j.error || 'unknown'));
    else state.autoSelectAfter = new Set(state.knownTasks.map(t => t.id));
  } catch (e) {
    alert('network error');
  } finally {
    btn.disabled = false;
    btn.textContent = 'Generate ideas';
  }
  await refreshTaskList();
  await refreshIdeasLog();
});

// Autonomy controls
async function refreshAutonomy() {
  let s;
  try { s = await fetchJSON('/api/autonomy/status'); } catch { return; }
  const root = document.getElementById('autonomy');
  const stateText = document.getElementById('auto-state-text');
  const stat = document.getElementById('auto-stat');
  const startBtn = document.getElementById('auto-start');
  const stopBtn = document.getElementById('auto-stop');
  if (s.running) {
    root.classList.add('on');
    stateText.textContent = 'running';
    startBtn.disabled = true;
    stopBtn.disabled = false;
  } else {
    root.classList.remove('on');
    stateText.textContent = s.completed > 0 ? `idle (last run: ${s.completed} done)` : 'idle';
    startBtn.disabled = false;
    stopBtn.disabled = true;
  }
  let line = '';
  if (s.completed != null && s.max_iterations) {
    line += `${s.completed} / ${s.max_iterations} iterations`;
  }
  if (s.last_status) line += ` Â· last: ${s.last_status}`;
  if (s.last_task_id) line += ` Â· ${s.last_task_id.slice(-8)}`;
  if (s.last_error) {
    line += ` <span class="err">Â· ${escapeHtml(s.last_error).slice(0, 80)}</span>`;
  }
  stat.innerHTML = line;
}

function escapeHtml(s) {
  return String(s).replace(/[&<>"']/g, c =>
    ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'})[c]);
}

document.getElementById('auto-start').addEventListener('click', async () => {
  const project_dir = document.getElementById('project-dir').value.trim();
  if (!project_dir) {
    alert('Set a project_dir above before starting autonomy.');
    return;
  }
  const max_iterations = parseInt(document.getElementById('auto-iter').value, 10) || 5;
  const interval_seconds = parseInt(document.getElementById('auto-interval').value, 10) || 30;
  const auto_commit = !!document.getElementById('autocommit-cb').checked;
  const engine = (document.getElementById('engine-sel') || {}).value || '';
  try {
    const r = await fetch('/api/autonomy/start', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({project_dir, max_iterations, interval_seconds, auto_commit, engine}),
    });
    const j = await r.json();
    if (!j.ok) alert('Could not start: ' + (j.error || 'unknown'));
  } catch (e) { alert('network error'); }
  await refreshAutonomy();
});

document.getElementById('auto-stop').addEventListener('click', async () => {
  try {
    await fetch('/api/autonomy/stop', {method: 'POST'});
  } catch {}
  await refreshAutonomy();
});

async function tick() {
  await refreshTaskList();
  await refreshIdeasLog();
  await refreshRecentHighlights();
  await refreshAgentActivity();
  await refreshAutonomy();
  // If we just launched a task, auto-select it once it appears in the list.
  if (state.autoSelectAfter) {
    const newTask = state.knownTasks.find(t => !state.autoSelectAfter.has(t.id));
    if (newTask) {
      state.autoSelectAfter = null;
      selectTask(newTask.id);
      return;  // selectTask kicks the next render
    }
  }
  if (state.selected) await renderTask(false);
  state.pollHandle = setTimeout(tick, 1500);
}
tick();
</script>
</body>
</html>
"""


