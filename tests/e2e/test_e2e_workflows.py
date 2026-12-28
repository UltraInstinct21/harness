"""Stage 14.1 end-to-end workflows against real temporary repositories."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from rath_cli.agent import (
    DEFAULT_CODING_SYSTEM_PROMPT,
    Agent,
    AgentConfig,
    AgentState,
    ContextCompactedEvent,
    RunCompletedEvent,
    ToolExecutionCompletedEvent,
)
from rath_cli.cli.sessions import Conversation
from rath_cli.permissions import PermissionPolicy
from rath_cli.runtime import LocalRuntime
from rath_cli.session import JsonlSessionStore
from rath_cli.tools import ToolRegistry, register_builtin_tools
from rath_cli.types import (
    MessageEndEvent,
    TextDeltaEvent,
    ToolCallDeltaEvent,
    ToolCallEndEvent,
    ToolCallStartEvent,
    Usage,
    UsageEvent,
)
from tests.fixtures.providers import ScriptedProvider
from tests.fixtures.repos import make_buggy_python_repo


async def test_e2e_inspect_edit_run_tests_persist_and_resume(tmp_path: Path) -> None:
    """Full Stage 14.1 E2E scenario: failing repo -> inspect -> edit -> pytest/unittest -> persist -> resume."""
    repo = make_buggy_python_repo(tmp_path)
    sessions_dir = tmp_path / "sessions"
    py = sys.executable

    runtime = LocalRuntime(repo)
    tools = register_builtin_tools(ToolRegistry(), runtime)
    store = JsonlSessionStore.for_workspace(repo, base_dir=sessions_dir)
    conversation = Conversation(store, repo)
    state = AgentState()

    provider = ScriptedProvider(
        [
            # Turn 1: Inspect repo in parallel (list_dir + read both files)
            [
                ToolCallStartEvent(id="c1", name="list_dir"),
                ToolCallDeltaEvent(id="c1", arguments_delta='{"path":"."}'),
                ToolCallEndEvent(id="c1"),
                ToolCallStartEvent(id="c2", name="read_file"),
                ToolCallDeltaEvent(id="c2", arguments_delta='{"path":"calculator.py"}'),
                ToolCallEndEvent(id="c2"),
                ToolCallStartEvent(id="c3", name="read_file"),
                ToolCallDeltaEvent(
                    id="c3", arguments_delta='{"path":"test_calculator.py"}'
                ),
                ToolCallEndEvent(id="c3"),
                UsageEvent(
                    usage=Usage(prompt_tokens=100, completion_tokens=40, total_tokens=140)
                ),
                MessageEndEvent(finish_reason="tool_use"),
            ],
            # Turn 2: Run failing tests first to confirm failure
            [
                ToolCallStartEvent(id="c4", name="shell"),
                ToolCallDeltaEvent(
                    id="c4",
                    arguments_delta=json.dumps(
                        {"command": f'"{py}" -m unittest -v test_calculator.py'}
                    ),
                ),
                ToolCallEndEvent(id="c4"),
                UsageEvent(
                    usage=Usage(prompt_tokens=200, completion_tokens=25, total_tokens=225)
                ),
                MessageEndEvent(finish_reason="tool_use"),
            ],
            # Turn 3: Fix the bug in calculator.py via edit_file
            [
                ToolCallStartEvent(id="c5", name="edit_file"),
                ToolCallDeltaEvent(
                    id="c5",
                    arguments_delta=json.dumps(
                        {
                            "path": "calculator.py",
                            "old_text": "    return a - b  # BUG: subtracts instead of adding",
                            "new_text": "    return a + b",
                        }
                    ),
                ),
                ToolCallEndEvent(id="c5"),
                UsageEvent(
                    usage=Usage(prompt_tokens=260, completion_tokens=30, total_tokens=290)
                ),
                MessageEndEvent(finish_reason="tool_use"),
            ],
            # Turn 4: Re-run tests to verify fix
            [
                ToolCallStartEvent(id="c6", name="shell"),
                ToolCallDeltaEvent(
                    id="c6",
                    arguments_delta=json.dumps(
                        {"command": f'"{py}" -m unittest -v test_calculator.py'}
                    ),
                ),
                ToolCallEndEvent(id="c6"),
                UsageEvent(
                    usage=Usage(prompt_tokens=300, completion_tokens=25, total_tokens=325)
                ),
                MessageEndEvent(finish_reason="tool_use"),
            ],
            # Turn 5: Final summary
            [
                TextDeltaEvent(
                    text="Fixed add() in calculator.py; all unit tests now pass."
                ),
                UsageEvent(
                    usage=Usage(prompt_tokens=340, completion_tokens=15, total_tokens=355)
                ),
                MessageEndEvent(finish_reason="stop"),
            ],
        ]
    )

    agent = Agent(
        provider,
        AgentConfig(
            model="gpt-4o",
            system=DEFAULT_CODING_SYSTEM_PROMPT,
            parallel_tool_execution=True,
        ),
        tools=tools,
        permission_policy=PermissionPolicy(mode="unrestricted"),
    )
    conversation.prepare(state, "mock", "gpt-4o")

    events = []
    async for ev in agent.run("Fix the failing tests in this repo", state=state):
        conversation.record(ev, state)
        events.append(ev)

    assert isinstance(events[-1], RunCompletedEvent)
    assert events[-1].stop_reason == "completed"
    assert "return a + b" in (repo / "calculator.py").read_text(encoding="utf-8")

    # Verify first test run failed and second test run passed
    tool_results = {
        ev.result.tool_call_id: ev.result
        for ev in events
        if isinstance(ev, ToolExecutionCompletedEvent)
    }
    assert "FAILED" in tool_results["c4"].content
    assert "OK" in tool_results["c6"].content
    assert tool_results["c6"].failed is False

    # Persist & resume from disk in a brand-new AgentState
    saved_ids = store.list_sessions()
    assert len(saved_ids) == 1
    resumed_tree = store.load(saved_ids[0])
    resumed_state = resumed_tree.resume()
    assert len(resumed_state.messages) == len(state.messages)

    provider2 = ScriptedProvider(
        [
            [
                TextDeltaEvent(text="We fixed calculator.py so add(a, b) returns a + b."),
                MessageEndEvent(finish_reason="stop"),
            ]
        ]
    )
    agent2 = Agent(
        provider2,
        AgentConfig(model="gpt-4o"),
        tools=tools,
        permission_policy=PermissionPolicy(mode="read_only"),
    )
    events2 = [
        ev
        async for ev in agent2.run("What did we change?", state=resumed_state)
    ]
    assert isinstance(events2[-1], RunCompletedEvent)
    # Resumed session carries prior turn messages in its request
    assert any(
        "Fix the failing tests" in m.text for m in provider2.requests[0].messages
    )


async def test_e2e_tool_error_recovery_and_read_only_permission_boundary(
    tmp_path: Path,
) -> None:
    """Verify agent recovers from unknown tool + bad args and obeys read_only permissions."""
    repo = make_buggy_python_repo(tmp_path)
    runtime = LocalRuntime(repo)
    tools = register_builtin_tools(ToolRegistry(), runtime)

    provider = ScriptedProvider(
        [
            # Turn 1: Mistyped tool name + invalid args -> harness returns actionable hints
            [
                ToolCallStartEvent(id="e1", name="read_fil"),
                ToolCallDeltaEvent(id="e1", arguments_delta='{"path":"calculator.py"}'),
                ToolCallEndEvent(id="e1"),
                ToolCallStartEvent(id="e2", name="read_file"),
                ToolCallDeltaEvent(id="e2", arguments_delta="{}"),
                ToolCallEndEvent(id="e2"),
                MessageEndEvent(finish_reason="tool_use"),
            ],
            # Turn 2: Model recovers with valid read_file, then attempts forbidden write_file
            [
                ToolCallStartEvent(id="e3", name="read_file"),
                ToolCallDeltaEvent(id="e3", arguments_delta='{"path":"calculator.py"}'),
                ToolCallEndEvent(id="e3"),
                ToolCallStartEvent(id="e4", name="write_file"),
                ToolCallDeltaEvent(
                    id="e4",
                    arguments_delta='{"path":"calculator.py","content":"overwritten"}',
                ),
                ToolCallEndEvent(id="e4"),
                MessageEndEvent(finish_reason="tool_use"),
            ],
            # Turn 3: Final reply acknowledging read-only boundary
            [
                TextDeltaEvent(text="Inspected calculator.py; writes are denied in read_only mode."),
                MessageEndEvent(finish_reason="stop"),
            ],
        ]
    )

    agent = Agent(
        provider,
        AgentConfig(model="gpt-4o"),
        tools=tools,
        permission_policy=PermissionPolicy(mode="read_only"),
    )
    events = [ev async for ev in agent.run("Inspect and edit calculator.py")]
    assert isinstance(events[-1], RunCompletedEvent)

    results = {
        ev.result.tool_call_id: ev.result
        for ev in events
        if isinstance(ev, ToolExecutionCompletedEvent)
    }
    assert "Did you mean: read_file" in results["e1"].content
    assert "Expected fields:" in results["e2"].content
    assert results["e3"].failed is False
    assert "def add" in results["e3"].content
    assert results["e4"].failed is True
    assert "denied" in results["e4"].content.lower()
    # Original file untouched
    assert "BUG: subtracts" in (repo / "calculator.py").read_text(encoding="utf-8")


async def test_e2e_context_compaction_under_tight_window(tmp_path: Path) -> None:
    """Verify long file read triggers automatic compaction on the next turn without losing the task."""
    repo = tmp_path / "big_repo"
    repo.mkdir()
    (repo / "notes.txt").write_text(
        "\n".join(f"line {i}: important diagnostic data value={i}" for i in range(220)),
        encoding="utf-8",
    )

    runtime = LocalRuntime(repo)
    tools = register_builtin_tools(ToolRegistry(), runtime)

    provider = ScriptedProvider(
        [
            [
                ToolCallStartEvent(id="r1", name="read_file"),
                ToolCallDeltaEvent(id="r1", arguments_delta='{"path":"notes.txt"}'),
                ToolCallEndEvent(id="r1"),
                MessageEndEvent(finish_reason="tool_use"),
            ],
            [TextDeltaEvent(text="Read notes."), MessageEndEvent(finish_reason="stop")],
            [TextDeltaEvent(text="Compacted cleanly."), MessageEndEvent(finish_reason="stop")],
        ]
    )

    state = AgentState()
    agent = Agent(
        provider,
        AgentConfig(
            model="local-small",
            context_window=4096,
            max_tokens=256,
            compact_threshold=0.75,
            compact_target=0.50,
        ),
        tools=tools,
        permission_policy=PermissionPolicy(mode="read_only"),
    )

    events1 = [ev async for ev in agent.run("Read notes.txt", state=state)]
    assert isinstance(events1[-1], RunCompletedEvent)

    events2 = [ev async for ev in agent.run("Summarize what we read", state=state)]
    assert isinstance(events2[-1], RunCompletedEvent)
    assert any(isinstance(ev, ContextCompactedEvent) for ev in (*events1, *events2))
    assert state.compacted_count > 0
