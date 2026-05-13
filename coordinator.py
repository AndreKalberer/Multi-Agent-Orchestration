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

import verification
import worktrees

from store import (
    init_db, create_task, update_task, get_task, get_agent,
    create_agent, update_agent, list_agents_for_task,
    log_event, recent_events, increment_task_tokens,
)
from roles import (
    get_role, can_spawn, build_lead_role, build_solo_role,
    build_synth_role, DEFAULT_LEAD_SPAWNABLE,
)
from agent import Agent, AgentMessage


# Safety net for any per-agent stream loop: kill agents that loop on
# tools without progressing. A normal task uses 5-30 tool calls; loops
# use 50+. Applied uniformly in _drive_agent, _run_dispatcher, the
# monitor loop, and verification.run_verifier.
TOOL_CALL_HARD_CAP = 60


@dataclass
class CoordinatorConfig:
    token_budget: int = 500_000
    agent_slot_budget: int = 10
    max_depth: int = 3
    monitor_interval: float = 90.0           # seconds between monitor wakes
    monitor_advisory_threshold: int = 1      # how many advisories before HARD_STOP is allowed
    complexity_redispatch_threshold: int = 8  # COMPLEXITY_UPDATE score that triggers re-dispatch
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
        self.config.workspace_root.mkdir(parents=True, exist_ok=True)
        if self.config.project_dir is not None:
            if not self.config.project_dir.is_dir():
                raise ValueError(
                    f"project_dir does not exist: {self.config.project_dir}")

        self._task_id = create_task(
            description=description,
            token_budget=self.config.token_budget,
            agent_slot_budget=self.config.agent_slot_budget,
            max_depth=self.config.max_depth,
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
        decision_kind, decision_data = await self._run_dispatcher(description)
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
        monitor_task = asyncio.create_task(self._monitor_loop())

        try:
            if decision_kind == "solo":
                result = await self._run_solo(description, decision_data)
            elif decision_kind == "team":
                result = await self._run_team(description, decision_data)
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
                verdict = await self._run_verifier(description, result)
                result = result + "\n\n" + verdict
                # Auto-commit (opt-in via config). Only fires if the
                # verifier returned PASS and there are changes on disk.
                commit_note = self._maybe_auto_commit(description, verdict)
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

    # ============================================================
    # Dispatcher
    # ============================================================
    async def _run_dispatcher(self, description: str) -> tuple[str, dict]:
        """Run the dispatcher and return (decision_kind, data)."""
        agent_id = await self._spawn_agent(
            role="dispatcher",
            prompt=description,
            depth=0,
            parent_agent_id=None,
        )
        if not agent_id:
            # Degenerate fallback — dispatcher couldn't even start
            return ("fast_path",
                    {"answer": "[dispatcher failed to start; cannot run]"})

        agent = self._active_agents[agent_id]
        decided = False
        decision = ("fast_path", {"answer": "[dispatcher returned no decision]"})
        tool_call_count = 0
        async for msg in agent.stream():
            self._render_message(agent, msg)
            if msg.kind == "dispatch_fast_path":
                decision = ("fast_path", {"answer": msg.content})
                decided = True
                break
            elif msg.kind == "dispatch_solo":
                decision = ("solo", msg.data)
                decided = True
                break
            elif msg.kind == "dispatch_team":
                decision = ("team", msg.data)
                decided = True
                break
            elif msg.kind == "tool_use":
                # Same logging as _drive_agent — dispatchers run in their
                # own loop and previously dropped these on the floor.
                log_event("tool_use", task_id=self._task_id, agent_id=agent_id,
                          payload={"name": msg.data.get("name"),
                                   "input": msg.data.get("input", {})})
                tool_call_count += 1
                if tool_call_count > TOOL_CALL_HARD_CAP:
                    log_event("agent_killed_runaway", task_id=self._task_id,
                              agent_id=agent_id,
                              payload={"reason": f"dispatcher exceeded {TOOL_CALL_HARD_CAP} tool calls",
                                       "tool_call_count": tool_call_count})
                    await agent.kill()
                    break
            elif msg.kind == "error":
                log_event("dispatcher_error", task_id=self._task_id,
                          agent_id=agent_id,
                          payload={"text": msg.content[:500]})

        if decided:
            await self._finish_accepted_agent(agent)

        # Fallback: dispatcher produced text but forgot the protocol marker.
        # Common when it gets distracted by tool use. Don't lose the work —
        # treat the raw output as a FAST_PATH answer.
        if not decided and agent.full_output.strip():
            decision = ("fast_path", {"answer": agent.full_output.strip()})
            log_event("dispatcher_no_marker_fallback",
                      task_id=self._task_id, agent_id=agent_id,
                      payload={"output_preview": agent.full_output[:300]})

        # Account for dispatcher tokens
        self._account_agent_tokens(agent)
        self._active_agents.pop(agent_id, None)
        return decision

    # ============================================================
    # Solo execution
    # ============================================================
    async def _run_solo(self, description: str, data: dict) -> str:
        role_name = data.get("role_name", "solo")
        if role_name != "creative_task_scout":
            self._dynamic_roles[role_name] = build_solo_role(
                role_name=role_name,
                system_prompt=data.get("system_prompt", ""),
                allowed_tools=data.get("allowed_tools", []),
                token_budget=data.get("token_budget", 80_000),
            )
        agent_id = await self._spawn_agent(
            role=role_name, prompt=description, depth=0,
            parent_agent_id=None,
        )
        if not agent_id:
            return "[failed to spawn solo agent]"
        return await self._drive_agent(agent_id)

    # ============================================================
    # Team execution
    # ============================================================
    async def _run_team(self, description: str, data: dict) -> str:
        lead_cfg = data.get("lead", {})
        lead_role = lead_cfg.get("role_name", "lead")
        self._dynamic_roles[lead_role] = build_lead_role(
            role_name=lead_role,
            system_prompt=lead_cfg.get("system_prompt", ""),
            token_budget=lead_cfg.get("token_budget", 50_000),
            spawnable=data.get("available_specialists",
                               DEFAULT_LEAD_SPAWNABLE),
        )

        # Augment the lead's prompt with creative-thinker hint, if asked
        prompt = description
        if data.get("use_creative_thinkers"):
            prompt += ("\n\nNOTE: This task benefits from divergent strategy. "
                       "Begin by SPAWN_BATCH-ing both thinker_inverter and "
                       "thinker_analogist concurrently, read their proposals, "
                       "then plan execution.")

        agent_id = await self._spawn_agent(
            role=lead_role, prompt=prompt, depth=0,
            parent_agent_id=None,
        )
        if not agent_id:
            return "[failed to spawn lead agent]"
        return await self._drive_agent(agent_id)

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

    # ============================================================
    # Driving an agent — consume its stream, handle protocol
    # ============================================================
    async def _drive_agent(self, agent_id: str,
                           _is_synthesis_round: bool = False,
                           _escalation_round: bool = False) -> str:
        """Consume an agent's protocol stream and return its final output.

        If the agent is a lead that spawned children but didn't emit
        TASK_COMPLETE (the common case in -p mode, where the lead's
        subprocess exits after its first turn), re-spawn the lead once
        with the children's outputs so it can synthesize a final answer.
        `_is_synthesis_round` prevents infinite loops — the synthesis
        re-spawn is itself a non-synthesizing run.

        `_escalation_round` marks that this call is already the result of
        an ESCALATE auto-promotion; nested escalations fall through to the
        partial-output path rather than recursing.
        """
        agent = self._active_agents[agent_id]
        final = ""
        spawn_results: list[tuple[str, str]] = []
        specialist_verdicts: dict[str, dict] = {}
        tool_call_count = 0
        accepted_terminal = False
        _escalate_promote: bool = False
        _escalate_data: dict = {}
        _complexity_redispatch_triggered: bool = False

        async for msg in agent.stream():
            if self._hard_stop_reason:
                # Monitor pulled the brake — abandon this agent
                await agent.kill()
                break

            self._render_message(agent, msg)

            if msg.kind == "spawn_request":
                role = msg.data.get("role")
                sub_task = msg.data.get("task", "")
                # Deliver any pending advisories by prepending to the prompt
                advisories = self._advisories.drain()
                if advisories:
                    advisory_block = "\n".join(
                        f"[MONITOR ADVISORY: {a.get('concern')}] "
                        f"{a.get('recommendation', '')}" for a in advisories)
                    sub_task = (f"{advisory_block}\n\n"
                                f"--- original task ---\n{sub_task}")

                log_event("spawn_request", task_id=self._task_id,
                          agent_id=agent_id,
                          payload={"role": role, "task": sub_task[:300]})

                wt = self._maybe_make_specialist_worktree(agent, role)
                child_id = await self._spawn_agent(
                    role=role, prompt=sub_task,
                    depth=agent.depth + 1, parent_agent_id=agent_id,
                    workdir_override=wt,
                )
                if child_id:
                    child_result = await self._drive_agent(child_id)
                    spawn_results.append((child_id, child_result))
                    if (self._is_lead(agent.role)
                            and self.config.project_dir is not None
                            and self.config.worktree_root is not None):
                        specialist_verdicts[child_id] = (
                            await self._verify_specialist_child(
                                child_id, sub_task, child_result))
                    log_event("child_completed", task_id=self._task_id,
                              agent_id=agent_id,
                              payload={"child_agent_id": child_id,
                                       "result_preview": child_result[:500]})

            elif msg.kind == "spawn_batch":
                requests = msg.data.get("requests", [])
                log_event("spawn_batch", task_id=self._task_id,
                          agent_id=agent_id,
                          payload={"count": len(requests),
                                   "roles": [r.get("role") for r in requests]})

                async def _spawn_and_drive(req: dict) -> tuple[str, str]:
                    role_name = req.get("role")
                    wt = self._maybe_make_specialist_worktree(agent, role_name)
                    cid = await self._spawn_agent(
                        role=role_name,
                        prompt=req.get("task", ""),
                        depth=agent.depth + 1,
                        parent_agent_id=agent_id,
                        workdir_override=wt,
                    )
                    if not cid:
                        return (req.get("role", "?"), "[spawn denied]")
                    res = await self._drive_agent(cid)
                    if (self._is_lead(agent.role)
                            and self.config.project_dir is not None
                            and self.config.worktree_root is not None):
                        specialist_verdicts[cid] = (
                            await self._verify_specialist_child(
                                cid, req.get("task", ""), res))
                    return (cid, res)

                batch = await asyncio.gather(
                    *(_spawn_and_drive(r) for r in requests),
                    return_exceptions=True,
                )
                for item in batch:
                    if isinstance(item, tuple) and len(item) == 2:
                        spawn_results.append(item)
                    elif isinstance(item, BaseException):
                        log_event("spawn_batch_error", task_id=self._task_id,
                                  agent_id=agent_id,
                                  payload={"error": type(item).__name__,
                                           "detail": str(item)[:500]})
                log_event("batch_completed", task_id=self._task_id,
                          agent_id=agent_id,
                          payload={"count": len(batch)})

            elif msg.kind == "escalate":
                log_event("escalate_request", task_id=self._task_id,
                          agent_id=agent_id, payload=msg.data)
                if (msg.data.get("suggested_topology") == "team"
                        and not _escalation_round):
                    _escalate_promote = True
                    _escalate_data = msg.data
                    accepted_terminal = True
                    break
                final = (f"[escalation requested: {msg.data.get('reason','')}] "
                         f"\n\nPartial output:\n{agent.full_output}")
                accepted_terminal = True
                break

            elif msg.kind == "complete":
                final = msg.content
                accepted_terminal = True
                break

            elif msg.kind == "complexity":
                score = msg.data.get("score")
                log_event("complexity_check", task_id=self._task_id,
                          agent_id=agent_id, payload=msg.data)
                if score is not None:
                    update_task(self._task_id, complexity_score=score)
                threshold = self.config.complexity_redispatch_threshold
                if (score is not None
                        and score >= threshold
                        and not self._complexity_redispatched):
                    self._complexity_redispatched = True
                    log_event("complexity_redispatch_requested",
                              task_id=self._task_id, agent_id=agent_id,
                              payload={"score": score, "threshold": threshold,
                                       "original_task_preview":
                                           (self._original_task or "")[:200]})
                    _complexity_redispatch_triggered = True
                    accepted_terminal = True
                    break

            elif msg.kind == "tool_use":
                # Log every tool invocation so the dashboard can show
                # "Edit foo.py" / "Bash <cmd>" inline. Useful for any run
                # but essential for self-improvement runs.
                log_event("tool_use", task_id=self._task_id, agent_id=agent_id,
                          payload={"name": msg.data.get("name"),
                                   "input": msg.data.get("input", {})})
                tool_call_count += 1
                if tool_call_count > TOOL_CALL_HARD_CAP:
                    log_event("agent_killed_runaway", task_id=self._task_id,
                              agent_id=agent_id,
                              payload={"reason": f"exceeded {TOOL_CALL_HARD_CAP} tool calls without TASK_COMPLETE",
                                       "tool_call_count": tool_call_count})
                    await agent.kill()
                    if not final:
                        final = (f"[killed: agent exceeded {TOOL_CALL_HARD_CAP} "
                                 f"tool calls without finishing — likely stuck "
                                 f"in a loop. Partial output:\n\n"
                                 f"{agent.full_output[-1500:]}]")
                    break

            elif msg.kind == "error":
                log_event("error", task_id=self._task_id, agent_id=agent_id,
                          payload={"text": msg.content[:1000]})

        if accepted_terminal:
            await self._finish_accepted_agent(agent)

        self._account_agent_tokens(agent)
        # Drop the agent from the live set — stream ended (terminal,
        # killed, or hard_stop). Without this, _kill_all() iterates every
        # dead agent at end of run. Synthesis re-spawn registers itself.
        self._active_agents.pop(agent_id, None)

        if (not _is_synthesis_round
                and spawn_results
                and self._is_lead(agent.role)
                and self.config.project_dir is not None
                and self.config.worktree_root is not None
                and not self._hard_stop_reason):
            merge_result = self._merge_specialist_worktrees(specialist_verdicts)
            log_event("specialist_merge_summary", task_id=self._task_id,
                      agent_id=agent_id, payload=merge_result)

        # ----- Lead synthesis pass -----
        # If a lead spawned children but didn't TASK_COMPLETE (common in
        # one-shot -p mode where the lead's process exits after emitting
        # SPAWN_BATCH), re-spawn it once with the children's outputs so it
        # can synthesize a final answer the user actually wants to read.
        if (not _is_synthesis_round
                and not final
                and spawn_results
                and self._is_lead(agent.role)
                and not self._hard_stop_reason):
            synth_result = await self._synthesize_lead(agent, spawn_results)
            if synth_result:
                final = synth_result

        # ----- ESCALATE auto-promotion -----
        # Solo agent requested TEAM upgrade: re-run the dispatcher with the
        # original task plus partial output, then continue on the new path.
        if _escalate_promote and not final and not self._hard_stop_reason:
            partial_output = agent.full_output
            task_rec = get_task(self._task_id)
            original_desc = task_rec["description"] if task_rec else ""
            augmented = (
                original_desc + "\n\nPartial output so far:\n" + partial_output
                if partial_output else original_desc
            )
            log_event("escalate_auto_promotion_started",
                      task_id=self._task_id, agent_id=agent_id,
                      payload={"reason": _escalate_data.get("reason", ""),
                               "partial_output_preview": partial_output[:300]})
            new_kind, new_data = await self._run_dispatcher(augmented)
            log_event("escalate_auto_promotion_dispatched",
                      task_id=self._task_id, agent_id=agent_id,
                      payload={"new_decision": new_kind})
            if new_kind == "fast_path":
                final = new_data.get("answer", "")
            else:
                new_agent_id = None
                if new_kind == "solo":
                    role_name = new_data.get("role_name", "solo")
                    if role_name != "creative_task_scout":
                        self._dynamic_roles[role_name] = build_solo_role(
                            role_name=role_name,
                            system_prompt=new_data.get("system_prompt", ""),
                            allowed_tools=new_data.get("allowed_tools", []),
                            token_budget=new_data.get("token_budget", 80_000),
                        )
                    new_agent_id = await self._spawn_agent(
                        role=role_name, prompt=augmented, depth=0,
                        parent_agent_id=None,
                    )
                elif new_kind == "team":
                    lead_cfg = new_data.get("lead", {})
                    lead_role = lead_cfg.get("role_name", "lead")
                    self._dynamic_roles[lead_role] = build_lead_role(
                        role_name=lead_role,
                        system_prompt=lead_cfg.get("system_prompt", ""),
                        token_budget=lead_cfg.get("token_budget", 50_000),
                        spawnable=new_data.get(
                            "available_specialists", DEFAULT_LEAD_SPAWNABLE),
                    )
                    new_agent_id = await self._spawn_agent(
                        role=lead_role, prompt=augmented, depth=0,
                        parent_agent_id=None,
                    )
                if new_agent_id:
                    final = await self._drive_agent(
                        new_agent_id, _escalation_round=True)
                else:
                    final = (
                        f"[escalation promoted but dispatch/spawn failed: "
                        f"{new_kind}]\n\nPartial output:\n{partial_output}")

        # ----- Complexity re-dispatch -----
        # Agent reported a complexity score at or above the threshold.
        # Re-run the dispatcher with the original task + accumulated partial
        # output so the new topology has full context.  The instance-level
        # _complexity_redispatched guard prevents infinite loops — once set
        # it blocks any further re-dispatch for this Coordinator run.
        if _complexity_redispatch_triggered and not final and not self._hard_stop_reason:
            partial_output = agent.full_output
            original_desc = self._original_task or ""
            augmented = (
                original_desc + "\n\nPartial output so far:\n" + partial_output
                if partial_output else original_desc
            )
            log_event("complexity_redispatch_started",
                      task_id=self._task_id, agent_id=agent_id,
                      payload={"threshold": self.config.complexity_redispatch_threshold,
                               "partial_output_preview": partial_output[:300]})
            new_kind, new_data = await self._run_dispatcher(augmented)
            log_event("complexity_redispatch_dispatched",
                      task_id=self._task_id, agent_id=agent_id,
                      payload={"new_decision": new_kind})
            if new_kind == "fast_path":
                final = new_data.get("answer", "")
            else:
                new_agent_id = None
                if new_kind == "solo":
                    role_name = new_data.get("role_name", "solo")
                    if role_name != "creative_task_scout":
                        self._dynamic_roles[role_name] = build_solo_role(
                            role_name=role_name,
                            system_prompt=new_data.get("system_prompt", ""),
                            allowed_tools=new_data.get("allowed_tools", []),
                            token_budget=new_data.get("token_budget", 80_000),
                        )
                    new_agent_id = await self._spawn_agent(
                        role=role_name, prompt=augmented, depth=0,
                        parent_agent_id=None,
                    )
                elif new_kind == "team":
                    lead_cfg = new_data.get("lead", {})
                    lead_role = lead_cfg.get("role_name", "lead")
                    self._dynamic_roles[lead_role] = build_lead_role(
                        role_name=lead_role,
                        system_prompt=lead_cfg.get("system_prompt", ""),
                        token_budget=lead_cfg.get("token_budget", 50_000),
                        spawnable=new_data.get(
                            "available_specialists", DEFAULT_LEAD_SPAWNABLE),
                    )
                    new_agent_id = await self._spawn_agent(
                        role=lead_role, prompt=augmented, depth=0,
                        parent_agent_id=None,
                    )
                if new_agent_id:
                    final = await self._drive_agent(new_agent_id)
                else:
                    final = (
                        f"[complexity redispatch failed: {new_kind}]"
                        f"\n\nPartial output:\n{partial_output}")

        return final or agent.full_output

    def _is_lead(self, role: str) -> bool:
        cfg = self._dynamic_roles.get(role)
        return bool(cfg and cfg.get("_dynamic") and cfg.get("can_request_agents"))

    async def _synthesize_lead(
        self,
        original: Agent,
        spawn_results: list[tuple[str, str]],
    ) -> str:
        """Re-spawn the lead with the children's outputs and return the
        synthesized TASK_COMPLETE. Re-uses the same dynamic role config so
        the prompt / model / tools stay consistent. Treats this as a
        synthesis round (no further re-spawning)."""
        children_block = "\n\n".join(
            f"--- output from child {cid[-6:]} ---\n{(out or '').strip()[:4000]}"
            for cid, out in spawn_results
        )
        # When project_dir is set, give the synth lead Read/Grep/Glob so it
        # can verify the children's claims against the actual filesystem.
        # In sandbox mode this would be useless (children's files live in
        # their own subdirs, which the synth can't see anyway).
        synth_role_name = original.role + "__synth"
        # Rebuild the synth role from the lead's stashed persona so the
        # SPAWN protocol block is gone — otherwise the synth reads its
        # own prompt, tries to spawn, and gets denied (looks stuck).
        original_cfg = self._dynamic_roles.get(original.role, {})
        persona = original_cfg.get("_persona_prompt", original_cfg.get("system_prompt", ""))
        synth_tools = ["Read", "Grep", "Glob"] if self.config.project_dir is not None else []
        self._dynamic_roles[synth_role_name] = build_synth_role(
            role_name=synth_role_name,
            persona_prompt=persona,
            allowed_tools=synth_tools,
        )

        verify_block = (
            "You also have Read/Grep/Glob tools — you may use them to "
            "verify which files actually exist before claiming work was "
            "done. If a specialist claimed a file but it isn't on disk, "
            "say so explicitly.\n\n"
            if self.config.project_dir is not None else ""
        )
        synth_prompt = (
            "Your specialist agents have completed their assigned subtasks. "
            "Their reported outputs are shown below.\n\n"
            "Your job NOW: synthesize a single coherent final answer for "
            "the user describing ONLY what the specialists actually said "
            "they produced. Do NOT spawn more agents. Do NOT invent or "
            "infer work that the specialists did not explicitly report. "
            f"{verify_block}"
            "If the original task asked for items not covered by any "
            "specialist's output, say so explicitly (e.g. 'No agent was "
            "assigned to write the README, so it was not produced.').\n\n"
            "End your response with exactly:\n"
            "  TASK_COMPLETE: <your synthesis>\n\n"
            f"=== CHILDREN OUTPUTS ===\n{children_block}\n=== END ==="
        )
        log_event("lead_synthesis_started", task_id=self._task_id,
                  agent_id=original.agent_id,
                  payload={"children": [c[-6:] for c, _ in spawn_results],
                           "resume_session": original.session_id})
        # If we captured the original lead's claude session, --resume it
        # so the synth turn has full conversation memory rather than
        # being told everything via prompt re-statement.
        synth_id = await self._spawn_agent(
            role=synth_role_name, prompt=synth_prompt,
            depth=original.depth, parent_agent_id=original.parent_agent_id,
            resume_session_id=original.session_id,
        )
        if not synth_id:
            return ""
        result = await self._drive_agent(synth_id, _is_synthesis_round=True)
        log_event("lead_synthesis_done", task_id=self._task_id,
                  agent_id=original.agent_id,
                  payload={"result_preview": (result or "")[:500]})
        return result

    # ============================================================
    # Verifier helpers — thin wrappers over the verification module.
    # Full implementations live in verification.py; the wrappers keep
    # the Coordinator method surface stable for external callers and
    # tests that monkey-patch via coordinator.<name>.
    # ============================================================
    @staticmethod
    def build_verifier_prompt(original_task: str, worker_result: str) -> str:
        return verification.build_verifier_prompt(original_task, worker_result)

    async def _verify_specialist_child(
        self, child_id: str, child_task: str, child_result: str,
    ) -> dict:
        return await verification.verify_specialist_child(
            self, child_id, child_task, child_result)

    async def _run_verifier(self, original_task: str,
                            worker_result: str,
                            workdir_override: Optional[Path] = None,
                            verifier_context: str = "task") -> str:
        return await verification.run_verifier(
            self, original_task, worker_result,
            workdir_override=workdir_override,
            verifier_context=verifier_context,
        )

    def _maybe_auto_commit(self, original_task: str, verdict: str) -> str:
        return verification.maybe_auto_commit(self, original_task, verdict)

    # ============================================================
    # Worktree helpers — thin wrappers over `worktrees` module.
    # Full implementations live in worktrees.py; the wrappers exist so
    # external callers and tests can keep using the Coordinator method
    # surface without knowing about the split.
    # ============================================================
    def _specialist_verdict_passed(self, verdict) -> bool:
        return worktrees.specialist_verdict_passed(verdict)

    def _commit_specialist_worktree(
        self, workdir: Path, agent_id: str, specialist_key: str,
    ) -> dict:
        return worktrees.commit_specialist_worktree(
            workdir, agent_id, specialist_key)

    def _create_specialist_worktree(self, specialist_id: str) -> Path:
        return worktrees.create_specialist_worktree(self, specialist_id)

    def _maybe_make_specialist_worktree(
        self, parent_agent: Agent, child_role: str,
    ) -> Optional[Path]:
        return worktrees.maybe_make_specialist_worktree(
            self, parent_agent, child_role)

    def _merge_specialist_worktrees(self, verdicts: dict) -> dict:
        return worktrees.merge_specialist_worktrees(self, verdicts)

    def _cleanup_merged_specialist_worktrees(self, merged: list[dict]) -> dict:
        return worktrees.cleanup_merged_specialist_worktrees(self, merged)

    # The actual worktree helpers used to live below this point — they've
    # been moved into worktrees.py to keep this file focused on the
    # coordinator's run lifecycle.
    # ============================================================
    # Monitor loop — runs in parallel with execution
    # ============================================================
    async def _monitor_loop(self) -> None:
        """Periodically wake a Haiku-powered monitor to judge run health."""
        # Give the run a moment to start producing events before we judge it
        await asyncio.sleep(min(30.0, self.config.monitor_interval))

        while True:
            try:
                task = get_task(self._task_id)
                if not task or task["status"] not in ("running", "dispatching"):
                    return

                snapshot = self._build_monitor_snapshot()
                snapshot_text = json.dumps(snapshot, indent=2)

                # The monitor is a one-shot agent each cycle — cheap, stateless
                monitor_id = await self._spawn_agent(
                    role="monitor",
                    prompt=("Read this snapshot of the running task and "
                            "respond per protocol.\n\n" + snapshot_text),
                    depth=0,  # monitor lives outside the work hierarchy
                    parent_agent_id=None,
                )
                if not monitor_id:
                    # Couldn't spawn — likely budget hit. Skip this cycle.
                    await asyncio.sleep(self.config.monitor_interval)
                    continue

                m_agent = self._active_agents[monitor_id]
                accepted_terminal = False
                tool_call_count = 0
                async for msg in m_agent.stream():
                    if msg.kind == "tool_use":
                        tool_call_count += 1
                        if tool_call_count > TOOL_CALL_HARD_CAP:
                            log_event("agent_killed_runaway",
                                      task_id=self._task_id,
                                      agent_id=monitor_id,
                                      payload={"reason": f"monitor exceeded {TOOL_CALL_HARD_CAP} tool calls",
                                               "tool_call_count": tool_call_count})
                            await m_agent.kill()
                            break
                        continue
                    if msg.kind == "monitor_healthy":
                        log_event("monitor_healthy",
                                  task_id=self._task_id,
                                  agent_id=monitor_id,
                                  payload={"summary": msg.content[:300]})
                        accepted_terminal = True
                        break
                    elif msg.kind == "monitor_advisory":
                        accepted_terminal = True
                        # queue() prints to console — see _AdvisoryQueue.
                        self._advisories.queue(msg.data)
                        log_event("monitor_advisory",
                                  task_id=self._task_id,
                                  agent_id=monitor_id,
                                  payload=msg.data)
                        break
                    elif msg.kind == "monitor_hard_stop":
                        accepted_terminal = True
                        # Only honor HARD_STOP if at least N advisories
                        # have been issued first (tiered).
                        threshold = self.config.monitor_advisory_threshold
                        total_advisories = (
                            len(self._advisories.delivered)
                            + len(self._advisories.pending))
                        if total_advisories >= threshold:
                            self._hard_stop_reason = msg.data.get("reason",
                                                                  "(no reason)")
                            log_event("monitor_hard_stop",
                                      task_id=self._task_id,
                                      agent_id=monitor_id,
                                      payload=msg.data)
                            print(f"[monitor] HARD_STOP: "
                                  f"{self._hard_stop_reason}")
                            await self._finish_accepted_agent(m_agent)
                            self._active_agents.pop(monitor_id, None)
                            return
                        else:
                            # Downgrade to advisory — the monitor jumped
                            # the gun
                            log_event("monitor_hardstop_downgraded",
                                      task_id=self._task_id,
                                      agent_id=monitor_id,
                                      payload={"original": msg.data,
                                               "reason": "below threshold"})
                            self._advisories.queue({
                                "concern": "monitor_overreach",
                                "recommendation": msg.data.get("reason", ""),
                            })
                        break

                if accepted_terminal:
                    await self._finish_accepted_agent(m_agent)
                self._account_agent_tokens(m_agent)
                self._active_agents.pop(monitor_id, None)

                await asyncio.sleep(self.config.monitor_interval)
            except asyncio.CancelledError:
                return
            except Exception as e:
                log_event("monitor_error", task_id=self._task_id,
                          payload={"err": str(e)[:300]})
                await asyncio.sleep(self.config.monitor_interval)

    def _build_monitor_snapshot(self) -> dict:
        task = get_task(self._task_id)
        agents = list_agents_for_task(self._task_id)
        events = recent_events(self._task_id, limit=100)
        return {
            "task_description": task["description"],
            "elapsed_seconds": time.time() - task["created_at"],
            "tokens_used": task["tokens_used"],
            "token_budget": task["token_budget"],
            "agent_slots_used": task["agent_slots_used"],
            "agent_slot_budget": task["agent_slot_budget"],
            "complexity_score": task["complexity_score"],
            "active_agents": [
                {"role": a["role"], "depth": a["depth"],
                 "status": a["status"],
                 "tokens": a["tokens_used"],
                 "last_heartbeat_ago":
                     time.time() - (a["last_heartbeat"] or task["created_at"]),
                 }
                for a in agents
                if a["status"] in ("running", "spawning")
            ],
            "recent_events": [
                {"kind": e["kind"],
                 "agent": e["agent_id"],
                 "payload_preview": (e["payload"] or "")[:200]}
                for e in events
            ],
        }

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
        elif msg.kind == "error":
            self._console_print(f"{prefix} {error_marker} ERROR: {msg.content[:200]}")
