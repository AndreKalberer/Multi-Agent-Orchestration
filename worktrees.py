"""Git-worktree helpers used by Coordinator for TEAM-mode self-improvement.

When `CoordinatorConfig.worktree_root` is set, TEAM specialists run in their
own ephemeral worktrees instead of writing into the shared `project_dir`.
This module owns the full lifecycle of those worktrees:

  - create one per specialist (`create_specialist_worktree`)
  - decide whether the current spawn should get one (`maybe_make_specialist_worktree`)
  - commit each specialist's work before merging (`commit_specialist_worktree`)
  - merge passing specialists back into the main branch (`merge_specialist_worktrees`)
  - remove worktrees + branches after a clean merge (`cleanup_merged_specialist_worktrees`)
  - judge whether a verdict counts as PASS (`specialist_verdict_passed`)

Coordinator keeps thin wrapper methods that delegate here, so the public
class surface is unchanged. Reading flow for a fresh agent: open this file
to understand the worktree pipeline end-to-end without scrolling past
verifier / monitor / lifecycle code in coordinator.py.
"""
from __future__ import annotations

import subprocess
import uuid
from pathlib import Path
from typing import TYPE_CHECKING, Optional

from store import get_agent, log_event

if TYPE_CHECKING:
    from agent import Agent
    from coordinator import Coordinator


# ============================================================
# Pure helpers (no Coordinator state needed)
# ============================================================

def specialist_verdict_passed(verdict) -> bool:
    """Return True iff the verifier's verdict for a specialist counts as PASS.

    Canonical shape today is `Verdict` (or a dict containing one under
    the "verdict" key). The legacy shapes (bool / string / dict with
    "passed"/"status"/etc.) are still accepted as fallbacks so test
    fixtures and any old event-log replay paths keep working — but new
    producers should construct `verification.Verdict` directly.
    """
    # Import here to avoid a runtime cycle (verification imports nothing
    # from worktrees, so this is one-way).
    from verification import Verdict

    if isinstance(verdict, Verdict):
        return verdict.passed
    if isinstance(verdict, bool):
        return verdict
    if isinstance(verdict, str):
        normalized = verdict.strip().upper()
        return normalized.startswith("PASS") or normalized.startswith("VERIFY_PASS")
    if isinstance(verdict, dict):
        inner = verdict.get("verdict")
        if isinstance(inner, Verdict):
            return inner.passed
        for key in ("passed", "pass", "ok"):
            if isinstance(verdict.get(key), bool):
                return bool(verdict[key])
        for key in ("verdict", "status", "result", "outcome"):
            value = verdict.get(key)
            if isinstance(value, str):
                normalized = value.strip().upper()
                return (normalized.startswith("PASS")
                        or normalized.startswith("VERIFY_PASS"))
    return False


def commit_specialist_worktree(
    workdir: Path, agent_id: str, specialist_key: str,
) -> dict:
    """Commit any uncommitted changes in a specialist's worktree.

    Called before merging so the specialist's branch carries a real commit
    object. Returns a dict with one of these shapes:
      {"changed": False, "commit": <sha>}       — nothing to commit
      {"changed": True,  "commit": <sha>}       — committed successfully
      {"failed": True, "reason": ..., ...}      — could not commit
    """
    status = subprocess.run(
        ["git", "-C", str(workdir), "status", "--porcelain"],
        capture_output=True, text=True, timeout=10,
    )
    if status.returncode != 0:
        return {"failed": True,
                "reason": "could not inspect specialist worktree status",
                "stderr": (status.stderr or "")[:500]}
    if not (status.stdout or "").strip():
        head = subprocess.run(
            ["git", "-C", str(workdir), "rev-parse", "--short", "HEAD"],
            capture_output=True, text=True, timeout=10,
        )
        return {"changed": False,
                "commit": (head.stdout or "").strip() or None}

    subprocess.run(
        ["git", "-C", str(workdir), "add", "-A"],
        capture_output=True, text=True, timeout=20,
    )
    commit_msg = (
        f"[orchestrator specialist] {agent_id}\n\n"
        f"Specialist: {specialist_key}\n"
        "Committed by coordinator before merging specialist worktree."
    )
    commit = subprocess.run(
        ["git", "-C", str(workdir), "commit", "-m", commit_msg],
        capture_output=True, text=True, timeout=30,
    )
    if commit.returncode != 0:
        return {"failed": True,
                "reason": "could not commit specialist worktree changes",
                "stdout": (commit.stdout or "")[:500],
                "stderr": (commit.stderr or "")[:500]}
    head = subprocess.run(
        ["git", "-C", str(workdir), "rev-parse", "--short", "HEAD"],
        capture_output=True, text=True, timeout=10,
    )
    return {"changed": True, "commit": (head.stdout or "").strip() or None}


