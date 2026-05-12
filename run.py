"""
Entrypoint. Run:
    python run.py "your task description here"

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
"""
import asyncio
import os
import sys
import tempfile
from pathlib import Path

from coordinator import Coordinator, CoordinatorConfig
from launch_safety import git_safety_check


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    if len(sys.argv) < 2:
        print("usage: python run.py \"<task description>\"")
        return 1

    description = sys.argv[1]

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
        workspace_root=Path(os.environ.get(
            "WORKSPACE_ROOT", Path(tempfile.gettempdir()) / "orchestrator-workspaces")),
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
    print(f"\nlogs: ./logs/orchestrator.db  (sqlite)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
