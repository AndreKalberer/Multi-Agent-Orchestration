"""
Persistent store: tasks, agents, events, budgets.

Append-only event log is the source of truth for *persisted* run history —
the dashboard and any post-hoc analysis read from this. Agents and tasks
are summary tables maintained for fast lookup.

What the event log is NOT the source of truth for:
  - In-memory orchestration state (the Coordinator's `_active_agents`,
    `_advisories`, `_accounted_tokens`, `_complexity_redispatched`).
    These live only in process memory; a Coordinator crash loses them
    and the orchestrator has no auto-resume today.
Durability nuance: writes are atomic at the row level via SQL UPDATE and
durable up to the last fsync. With `synchronous=NORMAL`, the most recent
commit may be lost on a hard crash. Acceptable for a personal tool; worth
revisiting if this ever runs as a real service.
"""
import sqlite3
import json
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Optional

from user_config import default_db_path

# Resolved at import time. Tests patch this directly; production code
# should read it lazily via `DB_PATH` rather than capturing at import.
DB_PATH = default_db_path()

SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks (
    id TEXT PRIMARY KEY,
    parent_task_id TEXT,
    description TEXT NOT NULL,
    status TEXT NOT NULL,           -- pending | dispatching | running | done | failed | killed
    complexity_score REAL,
    initial_complexity REAL,
    topology TEXT,                  -- JSON: dispatcher's plan (roles, lead, fast_path)
    dispatch_decision TEXT,         -- "fast_path" | "single_agent" | "team"
    token_budget INTEGER NOT NULL,
    tokens_used INTEGER DEFAULT 0,
    agent_slot_budget INTEGER NOT NULL,
    agent_slots_used INTEGER DEFAULT 0,
    max_depth INTEGER NOT NULL,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    result TEXT
);

CREATE TABLE IF NOT EXISTS agents (
    id TEXT PRIMARY KEY,
    task_id TEXT NOT NULL,
    parent_agent_id TEXT,
    role TEXT NOT NULL,
    depth INTEGER NOT NULL,
    status TEXT NOT NULL,           -- spawning | running | waiting | done | failed | killed
    pid INTEGER,
    workdir TEXT,
    tokens_used INTEGER DEFAULT 0,
    last_heartbeat REAL,
    created_at REAL NOT NULL,
    finished_at REAL,
    FOREIGN KEY (task_id) REFERENCES tasks(id)
);

CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    task_id TEXT,
    agent_id TEXT,
    kind TEXT NOT NULL,             -- spawn_request | spawn_approved | spawn_denied |
                                    -- agent_started | agent_output | agent_done |
                                    -- complexity_check | budget_warning | error | task_done
    payload TEXT NOT NULL           -- JSON
);

CREATE INDEX IF NOT EXISTS idx_events_task ON events(task_id, ts);
CREATE INDEX IF NOT EXISTS idx_events_agent ON events(agent_id, ts);
CREATE INDEX IF NOT EXISTS idx_agents_task ON agents(task_id);

