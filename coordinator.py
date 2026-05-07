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
import time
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
    workspace_root: Path = Path("/tmp/orchestrator-workspaces")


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

    # ============================================================
    # Top-level entrypoint
    # ============================================================
    async def run_task(self, description: str) -> str:
        init_db()
        self.config.workspace_root.mkdir(parents=True, exist_ok=True)

        self._task_id = create_task(
            description=description,
            token_budget=self.config.token_budget,
            agent_slot_budget=self.config.agent_slot_budget,
            max_depth=self.config.max_depth,
        )
        update_task(self._task_id, status="dispatching")
        log_event("task_started", task_id=self._task_id,
                  payload={"description": description})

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
        decision = ("fast_path", {"answer": "[dispatcher returned no decision]"})
        async for msg in agent.stream():
            self._render_message(agent, msg)
            if msg.kind == "dispatch_fast_path":
                decision = ("fast_path", {"answer": msg.content})
                break
            elif msg.kind == "dispatch_solo":
                decision = ("solo", msg.data)
                break
            elif msg.kind == "dispatch_team":
                decision = ("team", msg.data)
                break
            elif msg.kind == "error":
                log_event("dispatcher_error", task_id=self._task_id,
                          agent_id=agent_id,
                          payload={"text": msg.content[:500]})

        # Account for dispatcher tokens
        update_agent(agent_id, tokens_used=agent.tokens_used)
        task = get_task(self._task_id)
        update_task(self._task_id,
                    tokens_used=task["tokens_used"] + agent.tokens_used)
        return decision

    # ============================================================
    # Solo execution
    # ============================================================
    async def _run_solo(self, description: str, data: dict) -> str:
        role_name = data.get("role_name", "solo")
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
        )
        await agent.start()
        self._active_agents[agent_id] = agent
        return agent_id

    # ============================================================
    # Driving an agent — consume its stream, handle protocol
    # ============================================================
    async def _drive_agent(self, agent_id: str) -> str:
        agent = self._active_agents[agent_id]
        final = ""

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

                child_id = await self._spawn_agent(
                    role=role, prompt=sub_task,
                    depth=agent.depth + 1, parent_agent_id=agent_id,
                )
                if child_id:
                    child_result = await self._drive_agent(child_id)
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
                    cid = await self._spawn_agent(
                        role=req.get("role"),
                        prompt=req.get("task", ""),
                        depth=agent.depth + 1,
                        parent_agent_id=agent_id,
                    )
                    if not cid:
                        return (req.get("role", "?"), "[spawn denied]")
                    res = await self._drive_agent(cid)
                    return (cid, res)

                results = await asyncio.gather(
                    *(_spawn_and_drive(r) for r in requests),
                    return_exceptions=True,
                )
                log_event("batch_completed", task_id=self._task_id,
                          agent_id=agent_id,
                          payload={"count": len(results)})

            elif msg.kind == "escalate":
                # A solo agent realized the task is bigger. Log and stop —
                # the user can re-run with a hint, or we add auto-promotion
                # in a later step.
                log_event("escalate_request", task_id=self._task_id,
                          agent_id=agent_id, payload=msg.data)
                final = (f"[escalation requested: {msg.data.get('reason','')}] "
                         f"\n\nPartial output:\n{agent.full_output}")
                break

            elif msg.kind == "complete":
                final = msg.content

            elif msg.kind == "complexity":
                score = msg.data.get("score")
                log_event("complexity_check", task_id=self._task_id,
                          agent_id=agent_id, payload=msg.data)
                if score is not None:
                    update_task(self._task_id, complexity_score=score)

            elif msg.kind == "error":
                log_event("error", task_id=self._task_id, agent_id=agent_id,
                          payload={"text": msg.content[:1000]})

        update_agent(agent_id, tokens_used=agent.tokens_used)
        task = get_task(self._task_id)
        update_task(self._task_id,
                    tokens_used=task["tokens_used"] + agent.tokens_used)
        return final or agent.full_output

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
                async for msg in m_agent.stream():
                    if msg.kind == "monitor_healthy":
                        log_event("monitor_healthy",
                                  task_id=self._task_id,
                                  agent_id=monitor_id,
                                  payload={"summary": msg.content[:300]})
                        break
                    elif msg.kind == "monitor_advisory":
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

                update_agent(monitor_id, tokens_used=m_agent.tokens_used)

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
    async def _kill_all(self) -> None:
        for agent in list(self._active_agents.values()):
            try:
                await agent.kill()
            except Exception:
                pass

    def _render_message(self, agent: Agent, msg: AgentMessage) -> None:
        prefix = f"[{agent.role}@d{agent.depth} {agent.agent_id[-6:]}]"
        if msg.kind == "text":
            text = msg.content.strip()
            if text:
                print(f"{prefix} {text[:300]}")
        elif msg.kind == "spawn_request":
            print(f"{prefix} SPAWN→ {msg.data.get('role')}: "
                  f"{msg.data.get('task','')[:120]}")
        elif msg.kind == "spawn_batch":
            roles = [r.get("role") for r in msg.data.get("requests", [])]
            print(f"{prefix} SPAWN_BATCH→ {roles} (concurrent)")
        elif msg.kind == "complete":
            print(f"{prefix} ✓ COMPLETE")
        elif msg.kind == "escalate":
            print(f"{prefix} ⚠ ESCALATE: {msg.data.get('reason','')[:200]}")
        elif msg.kind in ("dispatch_fast_path", "dispatch_solo", "dispatch_team"):
            kind_short = msg.kind.replace("dispatch_", "")
            print(f"{prefix} DISPATCH → {kind_short.upper()}")
        elif msg.kind == "complexity":
            print(f"{prefix} Δ complexity={msg.data.get('score')}")
        elif msg.kind == "error":
            print(f"{prefix} ✗ ERROR: {msg.content[:200]}")
