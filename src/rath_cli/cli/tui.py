"""Minimal monochrome dark-mode TUI with a pinned bottom chat bar."""

from __future__ import annotations

import asyncio
import os
import re
import shlex
import shutil
from collections.abc import Callable, Coroutine, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import AsyncExitStack, aclosing
from pathlib import Path
from typing import Any, Literal, cast

import httpx
from prompt_toolkit.application import Application
from prompt_toolkit.buffer import Buffer
from prompt_toolkit.data_structures import Point
from prompt_toolkit.document import Document
from prompt_toolkit.filters import Condition
from prompt_toolkit.formatted_text import StyleAndTextTuples
from prompt_toolkit.history import FileHistory, History, InMemoryHistory
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.key_binding.key_processor import KeyPressEvent
from prompt_toolkit.layout import (
    BufferControl,
    ConditionalContainer,
    Dimension,
    DynamicContainer,
    Float,
    FloatContainer,
    FormattedTextControl,
    HSplit,
    Layout,
    VSplit,
    Window,
)
from prompt_toolkit.layout.menus import CompletionsMenu
from prompt_toolkit.layout.processors import AppendAutoSuggestion
from pydantic import ValidationError
from rich.text import Text

from rath_cli.agent import (
    Agent,
    AgentConfig,
    AgentEvent,
    AgentState,
    AgentTextDeltaEvent,
    ContextCompactedEvent,
    ExecutionBudget,
    MessageCompletedEvent,
    RetryScheduledEvent,
    RunCancelledEvent,
    RunCompletedEvent,
    RunFailedEvent,
    RunStartedEvent,
    ToolExecutionCompletedEvent,
    ToolExecutionStartedEvent,
    TurnStartedEvent,
    UsageUpdatedEvent,
    build_session_system_prompt,
)
from rath_cli.auth import (
    KEYLESS_PROVIDERS,
    PROVIDER_API_KEY_ENV,
    AuthStore,
    default_auth_path,
    mask_secret,
    resolve_api_key,
)
from rath_cli.cli.commands import (
    COMMAND_DESCRIPTIONS,
    PERMISSION_MODE_DESCRIPTIONS,
    SessionContext,
    SlashAutoSuggest,
    SlashCommandCompleter,
    handle_slash_command,
)
from rath_cli.cli.review import (
    Review,
    ReviewControl,
    approval_review,
    recorded_changes,
    workspace_changes,
)
from rath_cli.cli.sessions import Conversation
from rath_cli.cli.theme import PROMPT_STYLE, sanitize_terminal_text
from rath_cli.cli.tui_clipboard import copy_to_clipboard
from rath_cli.cli.tui_dialogs import (
    MCP_ADD_SENTINEL,
    MCP_RECONNECT_ALL_SENTINEL,
    NEW_SESSION_SENTINEL,
    SKILL_CLEAR_SENTINEL,
    SKILL_CREATE_SENTINEL,
    SKILL_IMPORT_SENTINEL,
    SKILL_RELOAD_SENTINEL,
    InputDialog,
    ModalDialog,
    PickerDialog,
    PickerOption,
    build_connect_provider_options,
    build_custom_model_option,
    build_mcp_picker_options,
    build_mcp_server_actions,
    build_mcp_transport_options,
    build_model_picker_options,
    build_session_picker_options,
    build_settings_options,
    build_skill_actions,
    build_skills_picker_options,
)
from rath_cli.cli.tui_markdown import (
    IncrementalMarkdownStream,
    MarkdownSegment,
    render_markdown_segment,
)
from rath_cli.cli.tui_scrollbar import InteractiveScrollbarControl
from rath_cli.cli.tui_state import (
    SPINNER_FRAMES,
    ActivityState,
    DraftSnapshot,
    ScrollState,
    checklist,
    format_header_text,
    format_status_text,
    timing_summary,
)
from rath_cli.cli.tui_transcript import (
    DEFAULT_MAX_TRANSCRIPT_BLOCKS,
    DEFAULT_MAX_TRANSCRIPT_LINES,
    SYNC_REFLOW_BLOCK_LIMIT,
    ToolOutputBlock,
    TranscriptBlock,
    TranscriptControl,
    ansi_to_lines,
    capture_renderer,
    make_markdown_block,
    make_render_block,
)
from rath_cli.config import (
    McpServerConfig,
    ProviderEndpointConfig,
    default_user_config_path,
    save_user_config_updates,
)
from rath_cli.context import ContextBuilder, ContextError, ContextUsage
from rath_cli.hooks import HookRegistry
from rath_cli.mcp import McpManager, McpServerInfo
from rath_cli.observability import configure_logging
from rath_cli.permissions import (
    ApprovalOutcome,
    PermissionMode,
    PermissionPolicy,
    PolicyAction,
)
from rath_cli.provider import ModelProvider, ProviderError
from rath_cli.provider.base import ContextWindowProbe, ModelCatalogProvider
from rath_cli.provider.llama_cpp import DEFAULT_LLAMA_CPP_BASE_URL
from rath_cli.provider.openai import OpenAICompatibleProvider
from rath_cli.provider.zen.providers import ZEN_BASE_URL
from rath_cli.runtime import LocalRuntime
from rath_cli.runtime.base import reviewed_write
from rath_cli.session import JsonlSessionStore, SessionError
from rath_cli.session.redaction import redact_text
from rath_cli.skills import (
    LoadedSkill,
    SkillMetadata,
    SkillRegistry,
    create_global_skill,
    default_user_skills_dir,
    install_global_skill,
    make_load_skill_tool,
    remove_global_skill,
    validate_skill_name,
)
from rath_cli.tools import (
    AskUserArgs,
    ToolRegistry,
    make_ask_user_tool,
    make_todo_write_tool,
)
from rath_cli.tools.workflow import TodoItem, format_todos
from rath_cli.types import (
    Message,
    MessageEndEvent,
    ModelRequest,
    ProviderErrorEvent,
    TextDeltaEvent,
    ToolCallBlock,
    ToolResultBlock,
)

MIN_REDRAW_INTERVAL = 1 / 60
STREAM_RENDER_INTERVAL = 1 / 30
SPINNER_INTERVAL = 0.1
LEADER_TIMEOUT_SECONDS = 1.5
REFLOW_DEBOUNCE_SECONDS = 0.04
SYNC_PREVIEW_CHAR_LIMIT = 2048
MAX_TRANSCRIPT_LINES = DEFAULT_MAX_TRANSCRIPT_LINES
MAX_TRANSCRIPT_BLOCKS = DEFAULT_MAX_TRANSCRIPT_BLOCKS

_MCP_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


def _validate_mcp_server_name(raw: str) -> str:
    cleaned = raw.strip()
    if not cleaned or not _MCP_NAME_RE.match(cleaned):
        raise ValueError(
            "Server name must be 1-64 characters starting with a letter or digit "
            "(allowed: letters, digits, '.', '_', '-')."
        )
    return cleaned


def _parse_mcp_command_line(raw: str) -> tuple[str, list[str]]:
    cleaned = raw.strip()
    if not cleaned:
        raise ValueError("Command cannot be empty (e.g. 'uvx mcp-server-fetch').")
    try:
        tokens = shlex.split(cleaned)
    except ValueError as exc:
        raise ValueError(f"Invalid command quoting: {exc}") from exc
    if not tokens:
        raise ValueError("Command cannot be empty.")
    return tokens[0], tokens[1:]


def _parse_mcp_kv_pairs(raw: str, *, label: str) -> dict[str, str]:
    cleaned = raw.strip()
    if not cleaned:
        return {}
    result: dict[str, str] = {}
    segments = [
        part.strip()
        for part in re.split(r"[\n;,]+", cleaned)
        if part.strip()
    ]
    for seg in segments:
        if "=" not in seg:
            raise ValueError(
                f"Invalid {label} entry {seg!r}. Use KEY=VALUE pairs separated by commas."
            )
        key, _, val = seg.partition("=")
        k = key.strip()
        if not k or any(ch.isspace() for ch in k):
            raise ValueError(f"Invalid {label} key {k!r}.")
        result[k] = val.strip()
    return result


def _format_mcp_kv_pairs(mapping: Mapping[str, str]) -> str:
    return ", ".join(f"{k}={v}" for k, v in mapping.items())


def _mcp_config_to_toml_update(
    new_cfg: McpServerConfig | None,
    prev_cfg: McpServerConfig | None = None,
) -> dict[str, Any] | None:
    if new_cfg is None:
        return None
    update: dict[str, Any] = {
        "enabled": new_cfg.enabled,
        "timeout": new_cfg.timeout,
    }
    if new_cfg.transport == "http":
        update["url"] = new_cfg.url
        update["command"] = None
        update["args"] = None
        update["env"] = None
        update["cwd"] = None
        headers_update: dict[str, Any] = dict(new_cfg.headers)
        if prev_cfg is not None:
            for old_key in prev_cfg.headers:
                if old_key not in headers_update:
                    headers_update[old_key] = None
        update["headers"] = headers_update if headers_update else None
    else:
        update["command"] = new_cfg.command
        update["args"] = list(new_cfg.args)
        update["cwd"] = new_cfg.cwd
        update["url"] = None
        update["headers"] = None
        env_update: dict[str, Any] = dict(new_cfg.env)
        if prev_cfg is not None:
            for old_key in prev_cfg.env:
                if old_key not in env_update:
                    env_update[old_key] = None
        update["env"] = env_update if env_update else None
    return update

__all__ = [
    "MAX_TRANSCRIPT_BLOCKS",
    "MAX_TRANSCRIPT_LINES",
    "MIN_REDRAW_INTERVAL",
    "SPINNER_FRAMES",
    "SPINNER_INTERVAL",
    "STREAM_RENDER_INTERVAL",
    "HarnessTUI",
]


class _PromptHistory(FileHistory):
    def __init__(self, filename: str, secrets: tuple[str, ...]):
        super().__init__(filename)
        self._secrets: list[str] = [s for s in secrets if s]

    def add_secret(self, secret: str) -> None:
        if secret and secret not in self._secrets:
            self._secrets.append(secret)

    def store_string(self, string: str) -> None:
        super().store_string(redact_text(string, tuple(self._secrets)))


def _load_history(secrets: tuple[str, ...]) -> History:
    try:
        return _PromptHistory(str(Path.home() / ".rath_history"), secrets)
    except OSError:
        return InMemoryHistory()


def _render_segments_worker(
    frozen_segments: list[MarkdownSegment],
    tail_segment: MarkdownSegment | None,
    *,
    width: int,
    starts_message: bool,
) -> tuple[
    list[tuple[MarkdownSegment, bool, list[StyleAndTextTuples]]],
    list[StyleAndTextTuples],
]:
    """Pure worker that renders Markdown segments to cached line tuples off-loop."""
    rendered_frozen: list[tuple[MarkdownSegment, bool, list[StyleAndTextTuples]]] = []
    is_first = starts_message
    for seg in frozen_segments:
        ansi = render_markdown_segment(seg, width=width, is_first=is_first)
        rendered_frozen.append((seg, is_first, ansi_to_lines(ansi)))
        is_first = False

    tail_lines: list[StyleAndTextTuples] = []
    if tail_segment is not None:
        ansi = render_markdown_segment(tail_segment, width=width, is_first=is_first)
        tail_lines = ansi_to_lines(ansi)
    return rendered_frozen, tail_lines


def _reflow_blocks_worker(
    items: list[tuple[TranscriptBlock, Callable[[int], str]]],
    width: int,
) -> list[tuple[TranscriptBlock, list[StyleAndTextTuples]]]:
    """Pure worker that re-renders transcript blocks at a new terminal width."""
    return [(block, ansi_to_lines(render_fn(width))) for block, render_fn in items]