-- Schema versioning: every migration registers a version row.
-- Highest applied version is what the running code expects.
CREATE TABLE IF NOT EXISTS schema_version (
    version INTEGER PRIMARY KEY,
    applied_at REAL NOT NULL,
    note TEXT
);
"""


# Forward-only migrations. Each entry is (version, description, sql).
# Version 1 is the initial schema (already in SCHEMA above); listed here
# only so `init_db` can record that it's been applied. Add new entries
# at the bottom — never edit an existing one in place.
MIGRATIONS: list[tuple[int, str, str]] = [
    (1, "initial schema (tasks, agents, events, schema_version)", ""),
    (2, "projects table + tasks.project_id (Phase 3c)", """
        CREATE TABLE IF NOT EXISTS projects (
            id TEXT PRIMARY KEY,
            path TEXT NOT NULL UNIQUE,        -- absolute filesystem path
            label TEXT NOT NULL,              -- human-readable name
            default_engine TEXT,              -- 'claude' | 'codex' | '' (per-role)
            default_token_budget INTEGER,     -- override for this project
            default_auto_commit INTEGER NOT NULL DEFAULT 0,  -- 0 or 1
            created_at REAL NOT NULL,
            updated_at REAL NOT NULL
        );
        ALTER TABLE tasks ADD COLUMN project_id TEXT;
        CREATE INDEX IF NOT EXISTS idx_tasks_project ON tasks(project_id);
    """),
    (3, "schedules table (Phase 3f)", """
        CREATE TABLE IF NOT EXISTS schedules (
            id TEXT PRIMARY KEY,
            project_id TEXT,
            description TEXT NOT NULL,        -- task prompt to fire
            engine TEXT,                      -- '' / 'claude' / 'codex'
            auto_commit INTEGER NOT NULL DEFAULT 0,
            interval_seconds INTEGER NOT NULL DEFAULT 0,  -- 0 = one-shot
            enabled INTEGER NOT NULL DEFAULT 1,
            next_fire_at REAL NOT NULL,
            last_fired_at REAL,
            last_task_id TEXT,
            created_at REAL NOT NULL,
            updated_at REAL NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_schedules_due
            ON schedules(enabled, next_fire_at);
    """),
]


@contextmanager
def conn():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(DB_PATH, timeout=10.0)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("PRAGMA synchronous=NORMAL")
    try:
        yield c
        c.commit()
    finally:
        c.close()


def _applied_versions(c: sqlite3.Connection) -> set[int]:
    rows = c.execute(
        "SELECT version FROM schema_version").fetchall()
    return {r["version"] for r in rows}


def _apply_migrations(c: sqlite3.Connection) -> list[int]:
    """Apply any MIGRATIONS not yet recorded in schema_version. Returns
    the list of versions newly applied. Forward-only — never re-runs
    or rolls back a recorded migration."""
    applied = _applied_versions(c)
    newly_applied: list[int] = []
    for version, note, sql in MIGRATIONS:
        if version in applied:
            continue
        if sql:
            c.executescript(sql)
        c.execute(
            "INSERT INTO schema_version (version, applied_at, note) "
            "VALUES (?, ?, ?)",
            (version, time.time(), note),
        )
        newly_applied.append(version)
    return newly_applied


def init_db() -> None:
    """Create the schema (CREATE TABLE IF NOT EXISTS — idempotent) and
    apply any pending forward-only migrations. Safe to call on every
    startup."""
    with conn() as c:
        c.executescript(SCHEMA)
        _apply_migrations(c)


def get_schema_version() -> int:
    """Highest schema version recorded in the DB. Returns 0 if the DB
    doesn't have a schema_version table yet (i.e. pre-init)."""
    with conn() as c:
        try:
            row = c.execute(
                "SELECT MAX(version) AS v FROM schema_version"
            ).fetchone()
        except sqlite3.OperationalError:
            return 0
        return int(row["v"] or 0)


def reconstruct_task_partial_output(task_id: str) -> str:
    """Phase 4d: walk the event log for `task_id` and reconstruct the
    best partial-output text we can. Used when marking a stale task
    abandoned, and again when the user runs `orchestrator resume
    <task_id>` to seed the resumed run.

    Searches in priority order:
      1. The final answer if there was a `task_done` event.
      2. Any synthesized lead output (`lead_synthesis_done`).
      3. Per-agent `child_completed.result_preview` payloads.
      4. `escalate_request` payloads — at least the user knows the
         agent flagged the work as too big.
    """
    with conn() as c:
        rows = c.execute(
            "SELECT ts, kind, payload FROM events "
            "WHERE task_id = ? ORDER BY ts ASC",
            (task_id,),
        ).fetchall()
    pieces: list[str] = []
    for r in rows:
        try:
            payload = json.loads(r["payload"]) if r["payload"] else {}
        except json.JSONDecodeError:
            payload = {}
        kind = r["kind"]
        if kind == "task_done":
            return payload.get("result") or ""
        if kind == "lead_synthesis_done":
            preview = payload.get("result_preview")
            if preview:
                pieces.append(f"[lead synthesis] {preview}")
        elif kind == "child_completed":
            preview = payload.get("result_preview")
            if preview:
                cid = (payload.get("child_agent_id") or "")[-6:]
                pieces.append(f"[child {cid}] {preview}")
        elif kind == "escalate_request":
            reason = payload.get("reason") or ""
            pieces.append(f"[escalate] {reason}")
    return "\n\n".join(pieces) if pieces else ""


def mark_stale_running_tasks_abandoned(
    stale_threshold_seconds: float = 600.0,
) -> list[str]:
    """Recovery skeleton for the in-memory-state-loss gap.

    On a fresh Coordinator startup, any task left in 'running' or
    'dispatching' status whose row hasn't been touched in
    `stale_threshold_seconds` is from a previous process that crashed.
    The new coordinator can't resume that run (in-memory state is gone)
    so the honest thing to do is mark it 'abandoned' so the dashboard
    stops showing it as live.

    Phase 4d enhancement: walk the event log and embed whatever
    partial output we have so `orchestrator resume <id>` can pick up
    where the dead process left off, and the dashboard shows
    something more useful than a generic abandonment marker.

    The threshold guards against false abandonment when another
    coordinator IS actively running — a live task touches its row at
    least every monitor tick (default 90s), so 10 minutes of inactivity
    is a confident "no heartbeat" signal.

    Returns the list of abandoned task IDs (empty if nothing was stale).
    """
    cutoff = time.time() - stale_threshold_seconds
    now = time.time()
    abandoned: list[str] = []
    with conn() as c:
        rows = c.execute(
            "SELECT id FROM tasks WHERE status IN ('running', 'dispatching') "
            "AND updated_at < ?",
            (cutoff,),
        ).fetchall()
        ids = [r["id"] for r in rows]
    # Reconstruct partial output OUTSIDE the open write connection so
    # the read query doesn't deadlock against the same WAL writer.
    partials = {tid: reconstruct_task_partial_output(tid) for tid in ids}
    with conn() as c:
        for tid in ids:
            partial = partials.get(tid) or ""
            abandoned.append(tid)
            note = (
                "\n[abandoned: prior coordinator process did not finish "
                "this task and we have no way to resume it]"
            )
            if partial:
                note += (
                    "\n\n--- recovered partial output ---\n"
                    + partial
                    + "\n--- end ---\n"
                    + "Run `orchestrator resume " + tid
                    + "` to re-dispatch from this state."
                )
            c.execute(
                "UPDATE tasks SET status = 'abandoned', updated_at = ?, "
                "result = COALESCE(result, '') || ? WHERE id = ?",
                (now, note, tid),
            )
            c.execute(
                "UPDATE agents SET status = 'abandoned', finished_at = ? "
                "WHERE task_id = ? AND status IN ('running', 'spawning')",
                (now, tid),
            )
            c.execute(
                "INSERT INTO events (ts, task_id, kind, payload) "
                "VALUES (?, ?, ?, ?)",
                (now, tid, "task_abandoned_at_startup",
                 json.dumps({
                     "reason": "no row updates in "
                               f"{int(stale_threshold_seconds)}s",
                     "recovered_by": "store.mark_stale_running_tasks_abandoned",
                 })),
            )
    return abandoned


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:10]}"


