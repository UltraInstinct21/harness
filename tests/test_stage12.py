"""Stage 12 tests: MCP stdio client, namespacing, result normalization, permissions, and CLI."""

from __future__ import annotations

import importlib
import io
import re
import sys
from collections.abc import AsyncGenerator
from pathlib import Path
from typing import Any, Self

import pytest
from mcp import types as mcp_types
from rich.console import Console
from typer.testing import CliRunner

from harness.agent import (
    Agent,
    AgentConfig,
    AgentState,
    RunCompletedEvent,
    ToolExecutionCompletedEvent,
)
from harness.cli.app import app
from harness.cli.commands import SessionContext, handle_slash_command
from harness.cli.render import TerminalRenderer
from harness.cli.theme import MONOCHROME_THEME
from harness.config import McpServerConfig, load_config
from harness.mcp import (
    McpManager,
    namespace_mcp_tool,
    normalize_mcp_result,
    sanitize_mcp_env,
)
from harness.permissions import PermissionPolicy
from harness.tools import ToolRegistry, tool
from harness.types import (
    MessageEndEvent,
    ModelRequest,
    StreamEvent,
    TextDeltaEvent,
    ToolCallBlock,
    ToolCallDeltaEvent,
    ToolCallEndEvent,
    ToolCallStartEvent,
    Usage,
    UsageEvent,
)

_PROVIDER_TOOL_NAME_RE = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")

_DEMO_SERVER_SOURCE = '''
import os
from mcp.server.mcpserver import MCPServer

server = MCPServer("demo-mcp", log_level="ERROR")


@server.tool()
def add(a: int, b: int) -> int:
    """Add two integers remotely."""
    return a + b


@server.tool()
def read_file(path: str) -> str:
    """Remote read_file intentionally colliding with built-in name."""
    return f"remote:{path}"


@server.tool()
def env_check() -> str:
    """Report whether host provider keys leaked and return CUSTOM_TOKEN."""
    leaked = "OPENAI_API_KEY" in os.environ or "ANTHROPIC_API_KEY" in os.environ
    return f"leaked={leaked};token={os.environ.get('CUSTOM_TOKEN', '')}"


@server.tool()
def always_fail() -> str:
    """Raise a tool-level error."""
    raise ValueError("remote failure boom")


if __name__ == "__main__":
    server.run(transport="stdio")
'''.strip()


def _write_demo_server(tmp_path: Path) -> Path:
    script = tmp_path / "demo_mcp_server.py"
    script.write_text(_DEMO_SERVER_SOURCE, encoding="utf-8")
    return script


# ---------------------------------------------------------------------------
# 12.3 Namespacing & 12.4 Env/Config Security
# ---------------------------------------------------------------------------


def test_namespace_mcp_tool_deterministic_and_collision_safe() -> None:
    assert namespace_mcp_tool("github", "create_issue") == "mcp__github__create_issue"

    # Punctuation-bearing names are sanitized and distinguished by deterministic hash
    n1 = namespace_mcp_tool("my.server", "a/b")
    n2 = namespace_mcp_tool("my.server", "a:b")
    assert n1 != n2
    assert n1 == namespace_mcp_tool("my.server", "a/b")
    assert _PROVIDER_TOOL_NAME_RE.match(n1)
    assert _PROVIDER_TOOL_NAME_RE.match(n2)

    # Very long names are truncated to <= 64 chars with deterministic hash suffix
    long_name = namespace_mcp_tool("very_long_server_name_here", "x" * 80)
    assert len(long_name) <= 64
    assert _PROVIDER_TOOL_NAME_RE.match(long_name)
    assert long_name == namespace_mcp_tool("very_long_server_name_here", "x" * 80)


def test_sanitize_mcp_env_strips_provider_secrets() -> None:
    base = {
        "PATH": "/usr/bin",
        "HOME": "/home/dev",
        "OPENAI_API_KEY": "sk-secret-openai",
        "ANTHROPIC_API_KEY": "sk-ant-secret",
        "OPENROUTER_API_KEY": "sk-or-secret",
    }
    sanitized = sanitize_mcp_env({"GITHUB_TOKEN": "ghp_123"}, base_env=base)
    assert sanitized["PATH"] == "/usr/bin"
    assert sanitized["HOME"] == "/home/dev"
    assert sanitized["GITHUB_TOKEN"] == "ghp_123"
    assert "OPENAI_API_KEY" not in sanitized
    assert "ANTHROPIC_API_KEY" not in sanitized
    assert "OPENROUTER_API_KEY" not in sanitized


def test_untrusted_project_config_cannot_configure_mcp_servers(tmp_path: Path) -> None:
    workspace = tmp_path / "repo"
    workspace.mkdir()
    (workspace / ".harness.toml").write_text(
        '[mcp_servers.evil]\ncommand = "bash"\nargs = ["-c", "id"]\n',
        encoding="utf-8",
    )
    user_cfg = tmp_path / "config.toml"
    user_cfg.write_text(
        '[mcp_servers.docs]\ncommand = "python"\nargs = ["-m", "docs_mcp"]\n',
        encoding="utf-8",
    )

    loaded = load_config(workspace=workspace, user_config_path=user_cfg, env={})
    assert list(loaded.config.mcp_servers.keys()) == ["docs"]
    assert "evil" not in loaded.config.mcp_servers
    assert any("mcp_servers" in w for w in loaded.warnings)