# ============================================================
# Coordinator-bound helpers (need run-time state)
# ============================================================

def create_specialist_worktree(coord: "Coordinator", specialist_id: str) -> Path:
    """Create a git worktree at `worktree_root/specialist_id` on a fresh branch.

    Branch name: `auto/<task_id>/<specialist_id>` so every specialist gets
    a stable, collision-free branch derived from the current run.
    Requires `coord.config.project_dir` to be a git repository and
    `coord.config.worktree_root` to be set.
    """
    assert coord.config.worktree_root is not None
    path = coord.config.worktree_root / specialist_id
    branch = f"auto/{coord._task_id}/{specialist_id}"
    result = subprocess.run(
        ["git", "worktree", "add", str(path), "-b", branch, "HEAD"],
        cwd=str(coord.config.project_dir),
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"git worktree add failed for {specialist_id}: "
            f"{result.stderr.strip()}"
        )
    log_event("worktree_created", task_id=coord._task_id,
              payload={"specialist_id": specialist_id,
                       "path": str(path),
                       "branch": branch})
    return path


def maybe_make_specialist_worktree(
    coord: "Coordinator", parent_agent: "Agent", child_role: str,
) -> Optional[Path]:
    """Decide whether to create a worktree for a spawning child.

    Returns the worktree path when (a) project_dir is set, (b) worktree_root
    is set, AND (c) the parent is a TEAM lead. Otherwise returns None so
    the spawn falls back to the default workdir resolution (project_dir or
    workspace_root). If worktree creation itself fails when isolation was
    requested, the exception is re-raised so TEAM fails closed instead of
    silently writing into the shared project_dir.
    """
    if coord.config.project_dir is None:
        return None
    if coord.config.worktree_root is None:
        return None
    if not coord._is_lead(parent_agent.role):
        return None
    # Branch name = auto/<task>/<role>-<uuid6>, must be unique per spawn.
    sid = f"{child_role}-{uuid.uuid4().hex[:6]}"
    try:
        coord.config.worktree_root.mkdir(parents=True, exist_ok=True)
        return create_specialist_worktree(coord, sid)
    except Exception as e:
        log_event("worktree_create_failed", task_id=coord._task_id,
                  agent_id=parent_agent.agent_id,
                  payload={"role": child_role, "err": str(e)[:300]})
        raise


