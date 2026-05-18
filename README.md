# orchestrator

A run platform for long-running, multi-engine AI agent work. Launch a
task, watch it stream live, replay it after the fact, compare two
engines on the same prompt, and schedule recurring runs against your
projects. Plan-credit billing via Claude Code; multi-engine support
(Claude + Codex) routed per task.

This is **not** trying to beat Claude Code at "write me a function" —
Claude Code wins there. The job here is the workloads where the *run
itself is the artifact*: overnight runs, multi-repo campaigns, audit
trails, periodic checks, and side-by-side engine experiments.

## What you get

- **Submit a task** from the CLI or a local web dashboard. The
  dispatcher decides whether to answer directly, spawn a single
  worker, or coordinate a small team — per task, not per config.
- **Watch it stream** with a live event log backed by SQLite. Nothing
  gets lost when the terminal closes.
- **Replay a past run** by scrubbing through its events on a timeline.
- **Compare engines** by firing the same task at both Claude and
  Codex side-by-side.
- **Schedule recurring runs** against a registered project — "every
  hour, ask this question and commit the change if tests pass."
- **Self-improve a repo** in a bounded way: agents work inside a
  configured project directory, the verifier double-checks, the
  regression-test gate (not the verifier) decides whether the
  auto-commit stays.

## Install

Requires Python 3.10+ and the [Claude Code CLI][cc] installed and
authenticated. Codex is optional and only needed if you want to use
the `codex` engine.

```bash
git clone <this-repo>
cd orchestrator/repo
pip install -e .
orchestrator init
```

`orchestrator init` creates `~/.orchestrator/` for your config and run
history. After that, two console scripts are on your PATH:

- `orchestrator "your task"` — same as `python run.py "your task"`
- `orchestrator-dashboard` — same as `py -m dashboard`

[cc]: https://docs.claude.com/en/docs/agents-and-tools/claude-code/overview

## Quickstart

```bash
# Smallest possible run — should answer "4" in a few seconds.
orchestrator "what is 2+2"

# A run that actually writes a file.
orchestrator "create a file named hello.txt with five primes, one per line"
```

