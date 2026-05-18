"""Drive an agent's protocol stream to a terminal state.

This is the function formerly known as `Coordinator._drive_agent`. It
used to be a 330-line god method inside `coordinator.py` that handled,
in one body:

  - the async stream loop and every protocol message kind
  - per-agent token accounting and the `_accounted_tokens` dict
  - advisory drainage and injection into child prompts
  - synthesis re-spawn when a lead spawned children but didn't TASK_COMPLETE
  - two near-duplicate re-dispatch blocks (escalate auto-promotion,
    complexity-driven re-dispatch)

The split:
  - This module owns the stream loop and the message-kind handlers.
  - `dispatch.py` owns the dispatcher invocation, synthesis re-spawn,
    and the unified re-dispatch helper that replaces the two
    near-duplicate blocks.
  - `coordinator.py` keeps the spawn gate (budget / depth / permission),
    the run-lifecycle entrypoint, token accounting helpers, and the
    advisory queue.

Cycle handling: `dispatch.py` imports `drive_agent` from this module to
run children; this module late-imports `dispatch.synthesize_lead` and
`dispatch.redispatch_with_partial` inside `drive_agent` so the module
load order doesn't matter.
"""
from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

import verification
import worktrees
from store import get_task, log_event, update_task

if TYPE_CHECKING:
    from coordinator import Coordinator


def _cap_for_agent(coord: "Coordinator", agent) -> int:
    """Resolve the per-agent tool-call cap: role override > global config."""
    role_config = getattr(agent, "role_config", None) or {}
    return role_config.get("tool_call_cap", coord.config.tool_call_cap)