def create_task(
    description: str,
    token_budget: int,
    agent_slot_budget: int,
    max_depth: int,
    parent_task_id: Optional[str] = None,
    project_id: Optional[str] = None,
) -> str:
    tid = new_id("task")
    now = time.time()
    with conn() as c:
        c.execute(
            """INSERT INTO tasks (id, parent_task_id, project_id, description,
               status, token_budget, agent_slot_budget, max_depth,
               created_at, updated_at)
               VALUES (?, ?, ?, ?, 'pending', ?, ?, ?, ?, ?)""",
            (tid, parent_task_id, project_id, description, token_budget,
             agent_slot_budget, max_depth, now, now),
        )
    log_event("task_created", task_id=tid,
              payload={"description": description,
                       "token_budget": token_budget,
                       "agent_slot_budget": agent_slot_budget,
                       "project_id": project_id})
    return tid


def update_task(task_id: str, **fields: Any) -> None:
    if not fields:
        return
    fields["updated_at"] = time.time()
    cols = ", ".join(f"{k} = ?" for k in fields)
    with conn() as c:
        c.execute(f"UPDATE tasks SET {cols} WHERE id = ?",
                  (*fields.values(), task_id))


def get_task(task_id: str) -> Optional[dict]:
    with conn() as c:
        row = c.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        return dict(row) if row else None


