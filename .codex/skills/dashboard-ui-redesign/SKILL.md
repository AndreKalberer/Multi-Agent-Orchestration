---
name: dashboard-ui-redesign
description: Use when redesigning or expanding the orchestrator dashboard UI while keeping the stdlib Python server and vanilla frontend architecture.
---

# Dashboard UI Redesign

Use this workflow for changes that alter `dashboard/frontend.py`, dashboard read APIs, or visual dashboard behavior in this orchestrator repo.

## Steps

1. Check `git status --short` and preserve unrelated changes.
2. Keep the dashboard dependency-free unless the user explicitly asks for a frontend build stack.
3. Prefer read-only API additions in `dashboard/store.py` and `dashboard/server.py` for aggregate UI data.
4. Keep launch, dirty-repo safety, engine selection, autonomy, and ideas actions wired through their existing endpoints.
5. Use real SQLite-backed data where possible and deterministic derived display values where the schema has no exact field.
6. Add focused `unittest` coverage for new dashboard endpoints.
7. Run the dashboard API tests and a syntax check before reporting completion.

## Visual Guidelines

- Match the existing operational-dashboard domain: compact, scannable, and work-focused.
- Use cards only for individual repeated items, panels, and dashboard metrics.
- Ensure all empty/loading/error states render without requiring existing task data.
- Keep mobile behavior stacked and avoid horizontal overflow.

## Example Prompts

- "Make the dashboard look like these agent manager screenshots."
- "Add a kanban view and executive summary view to the orchestrator dashboard."
