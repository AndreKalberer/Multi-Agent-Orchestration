# Instructions for Claude Code working in this repo

## Read CONTEXT.md and DECISIONS.md first

Always read `CONTEXT.md` before making any changes. It captures the
design history, what's actually built versus claimed, and the open
issue list.

Then read `DECISIONS.md`. It captures the *why* behind each
non-negotiable design decision. Do not propose changes that contradict
those decisions without engaging with the reasoning recorded there.

## How the user wants to work

- **Honesty over polish.** If something doesn't work, say so directly.
  Don't dress up partial work as complete.
- **No marketing language.** Avoid framing-as-progress when the work
  hasn't actually progressed. "All tests pass" must mean tests actually
  ran, not that the file parses.
- **Surface unknowns proactively.** If you're guessing at a CLI flag,
  an API shape, or a behavior — say "I'm guessing" and verify.
- The user is non-technical and is driving development through you.
  They depend on you for quality judgment.

## Current top-of-stack work

See `CONTEXT.md` "12-item issue list." Items 1–4 are the active work:
verify Claude Code CLI integration against the current docs and a real
local run. Don't jump ahead to features until 1–4 are resolved.

## Code conventions

- Stdlib only. Adding a dependency requires updating CONTEXT.md.
- Every file starts with a module docstring explaining its role.
- Every state change writes to `store.log_event` so future dashboards
  can replay history.
- New protocol messages: add regex in `agent.py`, handler in
  `coordinator.py._drive_agent`.
- Test by running, not by parsing. `python -c "import ast; ast.parse(...)"`
  is not a test.

## When fixing the 12 items

For each item, before claiming it's resolved:
1. Show the verification — output of the actual command, the actual
   event format, the actual error.
2. Update CONTEXT.md to mark the item closed and record what you found.
3. Don't move to the next item until the user confirms.