def increment_task_tokens(task_id: str, delta: int) -> None:
    """Atomic read-modify-write on tasks.tokens_used.

    The previous flow (get_task -> update_task) lost deltas under
    asyncio.gather (SPAWN_BATCH) because two coroutines could read the
    same baseline before either wrote. Doing the addition in SQL
    serializes it inside the per-connection write lock."""
    with conn() as c:
        c.execute(
            "UPDATE tasks SET tokens_used = tokens_used + ?, updated_at = ? "
            "WHERE id = ?",
            (delta, time.time(), task_id),
        )


def create_agent(
    task_id: str,
    role: str,
    depth: int,
    parent_agent_id: Optional[str] = None,
    workdir: Optional[str] = None,
) -> str:
    aid = new_id("agent")
    now = time.time()
    with conn() as c:
        c.execute(
            """INSERT INTO agents (id, task_id, parent_agent_id, role, depth,
               status, workdir, last_heartbeat, created_at)
               VALUES (?, ?, ?, ?, ?, 'spawning', ?, ?, ?)""",
            (aid, task_id, parent_agent_id, role, depth, workdir, now, now),
        )
        c.execute(
            "UPDATE tasks SET agent_slots_used = agent_slots_used + 1 WHERE id = ?",
            (task_id,),
        )
    return aid


def update_agent(agent_id: str, **fields: Any) -> None:
    if not fields:
        return
    cols = ", ".join(f"{k} = ?" for k in fields)
    with conn() as c:
        c.execute(f"UPDATE agents SET {cols} WHERE id = ?",
                  (*fields.values(), agent_id))


def get_agent(agent_id: str) -> Optional[dict]:
    with conn() as c:
        row = c.execute("SELECT * FROM agents WHERE id = ?", (agent_id,)).fetchone()
        return dict(row) if row else None


def list_agents_for_task(task_id: str) -> list[dict]:
    with conn() as c:
        rows = c.execute(
            "SELECT * FROM agents WHERE task_id = ? ORDER BY created_at",
            (task_id,),
        ).fetchall()
        return [dict(r) for r in rows]


def log_event(
    kind: str,
    *,
    task_id: Optional[str] = None,
    agent_id: Optional[str] = None,
    payload: Optional[dict] = None,
) -> None:
    with conn() as c:
        c.execute(
            "INSERT INTO events (ts, task_id, agent_id, kind, payload) VALUES (?, ?, ?, ?, ?)",
            (time.time(), task_id, agent_id, kind, json.dumps(payload or {})),
        )


# ============================================================
# Projects — added Phase 3c
# ============================================================

def list_projects() -> list[dict]:
    """All projects, newest-updated first. Empty list if none."""
    with conn() as c:
        rows = c.execute(
            "SELECT * FROM projects ORDER BY updated_at DESC"
        ).fetchall()
        return [dict(r) for r in rows]


def get_project(project_id: str) -> Optional[dict]:
    with conn() as c:
        row = c.execute(
            "SELECT * FROM projects WHERE id = ?", (project_id,)
        ).fetchone()
        return dict(row) if row else None


def find_project_by_path(path: str) -> Optional[dict]:
    """Lookup by absolute path. Used when launching a task with a
    PROJECT_DIR env var to auto-associate it with a known project."""
    with conn() as c:
        row = c.execute(
            "SELECT * FROM projects WHERE path = ?", (path,)
        ).fetchone()
        return dict(row) if row else None


