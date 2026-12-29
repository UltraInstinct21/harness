from collections.abc import AsyncGenerator

import pytest
from pydantic import ValidationError

from rath_cli.agent import Agent, AgentConfig, AgentState, RunFailedEvent
from rath_cli.cli.sessions import Conversation
from rath_cli.cli.tui import HarnessTUI
from rath_cli.context import (
    ContextBuilder,
    ContextError,
    cost,
    known_context_window,
    project_instructions,
)
from rath_cli.runtime import LocalRuntime
from rath_cli.session import JsonlSessionStore, MessageEntry
from rath_cli.tools import ToolRegistry
from rath_cli.types import (
    Message,
    MessageEndEvent,
    ModelMetadata,
    ModelRequest,
    StreamEvent,
    TextDeltaEvent,
    ToolCallBlock,
    ToolResultBlock,
    ToolSpec,
    Usage,
    UsageEvent,
)
from tests.fixtures.providers import StubProvider


class Provider(StubProvider):
    def __init__(self, answer: str = "Remember constraint A") -> None:
        self.answer = answer
        self.requests: list[ModelRequest] = []

    def metadata(self, model):
        return ModelMetadata(model=model, provider="test", context_window=2000)

    async def stream(self, request: ModelRequest) -> AsyncGenerator[StreamEvent]:
        self.requests.append(request)
        yield TextDeltaEvent(text=self.answer)
        yield UsageEvent(usage=Usage(total_tokens=11))
        yield MessageEndEvent(finish_reason="stop")


def builder(window=1000):
    return ContextBuilder.create(
        AgentConfig(model="test", context_window=window), None, []
    )


def history():
    return [
        Message.user("constraint A " + "x" * 600),
        Message.assistant("decision " + "d" * 600),
        Message.user("next task"),
        Message.assistant("answer"),
    ]


def test_instructions_and_accounting(tmp_path):
    file = tmp_path / "AGENTS.md"
    file.write_text("rules" * 2000)
    instructions = project_instructions(tmp_path)
    assert instructions is not None
    assert instructions.endswith("[truncated]")
    nested = tmp_path / "nested"
    nested.mkdir()
    assert project_instructions(nested) is None
    (nested / "AGENTS.md").symlink_to(file)
    assert project_instructions(nested) is None
    config = AgentConfig(
        model="x",
        system="main",
        project_instructions="local",
        model_windows={"x": 3000},
    )
    b = ContextBuilder.create(
        config, Provider(), [ToolSpec(name="test", description="tool")]
    )
    assert b.window == 2000 and b.reserve == 500
    request = b.request(AgentState(messages=[Message.user("goal")]))
    assert request.system == "main"
    assert request.messages[0].role == "user" and "local" in request.messages[0].text
    assert request.messages[-1].text == "goal"
    assert b.overhead > ContextBuilder.create(config, None, []).overhead
    assert ContextBuilder.create(config, None, []).window == 3000


def test_automatic_compaction_keeps_exchanges_and_history():
    call = Message.assistant(
        [ToolCallBlock(name="read_file", arguments={"path": "x"}, id="c")]
    )
    result = Message.tool_result("c", "HEAD" + "x" * 9000 + "TAIL", is_error=True)
    state = AgentState(messages=history() * 3 + [Message.user("latest"), call, result])
    original = list(state.messages)
    b = builder()
    for _ in range(3):
        before = state.compacted_count
        request = b.request(state)
        assert state.compacted_count > before
        assert b.overhead + sum(map(cost, request.messages)) <= b.budget
        assert request.messages[-2] == call
        tool = request.messages[-1].content[0]
        assert tool.is_error and tool.tool_call_id == "c"
        assert "HEAD" in tool.content and "TAIL" in tool.content
        assert "constraint A" in state.summary
        assert state.messages[: len(original)] == original
        state.messages.extend(history() * 2 + [Message.user("latest"), call, result])


async def test_overflow_before_model_call():
    provider = Provider()
    state = AgentState(messages=history())
    agent = Agent(provider, AgentConfig(model="test", context_window=512))
    events = [e async for e in agent.run("x" * 5000, state=state)]
    assert isinstance(events[-1], RunFailedEvent)
    assert "overflow" in events[-1].error
    assert not provider.requests and not state.summary
    assert state.messages[:-1] == history()


