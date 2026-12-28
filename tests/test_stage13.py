"""Stage 13 tests: ACP mapping, HarnessAcpAgent lifecycle, permissions, cancel, load_session, and real stdio wire test."""

from __future__ import annotations

import asyncio
import sys
from collections.abc import AsyncGenerator
from pathlib import Path
from typing import Any

import acp
from acp import schema as acp_schema
from acp.interfaces import Client

from harness.acp import (
    HarnessAcpAgent,
    build_permission_options,
    event_to_session_updates,
    extract_prompt_text,
    history_to_session_updates,
    map_permission_outcome,
    map_stop_reason,
    tool_kind_for,
)
from harness.agent import (
    AgentTextDeltaEvent,
    ToolExecutionCompletedEvent,
    ToolExecutionStartedEvent,
)
from harness.tools import tool
from harness.tools.workflow import TodoItem
from harness.types import (
    Message,
    MessageEndEvent,
    ModelRequest,
    StreamEvent,
    TextDeltaEvent,
    ToolCallBlock,
    ToolCallDeltaEvent,
    ToolCallEndEvent,
    ToolCallStartEvent,
    ToolResultBlock,
    Usage,
    UsageEvent,
)

# ---------------------------------------------------------------------------
# Helpers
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


class _RecordingAcpClient(Client):
    """Minimal ACP Client capturing session updates and scripted permission decisions."""

    def __init__(self, permission_decisions: list[str] | None = None) -> None:
        self.updates: list[tuple[str, Any]] = []
        self.permission_requests: list[tuple[str, acp_schema.ToolCallUpdate]] = []
        self._decisions = list(permission_decisions or ["allow_once"])

    async def session_update(
        self,
        session_id: str,
        update: Any,
        **kwargs: Any,
    ) -> None:
        del kwargs
        self.updates.append((session_id, update))

    async def request_permission(
        self,
        options: list[acp_schema.PermissionOption],
        session_id: str,
        tool_call: acp_schema.ToolCallUpdate,
        **kwargs: Any,
    ) -> acp.RequestPermissionResponse:
        del options, kwargs
        self.permission_requests.append((session_id, tool_call))
        choice = self._decisions.pop(0) if self._decisions else "reject_once"
        if choice == "cancelled":
            return acp.RequestPermissionResponse(
                outcome=acp_schema.DeniedOutcome(outcome="cancelled")
            )
        return acp.RequestPermissionResponse(
            outcome=acp_schema.AllowedOutcome(outcome="selected", option_id=choice)
        )


# ---------------------------------------------------------------------------
# Architecture & mapping unit tests
# ---------------------------------------------------------------------------


def test_core_agent_has_no_acp_dependencies() -> None:
    """Core modules outside harness/acp/ must never depend on ACP-specific types."""
    src_root = Path(__file__).resolve().parents[1] / "src" / "harness"
    for py_file in src_root.rglob("*.py"):
        if "acp" in py_file.relative_to(src_root).parts:
            continue
        source = py_file.read_text(encoding="utf-8")
        assert "import acp" not in source and "from acp" not in source, (
            f"ACP dependency leaked into {py_file}"
        )


def test_mapping_events_stop_reasons_and_permissions() -> None:
    assert tool_kind_for("read_file") == "read"
    assert tool_kind_for("edit_file") == "edit"
    assert tool_kind_for("shell") == "execute"
    assert tool_kind_for("mcp__demo__add") == "other"

    assert map_stop_reason("completed") == "end_turn"
    assert map_stop_reason("max_tokens") == "max_tokens"
    assert map_stop_reason("max_turns") == "max_turn_requests"
    assert map_stop_reason("completed", cancelled=True) == "cancelled"

    options = build_permission_options()
    assert [o.option_id for o in options] == [
        "allow_once",
        "allow_always",
        "reject_once",
    ]
    assert (
        map_permission_outcome(
            acp.RequestPermissionResponse(
                outcome=acp_schema.AllowedOutcome(
                    outcome="selected", option_id="allow_once"
                )
            )
        )
        == "allow_once"
    )
    assert (
        map_permission_outcome(
            acp.RequestPermissionResponse(
                outcome=acp_schema.AllowedOutcome(
                    outcome="selected", option_id="allow_always"
                )
            )
        )
        == "allow_session"
    )
    assert (
        map_permission_outcome(
            acp.RequestPermissionResponse(
                outcome=acp_schema.DeniedOutcome(outcome="cancelled")
            )
        )
        == "deny"
    )

    text = extract_prompt_text(
        [
            acp_schema.TextContentBlock(type="text", text="Review this file"),
            acp_schema.EmbeddedResourceContentBlock(
                type="resource",
                resource=acp_schema.TextResourceContents(
                    uri="file:///app.py", text="print(1)"
                ),
            ),
        ]
    )
    assert "Review this file" in text
    assert "print(1)" in text

    # Event translation including todo_write -> AgentPlanUpdate
    text_updates = event_to_session_updates(
        AgentTextDeltaEvent(run_id="r1", turn=1, text="Hi")
    )
    assert len(text_updates) == 1
    assert isinstance(text_updates[0], acp_schema.AgentMessageChunk)

    call = ToolCallBlock(id="t1", name="todo_write", arguments={"todos": []})
    start_updates = event_to_session_updates(
        ToolExecutionStartedEvent(run_id="r1", turn=1, tool_call=call)
    )
    assert isinstance(start_updates[0], acp_schema.ToolCallStart)

    done_updates = event_to_session_updates(
        ToolExecutionCompletedEvent(
            run_id="r1",
            turn=1,
            tool_name="todo_write",
            result=ToolResultBlock(tool_call_id="t1", content="saved"),
        ),
        todos=[TodoItem(id="1", content="Fix tests", status="in_progress")],
    )
    assert len(done_updates) == 2
    assert isinstance(done_updates[0], acp_schema.ToolCallProgress)
    assert isinstance(done_updates[1], acp_schema.AgentPlanUpdate)
    assert done_updates[1].entries[0].content == "Fix tests"

    # History replay translation
    replay = history_to_session_updates(
        [
            Message.user("hello"),
            Message.assistant("world"),
        ]
    )
    assert isinstance(replay[0], acp_schema.UserMessageChunk)
    assert isinstance(replay[1], acp_schema.AgentMessageChunk)