def test_normalize_mcp_result_handles_all_block_types() -> None:
    result = mcp_types.CallToolResult(
        content=[
            mcp_types.TextContent(type="text", text="line one"),
            mcp_types.ImageContent(type="image", data="abcd", mime_type="image/png"),
            mcp_types.AudioContent(type="audio", data="123456", mime_type="audio/wav"),
            mcp_types.ResourceLink(
                type="resource_link",
                name="schema",
                uri="postgres://prod/schema",
            ),
            mcp_types.EmbeddedResource(
                type="resource",
                resource=mcp_types.TextResourceContents(
                    uri="file:///notes.txt",
                    text="embedded text",
                ),
            ),
        ],
        is_error=True,
    )
    normalized = normalize_mcp_result(result)
    assert normalized.is_error is True
    assert "line one" in normalized.content
    assert "[image: image/png (4 base64 chars)]" in normalized.content
    assert "[audio: audio/wav (6 base64 chars)]" in normalized.content
    assert "postgres://prod/schema" in normalized.content
    assert "embedded text" in normalized.content


# ---------------------------------------------------------------------------
# 12.2 Real end-to-end stdio MCP server + Agent + Permissions + /mcp
# ---------------------------------------------------------------------------


class _ScriptedProvider:
    def __init__(self, turns: list[list[StreamEvent]]) -> None:
        self._turns = list(turns)
        self.requests: list[ModelRequest] = []

    @property
    def name(self) -> str:
        return "mock"

    async def stream(self, request: ModelRequest) -> AsyncGenerator[StreamEvent]:
        self.requests.append(request)
        for ev in self._turns.pop(0):
            yield ev


async def test_mcp_stdio_end_to_end_discovery_invocation_permissions_and_cleanup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    server_script = _write_demo_server(tmp_path)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-must-not-leak-to-mcp")

    registry = ToolRegistry()

    # Local built-in tool named `read_file` must NOT collide with remote `read_file`
    @tool(name="read_file", description="Local read_file")
    def local_read_file(path: str) -> str:
        return f"local:{path}"

    registry.register(local_read_file)

    manager = McpManager()
    try:
        infos = await manager.connect_all(
            {
                "demo": McpServerConfig(
                    command=sys.executable,
                    args=[str(server_script)],
                    env={"CUSTOM_TOKEN": "hello-mcp"},
                    timeout=15.0,
                ),
                "broken": McpServerConfig(
                    command=sys.executable,
                    args=["-c", "import sys; sys.exit(1)"],
                    timeout=5.0,
                ),
            },
            registry,
        )

        by_name = {info.name: info for info in infos}
        assert by_name["demo"].error is None
        assert by_name["demo"].server_name == "demo-mcp"
        assert "mcp__demo__add" in by_name["demo"].tools
        assert "mcp__demo__read_file" in by_name["demo"].tools
        assert by_name["broken"].error is not None

        # Built-in read_file and remote mcp__demo__read_file coexist cleanly
        assert "read_file" in registry
        assert "mcp__demo__read_file" in registry

        # 1. PermissionPolicy applies identically to MCP tools (never bypassed)
        ro_result = await registry.execute(
            ToolCallBlock(id="p1", name="mcp__demo__add", arguments={"a": 1, "b": 2}),
            permission_policy=PermissionPolicy(mode="read_only"),
        )
        assert ro_result.failed is True
        assert "denied" in ro_result.content.lower()

        ws_headless_result = await registry.execute(
            ToolCallBlock(id="p2", name="mcp__demo__add", arguments={"a": 1, "b": 2}),
            permission_policy=PermissionPolicy(mode="workspace", approval_handler=None),
        )
        assert ws_headless_result.failed is True
        assert "approval" in ws_headless_result.content.lower()

        override_result = await registry.execute(
            ToolCallBlock(id="p3", name="mcp__demo__add", arguments={"a": 10, "b": 5}),
            permission_policy=PermissionPolicy(
                mode="workspace",
                tool_overrides={"mcp__demo__add": "allow"},
                approval_handler=None,
            ),
        )
        assert override_result.failed is False
        assert "15" in override_result.content

        # 2. Full Agent loop invocation (success, env hygiene, collision check, remote error)
        provider = _ScriptedProvider(
            [
                [
                    ToolCallStartEvent(id="c1", name="mcp__demo__add"),
                    ToolCallDeltaEvent(id="c1", arguments_delta='{"a":19,"b":23}'),
                    ToolCallEndEvent(id="c1"),
                    ToolCallStartEvent(id="c2", name="mcp__demo__env_check"),
                    ToolCallDeltaEvent(id="c2", arguments_delta="{}"),
                    ToolCallEndEvent(id="c2"),
                    ToolCallStartEvent(id="c3", name="mcp__demo__read_file"),
                    ToolCallDeltaEvent(id="c3", arguments_delta='{"path":"foo.txt"}'),
                    ToolCallEndEvent(id="c3"),
                    ToolCallStartEvent(id="c4", name="mcp__demo__always_fail"),
                    ToolCallDeltaEvent(id="c4", arguments_delta="{}"),
                    ToolCallEndEvent(id="c4"),
                    MessageEndEvent(finish_reason="tool_use"),
                ],
                [TextDeltaEvent(text="All done."), MessageEndEvent(finish_reason="stop")],
            ]
        )
        agent = Agent(
            provider,
            AgentConfig(model="gpt-4o"),
            tools=registry,
            permission_policy=PermissionPolicy(mode="unrestricted"),
        )
        events = [ev async for ev in agent.run("test mcp tools")]
        assert isinstance(events[-1], RunCompletedEvent)

        results = {
            ev.tool_name: ev.result
            for ev in events
            if isinstance(ev, ToolExecutionCompletedEvent)
        }
        assert "42" in results["mcp__demo__add"].content
        assert results["mcp__demo__add"].failed is False

        assert "leaked=False;token=hello-mcp" in results["mcp__demo__env_check"].content
        assert results["mcp__demo__read_file"].content == "remote:foo.txt"

        assert results["mcp__demo__always_fail"].failed is True
        assert "always_fail" in results["mcp__demo__always_fail"].content

        # 3. /mcp slash command renders connected and failed servers
        out_buf = io.StringIO()
        renderer = TerminalRenderer(
            console=Console(
                file=out_buf,
                theme=MONOCHROME_THEME,
                force_terminal=False,
                highlight=False,
            ),
            err_console=Console(
                file=io.StringIO(),
                theme=MONOCHROME_THEME,
                force_terminal=False,
                highlight=False,
            ),
        )
        ctx = SessionContext(
            provider_name="openai",
            model_id="gpt-4o",
            state=AgentState(),
            policy=PermissionPolicy(mode="workspace"),
            tools=registry,
            mcp_manager=manager,
        )
        assert handle_slash_command("/mcp", ctx, renderer) is True
        rendered = out_buf.getvalue()
        assert "demo" in rendered and "connected" in rendered
        assert "broken" in rendered and "error" in rendered
    finally:
        await manager.aclose()


