"""
Coordinator — central authority for one orchestrator run.

Lifecycle of a run:

  1. DISPATCH: spawn the dispatcher. It reads the task and emits ONE of:
       - dispatch_fast_path:  done. The dispatcher's answer IS the result.
       - dispatch_solo:       run a single dynamically-configured solo agent.
       - dispatch_team:       run a dynamically-configured lead agent that
                              coordinates specialists.
  2. EXECUTE: drive the chosen agent (solo or lead). Specialists are spawned
     via SPAWN_REQUEST / SPAWN_BATCH; the lead can re-prompt itself in step 3.
  3. MONITOR: in parallel with EXECUTE, a Haiku-powered monitor wakes every
     N seconds, reads the recent event log + agent state, and emits HEALTHY
     / ADVISORY / HARD_STOP. Advisories are queued to be delivered to the
     lead at its next spawn approval. HARD_STOP terminates the run.
  4. FINALIZE: write final result, kill any survivors.

Compared to step 1 this drops the always-CEO assumption — the topology of
each run is decided per-task by the dispatcher.
"""
import asyncio
import json
import os
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

import agent_driver
import dispatch
import monitor as monitor_module
import verification
import worktrees

from store import (
    init_db, create_task, update_task, get_task, get_agent,
    create_agent, update_agent,
    log_event, increment_task_tokens,
    mark_stale_running_tasks_abandoned,
    find_project_by_path,
)
from roles import (
    get_role, can_spawn, build_lead_role, build_solo_role,
    build_synth_role, DEFAULT_LEAD_SPAWNABLE,
)
from agent import Agent, AgentMessage


# Historical alias — kept so any out-of-tree code that imported
# TOOL_CALL_HARD_CAP keeps working. The live value lives on
# `CoordinatorConfig.tool_call_cap` and individual roles can override it
# via the `tool_call_cap` key in their role config dict.
TOOL_CALL_HARD_CAP = 60


def _cap_for(agent: "Agent", config: "CoordinatorConfig") -> int:
    """Resolve the per-agent tool-call cap: role override > global config.

    Tolerant of test fakes that don't carry a `role_config` — falls back
    to the global config value rather than raising.
    """
    role_config = getattr(agent, "role_config", None) or {}
    return role_config.get("tool_call_cap", config.tool_call_cap)


@dataclass
class CoordinatorConfig:
    token_budget: int = 500_000
    agent_slot_budget: int = 10
    max_depth: int = 3
    monitor_interval: float = 90.0           # seconds between monitor wakes
    monitor_advisory_threshold: int = 1      # how many advisories before HARD_STOP is allowed
    monitor_max_consecutive_failures: int = 5  # abandon the monitor after this many exception cycles
    complexity_redispatch_threshold: int = 8  # COMPLEXITY_UPDATE score that triggers re-dispatch
    # Per-loop tool-call hard cap. A normal task uses 5-30 tool calls;
    # loops use 50+. Individual roles can override via the `tool_call_cap`
    # key in their role config (e.g. reviewer roles that legitimately do
    # many Read/Grep calls).
    tool_call_cap: int = 60
    # Seconds without an agent emitting any token/event before its
    # subprocess is treated as stuck and killed.
    agent_heartbeat_timeout: float = 300.0
    workspace_root: Path = Path(tempfile.gettempdir()) / "orchestrator-workspaces"
    # If set, ALL agents on this run use this directory as their working
    # directory instead of an isolated empty workdir under workspace_root.
    # Use this to point the orchestrator at a real codebase ("self-
    # improvement" mode). Agents have full Edit/Write/Bash access here.
    project_dir: Optional[Path] = None
    # When project_dir is a git repo AND the verifier returns VERIFY_PASS,
    # auto-commit the worker's changes. Off by default — explicit opt-in
    # only. With this off, the changes stay uncommitted for human review.
    auto_commit: bool = False
    # If set, _create_specialist_worktree will create per-specialist git
    # worktrees under this root so parallel agents get isolated copies of
    # the working tree without conflicting on the same files.
    worktree_root: Optional[Path] = None


