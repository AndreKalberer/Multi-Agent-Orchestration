"""Dashboard package: stdlib-only HTTP server + live viewer for the orchestrator.

Submodules:
  - server   : HTTP request handler and CLI entrypoint (`py -m dashboard`)
  - runtime  : task-launch helpers and the autonomy background-loop
  - store    : SQLite read helpers and the ideas-queue file API
  - frontend : the embedded HTML/CSS/JS string served at GET /

Public API re-exported here so existing `from dashboard import X` callers
(including tests) keep working after the flat-files-to-package refactor.
"""
from dashboard.frontend import INDEX_HTML
from dashboard.runtime import SCOUT_PROMPT, launch_run
from dashboard.server import Handler, main

__all__ = ["INDEX_HTML", "SCOUT_PROMPT", "launch_run", "Handler", "main"]
