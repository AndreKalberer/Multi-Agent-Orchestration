# REVIEW.md — Brutal Honest Review

**Date:** 2026-05-13
**Scope:** the entire `orchestrator-repo/repo` codebase, the architecture
choices, the documentation in `DECISIONS.md` / `CONTEXT.md`, and how all of it
stacks up against LangGraph, CrewAI, and Claude Code's native subagents.
**Out of scope:** the *premise* of the project. You said assume it should
exist; this review takes that as given.

The voice in this document is deliberately blunt. You asked for it that way.
Where the project does something genuinely good, that is also called out
plainly — section 9 exists for exactly that reason.

---

## 1. TL;DR

### The verdict, in five sentences

This is a competently built personal automation tool with a sound architecture
spine — append-only event log, tiered external monitor, single-chokepoint
spawning, SQL-atomic token accounting — that is being slowly eaten by one
1145-line god module. `coordinator.py` has grown a 330-line state machine
(`_drive_agent`) that does dispatch, spawning, protocol parsing, token
accounting, advisory delivery, synthesis, and recursive re-dispatch in one
place; until that's split, every other improvement is risky to land. The
SOLO + auto-commit + regression-test path is genuinely safe enough for a human
who reviews diffs after each run. The autonomy loop in the dashboard is
**not** ready to be left running unattended — silent monitor crashes, no crash
recovery, a startup race, and worktree disk leaks all combine to make
overnight runs a footgun. The documentation is unusually honest by AI-tool
standards, but a handful of claims are narrower than they sound and need
either tightening or backing off.

### Top 5 things to fix, in order

1. **Replace the bare `except Exception` in `_monitor_loop`**
   (`coordinator.py:1022`). The monitor swallows any error, sleeps, and
   retries forever with no logging of the underlying cause. This is the
   single biggest reliability hazard in the system because the "external
   monitor" is the safety story for autonomy.
2. **Split `_drive_agent`** (`coordinator.py:451`–779). It does six jobs.
   Pull `AgentDriver` (stream + protocol), `MonitorLoop`, and
   `DispatchLogic` (escalation/complexity/synthesis re-dispatch) into their
   own classes. Until this is done, every fix risks regressions in unrelated
   message paths.
3. **Make worktree cleanup continue past failures**
   (`worktrees.py:334`–479). Today the first `git worktree remove` failure
   abandons every later target on disk. Over hundreds of runs this turns
   into a hidden disk leak and the user has no easy way to find the orphans.
4. **Stop the dashboard autonomy start race**
   (`dashboard/server.py:138`–204). The lock is dropped before the worker
   thread is spawned; two near-simultaneous POSTs to `/api/autonomy/start`
   can launch two loops.
5. **Add a token burn-rate advisory**, then make `TOOL_CALL_HARD_CAP`
   (`coordinator.py:52`) per-role instead of a single global 60. As built,
   you only learn the run will blow its budget once it has, and a legitimate
   code-reviewer agent that runs many `Read`/`Grep` calls gets killed for
   doing its job.

### Top 3 things NOT to touch

These are good. Resist the temptation to "improve" them in the name of
consistency.

1. **Append-only SQLite event log** as the source of truth for replay,
   dashboard, and monitor input. This is the single most professional thing
   in the codebase.
2. **SQL-atomic token accounting** via `UPDATE ... = tokens_used + ?`
   (`store.py:142`-ish). The previous read-modify-write bug being replaced
   by the SQL increment is the right call.
3. **Tiered monitor authority** (ADVISORY before HARD_STOP). Hair-trigger
   kills are worse than the missed-stop case for a personal tool. The
   tiering is the right policy even if its latency is a known weakness.

---

## 2. Architecture critique, module by module

Verified line counts (from `wc -l`, 2026-05-13):

```
coordinator.py    1145
roles.py           645
agent.py           567
worktrees.py       479
verification.py    300
store.py           216
run.py              95
launch_safety.py    25
                  ----
  total core      3472
```

For a personal stdlib-only orchestrator, ~3.5k LoC is reasonable. The problem
is the distribution: one third of the code is in one file, and most of that
file is one method.

### `coordinator.py` — the central problem

This is where almost every issue in this review lives.

**`_drive_agent`** at line 451 runs to about line 779 — roughly 330 lines in
one async function. It handles, in one body:

