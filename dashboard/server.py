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
import hmac
import json
import secrets
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Optional
from urllib.parse import parse_qs, urlparse

from dashboard.frontend import INDEX_HTML, STATIC_DIR
from dashboard.runtime import (
    SCOUT_PROMPT,
    _AUTONOMY_LOCK,
    _AUTONOMY_STATE,
    _AUTONOMY_STOP,
    _autonomy_loop,
    launch_run,
    start_scheduler,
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


# Module-level auth state. Set by main() when --token is passed (or by
# tests via _set_required_token). When None, no auth check is performed —
# preserves the historic localhost-only no-auth UX.
_REQUIRED_TOKEN: Optional[str] = None


def _set_required_token(token: Optional[str]) -> None:
    """Test/CLI helper to configure the per-process required token."""
    global _REQUIRED_TOKEN
    _REQUIRED_TOKEN = token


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

    def _send_401(self) -> None:
        body = b'{"error":"unauthorized"}'
        self.send_response(401)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header(
            "WWW-Authenticate",
            'Bearer realm="orchestrator-dashboard"')
        self.end_headers()
        self.wfile.write(body)

    def _check_auth(self) -> bool:
        """Phase 4e: when --token is configured, every request must
        present a matching `Authorization: Bearer <token>` header or a
        `?token=<value>` query parameter. Constant-time comparison
        prevents timing leaks. When no token is configured (default),
        every request is allowed — preserves the localhost-only,
        no-auth UX."""
        required = _REQUIRED_TOKEN
        if required is None:
            return True
        # Header form (preferred).
        auth = self.headers.get("Authorization", "")
        if auth.startswith("Bearer "):
            presented = auth[len("Bearer "):].strip()
            if hmac.compare_digest(presented, required):
                return True
        # Query-param form (handy for `<img src>`-style use cases and
        # for users sharing a one-off link). Less secure because it
        # leaks into server logs and browser history.
        try:
            qs = parse_qs(urlparse(self.path).query)
            presented = (qs.get("token", [""])[0] or "").strip()
            if presented and hmac.compare_digest(presented, required):
                return True
        except Exception:
            pass
        return False

    def do_GET(self) -> None:
        if not self._check_auth():
            self._send_401()
            return
        url = urlparse(self.path)
        path = url.path
        qs = parse_qs(url.query)

        if path in ("/", "/index.html"):
            self._send_html(INDEX_HTML)
            return

        if path.startswith("/static/"):
            # Serve files from dashboard/static/, sandboxed. Path
            # traversal (../) attempts get caught by the resolve() +
            # is_relative_to check.
            rel = path[len("/static/"):]
            target = (STATIC_DIR / rel).resolve()
            try:
                target.relative_to(STATIC_DIR.resolve())
            except ValueError:
                self._send_404()
                return
            if not target.is_file():
                self._send_404()
                return
            ctype = "text/plain; charset=utf-8"
            if target.suffix == ".css":
                ctype = "text/css; charset=utf-8"
            elif target.suffix == ".js":
                ctype = "application/javascript; charset=utf-8"
            elif target.suffix == ".html":
                ctype = "text/html; charset=utf-8"
            self._send(200, target.read_bytes(), ctype)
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

        if path == "/api/projects":
            import store
            self._send_json({"projects": store.list_projects()})
            return

        if path == "/api/schedules":
            import store
            self._send_json({"schedules": store.list_schedules()})
            return

        if path.startswith("/api/projects/"):
            import store
            pid = path[len("/api/projects/"):].rstrip("/")
            project = store.get_project(pid)
            if project is None:
                self._send_404()
                return
            self._send_json(project)
            return

        self._send_404()

    def do_DELETE(self) -> None:
        if not self._check_auth():
            self._send_401()
            return
        url = urlparse(self.path)
        if url.path.startswith("/api/projects/"):
            import store
            pid = url.path[len("/api/projects/"):].rstrip("/")
            if store.get_project(pid) is None:
                self._send_404()
                return
            store.delete_project(pid)
            self._send_json({"ok": True, "deleted_project_id": pid})
            return
        if url.path.startswith("/api/schedules/"):
            import store
            sid = url.path[len("/api/schedules/"):].rstrip("/")
            if store.get_schedule(sid) is None:
                self._send_404()
                return
            store.delete_schedule(sid)
            self._send_json({"ok": True, "deleted_schedule_id": sid})
            return
        self._send_404()

    def do_POST(self) -> None:
        if not self._check_auth():
            self._send_401()
            return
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
            # Validate first (outside the lock). The lock only needs to
            # cover the running-check + flag-flip + thread-start, which
            # together make the "is a loop running" decision atomic.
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
            # Atomic: check-and-flip-and-start. Previously the lock was
            # released between the running-check and the Thread.start(),
            # so two near-simultaneous POSTs could both pass the check
            # and spawn duplicate loops. The flag is flipped to True
            # under the lock so a racing second POST sees a running loop
            # immediately, even before the worker thread has executed.
            with _AUTONOMY_LOCK:
                if _AUTONOMY_STATE["running"]:
                    self._send_json({
                        "ok": False,
                        "error": "autonomy loop already running",
                    })
                    return
                _AUTONOMY_STATE["running"] = True
                try:
                    t.start()
                except BaseException:
                    # Roll the flag back so the next POST can retry.
                    _AUTONOMY_STATE["running"] = False
                    raise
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

        if url.path == "/api/schedules":
            # Create a schedule from {description, project_id?, engine?,
            # auto_commit?, interval_seconds, next_fire_at, enabled?}.
            import store
            description = (body.get("description") or "").strip()
            if not description:
                self._send_json({"ok": False,
                                 "error": "description required"})
                return
            try:
                interval_seconds = int(body.get("interval_seconds", 0))
                next_fire_at = float(
                    body.get("next_fire_at") or 0.0)
            except (TypeError, ValueError):
                self._send_json({"ok": False,
                                 "error": "interval_seconds and "
                                 "next_fire_at must be numbers"})
                return
            if next_fire_at <= 0:
                # If no explicit datetime given, fire the first one one
                # interval from now (or immediately for one-shot).
                next_fire_at = (
                    __import__("time").time()
                    + (interval_seconds or 0))
            sid = store.create_schedule(
                description=description,
                project_id=body.get("project_id") or None,
                engine=(body.get("engine") or "").strip() or None,
                auto_commit=bool(body.get("auto_commit", False)),
                interval_seconds=interval_seconds,
                next_fire_at=next_fire_at,
                enabled=bool(body.get("enabled", True)),
            )
            self._send_json({"ok": True, "schedule_id": sid,
                             "schedule": store.get_schedule(sid)})
            return

        if url.path.startswith("/api/schedules/"):
            # PUT-like update via POST (stdlib http.server doesn't make
            # PUT particularly convenient; POST to /api/schedules/<id>
            # patches fields).
            import store
            sid = url.path[len("/api/schedules/"):].rstrip("/")
            if store.get_schedule(sid) is None:
                self._send_404()
                return
            allowed = {"description", "engine", "auto_commit",
                       "interval_seconds", "next_fire_at", "enabled",
                       "project_id"}
            patch = {k: v for k, v in body.items() if k in allowed}
            store.update_schedule(sid, **patch)
            self._send_json({"ok": True, "schedule": store.get_schedule(sid)})
            return

        if url.path == "/api/projects":
            # Create a project from {path, label, default_engine?,
            # default_token_budget?, default_auto_commit?}.
            import store
            project_path = (body.get("path") or "").strip()
            label = (body.get("label") or "").strip()
            if not project_path or not label:
                self._send_json({"ok": False,
                                 "error": "path and label required"})
                return
            resolved = str(Path(project_path).expanduser().resolve())
            if store.find_project_by_path(resolved):
                self._send_json({"ok": False,
                                 "error": "project already registered at "
                                          f"this path: {resolved}"})
                return
            pid = store.create_project(
                path=resolved,
                label=label,
                default_engine=(body.get("default_engine") or "").strip() or None,
                default_token_budget=body.get("default_token_budget"),
                default_auto_commit=bool(body.get("default_auto_commit", False)),
            )
            self._send_json({"ok": True, "project_id": pid,
                             "project": store.get_project(pid)})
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

        # Phase 3e — run-comparison endpoint. Same route to keep the
        # POST surface compact; presence of `engines` (a list) triggers
        # two parallel launches against the same description.
        engines = body.get("engines")
        if isinstance(engines, list) and engines:
            results = []
            for eng in engines:
                eng_s = (eng or "").strip()
                results.append({
                    "engine": eng_s or "(default)",
                    **launch_run(
                        description,
                        project_dir=project_dir,
                        force=force,
                        auto_commit=auto_commit,
                        engine=eng_s,
                    ),
                })
            self._send_json({"ok": all(r.get("ok") for r in results),
                             "runs": results})
            return

        engine = (body.get("engine") or "").strip()
        self._send_json(launch_run(
            description,
            project_dir=project_dir,
            force=force,
            auto_commit=auto_commit,
            engine=engine,
        ))


_LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8765)
    p.add_argument(
        "--token",
        default=None,
        help=("Require this bearer token on every request. Use "
              "`Authorization: Bearer <token>` or `?token=<token>`. "
              "Pass `--token auto` to generate a random one-time "
              "token and print it at startup. Required whenever "
              "--host is not 127.0.0.1/localhost."),
    )
    args = p.parse_args()

    # Phase 4e: refuse to start unauthenticated on a non-local bind.
    bind = (args.host or "").strip()
    bind_is_local = bind in _LOCAL_HOSTS
    token = args.token
    if token == "auto":
        token = secrets.token_urlsafe(24)
    if not bind_is_local and not token:
        print(f"error: refusing to bind to {bind!r} without --token. "
              f"Anyone on the network can reach the dashboard.")
        print("  Pass --token <secret> or --token auto to generate one.")
        return 2
    if token:
        _set_required_token(token)
        if args.token == "auto":
            print(f"auth: --token auto generated this token "
                  f"(paste into the Authorization header or ?token=…):")
            print(f"  {token}")
        else:
            print("auth: bearer token required for every request.")

    if not DB_PATH.exists():
        print(f"note: {DB_PATH} does not exist yet - run a task first via run.py")

    httpd = ThreadingHTTPServer((args.host, args.port), Handler)
    url = f"http://{args.host}:{args.port}/"
    print(f"orchestrator viewer -> {url}")
    print("ctrl-c to stop")
    # Phase 3f: start the schedule worker. Background daemon thread —
    # it dies with the process. Idempotent.
    start_scheduler()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped")
    finally:
        httpd.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