# ---------------------------------------------------------------------------
# HarnessAcpAgent lifecycle, permissions, cancellation, and session resume
# ---------------------------------------------------------------------------


async def test_acp_initialize_new_session_prompt_streaming_and_tools(
    tmp_path: Path,
) -> None:
    ws = tmp_path / "repo"
    ws.mkdir()
    (ws / "hello.txt").write_text("hello from workspace\n", encoding="utf-8")

    provider = _ScriptedProvider(
        [
            [
                ToolCallStartEvent(id="tc1", name="read_file"),
                ToolCallDeltaEvent(id="tc1", arguments_delta='{"path":"hello.txt"}'),
                ToolCallEndEvent(id="tc1"),
                UsageEvent(
                    usage=Usage(prompt_tokens=15, completion_tokens=8, total_tokens=23)
                ),
                MessageEndEvent(finish_reason="tool_use"),
            ],
            [
                TextDeltaEvent(text="File says: "),
                TextDeltaEvent(text="hello from workspace"),
                UsageEvent(
                    usage=Usage(prompt_tokens=30, completion_tokens=10, total_tokens=40)
                ),
                MessageEndEvent(finish_reason="stop"),
            ],
        ]
    )

    client = _RecordingAcpClient()
    agent = HarnessAcpAgent(
        provider=provider,
        provider_name="mock",
        model_id="gpt-4o",
        sessions_dir=tmp_path / "sessions",
    )
    agent.on_connect(client)

    init = await agent.initialize(protocol_version=acp.PROTOCOL_VERSION)
    assert init.agent_capabilities is not None
    assert init.agent_capabilities.load_session is True
    assert init.agent_info is not None and init.agent_info.name == "harness"

    created = await agent.new_session(cwd=str(ws))
    assert created.session_id
    assert created.modes is not None
    assert created.modes.current_mode_id == "workspace"

    resp = await agent.prompt(
        session_id=created.session_id,
        prompt=[acp_schema.TextContentBlock(type="text", text="Read hello.txt")],
    )
    assert resp.stop_reason == "end_turn"

    updates = [u for sid, u in client.updates if sid == created.session_id]
    assert any(
        isinstance(u, acp_schema.ToolCallStart) and u.name == "read_file"
        for u in updates
    )
    assert any(
        isinstance(u, acp_schema.ToolCallProgress)
        and u.status == "completed"
        and "hello from workspace" in str(u.raw_output)
        for u in updates
    )
    streamed_text = "".join(
        u.content.text
        for u in updates
        if isinstance(u, acp_schema.AgentMessageChunk)
        and isinstance(u.content, acp_schema.TextContentBlock)
    )
    assert streamed_text == "File says: hello from workspace"