- The async `for msg in agent.stream()` loop and every protocol message
  (`spawn_request`, `spawn_batch`, `escalate`, `complexity`, `tool_use`,
  `complete`, `error`).
- Per-agent token accounting and the `_accounted_tokens` dict.
- Advisory drainage and injection into child task prompts.
- Synthesis re-spawning when a lead spawned children but didn't emit
  TASK_COMPLETE.
- Two recursive re-dispatch branches — escalation around line 677 and
  complexity around line 737 — that are nearly copy-paste of each other.

That last point is the worst part. The escalation and complexity blocks each
re-run the dispatcher, build a new lead role, spawn it, and recursively call
`_drive_agent` again. They're 70-ish lines of near-duplicate logic, which
means any change to one needs to be made to the other, and they share enough
state (`_complexity_redispatched`, `_active_agents`, `_advisories`) that
forgetting to mirror a change is a real risk.

The tool-call hard cap is enforced inside the same loop
(`coordinator.py:612`, `615`, `619`) and a second time for the dispatcher
(`coordinator.py:272-275`) and a third time for the monitor
(`coordinator.py:955-959`). Three sites, one constant, no test that they stay
in sync.

There is one bare `except Exception:` at `coordinator.py:1083` (in `_kill_all`,
swallows everything). That one is defensible — you really do want to keep
killing other agents even if killing one fails. But it should at least log
the failure once.

There's also a meaningful `except Exception as e:` at `coordinator.py:1022`
in `_monitor_loop`. That one is **not** defensible (see §3, item 1).

**Recommendation.** Split the file. A reasonable target shape:

| New module | Responsibility | Approx LoC |
|---|---|---|
| `coordinator.py` | spawn gate, budget, depth, role-permission checks | 350–400 |
| `agent_driver.py` | stream consumption, protocol handling, child spawning | 350–400 |
| `monitor.py` | the monitor loop with proper error handling | 150 |
| `dispatch.py` | dispatcher invocation, escalation, complexity, synthesis | 200–250 |

This is a non-trivial refactor but it's the only one that unblocks every
other change in this document.

### `agent.py` — actually fine

567 lines, no business logic, just subprocess management and protocol parsing.
This module is the most well-scoped piece of the codebase. Two specific
nits:

- **`_resolve_binary` calls `shutil.which` synchronously** inside an async
  spawn path (around line 39). On Windows with a long PATH this can take
  tens of milliseconds and blocks the event loop. Wrap it in
  `asyncio.to_thread`, or cache the resolved path on the `Agent` class.
- **Codex unknown event types are silently dropped** in `_handle_codex_event`
  (around line 530). If Codex changes its event schema, the agent stops
  emitting useful messages, the stream ends, the lead synthesizes empty
  results, and there is no log line that says "I saw an event type I didn't
  recognize." Log unknown types at INFO with the type name so you can detect
  schema drift.

### `store.py` — mostly right, one false claim

The atomic SQL increment is the right pattern and credit for it is in §9.

The thing to be honest about: the comment claiming "atomic read-modify-write"
or "the source of truth survives crashes" overstates what SQLite gives you
with `PRAGMA synchronous=NORMAL`. A crash between the Python `commit()` and
the OS fsync can lose the most recent delta. It is fine to keep that pragma
for performance, but the docstring should say "writes are atomic *at the row
level* and durable *up to the last fsync*; with synchronous=NORMAL, the most
recent commit may be lost on hard crash." Honest words, no behaviour change.

### `verification.py` — vibe-checking with a verifier costume

`build_verifier_prompt` (around line 38) tells the verifier to "run a real
runtime check and report PASS or FAIL." It does not say *what* a real runtime
check is. Different verifier instances will check different things on the
same task: one might run a test, another might re-read a file, a third might
just decide based on the worker's output text. There is no schema of
verification techniques per task type, so what passes the gate varies run to
run.

`maybe_auto_commit` (around lines 184–300) has a real safety net: it runs
`test_*.py` files and reverts the commit on any test failure (around lines
263–267). That is a genuine safeguard. The reason this matters: the
documentation talks as if the verifier is what makes auto-commit safe. It
isn't. The regression test gate is. The verifier is a confidence boost that
makes the operator more likely to trust the system; the regression tests are
what would actually catch a bad commit. Two different things.

