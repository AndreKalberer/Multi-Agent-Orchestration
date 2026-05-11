"""
Dashboard: a tiny stdlib-only HTTP viewer for the orchestrator's event log,
with a task launcher form at the top of the sidebar.

Run:
    py dashboard.py            # serves on http://localhost:8765/
    py dashboard.py --port 9000

The dashboard polls SQLite (logs/orchestrator.db) and renders the live
state of running and past tasks. New tasks can be submitted from the UI
(POST /api/run) — the server spawns run.py as a detached subprocess; the
new task appears in the polling cycle once it writes its first row.

Design notes:
- No external dependencies; only stdlib.
- /api/run spawns run.py in a separate process and returns immediately.
  The subprocess inherits the dashboard's env, so PYTHONUTF8 /
  WORKSPACE_ROOT / TOKEN_BUDGET / AGENT_SLOTS / MAX_DEPTH set when
  starting dashboard.py also apply to launched runs.
- The HTML page polls /api/tasks and /api/task/<id>/events?since=<ts>
  every ~1.5s. Events are appended to the on-screen log; agents and task
  header are re-rendered each tick. Cheap because SQLite supports
  concurrent readers (WAL mode is on, set by store.py).
"""
import argparse
import json
import os
import sqlite3
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse


DB_PATH = Path(__file__).parent / "logs" / "orchestrator.db"
IDEAS_FILENAME = Path("logs") / "ideas.md"


def _query(sql: str, params: tuple = ()) -> list[dict]:
    if not DB_PATH.exists():
        return []
    c = sqlite3.connect(DB_PATH, timeout=5.0)
    c.row_factory = sqlite3.Row
    try:
        rows = c.execute(sql, params).fetchall()
        return [dict(r) for r in rows]
    finally:
        c.close()


def list_tasks(status: str = "", q: str = "") -> list[dict]:
    where = []
    params: list[str] = []
    status = (status or "").strip().lower()
    q = (q or "").strip()
    if status == "active":
        where.append("status NOT IN ('done', 'killed', 'failed')")
    elif status == "terminal":
        where.append("status IN ('done', 'killed', 'failed')")
    elif status:
        where.append("status = ?")
        params.append(status)
    if q:
        like = f"%{q}%"
        where.append(
            "(description LIKE ? OR id LIKE ? OR dispatch_decision LIKE ? "
            "OR result LIKE ?)"
        )
        params.extend([like, like, like, like])
    where_sql = (" WHERE " + " AND ".join(where)) if where else ""
    return _query(
        """SELECT id, description, status, dispatch_decision, tokens_used,
                  token_budget, agent_slots_used, agent_slot_budget,
                  created_at, updated_at, result
           FROM tasks"""
        + where_sql
        + " ORDER BY created_at DESC LIMIT 200",
        tuple(params),
    )


def _idea_row(status: str, text: str, line: int) -> dict:
    return {
        "status": status,
        "text": text.strip(),
        "line": line,
    }


def get_ideas_log(project_dir: str = "") -> dict:
    base = Path(project_dir).expanduser() if project_dir else Path(__file__).parent
    path = base / IDEAS_FILENAME
    upcoming: list[dict] = []
    completed: list[dict] = []
    if path.exists():
        for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            s = line.strip().lstrip("\ufeff")
            if s.startswith("- [ ] "):
                upcoming.append(_idea_row("ahead", s[len("- [ ] "):], line_no))
            elif s.startswith("- [x] "):
                body = s[len("- [x] "):].strip()
                status = "done"
                text = body
                if body.startswith("[") and "]" in body:
                    status, text = body[1:].split("]", 1)
                    status = status.strip() or "done"
                    text = text.strip()
                completed.append(_idea_row(status, text, line_no))
    return {
        "path": str(path),
        "exists": path.exists(),
        "upcoming": upcoming[:20],
        "completed": completed[:20],
        "counts": {
            "upcoming": len(upcoming),
            "completed": len(completed),
        },
    }


