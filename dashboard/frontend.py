"""Loader for the static dashboard HTML.

Before Phase 3a this module embedded the entire 2,565-line dashboard
HTML/CSS/JS as one Python r-triple-quoted string literal. Editing it
meant editing a Python literal in a Python file with no HTML tooling,
no syntax highlighting, and no jump-to-line correlation with the
browser's DevTools line numbers. Every UI tweak hurt.

The split: the actual HTML/CSS/JS now lives in
`dashboard/static/index.html` (one self-contained file with inline
<style> and <script> blocks — same structure as before, just on disk).
This module reads that file at import time and exposes `INDEX_HTML` so
existing callers (`server.py`, the dashboard `__init__.py` re-export,
the tests that introspect `INDEX_HTML`) keep working unchanged.

A future split will pull CSS into `static/app.css` and JS into
`static/app.js`, served by `server.py` from `/static/*`. For now, one
file gets us out of the Python-string-of-HTML pain without changing
the server contract.
"""
from pathlib import Path

STATIC_DIR = Path(__file__).resolve().parent / "static"
INDEX_HTML_PATH = STATIC_DIR / "index.html"

# Loaded at import. The dashboard server is a long-running process; one
# disk read at startup is fine, and `INDEX_HTML` stays a plain string
# for callers that introspect it (tests, repr in error pages, etc.).
INDEX_HTML = INDEX_HTML_PATH.read_text(encoding="utf-8")
