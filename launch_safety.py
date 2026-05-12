"""Shared launch safety checks for runs with direct project-dir access."""
import subprocess
from pathlib import Path


def git_safety_check(pd: Path) -> dict:
    """Return whether it is safe to launch agents in a project directory."""
    try:
        out = subprocess.run(
            ["git", "-C", str(pd), "status", "--porcelain"],
            capture_output=True, text=True, timeout=5,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return {"safe": True, "kind": "no_git",
                "detail": "git not available - proceeding without check"}
    if out.returncode != 0:
        return {"safe": True, "kind": "not_git",
                "detail": "directory is not a git repo - agents will write directly"}
    changes = (out.stdout or "").strip()
    if not changes:
        return {"safe": True, "kind": "clean", "detail": "git working tree clean"}
    n_lines = len(changes.splitlines())
    return {"safe": False, "kind": "dirty",
            "detail": f"{n_lines} file(s) with uncommitted changes - "
                      "commit/stash first, or override"}