The task's output appears in your terminal. The full event log is in
`~/.orchestrator/orchestrator.db` (or `./logs/orchestrator.db` if
you're running from a checkout).

To watch and inspect runs in a browser:

```bash
orchestrator-dashboard   # serves http://localhost:8765
```

The dashboard binds to localhost only by default and has no auth — do
not expose it on a LAN as-is. See "exposing the dashboard" below.

## The dashboard, briefly

The rail on the left has these views:

- **Home** — at-a-glance: recent tasks, autonomy status, run launcher.
- **Replay** — pick a past task, scrub through its events on a timeline.
- **Compare** — submit one task description, run it on two engines
  in parallel, see both event streams side by side.
- **Schedule** — cron-style recurring runs. Set up, enable/disable,
  delete.
- **Projects** — register a directory as a "project" with a default
  engine, budget, and auto-commit policy. Tasks launched against a
  registered path get tagged with the project.
- **Flow / Auto / Exec / Dev / Board / Dark / Site** — early demo
  views from before the project found its niche. Useful as
  different angles on the same data; can ignore for the basic flow.

## Self-improvement mode (bounded)

Point the orchestrator at a real repo and let agents work inside it:

```bash
PROJECT_DIR=/path/to/your/repo orchestrator "small bounded task"
```

Safety story, in plain terms:

1. **Dirty repos are refused by default.** Commit or stash before
   you start, or set `ORCHESTRATOR_FORCE_DIRTY=1` to override.
2. **TEAM mode is refused in this mode** unless `WORKTREE_ROOT` is
   also set. Two parallel agents writing to the same working tree
   would race; isolated git worktrees per specialist fixes that.
3. **Auto-commit is opt-in** (`AUTO_COMMIT=1`). When on:
   1. The worker writes changes.
   2. The verifier double-checks (model-vs-model; advisory).
   3. A commit happens.
   4. **Every `test_*.py` in the project runs as a regression net.
      If any fail, a new commit reverts the change.**

   That step 4 — the regression test gate — is the actual safety
   layer. The verifier verdict is decoration on top. Trust the tests.

Anything not easily reverted is still your responsibility. Don't
point this at a project you don't have backed up.

## Common workflows

### Replay a past run

Open the dashboard → Replay → click a task → drag the slider. The
event timeline filters from 0 to N as you scrub. Useful for figuring
out where a run went sideways, or showing a teammate exactly what
happened.

### Compare Claude vs Codex on the same task

Compare tab → fill in the task description → pick engine A and B →
Compare. Both columns populate live. Final results appear at the
bottom of each column when the runs finish.

### Schedule overnight runs

Schedule tab → fill in the task, optionally pick a project → set the
interval (in seconds — 0 means one-shot) and the first-fire delay →
Add. The scheduler thread wakes every 30 seconds and fires anything
that's due. Disable a schedule from its toggle; delete to remove
entirely.

## Environment variables

| Variable                       | What it does                              |
| ------------------------------ | ----------------------------------------- |
| `TOKEN_BUDGET`                 | Max tokens per task (default 500,000)     |
| `AGENT_SLOTS`                  | Max concurrent agents per task            |
| `MAX_DEPTH`                    | Max child-spawn depth                     |
| `PROJECT_DIR`                  | Real directory agents work in             |
| `WORKTREE_ROOT`                | Per-specialist git worktrees in TEAM mode |
| `AUTO_COMMIT`                  | Auto-commit verified changes (1/0)        |
| `ORCHESTRATOR_ENGINE`          | Force every role to `claude` or `codex`   |
| `ORCHESTRATOR_FORCE_DIRTY`     | Bypass the dirty-repo gate                |
| `ORCHESTRATOR_DB_PATH`         | Override the SQLite event log location    |
| `ORCHESTRATOR_WORKSPACE_ROOT`  | Override per-task workdirs                |
| `ORCHESTRATOR_CONFIG_DIR`      | Override `~/.orchestrator/`               |

## Exposing the dashboard

The dashboard ships unauthenticated and bound to `127.0.0.1`. If you
want to expose it to a LAN, the responsible setup is:

1. Put it behind a reverse proxy with basic auth or OAuth.
2. Or wait for the upcoming `--token` flag (planned in 4e).

Until then, treat the dashboard as a developer-only tool on your own
machine.

## Known sharp edges

- **Dispatcher misclassification.** The dispatcher decides FAST_PATH
  vs SOLO vs TEAM; it can guess wrong and over-simplify. The
  protocol_error path catches the worst silent-spawn-lost failures
  (Phase 0 work), but the dispatcher is the most prompt-engineering-
  sensitive part of the system.
- **Monitor on Haiku is partial.** Catches stuck loops and runaway
  tokens; misses subtle "confidently wrong work." Tiered authority
  (advisory before hard stop) absorbs false positives.
- **Compare's task-pairing is heuristic.** The Compare view assumes
  the two newest tasks created within 5 seconds of your click are the
  two it just launched. If anything else is running concurrently,
  the pairing can drift. Tracked.
- **TEAM mode in `-p` mode** uses a synthesis re-spawn pass to fake
  multi-turn so the lead can see its children's output. Works, but
  is the most architecturally fragile path.
- **No real crash recovery yet.** If the coordinator process dies,
  in-memory state is lost. The next coordinator startup marks stale
  tasks `abandoned` (Phase 1d) so the dashboard doesn't lie about
  what's running. Real resume — restarting orphaned subprocesses —
  is planned but not built.

## For contributors

Internal design notes, decisions log, brutal honest reviews:

- [`docs/contributors/CONTEXT.md`](docs/contributors/CONTEXT.md) —
  what's actually built vs. claimed.
- [`docs/contributors/DECISIONS.md`](docs/contributors/DECISIONS.md) —
  why the project is shaped this way.
- [`docs/contributors/REVIEW.md`](docs/contributors/REVIEW.md) —
  bug-by-bug code review from 2026-05-13.
- [`docs/contributors/CHANGELOG.md`](docs/contributors/CHANGELOG.md).
- [`STATE.md`](STATE.md) — verb-level "what works today" reference.
- [`CLAUDE.md`](CLAUDE.md) — instructions for Claude Code working in
  this repo.

Run the test suite with:

```bash
py -m unittest discover -s tests -t .
```

85 tests, sub-20-second runtime, stdlib only.

## License

MIT.
