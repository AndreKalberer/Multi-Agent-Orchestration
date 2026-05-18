# STATE — what works today

This file describes what the orchestrator can actually do *right now*,
end-to-end, from a clean install on the user's machine. It does NOT
describe the design (`CONTEXT.md`) or the reasoning behind the design
(`DECISIONS.md`) or the roadmap (the plan file outside this repo).
Read this first if you're trying to decide whether this project is
useful to you.

If a thing isn't on this list, assume it doesn't work yet.

## Setup that's known to work

- Windows 11 with Python 3.13 and the bundled `claude` CLI installed via
  the Claude Code installer. Tested 2026-05-13.
- Linux is plausible — there's no Windows-specific code outside the
  `sys.platform`-gated cleanup branches — but it isn't part of the
  regular test loop.
- No third-party Python dependencies. `py -m unittest discover -s tests
  -t .` runs the 55-test suite in under 10 seconds with stdlib alone.

## End-to-end paths that work

### 1. CLI: trivial FAST_PATH question

```
python run.py "what is 2+2"
```

Spawns the dispatcher, which decides FAST_PATH and answers directly. No
specialist agents spawn. Returns "4" in ~10 tokens. Verified via the
event log: `SELECT * FROM events WHERE task_id = '...' ORDER BY ts;`.

### 2. CLI: SOLO with file writes

```
python run.py "create a file called fib.txt containing the first 10
Fibonacci numbers, one per line, then read it back to verify."
```

Dispatcher routes SOLO, spawns a `solo_coder` agent with Write + Read
allowed, agent writes the file, emits `TASK_COMPLETE`. File appears at
`$TEMP/orchestrator-workspaces/task_*/agent_*/fib.txt`.

### 3. CLI: TEAM with parallel specialists

```
python run.py "Build three INDEPENDENT Python modules (tokenize,
wordstats, format) with tests and a creative README, fully
parallelizable."
```

Dispatcher routes TEAM. Lead emits `SPAWN_BATCH` of 3 coders + 1 writer
concurrently. Specialists run in parallel under `asyncio.gather`, each
producing real files. Synthesis pass at the end re-spawns the lead's
role with `--resume` so the final answer summarises the children's
work rather than echoing the pre-spawn SPAWN_BATCH JSON.

### 4. Dashboard: launch + inspect + autonomy

```
py -m dashboard
```

Serves at `http://localhost:8765/`. Bound to 127.0.0.1 — do not expose
on a LAN without auth (there is no auth). You can:

- Submit a new task from the UI; the events table updates live as the
  run proceeds.
- Browse past tasks and their full event stream.
- Start the autonomy loop against a project directory (clean git tree
  required; the launch gate refuses dirty repos by default).
- Stop the autonomy loop.
- Trigger one-off idea generation.

### 5. Self-improvement on a real repo (bounded)

`PROJECT_DIR=/path/to/repo python run.py "small targeted task"` —
agents share the project directory, with full Edit/Write/Bash access.
Dirty-repo gate refuses to launch unless `ORCHESTRATOR_FORCE_DIRTY=1` is
set. TEAM mode is refused in this configuration unless `WORKTREE_ROOT`
is also set (parallel specialists writing to the same directory would
race). SOLO mode is the supported path.

Auto-commit is opt-in (`CoordinatorConfig.auto_commit=True`). When on,
the verifier's PASS verdict triggers a commit; the regression-test pass
(`test_*.py` in `project_dir`) is what actually decides whether the
commit stays — if any test fails, a new commit reverts the change. The
verdict line is decoration; trust the regression-test gate.

## End-to-end paths that DO NOT yet work

- **Crash recovery.** If the Coordinator process dies, in-memory state
  (`_active_agents`, `_advisories`, `_accounted_tokens`) is lost. The
  event log preserves history but there's no auto-resume; subprocesses
  may become zombies and the dashboard will show a `running` task that
  is no longer alive. You'd notice within the next monitor wake; manual
  cleanup is "kill stray claude/codex processes."
- **Run replay UI.** The event log is queryable via SQLite directly,
  but there is no "scrub through a past task in the dashboard" view yet.
- **Run comparison UI.** Same — no side-by-side compare.
- **Scheduled runs (cron-style).** The autonomy loop polls an
  `ideas.md` checklist on an interval; there's no per-task cron entry.
- **Multi-project view.** One project at a time from the dashboard.
- **Distribution.** There's no installer. You run the CLI from a checkout.

## Known sharp edges in the working paths

- **Monitor on Haiku snapshots is a partial safeguard.** Catches stuck
  loops and runaway tokens; misses subtle "confidently wrong work."
  Tiered authority (advisory → hard stop) absorbs false positives. After
  5 consecutive unhandled exceptions in `_monitor_loop`, the monitor
  abandons itself loudly; the run continues without external supervision.
- **Dispatcher classification bias.** Empirically biased toward
  FAST_PATH unless explicitly told otherwise. The current prompt forbids
  FAST_PATH for tasks with side effects; ambiguous tasks may still
  surprise you.
- **The lead in `-p` mode is one-shot.** `_synthesize_lead` re-spawns
  the lead with `--resume` to fake multi-turn so the final answer
  reflects the children's work. If you're seeing the SPAWN_BATCH JSON
  as the final answer instead of a summary, the synthesis pass didn't
  fire — check the event log for `lead_synthesis_started`.
- **`--allowedTools` vs `--tools`.** The code passes both because
  `claude -p` mode has no human to approve permission prompts. If you
  customise the agent CLI invocation, keep both flags in sync.
- **Codex write access.** When a Codex role is given tools, it runs
  with approvals/sandbox bypassed. No-tool Codex roles stay read-only.
