"""Launch and autonomy helpers for the dashboard HTTP layer."""
import json
import os
import sqlite3
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

from dashboard.store import DB_PATH, list_tasks
from launch_safety import git_safety_check


def _git_safety_check(pd: Path) -> dict:
    return git_safety_check(pd)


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
    "Create a SOLO agent named `creative_task_scout` to make the next "
    "self-improvement task queue. The agent should think creatively first, "
    "then converge on concrete executable tasks. It must use the Write tool "
    "to create the file logs/ideas.md (relative to the current working "
    "directory) containing a markdown checklist of 8 to 15 self-contained "
    "improvement task descriptions for this codebase. "
    "Format: one task per line, each line starting with exactly `- [ ] `. "
    "Each line must be a complete, standalone task (the agent who picks it "
    "up later won't see the rest of the file). Include the file path, what "
    "to change, and how to verify, all in one line. "
    "\n\n"
    "Cover ANY kind of improvement — mix sizes and types: UI/UX, autonomy "
    "reliability, agent behavior, verification quality, bug fixes, missing "
    "tests, refactors, new features, performance, observability, "
    "documentation, and architecture. Don't restrict yourself to small "
    "issues, but make every line concrete enough for a worker to run. "
    "\n\n"
    "Method: first Read CONTEXT.md to understand the project state and "
    "what's already been tried. Then use Glob/Grep on the *.py files to "
    "find concrete opportunities. Then use Write to create logs/ideas.md "
    "with the checklist. Finally, run a native line-count check on "
    "logs/ideas.md and report the line count."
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


def _find_task_by_launch_id(launch_id: str) -> str | None:
    if not launch_id or not DB_PATH.exists():
        return None
    conn = sqlite3.connect(DB_PATH, timeout=5.0)
    try:
        rows = conn.execute(
            "SELECT task_id, payload FROM events WHERE kind = 'task_started' "
            "ORDER BY ts DESC LIMIT 100"
        ).fetchall()
    finally:
        conn.close()
    for task_id, payload in rows:
        try:
            data = json.loads(payload or "{}")
        except json.JSONDecodeError:
            continue
        if data.get("launch_id") == launch_id:
            return task_id
    return None


def _wait_for_task_completion(most_recent_before: str | None,
                              launch_id: str | None = None,
                              max_wait_sec: int = 720) -> tuple[str | None, str | None]:
    """Wait for a NEW task (different id from most_recent_before) to appear
    and reach a terminal state. Returns (task_id, final_status) or
    (None, None) on stop / timeout."""
    new_tid = None
    appear_until = time.time() + 30
    while time.time() < appear_until:
        if _AUTONOMY_STOP.wait(timeout=2):
            return (None, None)
        if launch_id:
            new_tid = _find_task_by_launch_id(launch_id)
            if new_tid:
                break
        else:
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

            try:
                should_stop = _autonomy_iteration(
                    project_dir=project_dir, max_iter=max_iter,
                    interval_sec=interval_sec,
                    auto_commit=auto_commit, engine=engine,
                )
            except Exception as e:
                # One iteration crashing should not kill the whole
                # autonomy run. Record loudly, back off, continue. The
                # bare-except is intentional and limited to Exception
                # (KeyboardInterrupt still propagates).
                import traceback as _tb
                _set_autonomy(
                    last_error=f"iteration crashed: {e!r}",
                    last_status="iteration_error",
                )
                _tb.print_exc()
                if _AUTONOMY_STOP.wait(timeout=interval_sec):
                    break
                continue

            if should_stop:
                break
            if _AUTONOMY_STOP.wait(timeout=interval_sec):
                break
    finally:
        _set_autonomy(running=False)


