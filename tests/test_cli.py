import io
from collections.abc import AsyncIterator
from pathlib import Path
from types import TracebackType
from typing import Self

import pytest
from prompt_toolkit.buffer import Buffer
from prompt_toolkit.completion import CompleteEvent
from prompt_toolkit.document import Document
from pydantic import TypeAdapter
from rich.console import Console
from typer.testing import CliRunner

from harness.agent import (
    Agent,
    AgentConfig,
    AgentEvent,
    AgentState,
    AgentTextDeltaEvent,
    ExecutionBudget,
    MessageCompletedEvent,
    RunCompletedEvent,
    RunFailedEvent,
    ToolExecutionCompletedEvent,
    ToolExecutionStartedEvent,
)
from harness.cli.app import app, resolve_provider_and_model
from harness.cli.commands import (
    SessionContext,
    SlashAutoSuggest,
    SlashCommandCompleter,
    handle_slash_command,
)
from harness.cli.headless import (
    EXIT_BUDGET,
    EXIT_ERROR,
    EXIT_OK,
    run_headless,
)
from harness.cli.render import TerminalRenderer, build_markdown, render_to_ansi
from harness.cli.theme import MONOCHROME_THEME, sanitize_terminal_text
from harness.cli.tui import HarnessTUI
from harness.permissions import PermissionPolicy
from harness.provider import AuthenticationError
from harness.runtime import LocalRuntime
from harness.tools import ToolRegistry, register_builtin_tools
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


class _ScriptedProvider:
    def __init__(self, turns: list[list[StreamEvent] | Exception]) -> None:
        self._turns = list(turns)

    @property
    def name(self) -> str:
        return "scripted"

    async def stream(self, request: ModelRequest) -> AsyncIterator[StreamEvent]:
        step = self._turns.pop(0)
        if isinstance(step, Exception):
            raise step
        for ev in step:
            yield ev

    async def aclose(self) -> None:
        return None

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        await self.aclose()


def _make_test_renderer() -> tuple[TerminalRenderer, io.StringIO, io.StringIO]:
    out_buf = io.StringIO()
    err_buf = io.StringIO()
    console = Console(
        file=out_buf,
        theme=MONOCHROME_THEME,
        force_terminal=False,
        color_system=None,
        highlight=False,
        width=100,
    )
    err_console = Console(
        file=err_buf,
        theme=MONOCHROME_THEME,
        force_terminal=False,
        color_system=None,
        highlight=False,
        width=100,
    )
    return TerminalRenderer(console=console, err_console=err_console), out_buf, err_buf


def test_sanitize_terminal_text_strips_escape_sequences() -> None:
    dirty = "\x1b[31mRED\x1b[0m\x1b]0;evil-title\x07\x00ok\tline1\r\nline2"
    assert sanitize_terminal_text(dirty) == "REDok\tline1\nline2"


def test_resolve_provider_and_model_modes() -> None:
    # 1. Explicit provider/model when provider key is present
    prov, model, key = resolve_provider_and_model(
        model_arg="anthropic/claude-sonnet-4-20250514",
        provider_arg=None,
        env={"ANTHROPIC_API_KEY": "sk-ant"},
    )
    assert (prov, model, key) == ("anthropic", "claude-sonnet-4-20250514", "sk-ant")

    # 2. OpenRouter slug preserved when only OPENROUTER_API_KEY is present
    prov, model, key = resolve_provider_and_model(
        model_arg="anthropic/claude-3.5-sonnet",
        provider_arg=None,
        env={"OPENROUTER_API_KEY": "sk-or"},
    )
    assert (prov, model, key) == ("openrouter", "anthropic/claude-3.5-sonnet", "sk-or")

    # 3. Explicit --provider overrides prefix parsing
    prov, model, key = resolve_provider_and_model(
        model_arg="openai/gpt-4o-mini",
        provider_arg="openrouter",
        env={"OPENROUTER_API_KEY": "sk-or", "OPENAI_API_KEY": "sk-oai"},
    )
    assert (prov, model, key) == ("openrouter", "openai/gpt-4o-mini", "sk-or")

    # 4. Missing model or missing API key raises ValueError
    with pytest.raises(ValueError, match="No model"):
        resolve_provider_and_model(model_arg=None, provider_arg=None, env={})

    with pytest.raises(ValueError, match="OPENAI_API_KEY"):
        resolve_provider_and_model(
            model_arg="gpt-4o",
            provider_arg="openai",
            env={},
        )


