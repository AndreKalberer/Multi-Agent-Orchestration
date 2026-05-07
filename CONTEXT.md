# CONTEXT — read this first

This file is the source of truth for what this project is, why it exists,
what's actually built versus claimed, and where to pick up. If you're
Claude Code opening this repo for the first time, read this fully before
making changes.

## What this project is

A Python orchestrator that runs multiple Claude Code subprocesses as
specialized agents, coordinated under a per-task topology decided by a
dispatcher. The goal: tackle complex tasks by spawning the right number
of agents — sometimes zero (fast path), sometimes one (solo), sometimes
a small team — and watching for trouble with an external monitor.

Built across a chat conversation between the user and Claude. The user
is non-technical and is driving development through Claude. Code quality
matters more than feature breadth.

## The non-negotiable design decisions

These were debated and settled. Don't relitigate without strong reason.

1. **No hardcoded "CEO" role.** The dispatcher decides per-task whether
   to use FAST_PATH (answer directly), SOLO (one agent), or TEAM (lead
   plus specialists). The lead's role is generated dynamically.

2. **Spawning goes through the Coordinator, not directly between agents.**
   This is the chokepoint that enforces budget, depth, and permissions.
   No direct agent-to-agent spawning.

3. **The monitor is external and tiered.** It runs on Haiku, reads the
   event log (not agent self-reports), and has tiered authority:
   ADVISORY first, HARD_STOP only after at least one prior advisory.
   Monitors that jump straight to HARD_STOP get auto-downgraded.

4. **The two creative thinkers run in parallel, not sequentially.** Via
   `SPAWN_BATCH`. Otherwise the second thinker sees the first's output
   through context and converges, killing the divergence.

5. **Claude Code is the engine for every agent.** The user's plan covers
   Claude Code; direct API calls would burn API credits. Every agent is
   a `claude -p` subprocess.

## Architecture in one paragraph

`run.py` calls `Coordinator.run_task(description)`. The Coordinator
spawns a `dispatcher` agent which outputs FAST_PATH / SOLO / TEAM. For
SOLO and TEAM, the Coordinator launches the chosen agent and starts a
parallel monitor loop. Each agent is an `Agent` (a `claude -p`
subprocess) whose stdout is parsed for protocol messages
(`SPAWN_REQUEST`, `SPAWN_BATCH`, `TASK_COMPLETE`, `COMPLEXITY_UPDATE`,
`ESCALATE`). The Coordinator handles spawn requests by checking
budget/depth/permissions, then launches children. Everything writes to
SQLite via `store.py` — that event log is the source of truth.

## File map

| File             | Responsibility                              | LoC |
| ---------------- | ------------------------------------------- | --- |
| `run.py`         | CLI entrypoint                              | ~50 |
| `coordinator.py` | Dispatch → execute → monitor lifecycle      | ~560 |
| `agent.py`       | Wraps one Claude Code subprocess; protocol parsing | ~280 |
| `roles.py`       | Static roles + dynamic lead/solo builders   | ~350 |
| `store.py`       | SQLite schema + event log                   | ~200 |

## What's actually built

- ✅ Dispatcher with three decision paths (FAST_PATH / SOLO / TEAM)
- ✅ Dynamic lead role generated per-task by the dispatcher
- ✅ Dynamic solo role generated per-task by the dispatcher
- ✅ Monitor agent on Haiku, periodic snapshots
- ✅ Tiered monitor authority (advisory → hard stop)
- ✅ Advisory queue delivered to lead at next spawn approval
- ✅ Static specialist roles: planner, researcher, coder, reviewer, writer
- ✅ Two creative thinkers: thinker_inverter, thinker_analogist
- ✅ `SPAWN_BATCH` for true parallel children (used for thinkers)
- ✅ Budget enforcement (token, agent slot, depth)
- ✅ Append-only event log in SQLite
- ✅ Live terminal output of agent activity
- ✅ Heartbeat + timeout per agent

## What's NOT built (despite the conversation implying otherwise)

These are open. See "The 12-item issue list" below for the full picture.