def get_task_summary(task_id: str) -> dict:
    tasks = _query("SELECT * FROM tasks WHERE id = ?", (task_id,))
    if not tasks:
        return {}
    task = tasks[0]
    agents = _query(
        "SELECT * FROM agents WHERE task_id = ? ORDER BY created_at",
        (task_id,),
    )
    task["agents"] = agents
    # Pull project_dir out of the task_started event so the UI can show it
    started = _query(
        "SELECT payload FROM events WHERE task_id = ? AND kind = 'task_started' "
        "ORDER BY ts ASC LIMIT 1",
        (task_id,),
    )
    if started:
        try:
            payload = json.loads(started[0]["payload"] or "{}")
            task["project_dir"] = payload.get("project_dir")
        except json.JSONDecodeError:
            task["project_dir"] = None
    return task


def get_events(task_id: str, since: float = 0.0, limit: int = 500) -> list[dict]:
    return _query(
        """SELECT id, ts, agent_id, kind, payload FROM events
           WHERE task_id = ? AND ts > ?
           ORDER BY ts ASC, id ASC LIMIT ?""",
        (task_id, since, limit),
    )


def _git_safety_check(pd: Path) -> dict:
    """Return {'safe': bool, 'kind': 'clean'|'dirty'|'not_git', 'detail': str}.
    Blocks launches against a dirty git working tree by default — agents
    have full write access and could overwrite uncommitted work."""
    try:
        out = subprocess.run(
            ["git", "-C", str(pd), "status", "--porcelain"],
            capture_output=True, text=True, timeout=5,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return {"safe": True, "kind": "no_git",
                "detail": "git not available — proceeding without check"}
    if out.returncode != 0:
        return {"safe": True, "kind": "not_git",
                "detail": "directory is not a git repo — agents will write directly"}
    changes = (out.stdout or "").strip()
    if not changes:
        return {"safe": True, "kind": "clean", "detail": "git working tree clean"}
    n_lines = len(changes.splitlines())
    return {"safe": False, "kind": "dirty",
            "detail": f"{n_lines} file(s) with uncommitted changes — "
                      "commit/stash first, or override"}


# Rate limiter — process-level, in-memory. Prevents an unattended loop
# from blasting the orchestrator with too many simultaneous runs. The
# limits are deliberately generous for normal use and only bite under
# autonomy.
_LAUNCH_TIMES: list[float] = []
_LAUNCH_RATE_WINDOW_SEC = 60.0
_LAUNCH_RATE_MAX = 5  # max launches per window


# ============================================================================
# Autonomy driver loop. A single background thread that repeatedly fires
# self-direction tasks via launch_run and waits for each to complete before
# starting the next. State is in-memory; one loop at a time.
# ============================================================================
SCOUT_PROMPT = (
    "Use the Write tool to create the file logs/ideas.md (relative to the "
    "current working directory) containing a markdown checklist of 5 to 15 "
    "self-contained improvement task descriptions for this codebase. "
    "Format: one task per line, each line starting with exactly `- [ ] `. "
    "Each line must be a complete, standalone task (the agent who picks it "
    "up later won't see the rest of the file). Include the file path, what "
    "to change, and how to verify, all in one line. "
    "\n\n"
    "Cover ANY kind of improvement — mix sizes and types: bug fixes, "
    "missing tests, missing docstrings, refactors, new features, "
    "performance, observability, documentation, architecture. Don't "
    "restrict yourself to small issues. "
    "\n\n"
    "Method: first Read CONTEXT.md to understand the project state and "
    "what's already been tried. Then use Glob/Grep on the *.py files to "
    "find concrete opportunities. Then use Write to create logs/ideas.md "
    "with the checklist. Finally, run `wc -l logs/ideas.md` via Bash to "
    "confirm the file exists and report the line count."
)


def _read_ideas_queue(project_dir: str) -> list[str]:
    """Return list of unchecked ideas (without the `- [ ]` prefix)."""
    p = Path(project_dir) / "logs" / "ideas.md"
    if not p.exists():
        return []
    out = []
    for line in p.read_text(encoding="utf-8").splitlines():
        s = line.strip().lstrip("\ufeff")
        if s.startswith("- [ ] "):
            out.append(s[len("- [ ] "):].strip())
    return out


def _mark_idea_attempted(project_dir: str, task_text: str,
                         outcome: str) -> None:
    """Mark the first matching `- [ ]` line as attempted with outcome
    suffix. outcome is e.g. 'done', 'failed', 'reverted'."""
    p = Path(project_dir) / "logs" / "ideas.md"
    if not p.exists():
        return
    lines = p.read_text(encoding="utf-8").splitlines()
    target = "- [ ] " + task_text.strip()
    for i, line in enumerate(lines):
        if line.strip().lstrip("\ufeff") == target:
            lines[i] = f"- [x] [{outcome}] {task_text.strip()}"
            break
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")

_AUTONOMY_STATE: dict = {
    "running": False,
    "started_at": None,
    "completed": 0,
    "max_iterations": 0,
    "interval_seconds": 0,
    "last_task_id": None,
    "last_status": None,
    "last_error": None,
    "project_dir": None,
}
_AUTONOMY_LOCK = threading.Lock()
_AUTONOMY_STOP = threading.Event()


def _set_autonomy(**fields):
    with _AUTONOMY_LOCK:
        _AUTONOMY_STATE.update(fields)


def _wait_for_task_completion(most_recent_before: str | None,
                              max_wait_sec: int = 720) -> tuple[str | None, str | None]:
    """Wait for a NEW task (different id from most_recent_before) to appear
    and reach a terminal state. Returns (task_id, final_status) or
    (None, None) on stop / timeout."""
    new_tid = None
    appear_until = time.time() + 30
    while time.time() < appear_until:
        if _AUTONOMY_STOP.wait(timeout=2):
            return (None, None)
        tasks = list_tasks()
        if tasks and tasks[0]["id"] != most_recent_before:
            new_tid = tasks[0]["id"]
            break
    if not new_tid:
        return (None, None)
    terminal = ("done", "killed", "failed")
    end = time.time() + max_wait_sec
    while time.time() < end:
        if _AUTONOMY_STOP.wait(timeout=8):
            return (new_tid, None)
        conn = sqlite3.connect(DB_PATH, timeout=5.0)
        try:
            row = conn.execute(
                "SELECT status FROM tasks WHERE id = ?", (new_tid,)
            ).fetchone()
        finally:
            conn.close()
        if row and row[0] in terminal:
            return (new_tid, row[0])
    return (new_tid, "timeout")


def _autonomy_loop(project_dir: str, max_iter: int, interval_sec: int,
                   auto_commit: bool, engine: str = "") -> None:
    """Background thread: pull next task from the ideas queue, run it,
    mark attempted. Refill via the SCOUT when the queue is empty.
    `engine` is "claude" / "codex" / "" — when set, every spawned task
    runs on that engine via ORCHESTRATOR_ENGINE env var."""
    _set_autonomy(running=True, started_at=time.time(), completed=0,
                  max_iterations=max_iter, interval_seconds=interval_sec,
                  project_dir=project_dir, last_error=None,
                  last_task_id=None, last_status=None)
    _AUTONOMY_STOP.clear()

    try:
        while not _AUTONOMY_STOP.is_set():
            with _AUTONOMY_LOCK:
                if _AUTONOMY_STATE["completed"] >= max_iter:
                    break

            # Refill the queue if empty
            ideas = _read_ideas_queue(project_dir)
            if not ideas:
                _set_autonomy(last_status="scouting")
                existing = list_tasks()
                mrb = existing[0]["id"] if existing else None
                # Scout doesn't auto_commit (it writes to gitignored
                # logs/ideas.md and we don't want commit churn anyway).
                res = launch_run(SCOUT_PROMPT, project_dir=project_dir,
                                 force=False, auto_commit=False,
                                 engine=engine)
                if not res.get("ok"):
                    _set_autonomy(last_error=res.get("error", "scout launch failed"),
                                  last_status="scout_failed")
                    if _AUTONOMY_STOP.wait(timeout=30):
                        break
                    continue
                tid, status = _wait_for_task_completion(mrb)
                _set_autonomy(last_task_id=tid, last_status=f"scout:{status}")
                ideas = _read_ideas_queue(project_dir)
                if not ideas:
                    _set_autonomy(last_error="scout produced no ideas; stopping",
                                  last_status="empty_queue")
                    break  # nothing to do

            # Pop the next idea
            task_text = ideas[0]
            _set_autonomy(last_status="launching")

            existing = list_tasks()
            most_recent_before = existing[0]["id"] if existing else None
            res = launch_run(task_text, project_dir=project_dir,
                             force=False, auto_commit=auto_commit,
                             engine=engine)
            if not res.get("ok"):
                _set_autonomy(last_error=res.get("error", "launch failed"),
                              last_status="launch_failed")
                if _AUTONOMY_STOP.wait(timeout=30):
                    break
                continue

            new_tid, final_status = _wait_for_task_completion(most_recent_before)
            if new_tid is None:
                _set_autonomy(last_error="task never appeared in DB",
                              last_status="orphan?")
                continue

            _set_autonomy(last_task_id=new_tid)

            # Mark the idea attempted with the outcome label
            _mark_idea_attempted(project_dir, task_text, final_status or "timeout")

            with _AUTONOMY_LOCK:
                _AUTONOMY_STATE["completed"] += 1
                _AUTONOMY_STATE["last_status"] = final_status or "timeout"

            if _AUTONOMY_STOP.wait(timeout=interval_sec):
                break
    finally:
        _set_autonomy(running=False)


def launch_run(description: str, project_dir: str = "",
               force: bool = False, auto_commit: bool = False,
               engine: str = "") -> dict:
    """Spawn run.py as a detached subprocess. Returns immediately.
    The new task appears in /api/tasks once run.py writes its first row.
    If project_dir is given, it's passed as PROJECT_DIR env var so agents
    work in that real directory instead of an isolated sandbox."""
    import time as _time
    now = _time.time()
    # Drop times older than the window
    while _LAUNCH_TIMES and _LAUNCH_TIMES[0] < now - _LAUNCH_RATE_WINDOW_SEC:
        _LAUNCH_TIMES.pop(0)
    if len(_LAUNCH_TIMES) >= _LAUNCH_RATE_MAX:
        wait = int(_LAUNCH_RATE_WINDOW_SEC - (now - _LAUNCH_TIMES[0]))
        return {"ok": False, "error": f"rate-limited: max "
                f"{_LAUNCH_RATE_MAX} launches per "
                f"{int(_LAUNCH_RATE_WINDOW_SEC)}s. Try again in {wait}s."}

    repo_dir = Path(__file__).parent
    run_py = repo_dir / "run.py"
    if not run_py.exists():
        return {"ok": False, "error": f"run.py not found at {run_py}"}

    env = os.environ.copy()
    env.setdefault("PYTHONUTF8", "1")
    safety = None
    if project_dir:
        pd = Path(project_dir).expanduser().resolve()
        if not pd.is_dir():
            return {"ok": False, "error": f"project_dir does not exist: {pd}"}
        safety = _git_safety_check(pd)
        if not safety["safe"] and not force:
            return {"ok": False, "error": safety["detail"],
                    "kind": safety["kind"], "blocking": True}
        env["PROJECT_DIR"] = str(pd)
        env["WORKTREE_ROOT"] = os.environ.get(
            "WORKTREE_ROOT", str(pd / "logs" / "worktrees"))
    else:
        env.pop("PROJECT_DIR", None)  # don't leak from server's own env
        env.pop("WORKTREE_ROOT", None)
    if auto_commit and project_dir:
        env["AUTO_COMMIT"] = "1"
    else:
        env.pop("AUTO_COMMIT", None)
    eng = (engine or "").strip().lower()
    if eng in ("claude", "codex"):
        env["ORCHESTRATOR_ENGINE"] = eng
    # If engine is unset, INHERIT whatever's in the dashboard's own env
    # (so a dashboard launched with ORCHESTRATOR_ENGINE=codex propagates
    # codex as the default to all spawned tasks). Don't pop.

    # Capture subprocess stderr to a per-launch log file so silent crashes
    # leave a forensic trail. Stdout is still DEVNULL'd (we don't need
    # the streamed output — everything important is in SQLite). Logs
    # are written to logs/launches/run-<timestamp>.err and rotated by
    # virtue of new filenames; manual cleanup if they pile up.
    log_dir = repo_dir / "logs" / "launches"
    log_dir.mkdir(parents=True, exist_ok=True)
    err_path = log_dir / f"run-{int(now)}.err"
    err_log = open(err_path, "wb")
    popen_kwargs = dict(
        cwd=repo_dir,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=err_log,
        stdin=subprocess.DEVNULL,
    )
    # Run silently in its own process group so it survives Ctrl+C in the
    # dashboard. CREATE_NO_WINDOW keeps Windows from popping a console.
    if os.name == "nt":
        popen_kwargs["creationflags"] = (
            subprocess.CREATE_NEW_PROCESS_GROUP
            | subprocess.CREATE_NO_WINDOW
        )
    else:
        popen_kwargs["start_new_session"] = True

    proc = subprocess.Popen(
        [sys.executable, str(run_py), description], **popen_kwargs
    )
    # The child has duplicated the stderr handle; the parent's copy is
    # safe to close. Prevents a file-handle leak in the dashboard.
    err_log.close()
    _LAUNCH_TIMES.append(now)
    out = {"ok": True, "pid": proc.pid, "stderr_log": str(err_path)}
    if safety:
        out["safety"] = safety
    return out


# ============================================================================
# HTML — embedded so this is one self-contained file
# ============================================================================

INDEX_HTML = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>orchestrator — viewer</title>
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
  .event.k-tool .icon::before { content: "⚙"; }
  .event.k-tool .kind { color: var(--fg); font-weight: 500; }
  .event.k-tool .target { color: var(--fg-mid); font-family: var(--mono); font-size: 11px; margin-left: 8px; }
  .event.k-spawn .icon, .event.k-spawn .kind { color: var(--accent); }
  .event.k-spawn .icon::before { content: "↳"; }
  .event.k-spawn-batch .icon::before { content: "⇉"; }
  .event.k-output .icon::before { content: "·"; }
  .event.k-complete .icon { color: var(--ok); }
  .event.k-complete .icon::before { content: "✓"; }
  .event.k-error { border-left-color: var(--err); }
  .event.k-error .icon, .event.k-error .kind { color: var(--err); }
  .event.k-error .icon::before { content: "✗"; }
  .event.k-warn { border-left-color: var(--warn); }
  .event.k-warn .icon, .event.k-warn .kind { color: var(--warn); }
  .event.k-warn .icon::before { content: "!"; }
  .event.k-system .icon::before { content: "○"; }
  .event.k-done { border-left-color: var(--ok); }
  .event.k-done .icon, .event.k-done .kind { color: var(--ok); }
  .event.k-done .icon::before { content: "●"; }
  .event.k-start .icon { color: var(--accent); }
  .event.k-start .icon::before { content: "▸"; }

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
</style>
</head>
<body>
<header>
  <span class="brand"><span class="dot"></span>orchestrator</span>
  <span class="page-title">Self-improvement console</span>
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
      <div class="warn" id="pdir-warn">⚠ agents will have full Edit / Write / Bash access in this directory</div>
      <label class="toggle" id="autocommit-wrap" style="display:none; margin-top: 6px;">
        <input type="checkbox" id="autocommit-cb">
        auto-commit on verifier PASS
      </label>
      <div class="row">
        <button id="run-btn" type="button">Run</button>
        <label class="toggle" title="Override every role's engine for this run. Equivalent reasoning tier (opus↔max, sonnet↔high, haiku↔low) is applied automatically.">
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
        <span class="hint">⌘/ctrl + enter</span>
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

function renderAgentActivity(tasks) {
  const groups = document.getElementById('activity-groups');
  const counts = document.getElementById('activity-counts');
  groups.innerHTML = '';
  let agentCount = 0;
  const visibleTasks = tasks.filter(t => (t.agents || []).length);
  for (const task of visibleTasks) {
    const agents = task.agents || [];
    agentCount += agents.length;
    const box = el('div', {class: 'activity-task'});
    box.append(el('div', {
      class: 'activity-task-head',
      title: task.description || task.id,
      onclick: () => selectTask(task.id),
    },
      el('div', {class: 'activity-task-title'}, task.description || '(no description)'),
      el('span', {class: 'badge ' + safeClass(task.status)}, task.status || '?'),
    ));
    for (const a of agents) {
      const status = safeClass(a.status || 'unknown');
      const ageTs = a.last_heartbeat || a.created_at || task.updated_at || task.created_at;
      box.append(el('div', {class: 'activity-agent'},
        el('span', {class: 'state-dot ' + status, title: a.status || 'unknown'}),
        el('div', {class: 'activity-main'},
          el('span', {class: 'activity-role', title: a.role || 'agent'}, a.role || 'agent'),
          el('span', {class: 'activity-meta'}, 'd' + (a.depth || 0)),
          el('span', {class: 'activity-meta'}, fmtRelative(ageTs)),
        ),
        el('span', {class: 'activity-status'}, a.status || '?'),
      ));
    }
    groups.append(box);
  }
  counts.textContent = agentCount
    ? `${agentCount} agent${agentCount === 1 ? '' : 's'} / ${visibleTasks.length} task${visibleTasks.length === 1 ? '' : 's'}`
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
    el('span', {class: 'badge ' + (task.status||'')}, task.status || '—'),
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
      el('span', null, '📁 project_dir: '),
      el('span', {style: 'color: var(--fg-mid)'}, task.project_dir),
    ));
  }
  return wrap;
}