class HarnessTUI:
    """Full-screen monochrome TUI keeping the chat input bar pinned at the bottom."""

    def __init__(
        self,
        *,
        provider: ModelProvider | None = None,
        provider_name: str = "",
        model_id: str = "",
        initial_setup: Literal["connect", "model"] | None = None,
        persist_model_selection: bool = False,
        runtime: LocalRuntime,
        tools: ToolRegistry,
        permission_mode: PermissionMode,
        tool_overrides: Mapping[str, PolicyAction] | None = None,
        system: str | None = None,
        max_turns: int | None = None,
        max_tool_calls: int | None = None,
        max_duration_seconds: float | None = None,
        max_total_tokens: int | None = None,
        max_tool_output_chars: int = 16_000,
        conversation: Conversation | None = None,
        state: AgentState | None = None,
        project: str | None = None,
        context_window: int | None = None,
        model_windows: Mapping[str, int] | None = None,
        compact_threshold: float = 0.80,
        compact_target: float = 0.50,
        compact_mode: Literal["hybrid", "llm", "local"] = "hybrid",
        max_output_tokens: int | None = None,
        max_provider_retries: int = 2,
        retry_base_delay: float = 0.5,
        max_retry_delay_seconds: float = 10.0,
        retry_jitter: bool = True,
        startup_warnings: tuple[str, ...] = (),
        hooks: HookRegistry | None = None,
        skills: SkillRegistry | None = None,
        active_skills: Mapping[str, LoadedSkill] | None = None,
        user_skills_dir: Path | None = None,
        extra_skill_dirs: Sequence[Path] = (),
        mcp_manager: McpManager | None = None,
        mcp_servers: Mapping[str, McpServerConfig] | None = None,
        user_config_path: Path | None = None,
        auth_store: AuthStore | None = None,
        provider_endpoints: dict[str, ProviderEndpointConfig] | None = None,
        request_timeout: float | None = None,
        log_level: str = "WARNING",
        log_file: str | None = None,
        provider_factory_builder: Callable[
            [str, str], Callable[[], ModelProvider]
        ]
        | None = None,
        setup_endpoint_factory_builder: Callable[
            [str, str, ProviderEndpointConfig], Callable[[], ModelProvider]
        ]
        | None = None,
        history_secrets: tuple[str, ...] = (),
        provider_factories: Mapping[str, Callable[[], ModelProvider]] | None = None,
        max_transcript_lines: int = MAX_TRANSCRIPT_LINES,
        max_transcript_blocks: int = MAX_TRANSCRIPT_BLOCKS,
    ) -> None:
        self._providers: dict[str, ModelProvider] = (
            {provider_name: provider}
            if provider is not None and provider_name
            else {}
        )
        self._provider_factories: dict[str, Callable[[], ModelProvider]] = dict(
            provider_factories or {}
        )
        self._initial_setup = initial_setup
        self._persist_model_selection = persist_model_selection
        self._provider_factory_builder = provider_factory_builder
        self._setup_endpoint_factory_builder = setup_endpoint_factory_builder
        self._user_config_path = (
            user_config_path
            if user_config_path is not None
            else default_user_config_path()
        )
        self._auth_store = (
            auth_store if auth_store is not None else AuthStore(default_auth_path())
        )
        self._provider_endpoints: dict[str, ProviderEndpointConfig] = (
            provider_endpoints if provider_endpoints is not None else {}
        )
        self._request_timeout = request_timeout
        self._log_level = log_level
        self._log_file = log_file
        self._stack = AsyncExitStack()
        self._runtime = runtime
        self._system = system
        self._project = project
        self._window = context_window
        self._model_windows = dict(model_windows or {})
        self._compact_threshold = compact_threshold
        self._compact_target = compact_target
        self._compact_mode: Literal["hybrid", "llm", "local"] = compact_mode
        self._output = max_output_tokens
        self._max_turns = max_turns
        self._max_tool_calls = max_tool_calls
        self._max_duration_seconds = max_duration_seconds
        self._max_total_tokens = max_total_tokens
        self._max_tool_output_chars = max_tool_output_chars
        self._max_provider_retries = max_provider_retries
        self._retry_base_delay = retry_base_delay
        self._max_retry_delay_seconds = max_retry_delay_seconds
        self._retry_jitter = retry_jitter
        self._tool_overrides = dict(tool_overrides or {})
        self._hooks = hooks if hooks is not None else HookRegistry()
        self._user_skills_dir = (
            user_skills_dir.expanduser()
            if user_skills_dir is not None
            else default_user_skills_dir()
        )
        self._extra_skill_dirs: tuple[Path, ...] = tuple(
            p.expanduser() for p in extra_skill_dirs
        )
        self._mcp_configs: dict[str, McpServerConfig] = dict(mcp_servers or {})
        self._connecting_mcps: set[str] = set()
        self._bg_tasks: set[asyncio.Task[Any]] = set()
        self._catalog_task: asyncio.Task[Any] | None = None

        self._ctx = SessionContext(
            provider_name=provider_name,
            model_id=model_id,
            state=state or AgentState(),
            conversation=conversation,
            context_builder=self._context_builder,
            available_providers=frozenset(
                p for p in ({provider_name, *self._provider_factories}) if p
            ),
            policy=PermissionPolicy(
                mode=permission_mode,
                tool_overrides=self._tool_overrides,
                approval_handler=self._request_approval,
            ),
            tools=tools,
            approval_handler=self._request_approval,
            skills=skills if skills is not None else SkillRegistry(),
            active_skills=dict(active_skills or {}),
            mcp_manager=mcp_manager if mcp_manager is not None else McpManager(),
        )

        self._scroll = ScrollState()
        self._activity = ActivityState()
        self._review = ReviewControl()
        self._todo_review = Review("Checklist", Text())
        self._diff_task: asyncio.Task[None] | None = None
        self._probe_task: asyncio.Task[None] | None = None
        self._pending_tool_calls: dict[str, ToolCallBlock] = {}
        self._md_stream = IncrementalMarkdownStream()
        self._uncommitted_frozen: list[MarkdownSegment] = []
        self._message_has_committed_block = False

        self._active_dialog: ModalDialog | None = None
        self._leader_active = False
        self._leader_timer: asyncio.TimerHandle | None = None
        self._mouse_enabled = True

        self._render_timer: asyncio.TimerHandle | None = None
        self._render_task: asyncio.Task[None] | None = None
        self._render_generation = 0
        self._render_dirty = False
        self._next_render = 0.0

        self._reflow_timer: asyncio.TimerHandle | None = None
        self._reflow_task: asyncio.Task[None] | None = None
        self._pending_reflow_width: int | None = None
        self._reflow_generation = 0

        self._spinner_timer: asyncio.TimerHandle | None = None
        self._last_invalidate = 0.0
        self._render_executor: ThreadPoolExecutor | None = None

        self._storage_failed = False
        self._turn_task: asyncio.Task[None] | None = None
        self._approval_future: asyncio.Future[ApprovalOutcome] | None = None
        self._question_future: asyncio.Future[str] | None = None
        self._question_options: list[str] | None = None
        self._status_note: str = ""
        self._context_usage: ContextUsage | None = None

        self._history = _load_history(history_secrets)
        self._input_buffer = Buffer(
            history=self._history,
            completer=SlashCommandCompleter(
                model_candidates=self._ctx.model_candidates,
                skill_candidates=self._ctx.skill_candidates,
            ),
            auto_suggest=SlashAutoSuggest(
                model_candidates=self._ctx.model_candidates,
                skill_candidates=self._ctx.skill_candidates,
            ),
            complete_while_typing=True,
            multiline=True,
        )

        initial_width = max(40, shutil.get_terminal_size((100, 30)).columns - 2)
        self._transcript = TranscriptControl(
            get_cursor_position=self._get_transcript_cursor,
            on_scroll=self._scroll_by,
            initial_width=initial_width,
            max_lines=max_transcript_lines,
            max_blocks=max_transcript_blocks,
            on_width_change=self._on_transcript_width_change,
            on_trim=self._scroll.on_trim,
            on_invalidate=self._invalidate,
            on_copy=self._copy_text,
        )

        self._transcript.on_focus = self._reveal_tool
        self._app: Application[int] = self._build_application()
        self._refresh_context_usage()
        self._seed_welcome()
        if state and conversation and conversation.session_id:
            self._restore_transcript()
        for warning in startup_warnings:
            self._append_info(f"warning: {warning}")

    # ------------------------------------------------------------------
    # Properties & helpers preserving clean introspection/testing hooks
    # ------------------------------------------------------------------

    @property
    def _streaming_md(self) -> str:
        return self._md_stream.text

    @property
    def _auto_scroll(self) -> bool:
        return self._scroll.auto_scroll

    @_auto_scroll.setter
    def _auto_scroll(self, value: bool) -> None:
        self._scroll.auto_scroll = value

    @property
    def _scroll_offset(self) -> int:
        return self._scroll.offset

    @_scroll_offset.setter
    def _scroll_offset(self, value: int) -> None:
        self._scroll.offset = value

    @property
    def _has_pending_render(self) -> bool:
        return self._render_timer is not None or (
            self._render_task is not None and not self._render_task.done()
        )

    def _ensure_executor(self) -> ThreadPoolExecutor:
        if self._render_executor is None:
            self._render_executor = ThreadPoolExecutor(
                max_workers=1, thread_name_prefix="harness-tui-render"
            )
        return self._render_executor

    def _invalidate(self) -> None:
        try:
            self._last_invalidate = asyncio.get_running_loop().time()
        except RuntimeError:
            pass
        self._app.invalidate()

    def _terminal_width(self) -> int:
        try:
            cols = self._app.output.get_size().columns
            if cols > 0:
                return max(40, cols - 2)
        except AttributeError, OSError:
            pass
        return self._transcript.rendered_width

    def _is_model_configured(self) -> bool:
        prov = self._ctx.provider_name
        return bool(
            prov
            and self._ctx.model_id
            and (prov in self._providers or prov in self._provider_factories)
        )

    def _has_keyed_provider(self) -> bool:
        return any(
            p not in KEYLESS_PROVIDERS for p in self._ctx.available_providers
        )

    def _open_setup_dialog(self) -> None:
        if self._has_keyed_provider():
            self._open_model_dialog()
        else:
            self._open_onboarding()

    def _open_onboarding(self) -> None:
        providers = (
            ("openrouter", "OpenRouter", "API key · multiple model providers"),
            ("anthropic", "Anthropic", "API key · Claude models"),
            ("openai", "OpenAI", "API key · GPT models"),
            ("opencode_zen", "OpenCode Zen", "API key · paid models"),
            ("opencode_zen_free", "OpenCode Zen Free", "Free models · key optional"),
            ("llama_cpp", "llama.cpp", "Local server · key optional"),
        )
        self._open_dialog(
            PickerDialog(
                title="Connect a provider · Step 1 of 3",
                options=[
                    PickerOption(value=name, label=label, meta=hint)
                    for name, label, hint in providers
                ],
                on_select=lambda name: self._onboarding_credentials(name),
                on_cancel=self._close_dialog,
                on_invalidate=self._invalidate,
                footer_hint="↑/↓ move · Enter continue · Esc skip",
                status="Choose where Rath should send your first prompt.",
            )
        )

    def _onboarding_credentials(
        self, name: str, endpoint: ProviderEndpointConfig | None = None
    ) -> None:
        env_url = os.environ.get("LLAMA_CPP_BASE_URL", "").strip()
        if name == "llama_cpp" and not env_url and endpoint is None:
            existing = self._provider_endpoints.get(name) or ProviderEndpointConfig()

            def submit_url(raw: str) -> str | None:
                try:
                    url = httpx.URL(raw.strip())
                    if url.scheme not in ("http", "https") or not url.host:
                        raise ValueError
                    if url.userinfo or url.query or url.fragment:
                        raise ValueError
                except httpx.InvalidURL, ValueError:
                    return (
                        "Enter an HTTP(S) server URL such as http://127.0.0.1:8000/v1."
                    )
                self._onboarding_credentials(
                    name, existing.model_copy(update={"base_url": str(url)})
                )
                return None

            self._open_dialog(
                InputDialog(
                    title="Set up llama.cpp · Step 2 of 3",
                    prompt_label="Server URL",
                    description="Start llama-server, then enter its API URL. Include /v1 for llama.cpp.",
                    initial_value=existing.base_url or DEFAULT_LLAMA_CPP_BASE_URL,
                    on_submit=submit_url,
                    on_cancel=self._open_onboarding,
                    on_invalidate=self._invalidate,
                    footer_hint="Enter continue · Esc back",
                )
            )
            return

        key, source = resolve_api_key(name, env=os.environ, auth_store=self._auth_store)
        optional = name in KEYLESS_PROVIDERS
        back = self._open_onboarding
        if endpoint is not None:
            back = lambda: self._onboarding_credentials(name)

        def submit_key(raw: str) -> str | None:
            entered = raw.strip()
            if not (entered or key or optional):
                return "Enter an API key to continue."
            if any(ch in entered for ch in ("\r", "\n", "\x00")):
                return "API keys cannot contain line breaks or null characters."
            self._onboarding_models(name, entered or key, bool(entered), endpoint)
            return None

        key_pages = {
            "openrouter": "openrouter.ai/keys",
            "anthropic": "platform.claude.com/settings/keys",
            "openai": "platform.openai.com/api-keys",
            "opencode_zen": "opencode.ai/console",
        }
        if source == "env":
            description = "Rath will use the credential from your environment. Press Enter to continue."
        elif source == "saved":
            description = "Press Enter to use your saved key, or enter a replacement."
        elif optional:
            description = "Enter an API key if your connection requires one. Press Enter to continue without a key."
        else:
            description = f"Get an API key at {key_pages[name]}. Rath saves it privately after the test passes."
        self._open_dialog(
            InputDialog(
                title=f"Set up {name} · Step 2 of 3",
                description=description,
                secret=True,
                on_submit=(lambda _: submit_key("")) if source == "env" else submit_key,
                on_cancel=back,
                on_invalidate=self._invalidate,
                footer_hint="Enter continue · Esc back",
            )
        )

    def _onboarding_models(
        self,
        name: str,
        key: str,
        save_key: bool,
        endpoint: ProviderEndpointConfig | None,
    ) -> None:
        back = lambda: self._onboarding_credentials(name, endpoint)
        factories = self._provider_factories
        factory = factories.get(name)
        if endpoint is not None and self._setup_endpoint_factory_builder is not None:
            factory = self._setup_endpoint_factory_builder(name, key, endpoint)
        elif self._provider_factory_builder is not None:
            factory = self._provider_factory_builder(name, key)
        if factory is None:
            self._append_error(f"Provider {name} is unavailable.")
            self._open_onboarding()
            return

        def options(live: Mapping[str, Sequence[str]]) -> list[PickerOption]:
            return build_model_picker_options(
                current_provider=name,
                current_model="",
                available_providers=(name,),
                recent_models=(),
                all_providers=(),
                live_models=live,
            )

        def test_model(selection: tuple[str, str]) -> None:
            _, model = selection
            assert factory is not None
            status = dialog.status

            def cancel_test() -> None:
                if task is not None:
                    task.cancel()
                self._open_dialog(dialog)
                dialog.status = "Test canceled. Choose a model to try again."

            testing = PickerDialog(
                title="Testing provider · Step 3 of 3",
                options=[PickerOption(value=None, label=model, disabled=True)],
                status="Waiting for a response to a short test prompt…",
                footer_hint="Esc cancel test",
                on_select=lambda _: None,
                on_cancel=cancel_test,
                on_invalidate=self._invalidate,
            )

            async def run_test(factory: Callable[[], ModelProvider]) -> None:
                failure = "Test failed."
                try:
                    async with asyncio.timeout(30):
                        provider = await asyncio.to_thread(factory)
                        async with provider:
                            request = ModelRequest(
                                model=model,
                                messages=[Message.user("Reply with OK.")],
                            )
                            saw_text = False
                            completed = False
                            async with aclosing(provider.stream(request)) as stream:
                                async for event in stream:
                                    if isinstance(event, ProviderErrorEvent):
                                        raise ProviderError(event.message)
                                    if (
                                        isinstance(event, TextDeltaEvent)
                                        and event.text.strip()
                                    ):
                                        saw_text = True
                                    if isinstance(event, MessageEndEvent):
                                        completed = True
                                        break
                            if not (saw_text and completed):
                                raise ProviderError(
                                    "The model returned no complete text response."
                                )
                    if self._active_dialog is not testing:
                        return
                    failure = "Test passed. Could not save settings."
                    if save_key:
                        self._auth_store.set(name, key)
                        self._register_saved_secret(key)
                    updates: dict[str, Any] = {
                        "defaults": {"provider": name, "model": model}
                    }
                    if endpoint is not None:
                        updates["providers"] = {name: {"base_url": endpoint.base_url}}
                    save_user_config_updates(
                        updates, user_config_path=self._user_config_path
                    )
                except (
                    ProviderError,
                    httpx.HTTPError,
                    httpx.InvalidURL,
                    ValueError,
                    OSError,
                    RuntimeError,
                ) as exc:
                    if self._active_dialog is testing:
                        reason = str(exc) or "The request timed out."
                        dialog.status = (
                            failure
                            + " "
                            + redact_text(
                                reason, (key, *self._auth_store.all_secrets())
                            )
                        )
                        self._open_dialog(dialog)
                    return

                if endpoint is not None:
                    self._provider_endpoints[name] = endpoint
                factories[name] = factory
                self._providers.pop(name, None)
                self._ctx.available_providers |= {name}
                self._apply_model_selection(name, model, already_saved=True)
                self._append_info("Connection test passed. Enter a prompt to start.")

            self._open_dialog(testing)
            task = self._schedule_bg(run_test(factory))
            if task is None:
                dialog.status = status
                self._open_dialog(dialog)

        guidance = " The test sends a short prompt and may use provider credits."
        dialog = PickerDialog(
            title="Select Model & Test · Step 3 of 3",
            options=options({}),
            status="Loading live models…" + guidance,
            footer_hint="Type to filter or enter a model ID · Enter test · Esc back",
            on_select=test_model,
            on_cancel=back,
            on_invalidate=self._invalidate,
            custom_option_builder=lambda q: build_custom_model_option(
                q,
                current_provider=name,
                available_providers=(name,),
            ),
        )
        self._open_dialog(dialog)
        self._refresh_model_catalog(
            dialog, {name: factory}, options, status_suffix=guidance
        )

    def _refresh_context_usage(self) -> None:
        if not self._is_model_configured():
            self._context_usage = None
            return
        try:
            self._context_usage = self._context_builder().usage(self._ctx.state)
        except ContextError, ValueError, TypeError:
            self._context_usage = None

    # ------------------------------------------------------------------
    # Transcript restoration & block helpers
    # ------------------------------------------------------------------

    def _append_render_block(self, render_fn: Callable[[int], str]) -> None:
        self._finish_preview()
        self._transcript.append_block(
            make_render_block(render_fn, width=self._transcript.rendered_width)
        )
        self._invalidate()

    def _append_ansi(self, ansi_chunk: str) -> None:
        if ansi_chunk:
            self._finish_preview()
            self._transcript.append(ansi_chunk)
            self._invalidate()

    def _append_info(self, message: str) -> None:
        def _render(width: int) -> str:
            renderer, buf = capture_renderer(width)
            renderer.render_info(message)
            return buf.getvalue()

        self._append_render_block(_render)

    def _append_error(self, message: str) -> None:
        def _render(width: int) -> str:
            renderer, buf = capture_renderer(width)
            renderer.render_error(message)
            return buf.getvalue()

        self._append_render_block(_render)

    def _append_user_prompt(self, prompt: str) -> None:
        def _render(width: int) -> str:
            renderer, buf = capture_renderer(width)
            renderer.render_user_prompt(prompt)
            return buf.getvalue()

        self._append_render_block(_render)

    def _seed_welcome(self) -> None:
        self._append_info(
            f"workspace: {self._runtime.workspace_root}  ·  type /help for commands"
        )
        if not self._is_model_configured():
            self._append_info(
                "No model configured yet · use /connect (Ctrl+X k) to connect a provider "
                "and /model (Ctrl+X m) to select a model."
            )

    def _restore_transcript(self) -> None:
        self._cancel_pending_renders()
        self._cancel_pending_reflow()
        self._pending_tool_calls.clear()
        self._transcript.clear()
        self._scroll.reset()
        self._append_info(f"Session {self._ctx.state.session_id}")
        tool_calls_by_id: dict[str, ToolCallBlock] = {}
        for index, message in enumerate(self._ctx.state.messages):
            if message.role == "user":
                self._append_user_prompt(message.text)
                if index in self._ctx.state.cancelled:
                    self._append_info(
                        "[cancelled] · completed actions remain in effect"
                    )
            elif message.role == "assistant":
                if message.text.strip():
                    stream = IncrementalMarkdownStream()
                    segments = stream.finalize(message.text)
                    for idx, seg in enumerate(segments):
                        self._transcript.append_block(
                            make_markdown_block(
                                seg,
                                is_first=(idx == 0),
                                width=self._transcript.rendered_width,
                            )
                        )
                for block in message.content:
                    if isinstance(block, ToolCallBlock):
                        tool_calls_by_id[block.id] = block
            elif message.role == "tool":
                for result in message.content:
                    if isinstance(result, ToolResultBlock):
                        call = tool_calls_by_id.get(result.tool_call_id)
                        tool_name = call.name if call is not None else "tool"
                        tool_args = call.arguments if call is not None else None
                        self._transcript.append_block(
                            ToolOutputBlock(tool_name, result, arguments=tool_args)
                        )
            metrics = self._ctx.state.summaries.get(index + 1)
            if metrics:
                self._append_info(timing_summary(metrics))
        self._refresh_context_usage()
        self._invalidate()

    # ------------------------------------------------------------------
    # Incremental Markdown streaming & off-loop rendering
    # ------------------------------------------------------------------

    def _cancel_pending_renders(self) -> None:
        if self._render_timer is not None:
            self._render_timer.cancel()
            self._render_timer = None
        if self._render_task is not None and not self._render_task.done():
            self._render_task.cancel()
        self._render_task = None
        self._render_dirty = False
        self._render_generation += 1

    def _apply_rendered_preview(
        self,
        rendered_frozen: list[tuple[MarkdownSegment, bool, list[StyleAndTextTuples]]],
        tail_lines: list[StyleAndTextTuples],
        *,
        width: int,
    ) -> None:
        if rendered_frozen:
            del self._uncommitted_frozen[: len(rendered_frozen)]
            for seg, is_first, lines in rendered_frozen:
                self._transcript.append_block(
                    make_markdown_block(
                        seg,
                        is_first=is_first,
                        width=width,
                        pre_rendered_lines=lines,
                    )
                )
                self._message_has_committed_block = True
        self._transcript.set_preview_lines(tail_lines)
        self._invalidate()

    def _render_preview_sync(self) -> None:
        self._render_timer = None
        try:
            self._next_render = (
                asyncio.get_running_loop().time() + STREAM_RENDER_INTERVAL
            )
        except RuntimeError:
            self._next_render = 0.0
        newly_frozen, tail_segment = self._md_stream.advance()
        if newly_frozen:
            self._uncommitted_frozen.extend(newly_frozen)
        width = self._transcript.rendered_width
        rendered_frozen, tail_lines = _render_segments_worker(
            list(self._uncommitted_frozen),
            tail_segment,
            width=width,
            starts_message=not self._message_has_committed_block,
        )
        self._apply_rendered_preview(rendered_frozen, tail_lines, width=width)

    def _start_preview_worker(self) -> None:
        loop = asyncio.get_running_loop()
        self._render_timer = None
        self._next_render = loop.time() + STREAM_RENDER_INTERVAL
        newly_frozen, tail_segment = self._md_stream.advance()
        if newly_frozen:
            self._uncommitted_frozen.extend(newly_frozen)

        frozen_snapshot = list(self._uncommitted_frozen)
        if not frozen_snapshot and tail_segment is None:
            return

        generation = self._render_generation
        width = self._transcript.rendered_width
        starts_message = not self._message_has_committed_block

        async def _worker() -> None:
            try:
                rendered_frozen, tail_lines = await loop.run_in_executor(
                    self._ensure_executor(),
                    lambda: _render_segments_worker(
                        frozen_snapshot,
                        tail_segment,
                        width=width,
                        starts_message=starts_message,
                    ),
                )
            except asyncio.CancelledError:
                return
            finally:
                if self._render_task is asyncio.current_task():
                    self._render_task = None

            if generation != self._render_generation:
                return
            self._apply_rendered_preview(rendered_frozen, tail_lines, width=width)
            if self._render_dirty:
                self._render_dirty = False
                self._schedule_preview()

        self._render_task = asyncio.create_task(_worker())

    def _schedule_preview(self) -> None:
        if self._render_timer is not None:
            return
        if self._render_task is not None and not self._render_task.done():
            self._render_dirty = True
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            self._render_preview_sync()
            return
        if loop.time() >= self._next_render:
            # First/leading chunk renders immediately if small so first-token
            # latency is zero; large chunks offload to the worker thread.
            if (
                len(self._md_stream._tail)
                + sum(len(c) for c in self._md_stream._pending_chunks)
                <= SYNC_PREVIEW_CHAR_LIMIT
            ):
                self._render_preview_sync()
            else:
                self._start_preview_worker()
        else:
            self._render_timer = loop.call_at(
                self._next_render, self._start_preview_worker
            )

    def _finish_preview(self, fallback: str = "") -> None:
        had_pending = (
            self._has_pending_render
            or bool(self._md_stream)
            or bool(self._uncommitted_frozen)
        )
        self._cancel_pending_renders()
        pending_frozen = list(self._uncommitted_frozen)
        self._uncommitted_frozen.clear()
        final_segments = pending_frozen + self._md_stream.finalize(fallback)

        self._transcript.clear_preview()
        width = self._transcript.rendered_width
        if final_segments:
            is_first = not self._message_has_committed_block
            for seg in final_segments:
                self._transcript.append_block(
                    make_markdown_block(seg, is_first=is_first, width=width)
                )
                is_first = False
            self._invalidate()
        elif had_pending:
            self._invalidate()

        self._message_has_committed_block = False
        self._next_render = 0.0

    # ------------------------------------------------------------------
    # Terminal resize reflow (sync for small transcripts, async for large)
    # ------------------------------------------------------------------

    def _cancel_pending_reflow(self) -> None:
        if self._reflow_timer is not None:
            self._reflow_timer.cancel()
            self._reflow_timer = None
        if self._reflow_task is not None and not self._reflow_task.done():
            self._reflow_task.cancel()
        self._reflow_task = None
        self._pending_reflow_width = None
        self._reflow_generation += 1

    def _on_transcript_width_change(self, width: int) -> None:
        if self._transcript.block_count <= SYNC_REFLOW_BLOCK_LIMIT:
            if self._md_stream:
                self._schedule_preview()
            return

        self._pending_reflow_width = width
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            self._transcript.reflow(width)
            return

        if self._reflow_timer is not None:
            self._reflow_timer.cancel()
        self._reflow_timer = loop.call_later(
            REFLOW_DEBOUNCE_SECONDS, self._start_reflow_worker
        )

    def _start_reflow_worker(self) -> None:
        self._reflow_timer = None
        target = self._pending_reflow_width
        if target is None or target == self._transcript.rendered_width:
            return
        if self._reflow_task is not None and not self._reflow_task.done():
            self._reflow_task.cancel()

        self._reflow_generation += 1
        generation = self._reflow_generation
        items = [
            (block, block.render_fn)
            for block in self._transcript._blocks
            if block.reflowable and block.rendered_width != target
        ]
        loop = asyncio.get_running_loop()

        async def _worker() -> None:
            try:
                rendered = await loop.run_in_executor(
                    self._ensure_executor(),
                    lambda: _reflow_blocks_worker(items, target),
                )
            except asyncio.CancelledError:
                return
            finally:
                if self._reflow_task is asyncio.current_task():
                    self._reflow_task = None

            if generation != self._reflow_generation:
                return
            self._transcript._rendered_width = target
            for block, lines in rendered:
                block.lines = lines
                block.rendered_width = target
            if self._transcript.trimmed_blocks > 0:
                self._transcript._update_trim_notice()
            self._transcript._rebuild_flat_lines()
            self._transcript._enforce_limits()
            self._transcript.reveal_focus()
            if self._md_stream:
                self._schedule_preview()
            self._invalidate()

        self._reflow_task = asyncio.create_task(_worker())

    # ------------------------------------------------------------------
    # Spinner lifecycle (paused during approvals, skipped if recently redrawn)
    # ------------------------------------------------------------------

    def _start_spinner(self) -> None:
        if self._spinner_timer is not None:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        self._spinner_timer = loop.call_later(SPINNER_INTERVAL, self._advance_spinner)

    def _stop_spinner(self) -> None:
        if self._spinner_timer is not None:
            self._spinner_timer.cancel()
            self._spinner_timer = None

    def _advance_spinner(self) -> None:
        self._spinner_timer = None
        if (
            not self._is_busy()
            or self._approval_future is not None
            or self._question_future is not None
        ):
            return
        self._activity.advance_spinner()
        loop = asyncio.get_running_loop()
        if loop.time() - self._last_invalidate >= SPINNER_INTERVAL * 0.75:
            self._invalidate()
        self._spinner_timer = loop.call_later(SPINNER_INTERVAL, self._advance_spinner)

    # ------------------------------------------------------------------
    # Scroll & collapsible tool controls
    # ------------------------------------------------------------------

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
        self._scroll.scroll_by(
            delta,
            total_lines=len(self._transcript.lines),
            viewport_height=self._viewport_height(),
        )
        self._invalidate()

    def _scroll_to(self, offset: int) -> None:
        self._scroll.scroll_to(
            offset,
            total_lines=len(self._transcript.lines),
            viewport_height=self._viewport_height(),
        )
        self._invalidate()

    def _get_scrollbar_metrics(self) -> tuple[int, int, int]:
        total = len(self._transcript.lines)
        viewport = self._viewport_height()
        offset = self._scroll.resolve_scroll(
            total_lines=total, viewport_height=viewport
        )
        return total, viewport, offset

    def _jump_to_bottom(self) -> None:
        self._scroll.jump_to_bottom(
            total_lines=len(self._transcript.lines),
            viewport_height=self._viewport_height(),
        )
        self._invalidate()

    def _jump_to_top(self) -> None:
        self._scroll.jump_to_top(
            total_lines=len(self._transcript.lines),
            viewport_height=self._viewport_height(),
        )
        self._invalidate()

    def _reveal_tool(self, row: int) -> None:
        self._scroll_to(max(0, row - 1))

    def _toggle_latest_tool(self) -> None:
        if self._transcript.toggle_latest_tool():
            self._invalidate()

    def _toggle_all_tools(self) -> None:
        if self._transcript.toggle_all_tools():
            self._invalidate()

    def _get_vertical_scroll(self, window: Window) -> int:
        return self._scroll.resolve_scroll(
            total_lines=len(self._transcript.lines),
            viewport_height=self._viewport_height(window),
        )

    def _get_transcript_cursor(self) -> Point:
        # Window._scroll_without_linewrapping always forces the cursor line to
        # stay visible; keeping cursor y aligned with our desired scroll position
        # prevents prompt_toolkit from clamping vertical_scroll back to 0.
        last_line = max(0, len(self._transcript.lines) - 1)
        if self._scroll.auto_scroll:
            return Point(x=0, y=last_line)
        return Point(x=0, y=max(0, min(self._scroll.offset, last_line)))

    # ------------------------------------------------------------------
    # Header, prompt prefix, status bar
    # ------------------------------------------------------------------

    def _get_header_text(self) -> StyleAndTextTuples:
        return format_header_text(
            provider_name=self._ctx.provider_name,
            model_id=self._ctx.model_id,
            permission_mode=self._ctx.policy.mode,
            workspace_name=self._runtime.workspace_root.name,
        )

    def _get_prompt_prefix(self) -> StyleAndTextTuples:
        if self._approval_future is not None and not self._approval_future.done():
            return [("class:prompt.approval", " allow [y/s/n] › ")]
        if self._question_future is not None and not self._question_future.done():
            if self._question_options:
                return [
                    (
                        "class:prompt.approval",
                        f" answer [1-{len(self._question_options)}/text] › ",
                    )
                ]
            return [("class:prompt.approval", " answer › ")]
        if self._is_busy():
            return [("class:prompt.muted", " … ")]
        return [("class:prompt", " › ")]

    def _get_status_text(self) -> StyleAndTextTuples:
        usage = self._ctx.state.total_usage
        total_tokens = usage.total_tokens or (
            (usage.prompt_tokens or 0) + (usage.completion_tokens or 0)
        )
        lines_below = self._scroll.lines_below(
            total_lines=len(self._transcript.lines),
            viewport_height=self._viewport_height(),
        )
        if self._review.document:
            hint = (
                " awaiting approval · Esc deny · PgUp/Dn scroll"
                if self._approval_future
                else " Esc close · ↑↓ scroll · PgUp/Dn · Home/End"
            )
            if self._approval_future or self._terminal_width() >= 148:
                hint += " · Ctrl+F size"
            view = self._review
            if len(view.lines) > view.height:
                hint += f" · {view.offset + 1}–{view.offset + view.height}/{len(view.lines)}"
            return [("class:status.accent", hint)]
        _, total_collapsible = self._transcript.collapsible_tool_counts()
        return format_status_text(
            activity_label=self._activity.label(is_busy=self._is_busy()),
            total_tokens=total_tokens,
            width=self._terminal_width(),
            focused=self._transcript.focused is not None,
            context_usage=self._context_usage,
            lines_below=lines_below,
            auto_scroll=self._scroll.auto_scroll,
            total_collapsible_tools=total_collapsible,
            status_note=self._status_note,
            leader_active=self._leader_active,
        )

    # ------------------------------------------------------------------
    # Clipboard, leader key state, and OpenCode-style modal pickers
    # ------------------------------------------------------------------

    def _copy_text(self, text: str, *, label: str = "") -> bool:
        if not text:
            self._status_note = "nothing to copy"
            self._invalidate()
            return False
        copied = copy_to_clipboard(text, output=getattr(self._app, "output", None))
        prefix = f"copied {label}" if label else "copied"
        if copied:
            self._status_note = f"{prefix} ({len(text)} chars)"
        else:
            self._status_note = "clipboard unavailable (use Shift+drag)"
        self._invalidate()
        return copied

    def _copy_selection_or_last_message(self) -> bool:
        selected = self._transcript.selected_text
        if selected:
            return self._copy_text(selected, label="selection")
        for message in reversed(self._ctx.state.messages):
            if message.role == "assistant" and message.text.strip():
                return self._copy_text(message.text.strip(), label="last response")
        transcript_text = self._transcript.text.strip()
        if transcript_text:
            return self._copy_text(transcript_text, label="transcript")
        return self._copy_text("")

    def _toggle_mouse_support(self) -> None:
        self._mouse_enabled = not self._mouse_enabled
        mode_str = (
            "on (drag copies, click expands)"
            if self._mouse_enabled
            else "off (native terminal selection)"
        )
        self._status_note = f"mouse {mode_str}"
        self._invalidate()

    def _enter_leader(self) -> None:
        self._cancel_leader(invalidate=False)
        self._leader_active = True
        try:
            loop = asyncio.get_running_loop()
            self._leader_timer = loop.call_later(
                LEADER_TIMEOUT_SECONDS, self._cancel_leader
            )
        except RuntimeError:
            self._leader_timer = None
        self._invalidate()

    def _cancel_leader(self, *, invalidate: bool = True) -> None:
        if self._leader_timer is not None:
            self._leader_timer.cancel()
            self._leader_timer = None
        was_active = self._leader_active
        self._leader_active = False
        if invalidate and was_active:
            self._invalidate()

    def _open_dialog(self, dialog: ModalDialog) -> None:
        if self._catalog_task is not None:
            self._catalog_task.cancel()
            self._catalog_task = None
        self._cancel_leader(invalidate=False)
        self._active_dialog = dialog
        try:
            self._app.layout.focus(dialog.filter_window)
        except ValueError:
            pass
        self._invalidate()

    def _close_dialog(self) -> None:
        if self._active_dialog is None:
            return
        if self._catalog_task is not None:
            self._catalog_task.cancel()
            self._catalog_task = None
        self._active_dialog = None
        try:
            self._app.layout.focus(self._input_window)
        except ValueError:
            pass
        self._invalidate()

    def _apply_model_selection(
        self, provider_name: str, model_id: str, *, already_saved: bool = False
    ) -> None:
        self._close_dialog()
        if (
            provider_name != self._ctx.provider_name
            and provider_name not in self._ctx.available_providers
        ):
            self._append_error(
                f"Configure credentials for {provider_name} before switching."
            )
            return
        if self._ctx.conversation and self._ctx.conversation.session_id:
            try:
                self._ctx.conversation.prepare(self._ctx.state, provider_name, model_id)
            except (OSError, SessionError) as exc:
                self._append_error(str(exc))
                return
        changed = (
            provider_name != self._ctx.provider_name
            or model_id != self._ctx.model_id
        )
        self._ctx.provider_name = provider_name
        self._ctx.model_id = model_id
        if changed:
            self._ctx.state.learned_context_window = None
        if model_id in self._ctx.recent_models:
            self._ctx.recent_models.remove(model_id)
        self._ctx.recent_models.insert(0, model_id)
        saved_note = " (saved as default)" if already_saved else ""
        if self._persist_model_selection and not already_saved:
            try:
                save_user_config_updates(
                    {"defaults": {"provider": provider_name, "model": model_id}},
                    user_config_path=self._user_config_path,
                )
                saved_note = " (saved as default)"
            except (ValueError, OSError, ValidationError):
                pass
        self._refresh_context_usage()
        self._schedule_context_probe(provider_name, model_id)
        self._append_info(f"switched model to {provider_name}/{model_id}{saved_note}")

    def _schedule_context_probe(self, provider_name: str, model_id: str) -> None:
        if self._window is not None or not provider_name or not model_id:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        if self._probe_task is not None and not self._probe_task.done():
            self._probe_task.cancel()

        async def _probe() -> None:
            try:
                provider = self._current_provider()
            except RuntimeError:
                return
            if not isinstance(provider, ContextWindowProbe):
                return
            try:
                window = await provider.probe_context_window(model_id)
            except asyncio.CancelledError:
                return
            except (ProviderError, OSError, ValueError, RuntimeError):
                return
            if (
                window is not None
                and self._ctx.provider_name == provider_name
                and self._ctx.model_id == model_id
            ):
                self._refresh_context_usage()
                self._invalidate()

        self._probe_task = loop.create_task(_probe())

    def _open_model_dialog(self, *, preferred_provider: str | None = None) -> None:
        if self._is_busy():
            self._status_note = "Draft saved · busy"
            self._invalidate()
            return

        def options(live_models: Mapping[str, Sequence[str]]) -> list[PickerOption]:
            return build_model_picker_options(
                current_provider=self._ctx.provider_name,
                current_model=self._ctx.model_id,
                available_providers=self._ctx.available_providers,
                recent_models=self._ctx.recent_models,
                preferred_provider=preferred_provider,
                live_models=live_models,
            )

        factories = {
            name: factory
            for name, factory in self._provider_factories.items()
            if name in self._ctx.available_providers
        }
        dialog = PickerDialog(
            title="Select Model & Provider",
            options=options({}),
            on_select=lambda val: self._apply_model_selection(val[0], val[1]),
            on_cancel=self._close_dialog,
            on_invalidate=self._invalidate,
            footer_hint="type to filter or enter provider/model · ↑/↓ move · Enter select · Esc close",
            custom_option_builder=lambda q: build_custom_model_option(
                q,
                current_provider=self._ctx.provider_name,
                available_providers=self._ctx.available_providers,
            ),
            status="Loading live models…" if factories else None,
        )
        self._open_dialog(dialog)
        self._refresh_model_catalog(dialog, factories, options)

    def _refresh_model_catalog(
        self,
        dialog: PickerDialog,
        factories: Mapping[str, Callable[[], ModelProvider]],
        options: Callable[[Mapping[str, Sequence[str]]], list[PickerOption]],
        *,
        status_suffix: str = "",
    ) -> None:
        if not factories:
            return

        async def refresh() -> None:
            live: dict[str, tuple[str, ...]] = {}
            pending = len(factories)

            async def load(name: str, factory: Callable[[], ModelProvider]) -> None:
                nonlocal pending
                try:
                    async with asyncio.timeout(6):
                        endpoint = self._provider_endpoints.get(name)
                        if name in ("opencode_zen", "opencode_zen_free") and (
                            endpoint is None
                            or endpoint.base_url in (None, ZEN_BASE_URL)
                        ):
                            # The public catalog does not require the Zen inference transport.
                            provider = OpenAICompatibleProvider(
                                "",
                                base_url=ZEN_BASE_URL,
                                free_model_shaping=name == "opencode_zen_free",
                            )
                        else:
                            provider = factory()
                        async with provider:
                            if isinstance(provider, ModelCatalogProvider):
                                models = await provider.list_models()
                                if models:
                                    live[name] = models
                except (
                    httpx.HTTPError,
                    httpx.InvalidURL,
                    ProviderError,
                    TimeoutError,
                    ValueError,
                    OSError,
                    RuntimeError,
                ):
                    pass
                pending -= 1
                if self._active_dialog is dialog:
                    if pending == 0:
                        if len(live) == len(factories):
                            status = "Live models loaded."
                        elif live:
                            status = "Showing live models and built-in suggestions."
                        else:
                            status = "Live catalog unavailable. Showing built-in suggestions."
                        dialog.status = status + status_suffix
                    dialog.replace_options(options(live))

            async with asyncio.TaskGroup() as group:
                for name, factory in factories.items():
                    group.create_task(load(name, factory))

        self._catalog_task = self._schedule_bg(refresh())

    def _cycle_recent_model(self, delta: int) -> None:
        if self._is_busy() or len(self._ctx.recent_models) < 2:
            return
        recent = self._ctx.recent_models
        try:
            idx = recent.index(self._ctx.model_id)
        except ValueError:
            idx = 0
        next_model = recent[(idx + delta) % len(recent)]
        self._apply_model_selection(self._ctx.provider_name, next_model)

    def _start_new_session(self) -> None:
        self._close_dialog()
        if self._ctx.conversation:
            self._ctx.conversation = Conversation(
                self._ctx.conversation.store, Path(self._ctx.conversation.workspace)
            )
        self._ctx.state = AgentState()
        self._ctx.policy = PermissionPolicy(
            mode=self._ctx.policy.mode,
            tool_overrides=self._ctx.policy.tool_overrides,
            approval_handler=self._ctx.approval_handler,
        )
        self._storage_failed = False
        self._pending_tool_calls.clear()
        self._transcript.clear()
        self._scroll.reset()
        self._refresh_context_usage()
        self._append_info("Started a new conversation.")

    def _resume_session_by_id(self, session_id: str) -> None:
        self._close_dialog()
        current = self._ctx.conversation
        if not current:
            self._append_error("Session storage unavailable.")
            return
        store = current.store
        try:
            tree = store.load(session_id)
            saved = tree.model()
            if (
                saved.provider != self._ctx.provider_name
                and saved.provider not in self._ctx.available_providers
            ):
                raise SessionError(
                    f"Configure credentials for {saved.provider} before resuming."
                )
            state = tree.resume()
        except (OSError, SessionError) as exc:
            self._append_error(str(exc))
            return
        self._ctx.conversation = Conversation(store, Path(current.workspace), tree)
        self._ctx.state = state
        self._ctx.provider_name = saved.provider
        self._ctx.model_id = saved.model
        if saved.model not in self._ctx.recent_models:
            self._ctx.recent_models.insert(0, saved.model)
        self._ctx.policy = PermissionPolicy(
            mode=self._ctx.policy.mode,
            tool_overrides=self._ctx.policy.tool_overrides,
            approval_handler=self._ctx.approval_handler,
        )
        self._storage_failed = False
        self._restore_transcript()
        self._append_info(
            f"Session {tree.root.id} · entry {tree.active[:12]} · {len(state.messages)} messages"
        )

    def _open_session_dialog(self, *, prefer_latest: bool = False) -> None:
        if self._is_busy():
            self._status_note = "Draft saved · busy"
            self._invalidate()
            return
        current = self._ctx.conversation
        if not current:
            self._append_error("Session storage unavailable.")
            return
        options = build_session_picker_options(
            current.store, active_session_id=current.session_id
        )
        initial_value: str | None = current.session_id
        if initial_value is None and prefer_latest and len(options) > 1:
            for opt in options[1:]:
                if not opt.disabled:
                    initial_value = str(opt.value)
                    break

        def _on_select(value: str) -> None:
            if value == NEW_SESSION_SENTINEL:
                self._start_new_session()
            else:
                self._resume_session_by_id(value)

        dialog = PickerDialog(
            title="Sessions",
            options=options,
            on_select=_on_select,
            on_cancel=self._close_dialog,
            on_invalidate=self._invalidate,
            footer_hint="type to filter · ↑/↓ move · Enter resume · Esc close",
            initial_value=initial_value,
        )
        self._open_dialog(dialog)

    # ------------------------------------------------------------------
    # Interactive Settings (/settings) & Secure API Key Manager (/connect)
    # ------------------------------------------------------------------

    def _llama_cpp_base_url(self) -> str | None:
        ep = self._provider_endpoints.get("llama_cpp")
        if ep is not None and ep.base_url:
            return ep.base_url
        env_url = os.environ.get("LLAMA_CPP_BASE_URL", "").strip()
        return env_url or None

    def _settings_snapshot(self) -> dict[str, Any]:
        return {
            "defaults.provider": self._ctx.provider_name,
            "defaults.model": self._ctx.model_id,
            "defaults.system": self._system,
            "defaults.request_timeout": self._request_timeout,
            "providers.llama_cpp.base_url": self._llama_cpp_base_url(),
            "permissions.mode": self._ctx.policy.mode,
            "context.context_window": self._window,
            "context.max_output_tokens": self._output,
            "context.compact_threshold": self._compact_threshold,
            "context.compact_target": self._compact_target,
            "budget.max_turns": self._max_turns,
            "budget.max_tool_calls": self._max_tool_calls,
            "budget.max_duration_seconds": self._max_duration_seconds,
            "budget.max_total_tokens": self._max_total_tokens,
            "retry.max_retries": self._max_provider_retries,
            "retry.base_delay": self._retry_base_delay,
            "retry.max_delay": self._max_retry_delay_seconds,
            "retry.jitter": self._retry_jitter,
            "logging.level": self._log_level,
        }

    def _apply_and_save_setting(
        self,
        key: str,
        value: Any,
        *,
        reopen: bool = True,
    ) -> str | None:
        parts = key.split(".")
        nested_update: dict[str, Any] = {parts[-1]: value}
        for part in reversed(parts[:-1]):
            nested_update = {part: nested_update}
        try:
            saved_path, _ = save_user_config_updates(
                nested_update,
                user_config_path=self._user_config_path,
            )
        except (ValueError, OSError, ValidationError) as exc:
            return str(exc)

        if key == "defaults.provider" and value is not None:
            prov_str = str(value)
            if prov_str in self._ctx.available_providers:
                self._ctx.provider_name = prov_str
        elif key == "defaults.model" and value is not None:
            model_str = str(value)
            self._ctx.model_id = model_str
            if model_str not in self._ctx.recent_models:
                self._ctx.recent_models.insert(0, model_str)
        elif key == "defaults.system":
            self._system = value
        elif key == "defaults.request_timeout":
            self._request_timeout = value
        elif key == "providers.llama_cpp.base_url":
            existing_ep = self._provider_endpoints.get("llama_cpp")
            self._provider_endpoints["llama_cpp"] = (
                existing_ep.model_copy(update={"base_url": value})
                if existing_ep is not None
                else ProviderEndpointConfig(base_url=value)
            )
            if self._provider_factory_builder is not None:
                llama_key, _ = resolve_api_key(
                    "llama_cpp", env=os.environ, auth_store=self._auth_store
                )
                self._provider_factories["llama_cpp"] = self._provider_factory_builder(
                    "llama_cpp", llama_key
                )
                self._providers.pop("llama_cpp", None)
        elif key == "permissions.mode" and value is not None:
            self._ctx.policy = PermissionPolicy(
                mode=cast(PermissionMode, value),
                tool_overrides=self._ctx.policy.tool_overrides,
                approval_handler=self._ctx.approval_handler,
            )
        elif key == "context.context_window":
            self._window = value
        elif key == "context.max_output_tokens":
            self._output = value
        elif key == "context.compact_threshold" and value is not None:
            self._compact_threshold = float(value)
        elif key == "context.compact_target" and value is not None:
            self._compact_target = float(value)
        elif key == "budget.max_turns":
            self._max_turns = value
        elif key == "budget.max_tool_calls":
            self._max_tool_calls = value
        elif key == "budget.max_duration_seconds":
            self._max_duration_seconds = value
        elif key == "budget.max_total_tokens":
            self._max_total_tokens = value
        elif key == "retry.max_retries" and value is not None:
            self._max_provider_retries = int(value)
        elif key == "retry.base_delay" and value is not None:
            self._retry_base_delay = float(value)
        elif key == "retry.max_delay" and value is not None:
            self._max_retry_delay_seconds = float(value)
        elif key == "retry.jitter" and value is not None:
            self._retry_jitter = bool(value)
        elif key == "logging.level" and value is not None:
            self._log_level = str(value)
            configure_logging(
                level=self._log_level,
                log_file=self._log_file,
                stderr=False,
                secrets=self._auth_store.all_secrets(),
            )

        self._refresh_context_usage()
        shown = "unset" if value is None else value
        self._status_note = f"Saved {key} = {shown}"
        self._append_info(f"Saved {key} = {shown} -> {saved_path}")
        if reopen:
            self._open_settings_dialog(focus_key=key)
        else:
            self._close_dialog()
        return None

    def _open_settings_dialog(self, *, focus_key: str | None = None) -> None:
        if self._is_busy():
            self._status_note = "Draft saved · busy"
            self._invalidate()
            return
        options = build_settings_options(self._settings_snapshot())
        dialog = PickerDialog(
            title=f"Settings ({self._user_config_path.name})",
            options=options,
            on_select=self._edit_setting,
            on_cancel=self._close_dialog,
            on_invalidate=self._invalidate,
            footer_hint="type to filter · ↑/↓ move · Enter edit/toggle · Esc close",
            initial_value=focus_key,
        )
        self._open_dialog(dialog)

    def _edit_setting(self, key: str) -> None:
        snapshot = self._settings_snapshot()

        if key == "retry.jitter":
            self._apply_and_save_setting(key, not self._retry_jitter, reopen=True)
            return

        if key == "permissions.mode":
            opts = [
                PickerOption(
                    value=mode_name,
                    label=mode_name,
                    group="Permission Mode",
                    meta=desc,
                    active=mode_name == self._ctx.policy.mode,
                )
                for mode_name, desc in PERMISSION_MODE_DESCRIPTIONS.items()
            ]
            self._open_dialog(
                PickerDialog(
                    title="Permission Mode",
                    options=opts,
                    on_select=lambda m: (self._apply_and_save_setting(key, m), None)[1],
                    on_cancel=lambda: self._open_settings_dialog(focus_key=key),
                    on_invalidate=self._invalidate,
                    footer_hint="↑/↓ move · Enter save · Esc back",
                    initial_value=self._ctx.policy.mode,
                )
            )
            return

        if key == "defaults.provider":
            opts = [
                PickerOption(
                    value=prov,
                    label=prov,
                    group="Default Provider",
                    meta="active" if prov == self._ctx.provider_name else "",
                    active=prov == self._ctx.provider_name,
                )
                for prov in sorted(PROVIDER_API_KEY_ENV)
            ]
            self._open_dialog(
                PickerDialog(
                    title="Default Provider",
                    options=opts,
                    on_select=lambda p: (self._apply_and_save_setting(key, p), None)[1],
                    on_cancel=lambda: self._open_settings_dialog(focus_key=key),
                    on_invalidate=self._invalidate,
                    footer_hint="↑/↓ move · Enter save · Esc back",
                    initial_value=self._ctx.provider_name,
                )
            )
            return

        if key == "logging.level":
            levels = ("DEBUG", "INFO", "WARNING", "ERROR")
            opts = [
                PickerOption(
                    value=lvl,
                    label=lvl,
                    group="Log Level",
                    active=lvl == self._log_level,
                )
                for lvl in levels
            ]
            self._open_dialog(
                PickerDialog(
                    title="Log Level",
                    options=opts,
                    on_select=lambda lvl: (self._apply_and_save_setting(key, lvl), None)[1],
                    on_cancel=lambda: self._open_settings_dialog(focus_key=key),
                    on_invalidate=self._invalidate,
                    footer_hint="↑/↓ move · Enter save · Esc back",
                    initial_value=self._log_level,
                )
            )
            return

        if key == "providers.llama_cpp.base_url":
            self._open_llama_cpp_base_url_input(
                on_back=lambda: self._open_settings_dialog(focus_key=key)
            )
            return

        # Text / numeric setting -> open InputDialog with validation
        current_val = snapshot.get(key)
        initial_str = "" if current_val is None else str(current_val)
        optional_int_keys = {
            "context.context_window",
            "context.max_output_tokens",
            "budget.max_turns",
            "budget.max_tool_calls",
            "budget.max_total_tokens",
        }
        optional_float_keys = {
            "defaults.request_timeout",
            "budget.max_duration_seconds",
        }
        required_float_keys = {
            "context.compact_threshold",
            "context.compact_target",
            "retry.base_delay",
            "retry.max_delay",
        }

        def _submit(raw_text: str) -> str | None:
            cleaned = raw_text.strip()
            parsed: Any
            if key in optional_int_keys:
                if not cleaned:
                    parsed = None
                else:
                    try:
                        parsed = int(cleaned)
                    except ValueError:
                        return "Enter an integer or leave blank to unset."
            elif key in optional_float_keys:
                if not cleaned:
                    parsed = None
                else:
                    try:
                        parsed = float(cleaned)
                    except ValueError:
                        return "Enter a positive number or leave blank to unset."
            elif key in required_float_keys:
                try:
                    parsed = float(cleaned)
                except ValueError:
                    return "Enter a valid number."
            elif key == "retry.max_retries":
                try:
                    parsed = int(cleaned)
                except ValueError:
                    return "Enter a non-negative integer."
            else:
                parsed = cleaned or None

            return self._apply_and_save_setting(key, parsed, reopen=True)

        desc_hint = (
            "Leave empty to unset / restore default."
            if key
            in (
                *optional_int_keys,
                *optional_float_keys,
                "defaults.system",
                "defaults.model",
            )
            else f"Edit {key} and press Enter to save to {self._user_config_path}."
        )
        self._open_dialog(
            InputDialog(
                title=f"Edit {key}",
                prompt_label=key.split(".")[-1],
                description=desc_hint,
                initial_value=initial_str,
                secret=False,
                on_submit=_submit,
                on_cancel=lambda: self._open_settings_dialog(focus_key=key),
                on_invalidate=self._invalidate,
            )
        )

    def _register_saved_secret(self, secret: str) -> None:
        if isinstance(self._history, _PromptHistory):
            self._history.add_secret(secret)
        if self._ctx.conversation is not None and isinstance(
            self._ctx.conversation.store, JsonlSessionStore
        ):
            existing = self._ctx.conversation.store.secrets
            if secret and secret not in existing:
                self._ctx.conversation.store.secrets = (*existing, secret)

    def _open_llama_cpp_base_url_input(
        self,
        *,
        on_back: Callable[[], None],
    ) -> None:
        current = self._llama_cpp_base_url() or ""
        env_url = os.environ.get("LLAMA_CPP_BASE_URL", "").strip()
        env_note = (
            f" Note: LLAMA_CPP_BASE_URL ({env_url}) is set in shell env and takes precedence."
            if env_url
            else ""
        )

        def _submit_url(raw_url: str) -> str | None:
            cleaned = raw_url.strip()
            if cleaned and not cleaned.startswith(("http://", "https://")):
                return "Base URL must start with http:// or https:// (or leave blank for default)."
            err = self._apply_and_save_setting(
                "providers.llama_cpp.base_url",
                cleaned or None,
                reopen=False,
            )
            if err is not None:
                return err
            on_back()
            return None

        self._open_dialog(
            InputDialog(
                title="llama.cpp Base URL",
                prompt_label="URL",
                description=(
                    "Enter the OpenAI-compatible llama.cpp server URL "
                    "(e.g. http://127.0.0.1:8080/v1). Leave blank for default."
                    f"{env_note}"
                ),
                initial_value=current,
                secret=False,
                on_submit=_submit_url,
                on_cancel=on_back,
                on_invalidate=self._invalidate,
            )
        )

    def _open_connect_dialog(self, *, focus_provider: str | None = None) -> None:
        if self._is_busy():
            self._status_note = "Draft saved · busy"
            self._invalidate()
            return
        if (
            focus_provider is None
            and self._initial_setup == "connect"
            and not self._is_model_configured()
        ):
            self._open_onboarding()
            return
        options = build_connect_provider_options(
            env=os.environ,
            auth_store=self._auth_store,
            llama_cpp_base_url=self._llama_cpp_base_url(),
        )
        dialog = PickerDialog(
            title="Connect Provider (API Keys)",
            options=options,
            on_select=self._on_connect_provider_selected,
            on_cancel=self._close_dialog,
            on_invalidate=self._invalidate,
            footer_hint="↑/↓ move · Enter add/manage key · Esc close",
            initial_value=focus_provider,
        )
        self._open_dialog(dialog)

    def _on_connect_provider_selected(self, provider_name: str) -> None:
        saved = self._auth_store.load()
        if provider_name == "llama_cpp":
            current_url = self._llama_cpp_base_url() or "default (127.0.0.1:8080)"
            actions = [
                PickerOption(
                    value="select_model",
                    label="Select a model for llama_cpp",
                    group="llama_cpp",
                    meta="open model picker",
                ),
                PickerOption(
                    value="base_url",
                    label="Set llama.cpp base URL",
                    group="llama_cpp",
                    meta=current_url,
                ),
                PickerOption(
                    value="update",
                    label=(
                        "Update optional API key for llama_cpp"
                        if provider_name in saved
                        else "Add optional API key for llama_cpp"
                    ),
                    group="llama_cpp",
                    meta=(
                        f"saved ({mask_secret(saved[provider_name])})"
                        if provider_name in saved
                        else "optional"
                    ),
                ),
            ]
            if provider_name in saved:
                actions.append(
                    PickerOption(
                        value="remove",
                        label="Remove saved key for llama_cpp",
                        group="llama_cpp",
                        meta="delete from auth.json",
                    )
                )

            def _handle_llama_action(action: str) -> None:
                if action == "select_model":
                    self._open_model_dialog(preferred_provider="llama_cpp")
                elif action == "base_url":
                    self._open_llama_cpp_base_url_input(
                        on_back=lambda: self._open_connect_dialog(
                            focus_provider="llama_cpp"
                        )
                    )
                elif action == "update":
                    self._open_api_key_input("llama_cpp")
                else:
                    self._remove_provider_api_key("llama_cpp")

            self._open_dialog(
                PickerDialog(
                    title="Configure llama_cpp",
                    options=actions,
                    on_select=_handle_llama_action,
                    on_cancel=lambda: self._open_connect_dialog(
                        focus_provider="llama_cpp"
                    ),
                    on_invalidate=self._invalidate,
                    footer_hint="↑/↓ move · Enter select · Esc back",
                )
            )
            return

        if provider_name in KEYLESS_PROVIDERS:
            actions = [
                PickerOption(
                    value="select_model",
                    label=f"Select a model for {provider_name}",
                    group=f"{provider_name} (keyless)",
                    meta="open model picker",
                ),
                PickerOption(
                    value="update",
                    label=(
                        f"Update optional API key for {provider_name}"
                        if provider_name in saved
                        else f"Add optional API key for {provider_name}"
                    ),
                    group=f"{provider_name} (keyless)",
                    meta=(
                        f"saved ({mask_secret(saved[provider_name])})"
                        if provider_name in saved
                        else "optional"
                    ),
                ),
            ]
            if provider_name in saved:
                actions.append(
                    PickerOption(
                        value="remove",
                        label=f"Remove saved key for {provider_name}",
                        group=f"{provider_name} (keyless)",
                        meta="delete from auth.json",
                    )
                )

            def _handle_keyless_action(action: str) -> None:
                if action == "select_model":
                    self._open_model_dialog(preferred_provider=provider_name)
                elif action == "update":
                    self._open_api_key_input(provider_name)
                else:
                    self._remove_provider_api_key(provider_name)

            self._open_dialog(
                PickerDialog(
                    title=f"Configure {provider_name}",
                    options=actions,
                    on_select=_handle_keyless_action,
                    on_cancel=lambda: self._open_connect_dialog(
                        focus_provider=provider_name
                    ),
                    on_invalidate=self._invalidate,
                    footer_hint="↑/↓ move · Enter select · Esc back",
                )
            )
            return

        resolved_key, key_source = resolve_api_key(
            provider_name, env=os.environ, auth_store=self._auth_store
        )
        if provider_name in saved or key_source == "env":
            masked = mask_secret(saved.get(provider_name) or resolved_key)
            status_tag = (
                f"saved: {masked}" if provider_name in saved else f"env: {masked}"
            )
            actions = [
                PickerOption(
                    value="select_model",
                    label=f"Select a model for {provider_name}",
                    group=f"{provider_name} ({status_tag})",
                    meta="open model picker",
                ),
                PickerOption(
                    value="update",
                    label=(
                        f"Update API key for {provider_name}"
                        if provider_name in saved
                        else f"Save API key for {provider_name}"
                    ),
                    group=f"{provider_name} ({status_tag})",
                    meta="masked input",
                ),
            ]
            if provider_name in saved:
                actions.append(
                    PickerOption(
                        value="remove",
                        label=f"Remove saved key for {provider_name}",
                        group=f"{provider_name} ({status_tag})",
                        meta="delete from auth.json",
                    )
                )

            def _handle_action(action: str) -> None:
                if action == "select_model":
                    self._open_model_dialog(preferred_provider=provider_name)
                elif action == "update":
                    self._open_api_key_input(provider_name)
                else:
                    self._remove_provider_api_key(provider_name)

            self._open_dialog(
                PickerDialog(
                    title=f"Manage {provider_name}",
                    options=actions,
                    on_select=_handle_action,
                    on_cancel=lambda: self._open_connect_dialog(
                        focus_provider=provider_name
                    ),
                    on_invalidate=self._invalidate,
                    footer_hint="↑/↓ move · Enter select · Esc back",
                )
            )
            return

        self._open_api_key_input(provider_name)

    def _open_api_key_input(self, provider_name: str) -> None:
        env_var = PROVIDER_API_KEY_ENV.get(provider_name, "")
        _, source = resolve_api_key(
            provider_name, env=os.environ, auth_store=self._auth_store
        )
        env_note = (
            f" Note: {env_var} is set in shell env and takes precedence."
            if source == "env" and env_var
            else ""
        )

        def _submit_key(raw_key: str) -> str | None:
            cleaned = raw_key.strip()
            if not cleaned:
                return "API key cannot be empty."
            try:
                self._auth_store.set(provider_name, cleaned)
            except (ValueError, OSError) as exc:
                return str(exc)

            self._register_saved_secret(cleaned)
            if self._provider_factory_builder is not None:
                self._provider_factories[provider_name] = (
                    self._provider_factory_builder(provider_name, cleaned)
                )
                self._providers.pop(provider_name, None)
                self._ctx.available_providers = frozenset(
                    {*self._ctx.available_providers, provider_name}
                )
            masked = mask_secret(cleaned)
            self._status_note = f"Saved {provider_name} key"
            self._append_info(
                f"Saved API key for {provider_name} ({masked}) in {self._auth_store.path} (0600)."
            )
            if not self._is_model_configured():
                self._open_model_dialog(preferred_provider=provider_name)
            else:
                self._open_connect_dialog(focus_provider=provider_name)
            return None

        self._open_dialog(
            InputDialog(
                title=f"Connect {provider_name}",
                prompt_label="API key",
                description=(
                    f"Input is masked and saved privately (0600) to {self._auth_store.path}."
                    f"{env_note}"
                ),
                secret=True,
                on_submit=_submit_key,
                on_cancel=lambda: self._open_connect_dialog(
                    focus_provider=provider_name
                ),
                on_invalidate=self._invalidate,
                footer_hint="Enter save securely · Esc back",
            )
        )

    def _remove_provider_api_key(self, provider_name: str) -> None:
        removed = self._auth_store.delete(provider_name)
        if removed:
            env_key, source = resolve_api_key(provider_name, env=os.environ)
            if not env_key and provider_name != self._ctx.provider_name:
                self._provider_factories.pop(provider_name, None)
                self._ctx.available_providers = frozenset(
                    p for p in self._ctx.available_providers if p != provider_name
                )
            self._status_note = f"Removed {provider_name} key"
            note = " (shell env var still active)" if source == "env" else ""
            self._append_info(f"Removed saved API key for {provider_name}{note}.")
        self._open_connect_dialog(focus_provider=provider_name)

    # ------------------------------------------------------------------
    # Interactive MCP Server Manager (/mcp) & Global Skills Manager (/skill)
    # ------------------------------------------------------------------

    def _schedule_bg(self, coro: Coroutine[Any, Any, Any]) -> asyncio.Task[Any] | None:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            coro.close()
            return None
        task = loop.create_task(coro)
        self._bg_tasks.add(task)
        task.add_done_callback(self._bg_tasks.discard)
        return task

    def _refresh_open_mcp_dialog(self, *, focus_server: str | None = None) -> None:
        if (
            isinstance(self._active_dialog, PickerDialog)
            and self._active_dialog.title.startswith("MCP Servers")
        ):
            self._open_mcp_dialog(focus_server=focus_server)

    def _open_mcp_dialog(self, *, focus_server: str | None = None) -> None:
        if self._is_busy():
            self._status_note = "Draft saved · busy"
            self._invalidate()
            return
        infos = (
            self._ctx.mcp_manager.list_servers()
            if self._ctx.mcp_manager is not None
            else []
        )
        options = build_mcp_picker_options(
            self._mcp_configs,
            infos,
            connecting=frozenset(self._connecting_mcps),
        )
        initial = ("server", focus_server) if focus_server is not None else None
        dialog = PickerDialog(
            title=f"MCP Servers ({self._user_config_path.name})",
            options=options,
            on_select=self._on_mcp_picker_selected,
            on_cancel=self._close_dialog,
            on_invalidate=self._invalidate,
            footer_hint="↑/↓ move · Enter add/manage · Esc close",
            initial_value=initial,
        )
        self._open_dialog(dialog)

    def _on_mcp_picker_selected(self, selection: Any) -> None:
        if selection == MCP_ADD_SENTINEL:
            self._open_mcp_add_name_input()
            return
        if selection == MCP_RECONNECT_ALL_SENTINEL:
            self._reconnect_all_mcps()
            return
        if isinstance(selection, tuple) and len(selection) == 2 and selection[0] == "server":
            self._open_mcp_server_actions(str(selection[1]))

    def _open_mcp_add_name_input(self) -> None:
        def _submit_name(raw: str) -> str | None:
            try:
                name = _validate_mcp_server_name(raw)
            except ValueError as exc:
                return str(exc)
            if name in self._mcp_configs:
                return f"MCP server {name!r} already exists. Select it from the list to edit."
            self._open_mcp_add_transport_picker(name)
            return None

        self._open_dialog(
            InputDialog(
                title="Add MCP Server (1/4 · Name)",
                prompt_label="Name",
                description=(
                    "Short identifier for this MCP server (e.g. docs, github, fetch). "
                    "Tools are namespaced as mcp__<name>__<tool>."
                ),
                on_submit=_submit_name,
                on_cancel=self._open_mcp_dialog,
                on_invalidate=self._invalidate,
                footer_hint="Enter next · Esc back",
            )
        )

    def _open_mcp_add_transport_picker(self, name: str) -> None:
        self._open_dialog(
            PickerDialog(
                title=f"Add MCP '{name}' (2/4 · Transport)",
                options=build_mcp_transport_options(),
                on_select=lambda transport: self._open_mcp_add_target_input(
                    name, str(transport)
                ),
                on_cancel=self._open_mcp_add_name_input,
                on_invalidate=self._invalidate,
                footer_hint="↑/↓ choose transport · Enter next · Esc back",
            )
        )

    def _open_mcp_add_target_input(self, name: str, transport: str) -> None:
        if transport == "http":
            def _submit_url(raw: str) -> str | None:
                cleaned = raw.strip()
                if not cleaned.startswith(("http://", "https://")):
                    return "Server URL must start with http:// or https://."
                self._open_mcp_add_kv_input(name, transport="http", url=cleaned)
                return None

            self._open_dialog(
                InputDialog(
                    title=f"Add MCP '{name}' (3/4 · Server URL)",
                    prompt_label="URL",
                    description="Streamable HTTP MCP endpoint URL (e.g. https://mcp.example.com/mcp).",
                    on_submit=_submit_url,
                    on_cancel=lambda: self._open_mcp_add_transport_picker(name),
                    on_invalidate=self._invalidate,
                    footer_hint="Enter next · Esc back",
                )
            )
            return

        def _submit_cmd(raw: str) -> str | None:
            try:
                command, args = _parse_mcp_command_line(raw)
            except ValueError as exc:
                return str(exc)
            self._open_mcp_add_kv_input(
                name, transport="stdio", command=command, args=args
            )
            return None

        self._open_dialog(
            InputDialog(
                title=f"Add MCP '{name}' (3/4 · Command)",
                prompt_label="Cmd",
                description=(
                    "Full stdio command and arguments "
                    "(e.g. uvx mcp-server-fetch or npx -y @modelcontextprotocol/server-github)."
                ),
                on_submit=_submit_cmd,
                on_cancel=lambda: self._open_mcp_add_transport_picker(name),
                on_invalidate=self._invalidate,
                footer_hint="Enter next · Esc back",
            )
        )

    def _open_mcp_add_kv_input(
        self,
        name: str,
        *,
        transport: str,
        command: str | None = None,
        args: list[str] | None = None,
        url: str | None = None,
    ) -> None:
        is_http = transport == "http"
        label = "HTTP headers" if is_http else "environment variables"
        prompt = "Headers" if is_http else "Env"
        example = (
            "Authorization=Bearer tok, X-Org=acme"
            if is_http
            else "GITHUB_TOKEN=ghp_..., MODE=read"
        )

        def _submit_kv(raw: str) -> str | None:
            try:
                pairs = _parse_mcp_kv_pairs(raw, label=label)
            except ValueError as exc:
                return str(exc)
            try:
                cfg = (
                    McpServerConfig(url=url, headers=pairs, enabled=True)
                    if is_http
                    else McpServerConfig(
                        command=command,
                        args=list(args or ()),
                        env=pairs,
                        enabled=True,
                    )
                )
            except ValidationError as exc:
                return str(exc)
            err = self._save_mcp_server_config(name, cfg)
            if err is not None:
                return err
            self._open_mcp_dialog(focus_server=name)
            return None

        self._open_dialog(
            InputDialog(
                title=f"Add MCP '{name}' (4/4 · Optional {prompt})",
                prompt_label=prompt,
                description=(
                    f"Optional KEY=VALUE pairs separated by commas (e.g. {example}). "
                    "Leave blank for none."
                ),
                on_submit=_submit_kv,
                on_cancel=lambda: self._open_mcp_add_target_input(name, transport),
                on_invalidate=self._invalidate,
                footer_hint="Enter save & connect · Esc back",
            )
        )

    def _save_mcp_server_config(
        self,
        name: str,
        new_cfg: McpServerConfig | None,
        *,
        sync_live: bool = True,
    ) -> str | None:
        prev_cfg = self._mcp_configs.get(name)
        update_val = _mcp_config_to_toml_update(new_cfg, prev_cfg)
        try:
            saved_path, _ = save_user_config_updates(
                {"mcp_servers": {name: update_val}},
                user_config_path=self._user_config_path,
            )
        except (ValueError, OSError, ValidationError) as exc:
            return str(exc)

        if new_cfg is None:
            self._mcp_configs.pop(name, None)
            self._status_note = f"Removed MCP '{name}'"
            self._append_info(f"Removed MCP server '{name}' from {saved_path}.")
        else:
            self._mcp_configs[name] = new_cfg
            for secret_val in (*new_cfg.env.values(), *new_cfg.headers.values()):
                if len(secret_val) >= 8:
                    self._register_saved_secret(secret_val)
            action_word = "Saved" if prev_cfg is None else "Updated"
            state_note = "connecting…" if new_cfg.enabled else "disabled"
            self._status_note = f"{action_word} MCP '{name}' ({state_note})"
            self._append_info(
                f"{action_word} MCP server '{name}' ({new_cfg.transport}) -> {saved_path}."
            )

        if sync_live:
            self._schedule_bg(self._sync_mcp_server_live(name, new_cfg))
        return None

    async def _sync_mcp_server_live(
        self,
        name: str,
        cfg: McpServerConfig | None,
    ) -> McpServerInfo | None:
        manager = self._ctx.mcp_manager
        if manager is None:
            return None

        if cfg is None or not cfg.enabled:
            self._connecting_mcps.discard(name)
            removed = await manager.disconnect_server(name, self._ctx.tools)
            self._refresh_context_usage()
            if removed:
                self._status_note = f"Disconnected MCP '{name}'"
                self._append_info(f"Disconnected MCP server '{name}'.")
            self._refresh_open_mcp_dialog(
                focus_server=name if cfg is not None else None
            )
            self._invalidate()
            return None

        self._connecting_mcps.add(name)
        self._refresh_open_mcp_dialog(focus_server=name)
        self._invalidate()
        try:
            info = await manager.reconnect_server(
                name,
                cfg,
                self._ctx.tools,
                default_cwd=self._runtime.workspace_root,
            )
        finally:
            self._connecting_mcps.discard(name)

        self._refresh_context_usage()
        if info.error:
            self._status_note = f"MCP '{name}' failed"
            self._append_info(f"warning: MCP server '{name}' failed: {info.error}")
        else:
            count = len(info.tools)
            unit = "tool" if count == 1 else "tools"
            self._status_note = f"Connected MCP '{name}' ({count} {unit})"
            self._append_info(
                f"Connected MCP server '{name}' ({count} {unit}): "
                + (", ".join(info.tools) if info.tools else "none")
            )
        self._refresh_open_mcp_dialog(focus_server=name)
        self._invalidate()
        return info

    def _reconnect_all_mcps(self) -> None:
        enabled_items = [
            (name, cfg) for name, cfg in self._mcp_configs.items() if cfg.enabled
        ]
        if not enabled_items:
            self._status_note = "No enabled MCP servers"
            self._open_mcp_dialog()
            return

        async def _run_all() -> None:
            for name, cfg in enabled_items:
                await self._sync_mcp_server_live(name, cfg)

        self._status_note = f"Reconnecting {len(enabled_items)} MCP server(s)…"
        self._schedule_bg(_run_all())
        self._open_mcp_dialog()

    def _open_mcp_server_actions(self, name: str) -> None:
        cfg = self._mcp_configs.get(name)
        info = (
            self._ctx.mcp_manager.get_info(name)
            if self._ctx.mcp_manager is not None
            else None
        )
        actions = build_mcp_server_actions(name, cfg, info)
        if not actions:
            self._open_mcp_dialog()
            return

        def _handle(action: str) -> None:
            if action == "inspect":
                self._inspect_mcp_server(name)
            elif action == "reconnect":
                current = self._mcp_configs.get(name)
                if current is not None:
                    self._schedule_bg(self._sync_mcp_server_live(name, current))
                self._open_mcp_dialog(focus_server=name)
            elif action == "toggle":
                self._toggle_mcp_server(name)
            elif action == "edit_target":
                self._edit_mcp_server_target(name)
            elif action == "edit_kv":
                self._edit_mcp_server_kv(name)
            elif action == "remove":
                self._save_mcp_server_config(name, None)
                self._open_mcp_dialog()
            elif action == "disconnect":
                self._schedule_bg(self._sync_mcp_server_live(name, None))
                self._open_mcp_dialog()

        self._open_dialog(
            PickerDialog(
                title=f"Manage MCP: {name}",
                options=actions,
                on_select=_handle,
                on_cancel=lambda: self._open_mcp_dialog(focus_server=name),
                on_invalidate=self._invalidate,
                footer_hint="↑/↓ move · Enter select · Esc back",
            )
        )

    def _inspect_mcp_server(self, name: str) -> None:
        cfg = self._mcp_configs.get(name)
        info = (
            self._ctx.mcp_manager.get_info(name)
            if self._ctx.mcp_manager is not None
            else None
        )
        lines: list[str] = [f"Server: {name}"]
        if cfg is not None:
            lines.append(f"Transport: {cfg.transport}")
            lines.append(f"Enabled: {'yes' if cfg.enabled else 'no'}")
            if cfg.url:
                lines.append(f"URL: {cfg.url}")
                if cfg.headers:
                    masked_headers = ", ".join(
                        f"{k}={mask_secret(v)}" for k, v in cfg.headers.items()
                    )
                    lines.append(f"Headers: {masked_headers}")
            else:
                cmd_str = " ".join([cfg.command or "", *cfg.args]).strip()
                lines.append(f"Command: {cmd_str}")
                if cfg.env:
                    masked_env = ", ".join(
                        f"{k}={mask_secret(v)}" for k, v in cfg.env.items()
                    )
                    lines.append(f"Env: {masked_env}")
            if cfg.timeout is not None:
                lines.append(f"Timeout: {cfg.timeout}s")
        if info is not None:
            if info.server_name:
                ver = f" {info.server_version}" if info.server_version else ""
                lines.append(f"Remote identity: {info.server_name}{ver}")
            if info.error:
                lines.append(f"Status: error\n\n{info.error}")
            else:
                lines.append(f"Status: connected ({len(info.tools)} tool(s))")
                if info.tools:
                    lines.append("")
                    lines.append("Discovered tools:")
                    for tool_name in info.tools:
                        lines.append(f"  - {tool_name}")
        else:
            lines.append("Status: disconnected")

        self._close_dialog()
        self._review.show(
            Review(
                f"MCP: {name}",
                Text(sanitize_terminal_text("\n".join(lines))),
            ),
            full=True,
        )
        self._invalidate()

    def _toggle_mcp_server(self, name: str) -> None:
        cfg = self._mcp_configs.get(name)
        if cfg is None:
            self._open_mcp_dialog()
            return
        updated = cfg.model_copy(update={"enabled": not cfg.enabled})
        self._save_mcp_server_config(name, updated)
        self._open_mcp_dialog(focus_server=name)

    def _edit_mcp_server_target(self, name: str) -> None:
        cfg = self._mcp_configs.get(name)
        if cfg is None:
            self._open_mcp_dialog()
            return

        if cfg.transport == "http":
            def _submit_url(raw: str) -> str | None:
                cleaned = raw.strip()
                if not cleaned.startswith(("http://", "https://")):
                    return "Server URL must start with http:// or https://."
                updated = cfg.model_copy(update={"url": cleaned})
                err = self._save_mcp_server_config(name, updated)
                if err is not None:
                    return err
                self._open_mcp_dialog(focus_server=name)
                return None

            self._open_dialog(
                InputDialog(
                    title=f"Edit URL for '{name}'",
                    prompt_label="URL",
                    description="Streamable HTTP endpoint URL (http:// or https://).",
                    initial_value=cfg.url or "",
                    on_submit=_submit_url,
                    on_cancel=lambda: self._open_mcp_server_actions(name),
                    on_invalidate=self._invalidate,
                )
            )
            return

        initial_cmd = shlex.join([cfg.command or "", *cfg.args]) if cfg.command else ""

        def _submit_cmd(raw: str) -> str | None:
            try:
                command, args = _parse_mcp_command_line(raw)
            except ValueError as exc:
                return str(exc)
            updated = cfg.model_copy(update={"command": command, "args": args})
            err = self._save_mcp_server_config(name, updated)
            if err is not None:
                return err
            self._open_mcp_dialog(focus_server=name)
            return None

        self._open_dialog(
            InputDialog(
                title=f"Edit Command for '{name}'",
                prompt_label="Cmd",
                description="Full stdio command and arguments.",
                initial_value=initial_cmd,
                on_submit=_submit_cmd,
                on_cancel=lambda: self._open_mcp_server_actions(name),
                on_invalidate=self._invalidate,
            )
        )

    def _edit_mcp_server_kv(self, name: str) -> None:
        cfg = self._mcp_configs.get(name)
        if cfg is None:
            self._open_mcp_dialog()
            return

        is_http = cfg.transport == "http"
        label = "HTTP headers" if is_http else "environment variables"
        prompt = "Headers" if is_http else "Env"
        initial = _format_mcp_kv_pairs(cfg.headers if is_http else cfg.env)

        def _submit_kv(raw: str) -> str | None:
            try:
                pairs = _parse_mcp_kv_pairs(raw, label=label)
            except ValueError as exc:
                return str(exc)
            field_name = "headers" if is_http else "env"
            updated = cfg.model_copy(update={field_name: pairs})
            err = self._save_mcp_server_config(name, updated)
            if err is not None:
                return err
            self._open_mcp_dialog(focus_server=name)
            return None

        self._open_dialog(
            InputDialog(
                title=f"Edit {prompt} for '{name}'",
                prompt_label=prompt,
                description="KEY=VALUE pairs separated by commas. Leave blank to clear all.",
                initial_value=initial,
                on_submit=_submit_kv,
                on_cancel=lambda: self._open_mcp_server_actions(name),
                on_invalidate=self._invalidate,
            )
        )

    # ------------------------------------------------------------------
    # Interactive Global & Workspace Skills Manager (/skill, /skills)
    # ------------------------------------------------------------------

    def _reload_skills(self) -> list[SkillMetadata]:
        fresh = SkillRegistry.discover(
            workspace=self._runtime.workspace_root,
            user_dir=self._user_skills_dir,
            extra_dirs=self._extra_skill_dirs,
        )
        if self._ctx.skills is None:
            self._ctx.skills = fresh
        else:
            self._ctx.skills.replace_from(fresh)

        if len(self._ctx.skills) > 0:
            self._ctx.tools.register(
                make_load_skill_tool(self._ctx.skills),
                overwrite=True,
            )
        else:
            self._ctx.tools.unregister("load_skill")

        refreshed_active: dict[str, LoadedSkill] = {}
        for key, prev in self._ctx.active_skills.items():
            if self._ctx.skills.get(prev.metadata.name) is not None:
                try:
                    loaded = self._ctx.skills.load(prev.metadata.name)
                except (KeyError, ValueError, OSError):
                    continue
                refreshed_active[key] = loaded
        self._ctx.active_skills = refreshed_active
        self._refresh_context_usage()
        return self._ctx.skills.list_skills()

    def _open_skills_dialog(self, *, focus_skill: str | None = None) -> None:
        if self._is_busy():
            self._status_note = "Draft saved · busy"
            self._invalidate()
            return
        registry = self._ctx.skills
        if registry is None:
            registry = SkillRegistry()
            self._ctx.skills = registry
        options = build_skills_picker_options(
            registry,
            active_skills=frozenset(self._ctx.active_skills.keys()),
            user_skills_dir=self._user_skills_dir,
        )
        initial = ("skill", focus_skill) if focus_skill is not None else None
        dialog = PickerDialog(
            title="Skills (Global & Workspace)",
            options=options,
            on_select=self._on_skills_picker_selected,
            on_cancel=self._close_dialog,
            on_invalidate=self._invalidate,
            footer_hint="↑/↓ move · Enter add/manage · Esc close",
            initial_value=initial,
        )
        self._open_dialog(dialog)

    def _on_skills_picker_selected(self, selection: Any) -> None:
        if selection == SKILL_CREATE_SENTINEL:
            self._open_skill_create_name_input()
            return
        if selection == SKILL_IMPORT_SENTINEL:
            self._open_skill_import_input()
            return
        if selection == SKILL_RELOAD_SENTINEL:
            skills = self._reload_skills()
            self._status_note = f"Reloaded {len(skills)} skill(s)"
            self._append_info(f"Reloaded {len(skills)} skill(s) from disk.")
            self._open_skills_dialog()
            return
        if selection == SKILL_CLEAR_SENTINEL:
            count = len(self._ctx.active_skills)
            self._ctx.active_skills.clear()
            self._refresh_context_usage()
            self._status_note = f"Deactivated {count} skill(s)"
            self._append_info(f"Deactivated {count} active skill(s).")
            self._open_skills_dialog()
            return
        if isinstance(selection, tuple) and len(selection) == 2 and selection[0] == "skill":
            self._open_skill_actions(str(selection[1]))

    def _open_skill_create_name_input(self) -> None:
        def _submit_name(raw: str) -> str | None:
            try:
                slug = validate_skill_name(raw)
            except ValueError as exc:
                return str(exc)
            if (self._user_skills_dir / slug).exists():
                return (
                    f"Global skill {slug!r} already exists. "
                    "Select it from the list to edit."
                )
            self._open_skill_create_desc_input(slug)
            return None

        self._open_dialog(
            InputDialog(
                title="Create Global Skill (1/3 · Name)",
                prompt_label="Name",
                description=(
                    f"Slug for the new global skill saved in {self._user_skills_dir} "
                    "(e.g. pr-review, sql-style)."
                ),
                on_submit=_submit_name,
                on_cancel=self._open_skills_dialog,
                on_invalidate=self._invalidate,
                footer_hint="Enter next · Esc back",
            )
        )

    def _open_skill_create_desc_input(
        self,
        name: str,
        *,
        initial_description: str = "",
        initial_instructions: str = "",
        overwrite: bool = False,
        on_back: Callable[[], None] | None = None,
    ) -> None:
        step_title = (
            f"Edit Global Skill '{name}' (1/2 · Description)"
            if overwrite
            else f"Create Global Skill '{name}' (2/3 · Description)"
        )

        def _submit_desc(raw: str) -> str | None:
            cleaned = " ".join(raw.splitlines()).strip()
            if not cleaned:
                return "Description cannot be empty."
            self._open_skill_create_body_input(
                name,
                cleaned,
                initial_instructions=initial_instructions,
                overwrite=overwrite,
            )
            return None

        self._open_dialog(
            InputDialog(
                title=step_title,
                prompt_label="Desc",
                description="Short one-line description shown in /skills and the load_skill tool.",
                initial_value=initial_description,
                on_submit=_submit_desc,
                on_cancel=on_back or self._open_skill_create_name_input,
                on_invalidate=self._invalidate,
                footer_hint="Enter next · Esc back",
            )
        )

    def _open_skill_create_body_input(
        self,
        name: str,
        description: str,
        *,
        initial_instructions: str = "",
        overwrite: bool = False,
    ) -> None:
        step_title = (
            f"Edit Global Skill '{name}' (2/2 · Instructions)"
            if overwrite
            else f"Create Global Skill '{name}' (3/3 · Instructions)"
        )

        def _submit_body(raw: str) -> str | None:
            cleaned = raw.strip()
            if not cleaned:
                return "Instructions cannot be empty."
            try:
                meta = create_global_skill(
                    name,
                    description,
                    cleaned,
                    skills_dir=self._user_skills_dir,
                    overwrite=overwrite,
                )
            except (ValueError, OSError) as exc:
                return str(exc)
            self._reload_skills()
            verb = "Updated" if overwrite else "Created"
            self._status_note = f"{verb} global skill '{meta.name}'"
            self._append_info(
                f"{verb} global skill '{meta.name}' -> {meta.path}"
            )
            self._open_skills_dialog(focus_skill=meta.name)
            return None

        self._open_dialog(
            InputDialog(
                title=step_title,
                prompt_label="Prompt",
                description=(
                    f"Markdown instructions for SKILL.md (saved to {self._user_skills_dir / name / 'SKILL.md'})."
                ),
                initial_value=initial_instructions,
                on_submit=_submit_body,
                on_cancel=lambda: self._open_skill_create_desc_input(
                    name,
                    initial_description=description,
                    initial_instructions=initial_instructions,
                    overwrite=overwrite,
                ),
                on_invalidate=self._invalidate,
                footer_hint="Enter save · Esc back",
            )
        )

    def _open_skill_import_input(self) -> None:
        def _submit_source(raw: str) -> str | None:
            cleaned = raw.strip()
            if not cleaned:
                return "Enter a local directory, SKILL.md file path, or Git URL."

            is_git = cleaned.startswith(
                ("https://", "http://", "ssh://", "git@", "github:")
            )
            if is_git:
                async def _import_remote() -> None:
                    try:
                        installed = await asyncio.to_thread(
                            install_global_skill,
                            cleaned,
                            skills_dir=self._user_skills_dir,
                            overwrite=True,
                        )
                    except (ValueError, OSError, RuntimeError) as exc:
                        self._status_note = "Skill import failed"
                        self._append_info(f"warning: skill import failed: {exc}")
                        self._invalidate()
                        return
                    self._reload_skills()
                    names = ", ".join(m.name for m in installed)
                    self._status_note = f"Imported {len(installed)} global skill(s)"
                    self._append_info(
                        f"Imported global skill(s): {names} -> {self._user_skills_dir}"
                    )
                    if (
                        isinstance(self._active_dialog, PickerDialog)
                        and self._active_dialog.title.startswith("Skills")
                    ):
                        self._open_skills_dialog(focus_skill=installed[0].name)
                    self._invalidate()

                task = self._schedule_bg(_import_remote())
                if task is not None:
                    self._status_note = "Importing skill from Git…"
                    self._open_skills_dialog()
                    return None

            try:
                installed = install_global_skill(
                    cleaned,
                    skills_dir=self._user_skills_dir,
                    overwrite=True,
                )
            except (ValueError, OSError, RuntimeError) as exc:
                return str(exc)

            self._reload_skills()
            names = ", ".join(m.name for m in installed)
            self._status_note = f"Imported {len(installed)} global skill(s)"
            self._append_info(
                f"Imported global skill(s): {names} -> {self._user_skills_dir}"
            )
            self._open_skills_dialog(focus_skill=installed[0].name)
            return None

        self._open_dialog(
            InputDialog(
                title="Import Global Skill",
                prompt_label="Source",
                description=(
                    "Local skill folder, SKILL.md path, or Git URL "
                    "(e.g. ~/.agents/skills/my-skill or github:owner/repo)."
                ),
                on_submit=_submit_source,
                on_cancel=self._open_skills_dialog,
                on_invalidate=self._invalidate,
                footer_hint="Enter import · Esc back",
            )
        )

    def _open_skill_actions(self, skill_name: str) -> None:
        registry = self._ctx.skills
        meta = registry.get(skill_name) if registry is not None else None
        if meta is None:
            self._open_skills_dialog()
            return
        is_active = meta.name.lower() in self._ctx.active_skills
        actions = build_skill_actions(meta, is_active=is_active)

        def _handle(action: str) -> None:
            if action == "toggle":
                self._toggle_skill_active(meta.name)
            elif action == "view":
                self._inspect_skill(meta.name)
            elif action == "edit":
                self._open_skill_edit_dialog(meta.name)
            elif action == "promote":
                self._promote_skill_to_global(meta.name)
            elif action == "remove":
                self._remove_global_skill(meta.name)

        self._open_dialog(
            PickerDialog(
                title=f"Manage Skill: {meta.name}",
                options=actions,
                on_select=_handle,
                on_cancel=lambda: self._open_skills_dialog(focus_skill=meta.name),
                on_invalidate=self._invalidate,
                footer_hint="↑/↓ move · Enter select · Esc back",
            )
        )

    def _toggle_skill_active(self, skill_name: str) -> None:
        registry = self._ctx.skills
        if registry is None:
            return
        key = skill_name.strip().lower()
        if key in self._ctx.active_skills:
            removed = self._ctx.active_skills.pop(key)
            self._refresh_context_usage()
            self._status_note = f"Deactivated skill '{removed.metadata.name}'"
            self._append_info(f"Deactivated skill '{removed.metadata.name}'.")
            self._open_skills_dialog(focus_skill=removed.metadata.name)
            return
        try:
            loaded = registry.load(skill_name)
        except (KeyError, ValueError, OSError) as exc:
            self._append_info(f"warning: could not load skill '{skill_name}': {exc}")
            self._open_skills_dialog()
            return
        self._ctx.active_skills[loaded.metadata.name.lower()] = loaded
        self._refresh_context_usage()
        self._status_note = f"Activated skill '{loaded.metadata.name}'"
        self._append_info(
            f"Activated skill '{loaded.metadata.name}' ({loaded.metadata.source})."
        )
        self._open_skills_dialog(focus_skill=loaded.metadata.name)

    def _inspect_skill(self, skill_name: str) -> None:
        registry = self._ctx.skills
        if registry is None:
            return
        try:
            loaded = registry.load(skill_name)
        except (KeyError, ValueError, OSError) as exc:
            self._append_info(f"warning: could not read skill '{skill_name}': {exc}")
            self._open_skills_dialog()
            return
        meta = loaded.metadata
        lines = [
            f"Skill: {meta.name}",
            f"Source: {meta.source}",
            f"Path: {meta.path}",
            f"Description: {meta.description}",
        ]
        if meta.resources:
            lines.append(f"Resources: {', '.join(meta.resources)}")
        lines.extend(["", loaded.instructions])
        self._close_dialog()
        self._review.show(
            Review(
                f"Skill: {meta.name}",
                Text(sanitize_terminal_text("\n".join(lines))),
            ),
            full=True,
        )
        self._invalidate()

    def _open_skill_edit_dialog(self, skill_name: str) -> None:
        registry = self._ctx.skills
        if registry is None:
            return
        try:
            loaded = registry.load(skill_name)
        except (KeyError, ValueError, OSError) as exc:
            self._append_info(f"warning: could not read skill '{skill_name}': {exc}")
            self._open_skills_dialog()
            return
        self._open_skill_create_desc_input(
            loaded.metadata.root.name,
            initial_description=loaded.metadata.description,
            initial_instructions=loaded.instructions,
            overwrite=True,
            on_back=lambda: self._open_skill_actions(loaded.metadata.name),
        )

    def _promote_skill_to_global(self, skill_name: str) -> None:
        registry = self._ctx.skills
        meta = registry.get(skill_name) if registry is not None else None
        if meta is None:
            self._open_skills_dialog()
            return
        try:
            installed = install_global_skill(
                str(meta.root),
                skills_dir=self._user_skills_dir,
                name_override=meta.name,
                overwrite=True,
            )
        except (ValueError, OSError, RuntimeError) as exc:
            self._append_info(f"warning: could not copy skill '{meta.name}': {exc}")
            self._open_skills_dialog(focus_skill=meta.name)
            return
        self._reload_skills()
        self._status_note = f"Copied '{meta.name}' to global skills"
        self._append_info(
            f"Copied skill '{meta.name}' to global skills -> {installed[0].path}"
        )
        self._open_skills_dialog(focus_skill=meta.name)

    def _remove_global_skill(self, skill_name: str) -> None:
        try:
            removed_dir = remove_global_skill(
                skill_name,
                skills_dir=self._user_skills_dir,
            )
        except (KeyError, ValueError, OSError) as exc:
            self._append_info(f"warning: could not remove skill '{skill_name}': {exc}")
            self._open_skills_dialog()
            return
        self._ctx.active_skills.pop(skill_name.strip().lower(), None)
        self._reload_skills()
        self._status_note = f"Removed global skill '{skill_name}'"
        self._append_info(f"Removed global skill '{skill_name}' ({removed_dir}).")
        self._open_skills_dialog()

    # ------------------------------------------------------------------
    # Approvals (with draft preservation) & Agent events
    # ------------------------------------------------------------------

    def bind_interactive_tools(self) -> None:
        """Bind interactive ``todo_write`` (state-synced) and ``ask_user`` tools."""
        self._ctx.tools.register(
            make_todo_write_tool(on_update=self._update_todos),
            overwrite=True,
        )
        self._ctx.tools.register(
            make_ask_user_tool(self._request_user_answer),
            overwrite=True,
        )
        self._refresh_context_usage()

    async def _request_user_answer(self, args: AskUserArgs) -> str:
        self._review.show(None)

        def _render_question(width: int) -> str:
            renderer, buf = capture_renderer(width)
            renderer.render_question_box(args)
            return buf.getvalue()

        self._append_render_block(_render_question)

        saved_draft = DraftSnapshot(
            text=self._input_buffer.text,
            cursor_position=self._input_buffer.cursor_position,
        )
        loop = asyncio.get_running_loop()
        self._question_future = loop.create_future()
        self._question_options = list(args.options) if args.options else None
        self._stop_spinner()
        self._activity.enter_question()
        self._input_buffer.reset()
        self._scroll.auto_scroll = True
        self._invalidate()
        try:
            return await self._question_future
        finally:
            self._question_future = None
            self._question_options = None
            self._activity.exit_question()
            cursor = min(saved_draft.cursor_position, len(saved_draft.text))
            self._input_buffer.set_document(
                Document(saved_draft.text, cursor_position=cursor),
                bypass_readonly=True,
            )
            if self._is_busy():
                self._start_spinner()
            self._invalidate()

    async def _request_approval(self, call: ToolCallBlock) -> ApprovalOutcome:
        can_read = self._ctx.policy.resolve_action("read_file") == "allow"
        doc = await approval_review(call, self._runtime, can_read=can_read)
        self._review.show(
            doc,
            full=self._app.output.get_size().rows < 34 and self._terminal_width() < 148,
        )
        self._transcript.clear_preview()
        saved_draft = DraftSnapshot(
            text=self._input_buffer.text,
            cursor_position=self._input_buffer.cursor_position,
        )
        loop = asyncio.get_running_loop()
        self._approval_future = loop.create_future()
        self._stop_spinner()
        self._activity.enter_approval()
        self._input_buffer.reset()
        self._scroll.auto_scroll = True
        self._invalidate()
        try:
            while True:
                choice = await self._approval_future
                if choice == "deny" or doc.snapshot is None:
                    return choice
                fresh = await approval_review(call, self._runtime, can_read=can_read)
                if fresh.snapshot == doc.snapshot:
                    reviewed_write.set(doc.snapshot)
                    return choice
                if fresh.snapshot is None:
                    self._append_error(
                        "File changed and the preview is no longer available. Edit denied."
                    )
                    return "deny"
                doc = fresh
                doc.title = "Changed on disk · review again · " + doc.title
                self._review.show(doc, full=True)
                self._approval_future = loop.create_future()
                self._invalidate()
        finally:
            self._review.show(None)
            self._approval_future = None
            self._activity.exit_approval()
            cursor = min(saved_draft.cursor_position, len(saved_draft.text))
            self._input_buffer.set_document(
                Document(saved_draft.text, cursor_position=cursor),
                bypass_readonly=True,
            )
            if self._is_busy():
                self._start_spinner()
            self._invalidate()

    def _handle_event(self, event: AgentEvent) -> None:
        self._activity.on_event(event)
        match event:
            case TurnStartedEvent():
                self._invalidate()
                return

            case AgentTextDeltaEvent(text=delta):
                safe = sanitize_terminal_text(delta)
                if safe:
                    self._md_stream.append(safe)
                    self._schedule_preview()
                return

            case MessageCompletedEvent(message=msg):
                self._finish_preview(msg.text)
                self._refresh_context_usage()
                return

            case ToolExecutionStartedEvent(tool_call=call):
                self._finish_preview()
                self._pending_tool_calls[call.id] = call
                renderer, buf = capture_renderer(self._transcript.rendered_width)
                renderer.render_event(event)
                self._transcript.set_preview_lines(ansi_to_lines(buf.getvalue()))
                self._invalidate()
                return

            case ToolExecutionCompletedEvent(tool_name=name, result=result):
                self._finish_preview()
                call = self._pending_tool_calls.pop(result.tool_call_id, None)
                self._transcript.append_block(
                    ToolOutputBlock(
                        name, result, arguments=call.arguments if call else None
                    )
                )
                self._refresh_context_usage()
                self._invalidate()
                return

            case UsageUpdatedEvent():
                self._refresh_context_usage()
                self._invalidate()
                return

            case RunStartedEvent() | RetryScheduledEvent():
                self._invalidate()
                return

            case ContextCompactedEvent(compacted_count=compacted, total_messages=total):
                self._refresh_context_usage()
                self._append_info(
                    f"Compacted {compacted} of {total} messages to fit context window."
                )
                return

            case RunCompletedEvent(stop_reason=reason, metrics=metrics):
                if reason != "completed":
                    self._append_info(f"[stopped: {reason}]")
                if metrics:
                    self._append_info(timing_summary(metrics))
                self._refresh_context_usage()
                return

            case _:
                captured_event = event

                def _render_event(width: int) -> str:
                    renderer, buf = capture_renderer(width)
                    renderer.render_event(captured_event)
                    return buf.getvalue()

                self._append_render_block(_render_event)
                if isinstance(event, (RunCancelledEvent, RunFailedEvent)):
                    self._pending_tool_calls.clear()
                    self._refresh_context_usage()

    # ------------------------------------------------------------------
    # Provider / Agent execution & slash commands
    # ------------------------------------------------------------------

    def _config(self) -> AgentConfig:
        return AgentConfig(
            model=self._ctx.model_id,
            system=build_session_system_prompt(
                self._runtime.workspace_root, self._system
            ),
            project_instructions=self._project,
            skill_instructions=tuple(
                s.render_prompt_block() for s in self._ctx.active_skills.values()
            ),
            context_window=self._window,
            model_windows=self._model_windows,
            compact_threshold=self._compact_threshold,
            compact_target=self._compact_target,
            compact_mode=self._compact_mode,
            max_tokens=self._output,
            max_provider_retries=self._max_provider_retries,
            retry_base_delay=self._retry_base_delay,
            max_retry_delay_seconds=self._max_retry_delay_seconds,
            retry_jitter=self._retry_jitter,
            budget=ExecutionBudget(
                max_turns=self._max_turns,
                max_tool_calls=self._max_tool_calls,
                max_duration_seconds=self._max_duration_seconds,
                max_total_tokens=self._max_total_tokens,
                max_tool_output_chars=self._max_tool_output_chars,
            ),
        )

    def _context_builder(self) -> ContextBuilder:
        return ContextBuilder.create(
            self._config(),
            self._providers.get(self._ctx.provider_name),
            self._ctx.tools.to_specs(),
            learned_window=self._ctx.state.learned_context_window,
        )

    def _current_provider(self) -> ModelProvider:
        name = self._ctx.provider_name
        if not name:
            raise RuntimeError("No provider configured yet. Use /connect and /model.")
        if name not in self._providers:
            if name not in self._provider_factories:
                raise RuntimeError(
                    f"Provider {name!r} is not configured. Use /connect to add credentials."
                )
            provider = self._provider_factories[name]()
            self._stack.push_async_callback(provider.aclose)
            self._providers[name] = provider
        return self._providers[name]

    async def _compact_with_model(self) -> None:
        state = self._ctx.state
        conversation = self._ctx.conversation
        old = state.summary, state.compacted_count
        self._activity.start("compacting")
        self._start_spinner()
        self._invalidate()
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
            self._append_info(builder.report(state))
        except (ContextError, ProviderError, SessionError, OSError) as exc:
            state.summary, state.compacted_count = old
            self._append_error(str(exc))
        except asyncio.CancelledError:
            state.summary, state.compacted_count = old
        finally:
            self._stop_spinner()
            self._activity.reset()
            self._status_note = ""
            self._pending_tool_calls.clear()
            self._turn_task = None
            self._refresh_context_usage()
            self._invalidate()

    async def _run_agent_turn(self, prompt: str) -> None:
        agent = Agent(
            provider=self._current_provider(),
            config=self._config(),
            tools=self._ctx.tools,
            permission_policy=self._ctx.policy,
            hooks=self._hooks,
        )
        self._activity.start("thinking")
        self._start_spinner()
        self._invalidate()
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
            self._storage_failed = True
            self._append_error(
                f"Session write failed: {exc}. Use /resume or /new before continuing."
            )
        except asyncio.CancelledError:
            pass
        finally:
            self._stop_spinner()
            self._finish_preview()
            self._activity.reset()
            self._status_note = ""
            self._pending_tool_calls.clear()
            self._turn_task = None
            self._refresh_context_usage()
            self._invalidate()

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

        # 1b. If waiting for an ask_user answer, resolve the pending Future
        if self._question_future is not None and not self._question_future.done():
            answer = raw.strip()
            self._input_buffer.reset()
            if self._question_options and answer.isdigit():
                idx = int(answer)
                if 1 <= idx <= len(self._question_options):
                    answer = self._question_options[idx - 1]
            self._question_future.set_result(answer)
            return

        # 2. Ignore submits while a turn is actively running
        if self._is_busy():
            self._status_note = "Draft saved · busy"
            self._invalidate()
            return

        prompt = raw.strip()
        if not prompt:
            return

        self._input_buffer.append_to_history()
        self._input_buffer.reset()
        self._scroll.auto_scroll = True

        if prompt.lower() == "/compact llm" and not self._storage_failed:
            if not self._is_model_configured():
                self._append_info(
                    "Connect a provider and select a model first (/connect · /model)."
                )
                self._open_setup_dialog()
                return
            self._turn_task = asyncio.create_task(self._compact_with_model())
            self._invalidate()
            return

        # 3. Slash commands (interactive modals for bare /model, /sessions, /resume)
        if prompt.startswith("/"):
            cmd_parts = prompt.split(maxsplit=1)
            cmd_name = cmd_parts[0].lower()
            cmd_arg = cmd_parts[1].strip() if len(cmd_parts) > 1 else ""

            if cmd_name == "/todos":
                self._show_todos()
                return
            if cmd_name == "/timing":
                summary = next(reversed(self._ctx.state.summaries.values()), None)
                self._review.show(
                    Review(
                        "Last response",
                        Text(
                            timing_summary(summary, detailed=True)
                            if summary
                            else "No recorded timings."
                        ),
                    ),
                    full=True,
                )
                self._invalidate()
                return
            if cmd_name == "/diff":
                self._open_diff()
                return
            if cmd_name == "/retry":
                cancelled = self._ctx.state.cancelled
                if not cancelled:
                    self._append_info("No cancelled prompt to retry.")
                    return
                self._input_buffer.text = self._ctx.state.messages[max(cancelled)].text
                self._submit_input()
                return
            if cmd_name in ("/model", "/models") and not cmd_arg:
                self._open_model_dialog()
                return
            if cmd_name == "/settings" and not cmd_arg:
                self._open_settings_dialog()
                return
            if cmd_name in ("/connect", "/auth") and not cmd_arg:
                self._open_connect_dialog()
                return
            if cmd_name == "/mcp" and not cmd_arg:
                self._open_mcp_dialog()
                return
            if cmd_name in ("/skill", "/skills") and not cmd_arg:
                self._open_skills_dialog()
                return
            if cmd_name == "/sessions" and not cmd_arg:
                self._open_session_dialog(prefer_latest=False)
                return
            if cmd_name == "/resume" and not cmd_arg:
                self._open_session_dialog(prefer_latest=True)
                return
            if cmd_name == "/copy":
                self._copy_selection_or_last_message()
                return
            if cmd_name == "/mouse":
                self._toggle_mouse_support()
                return

            renderer, buf = capture_renderer(self._transcript.rendered_width)
            renderer.render_user_prompt(prompt)
            previous = self._ctx.state
            keep_going = handle_slash_command(prompt, self._ctx, renderer)
            if previous is not self._ctx.state:
                self._storage_failed = False
                if self._ctx.conversation and self._ctx.conversation.session_id:
                    self._restore_transcript()
                else:
                    self._transcript.clear()
                    self._scroll.reset()
            self._append_ansi(buf.getvalue())
            self._refresh_context_usage()
            if not keep_going:
                self._app.exit(result=0)
            return

        if self._storage_failed:
            self._status_note = "storage error · /resume or /new"
            self._invalidate()
            return

        if not self._is_model_configured():
            self._input_buffer.set_document(
                Document(raw, cursor_position=len(raw)),
                bypass_readonly=True,
            )
            self._append_info(
                "Connect a provider and select a model first (/connect · /model)."
            )
            self._open_setup_dialog()
            return

        # 4. Regular user prompt -> launch async agent turn
        if self._transcript.focused:
            self._transcript.focus_tool(None)
        self._append_user_prompt(prompt)
        self._turn_task = asyncio.create_task(self._run_agent_turn(prompt))
        self._invalidate()

    # ------------------------------------------------------------------
    # Keybindings & layout
    # ------------------------------------------------------------------

    def _run_slash_action(self, command_text: str) -> None:
        self._input_buffer.text = command_text
        self._submit_input()

    def _update_todos(self, items: list[TodoItem]) -> None:
        self._ctx.state.todos = items
        if self._review.document is self._todo_review:
            self._todo_review.body = Text(sanitize_terminal_text(format_todos(items)))
            self._review.width = 0  # Reflow at the current scroll offset.
        self._invalidate()

    def _show_todos(self) -> None:
        self._todo_review.body = Text(
            sanitize_terminal_text(format_todos(self._ctx.state.todos))
        )
        self._review.show(self._todo_review, full=True)
        self._invalidate()

    def _checklist(self) -> StyleAndTextTuples:
        return checklist(
            self._ctx.state.todos,
            self._terminal_width(),
            self._app.output.get_size().rows,
        )

    def _open_diff(self) -> None:
        loading = Review("Workspace changes", Text("Reading Git changes…"))
        self._review.show(loading)

        async def load() -> None:
            body = await asyncio.to_thread(
                workspace_changes, self._runtime.workspace_root
            )
            if self._review.document is loading:
                body.append("\n\n")
                body.append_text(recorded_changes(self._ctx.state.messages))
                self._review.show(
                    Review("Workspace changes · includes existing edits", body)
                )
                self._invalidate()

        self._diff_task = asyncio.create_task(load())
        self._invalidate()

    def _open_palette(self) -> None:
        if self._is_busy():
            self._status_note = "Finish or cancel the current request"
            return

        def choose(command: str) -> None:
            self._close_dialog()
            if command in (
                "/branch",
                "/switch",
                "/exit",
                "/retry",
                "/new",
                "/compact",
                "/export",
            ):
                if self._input_buffer.text:
                    self._status_note = "Clear the draft first"
                    return
                self._input_buffer.insert_text(command + " ")
                return
            draft = self._input_buffer.document
            self._run_slash_action(command)
            self._input_buffer.set_document(draft)

        self._open_dialog(
            PickerDialog(
                title="Commands",
                options=[
                    PickerOption(value=cmd, label=cmd, meta=desc)
                    for cmd, desc in COMMAND_DESCRIPTIONS.items()
                ],
                on_select=choose,
                on_cancel=self._close_dialog,
                on_invalidate=self._invalidate,
            )
        )

    def _review_tool(self, *, raw: bool = False) -> None:
        tools = self._transcript.tools()
        if tools:
            tool = self._transcript.focused or tools[-1]
            self._review.show(
                Review(
                    tool.tool_name + (" · raw" if raw else " · output"),
                    tool.detail(raw=raw),
                ),
                full=True,
            )
            self._invalidate()

    def _build_key_bindings(self) -> KeyBindings:
        kb = KeyBindings()
        dialog_open = Condition(lambda: self._active_dialog is not None)
        leader_open = Condition(
            lambda: self._leader_active and self._active_dialog is None
        )
        review = Condition(lambda: self._review.document is not None)
        approval = Condition(lambda: self._approval_future is not None)
        normal_mode = ~dialog_open & ~leader_open & ~review
        focused = Condition(
            lambda: self._transcript.focused is not None and not self._input_buffer.text
        )

        @kb.add("c-p", filter=normal_mode)
        def palette(event: KeyPressEvent) -> None:
            self._open_palette()

        @kb.add("c-t", filter=normal_mode)
        def todos(event: KeyPressEvent) -> None:
            self._show_todos()

        @kb.add("c-f", filter=normal_mode)
        def tool_details(event: KeyPressEvent) -> None:
            self._review_tool()

        @kb.add("c-r", filter=normal_mode)
        def tool_raw(event: KeyPressEvent) -> None:
            self._review_tool(raw=True)

        @kb.add("escape", "up", filter=normal_mode)
        def previous_tool(event: KeyPressEvent) -> None:
            self._transcript.move_focus(-1)

        @kb.add("escape", "down", filter=normal_mode)
        def next_tool(event: KeyPressEvent) -> None:
            self._transcript.move_focus(1)

        @kb.add("escape", filter=normal_mode & focused)
        def unfocus(event: KeyPressEvent) -> None:
            self._transcript.focus_tool(None)
            self._jump_to_bottom()

        @kb.add("enter", filter=review & approval)
        def decide(event: KeyPressEvent) -> None:
            self._submit_input()

        @kb.add("c-f", filter=review)
        def resize_review(event: KeyPressEvent) -> None:
            self._review.full = not self._review.full

        @kb.add("escape", filter=review)
        @kb.add("c-c", filter=review)
        def close_review(event: KeyPressEvent) -> None:
            if self._approval_future is not None:
                if not self._approval_future.done():
                    self._approval_future.set_result("deny")
            else:
                self._review.show(None)

        @kb.add("pageup", filter=review)
        @kb.add("pagedown", filter=review)
        @kb.add("up", filter=review)
        @kb.add("down", filter=review)
        @kb.add("home", filter=review)
        @kb.add("end", filter=review)
        def scroll_review(event: KeyPressEvent) -> None:
            page = max(1, self._review.height - 1)
            delta = {
                "pageup": -page,
                "pagedown": page,
                "up": -1,
                "down": 1,
                "home": -len(self._review.lines),
                "end": len(self._review.lines),
            }
            self._review.scroll(delta[event.key_sequence[-1].key])

        @kb.add("<any>", filter=review & ~approval)
        def ignore_review_input(event: KeyPressEvent) -> None:
            pass

        # --- Modal picker bindings ---
        @kb.add("up", filter=dialog_open)
        @kb.add("c-p", filter=dialog_open)
        @kb.add("c-k", filter=dialog_open)
        def _on_dialog_up(event: KeyPressEvent) -> None:
            if self._active_dialog is not None:
                self._active_dialog.move(-1)

        @kb.add("down", filter=dialog_open)
        @kb.add("c-n", filter=dialog_open)
        @kb.add("c-j", filter=dialog_open)
        def _on_dialog_down(event: KeyPressEvent) -> None:
            if self._active_dialog is not None:
                self._active_dialog.move(1)

        @kb.add("enter", filter=dialog_open)
        def _on_dialog_confirm(event: KeyPressEvent) -> None:
            if self._active_dialog is not None:
                self._active_dialog.confirm()

        @kb.add("escape", filter=dialog_open)
        @kb.add("c-c", filter=dialog_open)
        def _on_dialog_cancel(event: KeyPressEvent) -> None:
            if self._active_dialog is not None:
                self._active_dialog.cancel()

        # --- OpenCode leader key (Ctrl+X) bindings ---
        @kb.add("c-x", filter=normal_mode)
        def _on_leader(event: KeyPressEvent) -> None:
            self._enter_leader()

        @kb.add("m", filter=leader_open)
        def _on_leader_model(event: KeyPressEvent) -> None:
            self._cancel_leader(invalidate=False)
            self._open_model_dialog()

        @kb.add("s", filter=leader_open)
        def _on_leader_settings(event: KeyPressEvent) -> None:
            self._cancel_leader(invalidate=False)
            self._open_settings_dialog()

        @kb.add("k", filter=leader_open)
        def _on_leader_connect(event: KeyPressEvent) -> None:
            self._cancel_leader(invalidate=False)
            self._open_connect_dialog()

        @kb.add("p", filter=leader_open)
        def _on_leader_mcp(event: KeyPressEvent) -> None:
            self._cancel_leader(invalidate=False)
            self._open_mcp_dialog()

        @kb.add("g", filter=leader_open)
        def _on_leader_skills(event: KeyPressEvent) -> None:
            self._cancel_leader(invalidate=False)
            self._open_skills_dialog()

        @kb.add("l", filter=leader_open)
        def _on_leader_sessions(event: KeyPressEvent) -> None:
            self._cancel_leader(invalidate=False)
            self._open_session_dialog(prefer_latest=False)

        @kb.add("n", filter=leader_open)
        def _on_leader_new_session(event: KeyPressEvent) -> None:
            self._cancel_leader(invalidate=False)
            if not self._is_busy():
                self._start_new_session()

        @kb.add("y", filter=leader_open)
        def _on_leader_copy(event: KeyPressEvent) -> None:
            self._cancel_leader(invalidate=False)
            self._copy_selection_or_last_message()

        @kb.add("d", filter=leader_open)
        def _on_leader_toggle_tool(event: KeyPressEvent) -> None:
            self._cancel_leader(invalidate=False)
            self._toggle_latest_tool()

        @kb.add("D", filter=leader_open)
        def _on_leader_toggle_all_tools(event: KeyPressEvent) -> None:
            self._cancel_leader(invalidate=False)
            self._toggle_all_tools()

        @kb.add("c", filter=leader_open)
        def _on_leader_compact(event: KeyPressEvent) -> None:
            self._cancel_leader(invalidate=False)
            if not self._is_busy():
                self._run_slash_action("/compact")

        @kb.add("x", filter=leader_open)
        def _on_leader_export(event: KeyPressEvent) -> None:
            self._cancel_leader(invalidate=False)
            if not self._is_busy():
                self._run_slash_action("/export")

        @kb.add("h", filter=leader_open)
        def _on_leader_help(event: KeyPressEvent) -> None:
            self._cancel_leader(invalidate=False)
            if not self._is_busy():
                self._run_slash_action("/help")

        @kb.add("q", filter=leader_open)
        def _on_leader_quit(event: KeyPressEvent) -> None:
            self._cancel_leader(invalidate=False)
            if self._approval_future is not None and not self._approval_future.done():
                self._approval_future.set_result("deny")
            if self._question_future is not None and not self._question_future.done():
                self._question_future.set_result("")
            if self._is_busy() and self._turn_task is not None:
                self._turn_task.cancel()
            event.app.exit(result=0)

        @kb.add("<any>", filter=leader_open)
        def _on_leader_cancel(event: KeyPressEvent) -> None:
            self._cancel_leader()

        # --- Direct OpenCode & input bindings ---
        @kb.add("f2", filter=normal_mode)
        def _on_cycle_model_next(event: KeyPressEvent) -> None:
            self._cycle_recent_model(1)

        @kb.add("f14", filter=normal_mode)
        @kb.add("escape", "f2", filter=normal_mode)
        def _on_cycle_model_prev(event: KeyPressEvent) -> None:
            self._cycle_recent_model(-1)

        @kb.add("enter", filter=normal_mode)
        def _on_enter(event: KeyPressEvent) -> None:
            buf = self._input_buffer
            if (
                not buf.text
                and self._transcript.focused
                and self._question_future is None
            ):
                self._transcript.focus_tool(self._transcript.focused, toggle=True)
                return
            if buf.complete_state and buf.complete_state.current_completion:
                buf.apply_completion(buf.complete_state.current_completion)
                return
            self._submit_input()

        @kb.add("tab", filter=normal_mode)
        def _on_tab(event: KeyPressEvent) -> None:
            buf = self._input_buffer
            if buf.complete_state:
                buf.complete_next()
            elif buf.suggestion and buf.suggestion.text:
                buf.insert_text(buf.suggestion.text)
            else:
                buf.start_completion(select_first=True)

        @kb.add("s-tab", filter=normal_mode)
        def _on_shift_tab(event: KeyPressEvent) -> None:
            buf = self._input_buffer
            if buf.complete_state:
                buf.complete_previous()

        @kb.add("right", filter=normal_mode)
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

        @kb.add("escape", "enter", filter=normal_mode)
        @kb.add("c-j", filter=normal_mode)
        def _on_newline(event: KeyPressEvent) -> None:
            self._input_buffer.insert_text("\n")

        @kb.add("pageup", filter=normal_mode)
        def _on_page_up(event: KeyPressEvent) -> None:
            self._scroll_by(-10)

        @kb.add("pagedown", filter=normal_mode)
        def _on_page_down(event: KeyPressEvent) -> None:
            self._scroll_by(10)

        @kb.add("s-up", filter=normal_mode)
        @kb.add("c-up", filter=normal_mode)
        def _on_scroll_up(event: KeyPressEvent) -> None:
            self._scroll_by(-3)

        @kb.add("s-down", filter=normal_mode)
        @kb.add("c-down", filter=normal_mode)
        def _on_scroll_down(event: KeyPressEvent) -> None:
            self._scroll_by(3)

        @kb.add("c-g", filter=normal_mode)
        @kb.add("escape", ">", filter=normal_mode)
        def _on_jump_bottom(event: KeyPressEvent) -> None:
            self._jump_to_bottom()

        @kb.add("escape", "<", filter=normal_mode)
        def _on_jump_top(event: KeyPressEvent) -> None:
            self._jump_to_top()

        @kb.add("end", filter=normal_mode)
        def _on_end(event: KeyPressEvent) -> None:
            buf = self._input_buffer
            if not buf.text and not self._scroll.auto_scroll:
                self._jump_to_bottom()
            else:
                buf.cursor_position += buf.document.get_end_of_line_position()

        @kb.add("home", filter=normal_mode)
        def _on_home(event: KeyPressEvent) -> None:
            buf = self._input_buffer
            if not buf.text:
                self._jump_to_top()
            else:
                buf.cursor_position += buf.document.get_start_of_line_position()

        @kb.add("c-o", filter=normal_mode)
        def _on_toggle_latest_tool(event: KeyPressEvent) -> None:
            self._toggle_latest_tool()

        @kb.add("escape", "o", filter=normal_mode)
        def _on_toggle_all_tools(event: KeyPressEvent) -> None:
            self._toggle_all_tools()

        @kb.add("c-c", filter=normal_mode)
        def _on_ctrl_c(event: KeyPressEvent) -> None:
            if self._approval_future is not None and not self._approval_future.done():
                self._approval_future.set_result("deny")
            if self._question_future is not None and not self._question_future.done():
                self._question_future.set_result("")
                return
            if self._is_busy() and self._turn_task is not None:
                self._turn_task.cancel()
                return
            if self._input_buffer.text:
                self._input_buffer.reset()
                return
            self._status_note = "press Ctrl+D, Ctrl+X q, or /exit to quit"
            self._invalidate()

        @kb.add("c-d")
        def _on_ctrl_d(event: KeyPressEvent) -> None:
            if self._approval_future is not None and not self._approval_future.done():
                self._approval_future.set_result("deny")
            if self._question_future is not None and not self._question_future.done():
                self._question_future.set_result("")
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
            content=self._transcript,
            get_vertical_scroll=self._get_vertical_scroll,
            wrap_lines=False,
            style="class:transcript",
        )
        self._scrollbar_control = InteractiveScrollbarControl(
            get_metrics=self._get_scrollbar_metrics,
            on_scroll_to=self._scroll_to,
            on_scroll_by=self._scroll_by,
        )
        self._scrollbar_window = Window(
            content=self._scrollbar_control,
            width=1,
            style="class:transcript",
        )
        transcript_area = VSplit([self._transcript_window, self._scrollbar_window])

        def review_title() -> StyleAndTextTuples:
            doc = self._review.document
            return [
                (
                    "class:header.accent",
                    " " + sanitize_terminal_text(doc.title) if doc else "",
                )
            ]

        review_area = HSplit(
            [
                Window(
                    FormattedTextControl(review_title),
                    wrap_lines=True,
                    dont_extend_height=True,
                    style="class:header",
                ),
                Window(self._review, style="class:dialog.body"),
            ]
        )
        split = VSplit(
            [
                transcript_area,
                Window(width=1, char="│", style="class:divider"),
                review_area,
            ]
        )
        stacked = HSplit([transcript_area, review_area])

        def main_area():
            if not self._review.document:
                return transcript_area
            if self._review.full:
                return review_area
            if self._terminal_width() >= 148:
                return split
            return stacked if self._approval_future else review_area

        task_panel = ConditionalContainer(
            Window(
                FormattedTextControl(self._checklist),
                height=lambda: len(self._checklist()),
                style="class:header",
                wrap_lines=False,
            ),
            filter=Condition(
                lambda: bool(self._ctx.state.todos) and self._review.document is None
            ),
        )
        approval_choices = ConditionalContainer(
            Window(
                FormattedTextControl(
                    lambda: [
                        (
                            "class:prompt.approval",
                            " y once · s all "
                            + sanitize_terminal_text(
                                next(
                                    (c.name for c in self._pending_tool_calls.values()),
                                    "calls",
                                )
                            )
                            + " this session · n deny",
                        )
                    ]
                ),
                height=1,
                style="class:input",
            ),
            filter=Condition(lambda: self._approval_future is not None),
        )
        input_divider = Window(height=1, char="─", style="class:divider")
        prompt_prefix = Window(
            content=FormattedTextControl(self._get_prompt_prefix),
            dont_extend_width=True,
            style="class:input",
        )
        self._input_window = Window(
            content=BufferControl(
                buffer=self._input_buffer,
                input_processors=[AppendAutoSuggestion(style="class:auto-suggestion")],
            ),
            height=Dimension(min=1, max=6),
            wrap_lines=True,
            style="class:input",
        )
        chat_bar = VSplit([prompt_prefix, self._input_window], style="class:input")

        status_bar = Window(
            content=FormattedTextControl(self._get_status_text),
            height=1,
            style="class:status",
        )

        modal_float = Float(
            content=ConditionalContainer(
                content=DynamicContainer(
                    lambda: (
                        self._active_dialog.container
                        if self._active_dialog is not None
                        else Window()
                    )
                ),
                filter=Condition(lambda: self._active_dialog is not None),
            )
        )

        root = FloatContainer(
            content=HSplit(
                [
                    header,
                    top_divider,
                    DynamicContainer(main_area),
                    task_panel,
                    input_divider,
                    approval_choices,
                    chat_bar,
                    status_bar,
                ]
            ),
            floats=[
                Float(
                    xcursor=True,
                    ycursor=True,
                    content=CompletionsMenu(max_height=8, scroll_offset=1),
                ),
                modal_float,
            ],
        )

        return Application(
            layout=Layout(root, focused_element=self._input_window),
            key_bindings=self._build_key_bindings(),
            style=PROMPT_STYLE,
            min_redraw_interval=MIN_REDRAW_INTERVAL,
            full_screen=True,
            mouse_support=Condition(lambda: self._mouse_enabled),
        )

    def close(self) -> None:
        """Release timers and the background render thread pool."""
        if self._diff_task:
            self._diff_task.cancel()
        if self._probe_task:
            self._probe_task.cancel()
        for task in list(self._bg_tasks):
            task.cancel()
        self._bg_tasks.clear()
        self._cancel_leader(invalidate=False)
        self._stop_spinner()
        self._cancel_pending_renders()
        self._cancel_pending_reflow()
        if self._render_executor is not None:
            self._render_executor.shutdown(wait=False, cancel_futures=True)
            self._render_executor = None

    async def run(self) -> int:
        try:
            async with self._stack:
                initial_provider = self._providers.get(self._ctx.provider_name)
                if initial_provider is not None:
                    self._stack.push_async_callback(initial_provider.aclose)
                    if self._window is None and isinstance(
                        initial_provider, ContextWindowProbe
                    ):
                        await initial_provider.probe_context_window(self._ctx.model_id)
                        self._refresh_context_usage()
                if self._initial_setup == "connect" and not self._is_model_configured():
                    self._open_onboarding()
                elif self._initial_setup == "model" and not self._is_model_configured():
                    self._open_model_dialog()
                result = await self._app.run_async()
                if self._turn_task is not None and not self._turn_task.done():
                    self._turn_task.cancel()
                    try:
                        await self._turn_task
                    except asyncio.CancelledError:
                        pass
                return result if isinstance(result, int) else 0
        finally:
            self.close()