- ❌ "Agents that create agents at runtime" — only the dispatcher
  generates dynamic roles. The lead can't invent new specialists. This
  was deferred because runtime-generated role prompts tend to be
  low-quality and recursive failure modes are hard to bound. The user
  asked for it; it's intentionally not built; revisit if needed.

- ❌ Complexity-driven mid-task restructuring — `COMPLEXITY_UPDATE` is
  logged but doesn't trigger anything. No detection of "score crossed
  threshold → pause → re-dispatch with current state."

- ❌ Auto-promotion when a solo agent ESCALATEs — currently surfaces
  partial output and stops. Should re-run dispatcher with context.

- ❌ Child results piped back to parent — when a sub-agent finishes,
  its output is logged but not re-prompted into the parent. The parent
  has to infer success from the event log. Real fix needs multi-turn
  Claude Code, not one-shot `-p`.

- ❌ Web dashboard. Terminal output only.

## The 12-item issue list (from the chat — work top-down)

### Blockers — system probably won't run until resolved

1. ~~**Claude Code CLI flags unverified.**~~ **VERIFIED 2026-05-07** via
   `claude --help`. All flags the code uses exist on the current CLI:
   `-p` / `--print`, `--output-format` (with `stream-json` choice),
   `--verbose`, `--append-system-prompt`, `--allowedTools` (also
   aliased as `--allowed-tools`), `--model`. No flag changes required
   for the names the code already uses.
2. ~~**`--allowedTools ""`** empty-string trick~~ **VERIFIED BROKEN
   2026-05-07** by direct test. Result of three variants on
   `claude -p ... --output-format stream-json --verbose`:
   - `--allowedTools ""` → ignored, all ~30 built-in tools still
     visible in the `system.init.tools` array.
   - `--allowedTools "Read,Grep"` → also ignored for visibility;
     all ~30 tools still listed.
   - `--tools ""` → correctly empties the tools array.

   Root cause: the code treated `--allowedTools` as a tool-visibility
   restrictor. It is not — `--allowedTools` controls *which tool
   invocations skip the permission prompt*. The flag that controls
   tool *visibility* is `--tools <tools...>`. **FIXED 2026-05-07** in
   `agent.py._build_command`: replaced both branches with `--tools`.
   The `allowed_tools` field name in `roles.py` is kept (it still
   describes the intent — which tools the agent is allowed to use).
   The roles.py docstring was updated to reflect that the field is
   plumbed to `--tools`, not `--allowedTools`. End-to-end
   verification deferred to item 4.
3. ~~**Stream-json event format assumed.**~~ **VERIFIED 2026-05-07**
   by capturing real stream-json output from `claude -p ... --verbose`.
   The structure `agent.py._handle_event` parses is correct:
   - `evt.type == "assistant"` → `evt.message.content[]` → blocks with
     `type == "text"` and `text` field. ✓
   - Token usage at `evt.message.usage` (input_tokens + output_tokens). ✓
   - Final `result` event with `subtype: "success"`. ✓
   - `system.init` event at start (currently ignored — fine).

   Additional observations the code doesn't currently know about,
   harmless but worth noting:
   - Content blocks of `type: "thinking"` appear when extended
     thinking is on. Code only matches `"text"`, so thinking blocks
     fall through silently — correct behavior (don't parse internal
     CoT as protocol).
   - `rate_limit_event` and other unknown top-level types fall through
     `_handle_event` with no branch — silently ignored. Fine.
   - `system.init.tools` is the easiest way to verify whether a tool
     restriction actually worked (use this in any future end-to-end test).