def test_slash_commands(tmp_path: Path) -> None:
    renderer, out_buf, err_buf = _make_test_renderer()
    tools = register_builtin_tools(ToolRegistry(), LocalRuntime(tmp_path))
    ctx = SessionContext(
        provider_name="openrouter",
        model_id="openai/gpt-4o",
        state=AgentState(),
        policy=PermissionPolicy(mode="workspace"),
        tools=tools,
    )

    assert handle_slash_command("/help", ctx, renderer) is True
    assert "/permissions" in out_buf.getvalue()

    assert handle_slash_command("/tools", ctx, renderer) is True
    assert "read_file" in out_buf.getvalue()
    assert "edit_file" in out_buf.getvalue()

    assert handle_slash_command("/model anthropic/claude-3.5-sonnet", ctx, renderer) is True
    assert ctx.model_id == "anthropic/claude-3.5-sonnet"

    assert handle_slash_command("/permissions read_only", ctx, renderer) is True
    assert ctx.policy.mode == "read_only"

    assert handle_slash_command("/permissions invalid_mode", ctx, renderer) is True
    assert "Invalid permission mode" in err_buf.getvalue()

    old_session = ctx.state.session_id
    assert handle_slash_command("/new", ctx, renderer) is True
    assert ctx.state.session_id != old_session

    assert handle_slash_command("/usage", ctx, renderer) is True
    assert "Total tokens" in out_buf.getvalue()

    assert handle_slash_command("/unknown", ctx, renderer) is True
    assert "Unknown command" in err_buf.getvalue()

    assert handle_slash_command("/exit", ctx, renderer) is False


def test_renderer_sanitizes_tool_output_and_renders_diffs() -> None:
    renderer, out_buf, err_buf = _make_test_renderer()
    renderer.render_event(AgentTextDeltaEvent(run_id="r1", turn=1, text="Hello \x1b[31mworld"))
    renderer.render_event(
        ToolExecutionStartedEvent(
            run_id="r1",
            turn=1,
            tool_call=ToolCallBlock(id="c1", name="edit_file", arguments={"path": "a.py"}),
        )
    )
    renderer.render_event(
        ToolExecutionCompletedEvent(
            run_id="r1",
            turn=1,
            tool_name="edit_file",
            result=ToolResultBlock(
                tool_call_id="c1",
                content="Applied 1 replacement(s):\n--- a/a.py\n+++ b/a.py\n@@ -1 +1 @@\n-old\n+new\n",
                is_error=False,
            ),
        )
    )
    renderer.render_event(
        RunCompletedEvent(
            run_id="r1",
            turns=1,
            total_usage=Usage(prompt_tokens=10, completion_tokens=5, total_tokens=15),
        )
    )
    renderer.render_event(RunFailedEvent(run_id="r1", error="\x1b[31mbad\x1b[0m"))

    rendered = out_buf.getvalue()
    assert "\x1b[" not in rendered
    assert "Hello world" in rendered
    assert "edit_file" in rendered
    assert "+new" in rendered
    assert "15 total tokens" in rendered
    assert "\x1b[" not in err_buf.getvalue()
    assert "bad" in err_buf.getvalue()


