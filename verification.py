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

What the actual safety gate is — be explicit about this:
The verifier emits VERIFY_PASS or VERIFY_FAIL based on its own runtime
check, but that verdict is *model-vs-model* judgment. The genuine
regression net is the `test_*.py` run inside `maybe_auto_commit`: if any
test fails after the auto-commit, we revert. Earlier doc framing
described "VERIFY_PASS" as the safety story; the reality is the
verifier is a confidence boost on top of a regression-test gate. If
this distinction matters to your decision (autonomy, auto-commit), trust
the regression tests, not the verifier line.

Coordinator keeps thin wrapper methods that delegate here, so external
callers and tests can keep using `coord._run_verifier(...)` /
`coord._maybe_auto_commit(...)` unchanged. Reading flow for a fresh
agent: open this file to understand the full PASS/FAIL/commit/revert
pipeline in one place.
"""
from __future__ import annotations

import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Literal, Optional

from store import get_agent, log_event

if TYPE_CHECKING:
    from coordinator import Coordinator


# ============================================================
# Verdict — single typed result shape for everything verifier-shaped
# ============================================================

@dataclass
class Verdict:
    """Outcome of a verifier run.

    Replaces the previous ad-hoc shapes (bool / "[Verifier: PASS] ..."
    string / dict-with-seven-key-names) that `specialist_verdict_passed`
    had to defensively shape-match. Producers now construct Verdict
    directly; consumers check `verdict.passed` or read named fields.

    `as_user_line()` reproduces the original `[Verifier: PASS] ...`
    text so the user-facing result string stays the same as before.
    """
    verdict: Literal["pass", "fail", "unknown"]
    summary: str = ""
    command: str = ""
    output: str = ""
    discrepancy: str = ""

    @classmethod
    def from_message(cls, kind: str, data: dict) -> "Verdict":
        if kind == "verify_pass":
            return cls(
                verdict="pass",
                summary=data.get("summary", ""),
                command=data.get("command", ""),
                output=(data.get("output", "") or "")[:400],
            )
        if kind == "verify_fail":
            return cls(
                verdict="fail",
                summary=data.get("summary", ""),
                command=data.get("command", ""),
                output=(data.get("output", "") or "")[:400],
                discrepancy=data.get("discrepancy", ""),
            )
        return cls(verdict="unknown", summary="(unrecognized verifier message)")

    @classmethod
    def could_not_spawn(cls) -> "Verdict":
        return cls(
            verdict="unknown",
            summary="verifier could not be spawned (budget?)",
        )

    @classmethod
    def no_verdict(cls) -> "Verdict":
        return cls(
            verdict="unknown",
            summary="verifier exited without emitting VERIFY_PASS or VERIFY_FAIL",
        )

    @classmethod
    def workdir_missing(cls) -> "Verdict":
        return cls(verdict="unknown", summary="specialist workdir missing")

    @property
    def passed(self) -> bool:
        return self.verdict == "pass"

    def as_user_line(self) -> str:
        """The original `[Verifier: PASS] ...` text format — preserved so
        the user-facing run summary doesn't change shape."""
        if self.verdict == "pass":
            label = "PASS"
        elif self.verdict == "fail":
            label = "FAIL"
        elif "could not be spawned" in self.summary:
            return ("[Verifier could not be spawned (budget?). "
                    "No independent verification.]")
        else:
            label = "NO VERDICT"
        line = f"[Verifier: {label}] {self.summary}"
        if self.discrepancy:
            line += f"\n  discrepancy: {self.discrepancy}"
        if self.command:
            line += f"\n  command: {self.command}"
        if self.output:
            line += f"\n  output: {self.output[:400]}"
        return line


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
      {"agent_id": ..., "workdir": ..., "verdict": Verdict, "summary": str}
    The `verdict` field is the Verdict object; `summary` is the
    user-facing string form for the merge log.
    """
    child = get_agent(child_id) or {}
    workdir = child.get("workdir")
    if workdir:
        verdict = await run_verifier(
            coord,
            child_task,
            child_result,
            workdir_override=Path(workdir),
            verifier_context=f"specialist {child_id[-6:]}",
        )
    else:
        verdict = Verdict.workdir_missing()
    data = {
        "agent_id": child_id,
        "workdir": workdir,
        "verdict": verdict,
        "summary": verdict.as_user_line()[:1000],
    }
    # Event payloads have to be JSON-serializable; expand the Verdict.
    log_event("specialist_verifier_done", task_id=coord._task_id,
              agent_id=child_id,
              payload={"agent_id": child_id, "workdir": workdir,
                       "verdict": verdict.verdict,
                       "summary": data["summary"]})
    return data


async def run_verifier(
    coord: "Coordinator",
    original_task: str,
    worker_result: str,
    workdir_override: Optional[Path] = None,
    verifier_context: str = "task",
) -> Verdict:
    """Spawn the verifier agent, drive its protocol stream, return a Verdict.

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
        return Verdict.could_not_spawn()
    agent = coord._active_agents[verifier_id]
    verdict: Optional[Verdict] = None
    accepted_terminal = False
    tool_call_count = 0
    # Same per-loop tool-call cap as the dispatcher and driver, with a
    # per-role override if the verifier role config sets `tool_call_cap`.
    cap = (getattr(agent, "role_config", None) or {}).get(
        "tool_call_cap", coord.config.tool_call_cap)
    async for msg in agent.stream():
        coord._render_message(agent, msg)
        if msg.kind == "verify_pass":
            verdict = Verdict.from_message(msg.kind, msg.data)
            log_event("verifier_pass", task_id=coord._task_id,
                      agent_id=verifier_id, payload=msg.data)
            accepted_terminal = True
            break
        elif msg.kind == "verify_fail":
            verdict = Verdict.from_message(msg.kind, msg.data)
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
            if tool_call_count > cap:
                log_event("agent_killed_runaway", task_id=coord._task_id,
                          agent_id=verifier_id,
                          payload={"reason": f"verifier exceeded {cap} tool calls",
                                   "tool_call_count": tool_call_count,
                                   "cap": cap})
                await agent.kill()
                break
    if accepted_terminal:
        await coord._finish_accepted_agent(agent)
    coord._account_agent_tokens(agent)
    coord._active_agents.pop(verifier_id, None)
    if verdict is None:
        verdict = Verdict.no_verdict()
        log_event("verifier_no_verdict", task_id=coord._task_id,
                  agent_id=verifier_id, payload={})
    return verdict


# ============================================================
# Auto-commit + regression-revert
# ============================================================

def maybe_auto_commit(
    coord: "Coordinator", original_task: str, verdict: Verdict,
) -> str:
    """Stage and commit project_dir changes when the verifier returned PASS.

    Only fires when ALL of these hold:
      - config.auto_commit is True
      - config.project_dir is set
      - verdict.passed is True
      - project_dir is a git repo
      - there ARE uncommitted changes to commit

    After a successful commit, runs every `test_*.py` in project_dir as
    a regression net. If any fails, `git revert --no-edit <sha>` to
    undo the change (non-destructive: a new revert commit is added).
    The regression-test pass is the *actual* safety gate; the verifier
    verdict is advisory.

    Returns a one-line status string to be appended to the task result.
    """
    if not coord.config.auto_commit:
        return ""
    if not coord.config.project_dir:
        return ""
    if not verdict.passed:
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
    v_summary = verdict.summary[:300]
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