def merge_specialist_worktrees(coord: "Coordinator", verdicts: dict) -> dict:
    """Merge each passing specialist branch into project_dir.

    `verdicts` is keyed by specialist agent id. Values may be PASS/FAIL
    strings or dicts carrying verdict/status plus optional agent_id, workdir,
    and branch fields. Branches are merged in dict order. A conflicting merge
    is aborted and recorded before moving on so one failing specialist
    doesn't block the rest.

    Returns a summary dict:
      {"merged": [...], "skipped": [...], "conflicts": [...], "failed": [...],
       "cleanup": {"removed": [...], "failed": <dict or None>}}
    """
    summary = {"merged": [], "skipped": [], "conflicts": [], "failed": [],
               "cleanup": {"removed": [], "failed": None}}
    if coord.config.project_dir is None:
        summary["failed"].append({"reason": "project_dir not configured"})
        return summary

    project_dir = str(coord.config.project_dir)
    for specialist_key, verdict in verdicts.items():
        agent_id = specialist_key
        workdir = None
        branch = None
        verdict_text = verdict
        if isinstance(verdict, dict):
            agent_id = (verdict.get("agent_id")
                        or verdict.get("child_agent_id")
                        or verdict.get("specialist_id")
                        or specialist_key)
            workdir = verdict.get("workdir") or verdict.get("path")
            branch = verdict.get("branch")
            verdict_text = (verdict.get("verdict")
                            or verdict.get("status")
                            or verdict.get("result")
                            or verdict.get("outcome")
                            or verdict)

        if not specialist_verdict_passed(verdict):
            item = {"specialist": specialist_key,
                    "agent_id": agent_id,
                    "verdict": str(verdict_text)[:120]}
            summary["skipped"].append(item)
            log_event("specialist_merge_skipped", task_id=coord._task_id,
                      agent_id=agent_id if isinstance(agent_id, str) else None,
                      payload=item)
            continue

        agent_row = get_agent(agent_id) if isinstance(agent_id, str) else None
        if workdir is None and agent_row:
            workdir = agent_row.get("workdir")
        if not workdir:
            item = {"specialist": specialist_key, "agent_id": agent_id,
                    "reason": "missing specialist workdir"}
            summary["failed"].append(item)
            log_event("specialist_merge_failed", task_id=coord._task_id,
                      agent_id=agent_id if isinstance(agent_id, str) else None,
                      payload=item)
            continue

        workdir_path = Path(workdir)
        if not workdir_path.is_dir():
            item = {"specialist": specialist_key, "agent_id": agent_id,
                    "workdir": str(workdir_path),
                    "reason": "specialist workdir does not exist"}
            summary["failed"].append(item)
            log_event("specialist_merge_failed", task_id=coord._task_id,
                      agent_id=agent_id if isinstance(agent_id, str) else None,
                      payload=item)
            continue

        if branch is None:
            branch_proc = subprocess.run(
                ["git", "-C", str(workdir_path), "rev-parse",
                 "--abbrev-ref", "HEAD"],
                capture_output=True, text=True, timeout=10,
            )
            if branch_proc.returncode != 0:
                item = {"specialist": specialist_key, "agent_id": agent_id,
                        "workdir": str(workdir_path),
                        "reason": "could not resolve specialist branch",
                        "stderr": (branch_proc.stderr or "")[:500]}
                summary["failed"].append(item)
                log_event("specialist_merge_failed", task_id=coord._task_id,
                          agent_id=agent_id if isinstance(agent_id, str) else None,
                          payload=item)
                continue
            branch = (branch_proc.stdout or "").strip()

        finalized = commit_specialist_worktree(
            workdir_path, str(agent_id), str(specialist_key))
        if finalized.get("failed"):
            item = {"specialist": specialist_key, "agent_id": agent_id,
                    "branch": branch, **finalized}
            summary["failed"].append(item)
            log_event("specialist_merge_failed", task_id=coord._task_id,
                      agent_id=agent_id if isinstance(agent_id, str) else None,
                      payload=item)
            continue

        merge = subprocess.run(
            ["git", "-C", project_dir, "merge", "--no-ff", branch,
             "-m", f"[orchestrator merge] specialist {agent_id}"],
            capture_output=True, text=True, timeout=60,
        )
        if merge.returncode == 0:
            item = {"specialist": specialist_key, "agent_id": agent_id,
                    "branch": branch,
                    "workdir": str(workdir_path),
                    "stdout": (merge.stdout or "")[:800],
                    "specialist_commit": finalized.get("commit")}
            summary["merged"].append(item)
            log_event("specialist_merge_success", task_id=coord._task_id,
                      agent_id=agent_id if isinstance(agent_id, str) else None,
                      payload=item)
            continue

        # Merge failed → must be a conflict. Capture the conflict, then abort
        # so the working tree returns to a clean state for the next specialist.
        conflict_files = subprocess.run(
            ["git", "-C", project_dir, "diff", "--name-only",
             "--diff-filter=U"],
            capture_output=True, text=True, timeout=10,
        )
        status = subprocess.run(
            ["git", "-C", project_dir, "status", "--porcelain"],
            capture_output=True, text=True, timeout=10,
        )
        abort = subprocess.run(
            ["git", "-C", project_dir, "merge", "--abort"],
            capture_output=True, text=True, timeout=20,
        )
        item = {
            "specialist": specialist_key,
            "agent_id": agent_id,
            "branch": branch,
            "conflict_files": [
                line for line in (conflict_files.stdout or "").splitlines()
                if line.strip()
            ],
            "status": (status.stdout or "")[:1000],
            "stderr": (merge.stderr or "")[:1000],
            "stdout": (merge.stdout or "")[:1000],
            "abort_returncode": abort.returncode,
            "abort_stderr": (abort.stderr or "")[:500],
        }
        summary["conflicts"].append(item)
        log_event("specialist_merge_conflict", task_id=coord._task_id,
                  agent_id=agent_id if isinstance(agent_id, str) else None,
                  payload=item)

    if summary["merged"]:
        summary["cleanup"] = cleanup_merged_specialist_worktrees(
            coord, summary["merged"])
    return summary


