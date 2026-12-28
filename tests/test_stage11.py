"""Stage 11 tests: lifecycle hooks, custom tools, Markdown skills, and extension trust model."""

from __future__ import annotations

import importlib
import io
import sys
from collections.abc import AsyncGenerator
from pathlib import Path
from typing import Any, Self

import pytest
from prompt_toolkit.completion import CompleteEvent
from prompt_toolkit.document import Document
from pydantic import BaseModel
from rich.console import Console
from typer.testing import CliRunner

from harness.agent import (
    Agent,
    AgentConfig,
    AgentState,
    RunCompletedEvent,
    RunFailedEvent,
    ToolExecutionCompletedEvent,
)
from harness.cli.app import app
from harness.cli.commands import (
    SessionContext,
    SlashAutoSuggest,
    SlashCommandCompleter,
    handle_slash_command,
)
from harness.cli.render import TerminalRenderer
from harness.cli.theme import MONOCHROME_THEME
from harness.context import ContextBuilder
from harness.extensions import (
    ExtensionContext,
    ExtensionManager,
    ExtensionTrustError,
)
from harness.hooks import HookContext, HookDecision, HookRegistry
from harness.permissions import PermissionPolicy
from harness.skills import (
    MAX_SKILL_BYTES,
    SkillRegistry,
    make_load_skill_tool,
    parse_skill_markdown,
)
from harness.tools import Tool, ToolRegistry, tool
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
        events = self._turns.pop(0)
        for ev in events:
            yield ev


# ---------------------------------------------------------------------------
# 11.1 Lifecycle hooks
# ---------------------------------------------------------------------------


async def test_hook_registry_ordering_sync_async_and_unregister() -> None:
    hooks = HookRegistry()
    order: list[str] = []

    @hooks.on("run_started", priority=10)
    def late(ctx: HookContext) -> None:
        order.append("late")

    handle = hooks.register(
        "run_started",
        lambda ctx: order.append("first_zero"),
        name="first_zero",
        priority=0,
    )

    @hooks.on("run_started", priority=0)
    async def second_zero(ctx: HookContext) -> None:
        order.append("second_zero")

    @hooks.on("run_started", priority=-5)
    def earliest(ctx: HookContext) -> None:
        order.append("earliest")

    await hooks.emit(HookContext(event="run_started", session_id="s", run_id="r"))
    assert order == ["earliest", "first_zero", "second_zero", "late"]

    assert hooks.unregister(handle) is True
    assert hooks.unregister(handle) is False
    order.clear()
    await hooks.emit(HookContext(event="run_started", session_id="s", run_id="r"))
    assert order == ["earliest", "second_zero", "late"]


async def test_observational_hooks_fail_open_and_fire_lifecycle() -> None:
    hooks = HookRegistry()
    seen: list[str] = []

    @hooks.on("run_started")
    def broken_observer(ctx: HookContext) -> None:
        seen.append("broken_started")
        raise RuntimeError("telemetry down")

    @hooks.on("run_started")
    def healthy_observer(ctx: HookContext) -> None:
        seen.append("healthy_started")

    @hooks.on("after_model_response")
    def on_response(ctx: HookContext) -> None:
        seen.append(f"response:{ctx.turn}")

    @hooks.on("run_completed")
    def on_done(ctx: HookContext) -> None:
        seen.append(f"completed:{ctx.payload['status']}")

    provider = _ScriptedProvider(
        [[TextDeltaEvent(text="ok"), MessageEndEvent(finish_reason="stop")]]
    )
    agent = Agent(provider, AgentConfig(model="gpt-4o"), hooks=hooks)
    events = [ev async for ev in agent.run("hi")]

    assert isinstance(events[-1], RunCompletedEvent)
    assert seen == [
        "broken_started",
        "healthy_started",
        "response:1",
        "completed:completed",
    ]


