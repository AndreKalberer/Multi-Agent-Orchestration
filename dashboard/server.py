"""
Dashboard HTTP entrypoint: stdlib-only server for the orchestrator event log.

Run from the repo root:
    py -m dashboard                 # serves on http://localhost:8765/
    py -m dashboard --port 9000

The dashboard polls SQLite (logs/orchestrator.db) and renders the live
state of running and past tasks. New tasks can be submitted from the UI
(POST /api/run). The server spawns run.py as a detached subprocess; the
new task appears in the polling cycle once it writes its first row.

Design notes:
- No external dependencies; only stdlib.
- /api/run spawns run.py in a separate process and returns immediately.
  The subprocess inherits the dashboard's env, so PYTHONUTF8 /
  WORKSPACE_ROOT / TOKEN_BUDGET / AGENT_SLOTS / MAX_DEPTH set when
  starting dashboard.py also apply to launched runs.
- The HTML page polls SQLite-backed JSON endpoints. SQLite supports
  concurrent readers because WAL mode is enabled by store.py.
"""
import argparse
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from dashboard.frontend import INDEX_HTML
from dashboard.runtime import (
    SCOUT_PROMPT,
    _AUTONOMY_LOCK,
    _AUTONOMY_STATE,
    _AUTONOMY_STOP,
    _autonomy_loop,
    launch_run,
)
from dashboard.store import (
    DB_PATH,
    get_dashboard_summary,
    get_events,
    get_ideas_log,
    get_task_summary,
    list_tasks,
)
from launch_safety import git_safety_check


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        # Quieter: skip per-request console logging.
        pass

    def _send(self, status: int, body: bytes, ctype: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _send_json(self, obj) -> None:
        body = json.dumps(obj, default=str).encode("utf-8")
        self._send(200, body, "application/json; charset=utf-8")

    def _send_html(self, html: str) -> None:
        self._send(200, html.encode("utf-8"), "text/html; charset=utf-8")

    def _send_404(self) -> None:
        self._send(404, b"not found\n", "text/plain; charset=utf-8")

    def do_GET(self) -> None:
        url = urlparse(self.path)
        path = url.path
        qs = parse_qs(url.query)

        if path in ("/", "/index.html"):
            self._send_html(INDEX_HTML)
            return

        if path == "/api/config":
            self._send_json({
                "repo_dir": str(Path(__file__).resolve().parent.parent),
            })
            return

        if path == "/api/dashboard/summary":
            self._send_json(get_dashboard_summary())
            return

        if path == "/api/autonomy/status":
            with _AUTONOMY_LOCK:
                self._send_json(dict(_AUTONOMY_STATE))
            return

        if path == "/api/ideas":
            project_dir = qs.get("project_dir", [""])[0]
            if not project_dir:
                with _AUTONOMY_LOCK:
                    project_dir = _AUTONOMY_STATE.get("project_dir") or ""
            self._send_json(get_ideas_log(project_dir=project_dir))
            return

        if path == "/api/tasks":
            status = qs.get("status", [""])[0]
            q = qs.get("q", [""])[0]
            self._send_json(list_tasks(status=status, q=q))
            return

        if path.startswith("/api/task/"):
            rest = path[len("/api/task/"):]
            if "/events" in rest:
                task_id, _ = rest.split("/events", 1)
                since = float(qs.get("since", ["0"])[0] or 0)
                self._send_json(get_events(task_id, since=since))
                return
            task_id = rest.rstrip("/")
            self._send_json(get_task_summary(task_id))
            return

        self._send_404()

    def do_POST(self) -> None:
        url = urlparse(self.path)
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        try:
            body = json.loads(raw.decode("utf-8") or "{}")
        except json.JSONDecodeError:
            self._send(
                400,
                b'{"error":"invalid json"}',
                "application/json; charset=utf-8",
            )
            return

        if url.path == "/api/autonomy/start":
            with _AUTONOMY_LOCK:
                if _AUTONOMY_STATE["running"]:
                    self._send_json({
                        "ok": False,
                        "error": "autonomy loop already running",
                    })
                    return
            project_dir = (body.get("project_dir") or "").strip()
            if not project_dir:
                self._send_json({
                    "ok": False,
                    "error": "project_dir required for autonomy",
                })
                return
            resolved_project_dir = Path(project_dir).expanduser().resolve()
            if not resolved_project_dir.is_dir():
                self._send_json({
                    "ok": False,
                    "error": f"project_dir does not exist: {project_dir}",
                })
                return
            safety = git_safety_check(resolved_project_dir)
            if not safety["safe"]:
                detail = safety["detail"]
                if safety.get("kind") == "dirty":
                    detail = (
                        detail.replace(", or override", "")
                        + " before starting autonomy"
                    )
                self._send_json({
                    "ok": False,
                    "error": detail,
                    "kind": safety["kind"],
                    "blocking": True,
                })
                return
            try:
                max_iter = max(1, min(50, int(body.get("max_iterations", 5))))
                interval_sec = max(
                    10,
                    min(600, int(body.get("interval_seconds", 30))),
                )
            except (TypeError, ValueError):
                self._send_json({
                    "ok": False,
                    "error": "max_iterations and interval_seconds must be integers",
                })
                return
            auto_commit = bool(body.get("auto_commit", False))
            engine = (body.get("engine") or "").strip()
            t = threading.Thread(
                target=_autonomy_loop,
                args=(str(resolved_project_dir), max_iter, interval_sec,
                      auto_commit, engine),
                daemon=True,
                name="autonomy-loop",
            )
            t.start()
            self._send_json({
                "ok": True,
                "max_iterations": max_iter,
                "interval_seconds": interval_sec,
                "auto_commit": auto_commit,
                "engine": engine or "(per-role default)",
            })
            return

        if url.path == "/api/autonomy/stop":
            _AUTONOMY_STOP.set()
            self._send_json({"ok": True})
            return

        if url.path == "/api/ideas/generate":
            project_dir = (body.get("project_dir") or "").strip()
            if not project_dir:
                project_dir = str(Path(__file__).resolve().parent.parent)
            engine = (body.get("engine") or "codex").strip() or "codex"
            self._send_json(launch_run(
                SCOUT_PROMPT,
                project_dir=project_dir,
                force=False,
                auto_commit=False,
                engine=engine,
            ))
            return

        if url.path != "/api/run":
            self._send_404()
            return

        description = (body.get("description") or "").strip()
        if not description:
            self._send(
                400,
                b'{"error":"description required"}',
                "application/json; charset=utf-8",
            )
            return

        project_dir = (body.get("project_dir") or "").strip()
        force = bool(body.get("force"))
        auto_commit = bool(body.get("auto_commit"))
        engine = (body.get("engine") or "").strip()
        self._send_json(launch_run(
            description,
            project_dir=project_dir,
            force=force,
            auto_commit=auto_commit,
            engine=engine,
        ))


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8765)
    args = p.parse_args()

    if not DB_PATH.exists():
        print(f"note: {DB_PATH} does not exist yet - run a task first via run.py")

    httpd = ThreadingHTTPServer((args.host, args.port), Handler)
    url = f"http://{args.host}:{args.port}/"
    print(f"orchestrator viewer -> {url}")
    print("ctrl-c to stop")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped")
    finally:
        httpd.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