The mitigation is small: rename, in your own head and in the docs, "the
verifier" to "the worker double-checks itself" and "the auto-commit gate" to
"regression tests revert bad worker output." That separation is the truth.

### `launch_safety.py` — 25 lines, named for more than it does

The whole file is a `git_safety_check` that runs `git status --porcelain` and
reports `safe` if the working tree is clean. That is one specific kind of
safety. The name implies more.

Things it does *not* check:

- Whether HEAD is on a branch you care about (vs. detached, vs. a stale
  branch you forgot you were on).
- Whether there's a remote configured and whether you can push.
- Whether there are stashed changes you set aside on purpose.
- Whether another orchestrator process is currently writing to the same
  worktree.
- Whether the project directory is the one you think it is.

Two reasonable directions: either expand the file to genuinely cover those
cases (it'd grow to ~80 lines and would actually earn the name), or rename
to `git_dirty_check.py` so the next maintainer doesn't read the import and
assume more protection than it provides.

### `worktrees.py` — disk leaks on partial failure

`cleanup_merged_specialist_worktrees` (lines 334–479) does a preflight pass,
then iterates through each merged target and calls `git worktree remove`. The
critical bit: when a removal fails, it sets `result["failed"]` and
`return`s, leaving every later worktree on disk and on the `git worktree
list` registry.

In normal use (everything succeeds) this is invisible. The failure mode shows
up over time: sporadic worktree removal failures (file locks, antivirus,
concurrent git processes on Windows) accumulate worktrees in the worktree
root. After dozens or hundreds of runs you have orphan directories whose
provenance you can't easily trace.

Fix is mechanical: collect failures per item, continue processing the rest,
return both the removed list and the per-item failures so the caller can log
and the operator can see what leaked.

The other thing in this file that's worth flagging: `specialist_verdict_passed`
(lines 37–59) checks for `passed`, `pass`, `ok`, `verdict`, `status`, `result`,
`outcome` and accepts both PASS and VERIFY_PASS. Seven keys is a smell. It
means the verdict schema isn't converged, and a one-letter typo by a
specialist agent ("passe", "PASSING") will silently turn into a FAIL. The
failure mode is conservative (reject when in doubt), so it doesn't hurt
correctness, but it makes verdicts noisy to debug. Pick one schema for
verdicts and validate it where they're produced, not where they're consumed.

### `dashboard/` — real working UI, two real bugs

The good news: this is a real, functional, stdlib-only HTTP server with a
working frontend. It binds `127.0.0.1` by default, so the no-auth design is
acceptable for a dev tool on your laptop. Don't ever expose this on a LAN
without putting auth in front of it.

The bugs:

- **Autonomy start race in `dashboard/server.py:138`–204.** The flow is:
  acquire `_AUTONOMY_LOCK`, check `running`, release the lock, do some
  validation, then `Thread(...).start()`. Two near-simultaneous POSTs can
  both pass the `running` check before either has started their thread.
  Both threads start, both flip `running=True`, the UI gets confused state,
  and you have two autonomy loops competing. The coordinator's pre-spawn
  budget will limit damage but the UI lies to you about how many loops are
  alive. Fix: hold the lock through `t.start()` and the `_set_autonomy(...)`
  that flips `running=True`.
- **Stale state reads in the autonomy loop.** Updates go through the lock
  (`_set_autonomy` in `dashboard/runtime.py` around lines 103–105), but
  reads in the loop don't, so the loop can make decisions based on a
  half-updated dict.

The frontend is a ~2500-line HTML/CSS/JS string in `dashboard/frontend.py`.
Not a bug. Calling it out so you know that any UI change means editing a
Python triple-quoted literal. If that becomes painful, switch to a
`templates/index.html` file and read it from disk; you don't need a build
tool for what this UI does.

---

## 3. Concrete bug-and-anti-pattern list

Severity is calibrated to *this* project — a personal automation tool that
runs on one machine, with you reviewing diffs. "High" means it can break a
run silently. "Medium" means it costs you time or money. "Low" means it's a
real wart but won't burn you in normal use.

| # | Severity | Issue | Location | One-line fix |
|---|---|---|---|---|
| 1 | High | Bare `except Exception` in `_monitor_loop` swallows the cause, sleeps, retries forever | `coordinator.py:1022` | Log the exception with traceback, count consecutive failures, give up after N |
| 2 | High | `_drive_agent` god function (six responsibilities, ~330 lines, two near-duplicate re-dispatch blocks) | `coordinator.py:451`–779 | Extract `AgentDriver` + `DispatchLogic` |
| 3 | High | No crash recovery: if Coordinator dies, in-memory `_active_agents`/`_advisories` are lost; subprocesses continue as zombies | `coordinator.py:109`–117 | On startup, scan event log for unfinished tasks and either resume or mark abandoned |
| 4 | Medium | Soft-fail on protocol JSON parse — malformed `SPAWN_REQUEST: {...}` becomes plain text and the spawn vanishes | `agent.py:84`, `139`–166 | If a known marker is present but JSON is invalid, yield `protocol_error` instead of `text` |
| 5 | Medium | `TOOL_CALL_HARD_CAP = 60` is one global magic number, applied to dispatcher, leaf agents, and monitor alike | `coordinator.py:52` (used at `:272`, `:612`, `:955`) | Move to `CoordinatorConfig` and let each role override |
| 6 | Medium | Monitor cannot kill a specific stuck child — only ADVISORY (delivered to lead, who may already be dead) or HARD_STOP (kills everything) | `coordinator.py:_monitor_loop` | Add a `KILL_AGENT` advisory type that the coordinator can act on without touching siblings |
| 7 | Medium | No token burn-rate tracking; you only know you're going to blow budget when you do | `coordinator.py:_account_agent_tokens` | Compare cumulative tokens against elapsed time and remaining budget; emit `RUNAWAY` advisory when projected to overrun |
| 8 | Medium | Worktree cleanup stops at the first failure, leaks the rest | `worktrees.py:334`–479 | Continue through all targets; return successes and per-item failures |
| 9 | Medium | Dashboard autonomy start race: lock dropped before `t.start()` | `dashboard/server.py:138`–204 | Hold the lock through start + state flip |
| 10 | Low | `_active_agents` dict can leak zombies if a coroutine raises before cleanup | `coordinator.py:110`, `:445`, `:636`, `:998` | Wrap the spawn-to-cleanup span in `try/finally` so cleanup runs on any exit |
| 11 | Low | Stderr/stdout deadlock theoretically possible despite 10MB stream limit | `agent.py:328`, `:337`–349 | Use `asyncio.gather` over both pipes with cancellation, or a select-style multiplex |
| 12 | Low | Magic numbers spread across modules instead of `CoordinatorConfig` | `coordinator.py:52`, `:60`, `:61`; `agent.py:179` | Move to one config dataclass with documented defaults |
| 13 | Low | Arbitrary string truncations (300/500/1000/2000/4000 chars) sprinkled across coordinator with no rationale | `coordinator.py:151`, `:159`, `:181`, `:228`, `:282`, `:294`, `:443`, `:499`, `:519`, `:560`, `:599`, `:627`, `:676`, `:736`, `:795`, `:854`, `:968`, `:1024` | Three named constants (`SHORT`, `MEDIUM`, `LONG`) with comments on what they're meant to bound |
| 14 | Low | `_resolve_binary` calls `shutil.which` synchronously in async path | `agent.py:39` | `asyncio.to_thread`, or cache result per `Agent` class |
| 15 | Low | No retries / backoff anywhere — denied spawns and failed dispatcher calls just give up | `coordinator.py:369`–379, `:242`–245, `:944` | A single retry helper with bounded retries + jitter |

The sheer concentration of `coordinator.py` line numbers in this table is the
clearest argument for the split in §2. The reason every other fix is
described as "easy after the split" is that the split actually makes them
testable in isolation.

---

## 4. Decisions audit

Going through `DECISIONS.md` decision by decision. Rating scale: **Solid**
(well-reasoned and load-bearing), **Reasonable** (defensible but
under-justified), **Hand-wavy** (a hypothesis dressed as a decision),
**Wrong** (the rationale doesn't survive scrutiny). For brevity I'm
paraphrasing the rationale rather than quoting the full text.

- **§1 — Claude Code as engine.** *Solid.* The plan-credit cost argument is
  real and acknowledging that subprocess management is "gnarlier than the
  Anthropic SDK" is honest. This is the only decision that's been validated
  by actually using the system at scale.
- **§2 — No hardcoded CEO.** *Solid.* The dispatcher saves real tokens on
  trivial tasks. This is the most user-visible win of the architecture.
- **§3 — All spawning through the Coordinator.** *Solid.* This chokepoint is
  what makes per-task budgets enforceable at all. Without it, agents would
  routinely exceed budget and you'd have no audit trail. Code complexity
  cost is acknowledged, which is the right tradeoff to name.
- **§4 — External tiered monitor.** *Solid in concept, weak in execution.*
  The principle (monitor reads the event log, not agent self-reports) is
  correct. What the decision doesn't say: the main loop only checks
  `_hard_stop_reason` between agent yields, so a stuck tool call delays the
  stop until the tool returns or the heartbeat fires. The 90-second monitor
  interval also isn't justified. Add a sentence acknowledging the latency.
- **§5 — Two creative thinkers (inverter + analogist).** *Hand-wavy.* The
  rationale ("different cognitive strategies push toward divergent outputs")
  is a hypothesis with no validation in the changelog. The decision text
  itself half-admits this: it reads like a placeholder waiting for an
  empirical answer. If you ever do measure thinker output divergence, write
  the result back into this section.
- **§6 — Thinkers run in parallel.** *Reasonable.* The "thinker B sees A's
  output and converges" argument depends on prompt design that the decision
  doesn't cover. As long as the prompts don't leak each other (they don't
  today), the decision holds.
- **§7 — Creative thinkers are leaf agents.** *Opinion framed as principle.*
  "Creative ideation that recursively delegates becomes a philosophy
  seminar" is a vivid line but not an argument. A different philosophy could
  reasonably reverse this. Fine to keep — just don't promote it from
  "current preference" to "law of the system."
- **§10 — No runtime role creation.** *Honest deferral, not a decision.*
  The text explicitly says "the user originally asked for full runtime role
  creation. After discussion, we agreed [to defer]." That's a deferral
  log entry, not a principled choice. Could easily reverse without any
  architectural pain.
- **§11 — Stdlib only.** *Solid for the actual scope.* For a personal tool
  on one laptop, the 100–200 LoC of boilerplate cost is worth not
  installing anything. If this ever became a team tool, this decision is
  the first to reverse.

**Missing justifications worth adding to `DECISIONS.md`:**

- Why dispatcher runs on Sonnet, not Haiku. (Cost? Capability? Latency?)
- Why monitor interval is 90 seconds specifically. (Empirical? Guess?)
- Why `TOOL_CALL_HARD_CAP = 60`. (Largest legitimate run you observed?)
- Why heartbeat is 5 minutes. (Longest legitimate tool call you observed?)

Each of these is a number that someone will eventually want to change. If
you don't write down where it came from, the future-you will pick a new
number with the same lack of reasoning.

---

## 5. Documentation truthfulness check

Claims made in the docs vs. what the code actually does. Fix the docs, not
the code, in every row below.

| Claim (where it appears) | Reality | Fix |
|---|---|---|
| "Append-only event log is the source of truth" | True for SQLite-resident state; **false** for `_active_agents`, `_advisories`, `_accounted_tokens`, `_complexity_redispatched`. Those are in-memory only and lost on Coordinator crash. | Add: "in-memory orchestration state (active agents, advisories, accounting dedupe) is **not** logged and is lost on crash." |
| "Atomic read-modify-write on `tasks.tokens_used`" | Atomic at the row level via SQL. **Not** crash-safe given `synchronous=NORMAL`. The most recent commit can be lost on hard crash. | Say "atomic at the row level, durable up to the last fsync, may lose the most recent delta on crash." |
| "External monitor with tiered authority" | Correct in policy. Not real-time: HARD_STOP is observed only at agent-yield boundaries and after the next monitor tick. | Add: "monitor latency = monitor_interval + time-to-next-yield." |
| "Auto-commit only on VERIFY_PASS" | Literally true. But "VERIFY_PASS" is whatever the verifier model decides counts as verification on a given run. The actual safety gate is the regression-test pass after commit. | Reword to: "Auto-commit fires on VERIFY_PASS *and* a green regression run." Stop describing the verifier as the safeguard. |
| README: "Auto-promotion on ESCALATE is not yet wired — step 3" | The escalation re-dispatch path exists in `coordinator.py:_drive_agent` around line 677. | Either delete the README sentence or qualify it. (Verify which interpretation is correct before editing.) |
| CLAUDE.md: "Current top-of-stack work: verify Claude Code CLI integration" | CONTEXT.md items 1–4 are marked ✅. The "current top-of-stack" line is stale. | Update CLAUDE.md to whatever the actual current top-of-stack is, or delete the line. |
| Docs framing of "self-improvement" | The system can run pre-scoped ideas and commit on a green regression run. It is not autonomously authoring new ideas or evolving its own architecture. | Use "supervised self-modification on a bounded idea queue" or similar. The current word ("self-improvement") oversells it. |

This list is short on purpose. The documentation is largely honest by AI-tool
standards — most claims hold up to scrutiny. The handful above just need
hedging.

---

## 6. Feature-by-feature comparison

This is the section you specifically asked for. The point is **not** "you
should have used framework X." You took that question off the table. The
point is: for each capability you've built, here's whether the obvious
alternatives have it, do it better, or don't have it at all. That tells you
where your moat is and where you're paying maintenance cost for parity work.

Note on currency: this comparison is built from existing knowledge of these
projects' capabilities as of late 2025/early 2026. If you want any specific
row double-checked against today's docs, name it and I'll fetch.

| Feature | This orchestrator | LangGraph | CrewAI | Claude Code subagents |
|---|---|---|---|---|
| Per-task topology decision | **Yes** — dispatcher emits FAST_PATH/SOLO/TEAM at runtime | Possible via conditional edges, but you wire it yourself per graph | No — crew is fixed at construction | No — model decides per Task tool invocation |
| Roles / system-prompt registry | `roles.py` static + dynamic build via `build_lead_role` | Nodes are functions; no role concept built in | First-class role abstraction with goals, backstories, and memory | Subagent definitions in markdown files, model-routed |
| Concurrent agent spawning | `asyncio.gather` in SPAWN_BATCH, real parallelism | Native via parallel edges in the graph | Sequential by default; concurrency is opt-in | Native parallelism via Task tool fan-out |
| External monitor (separate model watching the system) | Tiered Haiku monitor, reads event log | None — you'd build it | None — you'd build it | None |
| Append-only structured event log | SQLite, queryable, dashboard-replayable | Built-in checkpointing + state replay (more sophisticated than yours) | Limited — text logs, not structured | Transcript only; not queryable structured state |
| Budget enforcement (tokens, slots, depth) | Token + agent slot + max depth, pre-spawn | None built-in | None built-in | None |
| Cost model | Plan/CLI subscription credits | API per-call billing | API per-call billing | Plan/CLI subscription credits |
| Persistent UI for inspection | Yes — localhost dashboard with live event stream | LangGraph Studio (cloud or local image) | None first-party | None |
| Self-improvement / autonomy loop | SCOUT + ideas.md + auto-commit + regression gate | Possible to build, no template | Possible to build, no template | Possible via slash commands + hooks, no template |
| Crash recovery | None — in-memory state lost, subprocesses become zombies | Checkpointing restores graph state mid-run | Limited | N/A (per-invocation) |
| Verification of work | Verifier role + regression-test gate | Tool-based, you wire it | Manager-agent reviews | None built-in |
| Code-tooling integration (Read/Grep/Edit etc.) | Whatever Claude Code can do | None native | None native | First-class — it's the whole point |
| Multi-engine support | Yes (Claude + Codex) | Yes (any LLM via langchain) | Yes (any LLM via litellm) | Claude only |
| Distributed execution | No | Yes (LangServe / cloud platform) | Yes (paid) | No |
| Setup friction | `python run.py`, no deps | pip install langchain + langgraph, learn the graph API | pip install crewai, learn the role API | None — ships with Claude Code |

### Where this orchestrator wins outright

- **Cost.** Plan-credit billing on Claude Code is the genuine cost moat
  vs. LangGraph and CrewAI on API billing. You should weight this heavily;
  it is the single biggest reason to keep the orchestrator alive vs. moving
  to LangGraph.
- **External monitor.** None of the alternatives ship one. This is real
  novelty.
- **Pre-spawn budget enforcement.** Nobody else has this. Pre-spawn matters
  because it prevents you from blowing the budget, where post-hoc tracking
  only tells you that you did.
- **Append-only event log + dashboard**, taken together. LangGraph's
  checkpointing is more sophisticated, but the integrated UI + event stream
  + live task list as one product is something you have built and they
  haven't (as of late 2025).

### Where this orchestrator is doing parity work

- **Roles.** CrewAI's role abstraction is more developed (memory, goals,
  collaboration patterns). Your `roles.py` is fine, but if you want
  cross-task agent memory, you'll be reimplementing what CrewAI has.
- **Crash recovery.** LangGraph checkpoints; you don't. If autonomy is the
  real goal, this is a gap that matters.
- **Frontend.** A single Python string of HTML/CSS/JS is workable, but if
  the dashboard ever grows real interaction (filters, search, multi-task
  diff), this becomes a real cost.

### Where this orchestrator is doing genuinely novel work

- **Per-task topology selection.** None of the alternatives do this. It is
  the architectural choice that justifies the project's existence (per your
  own framing in `DECISIONS.md` §2).
