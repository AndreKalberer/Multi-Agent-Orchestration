"""SQLite read helpers for the dashboard HTTP layer."""
import json
import sqlite3
import time
from pathlib import Path

# dashboard/store.py parent is dashboard/, parent.parent is repo root.
# The SQLite database lives at <repo_root>/logs/orchestrator.db, written by
# store.py (root module) and read by everything in the dashboard package.
_REPO_ROOT = Path(__file__).parent.parent
DB_PATH = _REPO_ROOT / "logs" / "orchestrator.db"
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
        """SELECT id, description, status, dispatch_decision, complexity_score,
                  initial_complexity, tokens_used, token_budget,
                  agent_slots_used, agent_slot_budget, created_at, updated_at, result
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
    base = Path(project_dir).expanduser() if project_dir else _REPO_ROOT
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


def get_dashboard_summary() -> dict:
    """Return aggregate read-model data for the multi-view dashboard."""
    tasks = _query(
        """SELECT id, description, status, dispatch_decision, complexity_score,
                  initial_complexity, tokens_used, token_budget,
                  agent_slots_used, agent_slot_budget, created_at, updated_at, result
           FROM tasks
           ORDER BY created_at DESC LIMIT 500"""
    )
    agents = _query(
        """SELECT id, task_id, parent_agent_id, role, depth, status, tokens_used,
                  last_heartbeat, created_at, finished_at
           FROM agents
           ORDER BY created_at ASC LIMIT 1000"""
    )
    recent_events = _query(
        """SELECT e.id, e.ts, e.task_id, e.agent_id, e.kind, e.payload,
                  t.description AS task_description
           FROM events e
           LEFT JOIN tasks t ON t.id = e.task_id
           ORDER BY e.ts DESC, e.id DESC LIMIT 80"""
    )

    terminal = {"done", "failed", "killed"}
    status_counts: dict[str, int] = {}
    for task in tasks:
        status = task.get("status") or "unknown"
        status_counts[status] = status_counts.get(status, 0) + 1

    done = status_counts.get("done", 0)
    failed = status_counts.get("failed", 0)
    killed = status_counts.get("killed", 0)
    terminal_total = done + failed + killed
    active_tasks = [t for t in tasks if (t.get("status") or "") not in terminal]
    active_agents = [
        a for a in agents
        if (a.get("status") or "") not in {"done", "failed", "killed"}
    ]

    agents_by_task: dict[str, list[dict]] = {}
    for agent in agents:
        agents_by_task.setdefault(agent.get("task_id") or "", []).append(agent)

    enriched_active = []
    for task in active_tasks[:12]:
        row = dict(task)
        row["agents"] = agents_by_task.get(task["id"], [])
        enriched_active.append(row)

    agent_status_counts: dict[str, int] = {}
    for agent in agents:
        status = agent.get("status") or "unknown"
        agent_status_counts[status] = agent_status_counts.get(status, 0) + 1

    trend = _build_task_trend(tasks)
    return {
        "counts": {
            "total_tasks": len(tasks),
            "running_tasks": len(active_tasks),
            "completed_tasks": done,
            "blocked_tasks": failed + killed,
            "active_agents": len(active_agents),
            "success_rate": round((done / terminal_total) * 100, 1)
            if terminal_total else 0.0,
            "tokens_used": sum(int(t.get("tokens_used") or 0) for t in tasks),
        },
        "status_counts": status_counts,
        "agent_status_counts": agent_status_counts,
        "recent_tasks": tasks[:30],
        "active_tasks": enriched_active,
        "recent_events": list(reversed(recent_events)),
        "trend": trend,
    }


def _build_task_trend(tasks: list[dict], days: int = 7) -> list[dict]:
    now = time.time()
    today = time.localtime(now)
    midnight = time.mktime((
        today.tm_year, today.tm_mon, today.tm_mday, 0, 0, 0,
        today.tm_wday, today.tm_yday, today.tm_isdst,
    ))
    buckets = []
    by_key: dict[str, dict] = {}
    for offset in range(days - 1, -1, -1):
        ts = midnight - (offset * 86400)
        label = time.strftime("%a", time.localtime(ts))
        key = time.strftime("%Y-%m-%d", time.localtime(ts))
        row = {"date": key, "label": label, "completed": 0, "failed": 0}
        buckets.append(row)
        by_key[key] = row

    for task in tasks:
        status = task.get("status")
        if status not in {"done", "failed", "killed"}:
            continue
        ts = float(task.get("updated_at") or task.get("created_at") or 0)
        key = time.strftime("%Y-%m-%d", time.localtime(ts))
        row = by_key.get(key)
        if not row:
            continue
        if status == "done":
            row["completed"] += 1
        else:
            row["failed"] += 1
    return buckets

