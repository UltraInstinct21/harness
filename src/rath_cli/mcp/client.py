"""MCP stdio & Streamable HTTP client manager, tool namespacing, and result normalization."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
from collections.abc import Mapping
from contextlib import AsyncExitStack
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, TextIO

from mcp import ClientSession, StdioServerParameters
from mcp import types as mcp_types
from mcp.client.stdio import stdio_client
from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client
from mcp.shared.exceptions import MCPError

from rath_cli.config import McpServerConfig
from rath_cli.tools.base import RawToolArgs, Tool, ToolOutput
from rath_cli.tools.registry import ToolRegistry
from rath_cli.types import ToolDetails

_logger = logging.getLogger("rath_cli.mcp")

_SAFE_SEGMENT_RE = re.compile(r"[^a-zA-Z0-9_-]+")
_MAX_TOOL_NAME_LEN = 64

# Safe minimal environment variables inherited by child MCP server processes.
# Provider API keys (OPENAI_API_KEY, ANTHROPIC_API_KEY, etc.) are intentionally excluded
# unless explicitly configured in that server's own ``env`` mapping.
_SAFE_SUBPROCESS_ENV_KEYS: tuple[str, ...] = (
    "PATH",
    "HOME",
    "USER",
    "LOGNAME",
    "SHELL",
    "LANG",
    "LC_ALL",
    "LC_CTYPE",
    "TERM",
    "TMPDIR",
    "TEMP",
    "TMP",
    "SYSTEMROOT",
    "COMSPEC",
    "PATHEXT",
    "VIRTUAL_ENV",
    "PYTHONPATH",
)


def namespace_mcp_tool(server_name: str, tool_name: str) -> str:
    """Return a deterministic, collision-safe tool name matching ``^[a-zA-Z0-9_-]{1,64}$``.

    Uses ``mcp__<server>__<tool>`` for clean names, appending an 8-character
    SHA-256 digest when sanitization alters either segment or the combined name
    exceeds 64 characters.
    """
    raw_server = server_name.strip()
    raw_tool = tool_name.strip()
    safe_server = _SAFE_SEGMENT_RE.sub("_", raw_server).strip("_") or "server"
    safe_tool = _SAFE_SEGMENT_RE.sub("_", raw_tool).strip("_") or "tool"
    candidate = f"mcp__{safe_server}__{safe_tool}"

    altered = safe_server != raw_server or safe_tool != raw_tool
    if not altered and len(candidate) <= _MAX_TOOL_NAME_LEN:
        return candidate

    digest = hashlib.sha256(f"{raw_server}\0{raw_tool}".encode()).hexdigest()[:8]
    max_prefix = _MAX_TOOL_NAME_LEN - len(digest) - 1
    prefix = candidate[:max_prefix].rstrip("_") or "mcp"
    return f"{prefix}_{digest}"


def sanitize_mcp_env(
    extra_env: Mapping[str, str] | None = None,
    *,
    base_env: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """Build a minimal subprocess environment without leaking host provider secrets."""
    source = base_env if base_env is not None else os.environ
    env: dict[str, str] = {}
    for key in _SAFE_SUBPROCESS_ENV_KEYS:
        val = source.get(key)
        if val is not None:
            env[key] = val
    if extra_env:
        env.update(extra_env)
    return env


def normalize_mcp_schema(raw_schema: Mapping[str, Any] | None) -> dict[str, Any]:
    """Ensure an MCP tool's JSON Schema is a valid object schema for LLM providers."""
    if not raw_schema:
        return {"type": "object", "properties": {}}
    schema = dict(raw_schema)
    schema.setdefault("type", "object")
    if schema.get("type") == "object" and "properties" not in schema:
        schema["properties"] = {}
    return schema


def normalize_mcp_result(result: mcp_types.CallToolResult) -> ToolOutput:
    """Convert an MCP ``CallToolResult`` into Harness's ``ToolOutput``."""
    parts: list[str] = []
    for block in result.content:
        if isinstance(block, mcp_types.TextContent):
            parts.append(block.text)
        elif isinstance(block, mcp_types.ImageContent):
            parts.append(
                f"[image: {block.mime_type} ({len(block.data)} base64 chars)]"
            )
        elif isinstance(block, mcp_types.AudioContent):
            parts.append(
                f"[audio: {block.mime_type} ({len(block.data)} base64 chars)]"
            )
        elif isinstance(block, mcp_types.ResourceLink):
            parts.append(f"[resource: {block.uri} ({block.name})]")
        elif isinstance(block, mcp_types.EmbeddedResource):
            resource = block.resource
            if isinstance(resource, mcp_types.TextResourceContents):
                parts.append(resource.text)
            else:
                mime = resource.mime_type or "binary"
                parts.append(f"[embedded resource: {resource.uri} ({mime})]")

    if not parts and result.structured_content is not None:
        parts.append(json.dumps(result.structured_content))

    return ToolOutput(
        content="\n".join(parts),
        details=ToolDetails(),
        is_error=bool(result.is_error),
    )


