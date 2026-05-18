"""
Entrypoint.

After `pip install -e .` (Phase 4a) two console scripts get installed:

    orchestrator "task description"
    orchestrator init           # bootstrap ~/.orchestrator/

Running directly from a checkout still works:

    python run.py "task description"
    python run.py init

Optional env vars:
    TOKEN_BUDGET=500000
    AGENT_SLOTS=10
    MAX_DEPTH=3
    PROJECT_DIR=/path/to/repo   # if set, agents work in this real
                                # directory instead of an isolated sandbox.
                                # Use for self-improvement / on-repo tasks.
                                # Agents have full Edit/Write/Bash here.
    WORKTREE_ROOT=/path/to/wts  # optional; when set with PROJECT_DIR, TEAM
                                # specialists run in isolated git worktrees.
    AUTO_COMMIT=1               # if set (with PROJECT_DIR), the coordinator
                                # auto-commits the agent's changes when the
                                # verifier returns PASS. Off by default.
    ORCHESTRATOR_ENGINE=codex   # if set to "claude" or "codex", overrides
                                # every role's engine field. One-knob switch
                                # to flip the whole stack between engines.
                                # Defaults to per-role engine (usually claude).
    ORCHESTRATOR_DB_PATH        # SQLite event log location (Phase 4b).
    ORCHESTRATOR_WORKSPACE_ROOT # where per-task workdirs live (Phase 4b).
    ORCHESTRATOR_CONFIG_DIR     # overrides ~/.orchestrator (Phase 4b).
"""
import asyncio
import os
import sys
from pathlib import Path

from coordinator import Coordinator, CoordinatorConfig
from launch_safety import git_safety_check
from user_config import default_workspace_root, init_user_config


def _do_init() -> int:
    """Bootstrap the user config directory."""
    info = init_user_config()
    print("orchestrator init:")
    print(f"  config_dir:      {info['config_dir']}")
    print(f"  config_file:     {info['config_file']}"
          + ("  (created)" if info["created_config"] else "  (exists)"))
    print(f"  db_path:         {info['db_path']}")
    print(f"  workspace_root:  {info['workspace_root']}")
    print()
    print("Done. The orchestrator will read from ~/.orchestrator by")
    print("default; override any path with the matching env var.")
    return 0


def _do_resume(task_id: str) -> int:
    """Phase 4d: pick up an abandoned task. Reads its preserved
    description + recovered partial output (from the event log walk in
    `store.reconstruct_task_partial_output`) and dispatches a fresh
    run with that as additional context.

    Doesn't restart the dead subprocesses themselves — those handles
    are gone with the previous process. What we CAN do is hand the
    fresh agent the same task plus everything the dead one accumulated,
    so it picks up rather than starting from scratch."""
    import store
    if not store.DB_PATH.exists():
        print(f"no event log at {store.DB_PATH} — nothing to resume.")
        return 1
    task = store.get_task(task_id)
    if not task:
        print(f"no task with id {task_id!r}.")
        return 1
    if task["status"] not in ("abandoned", "killed", "failed"):
        print(f"task {task_id} is in status {task['status']!r}, not "
              f"abandoned/killed/failed — refusing to resume.")
        print("(if you really want to re-run, submit it as a fresh task.)")
        return 2

    partial = store.reconstruct_task_partial_output(task_id)
    augmented = task["description"]
    if partial:
        augmented += (
            "\n\n--- prior partial output (from abandoned run "
            + task_id + ") ---\n"
            + partial
            + "\n--- end ---\n"
            + "Continue from this state. Do not re-do work already "
            + "completed above."
        )
    print(f"resuming task {task_id} as a fresh dispatch:")
    print(f"  original status: {task['status']}")
    print(f"  partial bytes:   {len(partial)}")
    print()
    return _do_run(augmented)


