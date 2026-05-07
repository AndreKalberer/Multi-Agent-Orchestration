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
  --tools                restrict which built-in tools the agent can see
                         (use "" to disable all). NOTE: not --allowedTools;
                         that flag controls permission auto-approval, not
                         tool visibility.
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


SPAWN_RE = re.compile(r"SPAWN_REQUEST:\s*(\{.*\})")
SPAWN_BATCH_RE = re.compile(r"SPAWN_BATCH:\s*(\[.*\])")
COMPLETE_RE = re.compile(r"TASK_COMPLETE:\s*(.*)", re.DOTALL)
COMPLEXITY_RE = re.compile(r"COMPLEXITY_UPDATE:\s*(\{.*\})")
ESCALATE_RE = re.compile(r"ESCALATE:\s*(\{.*\})")
# Dispatcher protocols
FAST_PATH_RE = re.compile(r"FAST_PATH:\s*(.*)", re.DOTALL)
SOLO_DECISION_RE = re.compile(r"SOLO:\s*(\{.*\})", re.DOTALL)
TEAM_DECISION_RE = re.compile(r"TEAM:\s*(\{.*\})", re.DOTALL)
# Monitor protocols
MONITOR_HEALTHY_RE = re.compile(r"HEALTHY:\s*(.*)", re.DOTALL)
MONITOR_ADVISORY_RE = re.compile(r"ADVISORY:\s*(\{.*\})", re.DOTALL)
MONITOR_HARD_STOP_RE = re.compile(r"HARD_STOP:\s*(\{.*\})", re.DOTALL)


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

    _proc: Optional[asyncio.subprocess.Process] = None
    _tokens_used: int = 0
    _output_buffer: list[str] = field(default_factory=list)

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
        tools = cfg.get("allowed_tools", [])
        if tools:
            cmd += ["--tools", ",".join(tools)]
        else:
            # No tools — pure reasoning agent. --tools "" is the documented
            # mechanism to disable all built-in tools.
            cmd += ["--tools", ""]
        return cmd

    async def start(self) -> None:
        self.workdir.mkdir(parents=True, exist_ok=True)
        cmd = self._build_command()
        log_event("agent_started", task_id=self.task_id, agent_id=self.agent_id,
                  payload={"role": self.role, "depth": self.depth,
                           "workdir": str(self.workdir),
                           "cmd_preview": cmd[:4]})  # don't log full prompt
        self._proc = await asyncio.create_subprocess_exec(
            *cmd,
            cwd=self.workdir,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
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
        if rc != 0:
            stderr = (await self._proc.stderr.read()).decode("utf-8", errors="replace")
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
            # Assistant text output — what the agent is "saying"
            content = evt.get("message", {}).get("content", [])
            for block in content:
                if block.get("type") == "text":
                    text = block.get("text", "")
                    self._output_buffer.append(text)
                    log_event("agent_output", task_id=self.task_id,
                              agent_id=self.agent_id,
                              payload={"text": text[:1000]})

                    # Check for protocol messages. Order matters:
                    # more-specific patterns (BATCH, dispatcher, monitor)
                    # come before generic SPAWN_REQUEST / TASK_COMPLETE.
                    if m := SPAWN_BATCH_RE.search(text):
                        try:
                            data = json.loads(m.group(1))
                            if not isinstance(data, list):
                                raise ValueError("SPAWN_BATCH must be a JSON array")
                            yield AgentMessage("spawn_batch", text,
                                               {"requests": data})
                        except (json.JSONDecodeError, ValueError) as e:
                            yield AgentMessage("error",
                                f"malformed SPAWN_BATCH: {e}")
                    elif m := SPAWN_RE.search(text):
                        try:
                            data = json.loads(m.group(1))
                            yield AgentMessage("spawn_request", text, data)
                        except json.JSONDecodeError:
                            yield AgentMessage("error",
                                f"malformed SPAWN_REQUEST: {m.group(1)[:200]}")
                    elif m := ESCALATE_RE.search(text):
                        try:
                            data = json.loads(m.group(1))
                            yield AgentMessage("escalate", text, data)
                        except json.JSONDecodeError:
                            yield AgentMessage("error",
                                f"malformed ESCALATE: {m.group(1)[:200]}")
                    # Dispatcher decisions
                    elif m := SOLO_DECISION_RE.search(text):
                        try:
                            data = json.loads(m.group(1))
                            yield AgentMessage("dispatch_solo", text, data)
                        except json.JSONDecodeError:
                            yield AgentMessage("error",
                                f"malformed SOLO decision: {m.group(1)[:200]}")
                    elif m := TEAM_DECISION_RE.search(text):
                        try:
                            data = json.loads(m.group(1))
                            yield AgentMessage("dispatch_team", text, data)
                        except json.JSONDecodeError:
                            yield AgentMessage("error",
                                f"malformed TEAM decision: {m.group(1)[:200]}")
                    elif m := FAST_PATH_RE.search(text):
                        yield AgentMessage("dispatch_fast_path",
                                           m.group(1).strip())
                    # Monitor decisions
                    elif m := MONITOR_HARD_STOP_RE.search(text):
                        try:
                            data = json.loads(m.group(1))
                            yield AgentMessage("monitor_hard_stop", text, data)
                        except json.JSONDecodeError:
                            pass
                    elif m := MONITOR_ADVISORY_RE.search(text):
                        try:
                            data = json.loads(m.group(1))
                            yield AgentMessage("monitor_advisory", text, data)
                        except json.JSONDecodeError:
                            pass
                    elif m := MONITOR_HEALTHY_RE.search(text):
                        yield AgentMessage("monitor_healthy",
                                           m.group(1).strip())
                    elif m := COMPLEXITY_RE.search(text):
                        try:
                            data = json.loads(m.group(1))
                            yield AgentMessage("complexity", text, data)
                        except json.JSONDecodeError:
                            pass
                    elif m := COMPLETE_RE.search(text):
                        yield AgentMessage("complete", m.group(1).strip())
                    else:
                        yield AgentMessage("text", text)

        elif et == "result":
            # Final summary event from claude code
            yield AgentMessage("text", f"[agent finished, "
                                       f"tokens={self._tokens_used}]")

        elif et == "system":
            # init/config events — ignore
            pass

    async def kill(self) -> None:
        if self._proc and self._proc.returncode is None:
            try:
                self._proc.terminate()
                await asyncio.wait_for(self._proc.wait(), timeout=5)
            except asyncio.TimeoutError:
                self._proc.kill()
        update_agent(self.agent_id, status="killed", finished_at=time.time())

    @property
    def tokens_used(self) -> int:
        return self._tokens_used

    @property
    def full_output(self) -> str:
        return "\n".join(self._output_buffer)