4. ~~**Nothing has been run end-to-end.**~~ **VERIFIED 2026-05-07** —
   `python run.py "what is 2+2"` ran cleanly on Windows. Dispatcher
   spawned, decided FAST_PATH, returned "4", task marked done in 10
   tokens. Event log written; SQLite queryable as documented in the
   README. The golden path works.

   Sharp edges surfaced during the run (NOT blockers — golden path
   is fine — but worth fixing before declaring the project robust):

   a. `run.py` defaults `WORKSPACE_ROOT` to `/tmp/orchestrator-workspaces`,
      a Linux path. On Windows this path is `C:\tmp\...` which may not
      exist. Workaround used: `WORKSPACE_ROOT=$TEMP/orchestrator-workspaces`.
      Fix: use `tempfile.gettempdir()` for the default.

   b. `run.py`'s box-drawing print characters (┌─, │, └─) fail under
      Windows' default cp1252 console with UnicodeEncodeError. Workaround
      used: `PYTHONUTF8=1`. Fix: either `sys.stdout.reconfigure(
      encoding="utf-8")` at the top of `run.py` or replace with ASCII
      box characters.

   c. Windows ProactorEventLoop emits ResourceWarning ("I/O operation
      on closed pipe") at process shutdown — subprocess transports
      aren't explicitly closed. Cosmetic only, no functional impact.
      Fix: explicitly close stdout/stderr transports in `Agent.kill()`
      or use `_proc.communicate()` style cleanup.

   d. Only the FAST_PATH branch was exercised. SOLO and TEAM paths
      (where the `--tools` fix from item 2 actually matters) remain
      unverified. Suggested next run: a slightly bigger task that the
      dispatcher will route SOLO, like "summarize what this repo does
      in two sentences."

### Reliability — will work intermittently, needs hardening

5. **Models don't reliably follow protocol formats.** Regexes will miss
   `SPAWN_REQUEST` lines in code fences, with preambles, or split
   across lines. Need forgiving parsers and / or a retry-with-stricter-
   prompt mechanism.
6. **Dispatcher likely biases toward TEAM.** "Default to less structure"
   in the prompt won't be enough. Needs concrete negative examples
   tuned from real misclassifications.
7. **Monitor on Haiku snapshots is a partial safeguard.** Catches
   obvious failures (stuck loop, runaway tokens), misses subtle ones
   (confidently wrong work). Don't oversell what it does.

### Features claimed but not built

8. **"Agents creating agents."** See above. Open question whether to
   build it given known failure modes.
9. **Complexity-rethinking loop during the task.** See above. The
   protocol exists; the actual restructuring logic does not.

### Design questions worth pressure-testing

10. **Creative thinkers may converge despite different scaffolding.**
    Hypothesis: inverter-vs-analogist produces meaningfully different
    output. Not validated. Run it and see.
11. **"Step 1/2/3" framing was deferring hard problems.** When picking
    up work, don't accept "we'll do that in step N" — surface the real
    blockers explicitly.
12. **Claims about what other multi-agent teams have or haven't solved
    were inference, not fact.** Don't propagate these claims forward
    without sources.

## How to pick up work

The user wants to tackle issues 1–4 first as a single unit, since they
all reduce to "verify the Claude Code CLI integration against current
docs and a real run." Concretely:

1. Run `claude --help` and record the actual flag names available.
2. Run `claude -p "say hello" --output-format stream-json --verbose`
   and capture the actual event format. Compare to what `agent.py`
   parses in `_handle_event`.
3. Test `--allowedTools` with explicit list, with empty string, and
   omitted. See which behaviors actually do what.
4. Run a trivial end-to-end test: `python run.py "what is 2+2"` and
   see what breaks. Fix top-down.

## Conventions

- All new files have a docstring explaining what they do.
- New protocol messages get a regex in `agent.py` and a handler in
  `coordinator.py._drive_agent`.
- New roles go in `roles.py` `ROLES` dict (if static) or are built via
  `build_lead_role` / `build_solo_role` (if dynamic).
- Every state change is logged via `store.log_event` so the dashboard
  (when built) can replay history.
- No external dependencies — stdlib only. Adding one requires updating
  this file with the reason.

## What the user values

- Honesty over polish. If something doesn't work, say so. Don't dress
  things up.
- No "marketing." Don't frame partial work as complete. Don't use
  positive language to mask gaps.
- Pragmatism. Build what works, not what sounds clever.
- They are non-technical and depend on the assistant to be straight
  with them about quality and risk.