- **Tiered monitor.** Novel.
- **Verifier + regression-gate auto-commit on a worktree.** Novel as a
  combined pattern, even if each piece exists separately elsewhere.

The honest summary of the comparison: the parts of this project that *exist*
to be cheaper or more dynamic than the alternatives are paying for
themselves. The parts that exist to recreate things the alternatives already
have (roles, checkpointing, frontend infrastructure) are pure maintenance
cost. Worth scoping future work toward the moat.

---

## 7. Test-quality assessment

Coverage is shallow but honest about it. Sampling:

- **`test_coordinator_worktree_cleanup.py`** — spins up real git repos in
  temp directories, calls real `git`, tests real merges and removals. **Good
  test.**
- **`test_coordinator_complexity.py`** — fake agents with hardcoded async
  streams, patches `update_agent` and `increment_task_tokens` away, no DB
  writes. **Smoke test.** It tests the logical flow but cannot detect the
  concurrent-write loss it claims to be safe from.
- **`test_run_launch_safety.py`** — real git repo with uncommitted changes,
  real `subprocess.run` of `run.py`, asserts exit code and stderr. **Good
  integration test** for the CLI safety gate.
- **`test_verifier_windows_guidance.py`** — fetches the verifier role's
  system prompt and asserts it contains "py for Python" and
  "PowerShell-native." **Prompt-string-in-prompt-string test.** Asserts a
  string is in another string. Doesn't test that the verifier actually does
  anything.