async def drive_agent(
    coord: "Coordinator",
    agent_id: str,
    _is_synthesis_round: bool = False,
    _escalation_round: bool = False,
) -> str:
    """Consume an agent's protocol stream and return its final output.

    If the agent is a lead that spawned children but didn't emit
    TASK_COMPLETE (the common case in -p mode where the lead's
    subprocess exits after its first turn), `dispatch.synthesize_lead`
    is invoked to re-spawn the lead with the children's outputs and
    produce a final answer. `_is_synthesis_round` prevents infinite
    loops — the synthesis re-spawn is itself a non-synthesizing run.

    `_escalation_round` marks that this call is already the result of
    an ESCALATE auto-promotion; nested escalations fall through to the
    partial-output path rather than recursing.
    """
    agent = coord._active_agents[agent_id]
    final = ""
    spawn_results: list[tuple[str, str]] = []
    specialist_verdicts: dict[str, dict] = {}
    tool_call_count = 0
    cap = _cap_for_agent(coord, agent)
    accepted_terminal = False
    _escalate_promote: bool = False
    _escalate_data: dict = {}
    _complexity_redispatch_triggered: bool = False

    async for msg in agent.stream():
        if coord._hard_stop_reason:
            # Monitor pulled the brake — abandon this agent.
            await agent.kill()
            break

        coord._render_message(agent, msg)

        if msg.kind == "spawn_request":
            role = msg.data.get("role")
            sub_task = msg.data.get("task", "")
            # Deliver any pending advisories by prepending to the prompt.
            advisories = coord._advisories.drain()
            if advisories:
                advisory_block = "\n".join(
                    f"[MONITOR ADVISORY: {a.get('concern')}] "
                    f"{a.get('recommendation', '')}" for a in advisories)
                sub_task = (f"{advisory_block}\n\n"
                            f"--- original task ---\n{sub_task}")

            log_event("spawn_request", task_id=coord._task_id,
                      agent_id=agent_id,
                      payload={"role": role, "task": sub_task[:300]})

            wt = worktrees.maybe_make_specialist_worktree(coord, agent, role)
            child_id = await coord._spawn_agent(
                role=role, prompt=sub_task,
                depth=agent.depth + 1, parent_agent_id=agent_id,
                workdir_override=wt,
            )
            if child_id:
                child_result = await drive_agent(coord, child_id)
                spawn_results.append((child_id, child_result))
                if (coord._is_lead(agent.role)
                        and coord.config.project_dir is not None
                        and coord.config.worktree_root is not None):
                    specialist_verdicts[child_id] = (
                        await verification.verify_specialist_child(
                            coord, child_id, sub_task, child_result))
                log_event("child_completed", task_id=coord._task_id,
                          agent_id=agent_id,
                          payload={"child_agent_id": child_id,
                                   "result_preview": child_result[:500]})

        elif msg.kind == "spawn_batch":
            requests = msg.data.get("requests", [])
            log_event("spawn_batch", task_id=coord._task_id,
                      agent_id=agent_id,
                      payload={"count": len(requests),
                               "roles": [r.get("role") for r in requests]})

            async def _spawn_and_drive(req: dict) -> tuple[str, str]:
                role_name = req.get("role")
                wt = worktrees.maybe_make_specialist_worktree(
                    coord, agent, role_name)
                cid = await coord._spawn_agent(
                    role=role_name,
                    prompt=req.get("task", ""),
                    depth=agent.depth + 1,
                    parent_agent_id=agent_id,
                    workdir_override=wt,
                )
                if not cid:
                    return (req.get("role", "?"), "[spawn denied]")
                res = await drive_agent(coord, cid)
                if (coord._is_lead(agent.role)
                        and coord.config.project_dir is not None
                        and coord.config.worktree_root is not None):
                    specialist_verdicts[cid] = (
                        await verification.verify_specialist_child(
                            coord, cid, req.get("task", ""), res))
                return (cid, res)

            batch = await asyncio.gather(
                *(_spawn_and_drive(r) for r in requests),
                return_exceptions=True,
            )
            for item in batch:
                if isinstance(item, tuple) and len(item) == 2:
                    spawn_results.append(item)
                elif isinstance(item, BaseException):
                    log_event("spawn_batch_error", task_id=coord._task_id,
                              agent_id=agent_id,
                              payload={"error": type(item).__name__,
                                       "detail": str(item)[:500]})
            log_event("batch_completed", task_id=coord._task_id,
                      agent_id=agent_id,
                      payload={"count": len(batch)})

        elif msg.kind == "escalate":
            log_event("escalate_request", task_id=coord._task_id,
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
            log_event("complexity_check", task_id=coord._task_id,
                      agent_id=agent_id, payload=msg.data)
            if score is not None:
                update_task(coord._task_id, complexity_score=score)
            threshold = coord.config.complexity_redispatch_threshold
            if (score is not None
                    and score >= threshold
                    and not coord._complexity_redispatched):
                coord._complexity_redispatched = True
                log_event("complexity_redispatch_requested",
                          task_id=coord._task_id, agent_id=agent_id,
                          payload={"score": score, "threshold": threshold,
                                   "original_task_preview":
                                       (coord._original_task or "")[:200]})
                _complexity_redispatch_triggered = True
                accepted_terminal = True
                break

        elif msg.kind == "tool_use":
            # Log every tool invocation so the dashboard can show
            # "Edit foo.py" / "Bash <cmd>" inline.
            log_event("tool_use", task_id=coord._task_id, agent_id=agent_id,
                      payload={"name": msg.data.get("name"),
                               "input": msg.data.get("input", {})})
            tool_call_count += 1
            if tool_call_count > cap:
                log_event("agent_killed_runaway", task_id=coord._task_id,
                          agent_id=agent_id,
                          payload={"reason": f"exceeded {cap} tool calls without TASK_COMPLETE",
                                   "tool_call_count": tool_call_count,
                                   "cap": cap})
                await agent.kill()
                if not final:
                    final = (f"[killed: agent exceeded {cap} "
                             f"tool calls without finishing — likely stuck "
                             f"in a loop. Partial output:\n\n"
                             f"{agent.full_output[-1500:]}]")
                break

        elif msg.kind == "protocol_error":
            # Known JSON marker appeared but its body didn't parse —
            # surface explicitly rather than silently falling through.
            log_event("protocol_error",
                      task_id=coord._task_id, agent_id=agent_id,
                      payload={"marker": msg.data.get("marker"),
                               "preview": msg.data.get("preview", "")})

        elif msg.kind == "error":
            log_event("error", task_id=coord._task_id, agent_id=agent_id,
                      payload={"text": msg.content[:1000]})

    if accepted_terminal:
        await coord._finish_accepted_agent(agent)

    coord._account_agent_tokens(agent)
    # Drop the agent from the live set — stream ended (terminal, killed,
    # or hard_stop). Without this, _kill_all() iterates every dead agent
    # at end of run. Synthesis re-spawn registers itself.
    coord._active_agents.pop(agent_id, None)

    if (not _is_synthesis_round
            and spawn_results
            and coord._is_lead(agent.role)
            and coord.config.project_dir is not None
            and coord.config.worktree_root is not None
            and not coord._hard_stop_reason):
        merge_result = worktrees.merge_specialist_worktrees(
            coord, specialist_verdicts)
        log_event("specialist_merge_summary", task_id=coord._task_id,
                  agent_id=agent_id, payload=merge_result)

    # Lead synthesis pass (delegated to dispatch.py)
    if (not _is_synthesis_round
            and not final
            and spawn_results
            and coord._is_lead(agent.role)
            and not coord._hard_stop_reason):
        from dispatch import synthesize_lead
        synth_result = await synthesize_lead(coord, agent, spawn_results)
        if synth_result:
            final = synth_result

    # ESCALATE auto-promotion and complexity re-dispatch — both
    # collapse into one helper now (`redispatch_with_partial`).
    if (_escalate_promote and not final and not coord._hard_stop_reason):
        from dispatch import redispatch_with_partial
        partial_output = agent.full_output
        task_rec = get_task(coord._task_id)
        original_desc = task_rec["description"] if task_rec else ""
        final = await redispatch_with_partial(
            coord, agent=agent, reason="escalate",
            partial_output=partial_output, original_desc=original_desc,
            escalate_data=_escalate_data,
        )

    if (_complexity_redispatch_triggered
            and not final and not coord._hard_stop_reason):
        from dispatch import redispatch_with_partial
        partial_output = agent.full_output
        original_desc = coord._original_task or ""
        final = await redispatch_with_partial(
            coord, agent=agent, reason="complexity",
            partial_output=partial_output, original_desc=original_desc,
        )

    return final or agent.full_output