async def test_headless_text_and_jsonl_modes_and_exit_codes(tmp_path: Path) -> None:
    # 1. Text mode: stdout has only assistant text; stderr gets diagnostics
    provider = _ScriptedProvider(
        [
            [
                ToolCallStartEvent(id="c1", name="shell"),
                ToolCallDeltaEvent(id="c1", arguments_delta='{"command":"echo hi"}'),
                ToolCallEndEvent(id="c1"),
                MessageEndEvent(finish_reason="tool_use"),
            ],
            [
                TextDeltaEvent(text="Done."),
                UsageEvent(usage=Usage(prompt_tokens=10, completion_tokens=3, total_tokens=13)),
                MessageEndEvent(finish_reason="stop"),
            ],
        ]
    )
    tools = register_builtin_tools(ToolRegistry(), LocalRuntime(tmp_path))
    agent = Agent(
        provider,
        AgentConfig(model="m"),
        tools=tools,
        permission_policy=PermissionPolicy(mode="workspace", approval_handler=None),
    )

    out_text = io.StringIO()
    err_text = io.StringIO()
    code = await run_headless(
        agent, "run shell", output_format="text", stdout=out_text, stderr=err_text
    )
    assert code == EXIT_OK
    assert out_text.getvalue() == "Done.\n"
    assert "Permission denied" in err_text.getvalue()

    # 2. JSONL mode: every stdout line validates as AgentEvent
    provider2 = _ScriptedProvider(
        [[TextDeltaEvent(text="Hi"), MessageEndEvent(finish_reason="stop")]]
    )
    out_jsonl = io.StringIO()
    err_jsonl = io.StringIO()
    code2 = await run_headless(
        Agent(provider2, AgentConfig(model="m")),
        "hello",
        output_format="jsonl",
        stdout=out_jsonl,
        stderr=err_jsonl,
    )
    assert code2 == EXIT_OK
    assert err_jsonl.getvalue() == ""
    adapter: TypeAdapter[AgentEvent] = TypeAdapter(AgentEvent)
    parsed = [adapter.validate_json(line) for line in out_jsonl.getvalue().splitlines()]
    assert parsed[0].type == "run_started"
    assert parsed[-1].type == "run_completed"

    # 3. Budget exhaustion -> exit code 2
    provider_budget = _ScriptedProvider(
        [
            [
                ToolCallStartEvent(id="c1", name="read_file"),
                ToolCallDeltaEvent(id="c1", arguments_delta='{"path":"x.txt"}'),
                ToolCallEndEvent(id="c1"),
                MessageEndEvent(finish_reason="tool_use"),
            ]
        ]
    )
    code_budget = await run_headless(
        Agent(
            provider_budget,
            AgentConfig(model="m", budget=ExecutionBudget(max_turns=1)),
            tools=tools,
        ),
        "read",
        output_format="text",
        stdout=io.StringIO(),
        stderr=io.StringIO(),
    )
    assert code_budget == EXIT_BUDGET

    # 4. Fatal error -> exit code 1
    provider_fail = _ScriptedProvider([AuthenticationError("bad key", status_code=401)])
    code_err = await run_headless(
        Agent(provider_fail, AgentConfig(model="m")),
        "hi",
        output_format="text",
        stdout=io.StringIO(),
        stderr=io.StringIO(),
    )
    assert code_err == EXIT_ERROR


def test_typer_cli_help_and_invalid_output_flag() -> None:
    runner = CliRunner()

    help_res = runner.invoke(app, ["--help"])
    assert help_res.exit_code == 0
    assert "--prompt" in help_res.output
    assert "--output" in help_res.output
    assert "--permission-mode" in help_res.output

    bad_res = runner.invoke(app, ["--output", "xml"])
    assert bad_res.exit_code == EXIT_ERROR


def test_slash_completer_and_auto_suggest() -> None:
    completer = SlashCommandCompleter(
        model_candidates=lambda: ["openai/gpt-4o", "anthropic/claude-sonnet-4-20250514"]
    )
    suggester = SlashAutoSuggest(
        model_candidates=lambda: ["openai/gpt-4o", "anthropic/claude-sonnet-4-20250514"]
    )
    ev = CompleteEvent()

    # Completing slash commands
    slash_hits = [c.text for c in completer.get_completions(Document("/p"), ev)]
    assert slash_hits == ["/permissions"]

    # Completing /permissions modes
    perm_all = [c.text for c in completer.get_completions(Document("/permissions "), ev)]
    assert perm_all == ["read_only", "ask", "workspace", "unrestricted"]

    perm_filtered = [
        c.text for c in completer.get_completions(Document("/permissions w"), ev)
    ]
    assert perm_filtered == ["workspace"]

    # Completing /model candidates
    model_hits = [c.text for c in completer.get_completions(Document("/model an"), ev)]
    assert model_hits == ["anthropic/claude-sonnet-4-20250514"]

    # Inline ghost auto-suggestions
    buf = Buffer()
    s1 = suggester.get_suggestion(buf, Document("/per"))
    assert s1 is not None and s1.text == "missions "

    s2 = suggester.get_suggestion(buf, Document("/permissions w"))
    assert s2 is not None and s2.text == "orkspace"

    s3 = suggester.get_suggestion(buf, Document("/model op"))
    assert s3 is not None and s3.text == "enai/gpt-4o"

    # Non-slash input produces no command suggestion
    assert suggester.get_suggestion(buf, Document("hello")) is None


def test_markdown_rendering_is_monochrome_and_sanitized() -> None:
    ansi = render_to_ansi(
        build_markdown("# Title\n\n**Bold** and `code`\n\n```python\nx = 1\n```"),
        width=80,
    )
    plain = sanitize_terminal_text(ansi)
    assert "Title" in plain
    assert "Bold" in plain
    assert "x = 1" in plain
    # Dark charcoal background (#161616 -> 22,22,22), never bright white background
    assert "48;2;22;22;22" in ansi
    assert "48;2;255;255;255" not in ansi