async def test_agent_compaction_record_and_fork(tmp_path):
    store = JsonlSessionStore(tmp_path / "sessions")
    conversation = Conversation(store, tmp_path)
    state = AgentState(messages=history() * 3)
    conversation.prepare(state, "test", "m")
    for message in state.messages:
        conversation._append(MessageEntry(parent_id=conversation.tip, data=message))
    prior = conversation.tip
    provider = Provider()
    async for event in Agent(provider, AgentConfig(model="m", context_window=750)).run(
        "continue", state=state
    ):
        conversation.record(event, state)
    resumed = store.resume(state.session_id)
    assert resumed.summary == state.summary and resumed.summary
    assert resumed.compacted_count == state.compacted_count
    assert resumed.messages == state.messages
    assert not store.resume(state.session_id, prior).summary
    assert len(provider.requests[0].messages) < len(state.messages)
    assert resumed.total_usage.total_tokens == 11


@pytest.mark.parametrize("answer", ["", "x" * 8000])
async def test_failed_summary_retains_context(answer):
    b = builder(4000)
    state = AgentState(messages=history())
    cut, response = await b.model_summary(state, Provider(answer))
    with pytest.raises(ContextError):
        b.apply_summary(state, cut, response)
    assert state.messages == history() and not state.summary


async def test_tui_context_and_llm(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    provider = Provider()
    state = AgentState(messages=history())
    tui = HarnessTUI(
        provider=provider,
        provider_name="test",
        model_id="m",
        runtime=LocalRuntime(tmp_path),
        tools=ToolRegistry(),
        permission_mode="read_only",
        state=state,
    )
    tui._input_buffer.text = "/context"
    tui._submit_input()
    assert "Estimated input" in tui._transcript.text
    tui._input_buffer.text = "/compact llm"
    tui._submit_input()
    assert tui._turn_task is not None
    await tui._turn_task
    assert state.summary == provider.answer and not provider.requests[0].tools
    assert state.total_usage.total_tokens == 11
    state.messages.extend(history())
    tui._input_buffer.text = "/compact"
    tui._submit_input()
    assert state.compacted_count == 6 and len(provider.requests) == 1


def test_known_context_windows_and_no_hardcoded_fallback():
    assert known_context_window("anthropic/claude-sonnet-4-20250514") == 200_000
    assert known_context_window("openai/gpt-4o") == 128_000
    assert known_context_window("google/gemini-2.5-pro") == 1_048_576
    assert known_context_window("custom/unlisted-local-model") is None

    # Unknown model with no override has no hardcoded 32k fallback
    unknown_builder = ContextBuilder.create(
        AgentConfig(model="custom/unlisted-local-model"), None, []
    )
    assert unknown_builder.window is None
    assert unknown_builder.budget is None

    state = AgentState(messages=history() * 5)
    snap = unknown_builder.usage(state)
    assert snap.percent is None
    assert "context window unknown" in unknown_builder.report(state)

    # Auto-compaction does NOT fire on a guessed limit
    assert unknown_builder.compact(state, force=False) is False
    assert state.compacted_count == 0

    # Manual /compact (force=True) still works without a known window
    assert unknown_builder.compact(state, force=True) is True
    assert state.compacted_count > 0


def test_configurable_percentage_thresholds():
    with pytest.raises(ValidationError):
        AgentConfig(model="m", compact_threshold=0.60, compact_target=0.70)

    # Compact at 40% instead of default 85%
    b = ContextBuilder.create(
        AgentConfig(
            model="test",
            context_window=2000,
            max_tokens=200,
            compact_threshold=0.40,
            compact_target=0.20,
        ),
        None,
        [],
    )
    # budget = 1800; 40% = 720 tokens -> history()*2 (~1000 tokens) triggers compaction
    state = AgentState(messages=history() * 2)
    assert b.compact(state) is True
    assert state.compacted_count > 0
    assert "compacts at 40%" in b.report(state)


def test_default_output_reserve_and_qwen4_window():
    assert known_context_window("unsloth/Qwen4-35B-A3B-GGUF:UD-Q8_K_XL") == 262_144
    b32 = ContextBuilder.create(AgentConfig(model="m", context_window=32_768), None, [])
    b64 = ContextBuilder.create(AgentConfig(model="m", context_window=65_536), None, [])
    b200 = ContextBuilder.create(AgentConfig(model="m", context_window=200_000), None, [])
    assert b32.reserve == 8192
    assert b64.reserve == 16_384
    assert b200.reserve == 16_384
    # Reserve is for compaction budgeting; build_request omits max_tokens unless configured.
    assert b64.build_request(AgentState(messages=[Message.user("hi")])).max_tokens is None
    explicit = ContextBuilder.create(
        AgentConfig(model="m", context_window=65_536, max_tokens=4096), None, []
    )
    assert explicit.build_request(AgentState(messages=[Message.user("hi")])).max_tokens == 4096


def test_live_prompt_token_calibration_triggers_compaction():
    # Window 1000 -> reserve 250 -> budget 750 -> threshold 85% = 637.5 tokens.
    # History alone estimates well below 637, but real prompt_tokens reports 700
    # (as happens with token-dense JSON/MIDI/code).
    b = builder(1000)
    state = AgentState(
        messages=[
            Message.user("step 1"),
            Message.assistant("ok 1"),
            Message.user("step 2"),
            Message.assistant("ok 2"),
            Message.user("step 3"),
        ]
    )
    assert b.needs_compaction(state) is False
    state.last_prompt_tokens = 700
    state.last_prompt_msg_count = len(state.messages)
    state.last_prompt_compacted_count = 0

    assert b.needs_compaction(state) is True
    assert b.compact(state) is True
    assert state.compacted_count > 0
    assert state.last_prompt_tokens is None


def test_pinned_original_prompt_and_artifacts_survive_repeated_compactions():
    original_task = (
        "TASK SPEC: Implement foo_bar in /app/solver.py and write proof to /app/out.txt. "
        "CRITICAL CONSTRAINT: never alter /app/readonly.cfg."
    )
    b = ContextBuilder.create(
        AgentConfig(
            model="test",
            context_window=4000,
            max_tokens=1000,
            compact_threshold=0.80,
            compact_target=0.50,
        ),
        None,
        [],
    )
    state = AgentState(
        messages=[
            Message.user(original_task),
            Message.assistant(
                [
                    ToolCallBlock(
                        id="w1",
                        name="write_file",
                        arguments={"path": "/app/solver.py", "content": "print(1)"},
                    )
                ]
            ),
            Message.tool_result("w1", "wrote /app/solver.py"),
        ]
    )

    compactions = 0
    for round_idx in range(25):
        state.messages.append(
            Message.assistant(
                f"Round {round_idx}: analyzing step {round_idx} " + "a" * 350
            )
        )
        state.messages.append(
            Message.user(f"feedback {round_idx} " + "b" * 200)
        )
        if b.needs_compaction(state):
            assert b.compact(state) is True
            compactions += 1
            # Every compaction must free substantial headroom (no thrashing near 80%)
            post = b.usage(state)
            assert post.budget is not None
            assert post.used <= int(post.budget * 0.65)
            # Original task prompt MUST remain verbatim at index 0 of active messages
            req = b.build_request(state)
            assert req.messages[0].text == original_task
            # Artifact trail preserves earlier modified files across all compactions
            assert "/app/solver.py" in state.summary

    assert compactions >= 3


def test_giant_original_prompt_is_bounded_when_pinned():
    giant_prompt = "START_MARKER " + ("z" * 12_000) + " END_MARKER"
    b = ContextBuilder.create(
        AgentConfig(model="test", context_window=4000, max_tokens=1000),
        None,
        [],
    )
    state = AgentState(
        messages=[
            Message.user(giant_prompt),
            Message.assistant("step 1 " + "x" * 1000),
            Message.assistant("step 2 " + "y" * 1000),
            Message.user("finish now"),
        ]
    )
    assert b.compact(state, force=True) is True
    req = b.build_request(state)
    assert "START_MARKER" in req.messages[0].text
    assert "END_MARKER" in req.messages[0].text
    assert "[original prompt truncated]" in req.messages[0].text
    assert b.budget is not None
    assert b.overhead + sum(map(cost, req.messages)) <= b.budget


def test_tier1_observation_masking_frees_headroom_and_protects_recent_tail():
    b = ContextBuilder.create(
        AgentConfig(
            model="test",
            context_window=8_000,
            max_tokens=2_000,
            compact_threshold=0.80,
            compact_target=0.50,
            compact_mode="hybrid",
        ),
        None,
        [],
    )
    # Build 8 turns: 5 bulky early outputs (normal + error + short), plus 2 recent exchanges
    # that must stay protected.
    messages: list[Message] = [Message.user("Fix all failing unit tests.")]
    for i in range(8):
        cid = f"call_{i}"
        messages.append(
            Message.assistant(
                [ToolCallBlock(id=cid, name="shell", arguments={"command": f"cmd {i}"})]
            )
        )
        if i == 0:
            messages.append(Message.tool_result(cid, "FIRST_LINE_OK\n" + "A" * 4000))
        elif i == 1:
            messages.append(
                Message.tool_result(
                    cid, "ERROR_START " + "E" * 4000 + " ERROR_END", is_error=True
                )
            )
        elif i == 2:
            messages.append(Message.tool_result(cid, "short ok"))
        elif i < 6:
            messages.append(Message.tool_result(cid, f"LOG_LINE_{i}\n" + "B" * 4000))
        else:
            messages.append(Message.tool_result(cid, f"RECENT_OUTPUT_{i} " + "R" * 1200))

    state = AgentState(messages=messages)
    assert b.needs_compaction(state) is True
    saved = b.mask_observations(state)
    assert saved > 0
    assert state.compacted_count == 0
    assert state.masked_until > 0
    assert not b.needs_compaction(state)

    active = b.active(state)
    # Original prompt intact
    assert active[0].text == "Fix all failing unit tests."
    # Old large output masked with head preview & tool_call_id preserved
    t0 = active[2].content[0]
    assert isinstance(t0, ToolResultBlock)
    assert t0.tool_call_id == "call_0"
    assert "omitted" in t0.content and "FIRST_LINE_OK" in t0.content
    # Old error output preserves error head/tail clues
    t1 = active[4].content[0]
    assert isinstance(t1, ToolResultBlock)
    assert t1.is_error and "ERROR_START" in t1.content and "ERROR_END" in t1.content
    # Short output never masked
    t2 = active[6].content[0]
    assert isinstance(t2, ToolResultBlock)
    assert t2.content == "short ok"
    # Most recent 2 tool results stay completely unmasked
    last_tool = active[-1].content[0]
    prev_tool = active[-3].content[0]
    assert isinstance(last_tool, ToolResultBlock) and "RECENT_OUTPUT_7" in last_tool.content
    assert isinstance(prev_tool, ToolResultBlock) and "RECENT_OUTPUT_6" in prev_tool.content


async def test_tier1_hysteresis_skips_tiny_savings_and_falls_through_to_tier2():
    b = ContextBuilder.create(
        AgentConfig(
            model="test",
            context_window=2000,
            max_tokens=500,
            compact_threshold=0.80,
            compact_target=0.50,
            compact_mode="hybrid",
        ),
        None,
        [],
    )
    # Pure dialogue (no bulky tool outputs): Tier 1 returns 0 and Tier 2 compacts.
    state = AgentState(messages=history() * 3)
    action = await b.manage_async(state)
    assert action == "compacted"
    assert state.compacted_count > 0


async def test_llm_compaction_mode_falls_back_to_local_on_failure():
    b = ContextBuilder.create(
        AgentConfig(
            model="test",
            context_window=2000,
            max_tokens=500,
            compact_threshold=0.80,
            compact_target=0.50,
            compact_mode="llm",
        ),
        None,
        [],
    )
    # Empty LLM summary triggers fallback to deterministic Tier 2 instead of failing.
    state = AgentState(messages=history() * 3)
    action = await b.manage_async(state, Provider(answer=""))
    assert action == "compacted"
    assert state.compacted_count > 0
    assert state.summary

    # Valid LLM summary succeeds cleanly in llm mode.
    state2 = AgentState(messages=history() * 3)
    action2 = await b.manage_async(
        state2, Provider(answer="## Goal & Constraints\nKeep constraint A.")
    )
    assert action2 == "compacted"
    assert "## Goal & Constraints" in state2.summary