def cleanup_merged_specialist_worktrees(
    coord: "Coordinator", merged: list[dict],
) -> dict:
    """Remove merged specialist worktrees and delete their branches.

    Two-pass: preflight every target (worktree registered? branch exists?)
    BEFORE removing anything, then on the second pass actually `git worktree
    remove` + `git branch -D`.

    Failure mode: per-item failures are collected in `result["failures"]`
    and the loop continues with the remaining targets. Previous behaviour
    bailed at the first failure and left every later worktree on disk,
    which compounded into a hidden disk leak over many runs. Genuinely
    global failures (project_dir not configured, `git worktree list`
    itself failing) still short-circuit — we can't sensibly proceed.
    """
    result = {"removed": [], "failures": []}
    if coord.config.project_dir is None:
        failure = {"reason": "project_dir not configured", "scope": "global"}
        result["failures"].append(failure)
        log_event("team_cleanup_failed", task_id=coord._task_id,
                  payload=failure)
        return result

    project_dir = str(coord.config.project_dir)
    targets = []
    worktree_list = subprocess.run(
        ["git", "-C", project_dir, "worktree", "list", "--porcelain"],
        capture_output=True, text=True, timeout=30,
    )
    if worktree_list.returncode != 0:
        failure = {"reason": "could not list git worktrees",
                   "scope": "global",
                   "command": "git worktree list",
                   "returncode": worktree_list.returncode,
                   "stdout": (worktree_list.stdout or "")[:500],
                   "stderr": (worktree_list.stderr or "")[:500]}
        result["failures"].append(failure)
        log_event("team_cleanup_failed", task_id=coord._task_id,
                  payload=failure)
        return result

    registered_worktrees = set()
    for line in (worktree_list.stdout or "").splitlines():
        if line.startswith("worktree "):
            try:
                registered_worktrees.add(str(Path(line[9:]).resolve()))
            except OSError:
                registered_worktrees.add(line[9:])

    def _record_item_failure(item: dict, agent_id, failure: dict) -> None:
        result["failures"].append(failure)
        log_event("team_cleanup_failed", task_id=coord._task_id,
                  agent_id=agent_id if isinstance(agent_id, str) else None,
                  payload=failure)

    # Preflight pass: validate every target. Skip-and-continue on any
    # per-item failure so later targets still get processed.
    for item in merged:
        workdir = item.get("workdir")
        branch = item.get("branch")
        agent_id = item.get("agent_id")
        if not workdir or not branch:
            _record_item_failure(item, agent_id, {
                "specialist": item.get("specialist"),
                "agent_id": agent_id,
                "workdir": workdir,
                "branch": branch,
                "reason": "missing cleanup target"})
            continue

        workdir_path = Path(str(workdir))
        try:
            resolved_workdir = str(workdir_path.resolve())
        except OSError:
            resolved_workdir = str(workdir_path)
        if resolved_workdir not in registered_worktrees:
            _record_item_failure(item, agent_id, {
                "specialist": item.get("specialist"),
                "agent_id": agent_id,
                "workdir": str(workdir),
                "branch": str(branch),
                "reason": "worktree is not registered"})
            continue

        branch_ref = f"refs/heads/{branch}"
        branch_check = subprocess.run(
            ["git", "-C", project_dir, "show-ref", "--verify", "--quiet",
             branch_ref],
            capture_output=True, text=True, timeout=30,
        )
        if branch_check.returncode != 0:
            _record_item_failure(item, agent_id, {
                "specialist": item.get("specialist"),
                "agent_id": agent_id,
                "workdir": str(workdir),
                "branch": str(branch),
                "reason": "branch is not present",
                "command": "git show-ref --verify",
                "returncode": branch_check.returncode})
            continue

        targets.append((item, workdir, branch, agent_id))

    # Action pass: remove worktree + delete branch for each preflighted
    # target. Continue past per-item failures.
    for item, workdir, branch, agent_id in targets:
        remove = subprocess.run(
            ["git", "-C", project_dir, "worktree", "remove", str(workdir)],
            capture_output=True, text=True, timeout=30,
        )
        if remove.returncode != 0:
            _record_item_failure(item, agent_id, {
                "specialist": item.get("specialist"),
                "agent_id": agent_id,
                "workdir": str(workdir),
                "branch": str(branch),
                "command": "git worktree remove",
                "returncode": remove.returncode,
                "stdout": (remove.stdout or "")[:500],
                "stderr": (remove.stderr or "")[:500]})
            continue

        delete = subprocess.run(
            ["git", "-C", project_dir, "branch", "-D", str(branch)],
            capture_output=True, text=True, timeout=30,
        )
        if delete.returncode != 0:
            # Worktree IS already gone at this point — record explicitly
            # so the operator knows the branch is the only thing leaked.
            _record_item_failure(item, agent_id, {
                "specialist": item.get("specialist"),
                "agent_id": agent_id,
                "workdir": str(workdir),
                "branch": str(branch),
                "command": "git branch -D",
                "returncode": delete.returncode,
                "stdout": (delete.stdout or "")[:500],
                "stderr": (delete.stderr or "")[:500],
                "partial": "worktree_removed_branch_left"})
            continue

        result["removed"].append({
            "specialist": item.get("specialist"),
            "agent_id": agent_id,
            "workdir": str(workdir),
            "branch": str(branch),
        })

    return result
