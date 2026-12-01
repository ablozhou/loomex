"""Lightweight MCP client supporting stdio and HTTP JSON-RPC 2.0 servers."""

import asyncio
import json
import os
from urllib.error import URLError
from urllib.request import Request, urlopen

from .errors import LoomexError


class MCPServerClient:
    """Async MCP client for a single configured server (stdio or HTTP)."""

    def __init__(self, name, config):
        self.name = name
        self.transport = config["transport"]
        self.config = config
        self._proc = None
        self._lock = asyncio.Lock()
        self._next_id = 1
        self._initialized = False
        self._tools = None

    def _rpc_id(self):
        value = self._next_id
        self._next_id += 1
        return value

    async def _stdio_send(self, payload):
        line = (json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8")
        self._proc.stdin.write(line)
        await self._proc.stdin.drain()

    async def _stdio_request(self, method, params=None):
        req_id = self._rpc_id()
        payload = {"jsonrpc": "2.0", "id": req_id, "method": method}
        if params is not None:
            payload["params"] = params
        await self._stdio_send(payload)
        timeout = self.config.get("timeout", 30)
        while True:
            raw = await asyncio.wait_for(self._proc.stdout.readline(), timeout=timeout)
            if not raw:
                raise LoomexError("tool_error", f"MCP server {self.name!r} closed stdout")
            msg = json.loads(raw.decode("utf-8"))
            if msg.get("id") == req_id:
                if "error" in msg:
                    raise LoomexError("tool_error", f"MCP {self.name}: {msg['error'].get('message', msg['error'])}")
                return msg.get("result", {})

    def _http_request(self, method, params=None):
        req_id = self._rpc_id()
        payload = {"jsonrpc": "2.0", "id": req_id, "method": method}
        if params is not None:
            payload["params"] = params
        headers = {"Content-Type": "application/json", **self.config.get("headers", {})}
        req = Request(self.config["url"], json.dumps(payload).encode("utf-8"), headers)
        timeout = self.config.get("timeout", 30)
        try:
            with urlopen(req, timeout=timeout) as reply:
                msg = json.load(reply)
        except (URLError, OSError, ValueError) as exc:
            raise LoomexError("tool_error", f"MCP HTTP {self.name} failed: {exc}") from exc
        if "error" in msg:
            raise LoomexError("tool_error", f"MCP {self.name}: {msg['error'].get('message', msg['error'])}")
        return msg.get("result", {})

    async def _request(self, method, params=None):
        if self.transport == "stdio":
            return await self._stdio_request(method, params)
        return await asyncio.to_thread(self._http_request, method, params)

    async def ensure_connected(self):
        async with self._lock:
            if self._initialized:
                return
            if self.transport == "stdio":
                cmd = self.config.get("command")
                if not cmd:
                    raise LoomexError("invalid_input", f"MCP stdio server {self.name!r} requires command")
                env = {**os.environ, **self.config.get("env", {})}
                self._proc = await asyncio.create_subprocess_exec(
                    cmd, *self.config.get("args", []),
                    stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                    env=env,
                )
            await self._request("initialize", {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "loomex", "version": "0.1.0"},
            })
            if self.transport == "stdio":
                await self._stdio_send({"jsonrpc": "2.0", "method": "notifications/initialized"})
            self._initialized = True

    async def list_tools(self):
        await self.ensure_connected()
        if self._tools is None:
            res = await self._request("tools/list", {})
            self._tools = {t["name"]: t for t in res.get("tools", []) if "name" in t}
        return self._tools

    async def call_tool(self, tool_name, arguments):
        await self.ensure_connected()
        res = await self._request("tools/call", {"name": tool_name, "arguments": arguments})
        if res.get("isError"):
            raise LoomexError("tool_error", f"MCP {self.name}/{tool_name} returned error: {res.get('content')}")
        if "structuredContent" in res:
            return res["structuredContent"]
        content = res.get("content", [])
        if len(content) == 1 and content[0].get("type") == "text":
            text = content[0].get("text", "")
            try:
                return json.loads(text)
            except ValueError:
                return text
        return content

    async def close(self):
        if self._proc is not None and self._proc.returncode is None:
            self._proc.terminate()
            try:
                await asyncio.wait_for(self._proc.wait(), timeout=3)
            except asyncio.TimeoutError:
                self._proc.kill()
        self._proc = None
        self._initialized = False