def create_project(
    *,
    path: str,
    label: str,
    default_engine: Optional[str] = None,
    default_token_budget: Optional[int] = None,
    default_auto_commit: bool = False,
) -> str:
    pid = new_id("proj")
    now = time.time()
    with conn() as c:
        c.execute(
            """INSERT INTO projects (id, path, label, default_engine,
               default_token_budget, default_auto_commit,
               created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (pid, path, label, default_engine, default_token_budget,
             1 if default_auto_commit else 0, now, now),
        )
    return pid


def update_project(project_id: str, **fields: Any) -> None:
    if not fields:
        return
    if "default_auto_commit" in fields:
        fields["default_auto_commit"] = (
            1 if fields["default_auto_commit"] else 0)
    fields["updated_at"] = time.time()
    cols = ", ".join(f"{k} = ?" for k in fields)
    with conn() as c:
        c.execute(f"UPDATE projects SET {cols} WHERE id = ?",
                  (*fields.values(), project_id))


def delete_project(project_id: str) -> None:
    """Delete the project row. Tasks that reference it keep their
    `project_id` (we don't NULL it out — it preserves history) but the
    project itself is gone from the picker."""
    with conn() as c:
        c.execute("DELETE FROM projects WHERE id = ?", (project_id,))


# ============================================================
# Schedules — added Phase 3f
# ============================================================

def list_schedules() -> list[dict]:
    with conn() as c:
        rows = c.execute(
            "SELECT * FROM schedules ORDER BY next_fire_at ASC"
        ).fetchall()
        return [dict(r) for r in rows]


def get_schedule(schedule_id: str) -> Optional[dict]:
    with conn() as c:
        row = c.execute(
            "SELECT * FROM schedules WHERE id = ?", (schedule_id,)
        ).fetchone()
        return dict(row) if row else None


def create_schedule(
    *,
    description: str,
    next_fire_at: float,
    project_id: Optional[str] = None,
    engine: Optional[str] = None,
    auto_commit: bool = False,
    interval_seconds: int = 0,
    enabled: bool = True,
) -> str:
    sid = new_id("sched")
    now = time.time()
    with conn() as c:
        c.execute(
            """INSERT INTO schedules
               (id, project_id, description, engine, auto_commit,
                interval_seconds, enabled, next_fire_at,
                created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (sid, project_id, description, engine,
             1 if auto_commit else 0,
             int(interval_seconds),
             1 if enabled else 0,
             float(next_fire_at), now, now),
        )
    return sid


def update_schedule(schedule_id: str, **fields: Any) -> None:
    if not fields:
        return
    for bool_field in ("enabled", "auto_commit"):
        if bool_field in fields:
            fields[bool_field] = 1 if fields[bool_field] else 0
    fields["updated_at"] = time.time()
    cols = ", ".join(f"{k} = ?" for k in fields)
    with conn() as c:
        c.execute(f"UPDATE schedules SET {cols} WHERE id = ?",
                  (*fields.values(), schedule_id))


def delete_schedule(schedule_id: str) -> None:
    with conn() as c:
        c.execute("DELETE FROM schedules WHERE id = ?", (schedule_id,))


def get_due_schedules(now: Optional[float] = None) -> list[dict]:
    """All enabled schedules whose next_fire_at <= now."""
    t = time.time() if now is None else now
    with conn() as c:
        rows = c.execute(
            "SELECT * FROM schedules WHERE enabled = 1 "
            "AND next_fire_at <= ? ORDER BY next_fire_at ASC",
            (t,),
        ).fetchall()
        return [dict(r) for r in rows]


def recent_events(task_id: str, since: float = 0.0, limit: int = 200) -> list[dict]:
    with conn() as c:
        rows = c.execute(
            """SELECT * FROM events WHERE task_id = ? AND ts > ?
               ORDER BY ts DESC LIMIT ?""",
            (task_id, since, limit),
        ).fetchall()
        return [dict(r) for r in rows]
