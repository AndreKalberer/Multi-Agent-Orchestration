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

5. **Claude Code is the default engine, with Codex supported per role.**
   The original design used Claude Code for every agent. `agent.py` now
   also supports Codex through `codex exec`; roles can opt into it with
   `engine: "codex"`, or the whole run can be overridden with
   `ORCHESTRATOR_ENGINE`.

## Architecture in one paragraph

`run.py` calls `Coordinator.run_task(description)`. The Coordinator
spawns a `dispatcher` agent which outputs FAST_PATH / SOLO / TEAM. For
SOLO and TEAM, the Coordinator launches the chosen agent and starts a
parallel monitor loop. Each agent is an `Agent` subprocess (`claude -p`
or `codex exec`, depending on role/override) whose stdout is parsed for protocol messages
(`SPAWN_REQUEST`, `SPAWN_BATCH`, `TASK_COMPLETE`, `COMPLEXITY_UPDATE`,
`ESCALATE`). The Coordinator handles spawn requests by checking
budget/depth/permissions, then launches children. Everything writes to
SQLite via `store.py` — that event log is the source of truth **for the
persisted history of a run**. In-memory orchestration state (the
Coordinator's `_active_agents`, `_advisories`, `_accounted_tokens`,
`_complexity_redispatched` flag) is NOT logged and is lost on a
Coordinator crash; there is no auto-resume today. Treat the event log
as authoritative for "what happened," not for "what is live right now."

## File map

| File             | Responsibility                              | LoC |
| ---------------- | ------------------------------------------- | --- |
| `run.py`         | CLI entrypoint                              | ~75 |
| `coordinator.py` | Dispatch / execute / monitor lifecycle      | ~960 |
| `agent.py`       | Wraps Claude Code or Codex subprocesses; protocol parsing | ~530 |
| `roles.py`       | Static roles + dynamic lead/solo builders   | ~560 |
| `store.py`       | SQLite schema + event log                   | ~180 |
| `worktrees.py`   | TEAM-mode worktree create/merge/cleanup pipeline | ~480 |
| `verification.py` | Verifier agent + auto-commit + regression-revert | ~290 |
| `launch_safety.py` | Dirty-git-repo gate (shared by CLI + dashboard) | ~25 |
| `dashboard/server.py`   | HTTP handler + `py -m dashboard` entrypoint | ~210 |
| `dashboard/store.py`    | Dashboard SQLite read helpers + ideas-queue API | ~125 |
| `dashboard/runtime.py`  | Task-launch helpers + autonomy background loop | ~320 |
| `dashboard/frontend.py` | Embedded HTML/CSS/JS served at GET /        | ~2,565 |
| `tests/`         | 12 test files, 32 tests; `py -m unittest discover -s tests -t .` | — |

## Self-improvement readiness (2026-05-08)

The system is now considered **usable for bounded SOLO self-improvement
tasks** on a real project directory. The actual safety gate when
`auto_commit=True` is the `test_*.py` regression run inside
`verification.maybe_auto_commit`: if any test fails after the auto-commit,
the change is reverted via a new commit (non-destructive). The verifier's
`VERIFY_PASS` / `VERIFY_FAIL` line is model-vs-model judgment on top of
that gate, not the gate itself. Trust the regression tests, not the
verdict string. To use:

1. Set `PROJECT_DIR` env var (or paste the path / click "use repo" in
   the dashboard launcher).
2. Commit or stash any uncommitted work in that dir — the dashboard
   and CLI will block dirty-repo launches by default. CLI override is
   explicit: `ORCHESTRATOR_FORCE_DIRTY=1`.
3. Submit a small, well-bounded task via the dashboard or
   `python run.py "..."`.
4. Watch the events stream — you'll see `tool_use` events showing
   which files the agent reads, edits, writes, and which Bash commands
   it runs.
5. When the run completes, `git diff` to review the agent's changes;
   commit or revert as appropriate.

**What's still NOT recommended for self-improvement:**
- TEAM mode — works mechanically but is overkill and harder to review
  than SOLO for incremental edits. Use SOLO.
- Large refactors — the SOLO agent doesn't share this conversation's
  context; it operates from the task description alone.
- Anything not easily reverted — see git safety check, but ultimately
  the user is the safety net.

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
- ✅ Local web dashboard for run launch, task/event inspection, and autonomy controls
- ✅ Optional Codex engine support via role config or `ORCHESTRATOR_ENGINE`
- ✅ Heartbeat + timeout per agent

## What's NOT built (despite the conversation implying otherwise)

These are open. See "The 12-item issue list" below for the full picture.

