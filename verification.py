"""Verifier, auto-commit, and regression-revert helpers used by Coordinator.

These three concerns hang together — they're all about deciding whether a
worker's claimed change is actually correct and whether to ship it:

  - `build_verifier_prompt`  : the system+task message handed to a verifier
  - `run_verifier`           : spawn the verifier agent, parse PASS/FAIL
  - `verify_specialist_child`: same, but scoped to a TEAM specialist's
                               worktree (used during TEAM merge flow)
  - `maybe_auto_commit`      : on verifier PASS, git-commit the change AND
                               run regression tests; if any test fails,
                               `git revert` the commit so we don't ship
                               a regression on top of a verified claim

Coordinator keeps thin wrapper methods that delegate here, so external
callers and tests can keep using `coord._run_verifier(...)` /
`coord._maybe_auto_commit(...)` unchanged. Reading flow for a fresh
agent: open this file to understand the full PASS/FAIL/commit/revert
pipeline in one place.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Optional

from store import get_agent, log_event

if TYPE_CHECKING:
    from coordinator import Coordinator


# ============================================================
# Prompt builder (pure)
# ============================================================

def build_verifier_prompt(original_task: str, worker_result: str) -> str:
    """Compose the verifier's task prompt from the original task + worker output.

    Embeds the worker's TASK_COMPLETE summary so the verifier can see what
    was claimed. Includes Windows-native command guidance because we hit
    real failures when verifier agents tried `bash -lc`-style invocations
    on Windows hosts (see CONTEXT.md / verifier_windows_guidance test).
    """
    return (
        "A worker agent just attempted this task. You are the VERIFIER. "
        "Run a real runtime check and report PASS or FAIL.\n\n"
        "=== ORIGINAL TASK ===\n"
        f"{original_task}\n\n"
        "=== WORKER'S TASK_COMPLETE SUMMARY ===\n"
        f"{worker_result[:3000]}\n\n"
        "Now verify per the protocol. On Windows, use native commands: "
        "py for Python, PowerShell-native commands, direct HTTP checks, "
        "and git diff --check. Do not run literal bash -lc, explore for "
        "bash/sh paths, or loop over shell discovery; if a direct native "
        "check fails, emit VERIFY_FAIL with its output. Output exactly ONE of "
        "VERIFY_PASS: {...} or "
        "VERIFY_FAIL: {...} as specified."
    )


# ============================================================
# Verifier execution
# ============================================================

async def verify_specialist_child(
    coord: "Coordinator", child_id: str, child_task: str, child_result: str,
) -> dict:
    """Run the verifier inside a TEAM specialist's worktree.

    Returns a dict shaped for the merge step:
      {"agent_id": ..., "workdir": ..., "verdict": "PASS"|"FAIL", "summary": ...}
    """
    child = get_agent(child_id) or {}
    workdir = child.get("workdir")
    verdict = "[Verifier: NO VERDICT] specialist workdir missing"
    if workdir:
        verdict = await run_verifier(
            coord,
            child_task,
            child_result,
            workdir_override=Path(workdir),
            verifier_context=f"specialist {child_id[-6:]}",
        )
    passed = verdict.startswith("[Verifier: PASS]")
    data = {
        "agent_id": child_id,
        "workdir": workdir,
        "verdict": "PASS" if passed else "FAIL",
        "summary": verdict[:1000],
    }
    log_event("specialist_verifier_done", task_id=coord._task_id,
              agent_id=child_id, payload=data)
    return data


async def run_verifier(
    coord: "Coordinator",
    original_task: str,
    worker_result: str,
    workdir_override: Optional[Path] = None,
    verifier_context: str = "task",
) -> str:
    """Spawn the verifier agent, drive its protocol stream, return a verdict line.

    Returns one of:
      "[Verifier: PASS] <summary>\n  command: ...\n  output: ..."
      "[Verifier: FAIL] <summary>\n  discrepancy: ...\n  command: ...\n  output: ..."
      "[Verifier: NO VERDICT] verifier exited without emitting VERIFY_PASS or VERIFY_FAIL"
      "[Verifier could not be spawned (budget?). No independent verification.]"

    `workdir_override` lets a TEAM merge run the verifier inside a
    specialist's worktree; SOLO runs leave it None to use project_dir.
    """
    prompt = build_verifier_prompt(original_task, worker_result)
    log_event("verifier_started", task_id=coord._task_id,
              payload={"task_preview": original_task[:200],
                       "context": verifier_context,
                       "workdir": str(workdir_override)
                                  if workdir_override else None})
    verifier_id = await coord._spawn_agent(
        role="verifier", prompt=prompt, depth=0,
        parent_agent_id=None,
        workdir_override=workdir_override,
    )
    if not verifier_id:
        return "[Verifier could not be spawned (budget?). No independent verification.]"
    agent = coord._active_agents[verifier_id]
    verdict_line = ""
    accepted_terminal = False
    tool_call_count = 0
    # Lift coordinator's tool-call hard cap so the verifier can't grind
    # tokens in a loop either. Same constant, same enforcement model.
    from coordinator import TOOL_CALL_HARD_CAP
    async for msg in agent.stream():
        coord._render_message(agent, msg)
        if msg.kind == "verify_pass":
            verdict_line = (f"[Verifier: PASS] {msg.data.get('summary','')}\n"
                            f"  command: {msg.data.get('command','')}\n"
                            f"  output: {msg.data.get('output','')[:400]}")
            log_event("verifier_pass", task_id=coord._task_id,
                      agent_id=verifier_id, payload=msg.data)
            accepted_terminal = True
            break
        elif msg.kind == "verify_fail":
            verdict_line = (f"[Verifier: FAIL] {msg.data.get('summary','')}\n"
                            f"  discrepancy: {msg.data.get('discrepancy','')}\n"
                            f"  command: {msg.data.get('command','')}\n"
                            f"  output: {msg.data.get('output','')[:400]}")
            log_event("verifier_fail", task_id=coord._task_id,
                      agent_id=verifier_id, payload=msg.data)
            accepted_terminal = True
            break
        elif msg.kind == "tool_use":
            log_event("tool_use", task_id=coord._task_id,
                      agent_id=verifier_id,
                      payload={"name": msg.data.get("name"),
                               "input": msg.data.get("input", {})})
            tool_call_count += 1
            if tool_call_count > TOOL_CALL_HARD_CAP:
                log_event("agent_killed_runaway", task_id=coord._task_id,
                          agent_id=verifier_id,
                          payload={"reason": f"verifier exceeded {TOOL_CALL_HARD_CAP} tool calls",
                                   "tool_call_count": tool_call_count})
                await agent.kill()
                break
    if accepted_terminal:
        await coord._finish_accepted_agent(agent)
    coord._account_agent_tokens(agent)
    coord._active_agents.pop(verifier_id, None)
    if not verdict_line:
        verdict_line = ("[Verifier: NO VERDICT] verifier exited without "
                        "emitting VERIFY_PASS or VERIFY_FAIL")
        log_event("verifier_no_verdict", task_id=coord._task_id,
                  agent_id=verifier_id, payload={})
    return verdict_line


# ============================================================
# Auto-commit + regression-revert
# ============================================================

def maybe_auto_commit(
    coord: "Coordinator", original_task: str, verdict: str,
) -> str:
    """Stage and commit project_dir changes when the verifier returned PASS.

    Only fires when ALL of these hold:
      - config.auto_commit is True
      - config.project_dir is set
      - verdict starts with "[Verifier: PASS]"
      - project_dir is a git repo
      - there ARE uncommitted changes to commit

    After a successful commit, runs every `test_*.py` in project_dir as
    a regression net. If any fails, `git revert --no-edit <sha>` to
    undo the change (non-destructive: a new revert commit is added).

    Returns a one-line status string to be appended to the task result.
    """
    if not coord.config.auto_commit:
        return ""
    if not coord.config.project_dir:
        return ""
    if not verdict.startswith("[Verifier: PASS]"):
        return "[auto-commit skipped: verifier did not return PASS]"
    pd = str(coord.config.project_dir)

    # Confirm it's a git repo and has changes
    st = subprocess.run(
        ["git", "-C", pd, "status", "--porcelain"],
        capture_output=True, text=True, timeout=10,
    )
    if st.returncode != 0:
        return "[auto-commit skipped: not a git repo]"
    changed = (st.stdout or "").strip()
    if not changed:
        return "[auto-commit skipped: no changes on disk]"

    first_line = original_task.split("\n", 1)[0].strip()[:60]
    # Verifier summary = first line after the "[Verifier: PASS] " prefix.
    v_summary = verdict.split("\n", 1)[0].replace("[Verifier: PASS] ", "")
    msg = (
        f"[orchestrator self-fix] {first_line}\n"
        f"\n"
        f"Task: {original_task[:600]}\n"
        f"\n"
        f"Verifier: PASS — {v_summary[:300]}\n"
        f"\n"
        f"Auto-committed by coordinator (config.auto_commit=True).\n"
        f"\n"
        f"Co-Authored-By: Codex <noreply@openai.com>"
    )
    # Stage everything modified/created in the project_dir
    subprocess.run(
        ["git", "-C", pd, "add", "-A"],
        capture_output=True, timeout=10,
    )
    commit = subprocess.run(
        ["git", "-C", pd, "commit", "-m", msg],
        capture_output=True, text=True, timeout=20,
    )
    if commit.returncode != 0:
        err = (commit.stderr or commit.stdout or "").strip()[:300]
        log_event("auto_commit_failed", task_id=coord._task_id,
                  payload={"err": err})
        return f"[auto-commit FAILED: {err}]"
    sha_proc = subprocess.run(
        ["git", "-C", pd, "rev-parse", "--short", "HEAD"],
        capture_output=True, text=True, timeout=5,
    )
    sha = (sha_proc.stdout or "").strip() or "?"
    log_event("auto_commit", task_id=coord._task_id,
              payload={"sha": sha, "first_line": first_line,
                       "changed_files": changed[:500]})

    # Regression test net: run any test_*.py files in project_dir.
    # If they fail, revert the auto-commit so we don't ship a
    # regression. This is the only thing keeping unattended SOLO
    # safe — without it, the verifier checks ONLY the just-changed
    # claim, not whether something else broke.
    test_files = sorted(Path(pd).glob("test_*.py"))
    for tf in test_files:
        r = subprocess.run(
            [sys.executable, str(tf.name)],
            cwd=pd, capture_output=True, text=True, timeout=120,
        )
        if r.returncode != 0:
            err_tail = ((r.stderr or "") + (r.stdout or ""))[-600:]
            # Revert via a NEW commit (non-destructive).
            rev = subprocess.run(
                ["git", "-C", pd, "revert", "--no-edit", sha],
                capture_output=True, text=True, timeout=20,
            )
            if rev.returncode == 0:
                log_event("auto_commit_reverted",
                          task_id=coord._task_id,
                          payload={"sha": sha, "failed_test": tf.name,
                                   "stderr_tail": err_tail})
                return (f"[Auto-committed as {sha}, but {tf.name} "
                        f"FAILED → reverted via new commit. "
                        f"test stderr: {err_tail[:300]}]")
            else:
                # Revert failed — surface loudly. Leaves repo dirty.
                log_event("auto_commit_revert_failed",
                          task_id=coord._task_id,
                          payload={"sha": sha, "failed_test": tf.name,
                                   "revert_err": (rev.stderr or "")[:300]})
                return (f"[Auto-committed as {sha} but {tf.name} FAILED "
                        f"and REVERT also FAILED — manual cleanup needed. "
                        f"revert error: {(rev.stderr or '')[:200]}]")
    if test_files:
        log_event("auto_commit_regression_passed",
                  task_id=coord._task_id,
                  payload={"sha": sha,
                           "tests_run": [t.name for t in test_files]})
        return (f"[Auto-committed as {sha}; {len(test_files)} regression "
                f"test file(s) passed]")
    return f"[Auto-committed as {sha}; no regression tests found]"