@dataclass
class _AdvisoryQueue:
    """Pending monitor advisories that haven't yet been delivered to the lead."""
    pending: list[dict] = field(default_factory=list)
    delivered: list[dict] = field(default_factory=list)
    advisory_count_by_concern: dict[str, int] = field(default_factory=dict)

    def queue(self, advisory: dict) -> None:
        self.pending.append(advisory)
        c = advisory.get("concern", "other")
        self.advisory_count_by_concern[c] = \
            self.advisory_count_by_concern.get(c, 0) + 1
        # In SOLO the queue never drains (no spawn approvals), so the
        # operator would otherwise never see advisories. Always echo to
        # console; drain semantics are unchanged.
        try:
            print(f"[monitor] ADVISORY: {c} — "
                  f"{advisory.get('recommendation','')}")
        except Exception:
            pass

    def drain(self) -> list[dict]:
        out = self.pending
        self.delivered.extend(out)
        self.pending = []
        return out


@dataclass
class Coordinator:
    config: CoordinatorConfig = field(default_factory=CoordinatorConfig)
    _active_agents: dict[str, Agent] = field(default_factory=dict)
    _task_id: Optional[str] = None
    _dynamic_roles: dict = field(default_factory=dict)
    _advisories: _AdvisoryQueue = field(default_factory=_AdvisoryQueue)
    _hard_stop_reason: Optional[str] = None
    _accounted_tokens: dict[str, int] = field(default_factory=dict)
    _original_task: Optional[str] = None
    _complexity_redispatched: bool = False

    # ============================================================
    # Top-level entrypoint
    # ============================================================
    async def run_task(self, description: str) -> str:
        init_db()
        # Sweep up any tasks left in 'running'/'dispatching' from a
        # previous coordinator process that crashed. We can't resume
        # them (in-memory state is gone), but marking them 'abandoned'
        # stops the dashboard from claiming they're live. Honest skeleton
        # — real resume requires checkpointing in-memory orchestration
        # state, which Phase 4+ work.
        stale = mark_stale_running_tasks_abandoned()
        if stale:
            log_event("startup_recovered_stale_tasks",
                      payload={"abandoned_task_ids": stale,
                               "count": len(stale)})
        self.config.workspace_root.mkdir(parents=True, exist_ok=True)
        if self.config.project_dir is not None:
            if not self.config.project_dir.is_dir():
                raise ValueError(
                    f"project_dir does not exist: {self.config.project_dir}")

        # If the configured project_dir matches a registered project,
        # tag the task with project_id so the dashboard can filter and
        # group runs by project (Phase 3c).
        project_id = None
        if self.config.project_dir is not None:
            project = find_project_by_path(str(self.config.project_dir))
            if project:
                project_id = project["id"]
        self._task_id = create_task(
            description=description,
            token_budget=self.config.token_budget,
            agent_slot_budget=self.config.agent_slot_budget,
            max_depth=self.config.max_depth,
            project_id=project_id,
        )
        self._original_task = description
        update_task(self._task_id, status="dispatching")
        log_event("task_started", task_id=self._task_id,
                  payload={"description": description,
                           "project_dir": str(self.config.project_dir)
                                          if self.config.project_dir else None,
                           "launch_id": os.environ.get(
                               "ORCHESTRATOR_LAUNCH_ID", "") or None})

        # Step 1: dispatch
        decision_kind, decision_data = await dispatch.run_dispatcher(
            self, description)
        update_task(self._task_id, dispatch_decision=decision_kind,
                    topology=json.dumps(decision_data))
        log_event("dispatch_complete", task_id=self._task_id,
                  payload={"decision": decision_kind,
                           "data_preview": str(decision_data)[:500]})

        # Step 2: execute based on decision
        if decision_kind == "fast_path":
            result = decision_data.get("answer", "")
            update_task(self._task_id, status="done", result=result)
            log_event("task_done", task_id=self._task_id,
                      payload={"path": "fast_path",
                               "result": result[:1000]})
            return result

        # Refuse TEAM in project_dir (self-improvement) runs unless the
        # caller explicitly configured isolated worktrees.
        team_in_project_dir_without_worktrees = (
            decision_kind == "team"
            and self.config.project_dir is not None
            and self.config.worktree_root is None
        )
        if team_in_project_dir_without_worktrees:
            msg = (
                "[Refused] The dispatcher routed this task to TEAM mode, "
                "but TEAM is disabled for self-improvement runs unless "
                "WORKTREE_ROOT is set. Multiple parallel specialists "
                "writing to the same shared project directory would race "
                "on shared files."
            )
            log_event("team_refused_in_project_dir", task_id=self._task_id,
                      payload={"project_dir": str(self.config.project_dir)})
            update_task(self._task_id, status="done", result=msg)
            log_event("task_done", task_id=self._task_id,
                      payload={"path": "team_refused", "result": msg[:1000]})
            return msg

        # SOLO and TEAM both need the monitor running alongside execution.
        update_task(self._task_id, status="running")
        monitor_task = asyncio.create_task(monitor_module.monitor_loop(self))

        try:
            if decision_kind == "solo":
                result = await dispatch.run_solo(
                    self, description, decision_data)
            elif decision_kind == "team":
                result = await dispatch.run_team(
                    self, description, decision_data)
            else:
                result = f"unknown dispatch decision: {decision_kind}"

            # On project_dir tasks (self-improvement), spawn an
            # independent verifier whose only job is to actually run a
            # runtime check. Workers tend to pick the cheapest verification
            # that trivially passes (ast.parse) — the verifier is required
            # to do better. The verifier's verdict is appended to the
            # final result so the user sees PASS / FAIL alongside the
            # worker's claim.
            if (self.config.project_dir is not None
                    and decision_kind in ("solo", "team")
                    and not self._hard_stop_reason):
                verdict = await verification.run_verifier(
                    self, description, result)
                result = result + "\n\n" + verdict.as_user_line()
                # Auto-commit (opt-in via config). Only fires if the
                # verifier passed AND the regression-test gate passes;
                # the latter is the actual safety net.
                commit_note = verification.maybe_auto_commit(
                    self, description, verdict)
                if commit_note:
                    result = result + "\n" + commit_note
        finally:
            monitor_task.cancel()
            try:
                await monitor_task
            except asyncio.CancelledError:
                pass
            await self._kill_all()

        if self._hard_stop_reason:
            update_task(self._task_id, status="killed",
                        result=f"HARD_STOP: {self._hard_stop_reason}")
            return f"[killed by monitor: {self._hard_stop_reason}]\n\n{result}"

        update_task(self._task_id, status="done", result=result)
        log_event("task_done", task_id=self._task_id,
                  payload={"result": result[:2000]})
        return result

    # Dispatch / solo / team / drive_agent / synth / re-dispatch have
    # moved to `dispatch.py` and `agent_driver.py`. Run-lifecycle code
    # here calls dispatch.run_dispatcher, dispatch.run_solo,
    # dispatch.run_team, dispatch.synthesize_lead,
    # dispatch.redispatch_with_partial, and agent_driver.drive_agent.


    # ============================================================
    # Spawning — central authority for budget/depth/permission checks
    # ============================================================
    async def _spawn_agent(
        self,
        role: str,
        prompt: str,
        depth: int,
        parent_agent_id: Optional[str],
        resume_session_id: Optional[str] = None,
        workdir_override: Optional[Path] = None,
    ) -> Optional[str]:
        assert self._task_id
        task = get_task(self._task_id)
        if not task:
            return None

        if task["agent_slots_used"] >= task["agent_slot_budget"]:
            log_event("spawn_denied", task_id=self._task_id,
                      agent_id=parent_agent_id,
                      payload={"reason": "agent_slot_budget exhausted",
                               "requested_role": role})
            return None
        if task["tokens_used"] >= task["token_budget"]:
            log_event("spawn_denied", task_id=self._task_id,
                      agent_id=parent_agent_id,
                      payload={"reason": "token_budget exhausted",
                               "requested_role": role})
            return None
        if depth > task["max_depth"]:
            log_event("spawn_denied", task_id=self._task_id,
                      agent_id=parent_agent_id,
                      payload={"reason": f"max_depth ({task['max_depth']}) exceeded",
                               "requested_role": role})
            return None

        try:
            get_role(role, self._dynamic_roles)
        except KeyError as e:
            log_event("spawn_denied", task_id=self._task_id,
                      agent_id=parent_agent_id,
                      payload={"reason": str(e), "requested_role": role})
            return None

        # Permission check (skip for the root spawn — dispatcher / lead / solo)
        if parent_agent_id is not None:
            parent = get_agent(parent_agent_id)
            if parent and not can_spawn(parent["role"], role,
                                        self._dynamic_roles):
                log_event("spawn_denied", task_id=self._task_id,
                          agent_id=parent_agent_id,
                          payload={"reason": f"role '{parent['role']}' may not spawn '{role}'",
                                   "requested_role": role})
                return None

        agent_id = create_agent(
            task_id=self._task_id, role=role, depth=depth,
            parent_agent_id=parent_agent_id,
        )
        if workdir_override is not None:
            # Caller (typically TEAM lead spawning a specialist into its
            # own git worktree) explicitly provided the workdir.
            workdir = workdir_override
        elif self.config.project_dir is not None:
            # Self-improvement mode: every agent shares the project directory.
            workdir = self.config.project_dir
        else:
            workdir = self.config.workspace_root / self._task_id / agent_id
        update_agent(agent_id, workdir=str(workdir))

        log_event("spawn_approved", task_id=self._task_id,
                  agent_id=parent_agent_id,
                  payload={"new_agent_id": agent_id, "role": role,
                           "depth": depth})

        agent = Agent(
            agent_id=agent_id,
            task_id=self._task_id,
            role=role,
            depth=depth,
            prompt=prompt,
            workdir=workdir,
            parent_agent_id=parent_agent_id,
            heartbeat_timeout=self.config.agent_heartbeat_timeout,
            dynamic_roles=self._dynamic_roles,
            resume_session_id=resume_session_id,
        )
        try:
            await agent.start()
        except Exception as e:
            update_agent(agent_id, status="failed", finished_at=time.time())
            log_event("agent_start_failed", task_id=self._task_id,
                      agent_id=agent_id,
                      payload={"role": role, "error": str(e)[:500]})
            return None
        self._active_agents[agent_id] = agent
        return agent_id


    def _is_lead(self, role: str) -> bool:
        cfg = self._dynamic_roles.get(role)
        return bool(cfg and cfg.get("_dynamic") and cfg.get("can_request_agents"))

    # (e.g. `patch("coordinator.verification.run_verifier", ...)`).
    #
    # Monitor loop is in monitor.py; called from run_task as
    # monitor_module.monitor_loop(self).
    # ============================================================
    # Cleanup + render
    # ============================================================
    async def _finish_accepted_agent(self, agent: Agent) -> None:
        finisher = getattr(agent, "finish_accepted", None)
        if finisher is not None:
            await finisher()

    def _account_agent_tokens(self, agent: Agent) -> None:
        used = max(0, int(agent.tokens_used or 0))
        already = self._accounted_tokens.get(agent.agent_id, 0)
        delta = used - already
        # update_agent is writer-unique per agent so a plain write is fine.
        update_agent(agent.agent_id, tokens_used=used)
        if delta <= 0:
            return
        # Atomic UPDATE — concurrent SPAWN_BATCH siblings would otherwise
        # read the same baseline and clobber each other's increments.
        if self._task_id:
            increment_task_tokens(self._task_id, delta)
        self._accounted_tokens[agent.agent_id] = used

    async def _kill_all(self) -> None:
        for aid, agent in list(self._active_agents.items()):
            try:
                await agent.kill()
            except Exception:
                pass
            self._active_agents.pop(aid, None)

    def _stdout_prefers_ascii(self) -> bool:
        encoding = getattr(sys.stdout, "encoding", None) or ""
        return "utf" not in encoding.lower()

    def _console_print(self, line: str) -> None:
        try:
            print(line)
        except UnicodeEncodeError:
            encoding = getattr(sys.stdout, "encoding", None) or "ascii"
            safe = line.encode(encoding, errors="backslashreplace").decode(encoding)
            print(safe)

    def _render_message(self, agent: Agent, msg: AgentMessage) -> None:
        ascii_console = self._stdout_prefers_ascii()
        tool_marker = "TOOL" if ascii_console else "⚙"
        spawn_arrow = "->" if ascii_console else "→"
        ellipsis = "..." if ascii_console else "…"
        complete_marker = "[OK]" if ascii_console else "✓"
        escalate_marker = "WARN" if ascii_console else "⚠"
        complexity_marker = "DELTA" if ascii_console else "Δ"
        error_marker = "ERROR" if ascii_console else "✗"
        prefix = f"[{agent.role}@d{agent.depth} {agent.agent_id[-6:]}]"
        if msg.kind == "text":
            text = msg.content.strip()
            if text:
                self._console_print(f"{prefix} {text[:300]}")
        elif msg.kind == "tool_use":
            name = msg.data.get("name", "?")
            inp = msg.data.get("input", {}) or {}
            # Concise per-tool summary (file path for Read/Write/Edit,
            # command for Bash, etc).
            target = (inp.get("file_path") or inp.get("path")
                      or inp.get("pattern") or inp.get("command")
                      or inp.get("description") or "")
            target = str(target).replace("\n", " ")
            if len(target) > 90:
                target = target[:87] + ellipsis
            self._console_print(
                f"{prefix} {tool_marker} {name}{('  ' + target) if target else ''}"
            )
        elif msg.kind == "spawn_request":
            self._console_print(f"{prefix} SPAWN{spawn_arrow} {msg.data.get('role')}: "
                                f"{msg.data.get('task','')[:120]}")
        elif msg.kind == "spawn_batch":
            roles = [r.get("role") for r in msg.data.get("requests", [])]
            self._console_print(f"{prefix} SPAWN_BATCH{spawn_arrow} {roles} (concurrent)")
        elif msg.kind == "complete":
            self._console_print(f"{prefix} {complete_marker} COMPLETE")
        elif msg.kind == "escalate":
            self._console_print(
                f"{prefix} {escalate_marker} ESCALATE: {msg.data.get('reason','')[:200]}"
            )
        elif msg.kind in ("dispatch_fast_path", "dispatch_solo", "dispatch_team"):
            kind_short = msg.kind.replace("dispatch_", "")
            self._console_print(f"{prefix} DISPATCH {spawn_arrow} {kind_short.upper()}")
        elif msg.kind == "complexity":
            self._console_print(f"{prefix} {complexity_marker} complexity={msg.data.get('score')}")
        elif msg.kind == "protocol_error":
            marker = msg.data.get("marker", "?")
            self._console_print(
                f"{prefix} {error_marker} PROTOCOL_ERROR ({marker}) — "
                f"agent emitted the marker but its body did not parse"
            )
        elif msg.kind == "error":
            self._console_print(f"{prefix} {error_marker} ERROR: {msg.content[:200]}")