- ❌ "Agents that create agents at runtime" — only the dispatcher
  generates dynamic roles. The lead can't invent new specialists. This
  was deferred because runtime-generated role prompts tend to be
  low-quality and recursive failure modes are hard to bound. The user
  asked for it; it's intentionally not built; revisit if needed.

- ✅ Complexity-driven mid-task restructuring — **LANDED 2026-05-13**.
  When an agent emits `COMPLEXITY_UPDATE` with a score at or above the
  configurable threshold (default 8, set via
  `CoordinatorConfig.complexity_redispatch_threshold`), the coordinator:
  (1) logs `complexity_redispatch_requested` with score + threshold,
  (2) breaks the current agent's stream loop,
  (3) re-runs the dispatcher with the original task description plus the
  agent's accumulated partial output as context, then drives the new
  topology to completion.  An instance-level `_complexity_redispatched`
  flag prevents infinite loops — subsequent high-score updates from the
  re-dispatched agent are logged but do not trigger a second re-dispatch.
  The original task is stored on the Coordinator at `run_task` time so
  re-dispatch always has the authoritative description.
  Verified by `test_coordinator_complexity.py` (3 tests, all pass).

- ❌ Auto-promotion when a solo agent ESCALATEs — currently surfaces
  partial output and stops. Should re-run dispatcher with context.