def _autonomy_iteration(*, project_dir: str, max_iter: int,
                        interval_sec: int, auto_commit: bool,
                        engine: str) -> bool:
    """One iteration of the autonomy loop. Returns True iff the outer
    loop should stop (e.g. scout produced no ideas — no point cycling).

    Extracted so the outer loop can wrap it in a per-iteration
    try/except. Pre-Phase-1g behaviour was inline inside `_autonomy_loop`
    with a single outer try/finally, which meant a transient exception
    in any of the launch/wait/mark helpers killed the whole run.
    """
    # Refill the queue if empty
    ideas = _read_ideas_queue(project_dir)
    if not ideas:
        _set_autonomy(last_status="scouting")
        existing = list_tasks()
        mrb = existing[0]["id"] if existing else None
        # Scout doesn't auto_commit (it writes to gitignored
        # logs/ideas.md and we don't want commit churn anyway).
        # Keep the normal dirty-repo safety check: the prompt asks
        # for logs/ideas.md only, but the agent still has write tools.
        res = launch_run(SCOUT_PROMPT, project_dir=project_dir,
                         force=False, auto_commit=False,
                         engine=engine)
        if not res.get("ok"):
            _set_autonomy(last_error=res.get("error", "scout launch failed"),
                          last_status="scout_failed")
            # Backoff handled by the outer loop's wait — return so the
            # outer loop sleeps and checks STOP.
            return False
        tid, status = _wait_for_task_completion(
            mrb, launch_id=res.get("launch_id"))
        _set_autonomy(last_task_id=tid, last_status=f"scout:{status}")
        ideas = _read_ideas_queue(project_dir)
        if not ideas:
            _set_autonomy(last_error="scout produced no ideas; stopping",
                          last_status="empty_queue")
            return True  # nothing to do — stop the outer loop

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
        return False

    new_tid, final_status = _wait_for_task_completion(
        most_recent_before, launch_id=res.get("launch_id"))
    if new_tid is None:
        _set_autonomy(last_error="task never appeared in DB",
                      last_status="orphan?")
        return False

    _set_autonomy(last_task_id=new_tid)

    # Mark the idea attempted with the outcome label
    _mark_idea_attempted(project_dir, task_text, final_status or "timeout")

    with _AUTONOMY_LOCK:
        _AUTONOMY_STATE["completed"] += 1
        _AUTONOMY_STATE["last_status"] = final_status or "timeout"

    return False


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

    # dashboard/runtime.py → parent is dashboard/, parent.parent is repo root.
    repo_dir = Path(__file__).parent.parent
    run_py = repo_dir / "run.py"
    if not run_py.exists():
        return {"ok": False, "error": f"run.py not found at {run_py}"}

    env = os.environ.copy()
    env.setdefault("PYTHONUTF8", "1")
    launch_id = f"launch_{uuid.uuid4().hex[:12]}"
    env["ORCHESTRATOR_LAUNCH_ID"] = launch_id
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
        if force:
            env["ORCHESTRATOR_FORCE_DIRTY"] = "1"
        else:
            env.pop("ORCHESTRATOR_FORCE_DIRTY", None)
        env["WORKTREE_ROOT"] = os.environ.get(
            "WORKTREE_ROOT", str(pd / "logs" / "worktrees"))
    else:
        env.pop("PROJECT_DIR", None)  # don't leak from server's own env
        env.pop("WORKTREE_ROOT", None)
        env.pop("ORCHESTRATOR_FORCE_DIRTY", None)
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
    err_path = log_dir / f"run-{int(now * 1000)}-{launch_id[-6:]}.err"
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
    out = {"ok": True, "pid": proc.pid, "stderr_log": str(err_path),
           "launch_id": launch_id}
    if safety:
        out["safety"] = safety
    return out


# ============================================================
# Scheduler worker (Phase 3f) — fires due schedules in the
# background. One thread for the whole process; survives iteration
# crashes the same way the autonomy loop does.
# ============================================================
_SCHEDULER_THREAD = None  # threading.Thread or None
_SCHEDULER_STOP = threading.Event()
_SCHEDULER_TICK_SEC = 30.0


def _scheduler_loop() -> None:
    """Wake every _SCHEDULER_TICK_SEC, fire any due schedules. Each
    iteration is wrapped in try/except so a transient DB error doesn't
    kill the worker. Stops only on _SCHEDULER_STOP."""
    import store
    while not _SCHEDULER_STOP.is_set():
        try:
            due = store.get_due_schedules()
            for sched in due:
                _fire_schedule(sched)
        except Exception as e:
            import traceback as _tb
            _tb.print_exc()
        if _SCHEDULER_STOP.wait(timeout=_SCHEDULER_TICK_SEC):
            return


def _fire_schedule(sched: dict) -> None:
    """Launch a scheduled task and advance its next_fire_at (or
    disable if one-shot)."""
    import store
    project = (store.get_project(sched["project_id"])
               if sched.get("project_id") else None)
    project_dir = (project["path"] if project else "")
    res = launch_run(
        sched["description"],
        project_dir=project_dir,
        force=False,
        auto_commit=bool(sched.get("auto_commit")),
        engine=(sched.get("engine") or "").strip(),
    )
    now = time.time()
    interval = int(sched.get("interval_seconds") or 0)
    fields: dict = {
        "last_fired_at": now,
        "last_task_id": res.get("launch_id"),
    }
    if interval > 0:
        # Advance to next slot, never letting it slip into the past.
        next_at = float(sched["next_fire_at"]) + interval
        if next_at <= now:
            # If we missed several intervals (e.g. process was down),
            # snap to the next future tick — don't replay all missed.
            next_at = now + interval
        fields["next_fire_at"] = next_at
    else:
        # One-shot — disable now so we don't refire.
        fields["enabled"] = False
    store.update_schedule(sched["id"], **fields)


def start_scheduler() -> None:
    """Idempotent: spawn the scheduler thread if it isn't running."""
    global _SCHEDULER_THREAD
    if _SCHEDULER_THREAD is not None and _SCHEDULER_THREAD.is_alive():
        return
    _SCHEDULER_STOP.clear()
    _SCHEDULER_THREAD = threading.Thread(
        target=_scheduler_loop, daemon=True, name="orchestrator-scheduler"
    )
    _SCHEDULER_THREAD.start()


def stop_scheduler() -> None:
    _SCHEDULER_STOP.set()
