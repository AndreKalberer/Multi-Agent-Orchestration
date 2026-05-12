"""SQLite read helpers for the dashboard HTTP layer."""
import json
import sqlite3
from pathlib import Path

# dashboard/store.py → parent is dashboard/, parent.parent is repo root.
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