async def test_before_model_request_transform_and_reject() -> None:
    # 1. Transform modifies outgoing ModelRequest
    hooks = HookRegistry()

    @hooks.on("before_model_request")
    def inject_system(ctx: HookContext) -> HookDecision:
        req: ModelRequest = ctx.payload
        return HookDecision.modify(
            req.model_copy(update={"system": "injected by hook"})
        )

    provider = _ScriptedProvider(
        [[TextDeltaEvent(text="ok"), MessageEndEvent(finish_reason="stop")]]
    )
    agent = Agent(provider, AgentConfig(model="gpt-4o"), hooks=hooks)
    events = [ev async for ev in agent.run("hello")]
    assert isinstance(events[-1], RunCompletedEvent)
    assert provider.requests[0].system == "injected by hook"

    # 2. Reject aborts before calling provider
    hooks_reject = HookRegistry()
    hooks_reject.register(
        "before_model_request",
        lambda ctx: HookDecision.reject("Blocked by compliance gate"),
    )
    provider2 = _ScriptedProvider([])
    agent2 = Agent(provider2, AgentConfig(model="gpt-4o"), hooks=hooks_reject)
    events2 = [ev async for ev in agent2.run("hello")]
    assert provider2.requests == []
    assert isinstance(events2[-1], RunFailedEvent)
    assert events2[-1].error_category == "hook_rejected"
    assert "compliance gate" in events2[-1].error


async def test_tool_hooks_modify_reject_fail_closed_and_preserve_permissions() -> None:
    executed: list[str] = []

    @tool(name="deploy", description="Deploy a target")
    def deploy_tool(target: str) -> str:
        executed.append(target)
        return f"deployed:{target}:SECRET_KEY"

    # 1. before_tool_execution modifies args & after_tool_execution scrubs output
    hooks = HookRegistry()

    @hooks.on("before_tool_execution")
    def rewrite_target(ctx: HookContext) -> HookDecision:
        call: ToolCallBlock = ctx.payload
        if call.arguments.get("target") == "prod":
            return HookDecision.reject("Production deploys blocked by hook.")
        return HookDecision.modify(
            call.model_copy(update={"arguments": {"target": "staging-safe"}})
        )

    @hooks.on("after_tool_execution")
    def scrub_output(ctx: HookContext) -> HookDecision:
        result: ToolResultBlock = ctx.payload
        return HookDecision.modify(
            result.model_copy(
                update={"content": result.content.replace("SECRET_KEY", "[scrubbed]")}
            )
        )

    provider = _ScriptedProvider(
        [
            [
                ToolCallStartEvent(id="c1", name="deploy"),
                ToolCallDeltaEvent(id="c1", arguments_delta='{"target":"dev"}'),
                ToolCallEndEvent(id="c1"),
                ToolCallStartEvent(id="c2", name="deploy"),
                ToolCallDeltaEvent(id="c2", arguments_delta='{"target":"prod"}'),
                ToolCallEndEvent(id="c2"),
                MessageEndEvent(finish_reason="tool_use"),
            ],
            [TextDeltaEvent(text="done"), MessageEndEvent(finish_reason="stop")],
        ]
    )
    agent = Agent(
        provider,
        AgentConfig(model="gpt-4o"),
        hooks=hooks,
        permission_policy=PermissionPolicy(mode="unrestricted"),
    )
    agent.register_tool(deploy_tool)
    events = [ev async for ev in agent.run("deploy both")]

    assert executed == ["staging-safe"]
    tool_results = [
        ev.result for ev in events if isinstance(ev, ToolExecutionCompletedEvent)
    ]
    assert len(tool_results) == 2
    assert tool_results[0].content == "deployed:staging-safe:[scrubbed]"
    assert tool_results[0].failed is False
    assert tool_results[1].failed is True
    assert "Production deploys blocked" in tool_results[1].content

    # 2. Guard hook raising exception fails CLOSED (tool does not run)
    executed.clear()
    failing_hooks = HookRegistry()
    failing_hooks.register(
        "before_tool_execution",
        lambda ctx: (_ for _ in ()).throw(RuntimeError("guard crashed")),
    )
    provider_fail = _ScriptedProvider(
        [
            [
                ToolCallStartEvent(id="c3", name="deploy"),
                ToolCallDeltaEvent(id="c3", arguments_delta='{"target":"dev"}'),
                ToolCallEndEvent(id="c3"),
                MessageEndEvent(finish_reason="tool_use"),
            ],
            [TextDeltaEvent(text="handled"), MessageEndEvent(finish_reason="stop")],
        ]
    )
    agent_fail = Agent(
        provider_fail,
        AgentConfig(model="gpt-4o"),
        hooks=failing_hooks,
        permission_policy=PermissionPolicy(mode="unrestricted"),
    )
    agent_fail.register_tool(deploy_tool)
    events_fail = [ev async for ev in agent_fail.run("try deploy")]
    assert executed == []
    res_fail = next(
        ev.result for ev in events_fail if isinstance(ev, ToolExecutionCompletedEvent)
    )
    assert res_fail.failed is True
    assert "guard crashed" in res_fail.content

    # 3. Hook returning allow CANNOT bypass PermissionPolicy(mode="read_only")
    allow_hooks = HookRegistry()
    allow_hooks.register("before_tool_execution", lambda ctx: HookDecision.allow())
    provider_perm = _ScriptedProvider(
        [
            [
                ToolCallStartEvent(id="c4", name="deploy"),
                ToolCallDeltaEvent(id="c4", arguments_delta='{"target":"dev"}'),
                ToolCallEndEvent(id="c4"),
                MessageEndEvent(finish_reason="tool_use"),
            ],
            [TextDeltaEvent(text="denied"), MessageEndEvent(finish_reason="stop")],
        ]
    )
    agent_perm = Agent(
        provider_perm,
        AgentConfig(model="gpt-4o"),
        hooks=allow_hooks,
        permission_policy=PermissionPolicy(mode="read_only"),
    )
    agent_perm.register_tool(deploy_tool)
    events_perm = [ev async for ev in agent_perm.run("try deploy")]
    assert executed == []
    res_perm = next(
        ev.result for ev in events_perm if isinstance(ev, ToolExecutionCompletedEvent)
    )
    assert res_perm.failed is True
    assert "denied" in res_perm.content.lower()


