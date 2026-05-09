"""
Agent: one Claude Code subprocess wrapped with role + lifecycle.

This module is deliberately thin. The real intelligence is in the role's
system prompt. Our job here is:
  - Launch the subprocess with the right config
  - Stream its stdout line-by-line
  - Detect protocol messages (SPAWN_REQUEST, TASK_COMPLETE, etc.)
  - Maintain a heartbeat so stuck agents get killed
  - Accumulate output for the parent/coordinator to consume

We use Claude Code's `-p` (print/non-interactive) mode with stream-json
output. That gives us structured events instead of raw text we'd have to
regex-parse.

Reference: claude code CLI flags
  --print / -p           non-interactive mode
  --output-format        text | json | stream-json
  --append-system-prompt append to the system prompt
  --tools                restrict which built-in tools the agent CAN SEE
                         (use "" to disable all)
  --allowedTools         which tool invocations skip the permission prompt
                         (in -p mode there's no human to approve, so tools
                         the agent should be able to actually USE must be
                         listed here, not just in --tools)
  --model                sonnet | opus | haiku
"""
import asyncio
import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional, Callable, AsyncIterator

from store import update_agent, log_event, get_agent
from roles import get_role


# Text-only protocol markers (no JSON) — keep regex.
COMPLETE_RE = re.compile(r"TASK_COMPLETE:\s*(.*)", re.DOTALL)
FAST_PATH_RE = re.compile(r"FAST_PATH:\s*(.*)", re.DOTALL)
MONITOR_HEALTHY_RE = re.compile(r"HEALTHY:\s*(.*)", re.DOTALL)


# tested by test_extract_json_after.py
def _extract_json_after(text: str, marker: str, opener: str):
    """Find `marker` in text, then return the first parseable JSON value
    starting after it. Skips whitespace and ```json``` code fences. Returns
    the parsed value or None if not present / unparseable.

    More forgiving than a single regex: handles code fences, preambles,
    and trailing text after the JSON."""
    idx = text.find(marker)
    if idx < 0:
        return None
    rest = text[idx + len(marker):]
    j = 0
    n = len(rest)
    # Walk forward to the opener, skipping whitespace and code fences.
    while j < n:
        ch = rest[j]
        if ch.isspace():
            j += 1
            continue
        if rest[j:j+3] == "```":
            j += 3
            # Skip the optional language tag (json, javascript, etc.)
            while j < n and rest[j].isalpha():
                j += 1
            continue
        break
    if j >= n or rest[j] != opener:
        return None
    try:
        value, _consumed = json.JSONDecoder().raw_decode(rest[j:])
        return value
    except json.JSONDecodeError:
        return None


@dataclass
class AgentMessage:
    """A parsed message coming out of an agent's stream."""
    kind: str           # "text" | "spawn_request" | "complete" | "complexity" | "error"
    content: str
    data: dict = field(default_factory=dict)


