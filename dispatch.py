"""Dispatcher invocation, SOLO/TEAM execution, synthesis, and re-dispatch.

What lives here vs. elsewhere after the Phase 1f split:

  - `run_dispatcher`: spawn the dispatcher and parse its FAST_PATH /
    SOLO / TEAM decision. Includes the "dispatcher forgot the marker"
    fallback that treats raw output as FAST_PATH.
  - `run_solo`, `run_team`: configure the dynamic role for the chosen
    topology, spawn the root agent, hand off to `agent_driver.drive_agent`.
  - `synthesize_lead`: re-spawn a lead with the children's outputs so
    the user sees a synthesized final answer instead of the lead's
    pre-spawn SPAWN_BATCH JSON. Works around the `claude -p` one-shot
    constraint described in DECISIONS.md #1.
  - `redispatch_with_partial`: the unified replacement for the two
    near-duplicate blocks in the old `_drive_agent` (escalate
    auto-promotion + complexity-driven re-dispatch). Reason-specific
    log events but otherwise one flow.

Cycle handling: `agent_driver.drive_agent` is imported lazily inside
each function that needs it, so module load order doesn't matter.
"""
from __future__ import annotations

from typing import Optional, TYPE_CHECKING, Literal

from roles import build_lead_role, build_solo_role, build_synth_role, DEFAULT_LEAD_SPAWNABLE
from store import log_event

if TYPE_CHECKING:
    from agent import Agent
    from coordinator import Coordinator


# ============================================================
# Dispatcher
# ============================================================

async def run_dispatcher(
    coord: "Coordinator", description: str,
) -> tuple[str, dict]:
    """Run the dispatcher and return (decision_kind, data).

    decision_kind is one of "fast_path", "solo", "team".
    """
    # Local import to avoid the agent_driver <-> dispatch cycle.
    from agent_driver import _cap_for_agent

    agent_id = await coord._spawn_agent(
        role="dispatcher",
        prompt=description,
        depth=0,
        parent_agent_id=None,
    )
    if not agent_id:
        return ("fast_path",
                {"answer": "[dispatcher failed to start; cannot run]"})

    agent = coord._active_agents[agent_id]
    decided = False
    decision = ("fast_path", {"answer": "[dispatcher returned no decision]"})
    tool_call_count = 0
    cap = _cap_for_agent(coord, agent)
    async for msg in agent.stream():
        coord._render_message(agent, msg)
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
            log_event("tool_use", task_id=coord._task_id, agent_id=agent_id,
                      payload={"name": msg.data.get("name"),
                               "input": msg.data.get("input", {})})
            tool_call_count += 1
            if tool_call_count > cap:
                log_event("agent_killed_runaway", task_id=coord._task_id,
                          agent_id=agent_id,
                          payload={"reason": f"dispatcher exceeded {cap} tool calls",
                                   "tool_call_count": tool_call_count,
                                   "cap": cap})
                await agent.kill()
                break
        elif msg.kind == "protocol_error":
            log_event("protocol_error",
                      task_id=coord._task_id, agent_id=agent_id,
                      payload={"marker": msg.data.get("marker"),
                               "preview": msg.data.get("preview", "")})
        elif msg.kind == "error":
            log_event("dispatcher_error", task_id=coord._task_id,
                      agent_id=agent_id,
                      payload={"text": msg.content[:500]})

    if decided:
        await coord._finish_accepted_agent(agent)

    # Fallback: dispatcher produced text but forgot the protocol marker.
    if not decided and agent.full_output.strip():
        decision = ("fast_path", {"answer": agent.full_output.strip()})
        log_event("dispatcher_no_marker_fallback",
                  task_id=coord._task_id, agent_id=agent_id,
                  payload={"output_preview": agent.full_output[:300]})

    coord._account_agent_tokens(agent)
    coord._active_agents.pop(agent_id, None)
    return decision


# ============================================================
# SOLO / TEAM execution
# ============================================================

async def run_solo(coord: "Coordinator", description: str, data: dict) -> str:
    from agent_driver import drive_agent
    role_name = data.get("role_name", "solo")
    if role_name != "creative_task_scout":
        coord._dynamic_roles[role_name] = build_solo_role(
            role_name=role_name,
            system_prompt=data.get("system_prompt", ""),
            allowed_tools=data.get("allowed_tools", []),
            token_budget=data.get("token_budget", 80_000),
        )
    agent_id = await coord._spawn_agent(
        role=role_name, prompt=description, depth=0,
        parent_agent_id=None,
    )
    if not agent_id:
        return "[failed to spawn solo agent]"
    return await drive_agent(coord, agent_id)


async def run_team(coord: "Coordinator", description: str, data: dict) -> str:
    from agent_driver import drive_agent
    lead_cfg = data.get("lead", {})
    lead_role = lead_cfg.get("role_name", "lead")
    coord._dynamic_roles[lead_role] = build_lead_role(
        role_name=lead_role,
        system_prompt=lead_cfg.get("system_prompt", ""),
        token_budget=lead_cfg.get("token_budget", 50_000),
        spawnable=data.get("available_specialists", DEFAULT_LEAD_SPAWNABLE),
    )

    prompt = description
    if data.get("use_creative_thinkers"):
        prompt += ("\n\nNOTE: This task benefits from divergent strategy. "
                   "Begin by SPAWN_BATCH-ing both thinker_inverter and "
                   "thinker_analogist concurrently, read their proposals, "
                   "then plan execution.")

    agent_id = await coord._spawn_agent(
        role=lead_role, prompt=prompt, depth=0,
        parent_agent_id=None,
    )
    if not agent_id:
        return "[failed to spawn lead agent]"
    return await drive_agent(coord, agent_id)


