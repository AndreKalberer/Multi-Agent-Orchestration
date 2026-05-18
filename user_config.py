"""User-level config + paths.

Phase 4b: when the orchestrator is installed via `pip install` instead
of run from a git checkout, hard-coded `logs/` paths relative to the
install dir don't work (site-packages is read-only on most systems).
This module resolves paths to a user-owned location instead.

Resolution order for the database path:
  1. `$ORCHESTRATOR_DB_PATH` env var, if set.
  2. `<checkout>/logs/orchestrator.db` if a `logs/` dir exists next to
     this file — keeps the existing flow working for anyone running
     from a checkout (which is everyone today).
  3. `~/.orchestrator/orchestrator.db` for `pip install` users.

Same idea for the workspace root (where agents write per-task files).
"""
from __future__ import annotations

import os
import tempfile
from pathlib import Path


CONFIG_DIR_ENV = "ORCHESTRATOR_CONFIG_DIR"
DB_PATH_ENV = "ORCHESTRATOR_DB_PATH"
WORKSPACE_ROOT_ENV = "ORCHESTRATOR_WORKSPACE_ROOT"

# The legacy WORKSPACE_ROOT name predates Phase 4. Honor it as a
# fallback so existing user scripts and env files don't break.
LEGACY_WORKSPACE_ROOT_ENV = "WORKSPACE_ROOT"


def user_config_dir() -> Path:
    """The user-level config directory (default `~/.orchestrator/`),
    overridable via $ORCHESTRATOR_CONFIG_DIR.

    Does NOT create the directory — callers do that when they're
    actually about to write something."""
    override = os.environ.get(CONFIG_DIR_ENV, "").strip()
    if override:
        return Path(override).expanduser()
    return Path.home() / ".orchestrator"


def default_db_path() -> Path:
    """Where the SQLite event log lives by default. See module docstring
    for resolution order."""
    override = os.environ.get(DB_PATH_ENV, "").strip()
    if override:
        return Path(override).expanduser()
    # If running from a checkout, prefer the checkout-local logs/ dir
    # so existing data and ergonomics survive.
    repo_logs = Path(__file__).resolve().parent / "logs"
    if repo_logs.exists():
        return repo_logs / "orchestrator.db"
    return user_config_dir() / "orchestrator.db"


def default_workspace_root() -> Path:
    """Where per-task agent workdirs live by default."""
    for env_name in (WORKSPACE_ROOT_ENV, LEGACY_WORKSPACE_ROOT_ENV):
        override = os.environ.get(env_name, "").strip()
        if override:
            return Path(override).expanduser()
    # `pip install` users get a per-user workspace; checkout users still
    # get the system temp path (the old default), which avoids cluttering
    # their home directory with task scratch space.
    if (Path(__file__).resolve().parent / "logs").exists():
        return Path(tempfile.gettempdir()) / "orchestrator-workspaces"
    return user_config_dir() / "workspaces"


def init_user_config(force: bool = False) -> dict:
    """Bootstrap the user config directory. Idempotent unless `force`.

    Returns a dict describing what happened — meant to be printed to
    the user by `orchestrator init`.

    What this creates:
      - `~/.orchestrator/` (or $ORCHESTRATOR_CONFIG_DIR)
      - `~/.orchestrator/workspaces/` (per-task scratch space)
      - `~/.orchestrator/config.toml` — placeholder for future settings
    """
    cfg_dir = user_config_dir()
    cfg_dir.mkdir(parents=True, exist_ok=True)
    (cfg_dir / "workspaces").mkdir(exist_ok=True)
    cfg_file = cfg_dir / "config.toml"
    created_config = False
    if force or not cfg_file.exists():
        cfg_file.write_text(_DEFAULT_CONFIG_TOML, encoding="utf-8")
        created_config = True
    return {
        "config_dir": str(cfg_dir),
        "db_path": str(default_db_path()),
        "workspace_root": str(default_workspace_root()),
        "config_file": str(cfg_file),
        "created_config": created_config,
    }


_DEFAULT_CONFIG_TOML = """# orchestrator user config
#
# This file is a placeholder. Right now the orchestrator reads its
# settings from env vars (TOKEN_BUDGET, AGENT_SLOTS, MAX_DEPTH,
# PROJECT_DIR, WORKTREE_ROOT, AUTO_COMMIT, ORCHESTRATOR_ENGINE,
# ORCHESTRATOR_DB_PATH, ORCHESTRATOR_WORKSPACE_ROOT,
# ORCHESTRATOR_CONFIG_DIR). The TOML below has no effect yet — kept
# so a future version can read defaults from here without breaking
# the resolution semantics.

[budgets]
# token_budget = 500000
# agent_slot_budget = 10
# max_depth = 3

[engine]
# Override the per-role engine for every agent. Defaults to per-role.
# default = "claude"  # or "codex"

[paths]
# db = "~/.orchestrator/orchestrator.db"
# workspace_root = "~/.orchestrator/workspaces"
"""