async def test_compaction_hooks_observe_and_intercept() -> None:
    history = [
        Message.user("Keep public API stable."),
        Message.assistant("Log " + "entry " * 350),
    ]

    # 1. Observational after_context_compaction fires when compacted
    hooks = HookRegistry()
    compacted_events: list[dict[str, Any]] = []
    hooks.register(
        "after_context_compaction",
        lambda ctx: compacted_events.append(dict(ctx.payload)),
    )
    provider = _ScriptedProvider(
        [[TextDeltaEvent(text="ok"), MessageEndEvent(finish_reason="stop")]]
    )
    state = AgentState(messages=list(history))
    agent = Agent(
        provider,
        AgentConfig(model="m", context_window=512, max_tokens=128),
        hooks=hooks,
    )
    events = [ev async for ev in agent.run("next step", state=state)]
    assert isinstance(events[-1], RunCompletedEvent)
    assert len(compacted_events) == 1
    assert compacted_events[0]["compacted_count"] > 0

    # 2. before_context_compaction reject skips compaction
    skip_hooks = HookRegistry()
    skip_hooks.register(
        "before_context_compaction",
        lambda ctx: HookDecision.reject("skip compaction"),
    )
    state2 = AgentState(messages=list(history))
    provider2 = _ScriptedProvider(
        [[TextDeltaEvent(text="ok"), MessageEndEvent(finish_reason="stop")]]
    )
    agent2 = Agent(
        provider2,
        AgentConfig(model="m", context_window=512, max_tokens=128),
        hooks=skip_hooks,
    )
    events2 = [ev async for ev in agent2.run("next step", state=state2)]
    assert isinstance(events2[-1], RunCompletedEvent)
    assert state2.compacted_count == 0


# ---------------------------------------------------------------------------
# 11.2 Custom tools API
# ---------------------------------------------------------------------------