def _do_status(hours: float = 24.0) -> int:
    """Phase 4g: local telemetry. Show what the orchestrator's been
    doing in the last N hours — from the event log, no remote telemetry."""
    import time as _time
    import store
    if not store.DB_PATH.exists():
        print(f"no event log yet at {store.DB_PATH}.")
        print("run `orchestrator init` and then a task to populate it.")
        return 0
    cutoff = _time.time() - (hours * 3600)
    with store.conn() as c:
        recent_tasks = c.execute(
            "SELECT id, description, status, dispatch_decision, "
            "tokens_used, created_at, updated_at, result "
            "FROM tasks WHERE created_at >= ? "
            "ORDER BY created_at DESC", (cutoff,),
        ).fetchall()
        status_counts: dict = {}
        total_tokens = 0
        for t in recent_tasks:
            status_counts[t["status"]] = status_counts.get(t["status"], 0) + 1
            total_tokens += int(t["tokens_used"] or 0)
        active_schedules = c.execute(
            "SELECT id, description, next_fire_at, interval_seconds "
            "FROM schedules WHERE enabled = 1 ORDER BY next_fire_at ASC"
        ).fetchall()
        recent_errors = c.execute(
            "SELECT ts, task_id, kind, payload FROM events "
            "WHERE ts >= ? AND kind IN ('error', 'protocol_error', "
            "'monitor_error', 'monitor_abandoned', 'agent_killed_runaway', "
            "'auto_commit_reverted') "
            "ORDER BY ts DESC LIMIT 10", (cutoff,),
        ).fetchall()

    print(f"orchestrator status — last {hours:g}h")
    print(f"  db:            {store.DB_PATH}")
    print(f"  tasks:         {len(recent_tasks)}")
    if status_counts:
        line = ", ".join(f"{k}={v}" for k, v in sorted(status_counts.items()))
        print(f"  status:        {line}")
    print(f"  tokens used:   {total_tokens:,}")
    print(f"  schedules on:  {len(active_schedules)}")
    if active_schedules:
        for s in list(active_schedules)[:3]:
            nxt = _time.strftime("%Y-%m-%d %H:%M",
                                 _time.localtime(s["next_fire_at"]))
            recur = (f"every {s['interval_seconds']}s"
                     if s["interval_seconds"] else "one-shot")
            print(f"    • {nxt}  {recur}  "
                  f"{(s['description'] or '')[:50]}")
    if recent_errors:
        print(f"  recent errors ({len(recent_errors)}):")
        for e in recent_errors:
            when = _time.strftime("%H:%M:%S", _time.localtime(e["ts"]))
            payload = (e["payload"] or "")[:120].replace("\n", " ")
            tid = (e["task_id"] or "")[-8:] if e["task_id"] else "------"
            print(f"    {when}  [{tid}]  {e['kind']}: {payload}")
    elif recent_tasks:
        print("  recent errors: none. Good.")
    return 0


def _do_run(description: str) -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    project_dir_raw = os.environ.get("PROJECT_DIR", "").strip()
    project_dir = Path(project_dir_raw).resolve() if project_dir_raw else None
    if project_dir:
        safety = git_safety_check(project_dir)
        force_dirty = os.environ.get("ORCHESTRATOR_FORCE_DIRTY", "").lower()
        if not safety["safe"] and force_dirty not in ("1", "true", "yes", "on"):
            print(f"refusing PROJECT_DIR launch: {safety['detail']}")
            print("set ORCHESTRATOR_FORCE_DIRTY=1 to override")
            return 2
    worktree_root_raw = os.environ.get("WORKTREE_ROOT", "").strip()
    worktree_root = Path(worktree_root_raw).resolve() if worktree_root_raw else None

    auto_commit = os.environ.get("AUTO_COMMIT", "").lower() in ("1", "true", "yes", "on")

    cfg = CoordinatorConfig(
        token_budget=int(os.environ.get("TOKEN_BUDGET", 500_000)),
        agent_slot_budget=int(os.environ.get("AGENT_SLOTS", 10)),
        max_depth=int(os.environ.get("MAX_DEPTH", 3)),
        workspace_root=default_workspace_root(),
        project_dir=project_dir,
        auto_commit=auto_commit,
        worktree_root=worktree_root,
    )

    print(f"┌─ orchestrator ─────────────────────────────────────")
    print(f"│ task:    {description}")
    print(f"│ tokens:  {cfg.token_budget:,}")
    print(f"│ slots:   {cfg.agent_slot_budget}")
    print(f"│ depth:   {cfg.max_depth}")
    if project_dir:
        print(f"│ project: {project_dir}")
        print(f"│ ⚠  agents have full write/exec access in this dir")
        if worktree_root:
            print(f"│ worktrees: {worktree_root}")
        if auto_commit:
            print(f"│ auto-commit: ON (verifier PASS → git commit)")
    engine_override = os.environ.get("ORCHESTRATOR_ENGINE", "").strip().lower()
    if engine_override in ("claude", "codex"):
        print(f"│ engine override: {engine_override} (every role uses this)")
    print(f"└────────────────────────────────────────────────────")

    coord = Coordinator(config=cfg)
    result = asyncio.run(coord.run_task(description))

    print(f"\n┌─ final ────────────────────────────────────────────")
    for line in result.splitlines():
        print(f"│ {line}")
    print(f"└────────────────────────────────────────────────────")
    import store
    print(f"\nlogs: {store.DB_PATH}  (sqlite)")
    return 0


def main() -> int:
    argv = sys.argv[1:]
    if argv and argv[0] == "init":
        return _do_init()
    if argv and argv[0] == "status":
        hours = 24.0
        for arg in argv[1:]:
            if arg.startswith("--hours="):
                try:
                    hours = float(arg.split("=", 1)[1])
                except ValueError:
                    pass
        return _do_status(hours=hours)
    if argv and argv[0] == "resume":
        if len(argv) < 2:
            print("usage: orchestrator resume <task_id>")
            return 1
        return _do_resume(argv[1])
    # Tolerate `orchestrator run "task"` and `orchestrator "task"` —
    # the `run` keyword is optional sugar that mirrors `init` / etc.
    if argv and argv[0] == "run":
        argv = argv[1:]
    if not argv:
        print("usage:")
        print("  orchestrator init                  # bootstrap user config")
        print("  orchestrator status [--hours=24]   # local telemetry summary")
        print("  orchestrator resume <task_id>      # re-dispatch an abandoned task")
        print("  orchestrator \"<task description>\"  # run a task")
        return 1
    return _do_run(argv[0])


if __name__ == "__main__":
    raise SystemExit(main())
