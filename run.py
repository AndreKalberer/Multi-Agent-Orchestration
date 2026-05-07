"""
Entrypoint. Run:
    python run.py "your task description here"

Optional env vars:
    TOKEN_BUDGET=500000
    AGENT_SLOTS=10
    MAX_DEPTH=3
"""
import asyncio
import os
import sys
from pathlib import Path

from coordinator import Coordinator, CoordinatorConfig


def main() -> int:
    if len(sys.argv) < 2:
        print("usage: python run.py \"<task description>\"")
        return 1

    description = sys.argv[1]

    cfg = CoordinatorConfig(
        token_budget=int(os.environ.get("TOKEN_BUDGET", 500_000)),
        agent_slot_budget=int(os.environ.get("AGENT_SLOTS", 10)),
        max_depth=int(os.environ.get("MAX_DEPTH", 3)),
        workspace_root=Path(os.environ.get(
            "WORKSPACE_ROOT", "/tmp/orchestrator-workspaces")),
    )

    print(f"┌─ orchestrator ─────────────────────────────────────")
    print(f"│ task:    {description}")
    print(f"│ tokens:  {cfg.token_budget:,}")
    print(f"│ slots:   {cfg.agent_slot_budget}")
    print(f"│ depth:   {cfg.max_depth}")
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