- ✅ Child results piped back to parent (lead synthesis pass) —
  **LANDED 2026-05-08**. After all children of a lead spawn complete,
  if the lead exited without `TASK_COMPLETE` (the common case in `-p`
  mode), the coordinator re-spawns the lead's role with a synthesis
  prompt containing the children's outputs and produces a real final
  answer. Implemented via `_synthesize_lead` in `coordinator.py`; gated
  by `_is_synthesis_round` to prevent infinite loops. Verified: a
  TEAM run for a 2-coder Python project now ends with a real summary
  ("Agent A delivered tokenize.py..., Agent B delivered wordstats.py...")
  instead of the lead's pre-spawn SPAWN_BATCH JSON.

  Caveat: the synth lead has no tools (it's a pure-reasoning role), so
  it can hallucinate work that no specialist actually did (e.g. "I wrote
  the README" when no writer was assigned). Mitigated by a strict synth
  prompt that says "Do NOT invent or infer work the specialists did
  not explicitly report." Stronger fix would be giving the synth a
  Read tool to verify outputs on disk; deferred.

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
   `agent.py._build_command`. Initial fix used `--tools` only, but the
   SOLO smoke test surfaced that this isn't enough: in `-p` mode the
   agent saw the tool but stalled when invoking it because there's no
   human to approve the permission prompt. Final fix: pass BOTH
   `--tools` AND `--allowedTools` with the same comma-joined list, so
   listed tools are both visible AND auto-approved. The no-tools
   branch passes only `--tools ""` (no auto-approval needed since
   nothing is callable).
   **VERIFIED end-to-end 2026-05-07** by SOLO smoke test (see item 4).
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

   d. ~~Only the FAST_PATH branch was exercised.~~ **SOLO branch also
      verified 2026-05-07.** Task: "create a file called fib.txt in
      your current working directory containing the first 10
      Fibonacci numbers, one per line, then read the file back to
      verify it." Dispatcher routed SOLO; `solo_coder` agent spawned;
      Write + Read invoked successfully; `TASK_COMPLETE` emitted;
      final output returned. File present at
      `$TEMP/orchestrator-workspaces/task_*/agent_*/fib.txt` with
      correct contents.

      Two issues surfaced and fixed during the SOLO test:
      - **Dispatcher misclassified side-effect tasks as FAST_PATH.**
        The original prompt described FAST_PATH as "trivial tasks";
        the dispatcher interpreted that as "I'll handle it" and
        emitted reassuring text without doing the work. FAST_PATH
        actually means "no agent runs, my text IS the answer."
        **FIXED in `roles.py`**: dispatcher prompt now explicitly
        forbids FAST_PATH for tasks involving file writes, code
        execution, network access, or any side effect.
      - **`--tools` alone wasn't enough** (see item 2). The `-p`
        agent saw the tool but couldn't invoke it without a human to
        approve. **FIXED in `agent.py`**: pass BOTH `--tools` and
        `--allowedTools`.

      **TEAM branch also verified 2026-05-07** with task: "Build a
      tiny Python project with three INDEPENDENT modules
      (tokenize.py, wordstats.py, format.py) plus tests and a
      creative README, fully parallelizable." Dispatcher correctly
      routed TEAM with `available_specialists: ["coder", "writer"]`.
      Lead emitted SPAWN_BATCH of 4 children (3 coder + 1 writer);
      all spawned and ran in parallel; each produced real files
      (tokenize.py, test_tokenize.py, wordstats.py, test_wordstats.py,
      format.py, test_format.py, README.md) and ran their tests.
      7 agents total in the run (dispatcher + lead + 4 specialists +
      1 monitor wake).

      **Two real bugs fixed during the TEAM smoke test:**

      i. `build_lead_role` in `roles.py` did not put the
         `available_specialists` list into the lead's system prompt.
         The lead saw only a generic protocol example using "researcher"
         and improvised role names like `implementer_tokenize`,
         `writer_readme` — none in `ROLES`. `_spawn_agent` rejected
         them all with `spawn_denied`, the batch silently produced
         `[spawn denied]` results, and the run returned the lead's
         pre-spawn text as the final answer. **FIXED**: lead's prompt
         now contains "AVAILABLE SPECIALISTS (use these EXACT role
         names): coder, writer, ...".

      ii. Regexes in `agent.py` (`SPAWN_RE`, `SPAWN_BATCH_RE`,
         `COMPLEXITY_RE`, `ESCALATE_RE`) were missing `re.DOTALL`.
         The lead's pretty-printed multi-line JSON SPAWN_BATCH never
         matched `\[.*\]` because `.` excludes newlines by default.
         Pretty-printed JSON fell through as text, coordinator never
         saw the spawn event. This is **the issue #5 failure mode**
         — confirmed real, partially fixed for the multi-line case.
         **FIXED**: added `re.DOTALL` to all four regexes. Code-fence
         and preamble handling (the rest of issue #5) still
         outstanding.

      **Architectural limitation (NOT fixed, was already documented):**
      The lead in `-p` mode is one-shot. After emitting SPAWN_BATCH,
      its claude code subprocess exits. Even with children spawning
      and producing work correctly, the lead never sees their output
      to aggregate, so the final result returned to the user is the
      lead's pre-spawn text (the SPAWN_BATCH JSON itself). The actual
      deliverables exist on disk in the lead's workdir — they're not
      lost — but the user doesn't get a clean summary. This is the
      "Child results piped back to parent" item in the not-built list
      and remains the most important open architectural improvement.

### Reliability — will work intermittently, needs hardening

5. ~~**Models don't reliably follow protocol formats.**~~ **FIXED
   2026-05-08** in `agent.py` via `_extract_json_after(text, marker,
   opener)`: locates the marker, skips whitespace and ```json``` code
   fences, then uses `json.JSONDecoder().raw_decode` to consume
   exactly one JSON value. Tolerant of preambles before the marker,
   code fences around the JSON, and trailing text after it. Used for
   SPAWN_BATCH, SPAWN_REQUEST, ESCALATE, dispatcher SOLO/TEAM, and
   monitor ADVISORY/HARD_STOP. Text-only markers (FAST_PATH,
   HEALTHY, TASK_COMPLETE) keep their regexes since they aren't JSON.

   Separately, also addressed: the **dispatcher sometimes drops the
   `FAST_PATH:` prefix entirely** when it gets distracted by tool
   use. Two-layer fix landed 2026-05-08:
   - Prompt strengthening in `roles.py`: dispatcher prompt now says
     "REQUIRED FORMAT — do not deviate" and explicitly notes the user
     receives nothing if the prefix is omitted.
   - Coordinator fallback in `coordinator.py._run_dispatcher`: if
     the dispatcher's stream ends with no protocol decision but
     `agent.full_output` is non-empty, treat the raw output as a
     FAST_PATH answer and log a `dispatcher_no_marker_fallback`
     event. Verified by re-running the on-repo README task that
     previously failed with "[dispatcher returned no decision]"
     — answer now delivers correctly.
6. **Dispatcher classification bias** — empirically the dispatcher
   biases toward **FAST_PATH**, not TEAM. "Default to less structure"
   plus the original loose FAST_PATH definition meant the dispatcher
   short-circuited side-effect tasks ("write a file containing X") to
   FAST_PATH and emitted reassuring text without doing the work.
   **PARTIAL FIX 2026-05-07** in `roles.py` dispatcher prompt: added
   explicit "NEVER FAST_PATH if the task requires file writes / code
   execution / network / side effects" rule. After this change, the
   Fibonacci-write task correctly routes SOLO. Still needs broader
   testing — TEAM-vs-SOLO threshold and edge cases (ambiguous tasks,
   tasks where dispatcher half-knows the answer) untuned.
7. **Monitor on Haiku snapshots is a partial safeguard.** Catches
   obvious failures (stuck loop, runaway tokens), misses subtle ones
   (confidently wrong work). Don't oversell what it does.

### Features claimed but not built

8. **"Agents creating agents."** See above. Open question whether to
   build it given known failure modes.
9. ~~**Complexity-rethinking loop during the task.**~~ **LANDED
   2026-05-13.** See "What's actually built" above for details.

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
  can replay history.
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
