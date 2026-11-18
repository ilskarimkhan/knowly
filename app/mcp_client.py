"""app/mcp_client.py - Universal Model Context Protocol (MCP) Client.

Implements the official Model Context Protocol (MCP 2024-11-05) standard client:
  1. Standard transports:
     - `stdio`: Subprocess stdin/stdout line-delimited JSON-RPC 2.0 communication.
     - `sse` / `http`: Remote Server-Sent Events / HTTP POST JSON-RPC communication.
  2. Protocol lifecycle:
     - Handshake: `initialize` + `notifications/initialized`.
     - Tool discovery: `tools/list` (translates JSON Schema properties).
     - Tool execution: `tools/call`.
     - Resource discovery & access: `resources/list`, `resources/read`.
     - Prompt templates: `prompts/list`, `prompts/get`.
  3. Safety & Resilience:
     - Non-blocking async I/O.
     - Subprocess isolation, timeouts, and clean termination.
     - Robust error handling for invalid JSON, connection drops, and remote failures.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
from dataclasses import dataclass, field
from typing import Any

import httpx

_log = logging.getLogger("knowly.mcp_client")

PROTOCOL_VERSION = "2024-11-05"


@dataclass
class MCPToolDefinition:
    """Represents a discovered MCP tool with its JSON schema."""

    name: str
    description: str
    input_schema: dict[str, Any] = field(default_factory=dict)
    server_name: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "input_schema": self.input_schema,
            "server_name": self.server_name,
        }


@dataclass
class MCPResourceDefinition:
    """Represents a discovered MCP resource."""

    uri: str
    name: str
    description: str = ""
    mime_type: str = "text/plain"
    server_name: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "uri": self.uri,
            "name": self.name,
            "description": self.description,
            "mime_type": self.mime_type,
            "server_name": self.server_name,
        }


@dataclass
class MCPCallResult:
    """Standard tool execution result."""

    content: list[dict[str, Any]] = field(default_factory=list)
    is_error: bool = False
    raw_output: str = ""

    @property
    def text(self) -> str:
        """Extracts combined text content from response items."""
        texts = []
        for item in self.content:
            if isinstance(item, dict) and item.get("type") == "text":
                texts.append(item.get("text", ""))
            elif isinstance(item, str):
                texts.append(item)
        return "\n".join(texts) if texts else self.raw_output


class BaseMCPTransport:
    """Abstract MCP transport interface."""

    async def connect(self) -> None:
        raise NotImplementedError

    async def send_request(
        self, method: str, params: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        raise NotImplementedError

    async def send_notification(self, method: str, params: dict[str, Any] | None = None) -> None:
        raise NotImplementedError

    async def close(self) -> None:
        raise NotImplementedError


class StdioMCPTransport(BaseMCPTransport):
    """Stdio transport executing an external MCP server binary or script."""

    def __init__(
        self,
        command: str,
        args: list[str] | None = None,
        env: dict[str, str] | None = None,
        cwd: str | None = None,
        timeout: float = 30.0,
    ) -> None:
        self.command = command
        self.args = args or []
        self.env = env
        self.cwd = cwd
        self.timeout = timeout
        self._proc: asyncio.subprocess.Process | None = None
        self._req_id = 0
        self._lock = asyncio.Lock()

    async def connect(self) -> None:
        full_env = os.environ.copy()
        if self.env:
            full_env.update(self.env)

        cmd_list = [self.command] + self.args
        _log.info("Starting stdio MCP server: %s", " ".join(cmd_list))

        self._proc = await asyncio.create_subprocess_exec(
            *cmd_list,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=full_env,
            cwd=self.cwd,
        )

    async def send_request(
        self, method: str, params: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        if not self._proc or self._proc.returncode is not None:
            raise RuntimeError(f"MCP server process is not running (cmd={self.command})")

        async with self._lock:
            self._req_id += 1
            req_id = self._req_id
            payload = {
                "jsonrpc": "2.0",
                "id": req_id,
                "method": method,
            }
            if params is not None:
                payload["params"] = params

            raw_req = json.dumps(payload) + "\n"
            assert self._proc.stdin is not None
            self._proc.stdin.write(raw_req.encode("utf-8"))
            await self._proc.stdin.drain()

            assert self._proc.stdout is not None
            try:
                line_bytes = await asyncio.wait_for(
                    self._proc.stdout.readline(), timeout=self.timeout
                )
            except asyncio.TimeoutError as err:
                raise TimeoutError(f"MCP request timed out ({self.timeout}s): {method}") from err

            if not line_bytes:
                stderr_data = ""
                if self._proc.stderr:
                    try:
                        err_bytes = await self._proc.stderr.read(1024)
                        stderr_data = err_bytes.decode("utf-8", errors="replace")
                    except Exception:
                        pass
                raise ConnectionError(f"MCP server closed stdout stream. Stderr: {stderr_data}")

            line_str = line_bytes.decode("utf-8").strip()
            if not line_str:
                raise ValueError("Empty response received from MCP server stdout")

            data = json.loads(line_str)
            if "error" in data:
                err = data["error"]
                raise RuntimeError(
                    f"MCP Server error [{err.get('code', -1)}]: {err.get('message', 'Unknown')}"
                )

            return data.get("result", {})

    async def send_notification(self, method: str, params: dict[str, Any] | None = None) -> None:
        if not self._proc or self._proc.returncode is not None:
            return

        async with self._lock:
            payload: dict[str, Any] = {
                "jsonrpc": "2.0",
                "method": method,
            }
            if params is not None:
                payload["params"] = params

            raw_req = json.dumps(payload) + "\n"
            assert self._proc.stdin is not None
            self._proc.stdin.write(raw_req.encode("utf-8"))
            await self._proc.stdin.drain()

    async def close(self) -> None:
        if self._proc:
            try:
                if self._proc.stdin:
                    self._proc.stdin.close()
                self._proc.terminate()
                await asyncio.wait_for(self._proc.wait(), timeout=3.0)
            except Exception:
                try:
                    self._proc.kill()
                except Exception:
                    pass
            finally:
                self._proc = None


class SseHttpMCPTransport(BaseMCPTransport):
    """HTTP/SSE transport connecting to a remote or local MCP HTTP endpoint."""

    def __init__(
        self,
        endpoint_url: str,
        headers: dict[str, str] | None = None,
        timeout: float = 30.0,
    ) -> None:
        self.endpoint_url = endpoint_url
        self.headers = headers or {}
        self.timeout = timeout
        self._req_id = 0
        self._client: httpx.AsyncClient | None = None
        self._post_url: str = endpoint_url

    async def connect(self) -> None:
        self._client = httpx.AsyncClient(
            headers=self.headers,
            timeout=httpx.Timeout(self.timeout),
        )

    async def send_request(
        self, method: str, params: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        if not self._client:
            await self.connect()
        assert self._client is not None

        self._req_id += 1
        payload = {
            "jsonrpc": "2.0",
            "id": self._req_id,
            "method": method,
        }
        if params is not None:
            payload["params"] = params

        resp = await self._client.post(self._post_url, json=payload)
        resp.raise_for_status()

        data = resp.json()
        if "error" in data:
            err = data["error"]
            raise RuntimeError(
                f"MCP HTTP Server error [{err.get('code', -1)}]: {err.get('message', 'Unknown')}"
            )
        return data.get("result", {})

    async def send_notification(self, method: str, params: dict[str, Any] | None = None) -> None:
        if not self._client:
            await self.connect()
        assert self._client is not None

        payload: dict[str, Any] = {
            "jsonrpc": "2.0",
            "method": method,
        }
        if params is not None:
            payload["params"] = params

        try:
            await self._client.post(self._post_url, json=payload)
        except Exception:
            pass

    async def close(self) -> None:
        if self._client:
            await self._client.aclose()
            self._client = None


class MCPClient:
    """Full-featured client for an individual Model Context Protocol (MCP) server."""

    def __init__(
        self,
        name: str,
        transport: BaseMCPTransport,
        client_name: str = "Knowly",
        client_version: str = "2.4.0",
    ) -> None:
        self.name = name
        self.transport = transport
        self.client_name = client_name
        self.client_version = client_version
        self.server_info: dict[str, Any] = {}
        self.capabilities: dict[str, Any] = {}
        self.is_connected = False
        self._cached_tools: list[MCPToolDefinition] = []

    async def initialize(self) -> dict[str, Any]:
        """Performs protocol handshake: initialize + notifications/initialized."""
        await self.transport.connect()

        init_params = {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {
                "roots": {"listChanged": False},
                "sampling": {},
            },
            "clientInfo": {
                "name": self.client_name,
                "version": self.client_version,
            },
        }

        res = await self.transport.send_request("initialize", init_params)
        self.server_info = res.get("serverInfo", {})
        self.capabilities = res.get("capabilities", {})
        self.is_connected = True

        # Send required initialized notification
        await self.transport.send_notification("notifications/initialized")
        _log.info(
            "MCP Server '%s' initialized. Info: %s, Caps: %s",
            self.name,
            self.server_info,
            list(self.capabilities.keys()),
        )
        return res

    async def list_tools(self, force_refresh: bool = False) -> list[MCPToolDefinition]:
        """Discovers available tools on the MCP server."""
        if self._cached_tools and not force_refresh:
            return self._cached_tools

        res = await self.transport.send_request("tools/list", {})
        tools_raw = res.get("tools", [])

        discovered = []
        for t in tools_raw:
            discovered.append(
                MCPToolDefinition(
                    name=t.get("name", ""),
                    description=t.get("description", ""),
                    input_schema=t.get("inputSchema", {}),
                    server_name=self.name,
                )
            )

        self._cached_tools = discovered
        return discovered

    async def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> MCPCallResult:
        """Executes a tool call on the MCP server."""
        params = {
            "name": name,
            "arguments": arguments or {},
        }
        res = await self.transport.send_request("tools/call", params)
        content = res.get("content", [])
        is_error = bool(res.get("isError", False))

        raw_out = ""
        if isinstance(content, list):
            parts = []
            for item in content:
                if isinstance(item, dict) and item.get("type") == "text":
                    parts.append(item.get("text", ""))
            raw_out = "\n".join(parts)

        return MCPCallResult(content=content, is_error=is_error, raw_output=raw_out)

    async def list_resources(self) -> list[MCPResourceDefinition]:
        """Lists resources available on the MCP server."""
        res = await self.transport.send_request("resources/list", {})
        resources_raw = res.get("resources", [])
        return [
            MCPResourceDefinition(
                uri=r.get("uri", ""),
                name=r.get("name", ""),
                description=r.get("description", ""),
                mime_type=r.get("mimeType", "text/plain"),
                server_name=self.name,
            )
            for r in resources_raw
        ]

    async def read_resource(self, uri: str) -> dict[str, Any]:
        """Reads a specific resource by URI."""
        return await self.transport.send_request("resources/read", {"uri": uri})

    async def list_prompts(self) -> list[dict[str, Any]]:
        """Lists prompt templates available on the MCP server."""
        res = await self.transport.send_request("prompts/list", {})
        return res.get("prompts", [])

    async def get_prompt(
        self, name: str, arguments: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """Retrieves a prompt template with arguments evaluated."""
        params = {"name": name, "arguments": arguments or {}}
        return await self.transport.send_request("prompts/get", params)

    async def close(self) -> None:
        """Closes the client and disconnects transport."""
        self.is_connected = False
        await self.transport.close()
