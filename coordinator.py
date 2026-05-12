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
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from store import (
    init_db, create_task, update_task, get_task, get_agent,
    create_agent, update_agent, list_agents_for_task,
    log_event, recent_events,
)
from roles import (
    get_role, can_spawn, build_lead_role, build_solo_role,
    DEFAULT_LEAD_SPAWNABLE,
)
from agent import Agent, AgentMessage


@dataclass
class CoordinatorConfig:
    token_budget: int = 500_000
    agent_slot_budget: int = 10
    max_depth: int = 3
    monitor_interval: float = 90.0           # seconds between monitor wakes
    monitor_advisory_threshold: int = 1      # how many advisories before HARD_STOP is allowed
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
                           _is_synthesis_round: bool = False) -> str:
        """Consume an agent's protocol stream and return its final output.

        If the agent is a lead that spawned children but didn't emit
        TASK_COMPLETE (the common case in -p mode, where the lead's
        subprocess exits after its first turn), re-spawn the lead once
        with the children's outputs so it can synthesize a final answer.
        `_is_synthesis_round` prevents infinite loops — the synthesis
        re-spawn is itself a non-synthesizing run.
        """
        agent = self._active_agents[agent_id]
        final = ""
        spawn_results: list[tuple[str, str]] = []
        specialist_verdicts: dict[str, dict] = {}
        # Safety net: kill agents that loop on tools without progressing.
        # A normal SOLO task uses 5-30 tool calls. A loop uses 50+ all on
        # the same Read. This cap is generous for real work but stops
        # runaway loops we observed (agent re-reading after every edit).
        tool_call_count = 0
        TOOL_CALL_HARD_CAP = 60
        accepted_terminal = False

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
                # A solo agent realized the task is bigger. Log and stop —
                # the user can re-run with a hint, or we add auto-promotion
                # in a later step.
                log_event("escalate_request", task_id=self._task_id,
                          agent_id=agent_id, payload=msg.data)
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
        synth_cfg = dict(self._dynamic_roles.get(original.role, {}))
        if self.config.project_dir is not None:
            synth_cfg["allowed_tools"] = ["Read", "Grep", "Glob"]
        else:
            synth_cfg["allowed_tools"] = []
        synth_cfg["can_request_agents"] = []  # synth never spawns
        self._dynamic_roles[synth_role_name] = synth_cfg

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
    # Verifier — runs once after the worker(s) on project_dir tasks.
    @staticmethod
    def build_verifier_prompt(original_task: str, worker_result: str) -> str:
        return (
            "A worker agent just attempted this task. You are the VERIFIER. "
            "Run a real runtime check and report PASS or FAIL.\n\n"
            "=== ORIGINAL TASK ===\n"
            f"{original_task}\n\n"
            "=== WORKER'S TASK_COMPLETE SUMMARY ===\n"
            f"{worker_result[:3000]}\n\n"
            "Now verify per the protocol. On Windows, use native commands: "
            "prefer C:\\msys64\\mingw64\\bin\\python.exe or py for Python, "
            "PowerShell-native commands, direct HTTP checks, and git diff "
            "--check. Do not run literal bash -lc, explore for bash/sh "
            "paths, or loop over shell discovery; if a direct native check "
            "fails, emit VERIFY_FAIL with its output. Output exactly ONE of "
            "VERIFY_PASS: {...} or "
            "VERIFY_FAIL: {...} as specified."
        )


    # Read-only; spawns a separate `verifier` agent that must run a
    # real runtime check (not ast.parse) and emit VERIFY_PASS or
    # VERIFY_FAIL. The verdict is folded into the final result.
    # ============================================================
    async def _verify_specialist_child(
        self, child_id: str, child_task: str, child_result: str,
    ) -> dict:
        """Run the verifier in a specialist worktree and return merge input."""
        child = get_agent(child_id) or {}
        workdir = child.get("workdir")
        verdict = "[Verifier: NO VERDICT] specialist workdir missing"
        if workdir:
            verdict = await self._run_verifier(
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
        log_event("specialist_verifier_done", task_id=self._task_id,
                  agent_id=child_id, payload=data)
        return data

    async def _run_verifier(self, original_task: str,
                            worker_result: str,
                            workdir_override: Optional[Path] = None,
                            verifier_context: str = "task") -> str:
        prompt = self.build_verifier_prompt(original_task, worker_result)
        log_event("verifier_started", task_id=self._task_id,
                  payload={"task_preview": original_task[:200],
                           "context": verifier_context,
                           "workdir": str(workdir_override)
                                      if workdir_override else None})
        verifier_id = await self._spawn_agent(
            role="verifier", prompt=prompt, depth=0,
            parent_agent_id=None,
            workdir_override=workdir_override,
        )
        if not verifier_id:
            return "[Verifier could not be spawned (budget?). No independent verification.]"
        agent = self._active_agents[verifier_id]
        verdict_line = ""
        accepted_terminal = False
        async for msg in agent.stream():
            self._render_message(agent, msg)
            if msg.kind == "verify_pass":
                verdict_line = (f"[Verifier: PASS] {msg.data.get('summary','')}\n"
                                f"  command: {msg.data.get('command','')}\n"
                                f"  output: {msg.data.get('output','')[:400]}")
                log_event("verifier_pass", task_id=self._task_id,
                          agent_id=verifier_id, payload=msg.data)
                accepted_terminal = True
                break
            elif msg.kind == "verify_fail":
                verdict_line = (f"[Verifier: FAIL] {msg.data.get('summary','')}\n"
                                f"  discrepancy: {msg.data.get('discrepancy','')}\n"
                                f"  command: {msg.data.get('command','')}\n"
                                f"  output: {msg.data.get('output','')[:400]}")
                log_event("verifier_fail", task_id=self._task_id,
                          agent_id=verifier_id, payload=msg.data)
                accepted_terminal = True
                break
            elif msg.kind == "tool_use":
                log_event("tool_use", task_id=self._task_id,
                          agent_id=verifier_id,
                          payload={"name": msg.data.get("name"),
                                   "input": msg.data.get("input", {})})
        if accepted_terminal:
            await self._finish_accepted_agent(agent)
        self._account_agent_tokens(agent)
        if not verdict_line:
            verdict_line = ("[Verifier: NO VERDICT] verifier exited without "
                            "emitting VERIFY_PASS or VERIFY_FAIL")
            log_event("verifier_no_verdict", task_id=self._task_id,
                      agent_id=verifier_id, payload={})
        return verdict_line

    # ============================================================
    # Auto-commit — only fires if config.auto_commit is True AND the
    # verifier verdict is PASS AND there are changes on disk. Stages
    # everything (the agent's edits) and commits with a generated
    # message that identifies it as an orchestrator self-fix.
    # ============================================================
    def _maybe_auto_commit(self, original_task: str, verdict: str) -> str:
        if not self.config.auto_commit:
            return ""
        if not self.config.project_dir:
            return ""
        if not verdict.startswith("[Verifier: PASS]"):
            return "[auto-commit skipped: verifier did not return PASS]"
        pd = str(self.config.project_dir)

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
        # Pull verifier summary (after the "[Verifier: PASS] " prefix,
        # up to the first newline).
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
            log_event("auto_commit_failed", task_id=self._task_id,
                      payload={"err": err})
            return f"[auto-commit FAILED: {err}]"
        sha_proc = subprocess.run(
            ["git", "-C", pd, "rev-parse", "--short", "HEAD"],
            capture_output=True, text=True, timeout=5,
        )
        sha = (sha_proc.stdout or "").strip() or "?"
        log_event("auto_commit", task_id=self._task_id,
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
                              task_id=self._task_id,
                              payload={"sha": sha, "failed_test": tf.name,
                                       "stderr_tail": err_tail})
                    return (f"[Auto-committed as {sha}, but {tf.name} "
                            f"FAILED → reverted via new commit. "
                            f"test stderr: {err_tail[:300]}]")
                else:
                    # Revert failed — surface loudly. Leaves repo dirty.
                    log_event("auto_commit_revert_failed",
                              task_id=self._task_id,
                              payload={"sha": sha, "failed_test": tf.name,
                                       "revert_err": (rev.stderr or "")[:300]})
                    return (f"[Auto-committed as {sha} but {tf.name} FAILED "
                            f"and REVERT also FAILED — manual cleanup needed. "
                            f"revert error: {(rev.stderr or '')[:200]}]")
        if test_files:
            log_event("auto_commit_regression_passed",
                      task_id=self._task_id,
                      payload={"sha": sha,
                               "tests_run": [t.name for t in test_files]})
            return (f"[Auto-committed as {sha}; {len(test_files)} regression "
                    f"test file(s) passed]")
        return f"[Auto-committed as {sha}; no regression tests found]"

    # ============================================================
    # Worktree helpers — create isolated git worktrees per specialist
    # ============================================================
    def _merge_specialist_worktrees(self, verdicts: dict) -> dict:
        """Merge each passing specialist branch into project_dir.

        `verdicts` is keyed by specialist agent id. Values may be strings
        ("PASS"/"FAIL") or dicts containing verdict/status plus optional
        agent_id, workdir, and branch fields. Branches are merged in dict
        order. A conflicting merge is aborted and recorded before moving on.
        """
        summary = {"merged": [], "skipped": [], "conflicts": [], "failed": [],
                   "cleanup": {"removed": [], "failed": None}}
        if self.config.project_dir is None:
            summary["failed"].append({"reason": "project_dir not configured"})
            return summary

        project_dir = str(self.config.project_dir)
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

            if not self._specialist_verdict_passed(verdict):
                item = {"specialist": specialist_key,
                        "agent_id": agent_id,
                        "verdict": str(verdict_text)[:120]}
                summary["skipped"].append(item)
                log_event("specialist_merge_skipped", task_id=self._task_id,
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
                log_event("specialist_merge_failed", task_id=self._task_id,
                          agent_id=agent_id if isinstance(agent_id, str) else None,
                          payload=item)
                continue

            workdir_path = Path(workdir)
            if not workdir_path.is_dir():
                item = {"specialist": specialist_key, "agent_id": agent_id,
                        "workdir": str(workdir_path),
                        "reason": "specialist workdir does not exist"}
                summary["failed"].append(item)
                log_event("specialist_merge_failed", task_id=self._task_id,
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
                    log_event("specialist_merge_failed", task_id=self._task_id,
                              agent_id=agent_id if isinstance(agent_id, str) else None,
                              payload=item)
                    continue
                branch = (branch_proc.stdout or "").strip()

            finalized = self._commit_specialist_worktree(
                workdir_path, str(agent_id), str(specialist_key))
            if finalized.get("failed"):
                item = {"specialist": specialist_key, "agent_id": agent_id,
                        "branch": branch, **finalized}
                summary["failed"].append(item)
                log_event("specialist_merge_failed", task_id=self._task_id,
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
                log_event("specialist_merge_success", task_id=self._task_id,
                          agent_id=agent_id if isinstance(agent_id, str) else None,
                          payload=item)
                continue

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
            log_event("specialist_merge_conflict", task_id=self._task_id,
                      agent_id=agent_id if isinstance(agent_id, str) else None,
                      payload=item)

        if summary["merged"]:
            summary["cleanup"] = self._cleanup_merged_specialist_worktrees(
                summary["merged"])
        return summary

    def _cleanup_merged_specialist_worktrees(self, merged: list[dict]) -> dict:
        """Remove merged specialist worktrees and delete their branches.

        Cleanup preflights every target before removing anything, then stops at
        the first command failure so remaining worktrees stay available for
        human inspection.
        """
        result = {"removed": [], "failed": None}
        if self.config.project_dir is None:
            result["failed"] = {"reason": "project_dir not configured"}
            log_event("team_cleanup_failed", task_id=self._task_id,
                      payload=result["failed"])
            return result

        project_dir = str(self.config.project_dir)
        targets = []
        worktree_list = subprocess.run(
            ["git", "-C", project_dir, "worktree", "list", "--porcelain"],
            capture_output=True, text=True, timeout=30,
        )
        if worktree_list.returncode != 0:
            failure = {"reason": "could not list git worktrees",
                       "command": "git worktree list",
                       "returncode": worktree_list.returncode,
                       "stdout": (worktree_list.stdout or "")[:500],
                       "stderr": (worktree_list.stderr or "")[:500]}
            result["failed"] = failure
            log_event("team_cleanup_failed", task_id=self._task_id,
                      payload=failure)
            return result

        registered_worktrees = set()
        for line in (worktree_list.stdout or "").splitlines():
            if line.startswith("worktree "):
                try:
                    registered_worktrees.add(str(Path(line[9:]).resolve()))
                except OSError:
                    registered_worktrees.add(line[9:])

        for item in merged:
            workdir = item.get("workdir")
            branch = item.get("branch")
            agent_id = item.get("agent_id")
            if not workdir or not branch:
                failure = {"specialist": item.get("specialist"),
                           "agent_id": agent_id,
                           "workdir": workdir,
                           "branch": branch,
                           "reason": "missing cleanup target"}
                result["failed"] = failure
                log_event("team_cleanup_failed", task_id=self._task_id,
                          agent_id=agent_id if isinstance(agent_id, str) else None,
                          payload=failure)
                return result

            workdir_path = Path(str(workdir))
            try:
                resolved_workdir = str(workdir_path.resolve())
            except OSError:
                resolved_workdir = str(workdir_path)
            if resolved_workdir not in registered_worktrees:
                failure = {"specialist": item.get("specialist"),
                           "agent_id": agent_id,
                           "workdir": str(workdir),
                           "branch": str(branch),
                           "reason": "worktree is not registered"}
                result["failed"] = failure
                log_event("team_cleanup_failed", task_id=self._task_id,
                          agent_id=agent_id if isinstance(agent_id, str) else None,
                          payload=failure)
                return result

            branch_ref = f"refs/heads/{branch}"
            branch_check = subprocess.run(
                ["git", "-C", project_dir, "show-ref", "--verify", "--quiet",
                 branch_ref],
                capture_output=True, text=True, timeout=30,
            )
            if branch_check.returncode != 0:
                failure = {"specialist": item.get("specialist"),
                           "agent_id": agent_id,
                           "workdir": str(workdir),
                           "branch": str(branch),
                           "reason": "branch is not present",
                           "command": "git show-ref --verify",
                           "returncode": branch_check.returncode}
                result["failed"] = failure
                log_event("team_cleanup_failed", task_id=self._task_id,
                          agent_id=agent_id if isinstance(agent_id, str) else None,
                          payload=failure)
                return result

            targets.append((item, workdir, branch, agent_id))

        for item, workdir, branch, agent_id in targets:
            remove = subprocess.run(
                ["git", "-C", project_dir, "worktree", "remove", str(workdir)],
                capture_output=True, text=True, timeout=30,
            )
            if remove.returncode != 0:
                failure = {"specialist": item.get("specialist"),
                           "agent_id": agent_id,
                           "workdir": str(workdir),
                           "branch": str(branch),
                           "command": "git worktree remove",
                           "returncode": remove.returncode,
                           "stdout": (remove.stdout or "")[:500],
                           "stderr": (remove.stderr or "")[:500]}
                result["failed"] = failure
                log_event("team_cleanup_failed", task_id=self._task_id,
                          agent_id=agent_id if isinstance(agent_id, str) else None,
                          payload=failure)
                return result

            delete = subprocess.run(
                ["git", "-C", project_dir, "branch", "-D", str(branch)],
                capture_output=True, text=True, timeout=30,
            )
            if delete.returncode != 0:
                failure = {"specialist": item.get("specialist"),
                           "agent_id": agent_id,
                           "workdir": str(workdir),
                           "branch": str(branch),
                           "command": "git branch -D",
                           "returncode": delete.returncode,
                           "stdout": (delete.stdout or "")[:500],
                           "stderr": (delete.stderr or "")[:500]}
                result["failed"] = failure
                log_event("team_cleanup_failed", task_id=self._task_id,
                          agent_id=agent_id if isinstance(agent_id, str) else None,
                          payload=failure)
                return result

            result["removed"].append({
                "specialist": item.get("specialist"),
                "agent_id": agent_id,
                "workdir": str(workdir),
                "branch": str(branch),
            })

        return result

    def _specialist_verdict_passed(self, verdict) -> bool:
        if isinstance(verdict, bool):
            return verdict
        if isinstance(verdict, str):
            normalized = verdict.strip().upper()
            return normalized.startswith("PASS") or normalized.startswith("VERIFY_PASS")
        if isinstance(verdict, dict):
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

    def _commit_specialist_worktree(
        self, workdir: Path, agent_id: str, specialist_key: str,
    ) -> dict:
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

    def _create_specialist_worktree(self, specialist_id: str) -> Path:
        """Create a git worktree at worktree_root/specialist_id on a new branch.

        The branch is named auto/<task_id>/<specialist_id> so every specialist
        gets a stable, collision-free branch derived from the current run.
        Requires project_dir to be a git repository.
        """
        assert self.config.worktree_root is not None
        path = self.config.worktree_root / specialist_id
        branch = f"auto/{self._task_id}/{specialist_id}"
        result = subprocess.run(
            ["git", "worktree", "add", str(path), "-b", branch, "HEAD"],
            cwd=str(self.config.project_dir),
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            raise RuntimeError(
                f"git worktree add failed for {specialist_id}: "
                f"{result.stderr.strip()}"
            )
        log_event("worktree_created", task_id=self._task_id,
                  payload={"specialist_id": specialist_id,
                           "path": str(path),
                           "branch": branch})
        return path

    def _maybe_make_specialist_worktree(
        self, parent_agent: Agent, child_role: str,
    ) -> Optional[Path]:
        """If the parent agent is a TEAM lead AND project_dir + worktree_root
        are both set, create a per-specialist git worktree and return its
        path so the spawned child runs in its own isolated copy.

        Returns None to mean 'use the default workdir resolution' (the
        existing behavior — child gets project_dir or workspace_root).

        If worktree_root is missing or the parent is not a lead, returns
        None to preserve the default behavior. If git worktree creation
        fails after TEAM isolation was requested, logs and raises so TEAM
        self-improvement fails closed instead of writing into shared
        project_dir.
        """
        if self.config.project_dir is None:
            return None
        if self.config.worktree_root is None:
            return None
        if not self._is_lead(parent_agent.role):
            return None
        # specialist_id needs to be unique per spawn within the task.
        # Use a short uuid suffix; branch name = auto/<task>/<specialist_id>.
        sid = f"{child_role}-{uuid.uuid4().hex[:6]}"
        try:
            self.config.worktree_root.mkdir(parents=True, exist_ok=True)
            return self._create_specialist_worktree(sid)
        except Exception as e:
            log_event("worktree_create_failed", task_id=self._task_id,
                      agent_id=parent_agent.agent_id,
                      payload={"role": child_role, "err": str(e)[:300]})
            raise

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
                async for msg in m_agent.stream():
                    if msg.kind == "monitor_healthy":
                        log_event("monitor_healthy",
                                  task_id=self._task_id,
                                  agent_id=monitor_id,
                                  payload={"summary": msg.content[:300]})
                        accepted_terminal = True
                        break
                    elif msg.kind == "monitor_advisory":
                        accepted_terminal = True
                        self._advisories.queue(msg.data)
                        log_event("monitor_advisory",
                                  task_id=self._task_id,
                                  agent_id=monitor_id,
                                  payload=msg.data)
                        print(f"[monitor] ADVISORY: "
                              f"{msg.data.get('concern')} — "
                              f"{msg.data.get('recommendation','')}")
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
        events = recent_events(self._task_id, limit=15)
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
        if delta <= 0:
            update_agent(agent.agent_id, tokens_used=used)
            return
        update_agent(agent.agent_id, tokens_used=used)
        task = get_task(self._task_id)
        if task:
            update_task(self._task_id,
                        tokens_used=task["tokens_used"] + delta)
        self._accounted_tokens[agent.agent_id] = used

    async def _kill_all(self) -> None:
        for agent in list(self._active_agents.values()):
            try:
                await agent.kill()
            except Exception:
                pass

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