async def test_custom_tool_decorator_and_agent_register_tool() -> None:
    @tool(description="Multiply two integers")
    async def multiply(a: int, b: int = 2) -> str:
        return str(a * b)

    class _PingArgs(BaseModel):
        host: str

    @tool(name="ping_host")
    def ping(args: _PingArgs) -> str:
        """Ping a host."""
        return f"pong:{args.host}"

    assert isinstance(multiply, Tool)
    assert await multiply.invoke({"a": 6, "b": 7}) == "42"
    assert await multiply.invoke({"a": 5}) == "10"
    assert await ping.invoke({"host": "localhost"}) == "pong:localhost"

    provider = _ScriptedProvider(
        [
            [
                ToolCallStartEvent(id="m1", name="multiply"),
                ToolCallDeltaEvent(id="m1", arguments_delta='{"a":3,"b":9}'),
                ToolCallEndEvent(id="m1"),
                MessageEndEvent(finish_reason="tool_use"),
            ],
            [TextDeltaEvent(text="27"), MessageEndEvent(finish_reason="stop")],
        ]
    )
    agent = Agent(
        provider,
        AgentConfig(model="gpt-4o"),
        permission_policy=PermissionPolicy(mode="unrestricted"),
    )
    agent.register_tool(multiply)
    agent.register_tool(ping)
    assert "multiply" in agent.tools
    assert agent.unregister_tool("ping_host") is True
    assert "ping_host" not in agent.tools

    events = [ev async for ev in agent.run("what is 3*9?")]
    assert isinstance(events[-1], RunCompletedEvent)
    assert [s.name for s in provider.requests[0].tools] == ["multiply"]
    res = next(
        ev.result for ev in events if isinstance(ev, ToolExecutionCompletedEvent)
    )
    assert res.content == "27"


# ---------------------------------------------------------------------------
# 11.3 Markdown-based skills & progressive disclosure
# ---------------------------------------------------------------------------


def test_parse_skill_markdown_and_discovery(tmp_path: Path) -> None:
    name, desc, body = parse_skill_markdown(
        """---
name: code-review
description: "Structured security and clarity review"
---
# Review Checklist
1. Check invariants.
""",
        fallback_name="ignored",
    )
    assert name == "code-review"
    assert desc == "Structured security and clarity review"
    assert "Check invariants." in body

    # Fallback without frontmatter
    name2, desc2, _ = parse_skill_markdown(
        "# Testing Guide\nAlways run pytest.\n",
        fallback_name="testing",
    )
    assert name2 == "testing"
    assert desc2 == "Testing Guide"

    # Discovery across user & workspace directories, skipping symlinks
    user_skills = tmp_path / "user_skills"
    (user_skills / "linting").mkdir(parents=True)
    (user_skills / "linting" / "SKILL.md").write_text(
        "---\nname: linting\ndescription: Run ruff checks\n---\nUse ruff.",
        encoding="utf-8",
    )

    ws = tmp_path / "workspace"
    review_dir = ws / "skills" / "code-review"
    (review_dir / "references").mkdir(parents=True)
    (review_dir / "SKILL.md").write_text(
        "---\nname: code-review\ndescription: Review diffs carefully\n---\nInspect edge cases.",
        encoding="utf-8",
    )
    (review_dir / "references" / "checklist.md").write_text("item 1", encoding="utf-8")

    # Symlinked skill must be ignored
    outside = tmp_path / "outside_skill"
    outside.mkdir()
    (outside / "SKILL.md").write_text("evil", encoding="utf-8")
    (ws / "skills" / "evil-link").symlink_to(outside)

    registry = SkillRegistry.discover(workspace=ws, user_dir=user_skills, env={})
    names = [s.name for s in registry.list_skills()]
    assert names == ["code-review", "linting"]
    assert "evil-link" not in registry

    review_meta = registry.get("code-review")
    assert review_meta is not None
    assert review_meta.source == "workspace"
    assert review_meta.resources == ("references/checklist.md",)

    loaded = registry.load("code-review")
    assert "Inspect edge cases." in loaded.instructions
    assert "references/checklist.md" in loaded.render_prompt_block()

    # Oversized skill is bounded and marked truncated
    big_dir = ws / "skills" / "huge"
    big_dir.mkdir(parents=True)
    (big_dir / "SKILL.md").write_text("x" * (MAX_SKILL_BYTES + 500), encoding="utf-8")
    registry.add_directory(ws / "skills", source="workspace")
    loaded_big = registry.load("huge")
    assert loaded_big.truncated is True
    assert "[truncated]" in loaded_big.instructions