@dataclass
class Agent:
    agent_id: str
    task_id: str
    role: str
    depth: int
    prompt: str
    workdir: Path
    parent_agent_id: Optional[str] = None
    heartbeat_timeout: float = 300.0   # 5 minutes
    dynamic_roles: Optional[dict] = None   # per-task lead/solo configs
    # If set, the subprocess is launched with `claude --resume <id>` so
    # this agent inherits the conversation history of the named session.
    # Used for the lead synthesis pass and any other "continue this
    # agent's thread" workflow. Without this each -p run is amnesiac.
    resume_session_id: Optional[str] = None

    _proc: Optional[asyncio.subprocess.Process] = None
    _tokens_used: int = 0
    _output_buffer: list[str] = field(default_factory=list)
    # Session id observed from claude code's system.init event. Captured
    # so a follow-up run can `--resume` this conversation.
    session_id: Optional[str] = None

    @property
    def role_config(self) -> dict:
        return get_role(self.role, self.dynamic_roles)

    def _build_command(self) -> list[str]:
        cfg = self.role_config
        cmd = [
            "claude",
            "-p", self.prompt,
            "--output-format", "stream-json",
            "--verbose",  # required when using stream-json with -p
            "--append-system-prompt", cfg["system_prompt"],
            "--model", cfg.get("model", "sonnet"),
        ]
        if self.resume_session_id:
            # Continue an existing claude code session — gives this turn
            # full memory of the prior conversation.
            cmd += ["--resume", self.resume_session_id]
        # Disable user-level MCP servers entirely. --tools controls only
        # the built-in tool set; without --strict-mcp-config the user's
        # configured MCP servers (e.g. Google Drive) leak through and
        # the agent may try to authenticate / use them. Combined with no
        # --mcp-config flag, this means zero MCP tools.
        cmd += ["--strict-mcp-config"]
        tools = cfg.get("allowed_tools", [])
        if tools:
            # --tools controls visibility; --allowedTools controls
            # auto-approval. In -p mode there's no human to approve a
            # prompt, so without --allowedTools the agent would see the
            # tool but stall when trying to invoke it.
            joined = ",".join(tools)
            cmd += ["--tools", joined, "--allowedTools", joined]
        else:
            # No tools — pure reasoning agent. Nothing to auto-approve.
            cmd += ["--tools", ""]
        return cmd

    async def start(self) -> None:
        """Launch the Claude Code subprocess for this agent and update the agent record to status running."""
        self.workdir.mkdir(parents=True, exist_ok=True)
        cmd = self._build_command()
        log_event("agent_started", task_id=self.task_id, agent_id=self.agent_id,
                  payload={"role": self.role, "depth": self.depth,
                           "workdir": str(self.workdir),
                           "cmd_preview": cmd[:4]})  # don't log full prompt
        # Bump the StreamReader buffer limit. Default is 64 KB per line.
        # claude code can emit a single stream-json line >64 KB when a
        # tool_result embeds large file contents; the default raises
        # ValueError("Separator is found, but chunk is longer than limit")
        # which kills the stream loop and orphans the parent task. 10 MB
        # is comfortably above any realistic single-line payload.
        self._proc = await asyncio.create_subprocess_exec(
            *cmd,
            cwd=self.workdir,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            limit=10 * 1024 * 1024,
        )
        update_agent(self.agent_id, status="running",
                     pid=self._proc.pid, last_heartbeat=time.time())

    async def stream(self) -> AsyncIterator[AgentMessage]:
        """Yield parsed messages from the agent's stdout."""
        if not self._proc or not self._proc.stdout:
            raise RuntimeError("agent not started")

        while True:
            try:
                line = await asyncio.wait_for(
                    self._proc.stdout.readline(),
                    timeout=self.heartbeat_timeout,
                )
            except asyncio.TimeoutError:
                yield AgentMessage("error", "heartbeat timeout — killing agent")
                await self.kill()
                return
            except ValueError as e:
                # Most often: "Separator is found, but chunk is longer
                # than limit" when the StreamReader buffer overflows.
                # We bumped the limit on subprocess creation, but if it
                # ever re-trips, surface it loudly instead of silently
                # crashing the whole task.
                yield AgentMessage("error",
                    f"stream readline crashed: {e!r} — killing agent")
                await self.kill()
                return

            if not line:
                # EOF — process exited
                break

            text = line.decode("utf-8", errors="replace").rstrip()
            update_agent(self.agent_id, last_heartbeat=time.time())

            # claude code stream-json emits one JSON object per line
            try:
                evt = json.loads(text)
            except json.JSONDecodeError:
                # not JSON — treat as raw text (shouldn't happen in stream-json
                # mode, but be defensive)
                yield AgentMessage("text", text)
                continue

            async for msg in self._handle_event(evt):
                yield msg

        # Process done — collect exit info
        rc = await self._proc.wait()
        # Always drain stderr regardless of exit code. On success the pipe
        # was never read, so without this the Windows ProactorEventLoop emits
        # ResourceWarning ("I/O operation on closed pipe") when the transport
        # is GC'd with data still buffered.
        stderr_bytes = b""
        if self._proc.stderr:
            try:
                stderr_bytes = await self._proc.stderr.read()
            except Exception:
                pass
        if rc != 0:
            stderr = stderr_bytes.decode("utf-8", errors="replace")
            yield AgentMessage("error", f"exit {rc}: {stderr[:500]}")
            update_agent(self.agent_id, status="failed",
                         finished_at=time.time())
        else:
            update_agent(self.agent_id, status="done",
                         finished_at=time.time(),
                         tokens_used=self._tokens_used)

    async def _handle_event(self, evt: dict) -> AsyncIterator[AgentMessage]:
        """Parse one stream-json event into AgentMessages."""
        et = evt.get("type")

        # Token accounting — claude code reports usage in result events
        usage = evt.get("usage") or evt.get("message", {}).get("usage")
        if usage:
            self._tokens_used += (usage.get("input_tokens", 0)
                                  + usage.get("output_tokens", 0))

        if et == "assistant":
            # Assistant output — what the agent is "saying" or doing.
            content = evt.get("message", {}).get("content", [])
            for block in content:
                bt = block.get("type")
                if bt == "tool_use":
                    yield AgentMessage(
                        "tool_use", "",
                        {"name": block.get("name", "?"),
                         "input": block.get("input", {}),
                         "tool_use_id": block.get("id", "")},
                    )
                    continue
                if bt != "text":
                    continue
                if True:  # original "text" handler below
                    text = block.get("text", "")
                    self._output_buffer.append(text)
                    log_event("agent_output", task_id=self.task_id,
                              agent_id=self.agent_id,
                              payload={"text": text[:1000]})

                    # Check for protocol messages. Order matters:
                    # SPAWN_BATCH (array) before SPAWN_REQUEST (object);
                    # more-specific markers before generic ones.
                    if (data := _extract_json_after(text, "SPAWN_BATCH:", "[")) is not None:
                        if isinstance(data, list):
                            yield AgentMessage("spawn_batch", text,
                                               {"requests": data})
                        else:
                            yield AgentMessage("error",
                                "malformed SPAWN_BATCH: not a JSON array")
                    elif (data := _extract_json_after(text, "SPAWN_REQUEST:", "{")) is not None:
                        yield AgentMessage("spawn_request", text, data)
                    elif (data := _extract_json_after(text, "ESCALATE:", "{")) is not None:
                        yield AgentMessage("escalate", text, data)
                    # Dispatcher decisions
                    elif (data := _extract_json_after(text, "SOLO:", "{")) is not None:
                        yield AgentMessage("dispatch_solo", text, data)
                    elif (data := _extract_json_after(text, "TEAM:", "{")) is not None:
                        yield AgentMessage("dispatch_team", text, data)
                    elif m := FAST_PATH_RE.search(text):
                        yield AgentMessage("dispatch_fast_path",
                                           m.group(1).strip())
                    # Monitor decisions
                    elif (data := _extract_json_after(text, "HARD_STOP:", "{")) is not None:
                        yield AgentMessage("monitor_hard_stop", text, data)
                    elif (data := _extract_json_after(text, "ADVISORY:", "{")) is not None:
                        yield AgentMessage("monitor_advisory", text, data)
                    elif m := MONITOR_HEALTHY_RE.search(text):
                        yield AgentMessage("monitor_healthy",
                                           m.group(1).strip())
                    elif (data := _extract_json_after(text, "COMPLEXITY_UPDATE:", "{")) is not None:
                        yield AgentMessage("complexity", text, data)
                    # Verifier decisions
                    elif (data := _extract_json_after(text, "VERIFY_PASS:", "{")) is not None:
                        yield AgentMessage("verify_pass", text, data)
                    elif (data := _extract_json_after(text, "VERIFY_FAIL:", "{")) is not None:
                        yield AgentMessage("verify_fail", text, data)
                    elif m := COMPLETE_RE.search(text):
                        yield AgentMessage("complete", m.group(1).strip())
                    else:
                        yield AgentMessage("text", text)

        elif et == "result":
            # Final summary event from claude code
            yield AgentMessage("text", f"[agent finished, "
                                       f"tokens={self._tokens_used}]")

        elif et == "system":
            # Capture the session_id so a follow-up turn can --resume it.
            if evt.get("subtype") == "init":
                sid = evt.get("session_id")
                if sid:
                    self.session_id = sid

    async def kill(self) -> None:
        """Terminate the agent subprocess gracefully (SIGTERM with a 5s wait, then force kill on timeout) and update the agent record to status killed."""
        if self._proc and self._proc.returncode is None:
            try:
                self._proc.terminate()
                await asyncio.wait_for(self._proc.wait(), timeout=5)
            except asyncio.TimeoutError:
                self._proc.kill()
                await self._proc.wait()
        # Drain stderr to prevent ResourceWarning on Windows ProactorEventLoop.
        # We intentionally skip stdout: the stream() loop may still hold a
        # pending readline() on it and concurrent reads cause RuntimeError.
        if self._proc and self._proc.stderr:
            try:
                await self._proc.stderr.read()
            except Exception:
                pass
        update_agent(self.agent_id, status="killed", finished_at=time.time())

    @property
    def tokens_used(self) -> int:
        return self._tokens_used

    @property
    def full_output(self) -> str:
        return "\n".join(self._output_buffer)