# ============================================================
# Lead synthesis (works around `claude -p` one-shot)
# ============================================================

async def synthesize_lead(
    coord: "Coordinator",
    original: "Agent",
    spawn_results: list[tuple[str, str]],
) -> str:
    """Re-spawn the lead with the children's outputs and return the
    synthesized TASK_COMPLETE. Re-uses the same dynamic role config so
    the prompt / model / tools stay consistent. The synth call is itself
    a synthesis round — no further re-spawning."""
    from agent_driver import drive_agent

    children_block = "\n\n".join(
        f"--- output from child {cid[-6:]} ---\n{(out or '').strip()[:4000]}"
        for cid, out in spawn_results
    )
    synth_role_name = original.role + "__synth"
    # Rebuild the synth role from the lead's stashed persona so the
    # SPAWN protocol block is gone — otherwise the synth reads its own
    # prompt, tries to spawn, and gets denied (looks stuck).
    original_cfg = coord._dynamic_roles.get(original.role, {})
    persona = original_cfg.get(
        "_persona_prompt", original_cfg.get("system_prompt", ""))
    synth_tools = (["Read", "Grep", "Glob"]
                   if coord.config.project_dir is not None else [])
    coord._dynamic_roles[synth_role_name] = build_synth_role(
        role_name=synth_role_name,
        persona_prompt=persona,
        allowed_tools=synth_tools,
    )

    verify_block = (
        "You also have Read/Grep/Glob tools — you may use them to "
        "verify which files actually exist before claiming work was "
        "done. If a specialist claimed a file but it isn't on disk, "
        "say so explicitly.\n\n"
        if coord.config.project_dir is not None else ""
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
    log_event("lead_synthesis_started", task_id=coord._task_id,
              agent_id=original.agent_id,
              payload={"children": [c[-6:] for c, _ in spawn_results],
                       "resume_session": original.session_id})
    synth_id = await coord._spawn_agent(
        role=synth_role_name, prompt=synth_prompt,
        depth=original.depth, parent_agent_id=original.parent_agent_id,
        resume_session_id=original.session_id,
    )
    if not synth_id:
        return ""
    result = await drive_agent(coord, synth_id, _is_synthesis_round=True)
    log_event("lead_synthesis_done", task_id=coord._task_id,
              agent_id=original.agent_id,
              payload={"result_preview": (result or "")[:500]})
    return result


# ============================================================
# Unified re-dispatch (replaces two near-duplicate blocks in old _drive_agent)
# ============================================================

async def redispatch_with_partial(
    coord: "Coordinator",
    *,
    agent: "Agent",
    reason: Literal["escalate", "complexity"],
    partial_output: str,
    original_desc: str,
    escalate_data: Optional[dict] = None,
) -> str:
    """Re-run the dispatcher with the original task + the current
    agent's partial output, then drive whatever new topology it picks.

    Replaces the two ~50-line copy-paste blocks the old `_drive_agent`
    had — one for ESCALATE auto-promotion, one for complexity-driven
    re-dispatch. They differ only in log-event names and one boolean
    handed to `drive_agent`. Everything else is shared.
    """
    from agent_driver import drive_agent

    augmented = (
        original_desc + "\n\nPartial output so far:\n" + partial_output
        if partial_output else original_desc
    )

    started_event = ("escalate_auto_promotion_started"
                     if reason == "escalate"
                     else "complexity_redispatch_started")
    dispatched_event = ("escalate_auto_promotion_dispatched"
                        if reason == "escalate"
                        else "complexity_redispatch_dispatched")

    if reason == "escalate":
        started_payload = {
            "reason": (escalate_data or {}).get("reason", ""),
            "partial_output_preview": partial_output[:300],
        }
    else:
        started_payload = {
            "threshold": coord.config.complexity_redispatch_threshold,
            "partial_output_preview": partial_output[:300],
        }

    log_event(started_event, task_id=coord._task_id,
              agent_id=agent.agent_id, payload=started_payload)

    new_kind, new_data = await run_dispatcher(coord, augmented)
    log_event(dispatched_event, task_id=coord._task_id,
              agent_id=agent.agent_id, payload={"new_decision": new_kind})

    if new_kind == "fast_path":
        return new_data.get("answer", "")

    new_agent_id: Optional[str] = None
    if new_kind == "solo":
        role_name = new_data.get("role_name", "solo")
        if role_name != "creative_task_scout":
            coord._dynamic_roles[role_name] = build_solo_role(
                role_name=role_name,
                system_prompt=new_data.get("system_prompt", ""),
                allowed_tools=new_data.get("allowed_tools", []),
                token_budget=new_data.get("token_budget", 80_000),
            )
        new_agent_id = await coord._spawn_agent(
            role=role_name, prompt=augmented, depth=0,
            parent_agent_id=None,
        )
    elif new_kind == "team":
        lead_cfg = new_data.get("lead", {})
        lead_role = lead_cfg.get("role_name", "lead")
        coord._dynamic_roles[lead_role] = build_lead_role(
            role_name=lead_role,
            system_prompt=lead_cfg.get("system_prompt", ""),
            token_budget=lead_cfg.get("token_budget", 50_000),
            spawnable=new_data.get(
                "available_specialists", DEFAULT_LEAD_SPAWNABLE),
        )
        new_agent_id = await coord._spawn_agent(
            role=lead_role, prompt=augmented, depth=0,
            parent_agent_id=None,
        )

    if new_agent_id:
        return await drive_agent(
            coord, new_agent_id,
            _escalation_round=(reason == "escalate"),
        )

    label = ("escalation promoted but dispatch/spawn failed"
             if reason == "escalate"
             else "complexity redispatch failed")
    return f"[{label}: {new_kind}]\n\nPartial output:\n{partial_output}"