- **`test_dashboard_api.py`** — real `ThreadingHTTPServer`, real HTTP
  requests, patches `DB_PATH` to temp. **Good HTTP integration tests** for
  the happy path. Doesn't exercise concurrent requests or error paths
  deeply.

What is **not tested**, listed in priority order:

1. Full TEAM run with worktree merges that conflict. (Worktree cleanup is
   tested, but only on already-merged worktrees. The merge path is the
   risky one and it isn't covered.)
2. Token-budget exhaustion mid-run. (Mocked away in the complexity test.)
3. Monitor loop interacting with a real running agent. (Each tested in
   isolation; the interaction is what produces the latency bug.)
4. Verifier actually executing tools and reporting Pass/Fail. (Only the
   prompt is asserted.)
5. Autonomy loop running multiple iterations end to end. (The system that
   you'd most want to leave running unattended has the least integration
   coverage.)

**Recommendation.** Don't try to add unit tests for `_drive_agent` until
after the §2 split — they'd be testing the wrong abstraction. Do add
end-to-end tests for items 1, 3, and 5 above; they're the ones that catch
real bugs.

---

## 8. Recommended fix order (P0 → P3)

Each item is scoped to be doable in an afternoon (P0 in a day) by someone
who already knows the codebase.

### P0 — fix before next autonomy run

- **P0-1.** Replace the bare `except Exception` in `_monitor_loop`
  (`coordinator.py:1022`) with: log the exception with traceback, increment
  a consecutive-failure counter, give up (and log abandonment) after N
  failures. Single biggest reliability win.
- **P0-2.** Split `_drive_agent` into `AgentDriver` + `DispatchLogic`. This
  is the prerequisite for landing P1 and P2 changes safely. See §2 for the
  target shape.
- **P0-3.** Make worktree cleanup continue past failures
  (`worktrees.py:334`–479). Return a structured result with successes and
  per-item failures.

### P1 — meaningful quality wins

- **P1-1.** Per-role `tool_call_cap` instead of the global 60.
- **P1-2.** Token burn-rate advisory in the monitor.
- **P1-3.** Fix the dashboard autonomy start race; hold the lock through
  `t.start()` and the running-flag flip.
- **P1-4.** Yield `protocol_error` when a known marker is followed by
  invalid JSON.

### P2 — quality of life

- **P2-1.** Move all magic numbers to `CoordinatorConfig` with default-value
  comments.
- **P2-2.** Either expand `launch_safety.py` to actually verify branch /
  remote / stash / concurrent runs, or rename to `git_dirty_check.py`.
- **P2-3.** Cache `shutil.which` resolution per Agent class so it doesn't
  hit the event loop on every spawn.
- **P2-4.** Log unknown Codex event types at INFO so schema drift is
  visible.

### P3 — polish

- **P3-1.** Either commit to a real frontend build (templates dir + static
  files) or write a short comment in `dashboard/frontend.py` explaining why
  it's one big string.
- **P3-2.** Update the stale CLAUDE.md "current top-of-stack" line and the
  README ESCALATE-status note.
- **P3-3.** Hedge the documentation claims listed in §5.
- **P3-4.** Pick one verdict-key schema and validate at producer side, so
  `specialist_verdict_passed` doesn't need to check seven keys.

### P4 — only if you go beyond personal-tool scope

- Real crash recovery (resume from event log on restart).
- Authentication on the dashboard.
- Replace stdlib HTTP server with something that has request lifecycle
  hooks if the dashboard grows.

---

## 9. Things to leave alone

Reserved for the architectural choices that are actually correct. Do not
"clean these up" in the name of consistency.

- **Append-only SQLite event log as the source of truth** for
  dashboard, monitor, and replay. Most LLM systems are fire-and-forget; this
  one isn't. This is the most professional thing in the codebase.
- **SQL-atomic token accounting** via `UPDATE ... = tokens_used + ?`. The
  right pattern. Don't be tempted to "simplify" by reading first.
- **External monitor on a different model** (Haiku) reading the event log
  rather than asking agents how they're doing. Agents lie to themselves;
  the log doesn't.
- **Tiered authority** (ADVISORY before HARD_STOP, with at least one prior
  advisory required for HARD_STOP). Hair-trigger kills are worse than missed
  ones for a personal tool.
- **All spawning through the Coordinator.** The single chokepoint is what
  makes budgets enforceable. Don't let convenience tempt you to add a
  back-door spawn path.
- **Protocol-driven agent communication** over stdout markers. Engine-
  agnostic by construction. The fact that Codex can be plugged in at all is
  evidence this was the right design.
- **Stdlib only.** Right call for the actual scope. The 100–200 LoC cost is
  small and you keep zero-friction installs. If you ever go to a team
  context, this is the first decision to reverse — but for now it stays.

---

## 10. The honest closing

The biggest risk in this project is not any single bug in the table. It is
that you're alone, and the system is starting to talk to itself: the
verifier verifies the worker, the monitor watches the verifier, the
dispatcher chooses the topology, and the dashboard reports on all of them.
Each layer feels like it adds safety; in aggregate, they can produce a
confident "this run was successful" log that nothing in the system actually
verified end-to-end.

The mitigation isn't more layers. It's narrowing the system's claims:
"the verifier looked at the output" is a claim, "the regression tests
passed" is a different claim, and the auto-commit gate should compose them
explicitly rather than reporting "VERIFY_PASS" as if it meant a single
thing. Section 5's documentation fixes are the cheapest thing in this
review and probably the highest-ROI for your future self.

Everything else — the split of `_drive_agent`, the monitor exception fix,
the worktree leak, the autonomy race — is well within your reach. The
project is small enough to fix and large enough to be worth fixing. The
architecture spine is genuinely good. Believe the praise in §9; do not
soften the criticism elsewhere.