def test_tui_markdown_streaming_and_slash_commands(tmp_path: Path) -> None:
    provider = _ScriptedProvider([])
    runtime = LocalRuntime(tmp_path)
    tools = register_builtin_tools(ToolRegistry(), runtime)
    tui = HarnessTUI(
        provider=provider,
        provider_name="openrouter",
        model_id="openai/gpt-4o",
        runtime=runtime,
        tools=tools,
        permission_mode="workspace",
    )

    # Stream markdown deltas -> live preview updates -> finalized on MessageCompletedEvent
    tui._handle_event(AgentTextDeltaEvent(run_id="r1", turn=1, text="## Summary\n\n- item **1**"))
    assert "Summary" in tui._cached_ansi
    assert "item 1" in sanitize_terminal_text(tui._cached_ansi)

    tui._handle_event(
        MessageCompletedEvent(
            run_id="r1",
            turn=1,
            message=Message.assistant("## Summary\n\n- item **1**"),
            finish_reason="stop",
        )
    )
    assert tui._streaming_md == ""
    assert "Summary" in sanitize_terminal_text(tui._cached_ansi)

    # Slash command via pinned input bar updates permission mode live
    tui._input_buffer.text = "/permissions read_only"
    tui._submit_input()
    assert tui._ctx.policy.mode == "read_only"
    assert tui._input_buffer.text == ""


def test_tui_transcript_auto_scrolls_and_manual_scroll_works(tmp_path: Path) -> None:
    from prompt_toolkit.layout.mouse_handlers import MouseHandlers
    from prompt_toolkit.layout.screen import Screen, WritePosition

    provider = _ScriptedProvider([])
    runtime = LocalRuntime(tmp_path)
    tools = register_builtin_tools(ToolRegistry(), runtime)
    tui = HarnessTUI(
        provider=provider,
        provider_name="openrouter",
        model_id="openai/gpt-4o",
        runtime=runtime,
        tools=tools,
        permission_mode="workspace",
    )

    # Add 60 separate Markdown list lines (> 15-row viewport)
    long_reply = "\n".join(f"- line-{i}" for i in range(60))
    tui._handle_event(
        MessageCompletedEvent(
            run_id="r1",
            turn=1,
            message=Message.assistant(long_reply),
            finish_reason="stop",
        )
    )

    def render_window(height: int = 15, width: int = 80) -> Screen:
        screen = Screen(default_char=None)
        tui._transcript_window.write_to_screen(
            screen=screen,
            mouse_handlers=MouseHandlers(),
            write_position=WritePosition(xpos=0, ypos=0, width=width, height=height),
            parent_style="",
            erase_bg=False,
            z_index=None,
        )
        return screen

    # 1. Auto-scroll pins viewport to the bottom (latest content visible)
    screen_bottom = render_window(height=15)
    assert tui._transcript_window.vertical_scroll > 0
    visible_bottom = "\n".join(
        "".join(screen_bottom.data_buffer[y][x].char for x in range(80))
        for y in range(15)
    )
    assert "line-59" in visible_bottom

    # 2. Scrolling up actually moves vertical_scroll upward and stays there
    bottom_scroll = tui._transcript_window.vertical_scroll
    tui._scroll_by(-20)
    render_window(height=15)
    assert tui._auto_scroll is False
    assert tui._transcript_window.vertical_scroll == bottom_scroll - 20

    # 3. Scrolling back down to bottom re-enables auto-scroll
    tui._scroll_by(500)
    render_window(height=15)
    assert tui._auto_scroll is True
    assert tui._transcript_window.vertical_scroll == bottom_scroll


def test_core_library_has_no_ui_dependencies() -> None:
    """Enforce library-first principle: core modules never import typer/rich/prompt_toolkit."""
    src_root = Path(__file__).resolve().parents[1] / "src" / "harness"
    forbidden = ("import typer", "from typer", "import rich", "from rich", "prompt_toolkit")
    for py_file in src_root.rglob("*.py"):
        if "cli" in py_file.relative_to(src_root).parts:
            continue
        source = py_file.read_text(encoding="utf-8")
        for needle in forbidden:
            assert needle not in source, f"UI dependency {needle!r} leaked into {py_file}"