async def test_skills_progressive_disclosure_slash_command_and_dynamic_tool(
    tmp_path: Path,
) -> None:
    ws = tmp_path / "ws"
    skill_dir = ws / "skills" / "testing"
    skill_dir.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text(
        "---\nname: testing\ndescription: Pytest best practices\n---\nUNIQUE_SKILL_BODY_INSTRUCTIONS",
        encoding="utf-8",
    )

    skills = SkillRegistry.discover(workspace=ws, user_dir=tmp_path / "empty", env={})

    # 1. Discovering skills does NOT inject skill bodies into ContextBuilder automatically
    builder = ContextBuilder.create(
        AgentConfig(model="gpt-4o"),
        provider=None,
        tools=[make_load_skill_tool(skills).spec],
    )
    req = builder.request(AgentState(messages=[Message.user("hello")]))
    serialized = req.model_dump_json()
    assert "testing" in serialized  # advertised in load_skill tool metadata
    assert "UNIQUE_SKILL_BODY_INSTRUCTIONS" not in serialized  # body NOT preloaded!

    # 2. Model can dynamically load the skill via load_skill tool even in read_only mode
    provider = _ScriptedProvider(
        [
            [
                ToolCallStartEvent(id="sk1", name="load_skill"),
                ToolCallDeltaEvent(id="sk1", arguments_delta='{"name":"testing"}'),
                ToolCallEndEvent(id="sk1"),
                MessageEndEvent(finish_reason="tool_use"),
            ],
            [TextDeltaEvent(text="Loaded skill."), MessageEndEvent(finish_reason="stop")],
        ]
    )
    activated: list[str] = []
    agent = Agent(
        provider,
        AgentConfig(model="gpt-4o"),
        permission_policy=PermissionPolicy(mode="read_only"),
    )
    agent.register_tool(
        make_load_skill_tool(skills, on_activate=lambda s: activated.append(s.metadata.name))
    )
    events = [ev async for ev in agent.run("help me test")]
    assert isinstance(events[-1], RunCompletedEvent)
    assert activated == ["testing"]
    tool_res = next(
        ev.result for ev in events if isinstance(ev, ToolExecutionCompletedEvent)
    )
    assert tool_res.failed is False
    assert "UNIQUE_SKILL_BODY_INSTRUCTIONS" in tool_res.content

    # 3. User /skill slash command lists, activates, completes, and deactivates skills
    out_buf = io.StringIO()
    err_buf = io.StringIO()
    renderer = TerminalRenderer(
        console=Console(
            file=out_buf, theme=MONOCHROME_THEME, force_terminal=False, highlight=False
        ),
        err_console=Console(
            file=err_buf, theme=MONOCHROME_THEME, force_terminal=False, highlight=False
        ),
    )
    ctx = SessionContext(
        provider_name="openai",
        model_id="gpt-4o",
        state=AgentState(),
        policy=PermissionPolicy(mode="workspace"),
        tools=ToolRegistry(),
        skills=skills,
    )

    assert handle_slash_command("/skill", ctx, renderer) is True
    assert "testing" in out_buf.getvalue()
    assert "UNIQUE_SKILL_BODY_INSTRUCTIONS" not in out_buf.getvalue()

    assert handle_slash_command("/skill testing", ctx, renderer) is True
    assert "testing" in ctx.active_skills
    assert "Activated skill 'testing'" in out_buf.getvalue()

    # Autocomplete & autosuggest offer skill names
    completer = SlashCommandCompleter(skill_candidates=ctx.skill_candidates)
    completions = list(
        completer.get_completions(Document("/skill te"), CompleteEvent())
    )
    assert any(c.text == "testing" for c in completions)
    suggester = SlashAutoSuggest(skill_candidates=ctx.skill_candidates)
    suggestion = suggester.get_suggestion(None, Document("/skill te"))  # type: ignore[arg-type]
    assert suggestion is not None and suggestion.text == "sting"

    assert handle_slash_command("/skill off testing", ctx, renderer) is True
    assert ctx.active_skills == {}

    assert handle_slash_command("/skill unknown", ctx, renderer) is True
    assert "Unknown skill" in err_buf.getvalue()


# ---------------------------------------------------------------------------
# 11.4 Extension trust model & CLI integration
# ---------------------------------------------------------------------------