async def test_acp_remote_permission_deny_allow_once_and_allow_always(
    tmp_path: Path,
) -> None:
    ws = tmp_path / "repo"
    ws.mkdir()

    provider = _ScriptedProvider(
        [
            [
                # 1st shell -> denied
                ToolCallStartEvent(id="s1", name="shell"),
                ToolCallDeltaEvent(id="s1", arguments_delta='{"command":"echo one"}'),
                ToolCallEndEvent(id="s1"),
                # 2nd shell -> allow_once (runs, asks again next time)
                ToolCallStartEvent(id="s2", name="shell"),
                ToolCallDeltaEvent(id="s2", arguments_delta='{"command":"echo two"}'),
                ToolCallEndEvent(id="s2"),
                # 3rd shell -> allow_always (runs AND caches for session)
                ToolCallStartEvent(id="s3", name="shell"),
                ToolCallDeltaEvent(id="s3", arguments_delta='{"command":"echo three"}'),
                ToolCallEndEvent(id="s3"),
                # 4th shell -> should NOT prompt again!
                ToolCallStartEvent(id="s4", name="shell"),
                ToolCallDeltaEvent(id="s4", arguments_delta='{"command":"echo four"}'),
                ToolCallEndEvent(id="s4"),
                MessageEndEvent(finish_reason="tool_use"),
            ],
            [TextDeltaEvent(text="Done."), MessageEndEvent(finish_reason="stop")],
        ]
    )

    client = _RecordingAcpClient(
        permission_decisions=["reject_once", "allow_once", "allow_always"]
    )
    agent = HarnessAcpAgent(
        provider=provider,
        provider_name="mock",
        model_id="gpt-4o",
        permission_mode="workspace",
        sessions_dir=tmp_path / "sessions",
    )
    agent.on_connect(client)
    created = await agent.new_session(cwd=str(ws))

    resp = await agent.prompt(
        session_id=created.session_id,
        prompt=[acp_schema.TextContentBlock(type="text", text="Run 4 commands")],
    )
    assert resp.stop_reason == "end_turn"
    # Only 3 permission dialogs for 4 shell calls because #3 chose allow_always!
    assert len(client.permission_requests) == 3

    progress_by_id = {
        u.tool_call_id: u
        for _, u in client.updates
        if isinstance(u, acp_schema.ToolCallProgress)
    }
    assert progress_by_id["s1"].status == "failed"
    assert progress_by_id["s2"].status == "completed"
    assert "two" in str(progress_by_id["s2"].raw_output)
    assert progress_by_id["s3"].status == "completed"
    assert "three" in str(progress_by_id["s3"].raw_output)
    assert progress_by_id["s4"].status == "completed"
    assert "four" in str(progress_by_id["s4"].raw_output)


async def test_acp_set_session_mode_and_cancel_mid_tool(tmp_path: Path) -> None:
    ws = tmp_path / "repo"
    ws.mkdir()

    tool_started = asyncio.Event()

    @tool(name="slow_tool", description="Wait until cancelled")
    async def slow_tool() -> str:
        tool_started.set()
        await asyncio.Event().wait()
        return "unreachable"

    provider = _ScriptedProvider(
        [
            [
                ToolCallStartEvent(id="hang1", name="slow_tool"),
                ToolCallDeltaEvent(id="hang1", arguments_delta="{}"),
                ToolCallEndEvent(id="hang1"),
                MessageEndEvent(finish_reason="tool_use"),
            ]
        ]
    )

    client = _RecordingAcpClient()
    agent = HarnessAcpAgent(
        provider=provider,
        provider_name="mock",
        model_id="gpt-4o",
        permission_mode="unrestricted",
        sessions_dir=tmp_path / "sessions",
        extra_tools_registrar=lambda reg: reg.register(slow_tool),
    )
    agent.on_connect(client)
    created = await agent.new_session(cwd=str(ws))

    await agent.set_session_mode(mode_id="unrestricted", session_id=created.session_id)
    assert any(
        isinstance(u, acp_schema.CurrentModeUpdate)
        and u.current_mode_id == "unrestricted"
        for _, u in client.updates
    )

    prompt_task = asyncio.create_task(
        agent.prompt(
            session_id=created.session_id,
            prompt=[acp_schema.TextContentBlock(type="text", text="Run slow tool")],
        )
    )
    await asyncio.wait_for(tool_started.wait(), timeout=2.0)
    await agent.cancel(session_id=created.session_id)

    resp = await asyncio.wait_for(prompt_task, timeout=2.0)
    assert resp.stop_reason == "cancelled"


