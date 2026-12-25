"""Minimal monochrome dark-mode TUI with a pinned bottom chat bar."""

import asyncio
import io
import shutil
from collections.abc import Callable, Mapping
from contextlib import AsyncExitStack, aclosing
from pathlib import Path

from prompt_toolkit.application import Application
from prompt_toolkit.buffer import Buffer
from prompt_toolkit.data_structures import Point
from prompt_toolkit.formatted_text import ANSI, AnyFormattedText
from prompt_toolkit.history import FileHistory, History, InMemoryHistory
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.key_binding.key_processor import KeyPressEvent
from prompt_toolkit.layout import (
    BufferControl,
    Dimension,
    Float,
    FloatContainer,
    FormattedTextControl,
    HSplit,
    Layout,
    VSplit,
    Window,
)
from prompt_toolkit.layout.margins import ScrollbarMargin
from prompt_toolkit.layout.menus import CompletionsMenu
from prompt_toolkit.layout.processors import AppendAutoSuggestion
from prompt_toolkit.mouse_events import MouseEvent, MouseEventType
from rich.console import Console

from harness.agent import (
    Agent,
    AgentConfig,
    AgentEvent,
    AgentState,
    AgentTextDeltaEvent,
    ExecutionBudget,
    MessageCompletedEvent,
    RunCancelledEvent,
    RunCompletedEvent,
    RunFailedEvent,
)
from harness.cli.commands import (
    SessionContext,
    SlashAutoSuggest,
    SlashCommandCompleter,
    handle_slash_command,
)
from harness.cli.render import TerminalRenderer, build_markdown, render_to_ansi
from harness.cli.sessions import Conversation
from harness.cli.theme import (
    MONOCHROME_THEME,
    PROMPT_STYLE,
    sanitize_terminal_text,
)
from harness.context import ContextBuilder, ContextError
from harness.permissions import ApprovalOutcome, PermissionMode, PermissionPolicy
from harness.provider import ModelProvider, ProviderError
from harness.runtime import LocalRuntime
from harness.session import SessionError
from harness.session.redaction import redact_text
from harness.tools import ToolRegistry
from harness.types import ToolCallBlock, ToolResultBlock


class _ScrollableControl(FormattedTextControl):
    """FormattedTextControl with cursor-aligned scrolling and mouse-wheel hooks."""

    def __init__(
        self,
        text: Callable[[], AnyFormattedText],
        *,
        get_cursor_position: Callable[[], Point],
        on_scroll: Callable[[int], None],
    ) -> None:
        super().__init__(
            text=text,
            focusable=False,
            get_cursor_position=get_cursor_position,
        )
        self._on_scroll = on_scroll

    def mouse_handler(self, mouse_event: MouseEvent):  # type: ignore[override]
        if mouse_event.event_type == MouseEventType.SCROLL_UP:
            self._on_scroll(-3)
            return None
        if mouse_event.event_type == MouseEventType.SCROLL_DOWN:
            self._on_scroll(3)
            return None
        return NotImplemented


class _PromptHistory(FileHistory):
    def __init__(self, filename: str, secrets: tuple[str, ...]):
        super().__init__(filename)
        self._secrets = secrets

    def store_string(self, string: str) -> None:
        super().store_string(redact_text(string, self._secrets))


def _load_history(secrets: tuple[str, ...]) -> History:
    try:
        return _PromptHistory(str(Path.home() / ".harness_history"), secrets)
    except OSError:
        return InMemoryHistory()


