# Changelog

High-level arc of the project, newest first. For fine-grained history
see `git log --oneline`. For project-as-built reference see
`CONTEXT.md` and `DECISIONS.md`.

## File-layout refactor (2026-05-12)

- Tests moved to `tests/` (was 12 files at root, now in their own package).
  Run: `py -m unittest discover -s tests -t .`
- `coordinator.py` split: worktree pipeline → `worktrees.py`; verifier +
  auto-commit + regression-revert → `verification.py`. Coordinator
  shrank from 1524 → ~960 lines, public method surface unchanged.
- Dashboard flat files grouped into `dashboard/` package:
  `dashboard/{server,runtime,store,frontend}.py` + `__init__.py` +
  `__main__.py`. Entrypoint: `py -m dashboard`.
- Encoding cleanup: UTF-8 BOM and cp1252 mojibake (`â€"` for `—`,
  etc.) stripped from dashboard files left over by a Windows refactor.

## Autonomy + self-improvement loop (2026-05-08 → 11)

- **Dashboard autonomy panel.** Iterations / interval / engine pick.
  Background thread loops: pull next idea from `logs/ideas.md`,
  launch, wait for terminal status, mark attempted. Refills queue
  via the SCOUT role when empty.
- **SCOUT role.** Scans codebase (Read/Grep/Glob) and writes a
  markdown checklist of proposed improvements to `logs/ideas.md`.
  Mixes sizes deliberately — bugs, tests, docs, refactors, features.
- **VERIFIER role.** Independent agent (not the worker) that must
  run a real runtime check after worker completion. Forbidden-list:
  `ast.parse`, import-only checks, `inspect.getsource`. Emits
  `VERIFY_PASS:` / `VERIFY_FAIL:` with the actual command output
  as evidence. Tested against deliberate lies (binary, subtle, and
  shortcut-verification cases) and passes all three.
- **Auto-commit pipeline.** Verifier `PASS` + project_dir + dirty
  working tree → `git commit -am '[orchestrator self-fix] ...'`.
- **Regression-revert net.** After auto-commit, runs every
  `test_*.py` in project_dir; on failure, `git revert --no-edit
  <sha>` (non-destructive). One layer below the verifier — catches
  collateral damage the verifier doesn't know to check.
- **Git safety gate** (`launch_safety.py`). CLI and dashboard refuse
  dirty-repo launches by default. `ORCHESTRATOR_FORCE_DIRTY=1` or
  the dashboard's override checkbox bypasses it.
- **Lead synthesis pass.** When a TEAM lead exits after `SPAWN_BATCH`
  without `TASK_COMPLETE` (the common `-p` case), the coordinator
  re-spawns the lead's role with the children's outputs and
  synthesizes a real final answer. Originally the lead's pre-spawn
  text was returned as the result — useless.

## TEAM mode + git worktrees (2026-05-09)

- **6-step worktree pipeline.** TEAM specialists run in isolated
  `git worktree`s on branches `auto/<task_id>/<role>-<uuid6>`. After
  the lead's `SPAWN_BATCH`, the coordinator (1) creates a worktree
  per specialist, (2) lets each work in isolation, (3) runs the
  verifier per specialist in its own worktree, (4) merges passing
  branches sequentially into `project_dir` with `git merge --no-ff`,
  (5) aborts conflicting merges and records them, (6) cleans up
  worktrees + branches after a clean merge.
- TEAM mode is refused in `project_dir` runs without `WORKTREE_ROOT`
  set — parallel specialists writing the same shared directory is
  a race condition with no file locking.

## Codex engine (2026-05-09)

- **Alternative CLI subprocess engine.** `engine="codex"` in a role
  config (or `ORCHESTRATOR_ENGINE=codex` env var globally) runs
  `codex exec --json` instead of `claude -p ... --output-format
  stream-json`. Reasoning tier maps automatically:
  - `opus` → `model_reasoning_effort=max`
  - `sonnet` → `model_reasoning_effort=high`
  - `haiku` → `model_reasoning_effort=low`
- Codex JSONL event format (`thread.started` / `item.started` /
  `item.completed` / `turn.completed`) parsed in
  `agent._handle_codex_event`. Protocol markers (`TASK_COMPLETE:`,
  `SPAWN_REQUEST:`, etc.) are engine-agnostic.
- Caveat: Codex's gpt-5.5 follows long structured prompts less
  reliably than Claude. Lead synthesis on codex leads is amnesiac
  (no `--resume` equivalent wired yet).

## Subprocess lifecycle hardening (2026-05-08)

- `Agent.finish_accepted()` — graceful subprocess shutdown after the
  coordinator received a terminal protocol message. Distinguishes
  successful completion (status `done`, tokens recorded) from forced
  kill (status `killed`).
- Coordinator wraps `agent.start()` in try/except — missing binary
  / pipe setup failures mark the agent row `failed` instead of
  crashing the task.
- `ORCHESTRATOR_LAUNCH_ID` env var threaded through `task_started`
  event so the dashboard can correlate launch clicks to spawned tasks.
- 60-tool-call hard cap in `_drive_agent` — kills agents that loop
  on tool use without progressing (originally caught after the agent
  did 22 reads of one file).
- `StreamReader` buffer limit bumped to 10 MB (was 64KB) — large
  `tool_result` JSON lines were crashing the stream loop and
  orphaning tasks in `running` state.

## Engine + protocol robustness (2026-05-07 → 08)

- Dispatcher protocol slip fallback — if the dispatcher emits text
  without the required `FAST_PATH:` / `SOLO:` / `TEAM:` prefix, the
  coordinator captures `agent.full_output` as a FAST_PATH answer
  instead of returning "[no decision]".
- `_extract_json_after()` helper for protocol parsing — tolerates
  multi-line JSON, ```json``` code fences, preambles, and trailing
  text after the JSON. Replaces 5 brittle regexes.
- `--tools` vs `--allowedTools` flag fix in `agent._build_command`:
  `--tools` controls visibility, `--allowedTools` controls
  permission auto-approval. Old code only set `--allowedTools` so
  every "no-tools" agent actually had full Bash/Edit/Write access.
- `--strict-mcp-config` flag added so user-level MCP servers (e.g.
  Google Drive) don't leak into orchestrator agents.

## Initial system (pre-2026-05-07)

- Dispatcher decides per-task topology: FAST_PATH / SOLO / TEAM.
- Static specialists: planner, researcher, coder, reviewer, writer,
  thinker_inverter, thinker_analogist.
- Monitor agent (Haiku) wakes every 90s, reads recent events,
  emits HEALTHY / ADVISORY / HARD_STOP with tiered authority.
- Append-only event log in SQLite as source of truth.
- Stdlib-only — no external dependencies.

See `DECISIONS.md` for the *why* behind each non-negotiable design
choice and `CONTEXT.md` for the current open issue list.
