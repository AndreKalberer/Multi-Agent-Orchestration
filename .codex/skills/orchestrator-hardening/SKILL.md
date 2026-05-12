---
name: orchestrator-hardening
description: Use when making safety, documentation, or reliability hardening changes in this orchestrator repo, especially around agent launch permissions, worktree behavior, dashboard launches, and regression verification.
---

# Orchestrator Hardening

Use this workflow for changes that alter how the orchestrator launches agents, writes to project directories, manages worktrees, verifies runs, or describes current behavior in docs.

## Steps

1. Read `CONTEXT.md` and `DECISIONS.md` before changing behavior.
2. Check `git status --short` and preserve unrelated user changes.
3. Prefer conservative defaults for any path that gives agents write or shell access.
4. Keep dashboard launch behavior consistent with CLI behavior; if a dashboard endpoint bypasses a safety check, make that explicit and narrow.
5. Keep comments and docs aligned with the code, especially `README.md`, `CONTEXT.md`, and any prompt strings that agents read.
6. Add or update focused `unittest` coverage for behavior changes.
7. Run `python -m unittest` and `git diff --check` before reporting completion.

## Safety Notes

- Never weaken dirty-worktree checks for normal user-initiated runs without a documented reason.
- Treat unattended autonomy and manual dashboard actions separately; unattended queue maintenance may need different safety behavior than arbitrary implementation tasks.
- If worktree creation fails in TEAM self-improvement mode, fail closed instead of falling back to shared `PROJECT_DIR` writes.

## Example Prompts

- "Harden the dashboard launch behavior so agents do not bypass dirty repo checks accidentally."
- "Update the orchestrator docs after changing Codex/Claude engine behavior and run the regression tests."