def _open_devnull() -> TextIO:
    return open(os.devnull, "w", encoding="utf-8")


@dataclass(frozen=True, slots=True)
class McpServerInfo:
    """Status and discovered tool summary for one configured MCP server."""

    name: str
    command: str = ""
    args: tuple[str, ...] = ()
    url: str | None = None
    transport: Literal["stdio", "http"] = "stdio"
    server_name: str | None = None
    server_version: str | None = None
    tools: tuple[str, ...] = ()
    error: str | None = None


@dataclass
class _ConnectedServer:
    info: McpServerInfo
    session: ClientSession
    stack: AsyncExitStack


class McpManager:
    """Manages stdio and Streamable HTTP MCP servers and bridges tools into ``ToolRegistry``."""

    def __init__(self) -> None:
        self._servers: dict[str, _ConnectedServer] = {}
        self._failed: dict[str, McpServerInfo] = {}

    def list_servers(self) -> list[McpServerInfo]:
        """Return status for all connected and failed MCP servers sorted by name."""
        combined: dict[str, McpServerInfo] = dict(self._failed)
        for name, conn in self._servers.items():
            combined[name] = conn.info
        return [combined[k] for k in sorted(combined)]

    def get_info(self, server_name: str) -> McpServerInfo | None:
        """Return the latest connected or failed status info for ``server_name``."""
        conn = self._servers.get(server_name)
        if conn is not None:
            return conn.info
        return self._failed.get(server_name)

    def get_session(self, server_name: str) -> ClientSession | None:
        conn = self._servers.get(server_name)
        return conn.session if conn is not None else None

    async def disconnect_server(
        self,
        name: str,
        registry: ToolRegistry | None = None,
    ) -> bool:
        """Disconnect one MCP server, clear any error record, and unregister its tools."""
        had_failed = self._failed.pop(name, None) is not None
        conn = self._servers.pop(name, None)
        if conn is None:
            return had_failed
        if registry is not None:
            for tool_name in conn.info.tools:
                registry.unregister(tool_name)
        try:
            await conn.stack.aclose()
        except Exception as exc:  # noqa: BLE001 — isolate teardown failure
            _logger.warning(
                "Error closing MCP server '%s': %s",
                name,
                exc,
                extra={"event": "mcp_close_error"},
            )
        return True

    async def connect_server(
        self,
        name: str,
        config: McpServerConfig,
        registry: ToolRegistry,
        *,
        default_timeout: float = 30.0,
        default_cwd: Path | str | None = None,
        errlog: TextIO | None = None,
    ) -> McpServerInfo:
        """Connect a stdio or Streamable HTTP MCP server, discover tools, and register them."""
        if name in self._servers:
            raise ValueError(f"MCP server {name!r} is already connected.")

        server_stack = AsyncExitStack()
        timeout = config.timeout if config.timeout is not None else default_timeout
        try:
            if config.url is not None:
                http_client = create_mcp_http_client(
                    headers=dict(config.headers) if config.headers else None,
                )
                await server_stack.enter_async_context(http_client)
                read_stream, write_stream = await server_stack.enter_async_context(
                    streamable_http_client(config.url, http_client=http_client)
                )
            else:
                if config.command is None:
                    raise ValueError(
                        f"MCP server {name!r} requires either 'command' or 'url'."
                    )
                if errlog is not None:
                    target_errlog = errlog
                else:
                    target_errlog = server_stack.enter_context(_open_devnull())

                effective_cwd = (
                    config.cwd
                    if config.cwd is not None
                    else (str(default_cwd) if default_cwd is not None else None)
                )
                params = StdioServerParameters(
                    command=config.command,
                    args=list(config.args),
                    env=sanitize_mcp_env(config.env),
                    cwd=effective_cwd,
                )
                read_stream, write_stream = await server_stack.enter_async_context(
                    stdio_client(params, errlog=target_errlog)
                )

            session = await server_stack.enter_async_context(
                ClientSession(read_stream, write_stream)
            )
            init_result = await asyncio.wait_for(session.initialize(), timeout=timeout)

            discovered_mcp_tools: list[mcp_types.Tool] = []
            cursor: str | None = None
            while True:
                list_params = (
                    mcp_types.PaginatedRequestParams(cursor=cursor)
                    if cursor is not None
                    else None
                )
                page = await asyncio.wait_for(
                    session.list_tools(params=list_params),
                    timeout=timeout,
                )
                discovered_mcp_tools.extend(page.tools)
                if not page.next_cursor:
                    break
                cursor = page.next_cursor

            registered_names: list[str] = []
            for mcp_tool in discovered_mcp_tools:
                namespaced = namespace_mcp_tool(name, mcp_tool.name)
                schema = normalize_mcp_schema(mcp_tool.input_schema)
                desc = (mcp_tool.description or f"MCP tool {mcp_tool.name}").strip()
                tool_desc = f"[MCP:{name}] {desc}"
                wrapped = self._make_remote_tool(
                    server_name=name,
                    remote_name=mcp_tool.name,
                    namespaced_name=namespaced,
                    description=tool_desc,
                    input_schema=schema,
                    session=session,
                    timeout=timeout,
                )
                registry.register(wrapped, overwrite=True)
                registered_names.append(namespaced)

            server_meta = init_result.server_info
            info = McpServerInfo(
                name=name,
                command=config.command or "",
                args=tuple(config.args),
                url=config.url,
                transport=config.transport,
                server_name=server_meta.name if server_meta else None,
                server_version=server_meta.version if server_meta else None,
                tools=tuple(registered_names),
            )
            self._servers[name] = _ConnectedServer(
                info=info,
                session=session,
                stack=server_stack,
            )
            self._failed.pop(name, None)
            _logger.info(
                "Connected MCP server '%s' (%d tools)",
                name,
                len(registered_names),
                extra={"event": "mcp_connected"},
            )
            return info
        except Exception:
            await server_stack.aclose()
            raise

    async def reconnect_server(
        self,
        name: str,
        config: McpServerConfig,
        registry: ToolRegistry,
        *,
        default_timeout: float = 30.0,
        default_cwd: Path | str | None = None,
        errlog: TextIO | None = None,
    ) -> McpServerInfo:
        """Disconnect (if active) and reconnect one server, isolating connection errors."""
        await self.disconnect_server(name, registry)
        if not config.enabled:
            return McpServerInfo(
                name=name,
                command=config.command or "",
                args=tuple(config.args),
                url=config.url,
                transport=config.transport,
            )
        try:
            return await self.connect_server(
                name,
                config,
                registry,
                default_timeout=default_timeout,
                default_cwd=default_cwd,
                errlog=errlog,
            )
        except Exception as exc:  # noqa: BLE001 — isolate failing MCP server startup
            _logger.warning(
                "Failed to connect MCP server '%s': %s",
                name,
                exc,
                extra={"event": "mcp_connect_error"},
            )
            info = McpServerInfo(
                name=name,
                command=config.command or "",
                args=tuple(config.args),
                url=config.url,
                transport=config.transport,
                error=str(exc),
            )
            self._failed[name] = info
            return info

    @staticmethod
    def _make_remote_tool(
        *,
        server_name: str,
        remote_name: str,
        namespaced_name: str,
        description: str,
        input_schema: dict[str, Any],
        session: ClientSession,
        timeout: float,
    ) -> Tool:
        async def _call_remote(validated: RawToolArgs) -> ToolOutput:
            args = validated.model_dump()
            try:
                result = await session.call_tool(
                    remote_name,
                    arguments=args,
                    read_timeout_seconds=timeout,
                )
            except MCPError as exc:
                return ToolOutput(
                    content=f"MCP error from server '{server_name}' tool '{remote_name}': {exc}",
                    details=ToolDetails(),
                    is_error=True,
                )
            except (OSError, RuntimeError, ConnectionError) as exc:
                return ToolOutput(
                    content=(
                        f"MCP server '{server_name}' unavailable while calling "
                        f"'{remote_name}': {exc}"
                    ),
                    details=ToolDetails(),
                    is_error=True,
                )

            if isinstance(result, mcp_types.CallToolResult):
                return normalize_mcp_result(result)
            return ToolOutput(
                content=result.model_dump_json(),
                details=ToolDetails(),
                is_error=False,
            )

        return Tool(
            name=namespaced_name,
            description=description,
            args_model=RawToolArgs,
            input_schema=input_schema,
            handler=_call_remote,
            timeout=timeout,
        )

    async def connect_all(
        self,
        servers: Mapping[str, McpServerConfig],
        registry: ToolRegistry,
        *,
        default_timeout: float = 30.0,
        default_cwd: Path | str | None = None,
        errlog: TextIO | None = None,
    ) -> list[McpServerInfo]:
        """Connect all enabled MCP servers, isolating per-server startup failures."""
        results: list[McpServerInfo] = []
        for name, cfg in servers.items():
            if not cfg.enabled:
                continue
            try:
                info = await self.connect_server(
                    name,
                    cfg,
                    registry,
                    default_timeout=default_timeout,
                    default_cwd=default_cwd,
                    errlog=errlog,
                )
            except Exception as exc:  # noqa: BLE001 — isolate failing MCP server startup
                _logger.warning(
                    "Failed to connect MCP server '%s': %s",
                    name,
                    exc,
                    extra={"event": "mcp_connect_error"},
                )
                info = McpServerInfo(
                    name=name,
                    command=cfg.command or "",
                    args=tuple(cfg.args),
                    url=cfg.url,
                    transport=cfg.transport,
                    error=str(exc),
                )
                self._failed[name] = info
            results.append(info)
        return results

    async def aclose(self) -> None:
        """Close all connected MCP sessions and terminate child server processes."""
        items = list(reversed(self._servers.items()))
        self._servers.clear()
        for name, conn in items:
            try:
                await conn.stack.aclose()
            except Exception as exc:  # noqa: BLE001 — guarantee all servers attempt teardown
                _logger.warning(
                    "Error closing MCP server '%s': %s",
                    name,
                    exc,
                    extra={"event": "mcp_close_error"},
                )
