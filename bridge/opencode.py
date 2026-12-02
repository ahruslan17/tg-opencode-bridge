from __future__ import annotations

import asyncio
import logging
import os
import re
import signal
from collections import deque
from typing import Any, AsyncIterator

import aiohttp

from .sse import SSEEvent, SSEDecoder

log = logging.getLogger(__name__)

PASSWORD_RE = re.compile(r"server password\s+(\S+)")


class OpenCodeError(RuntimeError):
    pass


class OpenCodeClient:
    def __init__(self, base_url: str, password: str = "", timeout: float = 30.0) -> None:
        self.base_url = base_url.rstrip("/")
        self.password = password
        self.timeout = aiohttp.ClientTimeout(total=timeout)
        self._http: aiohttp.ClientSession | None = None

    async def start(self) -> None:
        if self._http is None or self._http.closed:
            self._http = aiohttp.ClientSession(timeout=self.timeout)

    async def close(self) -> None:
        if self._http is not None and not self._http.closed:
            await self._http.close()

    def _auth(self) -> aiohttp.BasicAuth | None:
        if not self.password:
            return None
        return aiohttp.BasicAuth("opencode", self.password)

    async def _request(self, method: str, path: str, payload: dict | None = None) -> Any:
        assert self._http is not None, "client is not started"
        async with self._http.request(
            method,
            f"{self.base_url}{path}",
            json=payload,
            auth=self._auth(),
        ) as response:
            text = await response.text()
            if response.status >= 400:
                raise OpenCodeError(f"{method} {path} -> {response.status}: {text[:500]}")
            if not text:
                return None
            try:
                return await response.json()
            except aiohttp.ContentTypeError:
                return text

    async def create_session(
        self,
        title: str,
        directory: str,
        model: dict | None = None,
        agent: str | None = None,
    ) -> dict:
        payload: dict = {"title": title, "location": {"directory": directory}}
        if model:
            payload["model"] = model
        if agent:
            payload["agent"] = agent
        data = await self._request("POST", "/api/session", payload)
        if not isinstance(data, dict) or "data" not in data:
            raise OpenCodeError(f"unexpected session response: {data!r}")
        return data["data"]

    async def set_session_agent(self, session_id: str, agent: str) -> None:
        await self._request(
            "POST", f"/api/session/{session_id}/agent", {"agent": agent}
        )

    async def set_session_model(self, session_id: str, model: dict) -> None:
        await self._request(
            "POST", f"/api/session/{session_id}/model", {"model": model}
        )

    async def set_instruction(self, session_id: str, key: str, value: object) -> None:
        await self._request(
            "PUT",
            f"/api/experimental/session/{session_id}/instructions/entries/{key}",
            {"value": value},
        )

    async def list_instructions(self, session_id: str) -> list[dict]:
        data = await self._request(
            "GET",
            f"/api/experimental/session/{session_id}/instructions/entries",
        )
        return data.get("data", []) if isinstance(data, dict) else []

    async def export_session(self, session_id: str, sanitize: bool = False) -> dict:
        query = "true" if sanitize else "false"
        data = await self._request(
            "GET",
            f"/api/experimental/session/{session_id}/export?sanitize={query}",
        )
        return data.get("data", data) if isinstance(data, dict) else data

    async def session_info(self, session_id: str) -> dict:
        data = await self._request("GET", f"/api/session/{session_id}")
        return data["data"] if isinstance(data, dict) and "data" in data else data

    async def prompt(
        self, session_id: str, text: str, files: list[dict] | None = None
    ) -> dict:
        payload: dict = {"text": text}
        if files:
            payload["files"] = files
        data = await self._request(
            "POST",
            f"/api/session/{session_id}/prompt",
            payload,
        )
        return data["data"] if isinstance(data, dict) and "data" in data else data

    async def interrupt(self, session_id: str, resume: bool = False) -> dict:
        suffix = "?resume=true" if resume else ""
        return await self._request("POST", f"/api/session/{session_id}/interrupt{suffix}")

    async def messages(self, session_id: str, limit: int = 50) -> list[dict]:
        data = await self._request(
            "GET", f"/api/session/{session_id}/message?limit={limit}"
        )
        return data.get("data", []) if isinstance(data, dict) else []

    async def reply_permission(
        self, session_id: str, request_id: str, decision: str, message: str | None = None
    ) -> None:
        await self._request(
            "POST",
            f"/api/session/{session_id}/permission/{request_id}/reply",
            {"decision": decision, "message": message},
        )

    async def events(self) -> AsyncIterator[SSEEvent]:
        assert self._http is not None, "client is not started"
        timeout = aiohttp.ClientTimeout(total=None, sock_connect=10, sock_read=None)
        async with self._http.get(
            f"{self.base_url}/api/event",
            auth=self._auth(),
            timeout=timeout,
        ) as response:
            if response.status >= 400:
                text = await response.text()
                raise OpenCodeError(f"event stream -> {response.status}: {text[:300]}")
            decoder = SSEDecoder()
            async for raw in response.content:
                line = raw.decode("utf-8", errors="replace")
                for part in line.splitlines() or [""]:
                    event = decoder.feed_line(part)
                    if event is not None:
                        yield event


class ManagedOpenCodeServer:
    """Starts `opencode serve` and parses the generated password from stdout."""

    def __init__(self, command: str, port: int, cwd: str) -> None:
        self.command = command
        self.port = port
        self.cwd = cwd
        self._process: asyncio.subprocess.Process | None = None
        self._drain: asyncio.Task | None = None
        self._tail: deque[str] = deque(maxlen=40)
        self.url = f"http://127.0.0.1:{port}"
        self.password = ""

    async def start(self) -> tuple[str, str]:
        self._process = await asyncio.create_subprocess_exec(
            self.command,
            "serve",
            "--hostname",
            "127.0.0.1",
            "--port",
            str(self.port),
            cwd=self.cwd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            start_new_session=True,
        )
        assert self._process.stdout is not None
        loop = asyncio.get_running_loop()
        deadline = loop.time() + 30
        while loop.time() < deadline:
            try:
                raw = await asyncio.wait_for(self._process.stdout.readline(), timeout=1)
            except asyncio.TimeoutError:
                if self._process.returncode is not None:
                    break
                continue
            if not raw:
                break
            line = raw.decode("utf-8", errors="replace").strip()
            self._tail.append(line)
            log.debug("opencode: %s", line)
            match = PASSWORD_RE.search(line)
            if match:
                self.password = match.group(1)
                self._drain = asyncio.create_task(self._drain_output())
                return self.url, self.password
        await self.stop()
        raise OpenCodeError(
            "opencode serve did not report a password; output: " + " | ".join(self._tail)
        )

    async def _drain_output(self) -> None:
        assert self._process is not None and self._process.stdout is not None
        while True:
            raw = await self._process.stdout.readline()
            if not raw:
                return
            line = raw.decode("utf-8", errors="replace").strip()
            self._tail.append(line)
            log.debug("opencode: %s", line)

    async def stop(self) -> None:
        if self._drain is not None:
            self._drain.cancel()
            self._drain = None
        process = self._process
        self._process = None
        if process is None or process.returncode is not None:
            return
        try:
            os.killpg(process.pid, signal.SIGTERM)
        except ProcessLookupError:
            return
        try:
            await asyncio.wait_for(process.wait(), timeout=10)
        except asyncio.TimeoutError:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            await process.wait()