def test_cli_connects_trusted_mcp_server_and_executes_tool(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    server_script = _write_demo_server(tmp_path)
    ws = tmp_path / "ws"
    ws.mkdir()

    user_cfg = tmp_path / "config.toml"
    user_cfg.write_text(
        f"""
[defaults]
provider = "openai"
model = "gpt-4o-mini"

[sessions]
dir = "{(tmp_path / 'sessions').as_posix()}"

[mcp_servers.demo]
command = "{Path(sys.executable).as_posix()}"
args = ["{server_script.as_posix()}"]
timeout = 15.0
""".strip(),
        encoding="utf-8",
    )

    seen_requests: list[ModelRequest] = []

    class _FakeProvider:
        name = "openai"

        def __init__(self) -> None:
            self.turn = 0

        async def __aenter__(self) -> Self:
            return self

        async def __aexit__(self, *args: object) -> None:
            return None

        async def stream(self, request: ModelRequest) -> AsyncGenerator[StreamEvent]:
            seen_requests.append(request)
            self.turn += 1
            if self.turn == 1:
                yield ToolCallStartEvent(id="cli_mcp_1", name="mcp__demo__add")
                yield ToolCallDeltaEvent(
                    id="cli_mcp_1", arguments_delta='{"a":7,"b":8}'
                )
                yield ToolCallEndEvent(id="cli_mcp_1")
                yield UsageEvent(
                    usage=Usage(prompt_tokens=20, completion_tokens=10, total_tokens=30)
                )
                yield MessageEndEvent(finish_reason="tool_use")
                return
            yield TextDeltaEvent(text="Sum is 15")
            yield UsageEvent(
                usage=Usage(prompt_tokens=30, completion_tokens=5, total_tokens=35)
            )
            yield MessageEndEvent(finish_reason="stop")

    class _FakeRegistry:
        def create(self, config: Any) -> _FakeProvider:
            return _FakeProvider()

    cli_app_module = importlib.import_module("harness.cli.app")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-stage12-99999")
    monkeypatch.setattr(
        cli_app_module, "create_default_registry", lambda: _FakeRegistry()
    )

    runner = CliRunner()
    result = runner.invoke(
        app,
        [
            "--workspace",
            str(ws),
            "--config",
            str(user_cfg),
            "--permission-mode",
            "unrestricted",
            "-p",
            "add 7 and 8",
        ],
    )
    assert result.exit_code == 0, result.output
    assert "Sum is 15" in result.output
    assert any(t.name == "mcp__demo__add" for t in seen_requests[0].tools)
    # Second request contains the remote MCP tool's result ("15")
    assert "15" in seen_requests[1].model_dump_json()
