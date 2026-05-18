"""External monitor loop — runs alongside execution to judge run health.

The monitor is one of the few architectural pieces this project genuinely
ships that competing frameworks don't (LangGraph, CrewAI, Claude Code
subagents — none of them have a built-in external supervisor). It is a
separate Haiku-powered agent that wakes every N seconds, reads the event
log + agent state, and decides:

  - HEALTHY: nothing wrong
  - ADVISORY: concern — queued for the lead at next spawn approval
  - HARD_STOP: kill the run — only honored after at least one prior
    advisory ("tiered authority")

Why this lives in its own module: `_monitor_loop` is the simplest of the
three big loops in the old `coordinator.py` (the others being `_drive_agent`
and `_run_dispatcher`). Extracting it first proves the extraction pattern
without touching the god method.

The function takes the Coordinator as `coord` and uses its attributes —
same pattern as `verification.py` and `worktrees.py`.
"""
from __future__ import annotations

import asyncio
import json
import time
import traceback
from typing import TYPE_CHECKING

from store import (
    get_task, list_agents_for_task, log_event, recent_events,
)

if TYPE_CHECKING:
    from coordinator import Coordinator


# Historical aliases — kept so out-of-tree imports keep working. Live
# values live on CoordinatorConfig now; the monitor agent's role config
# may override `tool_call_cap` for itself.
MONITOR_MAX_CONSECUTIVE_FAILURES = 5
MONITOR_TOOL_CALL_CAP = 60


async def monitor_loop(coord: "Coordinator") -> None:
    """Periodically wake a Haiku-powered monitor agent to judge run health.

    Runs until the task leaves the running/dispatching state, the
    coroutine is cancelled, or the monitor abandons itself after too
    many consecutive failures.
    """
    # Give the run a moment to start producing events before we judge it.
    await asyncio.sleep(min(30.0, coord.config.monitor_interval))

    consecutive_failures = 0
    while True:
        try:
            task = get_task(coord._task_id)
            if not task or task["status"] not in ("running", "dispatching"):
                return

            snapshot = build_monitor_snapshot(coord)
            snapshot_text = json.dumps(snapshot, indent=2)

            # The monitor is a one-shot agent each cycle — cheap, stateless.
            monitor_id = await coord._spawn_agent(
                role="monitor",
                prompt=("Read this snapshot of the running task and "
                        "respond per protocol.\n\n" + snapshot_text),
                depth=0,  # monitor lives outside the work hierarchy
                parent_agent_id=None,
            )
            if not monitor_id:
                # Couldn't spawn — likely budget hit. Skip this cycle.
                # Not a failure; the loop itself is healthy.
                consecutive_failures = 0
                await asyncio.sleep(coord.config.monitor_interval)
                continue

            m_agent = coord._active_agents[monitor_id]
            accepted_terminal = False
            tool_call_count = 0
            cap = (getattr(m_agent, "role_config", None) or {}).get(
                "tool_call_cap", coord.config.tool_call_cap)
            async for msg in m_agent.stream():
                if msg.kind == "tool_use":
                    tool_call_count += 1
                    if tool_call_count > cap:
                        log_event("agent_killed_runaway",
                                  task_id=coord._task_id,
                                  agent_id=monitor_id,
                                  payload={"reason": f"monitor exceeded {cap} tool calls",
                                           "tool_call_count": tool_call_count,
                                           "cap": cap})
                        await m_agent.kill()
                        break
                    continue
                if msg.kind == "monitor_healthy":
                    log_event("monitor_healthy",
                              task_id=coord._task_id,
                              agent_id=monitor_id,
                              payload={"summary": msg.content[:300]})
                    accepted_terminal = True
                    break
                elif msg.kind == "monitor_advisory":
                    accepted_terminal = True
                    # queue() prints to console — see _AdvisoryQueue.
                    coord._advisories.queue(msg.data)
                    log_event("monitor_advisory",
                              task_id=coord._task_id,
                              agent_id=monitor_id,
                              payload=msg.data)
                    break
                elif msg.kind == "protocol_error":
                    # Monitor emitted ADVISORY: or HARD_STOP: but the
                    # JSON didn't parse. Log it and treat this cycle as
                    # if the monitor said nothing — we'll wake up again
                    # next interval.
                    log_event("protocol_error",
                              task_id=coord._task_id,
                              agent_id=monitor_id,
                              payload={"marker": msg.data.get("marker"),
                                       "preview": msg.data.get("preview", "")})
                    accepted_terminal = True
                    break
                elif msg.kind == "monitor_hard_stop":
                    accepted_terminal = True
                    # Only honor HARD_STOP if at least N advisories have
                    # been issued first (tiered).
                    threshold = coord.config.monitor_advisory_threshold
                    total_advisories = (
                        len(coord._advisories.delivered)
                        + len(coord._advisories.pending))
                    if total_advisories >= threshold:
                        coord._hard_stop_reason = msg.data.get(
                            "reason", "(no reason)")
                        log_event("monitor_hard_stop",
                                  task_id=coord._task_id,
                                  agent_id=monitor_id,
                                  payload=msg.data)
                        coord._console_print(
                            f"[monitor] HARD_STOP: {coord._hard_stop_reason}")
                        await coord._finish_accepted_agent(m_agent)
                        coord._active_agents.pop(monitor_id, None)
                        return
                    else:
                        # Downgrade to advisory — the monitor jumped the gun.
                        log_event("monitor_hardstop_downgraded",
                                  task_id=coord._task_id,
                                  agent_id=monitor_id,
                                  payload={"original": msg.data,
                                           "reason": "below threshold"})
                        coord._advisories.queue({
                            "concern": "monitor_overreach",
                            "recommendation": msg.data.get("reason", ""),
                        })
                    break

            if accepted_terminal:
                await coord._finish_accepted_agent(m_agent)
            coord._account_agent_tokens(m_agent)
            coord._active_agents.pop(monitor_id, None)

            # Reached the end of a successful iteration — reset the
            # failure counter before sleeping.
            consecutive_failures = 0
            await asyncio.sleep(coord.config.monitor_interval)
        except asyncio.CancelledError:
            return
        except Exception as e:
            # Don't swallow silently. Log the full traceback so the
            # underlying cause is recoverable from the event log, count
            # consecutive failures, and abandon the monitor (loudly) if
            # the loop is clearly broken.
            consecutive_failures += 1
            tb = traceback.format_exc()
            log_event("monitor_error", task_id=coord._task_id,
                      payload={"err": str(e)[:300],
                               "traceback": tb[-2000:],
                               "consecutive_failures": consecutive_failures})
            max_failures = coord.config.monitor_max_consecutive_failures
            if consecutive_failures >= max_failures:
                log_event("monitor_abandoned", task_id=coord._task_id,
                          payload={"reason": f"exceeded {max_failures} "
                                             "consecutive failures",
                                   "last_err": str(e)[:300],
                                   "last_traceback": tb[-2000:]})
                coord._console_print(
                    f"[monitor] ABANDONED after "
                    f"{consecutive_failures} consecutive failures — "
                    f"the run continues WITHOUT external supervision. "
                    f"Last error: {str(e)[:200]}")
                return
            await asyncio.sleep(coord.config.monitor_interval)


def build_monitor_snapshot(coord: "Coordinator") -> dict:
    """Read the current task + agents + recent events into a single dict
    that gets handed to the monitor agent as its prompt context."""
    task = get_task(coord._task_id)
    agents = list_agents_for_task(coord._task_id)
    events = recent_events(coord._task_id, limit=100)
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