class HarnessTUI:
    """Full-screen monochrome TUI keeping the chat input bar pinned at the bottom."""

    def __init__(
        self,
        *,
        provider: ModelProvider,
        provider_name: str,
        model_id: str,
        runtime: LocalRuntime,
        tools: ToolRegistry,
        permission_mode: PermissionMode,
        system: str | None = None,
        max_turns: int = 10,
        conversation: Conversation | None = None,
        state: AgentState | None = None,
        project: str | None = None,
        context_window: int | None = None,
        max_output_tokens: int | None = None,
        history_secrets: tuple[str, ...] = (),
        provider_factories: Mapping[str, Callable[[], ModelProvider]] | None = None,
    ) -> None:
        self._providers = {provider_name: provider}
        self._provider_factories = provider_factories or {}
        self._stack = AsyncExitStack()
        self._runtime = runtime
        self._system = system
        self._project = project
        self._window = context_window
        self._output = max_output_tokens
        self._max_turns = max_turns

        self._ctx = SessionContext(
            provider_name=provider_name,
            model_id=model_id,
            state=state or AgentState(),
            conversation=conversation,
            context_builder=self._context_builder,
            available_providers=frozenset({provider_name, *self._provider_factories}),
            policy=PermissionPolicy(
                mode=permission_mode,
                approval_handler=self._request_approval,
            ),
            tools=tools,
            approval_handler=self._request_approval,
        )

        self._committed_blocks: list[str] = []
        self._streaming_md: str = ""
        self._cached_ansi: str = ""
        self._cached_line_count: int = 1
        self._auto_scroll: bool = True
        self._scroll_offset: int = 0

        self._storage_failed = False
        self._turn_task: asyncio.Task[None] | None = None
        self._approval_future: asyncio.Future[ApprovalOutcome] | None = None
        self._status_note: str = ""

        self._input_buffer = Buffer(
            history=_load_history(history_secrets),
            completer=SlashCommandCompleter(
                model_candidates=self._ctx.model_candidates
            ),
            auto_suggest=SlashAutoSuggest(model_candidates=self._ctx.model_candidates),
            complete_while_typing=True,
            multiline=True,
        )

        self._app: Application[int] = self._build_application()
        self._seed_welcome()
        if state and conversation and conversation.session_id:
            self._restore_transcript()

    def _restore_transcript(self) -> None:
        self._committed_blocks.clear()
        self._auto_scroll = True
        self._scroll_offset = 0
        renderer, buf = self._capture_renderer()
        renderer.render_info(f"Session {self._ctx.state.session_id}")
        for message in self._ctx.state.messages:
            if message.role == "user":
                renderer.render_user_prompt(message.text)
            elif message.role == "assistant":
                renderer.render_markdown(message.text)
                for block in message.content:
                    if isinstance(block, ToolCallBlock):
                        renderer.render_info(f"▸ {block.name}")
            elif message.role == "tool":
                for result in message.content:
                    if isinstance(result, ToolResultBlock):
                        renderer.render_info(
                            "× tool error" if result.is_error else "✓ tool completed"
                        )
        self._append_ansi(buf.getvalue())

    def _terminal_width(self) -> int:
        try:
            cols = self._app.output.get_size().columns
            if cols > 0:
                return max(40, cols - 2)
        except AttributeError, OSError:
            pass
        return max(40, shutil.get_terminal_size((100, 30)).columns - 2)

    def _capture_renderer(self) -> tuple[TerminalRenderer, io.StringIO]:
        buf = io.StringIO()
        console = Console(
            file=buf,
            theme=MONOCHROME_THEME,
            force_terminal=True,
            color_system="truecolor",
            highlight=False,
            width=self._terminal_width(),
        )
        return (
            TerminalRenderer(
                console=console,
                err_console=console,
                render_markdown_on_complete=True,
            ),
            buf,
        )

    def _rebuild_transcript(self) -> None:
        parts = list(self._committed_blocks)
        if self._streaming_md.strip():
            parts.append(
                "\n"
                + render_to_ansi(
                    build_markdown(self._streaming_md),
                    width=self._terminal_width(),
                )
            )
        self._cached_ansi = "".join(parts)
        self._cached_line_count = max(1, len(self._cached_ansi.splitlines()))
        self._app.invalidate()

    def _append_ansi(self, ansi_chunk: str) -> None:
        if not ansi_chunk:
            return
        self._committed_blocks.append(ansi_chunk)
        self._rebuild_transcript()

    def _seed_welcome(self) -> None:
        renderer, buf = self._capture_renderer()
        renderer.render_info(
            f"workspace: {self._runtime.workspace_root}  ·  type /help for commands"
        )
        self._append_ansi(buf.getvalue())

    def _is_busy(self) -> bool:
        return self._turn_task is not None and not self._turn_task.done()

    def _viewport_height(self, window: Window | None = None) -> int:
        target = window if window is not None else self._transcript_window
        if target.render_info is not None and target.render_info.window_height > 0:
            return target.render_info.window_height
        try:
            rows = self._app.output.get_size().rows
            if rows > 6:
                return rows - 5
        except AttributeError, OSError:
            pass
        return 20

    def _scroll_by(self, delta: int) -> None:
        viewport = self._viewport_height()
        max_scroll = max(0, self._cached_line_count - viewport)
        current = max_scroll if self._auto_scroll else self._scroll_offset
        next_offset = max(0, min(current + delta, max_scroll))
        self._scroll_offset = next_offset
        self._auto_scroll = next_offset >= max_scroll
        self._app.invalidate()

    def _get_vertical_scroll(self, window: Window) -> int:
        viewport = self._viewport_height(window)
        max_scroll = max(0, self._cached_line_count - viewport)
        if self._auto_scroll:
            self._scroll_offset = max_scroll
            return max_scroll
        self._scroll_offset = max(0, min(self._scroll_offset, max_scroll))
        return self._scroll_offset

    def _get_transcript_cursor(self) -> Point:
        # Window._scroll_without_linewrapping always forces the cursor line to
        # stay visible; keeping cursor y aligned with our desired scroll position
        # prevents prompt_toolkit from clamping vertical_scroll back to 0.
        last_line = max(0, self._cached_line_count - 1)
        if self._auto_scroll:
            return Point(x=0, y=last_line)
        return Point(x=0, y=max(0, min(self._scroll_offset, last_line)))

    def _get_header_text(self) -> list[tuple[str, str]]:
        return [
            ("class:header.accent", " harness "),
            ("class:header.muted", " · "),
            ("class:header", f"{self._ctx.provider_name}/{self._ctx.model_id}"),
            ("class:header.muted", " · "),
            ("class:header", self._ctx.policy.mode),
            ("class:header.muted", f" · {self._runtime.workspace_root.name}"),
        ]

    def _get_prompt_prefix(self) -> list[tuple[str, str]]:
        if self._approval_future is not None and not self._approval_future.done():
            return [("class:prompt.approval", " allow [y/s/n] › ")]
        if self._is_busy():
            return [("class:prompt.muted", " … ")]
        return [("class:prompt", " › ")]

    def _get_status_text(self) -> list[tuple[str, str]]:
        usage = self._ctx.state.total_usage
        total_tokens = usage.total_tokens or (
            (usage.prompt_tokens or 0) + (usage.completion_tokens or 0)
        )
        if self._approval_future is not None and not self._approval_future.done():
            activity = "awaiting approval"
        elif self._is_busy():
            activity = "streaming… (Ctrl+C cancel)"
        else:
            activity = "idle"

        parts: list[tuple[str, str]] = [
            ("class:status.accent", f" {activity} "),
            (
                "class:status",
                f" · {total_tokens} tokens · {self._ctx.state.turns} turns",
            ),
        ]
        if not self._auto_scroll:
            parts.append(("class:status.accent", " · [scrolled]"))
        if self._status_note:
            parts.append(("class:status", f" · {self._status_note}"))
        else:
            parts.append(
                (
                    "class:status",
                    " · Enter send · Tab complete · Alt+Enter ↵ · PgUp/Dn scroll · Ctrl+D exit",
                )
            )
        return parts

    async def _request_approval(self, call: ToolCallBlock) -> ApprovalOutcome:
        renderer, buf = self._capture_renderer()
        renderer.render_approval_box(call)
        self._append_ansi(buf.getvalue())

        loop = asyncio.get_running_loop()
        self._approval_future = loop.create_future()
        self._input_buffer.reset()
        self._auto_scroll = True
        self._app.invalidate()
        try:
            return await self._approval_future
        finally:
            self._approval_future = None
            self._app.invalidate()

    def _handle_event(self, event: AgentEvent) -> None:
        match event:
            case AgentTextDeltaEvent(text=delta):
                safe = sanitize_terminal_text(delta)
                if safe:
                    self._streaming_md += safe
                    self._rebuild_transcript()
                return

            case MessageCompletedEvent(message=msg):
                final_text = self._streaming_md or msg.text
                self._streaming_md = ""
                if final_text.strip():
                    self._committed_blocks.append(
                        "\n"
                        + render_to_ansi(
                            build_markdown(final_text),
                            width=self._terminal_width(),
                        )
                    )
                self._rebuild_transcript()
                return

            case RunCompletedEvent() | RunCancelledEvent() | RunFailedEvent():
                if self._streaming_md.strip():
                    self._committed_blocks.append(
                        "\n"
                        + render_to_ansi(
                            build_markdown(self._streaming_md),
                            width=self._terminal_width(),
                        )
                    )
                    self._streaming_md = ""
                renderer, buf = self._capture_renderer()
                renderer.render_event(event)
                self._append_ansi(buf.getvalue())
                return

            case _:
                renderer, buf = self._capture_renderer()
                renderer.render_event(event)
                self._append_ansi(buf.getvalue())

    def _config(self) -> AgentConfig:
        return AgentConfig(
            model=self._ctx.model_id,
            system=self._system,
            project_instructions=self._project,
            context_window=self._window,
            max_tokens=self._output,
            budget=ExecutionBudget(max_turns=self._max_turns),
        )

    def _context_builder(self) -> ContextBuilder:
        return ContextBuilder.create(
            self._config(),
            self._providers.get(self._ctx.provider_name),
            self._ctx.tools.to_specs(),
        )

    def _current_provider(self) -> ModelProvider:
        name = self._ctx.provider_name
        if name not in self._providers:
            provider = self._provider_factories[name]()
            self._stack.push_async_callback(provider.aclose)
            self._providers[name] = provider
        return self._providers[name]

    async def _compact_with_model(self) -> None:
        renderer, buf = self._capture_renderer()
        state = self._ctx.state
        conversation = self._ctx.conversation
        old = state.summary, state.compacted_count
        try:
            provider = self._current_provider()
            builder = self._context_builder()
            cut, response = await builder.model_summary(state, provider)
            if response.usage:
                state.record_usage(response.usage)
                if conversation:
                    conversation.save_usage(response.usage)
            builder.apply_summary(state, cut, response)
            if conversation:
                conversation.save_summary(state)
            renderer.render_info(builder.report(state))
        except (ContextError, ProviderError, SessionError, OSError) as exc:
            state.summary, state.compacted_count = old
            renderer.render_error(str(exc))
        finally:
            self._turn_task = None
            self._append_ansi(buf.getvalue())
            self._app.invalidate()

    async def _run_agent_turn(self, prompt: str) -> None:
        agent = Agent(
            provider=self._current_provider(),
            config=self._config(),
            tools=self._ctx.tools,
            permission_policy=self._ctx.policy,
        )
        try:
            conversation = self._ctx.conversation
            if conversation:
                conversation.prepare(
                    self._ctx.state, self._ctx.provider_name, self._ctx.model_id
                )
            async with aclosing(agent.run(prompt, state=self._ctx.state)) as events:
                async for event in events:
                    if conversation:
                        conversation.record(event, self._ctx.state)
                    self._handle_event(event)
        except (SessionError, OSError) as exc:
            self._streaming_md = ""
            renderer, buf = self._capture_renderer()
            renderer.render_error(
                f"Session write failed: {exc}. Use /resume or /new before continuing."
            )
            self._storage_failed = True
            self._append_ansi(buf.getvalue())
        except asyncio.CancelledError:
            self._streaming_md = ""
            self._rebuild_transcript()
        finally:
            self._turn_task = None
            self._app.invalidate()

    def _submit_input(self) -> None:
        raw = self._input_buffer.text
        self._status_note = ""

        # 1. If waiting for tool approval, resolve the pending Future right from the bar
        if self._approval_future is not None and not self._approval_future.done():
            choice = raw.strip().lower()
            self._input_buffer.reset()
            if choice in ("y", "yes"):
                outcome: ApprovalOutcome = "allow_once"
            elif choice in ("s", "session"):
                outcome = "allow_session"
            else:
                outcome = "deny"
            self._approval_future.set_result(outcome)
            return

        # 2. Ignore submits while a turn is actively running
        if self._is_busy():
            self._status_note = "wait for stream or press Ctrl+C to cancel"
            self._app.invalidate()
            return

        prompt = raw.strip()
        if not prompt:
            return

        self._input_buffer.append_to_history()
        self._input_buffer.reset()
        self._auto_scroll = True

        if prompt.lower() == "/compact llm" and not self._storage_failed:
            self._turn_task = asyncio.create_task(self._compact_with_model())
            self._app.invalidate()
            return

        # 3. Slash commands
        if prompt.startswith("/"):
            renderer, buf = self._capture_renderer()
            renderer.render_user_prompt(prompt)
            previous = self._ctx.state
            keep_going = handle_slash_command(prompt, self._ctx, renderer)
            if previous is not self._ctx.state:
                self._storage_failed = False
                if self._ctx.conversation and self._ctx.conversation.session_id:
                    self._restore_transcript()
                else:
                    self._committed_blocks.clear()
            self._append_ansi(buf.getvalue())
            if not keep_going:
                self._app.exit(result=0)
            return

        if self._storage_failed:
            self._status_note = "storage error · /resume or /new"
            self._app.invalidate()
            return

        # 4. Regular user prompt -> launch async agent turn
        renderer, buf = self._capture_renderer()
        renderer.render_user_prompt(prompt)
        self._append_ansi(buf.getvalue())
        self._turn_task = asyncio.create_task(self._run_agent_turn(prompt))
        self._app.invalidate()

    def _build_key_bindings(self) -> KeyBindings:
        kb = KeyBindings()

        @kb.add("enter")
        def _on_enter(event: KeyPressEvent) -> None:
            buf = self._input_buffer
            if buf.complete_state and buf.complete_state.current_completion:
                buf.apply_completion(buf.complete_state.current_completion)
                return
            self._submit_input()

        @kb.add("tab")
        def _on_tab(event: KeyPressEvent) -> None:
            buf = self._input_buffer
            if buf.complete_state:
                buf.complete_next()
            elif buf.suggestion and buf.suggestion.text:
                buf.insert_text(buf.suggestion.text)
            else:
                buf.start_completion(select_first=True)

        @kb.add("s-tab")
        def _on_shift_tab(event: KeyPressEvent) -> None:
            buf = self._input_buffer
            if buf.complete_state:
                buf.complete_previous()

        @kb.add("right")
        def _on_right(event: KeyPressEvent) -> None:
            buf = self._input_buffer
            if (
                buf.cursor_position == len(buf.text)
                and buf.suggestion is not None
                and buf.suggestion.text
            ):
                buf.insert_text(buf.suggestion.text)
            else:
                buf.cursor_right()

        @kb.add("escape", "enter")
        @kb.add("c-j")
        def _on_newline(event: KeyPressEvent) -> None:
            self._input_buffer.insert_text("\n")

        @kb.add("pageup")
        def _on_page_up(event: KeyPressEvent) -> None:
            self._scroll_by(-10)

        @kb.add("pagedown")
        def _on_page_down(event: KeyPressEvent) -> None:
            self._scroll_by(10)

        @kb.add("s-up")
        @kb.add("c-up")
        def _on_scroll_up(event: KeyPressEvent) -> None:
            self._scroll_by(-3)

        @kb.add("s-down")
        @kb.add("c-down")
        def _on_scroll_down(event: KeyPressEvent) -> None:
            self._scroll_by(3)

        @kb.add("c-c")
        def _on_ctrl_c(event: KeyPressEvent) -> None:
            if self._approval_future is not None and not self._approval_future.done():
                self._approval_future.set_result("deny")
            if self._is_busy() and self._turn_task is not None:
                self._turn_task.cancel()
                return
            if self._input_buffer.text:
                self._input_buffer.reset()
                return
            self._status_note = "press Ctrl+D or /exit to quit"
            self._app.invalidate()

        @kb.add("c-d")
        def _on_ctrl_d(event: KeyPressEvent) -> None:
            if self._approval_future is not None and not self._approval_future.done():
                self._approval_future.set_result("deny")
            if self._is_busy() and self._turn_task is not None:
                self._turn_task.cancel()
            event.app.exit(result=0)

        return kb

    def _build_application(self) -> Application[int]:
        header = Window(
            content=FormattedTextControl(self._get_header_text),
            height=1,
            style="class:header",
        )
        top_divider = Window(height=1, char="─", style="class:divider")

        self._transcript_window = Window(
            content=_ScrollableControl(
                lambda: ANSI(self._cached_ansi),
                get_cursor_position=self._get_transcript_cursor,
                on_scroll=self._scroll_by,
            ),
            get_vertical_scroll=self._get_vertical_scroll,
            right_margins=[ScrollbarMargin(display_arrows=False)],
            wrap_lines=False,
            style="class:transcript",
        )

        input_divider = Window(height=1, char="─", style="class:divider")
        prompt_prefix = Window(
            content=FormattedTextControl(self._get_prompt_prefix),
            dont_extend_width=True,
            style="class:input",
        )
        input_window = Window(
            content=BufferControl(
                buffer=self._input_buffer,
                input_processors=[AppendAutoSuggestion(style="class:auto-suggestion")],
            ),
            height=Dimension(min=1, max=6),
            wrap_lines=True,
            style="class:input",
        )
        chat_bar = VSplit([prompt_prefix, input_window], style="class:input")

        status_bar = Window(
            content=FormattedTextControl(self._get_status_text),
            height=1,
            style="class:status",
        )

        root = FloatContainer(
            content=HSplit(
                [
                    header,
                    top_divider,
                    self._transcript_window,
                    input_divider,
                    chat_bar,
                    status_bar,
                ]
            ),
            floats=[
                Float(
                    xcursor=True,
                    ycursor=True,
                    content=CompletionsMenu(max_height=8, scroll_offset=1),
                )
            ],
        )

        return Application(
            layout=Layout(root, focused_element=input_window),
            key_bindings=self._build_key_bindings(),
            style=PROMPT_STYLE,
            full_screen=True,
            mouse_support=True,
        )

    async def run(self) -> int:
        async with self._stack, self._providers[self._ctx.provider_name]:
            result = await self._app.run_async()
            if self._turn_task is not None and not self._turn_task.done():
                self._turn_task.cancel()
                try:
                    await self._turn_task
                except asyncio.CancelledError:
                    pass
            return result if isinstance(result, int) else 0