function buildAgentsBody(task) {
  const body = el('div', {id: 'agents-body'});
  const agents = task.agents || [];
  const ac = document.getElementById('agents-count');
  if (ac) ac.textContent = agents.length || '';
  for (const a of agents) {
    body.append(el('div', {class: 'agent', 'data-status': a.status || ''},
      el('div', {class: 'top'},
        el('span', {class: 'role'}, a.role),
        el('span', {class: 'badge ' + (a.status||'')}, a.status || '?'),
      ),
      el('div', {class: 'meta'},
        el('span', {class: 'depth-mark'}, 'depth ' + (a.depth||0)),
        el('span', null, (a.tokens_used||0).toLocaleString() + ' tok'),
        el('span', {class: 'id-tag'}, a.id.slice(-6)),
        a.parent_agent_id ? el('span', {class: 'id-tag'}, '← ' + a.parent_agent_id.slice(-6)) : null,
      ),
    ));
  }
  if (!agents.length) {
    body.append(el('div', {class: 'empty', style: 'padding: 24px; min-height: 0; flex: none'},
      el('div', {class: 'small'}, 'Waiting for first agent…'),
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
      out.text = (payload.role || '') + (payload.task ? ' — ' + payload.task : '');
      break;
    case 'spawn_batch':
      out.label = 'spawn batch';
      out.text = 'concurrent: ' + (payload.roles || []).join(', ');
      break;
    case 'spawn_denied':
      out.label = 'spawn denied';
      out.text = (payload.requested_role || '') + ' — ' + (payload.reason || '');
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
      out.text = (payload.concern || '') + ' — ' + (payload.recommendation || '');
      break;
    case 'monitor_hard_stop':
      out.label = 'monitor: HARD STOP';
      out.text = (payload.reason || '') + ' — ' + (payload.evidence || '');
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
  status.textContent = 'starting…';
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
    if (j.safety && j.safety.kind === 'dirty') msg += ' — overrode dirty git';
    else if (j.safety && j.safety.kind === 'not_git') msg += ' — not a git repo';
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
  if (s.last_status) line += ` · last: ${s.last_status}`;
  if (s.last_task_id) line += ` · ${s.last_task_id.slice(-8)}`;
  if (s.last_error) {
    line += ` <span class="err">· ${escapeHtml(s.last_error).slice(0, 80)}</span>`;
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


# ============================================================================
# HTTP handler
# ============================================================================

class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        # Quieter: skip per-request console logging
        pass

    def _send(self, status: int, body: bytes, ctype: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _send_json(self, obj) -> None:
        body = json.dumps(obj, default=str).encode("utf-8")
        self._send(200, body, "application/json; charset=utf-8")

    def _send_html(self, html: str) -> None:
        self._send(200, html.encode("utf-8"), "text/html; charset=utf-8")

    def _send_404(self) -> None:
        self._send(404, b"not found\n", "text/plain; charset=utf-8")

    def do_GET(self) -> None:
        url = urlparse(self.path)
        path = url.path
        qs = parse_qs(url.query)

        if path in ("/", "/index.html"):
            self._send_html(INDEX_HTML)
            return

        if path == "/api/config":
            self._send_json({
                "repo_dir": str(Path(__file__).resolve().parent),
            })
            return

        if path == "/api/autonomy/status":
            with _AUTONOMY_LOCK:
                self._send_json(dict(_AUTONOMY_STATE))
            return

        if path == "/api/ideas":
            project_dir = qs.get("project_dir", [""])[0]
            if not project_dir:
                with _AUTONOMY_LOCK:
                    project_dir = _AUTONOMY_STATE.get("project_dir") or ""
            self._send_json(get_ideas_log(project_dir=project_dir))
            return

        if path == "/api/tasks":
            status = qs.get("status", [""])[0]
            q = qs.get("q", [""])[0]
            self._send_json(list_tasks(status=status, q=q))
            return

        if path.startswith("/api/task/"):
            rest = path[len("/api/task/"):]
            if "/events" in rest:
                task_id, _ = rest.split("/events", 1)
                since = float(qs.get("since", ["0"])[0] or 0)
                self._send_json(get_events(task_id, since=since))
                return
            task_id = rest.rstrip("/")
            self._send_json(get_task_summary(task_id))
            return

        self._send_404()

    def do_POST(self) -> None:
        url = urlparse(self.path)
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        try:
            body = json.loads(raw.decode("utf-8") or "{}")
        except json.JSONDecodeError:
            self._send(400, b'{"error":"invalid json"}',
                       "application/json; charset=utf-8")
            return

        if url.path == "/api/autonomy/start":
            with _AUTONOMY_LOCK:
                if _AUTONOMY_STATE["running"]:
                    self._send_json({"ok": False,
                                     "error": "autonomy loop already running"})
                    return
            project_dir = (body.get("project_dir") or "").strip()
            if not project_dir:
                self._send_json({"ok": False,
                                 "error": "project_dir required for autonomy"})
                return
            if not Path(project_dir).expanduser().resolve().is_dir():
                self._send_json({"ok": False,
                                 "error": f"project_dir does not exist: {project_dir}"})
                return
            try:
                max_iter = max(1, min(50, int(body.get("max_iterations", 5))))
                interval_sec = max(10, min(600, int(body.get("interval_seconds", 30))))
            except (TypeError, ValueError):
                self._send_json({"ok": False,
                                 "error": "max_iterations and interval_seconds must be integers"})
                return
            auto_commit = bool(body.get("auto_commit", False))
            engine = (body.get("engine") or "").strip()
            t = threading.Thread(
                target=_autonomy_loop,
                args=(project_dir, max_iter, interval_sec, auto_commit, engine),
                daemon=True,
                name="autonomy-loop",
            )
            t.start()
            self._send_json({"ok": True, "max_iterations": max_iter,
                             "interval_seconds": interval_sec,
                             "auto_commit": auto_commit,
                             "engine": engine or "(per-role default)"})
            return

        if url.path == "/api/autonomy/stop":
            _AUTONOMY_STOP.set()
            self._send_json({"ok": True})
            return

        if url.path != "/api/run":
            self._send_404()
            return

        description = (body.get("description") or "").strip()
        if not description:
            self._send(400, b'{"error":"description required"}',
                       "application/json; charset=utf-8")
            return

        project_dir = (body.get("project_dir") or "").strip()
        force = bool(body.get("force"))
        auto_commit = bool(body.get("auto_commit"))
        engine = (body.get("engine") or "").strip()
        self._send_json(launch_run(description, project_dir=project_dir,
                                   force=force, auto_commit=auto_commit,
                                   engine=engine))


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8765)
    args = p.parse_args()

    if not DB_PATH.exists():
        print(f"note: {DB_PATH} does not exist yet — run a task first via run.py")

    httpd = ThreadingHTTPServer((args.host, args.port), Handler)
    url = f"http://{args.host}:{args.port}/"
    print(f"orchestrator viewer → {url}")
    print("ctrl-c to stop")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped")
    finally:
        httpd.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