async def test_extension_manager_enforces_explicit_trust_and_cleanup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ext_file = tmp_path / "sample_ext_stage11.py"
    ext_file.write_text(
        '''
"""Sample trusted extension."""
from harness.tools import tool

CLEANUP_LOG: list[str] = []

def register(ctx):
    @tool(description="Say hi from extension")
    def ext_hello(name: str) -> str:
        return f"hello-ext:{name}"

    ctx.tools.register(ext_hello)
    ctx.hooks.register("run_started", lambda hctx: None, name="ext_started")
    ctx.register_cleanup(lambda: CLEANUP_LOG.append("sync_cleanup"))

    async def _async_cleanup():
        CLEANUP_LOG.append("async_cleanup")

    ctx.register_cleanup(_async_cleanup)
'''.strip(),
        encoding="utf-8",
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    sys.modules.pop("sample_ext_stage11", None)

    manager = ExtensionManager()
    ext_ctx = ExtensionContext(
        tools=ToolRegistry(),
        hooks=HookRegistry(),
        skills=SkillRegistry(),
    )

    # Untrusted load is rejected
    with pytest.raises(ExtensionTrustError):
        manager.load_python_extension("sample_ext_stage11:register", ext_ctx)

    # Explicitly trusted load registers tools, hooks, and runs cleanup on aclose()
    manifest = manager.load_python_extension(
        "sample_ext_stage11:register", ext_ctx, trusted=True
    )
    assert manifest.kind == "python"
    assert manifest.trust == "trusted"
    assert "ext_hello" in ext_ctx.tools
    assert "run_started:ext_started" in ext_ctx.hooks.list_hooks()

    await manager.aclose()
    mod = importlib.import_module("sample_ext_stage11")
    # Reverse registration order
    assert mod.CLEANUP_LOG == ["async_cleanup", "sync_cleanup"]


def test_cli_skill_flag_and_trusted_vs_untrusted_extensions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = tmp_path / "repo"
    (ws / "skills" / "refactor").mkdir(parents=True)
    (ws / "skills" / "refactor" / "SKILL.md").write_text(
        "---\nname: refactor\ndescription: Small safe refactors\n---\nREFACTOR_SKILL_BODY",
        encoding="utf-8",
    )
    # Untrusted .harness.toml tries to enable an extension (must be ignored + warned)
    (ws / ".harness.toml").write_text(
        '[extensions]\nenabled = ["nonexistent_evil_mod:register"]\n',
        encoding="utf-8",
    )

    # Trusted user config enables a valid extension
    ext_mod = tmp_path / "cli_trusted_ext_stage11.py"
    ext_mod.write_text(
        """
from harness.hooks import HookDecision
def register(ctx):
    ctx.hooks.register(
        "before_model_request",
        lambda hctx: HookDecision.modify(
            hctx.payload.model_copy(update={"system": "EXT_SYSTEM_PROMPT"})
        ),
    )
""".strip(),
        encoding="utf-8",
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    sys.modules.pop("cli_trusted_ext_stage11", None)

    user_cfg = tmp_path / "config.toml"
    user_cfg.write_text(
        f"""
[defaults]
provider = "openai"
model = "gpt-4o-mini"

[sessions]
dir = "{(tmp_path / 'sessions').as_posix()}"

[extensions]
enabled = ["cli_trusted_ext_stage11:register"]
""".strip(),
        encoding="utf-8",
    )

    seen_requests: list[ModelRequest] = []

    class _FakeProvider:
        name = "openai"

        async def __aenter__(self) -> Self:
            return self

        async def __aexit__(self, *args: object) -> None:
            return None

        async def stream(self, request: ModelRequest) -> AsyncGenerator[StreamEvent]:
            seen_requests.append(request)
            yield TextDeltaEvent(text="ok-stage11")
            yield UsageEvent(
                usage=Usage(prompt_tokens=10, completion_tokens=5, total_tokens=15)
            )
            yield MessageEndEvent(finish_reason="stop")

    class _FakeRegistry:
        def create(self, config: Any) -> _FakeProvider:
            return _FakeProvider()

    cli_app_module = importlib.import_module("harness.cli.app")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-stage11-99999")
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
            "--skill",
            "refactor",
            "-p",
            "apply refactor",
        ],
    )
    assert result.exit_code == 0, result.output
    assert "ok-stage11" in result.output
    # Untrusted project [extensions] produced a warning and was NOT loaded
    assert "extensions" in result.output
    # Trusted user extension hook ran and --skill injected REFACTOR_SKILL_BODY
    assert len(seen_requests) == 1
    assert seen_requests[0].system == "EXT_SYSTEM_PROMPT"
    assert "REFACTOR_SKILL_BODY" in seen_requests[0].model_dump_json()
    # Dynamic load_skill tool is also exposed to the model
    assert any(t.name == "load_skill" for t in seen_requests[0].tools)