async def test_acp_load_session_replays_history_and_continues(tmp_path: Path) -> None:
    ws = tmp_path / "repo"
    ws.mkdir()
    sessions_dir = tmp_path / "sessions"

    # Session 1: persist one turn
    provider1 = _ScriptedProvider(
        [[TextDeltaEvent(text="Remembered alpha."), MessageEndEvent(finish_reason="stop")]]
    )
    client1 = _RecordingAcpClient()
    agent1 = HarnessAcpAgent(
        provider=provider1,
        provider_name="mock",
        model_id="gpt-4o",
        sessions_dir=sessions_dir,
    )
    agent1.on_connect(client1)
    created = await agent1.new_session(cwd=str(ws))
    await agent1.prompt(
        session_id=created.session_id,
        prompt=[acp_schema.TextContentBlock(type="text", text="Store alpha")],
    )

    # Session 2 (fresh HarnessAcpAgent instance): load_session replays history
    provider2 = _ScriptedProvider(
        [[TextDeltaEvent(text="Alpha confirmed."), MessageEndEvent(finish_reason="stop")]]
    )
    client2 = _RecordingAcpClient()
    agent2 = HarnessAcpAgent(
        provider=provider2,
        provider_name="mock",
        model_id="gpt-4o",
        sessions_dir=sessions_dir,
    )
    agent2.on_connect(client2)

    loaded = await agent2.load_session(cwd=str(ws), session_id=created.session_id)
    assert loaded.modes is not None

    replay_updates = [u for sid, u in client2.updates if sid == created.session_id]
    assert any(
        isinstance(u, acp_schema.UserMessageChunk)
        and isinstance(u.content, acp_schema.TextContentBlock)
        and "Store alpha" in u.content.text
        for u in replay_updates
    )
    assert any(
        isinstance(u, acp_schema.AgentMessageChunk)
        and isinstance(u.content, acp_schema.TextContentBlock)
        and "Remembered alpha." in u.content.text
        for u in replay_updates
    )

    # Follow-up prompt carries prior conversation context
    resp2 = await agent2.prompt(
        session_id=created.session_id,
        prompt=[acp_schema.TextContentBlock(type="text", text="What did I store?")],
    )
    assert resp2.stop_reason == "end_turn"
    sent_texts = [m.text for m in provider2.requests[0].messages]
    assert "Store alpha" in sent_texts
    assert "Remembered alpha." in sent_texts


# ---------------------------------------------------------------------------
# Real end-to-end stdio subprocess wire test via official acp.spawn_agent_process
# ---------------------------------------------------------------------------

_STDIO_AGENT_SCRIPT = '''
import asyncio
import sys
from pathlib import Path

import acp
from harness.acp import HarnessAcpAgent
from harness.types import (
    MessageEndEvent,
    ModelRequest,
    TextDeltaEvent,
    ToolCallDeltaEvent,
    ToolCallEndEvent,
    ToolCallStartEvent,
)


class _WireProvider:
    name = "wire-mock"

    def __init__(self):
        self.turn = 0

    async def stream(self, request: ModelRequest):
        self.turn += 1
        if self.turn == 1:
            yield ToolCallStartEvent(id="wire_sh", name="shell")
            yield ToolCallDeltaEvent(id="wire_sh", arguments_delta='{"command":"echo acp-wire-ok"}')
            yield ToolCallEndEvent(id="wire_sh")
            yield MessageEndEvent(finish_reason="tool_use")
            return
        yield TextDeltaEvent(text="Wire complete!")
        yield MessageEndEvent(finish_reason="stop")


async def main():
    sessions_dir = Path(sys.argv[1])
    agent = HarnessAcpAgent(
        provider=_WireProvider(),
        provider_name="wire-mock",
        model_id="gpt-4o",
        permission_mode="workspace",
        sessions_dir=sessions_dir,
    )
    await acp.run_agent(agent)


if __name__ == "__main__":
    asyncio.run(main())
'''.strip()


async def test_acp_stdio_wire_end_to_end_with_spawn_agent_process(
    tmp_path: Path,
) -> None:
    ws = tmp_path / "repo"
    ws.mkdir()
    sessions_dir = tmp_path / "sessions"
    script = tmp_path / "run_wire_agent.py"
    script.write_text(_STDIO_AGENT_SCRIPT, encoding="utf-8")

    client = _RecordingAcpClient(permission_decisions=["allow_once"])

    async with acp.spawn_agent_process(
        client,
        sys.executable,
        str(script),
        str(sessions_dir),
    ) as (conn, _proc):
        init = await conn.initialize(protocol_version=acp.PROTOCOL_VERSION)
        assert init.agent_info is not None and init.agent_info.name == "harness"

        created = await conn.new_session(cwd=str(ws))
        resp = await conn.prompt(
            session_id=created.session_id,
            prompt=[acp_schema.TextContentBlock(type="text", text="Run echo")],
        )
        assert resp.stop_reason == "end_turn"

    # Verified over real stdio JSON-RPC pipes: remote permission requested & granted,
    # tool ran, and text streamed back cleanly!
    assert len(client.permission_requests) == 1
    assert client.permission_requests[0][1].name == "shell"
    assert any(
        isinstance(u, acp_schema.ToolCallProgress)
        and u.status == "completed"
        and "acp-wire-ok" in str(u.raw_output)
        for _, u in client.updates
    )
    assert any(
        isinstance(u, acp_schema.AgentMessageChunk)
        and isinstance(u.content, acp_schema.TextContentBlock)
        and "Wire complete!" in u.content.text
        for _, u in client.updates
    )
